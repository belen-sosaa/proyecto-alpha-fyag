from decimal import ROUND_HALF_UP, Decimal

from django import VERSION as DJANGO_VERSION
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


# Django 5.1 cambió el nombre del parámetro de CheckConstraint.
PARAMETRO_CONDICION = "condition" if DJANGO_VERSION >= (5, 1) else "check"


# Agrupa insumos para filtrar y organizar el catalogo.
class Categoria(models.Model):
    nombre = models.CharField(
        max_length=100,
        unique=True,
    )

    # Declara las opciones que Django usa para construir el modelo o formulario de Categoria.
    class Meta:
        db_table = "bodega_categoria"
        verbose_name = "Categoría"
        verbose_name_plural = "Categorías"

    # Devuelve la etiqueta legible del registro para listados y selectores de Django.
    def __str__(self):
        return self.nombre


# Conserva identificacion, existencias y precios del insumo; sus propiedades calculan disponibilidad y alertas.
class Articulo(models.Model):
    sku = models.CharField(
        max_length=50,
        unique=True,
        verbose_name="Código interno",
    )

    codigo_barras = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True,
        verbose_name="Código de barras",
    )

    descripcion = models.CharField(
        max_length=200,
        verbose_name="Descripción",
    )

    categoria = models.ForeignKey(
        "Categoria",
        on_delete=models.PROTECT,
        verbose_name="Categoría",
    )

    unidad_medida = models.CharField(
        max_length=30,
        default="unidad",
        verbose_name="Unidad de medida",
    )

    ubicacion_fisica = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name="Ubicación en bodega",
    )

    numero_bodega = models.CharField(max_length=50, blank=True, default="")
    sector_bodega = models.CharField(
        max_length=50,
        blank=True,
        db_default="",
        verbose_name="Sector o número de bodega",
    )

    stock_fisico = models.PositiveIntegerField(
        default=0,
        verbose_name="Stock físico",
    )
    stock_comprometido = models.PositiveIntegerField(
        default=0,
        db_default=0,
        verbose_name="Stock comprometido",
    )
    stock_minimo = models.PositiveIntegerField(
        default=0,
        verbose_name="Stock mínimo",
    )

    stock_critico = models.PositiveIntegerField(
        default=0,
        verbose_name="Stock crítico",
    )

    costo_promedio = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        db_default=0,
        editable=False,
        verbose_name="Costo promedio (PMP)",
    )
    ultimo_costo_compra = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        editable=False,
        verbose_name="Último costo de compra",
    )
    fecha_actualizacion_precio = models.DateField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Fecha actualización de precio",
    )

    # Compras cambia este precio al confirmar una factura que indica un valor nuevo.
    precio_lista = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, editable=False)

    activo = models.BooleanField(default=True, db_default=True)

    # Corresponde a la columna "estado" existente en Neon.
    estado_registrado = models.CharField(
        max_length=50,
        db_column="estado",
        editable=False,
    )

    mongodb_especificaciones_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        editable=False,
    )

    # Declara las opciones que Django usa para construir el modelo o formulario de Articulo.
    class Meta:
        db_table = "bodega_articulo"
        verbose_name = "Insumo"
        verbose_name_plural = "Insumos"
        constraints = [
            models.CheckConstraint(
                name="articulo_comprometido_no_supera_stock",
                **{PARAMETRO_CONDICION: Q(stock_comprometido__lte=F("stock_fisico"))},
            ),
        ]

    # Compara las existencias con el umbral critico que activa las alertas del articulo.
    @property
    def es_stock_critico(self):
        return self.stock_fisico <= self.stock_critico

    # Comprueba si las existencias fisicas alcanzan para la cantidad solicitada.
    def hay_stock(self, cantidad=1):
        return self.stock_fisico >= cantidad

    # Descuenta las unidades comprometidas del stock fisico para conocer lo que puede salir.
    @property
    def stock_disponible(self):
        return max(0, self.stock_fisico - self.stock_comprometido)

    # Centraliza la consulta del nivel critico para los consumidores del modelo.
    def verificar_nivel_critico(self):
        return self.es_stock_critico

    # Ajusta el saldo en memoria y valida sus limites; el llamador debe guardar el modelo.
    def actualizar_stock(self, delta):
        nuevo_stock = self.stock_fisico + delta
        if nuevo_stock < 0:
            raise ValidationError("El stock físico no puede quedar negativo.")
        if nuevo_stock < self.stock_comprometido:
            raise ValidationError("El stock físico no puede quedar bajo el stock comprometido.")
        self.stock_fisico = nuevo_stock

    def actualizar_precio(self, costo_unitario_neto, cantidad_ingresada=0, fecha=None, revalorizar=False):
        """Actualiza el costo promedio ponderado (PMP) y el último costo de compra."""
        costo = Decimal(costo_unitario_neto)
        if cantidad_ingresada > 0 and revalorizar:
            if self.stock_fisico > 0:
                cantidad_revalorizada = min(cantidad_ingresada, self.stock_fisico)
                stock_no_revalorizado = self.stock_fisico - cantidad_revalorizada
                valor_actualizado = (
                    Decimal(stock_no_revalorizado) * Decimal(self.costo_promedio or 0)
                    + Decimal(cantidad_revalorizada) * costo
                )
                if valor_actualizado < 0:
                    raise ValidationError("La revalorización no puede dejar un costo promedio negativo.")
                self.costo_promedio = (valor_actualizado / Decimal(self.stock_fisico)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP,
                )
        elif cantidad_ingresada > 0:
            stock_previo = max(0, self.stock_fisico - cantidad_ingresada)
            base_anterior = Decimal(stock_previo) * Decimal(self.costo_promedio or 0)
            nuevo_total = base_anterior + Decimal(cantidad_ingresada) * costo
            if self.stock_fisico > 0:
                self.costo_promedio = (nuevo_total / Decimal(self.stock_fisico)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            else:
                self.costo_promedio = costo.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif not self.costo_promedio:
            self.costo_promedio = costo.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.ultimo_costo_compra = costo.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.fecha_actualizacion_precio = fecha or timezone.localdate()

    @property
    def es_stock_bajo(self):
        # Al llegar al mínimo conviene reponer. Si el saldo ya es crítico, se usa la alerta más urgente.
        return self.stock_critico < self.stock_fisico <= self.stock_minimo

    # Clasifica el nivel de inventario para mostrar una etiqueta coherente en la interfaz.
    @property
    def estado(self):
        if self.es_stock_critico:
            return "Stock Crítico"
        if self.es_stock_bajo:
            return "Stock Bajo"
        return "Stock Normal"

    # Actualiza la etiqueta de stock al guardar, incluso cuando se persisten solo algunos campos.
    def save(self, *args, **kwargs):
        self.estado_registrado = self.estado

        campos = kwargs.get("update_fields")

        if campos is not None:
            # Los movimientos suelen guardar solo el saldo. Incluimos el estado para que quede actualizado.
            campos = set(campos)

            if campos:
                campos.add("estado_registrado")
                kwargs["update_fields"] = campos

        return super().save(*args, **kwargs)

    # Devuelve la etiqueta legible del registro para listados y selectores de Django.
    def __str__(self):
        return f"{self.sku} - {self.descripcion}"


# Relaciona el destino de los materiales con su estado operativo, presupuesto y costo acumulado.
class Obra(models.Model):
    # Enumera valores persistidos y etiquetas visibles; otras reglas comparan estos codigos.
    class TipoServicio(models.TextChoices):
        PROYECTO = "PROYECTO", "Proyecto"
        MANTENCION = "MANTENCION", "Mantención"
        CLIMATIZACION = "CLIMATIZACION", "Climatización"
        ELECTRICO = "ELECTRICO", "Proyecto eléctrico"
        EMERGENCIA = "EMERGENCIA", "Emergencia"
        GARANTIA = "GARANTIA", "Garantía"
        REPUESTOS = "REPUESTOS", "Venta de repuestos"
        MEJORAS = "MEJORAS", "Mejoras"

    # Enumera valores persistidos y etiquetas visibles; otras reglas comparan estos codigos.
    class EstadoObra(models.TextChoices):
        ACTIVA = "ACTIVA", "Activa"
        EN_PROCESO = "EN_PROCESO", "En proceso"
        FINALIZADA = "FINALIZADA", "Finalizada"
        SUSPENDIDA = "SUSPENDIDA", "Suspendida"
        CANCELADA = "CANCELADA", "Cancelada"

    nombre = models.CharField(max_length=200)
    latitud = models.FloatField(null=True, blank=True)
    longitud = models.FloatField(null=True, blank=True)
    estado = models.CharField(max_length=20, choices=EstadoObra.choices, default=EstadoObra.ACTIVA)
    presupuesto_asignado = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    numero_presupuesto = models.CharField("número de presupuesto", max_length=50, blank=True, db_default="")
    fecha_creacion = models.DateField("fecha de creación", default=timezone.localdate, null=True, blank=True)
    tipo_servicio = models.CharField(
        "tipo de servicio", max_length=30, choices=TipoServicio.choices, blank=True, db_default="",
    )
    costo_materiales = models.DecimalField(
        "costo de materiales", max_digits=14, decimal_places=2, default=0, db_default=0,
    )
    tecnico_responsable = models.CharField("técnico responsable", max_length=200, blank=True, db_default="")
    supervisor_responsable = models.CharField("supervisor responsable", max_length=200, blank=True, db_default="")
    cliente = models.ForeignKey("compras.EntidadComercial", on_delete=models.PROTECT, null=True, blank=True)

    # Acumula el costo del movimiento en la obra usando importes decimales.
    def sumar_costo_materiales(self, monto):
        if monto is not None:
            self.costo_materiales = Decimal(self.costo_materiales or 0) + Decimal(monto)

    # Expone el presupuesto asignado con el nombre usado por los consumidores de la obra.
    @property
    def presupuesto(self):
        return self.presupuesto_asignado

    # Expone el costo de materiales registrado para comparar el consumo de la obra.
    @property
    def costo_acumulado(self):
        return self.costo_materiales

    # Comprueba las condiciones de la obra antes de permitir cambiarla a finalizada.
    def puede_finalizar(self) -> bool:
        return not self.despachos.filter(
            estado="PENDIENTE_FIRMA",
            tipo_movimiento__iexact="DESPACHO",
        ).exists()

    # Devuelve la etiqueta legible del registro para listados y selectores de Django.
    def __str__(self):
        return self.nombre


class RegistroInalterable(models.Model):
    # Cardex y bitácora comparten esta protección en los métodos de instancia.
    # Los triggers de la migración 0006 también protegen las escrituras directas en SQL.
    class Meta:
        abstract = True

    # Permite insertar el registro, pero rechaza guardar cambios sobre uno que ya existe.
    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError(f"{self.nombre_registro} no permite modificaciones.")
        return super().save(*args, **kwargs)

    # Impide el borrado del historial desde el modelo; la base de datos agrega otra barrera.
    def delete(self, *args, **kwargs):
        raise ValueError(f"{self.nombre_registro} no permite eliminaciones.")


# Representa un movimiento historico de inventario que se conserva sin edicion ni borrado.
class MovimientoCardex(RegistroInalterable):
    # Enumera valores persistidos y etiquetas visibles; otras reglas comparan estos codigos.
    class Tipo(models.TextChoices):
        INGRESO = "INGRESO", "Ingreso"
        DESPACHO = "DESPACHO", "Despacho"
        MERMA = "MERMA", "Merma"
        DEVOLUCION = "DEVOLUCION", "Devolución"
        AJUSTE = "AJUSTE", "Ajuste"
        REVERSA = "REVERSA", "Reversa"
        USO_INTERNO = "USO_INTERNO", "Uso interno"
        CAMBIO = "CAMBIO", "Cambio de artículo"

    nombre_registro = "El movimiento del Cardex"

    tipo = models.CharField(max_length=15, choices=Tipo.choices)
    cantidad = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    articulo = models.ForeignKey(Articulo, on_delete=models.PROTECT)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    obra = models.ForeignKey(Obra, on_delete=models.PROTECT, null=True, blank=True)
    proveedor = models.ForeignKey("compras.EntidadComercial", on_delete=models.PROTECT, null=True, blank=True)
    despacho = models.ForeignKey(
        "despachos.Despacho",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="movimientos_cardex",
    )
    conteo_origen = models.ForeignKey("ConteoInventario", on_delete=models.PROTECT, null=True, blank=True)
    fecha_hora = models.DateTimeField(auto_now_add=True)
    # Guarda una foto del saldo después del movimiento para consultar el historial.
    stock_resultante = models.PositiveIntegerField()
    costo_unitario = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    justificacion = models.TextField(null=True, blank=True)
    documento_referencia = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        # La base valida cantidad y tipo aunque la escritura omita la validación del modelo.
        constraints = [
            models.CheckConstraint(
                name="cardex_cantidad_positiva",
                **{PARAMETRO_CONDICION: models.Q(cantidad__gt=0)},
            ),
            models.CheckConstraint(
                name="cardex_tipo_valido",
                **{PARAMETRO_CONDICION: models.Q(
                    tipo__in=[
                        "INGRESO", "DESPACHO", "MERMA", "DEVOLUCION",
                        "AJUSTE", "REVERSA", "USO_INTERNO", "CAMBIO",
                    ]
                )},
            ),
            models.CheckConstraint(
                name="cardex_egreso_justificado",
                **{PARAMETRO_CONDICION: (
                    ~models.Q(tipo__in=["MERMA", "DEVOLUCION"])
                    | models.Q(justificacion__isnull=False, justificacion__regex=r"\S")
                )},
            ),
            models.CheckConstraint(
                name="cardex_proveedor_devolucion",
                **{PARAMETRO_CONDICION: (
                    ~models.Q(tipo="DEVOLUCION") | models.Q(proveedor__isnull=False)
                )},
            ),
        ]

    # Valida la coherencia entre los campos antes de aceptar los datos de MovimientoCardex.
    def clean(self):
        super().clean()
        if self.tipo in (self.Tipo.MERMA, self.Tipo.DEVOLUCION) and not (self.justificacion or "").strip():
            raise ValidationError({"justificacion": "Ingresa el motivo del egreso."})
        if self.tipo == self.Tipo.DEVOLUCION and self.proveedor_id is None:
            raise ValidationError({"proveedor": "Selecciona el proveedor de la devolución."})


# Cola SQL de documentos pendientes de enviar a MongoDB; permite recuperarse de fallos de conexion.
class EnvioCardex(models.Model):
    movimiento = models.OneToOneField(MovimientoCardex, on_delete=models.PROTECT, primary_key=True)
    documento = models.TextField()
    intentos = models.PositiveIntegerField(default=0)
    proximo_intento = models.DateTimeField(db_index=True)


# Conserva responsable, fecha y cambios registrados para revisar operaciones sensibles.
class BitacoraAuditoria(RegistroInalterable):
    nombre_registro = "La bitácora"

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )

    accion = models.CharField(max_length=50)
    entidad = models.CharField(max_length=100)
    id_registro = models.PositiveBigIntegerField()

    valor_anterior = models.JSONField(
        null=True,
        blank=True,
    )

    valor_nuevo = models.JSONField(
        null=True,
        blank=True,
    )

    detalle = models.TextField(blank=True)

    fecha_hora = models.DateTimeField(
        auto_now_add=True,
    )


