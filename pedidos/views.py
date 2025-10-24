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
from django.core.exceptions import ValidationError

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

def _parse_iso_date(s: str):
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except Exception:
        return None

def _estado_requiere_factura(estado: str) -> bool:
    """
    Estados que requieren tener factura (número y fecha):
    FACTURA, ARMADO, EN_RUTA, ENTREGADO
    """
    return estado in {PedidoEstados.FACTURA, PedidoEstados.ARMADO, PedidoEstados.EN_RUTA, PedidoEstados.ENTREGADO}

def _base_qs(request):
    """
    QS base con filtros globales (q, fechas) pero SIN filtrar por estado.
    Esto se usa para KPIs y como base de la tabla.
    """
    qs = Pedido.objects.select_related("cliente")

    # --- Texto libre: número y cliente ---
    q_raw = (request.GET.get("q") or "").strip()
    if q_raw:
        digits = "".join(ch for ch in q_raw if ch.isdigit())
        campo_numero = Pedido._meta.get_field("numero")
        q_block = Q(cliente__nombre__icontains=q_raw)

        if isinstance(campo_numero, models.IntegerField):
            if digits:
                try:
                    q_block |= Q(numero=int(digits))
                except ValueError:
                    pass
        else:
            q_block |= Q(numero__icontains=q_raw)
            if digits:
                q_block |= Q(numero__icontains=digits)

        qs = qs.filter(q_block)

    # --- Fechas inclusivas con TZ local (America/Santiago) ---
    desde_str = (request.GET.get("desde") or "").strip()
    hasta_str = (request.GET.get("hasta") or "").strip()

    d = _parse_iso_date(desde_str)
    h = _parse_iso_date(hasta_str)
    tz = timezone.get_current_timezone()

    if d:
        start_dt = timezone.make_aware(datetime.combine(d, time.min), tz)
        qs = qs.filter(fecha_creado__gte=start_dt)

    if h:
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
    formset = PedidoItemFormSetCreate(request.POST, prefix="items", instance=Pedido())

    if form.is_valid() and formset.is_valid():
        # Validación extra: si el estado elegido requiere factura, debe venir número (y fecha)
        estado_obj = form.cleaned_data.get("estado") or PedidoEstados.RECIBIDO
        factura_numero = form.cleaned_data.get("factura_numero")
        fecha_factura = form.cleaned_data.get("fecha_factura")

        if _estado_requiere_factura(estado_obj) and not factura_numero:
            messages.error(request, "Debes indicar el número de factura para crear en este estado.")
            return redirect("pedidos")

        pedido = form.save()

        # Si se creó en estado que requiere factura y vino el folio, nos aseguramos de setearlo
        if _estado_requiere_factura(pedido.estado) and factura_numero and not pedido.factura_numero:
            pedido.set_factura(factura_numero, fecha_factura, save=True)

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

    # Precalcular adjuntos seguros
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
            "url": url,
            "name": name,
            "is_image": is_image,
            "fecha": a.subido_en,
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
            # Validación extra por si el usuario cambia estado en el mismo form
            nuevo_estado = form.cleaned_data.get("estado") or pedido.estado
            factura_numero = form.cleaned_data.get("factura_numero")
            fecha_factura = form.cleaned_data.get("fecha_factura")

            if _estado_requiere_factura(nuevo_estado) and not (pedido.factura_numero or factura_numero):
                messages.error(request, "Debes indicar el número de factura antes de avanzar a ese estado.")
                return redirect("pedidos")

            pedido = form.save()

            # Si requiere factura y vino ahora, setearla
            if _estado_requiere_factura(pedido.estado) and factura_numero and not pedido.factura_numero:
                pedido.set_factura(factura_numero, fecha_factura, save=True)

            items = formset.save(commit=False)

            # Crear/actualizar ítems (fallback precio entero desde Producto)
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

            # Validar transición de estado (por si cambió con respecto al original)
            if original_estado != pedido.estado and not pedido.can_change_to(pedido.estado):
                transaction.set_rollback(True)
                messages.error(request, f"No puedes pasar de {original_estado} a {pedido.estado}.")
            else:
                if original_estado != pedido.estado:
                    try:
                        # Pasamos folio si aún no estaba seteado
                        kwargs = {}
                        if _estado_requiere_factura(pedido.estado) and factura_numero and not pedido.factura_numero:
                            kwargs["factura_numero"] = factura_numero
                            kwargs["fecha_factura"] = fecha_factura
                        pedido.change_estado(pedido.estado, nota="Cambio desde edición", **kwargs)
                    except ValidationError as e:
                        transaction.set_rollback(True)
                        messages.error(request, "; ".join(e.messages))
                        return redirect("pedidos")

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

        nuevo_estado = form.cleaned_data.get("estado") or pedido.estado
        factura_numero = form.cleaned_data.get("factura_numero")
        fecha_factura = form.cleaned_data.get("fecha_factura")

        if _estado_requiere_factura(nuevo_estado) and not (pedido.factura_numero or factura_numero):
            return JsonResponse({"ok": False, "message": "Debes indicar el número de factura para este estado."}, status=400)

        pedido = form.save()

        if _estado_requiere_factura(pedido.estado) and factura_numero and not pedido.factura_numero:
            pedido.set_factura(factura_numero, fecha_factura, save=True)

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
        if original_estado != pedido.estado and not pedido.can_change_to(pedido.estado):
            transaction.set_rollback(True)
            return JsonResponse({"ok": False, "message": f"No puedes pasar de {original_estado} a {pedido.estado}."}, status=400)

        if original_estado != pedido.estado:
            try:
                kwargs = {}
                if _estado_requiere_factura(pedido.estado) and factura_numero and not pedido.factura_numero:
                    kwargs["factura_numero"] = factura_numero
                    kwargs["fecha_factura"] = fecha_factura
                pedido.change_estado(pedido.estado, nota="Cambio desde edición (modal)", **kwargs)
            except ValidationError as e:
                transaction.set_rollback(True)
                return JsonResponse({"ok": False, "message": "; ".join(e.messages)}, status=400)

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
        factura_numero = form.cleaned_data.get("factura_numero")
        fecha_factura = form.cleaned_data.get("fecha_factura")

        try:
            kwargs = {}

            if _estado_requiere_factura(nuevo) and factura_numero and not pedido.factura_numero:
                kwargs["factura_numero"] = factura_numero
                kwargs["fecha_factura"] = fecha_factura

            pedido.change_estado(nuevo, nota="Cambio rápido", **kwargs)
            messages.success(request, f"Estado del pedido {pedido.numero} cambiado a {pedido.get_estado_display()}.")

        except ValidationError as e:
            messages.error(request, "; ".join(e.messages))
        except Exception as e:
            messages.error(request, str(e))
    else:
        messages.error(request, "Transición de estado no válida.")

    return redirect(next_url)


# -----------------------
# PANTALLA
# -----------------------

def pantalla_pedidos(request):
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
