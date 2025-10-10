from decimal import Decimal, ROUND_HALF_UP
import json

from django.urls import reverse
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction, models
from django.db.models import Q, F, OuterRef, Subquery, DateTimeField
from django.views.decorators.http import require_POST, require_http_methods
from django.utils.safestring import mark_safe
from django.core.serializers.json import DjangoJSONEncoder
from django.http import JsonResponse
from datetime import datetime, date, time, timedelta
from django.utils import timezone
from django.db.models.functions import Coalesce

from .models import Pedido, PedidoEstados, PedidoItem, PedidoAdjunto, PedidoHistorial 
from .forms import (
    PedidoForm,
    PedidoEstadoForm,
    PedidoItemFormSetCreate,
    PedidoItemFormSetEdit,
)
from core.models import Producto

# -----------------------
# Helpers / Filtros
# -----------------------

def _parse_iso_date(s: str) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except Exception:
        return None

def _base_qs(request):
    """
    QS base con filtros globales (q, fechas) pero SIN filtrar por estado.
    Esto se usa para KPIs y como base de la tabla.
    """
    qs = Pedido.objects.select_related("cliente")

    # --- Texto libre: número y cliente ---
    q_raw = (request.GET.get("q") or "").strip()
    if q_raw:
        # Limpia "#123" -> "123"
        digits = "".join(ch for ch in q_raw if ch.isdigit())
        campo_numero = Pedido._meta.get_field("numero")
        q_block = Q(cliente__nombre__icontains=q_raw)

        # Si es IntegerField: busca por igualdad numérica (si hay dígitos)
        # Si es CharField: permite icontains del texto original y/o de los dígitos
        if isinstance(campo_numero, models.IntegerField):
            if digits:
                try:
                    q_block |= Q(numero=int(digits))
                except ValueError:
                    pass
        else:
            # CharField / Text-like
            q_block |= Q(numero__icontains=q_raw)
            if digits:
                q_block |= Q(numero__icontains=digits)

        qs = qs.filter(q_block)

    # --- Fechas inclusivas con TZ local (America/Santiago) ---
    desde_str = (request.GET.get("desde") or "").strip()
    hasta_str = (request.GET.get("hasta") or "").strip()

    d = _parse_iso_date(desde_str)
    h = _parse_iso_date(hasta_str)

    tz = timezone.get_current_timezone()  # debería ser America/Santiago en settings

    if d:
        start_dt = timezone.make_aware(datetime.combine(d, time.min), tz)
        qs = qs.filter(fecha_creado__gte=start_dt)

    if h:
        # Inclusivo hasta el día 'h': usamos < (h + 1 día) 00:00
        end_dt = timezone.make_aware(datetime.combine(h + timedelta(days=1), time.min), tz)
        qs = qs.filter(fecha_creado__lt=end_dt)

    return qs


# -----------------------
# Listado principal
# -----------------------

def pedidos_view(request):
    # 1) QS base (solo q/fechas)
    qs_base = _base_qs(request)

    # KPIs SIEMPRE calculados sobre qs_base (no aplicar 'estado' aquí)
    kpi_recepcion   = qs_base.filter(estado__in=["recibido", "factura"]).count()
    kpi_preparacion = qs_base.filter(estado="armado").count()
    kpi_en_ruta     = qs_base.filter(estado="en_ruta").count()
    kpi_finalizados = qs_base.filter(estado__in=["entregado", "cancelado"]).count()

    # 2) QS de la TABLA: aquí sí aplicamos 'estado' si viene
    estado = (request.GET.get("estado") or "").strip().lower()
    grupos = {
        "recepcion":   {"recibido", "factura"},
        "preparacion": {"armado"},
        "en_ruta":     {"en_ruta"},
        "finalizados": {"entregado", "cancelado"},
    }
    if estado in grupos:
        qs_tabla = qs_base.filter(estado__in=grupos[estado])
    elif estado:
        qs_tabla = qs_base.filter(estado=estado)
    else:
        qs_tabla = qs_base

    # Performance para la mini-lista de productos en la tabla
    qs_tabla = qs_tabla.prefetch_related("items__producto__unidad")

    paginator = Paginator(qs_tabla, 15)
    page_obj = paginator.get_page(request.GET.get("page"))

    # Form + formset para MODAL CREAR
    form_crear = PedidoForm()
    formset_crear = PedidoItemFormSetCreate(prefix="items")

    # JSON con unidades y precio de productos
    productos_data = list(Producto.objects.select_related("unidad").values(
        "id", "nombre", "sku", "precio", "unidad__nombre", "unidad__cantidad"
    ))
    productos_json = mark_safe(json.dumps(productos_data, ensure_ascii=False, cls=DjangoJSONEncoder))

    return render(request, "pedidos/pedidos.html", {
        "pedidos": page_obj.object_list,
        "page_obj": page_obj,
        "kpi_recepcion": kpi_recepcion,
        "kpi_preparacion": kpi_preparacion,
        "kpi_en_ruta": kpi_en_ruta,
        "kpi_finalizados": kpi_finalizados,
        "form_crear": form_crear,
        "formset_crear": formset_crear,
        "productos_json": productos_json,
    })


