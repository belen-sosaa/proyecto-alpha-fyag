import json

from django import forms

from apps.bodega.models import Articulo
from apps.catalogo.especificaciones import validar_caracteristicas


# Adapta la presentacion del JSON tecnico dentro del formulario del articulo.
class EspecificacionesJSONField(forms.JSONField):
    # Presenta el JSON en el formulario de forma legible sin cambiar el valor almacenado.
    def prepare_value(self, value):
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False, indent=2)
        return super().prepare_value(value)


# Define los campos y validaciones que se aceptan en ArticuloForm.
class ArticuloForm(forms.ModelForm):
    stock_disponible = forms.IntegerField(label="Stock disponible", required=False, disabled=True)
    stock_comprometido = forms.IntegerField(
        label="Stock comprometido", min_value=0, required=False, initial=0,
    )

    # El alta desde Bodega incluye el stock inicial junto con la identificación del insumo.
    class Meta:
        model = Articulo
        fields = [
            "sku", "codigo_barras", "descripcion", "categoria", "unidad_medida",
            "ubicacion_fisica", "numero_bodega", "sector_bodega", "stock_fisico",
            "stock_comprometido", "stock_disponible", "stock_minimo", "stock_critico",
        ]

    # Inicializa ArticuloForm con los datos y opciones necesarios para esta instancia.
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        stock = self.instance.stock_fisico or 0
        comprometido = self.instance.stock_comprometido or 0
        if self.is_bound:
            try:
                stock = int(self.data.get("stock_fisico", stock))
            except (TypeError, ValueError):
                pass
            try:
                comprometido = int(self.data.get("stock_comprometido", comprometido))
            except (TypeError, ValueError):
                pass
        self.initial["stock_disponible"] = max(0, stock - comprometido)

    # Normaliza el codigo interno y comprueba su unicidad antes de guardar el articulo.
    def clean_sku(self):
        sku = self.cleaned_data["sku"].strip().upper()
        existentes = Articulo.objects.filter(sku__iexact=sku)
        if self.instance.pk:
            existentes = existentes.exclude(pk=self.instance.pk)
        if existentes.exists():
            raise forms.ValidationError("Artículo ya registrado")
        return sku

    def clean_codigo_barras(self):
        # El código leído o escrito se guarda como texto para conservar los ceros iniciales.
        codigo = self.cleaned_data.get("codigo_barras")
        codigo = codigo.strip().upper() if codigo else None
        if not codigo:
            return None
        existentes = Articulo.objects.filter(codigo_barras__iexact=codigo)
        if self.instance.pk:
            # Al editar se excluye el propio artículo, para que pueda conservar su código.
            existentes = existentes.exclude(pk=self.instance.pk)
        if existentes.exists():
            raise forms.ValidationError("Artículo ya registrado")
        return codigo

    # Comprueba que las reservas del articulo no superen las existencias admitidas.
    def clean_stock_comprometido(self):
        campo = self.add_prefix("stock_comprometido")
        if self.is_bound and campo not in self.data and self.instance.pk:
            return self.instance.stock_comprometido
        return self.cleaned_data.get("stock_comprometido") or 0

    # Valida la coherencia entre los campos antes de aceptar los datos de ArticuloForm.
    def clean(self):
        datos = super().clean()
        stock = datos.get("stock_fisico", self.instance.stock_fisico or 0)
        comprometido = datos.get("stock_comprometido", self.instance.stock_comprometido or 0)
        if stock is not None and comprometido is not None and comprometido > stock:
            self.add_error("stock_comprometido", "El stock comprometido no puede superar el stock físico.")
        return datos


class ArticuloCatalogoForm(ArticuloForm):
    # Catálogo agrega una ficha opcional de características y deja fuera el stock físico.
    especificaciones = EspecificacionesJSONField(
        required=False,
        label="Especificaciones técnicas",
        widget=forms.Textarea(attrs={
            "rows": 6,
            "placeholder": '{"marca": "Ejemplo", "modelo": "ABC", "voltaje": 220}',
        }),
        help_text="Ingresa un objeto JSON con las características técnicas.",
    )

    # Declara las opciones que Django usa para construir el modelo o formulario de ArticuloCatalogoForm.
    class Meta(ArticuloForm.Meta):
        fields = [
            "sku", "codigo_barras", "descripcion", "categoria", "unidad_medida",
            "ubicacion_fisica", "numero_bodega", "sector_bodega", "stock_comprometido",
            "stock_disponible", "stock_minimo", "stock_critico",
        ]

    # Valida la ficha tecnica JSON antes de enviarla al almacenamiento documental.
    def clean_especificaciones(self):
        datos = self.cleaned_data.get("especificaciones")
        if datos is not None:
            try:
                validar_caracteristicas(datos)
            except ValueError as error:
                raise forms.ValidationError(str(error)) from error
        return datos

    # Valida la coherencia entre los campos antes de aceptar los datos de ArticuloCatalogoForm.
    def clean(self):
        datos = super().clean()
        minimo = datos.get("stock_minimo")
        critico = datos.get("stock_critico")
        # El umbral crítico debe quedar dentro del mínimo configurado para el mismo insumo.
        if minimo is not None and critico is not None and critico > minimo:
            self.add_error("stock_critico", "El stock crítico no puede superar al stock mínimo.")
        return datos
