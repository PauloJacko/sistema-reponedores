# core/urls.py
from django.urls import path
from django.contrib.auth.views import LogoutView

from .views_sucursales_admin import (
    sucursales_admin_view,
    sucursales_reordenar,
)

from .views import (

    login_view, router_dashboard, dashboard, usuarios_view, usuario_delete_view, usuario_edit_view,
    usuario_asignaciones_partial, usuario_sucursales_partial, productos_view, producto_edit_view, producto_delete_view, clientes_view, cliente_crear, cliente_editar, cliente_eliminar,
    sucursal_crear, sucursal_editar, sucursal_eliminar, configuracion_view, categoria_create, categoria_update, categoria_delete, unidad_create, unidad_update, unidad_delete,
    reposicion_view, pagos_view, pagos_historial, bono_create, bono_delete, bono_update, sucursales_por_reponedor, reposicion_operador_view
)

from .views_informes import (
    informes_view,
    informes_reponedor_view,
    informes_reposicion_view, informes_reponedor_excel,
)

urlpatterns = [
    # LOGIN / LOGOUT / ROUTER
    path("login/",  login_view, name="login"),
    path("logout/", LogoutView.as_view(next_page="login"), name="logout"),
    path("router/", router_dashboard, name="router_dashboard"),

    # DASHBOARDS
    path("dashboard/",        dashboard, name="dashboard"),
    path("dashboard/super/",  dashboard, name="dashboard_superuser"),

    # USUARIOS
    path("usuarios/", usuarios_view, name="usuarios"),
    path('usuarios/<int:pk>/eliminar/', usuario_delete_view, name='usuario_eliminar'),
    path('usuarios/<int:pk>/editar/',   usuario_edit_view,  name='usuario_editar'),
    path("usuarios/<int:pk>/asignaciones/partial/", usuario_asignaciones_partial, name="usuario_asignaciones_partial"),
    path("usuarios/<int:pk>/sucursales/partial/",   usuario_sucursales_partial,   name="usuario_sucursales_partial"),

    # PRODUCTOS
    path("productos/", productos_view, name="productos"),
    path("productos/<int:pk>/editar/",   producto_edit_view,   name="producto_editar"),
    path("productos/<int:pk>/eliminar/", producto_delete_view, name="producto_eliminar"),

    # CLIENTES
    path("clientes/", clientes_view, name="clientes"),
    path("clientes/crear/",                cliente_crear,   name="cliente_crear"),
    path("clientes/<int:pk>/editar/",      cliente_editar,  name="cliente_editar"),
    path("clientes/<int:pk>/eliminar/",    cliente_eliminar,name="cliente_eliminar"),

    # SUCURSALES
    path("sucursales/crear/",                sucursal_crear,   name="sucursal_crear"),
    path("sucursales/<int:pk>/editar/",      sucursal_editar,  name="sucursal_editar"),
    path("sucursales/<int:pk>/eliminar/",    sucursal_eliminar,name="sucursal_eliminar"),
    path("sucursales/admin/",                sucursales_admin_view, name="sucursales_admin"),
    path("sucursales/",                      sucursales_admin_view, name="sucursales_admin"),
    path("sucursales/reordenar/",            sucursales_reordenar,  name="sucursales_reordenar"),

    # CONFIGURACIÓN
    path("configuracion/", configuracion_view, name="configuracion"),
    path("configuracion/categorias/crear/",              categoria_create, name="categoria_create"),
    path("configuracion/categorias/<int:pk>/editar/",    categoria_update, name="categoria_update"),
    path("configuracion/categorias/<int:pk>/eliminar/",  categoria_delete, name="categoria_delete"),
    path("configuracion/unidades/crear/",                unidad_create,    name="unidad_create"),
    path("configuracion/unidades/<int:pk>/editar/",      unidad_update,    name="unidad_update"),
    path("configuracion/unidades/<int:pk>/eliminar/",    unidad_delete,    name="unidad_delete"),

    # PAGOS (sin comisión fija en UI; si ya no usas el endpoint, quítalo también del import)
    path("pagos/",                          pagos_view,       name="pagos"),
    path("pagos/<int:usuario_id>/historial/", pagos_historial, name="pagos_historial"),
    path("pagos/bono/crear/",               bono_create,      name="bono_create"),
    path("pagos/bono/<int:pk>/eliminar/",   bono_delete,      name="bono_delete"),
    path("pagos/bono/<int:pk>/editar/",     bono_update,      name="bono_update"),

    # API: sucursales asignadas por reponedor (para el modal de bonos)
    path("pagos/api/sucursales_por_reponedor/", sucursales_por_reponedor, name="api_sucursales_por_reponedor"),

    # INFORMES
    path("informes/",                            informes_view,           name="informes"),
    path("informes/reponedor/<int:usuario_id>/", informes_reponedor_view, name="informes_reponedor"),
    path("informes/reposicion/<int:pk>/",        informes_reposicion_view, name="informes_reposicion"),

    # REPOSICIONES (form en sala)
    path("reposiciones/", reposicion_view, name="reposicion"),
    path("reposiciones/operador/", reposicion_operador_view, name="reposicion_operador"),
    path("informes/reponedor/<int:usuario_id>/excel/", informes_reponedor_excel, name="informes_reponedor_excel"),

    
]