# -----------------------
# Crear
# -----------------------

@transaction.atomic
def pedido_crear(request):
    if request.method != "POST":
        return redirect("pedidos")

    form = PedidoForm(request.POST)
    # instance=Pedido() para que el formset tenga parent aunque sea nuevo
    formset = PedidoItemFormSetCreate(request.POST, prefix="items", instance=Pedido())

    if form.is_valid() and formset.is_valid():
        pedido = form.save()
        formset.instance = pedido
        items = formset.save(commit=False)

        # fallback de precio a precio del producto, redondeado entero
        prod_precio_map = {p.id: p.precio or 0 for p in Producto.objects.all()}
        for it in items:
            if not it.precio_unitario or it.precio_unitario == 0:
                base = prod_precio_map.get(it.producto_id, 0) or 0
                it.precio_unitario = Decimal(base).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            it.save()

        # Adjuntos múltiples (opcionales)
        for f in request.FILES.getlist("adjuntos"):
            PedidoAdjunto.objects.create(pedido=pedido, archivo=f, nombre=f.name)

        pedido.recalc_monto()
        messages.success(request, f"Pedido {pedido.numero} creado.")
    else:
        messages.error(request, "Revisa los errores del formulario.")

    return redirect("pedidos")


# -----------------------
# Detalle (página) + Modal (partial)
# -----------------------

def pedido_detalle(request, pk):
    pedido = get_object_or_404(Pedido, pk=pk)
    estado_form = PedidoEstadoForm(pedido=pedido, instance=pedido)
    return render(request, "pedidos/pedido_detalle.html", {"pedido": pedido, "estado_form": estado_form})


def pedido_detalle_modal(request, pk):
    pedido = get_object_or_404(
        Pedido.objects.select_related("cliente")
        .prefetch_related("items__producto__unidad", "adjuntos", "historial"),
        pk=pk
    )

    # Precalcular adjuntos seguros (no usar .url en el template directamente)
    adjuntos_safe = []
    IMG_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif")

    for a in pedido.adjuntos.all():
        has_file = bool(a.archivo and getattr(a.archivo, "name", None))
        url = None
        if has_file:
            try:
                url = a.archivo.url
            except Exception:
                url = None

        nombre_archivo = None
        if has_file:
            nombre_archivo = a.archivo.name.rsplit("/", 1)[-1]

        name = a.nombre or (nombre_archivo or "Adjunto")
        lower_name = (nombre_archivo or "").lower()

        is_image = lower_name.endswith(IMG_EXTS)
        adjuntos_safe.append({
            "url": url,           # None si no disponible
            "name": name,         # nombre legible
            "is_image": is_image, # booleana
            "fecha": a.subido_en, # datetime
        })

    return render(request, "pedidos/_pedido_modal_detalle.html", {
        "pedido": pedido,
        "adjuntos": adjuntos_safe,
    })


# -----------------------
# Editar
# -----------------------

