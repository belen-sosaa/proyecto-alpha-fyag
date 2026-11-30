from django.urls import path

from . import views


app_name = "empleados"
urlpatterns = [
    path("", views.empleados, name="empleados"),
    path("empleados/nuevo/", views.editar_empleado, name="crear"),
    path("empleados/<int:pk>/", views.detalle_empleado, name="detalle"),
    path("empleados/<int:pk>/editar/", views.editar_empleado, name="editar"),
]
