import logging
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from apps.bodega.models import Articulo, BitacoraAuditoria, MovimientoCardex, Obra
from apps.bodega.respaldo import documento_cardex, encolar_respaldo_cardex
from apps.empleados.models import Empleado, PerfilUsuario
from apps.empleados.contexto import contexto_operativo
from apps.empleados.decorators import facultad_requerida
from apps.empleados.roles import ADMIN_BODEGA, SUPERVISOR, TECNICO
from .comprobantes import generar_comprobante_firmado
from .forms import PrepararDespachoForm, RecepcionDespachoForm
from .models import DetalleDespacho, Despacho, RecepcionDespacho


logger = logging.getLogger(__name__)


# Prepara el listado y formulario de despachos con los receptores y articulos habilitados.
@login_required
def vista_despacho(request):
    contexto = contexto_operativo(request.user)
    if "despacho" not in contexto["modulos_operativos"]:
        return redirect("bodega_web")
    modulo = contexto["modulos_operativos"]["despacho"]
    contexto.update(modulo_actual=modulo, titulo_panel=modulo["nombre"])
    despachos = _despachos_visibles(request.user, contexto).order_by("-fecha_despacho", "-pk")
    pagina = Paginator(despachos, 10).get_page(request.GET.get("pagina"))
    contexto.update(
        pagina=pagina,
        despachos=pagina.object_list,
        despachos_recientes=pagina.object_list,
        puede_despachar=contexto["perm"]["despachar"],
    )
    if contexto["perm"]["despachar"]:
        contexto["obras"] = Obra.objects.filter(
            estado__in=(Obra.EstadoObra.ACTIVA, Obra.EstadoObra.EN_PROCESO),
        ).order_by("nombre", "pk")
        contexto["articulos"] = Articulo.objects.filter(activo=True).order_by("sku", "pk")
        contexto["receptores_autorizados"] = _receptores_activos()
    return render(request, "despachos/despacho.html", contexto)


# Selecciona cuentas receptoras con rol permitido y ficha laboral habilitada.
def _receptores_activos():
    candidatos = get_user_model().objects.filter(
        is_active=True,
        groups__name__in=(SUPERVISOR, TECNICO),
    ).distinct()
    perfiles_inactivos = PerfilUsuario.objects.filter(
        rut__in=Empleado.objects.filter(activo=False).values("rut"),
    ).values("usuario_id")
    return candidatos.exclude(pk__in=perfiles_inactivos).order_by(
        "first_name", "last_name", "username",
    )


# Revalida que el receptor siga habilitado al confirmar, aunque su estado haya cambiado.
def _receptor_es_valido(usuario):
    if not usuario or not usuario.is_active:
        return False
    if not usuario.groups.filter(name__in=(SUPERVISOR, TECNICO)).exists():
        return False
    perfil = PerfilUsuario.objects.filter(usuario_id=usuario.pk).values("rut").first()
    if perfil and Empleado.objects.filter(rut=perfil["rut"], activo=False).exists():
        return False
    return True


# Limita la consulta de despachos al alcance del rol y del receptor asignado.
def _despachos_visibles(usuario, contexto):
    despachos = Despacho.objects.filter(tipo_movimiento__iexact="DESPACHO")
    if contexto["perm"]["consultar_despachos"] or contexto["rol_actual"] == ADMIN_BODEGA:
        pass
    elif contexto["perm"]["firmar_recepcion"]:
        despachos = despachos.filter(
            Q(estado=Despacho.Estado.PENDIENTE_FIRMA, receptor_asignado=usuario)
            | Q(estado=Despacho.Estado.ANULADO, receptor_asignado=usuario)
            | Q(estado=Despacho.Estado.CONFIRMADO, recepcion__receptor=usuario)
        )
    else:
        despachos = despachos.filter(usuario=usuario)
    return (
        despachos.select_related(
            "articulo", "usuario", "obra", "recepcion", "receptor_asignado",
        )
        .prefetch_related("detalles__articulo")
        .defer("recepcion__firma")
    )


