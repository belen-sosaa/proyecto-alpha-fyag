from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


from .cifrado import TextoBancario, CadenaBancaria, CorreoBancario


# Ficha de cliente o proveedor; los campos bancarios se cifran al persistirlos mediante el ORM.
class EntidadComercial(models.Model):
    # Enumera valores persistidos y etiquetas visibles; otras reglas comparan estos codigos.
    class Tipo(models.TextChoices):
        CLIENTE = "CLIENTE", "Cliente"
        PROVEEDOR = "PROVEEDOR", "Proveedor"
        AMBOS = "AMBOS", "Cliente y proveedor"

    rut = models.CharField(max_length=12, unique=True)
    razon_social = models.CharField(max_length=200)
    tipo_entidad = models.CharField(max_length=15, choices=Tipo.choices, default=Tipo.PROVEEDOR)
    contacto = models.CharField(max_length=150, blank=True, null=True)
    datos_bancarios = TextoBancario(blank=True, null=True)
    giro = models.CharField(max_length=200, blank=True, db_default="")
    direccion = models.CharField("dirección", max_length=200, blank=True, db_default="")
    region = models.CharField("región", max_length=100, blank=True, db_default="")
    comuna = models.CharField(max_length=100, blank=True, db_default="")
    ciudad = models.CharField(max_length=100, blank=True, db_default="")
    representante_legal = models.CharField(max_length=200, blank=True, db_default="")
    rut_representante = models.CharField("RUT del representante", max_length=12, blank=True, db_default="")
    # Estos campos mantienen valores legibles en Python, pero escriben tokens cifrados en SQL.
    banco = CadenaBancaria(max_length=100, blank=True, db_default="")
    tipo_cuenta = CadenaBancaria("tipo de cuenta", max_length=50, blank=True, db_default="")
    numero_cuenta = CadenaBancaria("número de cuenta", max_length=50, blank=True, db_default="")
    correo_pagos = CorreoBancario("correo para pagos", blank=True, db_default="")

    # Incluye entidades proveedoras y mixtas para seleccionar contrapartes de una compra.
    @classmethod
    def proveedores(cls):
        return cls.objects.filter(Q(tipo_entidad__iexact="PROVEEDOR") | Q(tipo_entidad__iexact="AMBOS"))

    # Incluye clientes y entidades mixtas para seleccionar mandantes de obras.
    @classmethod
    def clientes(cls):
        return cls.objects.filter(Q(tipo_entidad__iexact="CLIENTE") | Q(tipo_entidad__iexact="AMBOS"))

    # Declara las opciones que Django usa para construir el modelo o formulario de EntidadComercial.
    class Meta:
        db_table = "bodega_entidadcomercial"
        verbose_name_plural = "Entidades comerciales"

    # Devuelve la etiqueta legible del registro para listados y selectores de Django.
    def __str__(self):
        return self.razon_social


# Permite varios contactos de negocio para una misma entidad comercial.
class ContactoEntidad(models.Model):
    entidad = models.ForeignKey(EntidadComercial, on_delete=models.CASCADE, related_name="contactos")
    nombre = models.CharField(max_length=150)
    rut = models.CharField("RUT", max_length=12, blank=True)
    cargo = models.CharField(max_length=100, blank=True)
    correo = models.EmailField(blank=True)
    telefono = models.CharField("teléfono", max_length=30, blank=True)


# Conserva la peticion de materiales y la decision de Finanzas con sus responsables.
class SolicitudReposicion(models.Model):
    # Enumera valores persistidos y etiquetas visibles; otras reglas comparan estos codigos.
    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente de aprobación"
        APROBADA = "APROBADA", "Aprobada"
        RECHAZADA = "RECHAZADA", "Rechazada"

    articulo = models.ForeignKey("bodega.Articulo", on_delete=models.PROTECT)
    cantidad = models.PositiveIntegerField()
    motivo = models.TextField(blank=True)
    solicitante = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reposiciones_solicitadas")
    fecha = models.DateTimeField(auto_now_add=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE)
    responsable_decision = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="reposiciones_resueltas")
    fecha_decision = models.DateTimeField(null=True, blank=True)
    motivo_decision = models.TextField(blank=True)

    # Declara las opciones que Django usa para construir el modelo o formulario de SolicitudReposicion.
    class Meta:
        ordering = ("-fecha", "-pk")
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="reposicion_cantidad_positiva"),
            models.UniqueConstraint(fields=["articulo"], condition=Q(estado="PENDIENTE"), name="reposicion_pendiente_unica"),
            models.CheckConstraint(condition=Q(estado__in=["PENDIENTE", "APROBADA", "RECHAZADA"]), name="reposicion_estado_valido"),
        ]