@transaction.atomic
def pedido_editar(request, pk):
    pedido = get_object_or_404(Pedido, pk=pk)

    if request.method == "POST":
        original_estado = pedido.estado
        form = PedidoForm(request.POST, instance=pedido)
        formset = PedidoItemFormSetEdit(request.POST, instance=pedido, prefix="items")

        if form.is_valid() and formset.is_valid():
            pedido = form.save()
            items = formset.save(commit=False)

            # Crear/actualizar ítems (fallback precio entero desde Producto)
            prod_precio_map = {p.id: p.precio or 0 for p in Producto.objects.all()}
            for it in items:
                if not it.precio_unitario or it.precio_unitario == 0:
                    base = prod_precio_map.get(it.producto_id, 0) or 0
                    it.precio_unitario = Decimal(base).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                it.save()

            # Eliminar los marcados
            for it in formset.deleted_objects:
                it.delete()

            # Adjuntos nuevos (opcionales)
            for f in request.FILES.getlist("adjuntos"):
                PedidoAdjunto.objects.create(pedido=pedido, archivo=f, nombre=f.name)

            # Validar transición de estado
            nuevo_estado = pedido.estado
            if original_estado != nuevo_estado and not pedido.can_change_to(nuevo_estado):
                transaction.set_rollback(True)
                messages.error(request, f"No puedes pasar de {original_estado} a {nuevo_estado}.")
            else:
                if original_estado != nuevo_estado:
                    # Si tu change_estado no acepta actor, el try/except lo maneja
                    try:
                        pedido.change_estado(nuevo_estado, actor=request.user, nota="Cambio desde edición")
                    except TypeError:
                        pedido.change_estado(nuevo_estado, nota="Cambio desde edición")

                pedido.recalc_monto()
                messages.success(request, f"Pedido {pedido.numero} actualizado.")
                return redirect("pedidos")
        else:
            messages.error(request, "Revisa los errores del formulario.")
    else:
        form = PedidoForm(instance=pedido)
        formset = PedidoItemFormSetEdit(instance=pedido, prefix="items")

    # JSON para unidad/precio en el JS (igual que en crear)
    productos_data = list(
        Producto.objects.select_related("unidad").values(
            "id", "nombre", "sku", "precio", "unidad__nombre", "unidad__cantidad"
        )
    )
    productos_json = mark_safe(json.dumps(productos_data, ensure_ascii=False, cls=DjangoJSONEncoder))

    return render(request, "pedidos/pedido_form.html", {
        "form": form,
        "formset": formset,
        "pedido": pedido,
        "productos_json": productos_json,
        "modo": "editar",
    })


@require_http_methods(["GET", "POST"])
@transaction.atomic
def pedido_editar_modal(request, pk):
    pedido = get_object_or_404(Pedido, pk=pk)

    # JSON productos para el JS (unidad + precio)
    productos_data = list(
        Producto.objects.select_related("unidad").values(
            "id", "nombre", "sku", "precio", "unidad__nombre", "unidad__cantidad"
        )
    )
    productos_json = mark_safe(json.dumps(productos_data, ensure_ascii=False, cls=DjangoJSONEncoder))

    if request.method == "GET":
        form = PedidoForm(instance=pedido)
        formset = PedidoItemFormSetEdit(instance=pedido, prefix="items")
        return render(request, "pedidos/_pedido_modal_editar.html", {
            "pedido": pedido,
            "form": form,
            "formset": formset,
            "productos_json": productos_json,
        })

    # POST (guardar)
    form = PedidoForm(request.POST, instance=pedido)
    formset = PedidoItemFormSetEdit(request.POST, instance=pedido, prefix="items")

    if form.is_valid() and formset.is_valid():
        original_estado = pedido.estado
        pedido = form.save()
        items = formset.save(commit=False)

        # Fallback de precio a precio de producto (entero)
        prod_precio_map = {p.id: p.precio or 0 for p in Producto.objects.all()}
        for it in items:
            if not it.precio_unitario or it.precio_unitario == 0:
                base = prod_precio_map.get(it.producto_id, 0) or 0
                it.precio_unitario = Decimal(base).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            it.save()
        for it in formset.deleted_objects:
            it.delete()

        # Adjuntos nuevos (opcionales)
        for f in request.FILES.getlist("adjuntos"):
            PedidoAdjunto.objects.create(pedido=pedido, archivo=f, nombre=f.name)

        # Validar transición
        nuevo_estado = pedido.estado
        if original_estado != nuevo_estado and not pedido.can_change_to(nuevo_estado):
            transaction.set_rollback(True)
            return JsonResponse({"ok": False, "message": f"No puedes pasar de {original_estado} a {nuevo_estado}."}, status=400)

        if original_estado != nuevo_estado:
            try:
                pedido.change_estado(nuevo_estado, actor=request.user, nota="Cambio desde edición (modal)")
            except TypeError:
                pedido.change_estado(nuevo_estado, nota="Cambio desde edición (modal)")

        pedido.recalc_monto()
        return JsonResponse({"ok": True, "message": f"Pedido {pedido.numero} actualizado."})

    # Si hay errores, devolvemos el HTML del formulario con errores para re-renderizar dentro del modal
    html = render(request, "pedidos/_pedido_modal_editar.html", {
        "pedido": pedido,
        "form": form,
        "formset": formset,
        "productos_json": productos_json,
    }).content.decode("utf-8")
    return JsonResponse({"ok": False, "html": html}, status=400)