# Presenta el detalle y habilita firma, anulacion o impresion segun estado y usuario.
@login_required
def comprobante_despacho(request, despacho_id):
    contexto = contexto_operativo(request.user)
    despacho = _obtener_comprobante(request.user, contexto, despacho_id)
    recepcion_firmada = getattr(despacho, "recepcion", None)
    contexto.update(
        comprobante=despacho,
        recepcion_firmada=recepcion_firmada,
        modulo_actual=contexto["modulos_operativos"]["despacho"],
        titulo_panel="Comprobante",
    )
    if recepcion_firmada:
        # Convertimos los puntos guardados al formato que usa el dibujo de la firma en la pantalla.
        contexto["firma_trazos"] = [
            " ".join(f"{x},{y}" for x, y in (trazo if len(trazo) > 1 else trazo * 2))
            for trazo in recepcion_firmada.firma
        ]
    elif (
        despacho.estado == Despacho.Estado.PENDIENTE_FIRMA
        and despacho.receptor_asignado_id == request.user.pk
        and contexto["perm"]["firmar_recepcion"]
        and _receptor_es_valido(request.user)
    ):
        contexto["form_firma"] = RecepcionDespachoForm()
    contexto["puede_anular"] = (
        contexto["perm"]["despachar"]
        and despacho.estado == Despacho.Estado.PENDIENTE_FIRMA
    )
    contexto["puede_imprimir"] = (
        despacho.estado == Despacho.Estado.CONFIRMADO and bool(recepcion_firmada)
    )
    return render(request, "despachos/despacho.html", contexto)


# Aplica la misma autorizacion al comprobante web y a su descarga para evitar accesos directos indebidos.
def _obtener_comprobante(usuario, contexto, despacho_id, *, firmado=False):
    if "despacho" not in contexto["modulos_operativos"]:
        raise PermissionDenied
    # El enlace directo al PDF tiene los mismos permisos que la pantalla del comprobante.
    despachos = _despachos_visibles(usuario, contexto)
    despacho = get_object_or_404(despachos, pk=despacho_id)
    if firmado and (
        despacho.estado != Despacho.Estado.CONFIRMADO
        or not hasattr(despacho, "recepcion")
    ):
        raise PermissionDenied("El comprobante solo está disponible después de confirmar la recepción.")
    return despacho


# Genera un PDF descargable solo para despachos confirmados con recepcion firmada.
@login_required
@require_GET
@never_cache
def descargar_comprobante_despacho(request, despacho_id):
    contexto = contexto_operativo(request.user)
    despacho = _obtener_comprobante(request.user, contexto, despacho_id, firmado=True)
    archivo = generar_comprobante_firmado(despacho, despacho.recepcion)
    return FileResponse(
        archivo, as_attachment=True, filename=f"despacho-{despacho.pk}-firmado.pdf",
        content_type="application/pdf",
    )


