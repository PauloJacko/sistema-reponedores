from datetime import date
from calendar import monthrange
from django.db.models import Count, Sum, Max, Q
from django.shortcuts import render, get_object_or_404
from django.utils.dateparse import parse_date

from .models import Usuario, Reposicion, ReposicionProducto

# ───────── helpers de fechas ─────────
def _rango_mes_actual():
    hoy = date.today()
    inicio = date(hoy.year, hoy.month, 1)
    fin = date(hoy.year, hoy.month, monthrange(hoy.year, hoy.month)[1])
    return inicio, fin

def _parse_rango(request):
    """
    Lee ?desde=YYYY-MM-DD&hasta=YYYY-MM-DD
    Default: mes actual
    """
    d = parse_date(request.GET.get("desde") or "") or None
    h = parse_date(request.GET.get("hasta") or "") or None
    if not d or not h:
        return _rango_mes_actual()
    if d > h:
        d, h = h, d
    return d, h

# ───────── INFORMES: listado de reponedores ─────────
def informes_view(request):
    desde, hasta = _parse_rango(request)
    f_q = (request.GET.get("q") or "").strip()            # buscar por nombre/apellido/correo
    f_tipo = (request.GET.get("tipo") or "").strip()      # interno/externo/''

    reponedores = Usuario.objects.select_related("rol").filter(
        rol__nombre__iexact="Reponedor"
    )

    if f_tipo in ("interno", "externo"):
        reponedores = reponedores.filter(tipo_vinculo=f_tipo)

    if f_q:
        reponedores = reponedores.filter(
            Q(nombre__icontains=f_q) |
            Q(apellido__icontains=f_q) |
            Q(correo__icontains=f_q)
        )

    # Métricas del rango
    reponedores = reponedores.annotate(
        total_repos=Count("reposiciones", filter=Q(reposiciones__fecha__range=(desde, hasta)), distinct=True),
        total_items=Sum("reposiciones__lineas__cantidad", filter=Q(reposiciones__fecha__range=(desde, hasta))),
        ult_fecha=Max("reposiciones__fecha", filter=Q(reposiciones__fecha__range=(desde, hasta))),
    ).order_by("-total_repos", "nombre", "apellido")

    ctx = {
        "desde": desde,
        "hasta": hasta,
        "f_q": f_q,
        "f_tipo": f_tipo,
        "tipo_choices": Usuario.EXTERNO_INTERNO,
        "reponedores": reponedores,
    }
    return render(request, "core/informes/index.html", ctx)

# ───────── INFORME por reponedor (detalle) ─────────
def informes_reponedor_view(request, usuario_id):
    desde, hasta = _parse_rango(request)
    f_q = (request.GET.get("q") or "").strip()  # buscar sucursal/cliente

    u = get_object_or_404(Usuario.objects.select_related("rol"), pk=usuario_id, rol__nombre__iexact="Reponedor")

    reps = (Reposicion.objects
            .select_related("sucursal", "sucursal__cliente", "reponedor")
            .filter(reponedor=u, fecha__range=(desde, hasta)))

    if f_q:
        reps = reps.filter(
            Q(sucursal__nombre__icontains=f_q) |
            Q(sucursal__cliente__nombre__icontains=f_q)
        )

    reps = reps.order_by("-fecha", "-id")

    # Totales rápidos
    total_repos = reps.count()
    total_items = (ReposicionProducto.objects
                   .filter(reposicion__in=reps)
                   .aggregate(s=Sum("cantidad"))["s"] or 0)

    ctx = {
        "usuario": u,
        "desde": desde,
        "hasta": hasta,
        "f_q": f_q,
        "reps": reps,
        "total_repos": total_repos,
        "total_items": total_items,
    }
    return render(request, "core/informes/reponedor.html", ctx)

# ───────── INFORME: detalle de una reposición ─────────
def informes_reposicion_view(request, pk):
    rep = get_object_or_404(
        Reposicion.objects.select_related("sucursal", "sucursal__cliente", "reponedor"),
        pk=pk
    )
    lineas = (ReposicionProducto.objects
              .select_related("producto", "producto__unidad", "producto__categoria")
              .filter(reposicion=rep)
              .order_by("producto__nombre"))

    total_items = sum(l.cantidad for l in lineas)

    ctx = {
        "rep": rep,
        "lineas": lineas,
        "total_items": total_items,
    }
    return render(request, "core/informes/reposicion_detalle.html", ctx)