# -----------------------
# Eliminar + Cambiar estado
# -----------------------

@require_POST
def pedido_eliminar(request, pk):
    pedido = get_object_or_404(Pedido, pk=pk)
    numero = pedido.numero
    pedido.delete()
    messages.success(request, f"Pedido {numero} eliminado.")
    return redirect("pedidos")


@require_POST
def pedido_cambiar_estado(request, pk):
    pedido = get_object_or_404(Pedido, pk=pk)
    next_url = request.POST.get("next") or request.META.get("HTTP_REFERER") or reverse("pedidos")

    form = PedidoEstadoForm(request.POST, pedido=pedido, instance=pedido)
    if form.is_valid():
        nuevo = form.cleaned_data["estado"]
        try:
            pedido.change_estado(nuevo, nota="Cambio rápido")
            messages.success(request, f"Estado del pedido {pedido.numero} cambiado a {pedido.get_estado_display()}.")
        except Exception as e:
            messages.error(request, str(e))
    else:
        messages.error(request, "Transición de estado no válida.")

    return redirect(next_url)


# -----------------------
# PANTALLA
# -----------------------

def pantalla_pedidos(request):
    # Última vez que el pedido entró a su estado ACTUAL:
    #   comparamos Pedido.estado (OuterRef) con historial.estado_nuevo
    last_state_dt = (
        PedidoHistorial.objects
        .filter(pedido_id=OuterRef("pk"), estado_nuevo=OuterRef("estado"))
        .order_by("-fecha")
        .values("fecha")[:1]
    )

    base_qs = (
        Pedido.objects
        .select_related("cliente")
        .only("id", "numero", "estado", "fecha_creado", "cliente__nombre")
        # estado_ts = última vez que entró a ese estado (o fecha_creado si no hay historial)
        .annotate(
            estado_ts=Coalesce(
                Subquery(last_state_dt, output_field=DateTimeField()),
                F("fecha_creado"),
            )
        )
        .order_by("-fecha_creado")
    )

    recepcion_qs   = base_qs.filter(estado=PedidoEstados.RECIBIDO)[:50]
    facturado_qs   = base_qs.filter(estado=PedidoEstados.FACTURA)[:50]
    preparacion_qs = base_qs.filter(estado=PedidoEstados.ARMADO)[:50]
    en_ruta_qs     = base_qs.filter(estado=PedidoEstados.EN_RUTA)[:50]

    entregado_count = base_qs.filter(estado=PedidoEstados.ENTREGADO).count()
    cancelado_count = base_qs.filter(estado=PedidoEstados.CANCELADO).count()

    context = {
        "now": timezone.now(),
        "recepcion": recepcion_qs,
        "facturado": facturado_qs,
        "preparacion": preparacion_qs,
        "en_ruta": en_ruta_qs,
        "counts": {
            "recepcion": recepcion_qs.count(),
            "facturado": facturado_qs.count(),
            "preparacion": preparacion_qs.count(),
            "en_ruta": en_ruta_qs.count(),
            "entregado": entregado_count,
            "cancelado": cancelado_count,
        },
    }
    return render(request, "pedidos/pantalla.html", context)