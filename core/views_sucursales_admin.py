import json
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import JsonResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.views.decorators.http import require_POST

from .models import Sucursal, Cliente, Region, Comuna

def _order_by(o):
    mapping = {
        "orden": ["orden", "nombre"],
        "nombre": ["nombre"],
        "nombre_desc": ["-nombre"],
        "region": ["region__ordinal", "comuna__nombre", "nombre"],
        "comuna": ["comuna__nombre", "nombre"],
        "activo": ["-activo", "nombre"],
        "recientes": ["-creado_en"],
    }
    return mapping.get(o or "orden", ["orden", "nombre"])

@login_required
def sucursales_admin_view(request):
    cliente_id = request.GET.get("cliente")
    q = (request.GET.get("q") or "").strip()
    o = request.GET.get("o") or "orden"

    qs = Sucursal.objects.select_related("cliente", "region", "comuna")
    if cliente_id:
        qs = qs.filter(cliente_id=cliente_id)

    if q:
        qs = qs.filter(
            Q(nombre__icontains=q) |
            Q(direccion__icontains=q) |
            Q(telefono__icontains=q) |
            Q(email_contacto__icontains=q) |
            Q(comuna__nombre__icontains=q) |
            Q(region__nombre__icontains=q) |
            Q(cliente__nombre__icontains=q)
        )

    qs = qs.order_by(*_order_by(o))

    context = {
        "sucursales": qs,
        "clientes": Cliente.objects.order_by("nombre"),
        "regiones": Region.objects.all(),
        "comunas": Comuna.objects.select_related("region").all(),
        "f_cliente": cliente_id or "",
        "f_q": q,
        "f_o": o,
    }
    return render(request, "core/clientes/sucursales_admin.html", context)

@login_required
@require_POST
def sucursales_reordenar(request):
    """
    Espera JSON: {"orden": [{"id": 15, "orden": 1}, {"id": 22, "orden": 2}, ...]}
    Opcional: puedes pasar también "cliente": <id> para validar pertenencia.
    """
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception:
        return HttpResponseBadRequest("JSON inválido")

    items = payload.get("orden") or []
    if not isinstance(items, list) or not items:
        return HttpResponseBadRequest("Datos de orden inválidos")

    ids = [i.get("id") for i in items if "id" in i]
    by_id = {i["id"]: i.get("orden", 0) for i in items if "id" in i}

    sucursales = list(Sucursal.objects.filter(id__in=ids))
    for s in sucursales:
        s.orden = int(by_id.get(s.id, 0))
    if sucursales:
        Sucursal.objects.bulk_update(sucursales, ["orden"])

    return JsonResponse({"ok": True, "updated": len(sucursales)})
