from django.conf import settings
from django.db import models
from django.db.models import Sum


# Representa la entrega preparada, confirmada o anulada y conserva el receptor asignado.
class Despacho(models.Model):
    # Enumera valores persistidos y etiquetas visibles; otras reglas comparan estos codigos.
    class Estado(models.TextChoices):
        PENDIENTE_FIRMA = "PENDIENTE_FIRMA", "Pendiente de firma"
        CONFIRMADO = "CONFIRMADO", "Confirmado"
        ANULADO = "ANULADO", "Anulado"

    articulo = models.ForeignKey("bodega.Articulo", on_delete=models.PROTECT, null=True, blank=True)
    obra = models.ForeignKey("bodega.Obra", on_delete=models.PROTECT, related_name="despachos")
    cantidad = models.IntegerField(null=True, blank=True)
    fecha_despacho = models.DateTimeField(auto_now_add=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    receptor_asignado = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="despachos_asignados",
        on_delete=models.PROTECT,
    )
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE_FIRMA,
    )
    mongodb_id = models.CharField(max_length=100, blank=True, null=True)
    tipo_movimiento = models.CharField(max_length=20, default="DESPACHO")
    numero_presupuesto = models.CharField(max_length=50, blank=True, editable=False, db_default="")
    presupuesto_aplicado = models.DecimalField(max_digits=12, decimal_places=2, null=True, editable=False)
    tecnico_responsable = models.CharField(max_length=200, blank=True, editable=False, db_default="")
    precio_unitario_aplicado = models.DecimalField(max_digits=12, decimal_places=2, null=True, editable=False)

    class Meta:
        # Mantiene la tabla y los despachos creados cuando el modelo pertenecía a bodega.
        db_table = "bodega_despacho"

    # Devuelve la etiqueta legible del registro para listados y selectores de Django.
    def __str__(self):
        articulo = self.articulo.sku if self.articulo_id else "varios artículos"
        return f"Despacho {self.pk} - {articulo}"

    # Calcula el importe registrado del despacho a partir de la cantidad y el precio historico.
    @property
    def valor_aplicado(self):
        if self.precio_unitario_aplicado is not None and self.cantidad is not None:
            return self.cantidad * self.precio_unitario_aplicado
        if self.pk:
            return self.detalles.aggregate(total=Sum("subtotal"))["total"]


# Guarda los articulos de una entrega con sus cantidades e importes historicos.
class DetalleDespacho(models.Model):
    despacho = models.ForeignKey(Despacho, related_name="detalles", on_delete=models.CASCADE)
    articulo = models.ForeignKey("bodega.Articulo", on_delete=models.PROTECT)
    cantidad = models.IntegerField()
    costo_unitario_aplicado = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0)


# Conserva la conformidad del receptor y los trazos usados para reproducir su firma.
class RecepcionDespacho(models.Model):
    despacho = models.OneToOneField(
        Despacho, on_delete=models.PROTECT, related_name="recepcion",
    )
    receptor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    nombre_receptor = models.CharField(max_length=301)
    firma = models.JSONField(editable=False)
    fecha_recepcion = models.DateTimeField(auto_now_add=True)

    # Devuelve la etiqueta legible del registro para listados y selectores de Django.
    def __str__(self):
        return f"Recepción del despacho {self.despacho_id}"
