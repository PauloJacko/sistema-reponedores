from django.urls import path
from . import views
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path("", views.pedidos_view, name="pedidos"),
    path("crear/", views.pedido_crear, name="pedido_crear"),
    path("<int:pk>/", views.pedido_detalle, name="pedido_detalle"),
    path("<int:pk>/editar/", views.pedido_editar, name="pedido_editar"),
    path("<int:pk>/eliminar/", views.pedido_eliminar, name="pedido_eliminar"),
    path("<int:pk>/cambiar-estado/", views.pedido_cambiar_estado, name="pedido_cambiar_estado"),
    path("<int:pk>/modal/", views.pedido_detalle_modal, name="pedido_detalle_modal"),
    path("<int:pk>/editar/modal/", views.pedido_editar_modal, name="pedido_editar_modal"),
    path("pantalla/", views.pantalla_pedidos, name="pedidos_pantalla"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)