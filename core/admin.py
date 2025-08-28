from django.contrib import admin
from .models import (
    Categoria, Producto, Rol, Usuario,
    Region, Comuna, Cliente, Sucursal,
    Reposicion, ReposicionProducto
)

# ----------------------------
# Catálogos
# ----------------------------
@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ("nombre",)
    search_fields = ("nombre",)

@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    list_display = ("nombre", "sku", "stock", "stock_minimo", "stock_maximo", "activo", "categoria")
    list_filter = ("activo", "categoria")
    search_fields = ("nombre", "sku")
    autocomplete_fields = ("categoria",)

@admin.register(Rol)
class RolAdmin(admin.ModelAdmin):
    list_display = ("nombre",)
    search_fields = ("nombre",)

@admin.register(Usuario)
class UsuarioAdmin(admin.ModelAdmin):
    list_display = ("nombre", "correo", "telefono", "rol", "tipo_vinculo", "activo")
    list_filter = ("rol", "tipo_vinculo", "activo")
    search_fields = ("nombre", "correo", "telefono")
    autocomplete_fields = ("rol",)

# ----------------------------
# Geografía
# ----------------------------
@admin.register(Region)
class RegionAdmin(admin.ModelAdmin):
    list_display = ("ordinal", "codigo", "nombre")
    ordering = ("ordinal",)
    search_fields = ("nombre", "codigo")

@admin.register(Comuna)
class ComunaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "region")
    list_filter = ("region",)
    search_fields = ("nombre",)
    autocomplete_fields = ("region",)

# ----------------------------
# Clientes y Sucursales
# ----------------------------
class SucursalInline(admin.TabularInline):
    model = Sucursal
    extra = 0
    fields = ("nombre", "region", "comuna", "direccion", "telefono", "email_contacto", "activo")
    autocomplete_fields = ("region", "comuna")

@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    # Cliente ahora solo tiene nombre + flags/fechas
    list_display = ("nombre", "activo", "creado_en")
    list_filter = ("activo",)
    search_fields = ("nombre",)
    inlines = [SucursalInline]

@admin.register(Sucursal)
class SucursalAdmin(admin.ModelAdmin):
    list_display = ("nombre", "cliente", "region", "comuna", "activo")
    list_filter = ("cliente", "region", "comuna", "activo")
    search_fields = ("nombre", "cliente__nombre", "direccion", "telefono", "email_contacto")
    autocomplete_fields = ("cliente", "region", "comuna")

# ----------------------------
# Reposición
# ----------------------------
@admin.register(Reposicion)
class ReposicionAdmin(admin.ModelAdmin):
    # Campos calculados para mostrar cliente/región/comuna desde sucursal
    def cliente_col(self, obj): return obj.sucursal.cliente
    cliente_col.short_description = "Cliente"

    def region_col(self, obj): return obj.sucursal.region
    region_col.short_description = "Región"

    def comuna_col(self, obj): return obj.sucursal.comuna
    comuna_col.short_description = "Comuna"

    list_display = ("id", "fecha", "sucursal", "cliente_col", "region_col", "comuna_col", "reponedor")
    list_filter = ("fecha", "sucursal__cliente", "sucursal__region", "sucursal__comuna")
    search_fields = (
        "sucursal__nombre",
        "sucursal__cliente__nombre",
        "reponedor__nombre",
    )
    date_hierarchy = "fecha"
    autocomplete_fields = ("sucursal", "reponedor")
    # NOTA: Reposicion no tiene creado_en/actualizado_en → no uses readonly_fields con esos nombres

@admin.register(ReposicionProducto)
class ReposicionProductoAdmin(admin.ModelAdmin):
    def cliente_col(self, obj): return obj.reposicion.sucursal.cliente
    cliente_col.short_description = "Cliente"

    list_display = ("id", "reposicion", "producto", "cantidad", "cliente_col")
    list_filter = ("producto", "reposicion__sucursal__cliente")
    search_fields = ("producto__nombre", "reposicion__sucursal__nombre")
    autocomplete_fields = ("reposicion", "producto")