# Valida receptor y firma, bloquea existencias y confirma stock, costos y auditoria en una sola transaccion.
@facultad_requerida("firmar_recepcion")
@require_POST
def registrar_recepcion(request, despacho_id):
    form = RecepcionDespachoForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors["firma"][0])
        return redirect("comprobante_despacho", despacho_id=despacho_id)

    try:
        with transaction.atomic():
            despacho = get_object_or_404(
                Despacho.objects.select_for_update(), pk=despacho_id,
                tipo_movimiento__iexact="DESPACHO",
            )
            if (
                despacho.estado != Despacho.Estado.PENDIENTE_FIRMA
                or despacho.receptor_asignado_id != request.user.pk
                or not _receptor_es_valido(request.user)
            ):
                raise PermissionDenied("Este despacho no está pendiente para tu usuario.")
            obra = Obra.objects.select_for_update().get(pk=despacho.obra_id)
            if obra.estado not in (Obra.EstadoObra.ACTIVA, Obra.EstadoObra.EN_PROCESO):
                messages.error(request, "La obra ya no admite la confirmación de despachos.")
                return redirect("comprobante_despacho", despacho_id=despacho_id)

            detalles = list(
                DetalleDespacho.objects.select_for_update()
                .filter(despacho=despacho)
                .order_by("articulo_id", "pk")
            )
            if not detalles and despacho.articulo_id and despacho.cantidad:
                precio = Decimal(despacho.precio_unitario_aplicado or 0)
                detalle, _ = DetalleDespacho.objects.get_or_create(
                    despacho=despacho,
                    articulo_id=despacho.articulo_id,
                    defaults={
                        "cantidad": despacho.cantidad,
                        "costo_unitario_aplicado": precio,
                        "subtotal": precio * despacho.cantidad,
                    },
                )
                detalles = [detalle]
            if not detalles:
                messages.error(request, "El despacho no tiene artículos para confirmar.")
                return redirect("comprobante_despacho", despacho_id=despacho_id)

            articulos = {
                articulo.pk: articulo
                for articulo in Articulo.objects.select_for_update()
                .filter(pk__in={detalle.articulo_id for detalle in detalles})
                .order_by("pk")
            }
            if len(articulos) != len({detalle.articulo_id for detalle in detalles}):
                messages.error(request, "Uno de los artículos del despacho ya no existe.")
                return redirect("comprobante_despacho", despacho_id=despacho_id)
            for detalle in detalles:
                articulo = articulos[detalle.articulo_id]
                if (
                    not articulo.activo
                    or articulo.stock_disponible < detalle.cantidad
                ):
                    messages.error(
                        request,
                        f"Stock insuficiente para confirmar {articulo.sku}.",
                    )
                    return redirect("comprobante_despacho", despacho_id=despacho_id)

            recepcion = RecepcionDespacho.objects.create(
                despacho=despacho,
                receptor=request.user,
                nombre_receptor=request.user.get_full_name() or request.user.get_username(),
                firma=form.cleaned_data["firma"],
            )
            despacho.estado = Despacho.Estado.CONFIRMADO
            despacho.save(update_fields=["estado"])

            # Los respaldos se encolan con el movimiento SQL; MongoDB se procesa fuera de esta entrega.
            documentos = []
            costo_total = Decimal("0.00")
            for detalle in detalles:
                articulo = articulos[detalle.articulo_id]
                stock_anterior = articulo.stock_fisico
                articulo.stock_fisico -= detalle.cantidad
                articulo.save(update_fields=["stock_fisico"])
                movimiento = MovimientoCardex.objects.create(
                    tipo=MovimientoCardex.Tipo.DESPACHO,
                    articulo=articulo,
                    usuario=despacho.usuario,
                    obra=obra,
                    despacho=despacho,
                    cantidad=detalle.cantidad,
                    stock_resultante=articulo.stock_fisico,
                    costo_unitario=detalle.costo_unitario_aplicado,
                    documento_referencia=f"DESP-{despacho.pk}",
                )
                costo_total += detalle.subtotal
                documentos.append(documento_cardex(
                    movimiento,
                    operacion="despacho_material",
                    despacho_id=despacho.pk,
                    sku=articulo.sku,
                    descripcion=articulo.descripcion,
                    obra=obra.nombre,
                    receptor_id=request.user.pk,
                    costo_unitario_aplicado=str(detalle.costo_unitario_aplicado),
                ))
                BitacoraAuditoria.objects.create(
                    usuario=despacho.usuario,
                    accion="CREAR",
                    entidad="MovimientoCardex",
                    id_registro=movimiento.pk,
                    valor_anterior={"stock_fisico": stock_anterior},
                    valor_nuevo={
                        "stock_fisico": articulo.stock_fisico,
                        "despacho_id": despacho.pk,
                        "articulo_id": articulo.pk,
                        "obra_id": obra.pk,
                        "cantidad": detalle.cantidad,
                    },
                    detalle=f"Salida del despacho {despacho.pk} confirmada.",
                )
            # Imputa el total solo despues de validar y registrar todas las lineas de la entrega.
            obra.sumar_costo_materiales(costo_total)
            obra.save(update_fields=["costo_materiales"])
            if documentos:
                despacho.mongodb_id = documentos[0]["_id"]
                despacho.save(update_fields=["mongodb_id"])
            BitacoraAuditoria.objects.create(
                usuario=request.user,
                accion="CONFIRMAR",
                entidad="Despacho",
                id_registro=despacho.pk,
                valor_anterior={"estado": Despacho.Estado.PENDIENTE_FIRMA},
                valor_nuevo={
                    "estado": Despacho.Estado.CONFIRMADO,
                    "recepcion_id": recepcion.pk,
                    "costo_materiales": str(costo_total),
                },
                detalle=f"Despacho {despacho.pk} confirmado con firma.",
            )
            encolar_respaldo_cardex(documentos)
            BitacoraAuditoria.objects.create(
                usuario=request.user, accion="CREAR", entidad="RecepcionDespacho",
                id_registro=recepcion.pk,
                valor_nuevo={"despacho_id": despacho.pk, "receptor_id": request.user.pk},
                detalle=f"Recepción del despacho {despacho.pk} firmada.",
            )
    except DatabaseError:
        logger.exception("Falló la transacción de recepción de despacho.")
        messages.error(request, "No se pudo registrar la recepción. Vuelve a intentarlo.")
    else:
        messages.success(request, "Recepción firmada correctamente.")
    return redirect("comprobante_despacho", despacho_id=despacho_id)


