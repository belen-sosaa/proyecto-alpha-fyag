from django.db.models import Q

from apps.bodega.models import Articulo


# Aplica los criterios de busqueda al queryset de articulos sin duplicar filtros entre vistas.
def filtrar_insumos(busqueda="", categoria_id="", incluir_inactivos=False):
    insumos = Articulo.objects.select_related("categoria").order_by("sku")
    if not incluir_inactivos:
        insumos = insumos.filter(activo=True)
    if busqueda:
        insumos = insumos.filter(
            Q(sku__icontains=busqueda)
            | Q(descripcion__icontains=busqueda)
            | Q(codigo_barras__icontains=busqueda)
            | Q(ubicacion_fisica__icontains=busqueda)
        )
    if categoria_id:
        insumos = (
            insumos.filter(categoria_id=int(categoria_id))
            if categoria_id.isdecimal() else insumos.none()
        )
    return insumos