# Cabecera del documento de abastecimiento y estado de su aplicacion al inventario.
class FacturaCompra(models.Model):
    # Enumera valores persistidos y etiquetas visibles; otras reglas comparan estos codigos.
    class TipoDocumento(models.TextChoices):
        FACTURA = "FACTURA", "Factura"
        BOLETA = "BOLETA", "Boleta"
        GUIA = "GUIA_DESPACHO", "Guía de despacho"
        NOTA_CREDITO = "NOTA_CREDITO", "Nota de crédito"

    # Enumera valores persistidos y etiquetas visibles; otras reglas comparan estos codigos.
    class EstadoIngreso(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        CONFIRMADO = "CONFIRMADO", "Confirmado"
        HISTORICO = "HISTORICO", "Histórico"

    proveedor = models.ForeignKey(EntidadComercial, on_delete=models.PROTECT)
    folio = models.CharField(max_length=50)
    tipo_documento = models.CharField(max_length=20, choices=TipoDocumento.choices, default=TipoDocumento.FACTURA)
    # Una factura puede respaldar una guía y una nota de crédito puede corregir una factura.
    documento_origen = models.ForeignKey(
        "self", on_delete=models.PROTECT, related_name="documentos_asociados", null=True, blank=True,
    )
    fecha_emision = models.DateField()
    fecha_ingreso = models.DateField(default=timezone.localdate, null=True, blank=True)
    descuentos_generales = models.DecimalField(max_digits=12, decimal_places=2, default=0, db_default=0)
    subtotal_neto = models.DecimalField(max_digits=12, decimal_places=2)
    iva = models.DecimalField(max_digits=12, decimal_places=2)
    total = models.DecimalField(max_digits=12, decimal_places=2)
    usuario_registro = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    estado_ingreso = models.CharField(
        max_length=10, choices=EstadoIngreso.choices, default=EstadoIngreso.PENDIENTE,
    )

    # Distribuye un importe entre las lineas y reparte el residuo de redondeo para conservar el total.
    @staticmethod
    def _prorratear_importe(monto, bases):
        bases_centavos = [int((Decimal(base) * 100).quantize(Decimal("1"))) for base in bases]
        base_total = sum(bases_centavos)
        if not bases_centavos or base_total <= 0:
            return [Decimal("0.00") for _ in bases_centavos]

        monto_centavos = int((Decimal(monto) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        asignaciones = []
        residuos = []
        for indice, base in enumerate(bases_centavos):
            asignado, residuo = divmod(monto_centavos * base, base_total)
            asignaciones.append(asignado)
            residuos.append((residuo, indice))

        centavos_pendientes = monto_centavos - sum(asignaciones)
        for _, indice in sorted(residuos, key=lambda item: (-item[0], item[1]))[:centavos_pendientes]:
            asignaciones[indice] += 1
        return [Decimal(centavos) / 100 for centavos in asignaciones]

    # Calcula netos, descuentos e impuestos por linea antes de persistir el documento.
    @classmethod
    def calcular_totales_detalles(cls, detalles, tipo_documento, descuentos_generales=0):
        detalles_preparados = []
        bases = []
        for detalle in detalles:
            linea = dict(detalle)
            cantidad = int(linea["cantidad"])
            if cantidad <= 0:
                raise ValueError("La cantidad de cada línea debe ser mayor que cero.")

            costo_unitario = Decimal(linea.get("precio_unitario_neto") or 0)
            for campo in ("descuento_1", "descuento_2", "descuento_3"):
                descuento = Decimal(linea.get(campo) or 0)
                if not Decimal("0") <= descuento <= Decimal("100"):
                    raise ValueError("Los descuentos por línea deben estar entre 0 y 100.")
                linea[campo] = descuento
                costo_unitario *= 1 - descuento / 100

            costo_unitario = costo_unitario.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            bases.append(Decimal(cantidad) * costo_unitario)
            linea["costo_unitario_neto_final"] = costo_unitario
            detalles_preparados.append(linea)

        subtotal = sum(bases, Decimal("0.00")).quantize(Decimal("0.01"))
        descuento_cabecera = Decimal(descuentos_generales or 0)
        if descuento_cabecera < 0 or descuento_cabecera > subtotal:
            raise ValueError("El descuento de cabecera debe estar entre cero y el subtotal neto.")
        neto = (subtotal - descuento_cabecera).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        netos_linea = cls._prorratear_importe(neto, bases)
        for linea, neto_linea in zip(detalles_preparados, netos_linea):
            linea["neto_linea_final"] = neto_linea
            linea["costo_unitario_neto_final"] = (
                neto_linea / Decimal(linea["cantidad"])
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        iva = Decimal("0.00") if tipo_documento == cls.TipoDocumento.GUIA else (
            neto * Decimal("0.19")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return detalles_preparados, neto, iva, neto + iva

    # Recalcula los importes del documento a partir de sus detalles registrados.
    def calcular_totales(self):
        detalles = list(self.detalles.all())
        if detalles and all(detalle.neto_linea_final is not None for detalle in detalles):
            neto = sum((detalle.neto_linea_final for detalle in detalles), Decimal("0.00"))
        else:
            datos = [{
                "cantidad": detalle.cantidad,
                "precio_unitario_neto": detalle.costo_unitario_neto_final,
                "descuento_1": 0,
                "descuento_2": 0,
                "descuento_3": 0,
            } for detalle in detalles]
            _, neto, iva, total = self.calcular_totales_detalles(
                datos, self.tipo_documento, self.descuentos_generales,
            )
            return neto, iva, total

        iva = Decimal("0.00") if self.tipo_documento == self.TipoDocumento.GUIA else (
            neto * Decimal("0.19")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return neto, iva, neto + iva

    # Declara las opciones que Django usa para construir el modelo o formulario de FacturaCompra.
    class Meta:
        db_table = "bodega_facturacompra"
        unique_together = [("folio", "proveedor", "tipo_documento")]
        # La base también impide asociar dos facturas a la misma guía si se guardan a la vez.
        constraints = [
            models.UniqueConstraint(
                fields=["documento_origen"],
                condition=Q(tipo_documento="FACTURA", documento_origen__isnull=False),
                name="compras_factura_unica_por_guia",
            ),
        ]

    # Devuelve la etiqueta legible del registro para listados y selectores de Django.
    def __str__(self):
        return f"{self.get_tipo_documento_display()} {self.folio} · {self.proveedor}"


# Guarda unidades, descuentos e importes de cada articulo del documento.
class DetalleFactura(models.Model):
    factura = models.ForeignKey(FacturaCompra, on_delete=models.PROTECT, related_name="detalles")
    articulo = models.ForeignKey("bodega.Articulo", on_delete=models.PROTECT)
    cantidad = models.PositiveIntegerField()
    precio_unitario_neto = models.DecimalField(
        max_digits=12, decimal_places=2, db_column="precio_unitario_lista",
    )
    descuento_1 = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    descuento_2 = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    descuento_3 = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    costo_unitario_neto_final = models.DecimalField(
        max_digits=12, decimal_places=2, db_column="costo_neto_final",
    )
    neto_linea_final = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True, editable=False,
    )
    # Es el precio de venta propuesto en esta línea. El costo de compra se guarda por separado.
    precio_lista = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    # Declara las opciones que Django usa para construir el modelo o formulario de DetalleFactura.
    class Meta:
        db_table = "bodega_detallefactura"
