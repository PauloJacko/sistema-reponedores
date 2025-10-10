# pedidos/admin.py
from django.contrib import admin
from .models import Pedido, PedidoItem, PedidoHistorial, PedidoAdjunto

class PedidoItemInline(admin.TabularInline):
    model = PedidoItem
    extra = 0

class PedidoAdjuntoInline(admin.TabularInline):
    model = PedidoAdjunto
    extra = 0
    fields = ("archivo", "nombre", "subido_en")
    readonly_fields = ("subido_en",)

@admin.register(Pedido)
class PedidoAdmin(admin.ModelAdmin):
    list_display = ("numero", "cliente", "estado", "monto", "fecha_creado")
    list_filter = ("estado", "fecha_creado")
    search_fields = ("numero", "cliente__nombre")
    date_hierarchy = "fecha_creado"
    list_select_related = ("cliente",)
    inlines = [PedidoItemInline, PedidoAdjuntoInline]

@admin.register(PedidoHistorial)
class PedidoHistorialAdmin(admin.ModelAdmin):
    list_display = ("pedido", "estado_anterior", "estado_nuevo", "fecha")
    list_filter = ("estado_anterior", "estado_nuevo", "fecha")
    search_fields = ("pedido__numero",)
    date_hierarchy = "fecha"

@admin.register(PedidoAdjunto)
class PedidoAdjuntoAdmin(admin.ModelAdmin):
    list_display = ("pedido", "nombre", "archivo", "subido_en")
    search_fields = ("pedido__numero", "nombre", "archivo")
    date_hierarchy = "subido_en"