# Anula un despacho pendiente con motivo; no revierte ni modifica entregas ya confirmadas.
@facultad_requerida("despachar")
@require_POST
def anular_despacho(request, despacho_id):
    motivo = request.POST.get("motivo", "").strip()
    if not motivo:
        messages.error(request, "Ingresa el motivo de anulación.")
        return redirect("comprobante_despacho", despacho_id=despacho_id)
    try:
        with transaction.atomic():
            despacho = get_object_or_404(
                Despacho.objects.select_for_update(),
                pk=despacho_id,
                tipo_movimiento__iexact="DESPACHO",
            )
            if despacho.estado != Despacho.Estado.PENDIENTE_FIRMA:
                messages.error(request, "Solo se pueden anular despachos pendientes de firma.")
                return redirect("comprobante_despacho", despacho_id=despacho_id)
            despacho.estado = Despacho.Estado.ANULADO
            despacho.save(update_fields=["estado"])
            BitacoraAuditoria.objects.create(
                usuario=request.user,
                accion="ANULAR",
                entidad="Despacho",
                id_registro=despacho.pk,
                valor_anterior={"estado": Despacho.Estado.PENDIENTE_FIRMA},
                valor_nuevo={"estado": Despacho.Estado.ANULADO, "motivo": motivo},
                detalle=f"Despacho {despacho.pk} anulado: {motivo}",
            )
    except DatabaseError:
        logger.exception("Falló la anulación del despacho.")
        messages.error(request, "No se pudo anular el despacho. Vuelve a intentarlo.")
    else:
        messages.success(request, "Despacho anulado.")
    return redirect("despachos")


# Quien despacha o firma recepciones puede consultar artículos; solo despachar autoriza el registro.
@facultad_requerida("despachar", "firmar_recepcion", "registrar_factura")
@require_GET
def articulo_por_codigo(request):
    # Busca un artículo para seleccionarlo en un despacho.
    codigo = request.GET.get("codigo", "").strip()
    if not codigo or len(codigo) > Articulo._meta.get_field("codigo_barras").max_length:
        return JsonResponse({"error": "Ingresa un código de barras válido."}, status=400)

    # Los identificadores alfanuméricos del catálogo se comparan sin distinguir mayúsculas.
    filtro = Q(codigo_barras__iexact=codigo)
    formato = request.GET.get("formato")
    # Algunos lectores devuelven el mismo código con un cero inicial según el formato detectado.
    if codigo.isascii() and codigo.isdecimal():
        if formato == "UPC_A" and len(codigo) == 12:
            filtro |= Q(codigo_barras="0" + codigo)
        elif formato == "EAN_13" and len(codigo) == 13 and codigo.startswith("0"):
            filtro |= Q(codigo_barras=codigo[1:])

    # Dos coincidencias bastan para detectar la ambigüedad y evitar seleccionar el insumo equivocado.
    coincidencias = list(Articulo.objects.filter(activo=True).filter(filtro).values(
        "id", "sku", "descripcion", "codigo_barras", "unidad_medida",
    )[:2])
    if not coincidencias:
        return JsonResponse({"error": "No encontramos un artículo con ese código."}, status=404)
    if len(coincidencias) > 1:
        return JsonResponse(
            {"error": "El código coincide con más de un artículo. Selecciona el insumo manualmente."},
            status=409,
        )
    return JsonResponse(coincidencias[0])