# Agrupa una medicion fisica de inventario sin reemplazar el historial de movimientos.
class ConteoInventario(models.Model):
    # Enumera valores persistidos y etiquetas visibles; otras reglas comparan estos codigos.
    class Estado(models.TextChoices):
        EN_PROCESO = "EN_PROCESO", "En proceso"
        FINALIZADO = "FINALIZADO", "Finalizado"

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    fecha_hora = models.DateTimeField(auto_now_add=True)
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.FINALIZADO, db_default="FINALIZADO")
    observacion = models.TextField(blank=True)

    # Prepara las diferencias entre lo contado y el saldo registrado en el inventario.
    def procesar_discrepancias(self):
        return self.detalles.filter(~Q(stock_fisico=F("stock_sistema")))


# Conserva el saldo teorico observado junto con las unidades realmente contadas.
class DetalleConteoInventario(models.Model):
    conteo = models.ForeignKey(ConteoInventario, related_name="detalles", on_delete=models.PROTECT)
    articulo = models.ForeignKey(Articulo, on_delete=models.PROTECT)
    stock_sistema = models.PositiveIntegerField()
    stock_fisico = models.PositiveIntegerField()

    # Declara las opciones que Django usa para construir el modelo o formulario de DetalleConteoInventario.
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["conteo", "articulo"], name="conteo_articulo_unico"),
        ]

    # Calcula unidades contadas menos unidades teoricas; el signo determina el sentido del ajuste.
    @property
    def diferencia(self):
        return self.stock_fisico - self.stock_sistema


# Vincula una diferencia contada con su ajuste para impedir aplicarla mas de una vez.
class RegularizacionConteo(RegistroInalterable):
    nombre_registro = "La regularización del conteo"
    detalle = models.OneToOneField(DetalleConteoInventario, on_delete=models.PROTECT, related_name="regularizacion")
    movimiento = models.OneToOneField(MovimientoCardex, on_delete=models.PROTECT, related_name="regularizacion")


# Relaciona el movimiento original con la compensacion, sin modificar el registro anterior.
class CorreccionMovimiento(RegistroInalterable):
    nombre_registro = "La corrección del movimiento"
    original = models.OneToOneField(MovimientoCardex, on_delete=models.PROTECT, related_name="correccion")
    compensacion = models.OneToOneField(MovimientoCardex, on_delete=models.PROTECT, related_name="correccion_origen")
    cantidad_correcta = models.PositiveIntegerField()