# Prepara las lineas y asigna receptor; el descuento de stock queda pendiente de la firma.
@facultad_requerida("despachar")
def procesar_despacho(request):
    if request.method != "POST":
        return redirect("despachos")
    form = PrepararDespachoForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors.as_text())
        return redirect("despachos")
    obra_id = form.cleaned_data["obra"]
    receptor_id = form.cleaned_data["receptor_asignado"]
    cantidades_por_articulo = form.cleaned_data["cantidades_por_articulo"]
    try:
        with transaction.atomic():
            obra = Obra.objects.select_for_update().get(pk=obra_id)
            receptor = get_user_model().objects.get(pk=receptor_id)
            articulos = {
                articulo.pk: articulo
                for articulo in Articulo.objects.select_for_update()
                .filter(pk__in=cantidades_por_articulo)
                .order_by("pk")
            }
            estado_obra = (obra.estado or "").strip().upper().replace(" ", "_")
            if estado_obra not in {
                Obra.EstadoObra.ACTIVA,
                Obra.EstadoObra.EN_PROCESO,
            }:
                messages.error(request, "La obra no admite nuevos despachos en su estado actual.")
                return redirect("despachos")
            if not _receptor_es_valido(receptor):
                messages.error(request, "El receptor debe ser un usuario activo con rol Supervisor o Técnico.")
                return redirect("despachos")
            if len(articulos) != len(cantidades_por_articulo):
                messages.error(request, "Uno de los artículos seleccionados no existe.")
                return redirect("despachos")
            for articulo_id, cantidad in cantidades_por_articulo.items():
                articulo = articulos[articulo_id]
                if not articulo.activo:
                    messages.error(request, f"El artículo {articulo.sku} está inactivo.")
                    return redirect("despachos")
                if articulo.precio_lista is None:
                    messages.error(request, f"El artículo {articulo.sku} no tiene precio aplicado.")
                    return redirect("despachos")
                if articulo.stock_disponible < cantidad:
                    messages.error(request, f"Stock insuficiente para {articulo.sku}.")
                    return redirect("despachos")
            numero_presupuesto = obra.numero_presupuesto.strip()
            tecnico_responsable = obra.tecnico_responsable.strip()
            # Las obras antiguas pueden seguir recibiendo despachos hasta que se prepare su ficha.
            obra_preparada = bool(numero_presupuesto or tecnico_responsable)
            if obra_preparada and not (numero_presupuesto and tecnico_responsable):
                messages.error(request, "La obra necesita un número de presupuesto y un técnico responsable.")
                return redirect("despachos")
            articulo_unico = next(iter(articulos.values())) if len(articulos) == 1 else None
            cantidad_unica = next(iter(cantidades_por_articulo.values())) if len(articulos) == 1 else None
            despacho = Despacho.objects.create(
                articulo=articulo_unico, obra=obra, cantidad=cantidad_unica,
                usuario=request.user, receptor_asignado=receptor,
                estado=Despacho.Estado.PENDIENTE_FIRMA,
                numero_presupuesto=numero_presupuesto,
                presupuesto_aplicado=obra.presupuesto_asignado if obra_preparada else None,
                tecnico_responsable=tecnico_responsable,
                precio_unitario_aplicado=(
                    articulo_unico.precio_lista if articulo_unico else None
                ),
            )
            lineas = []
            for articulo_id, cantidad in cantidades_por_articulo.items():
                articulo = articulos[articulo_id]
                costo = Decimal(articulo.precio_lista or 0).quantize(Decimal("0.01"))
                lineas.append(DetalleDespacho(
                    despacho=despacho,
                    articulo=articulo,
                    cantidad=cantidad,
                    costo_unitario_aplicado=costo,
                    subtotal=costo * cantidad,
                ))
            DetalleDespacho.objects.bulk_create(lineas)
            BitacoraAuditoria.objects.create(
                usuario=request.user,
                accion="CREAR",
                entidad="Despacho",
                id_registro=despacho.pk,
                valor_nuevo={
                    "estado": despacho.estado,
                    "obra_id": obra.pk,
                    "receptor_asignado_id": receptor.pk,
                    "detalles": [
                        {"articulo_id": linea.articulo_id, "cantidad": linea.cantidad}
                        for linea in lineas
                    ],
                },
                detalle=f"Despacho {despacho.pk} preparado para firma.",
            )
    except (Articulo.DoesNotExist, Obra.DoesNotExist, get_user_model().DoesNotExist):
        messages.error(request, "La obra, el receptor o uno de los artículos no existe.")
        return redirect("despachos")
    except DatabaseError:
        logger.exception("Falló la transacción de despacho.")
        messages.error(request, "No se pudo registrar el despacho. Vuelve a intentarlo.")
        return redirect("despachos")
    messages.success(request, "Despacho registrado correctamente.")
    return redirect("despachos")


# Busca obras operativas desde tres caracteres para evitar sugerencias masivas o destinos cerrados.
@facultad_requerida("despachar")
def obras_buscar(request):
    q = request.GET.get("q", "").strip()
    # Las consultas cortas suelen traer demasiadas coincidencias para una lista de sugerencias.
    if len(q) < 3:
        return JsonResponse([], safe=False)
    obras = (
        Obra.objects.filter(nombre__icontains=q)
        .filter(
            Q(estado__iexact=Obra.EstadoObra.ACTIVA)
            | Q(estado__iexact=Obra.EstadoObra.EN_PROCESO)
            | Q(estado__iexact="En proceso")
        )
        .order_by("nombre", "id")
        .values("id", "nombre")[:10]
    )
    return JsonResponse(list(obras), safe=False)
