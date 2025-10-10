# views_informes.py
from datetime import date
from calendar import monthrange
from django.db.models import Count, Sum, Max, Q, Prefetch
from django.shortcuts import render, get_object_or_404
from django.utils.dateparse import parse_date

from .models import (
    Usuario, Reposicion, ReposicionProducto, ReposicionArchivo,
    AsignacionSucursal, Sucursal, Cliente, BonoReponedor
)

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

def _rango_mes_de(fecha_ref: date):
    """Devuelve (primer_dia, ultimo_dia) del mes de fecha_ref."""
    y, m = fecha_ref.year, fecha_ref.month
    return date(y, m, 1), date(y, m, monthrange(y, m)[1])

# ───────── INFORMES: listado de reponedores (igual que tenías) ─────────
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

    reponedores = reponedores.annotate(
        total_repos=Count("reposiciones", filter=Q(reposiciones__fecha__range=(desde, hasta)), distinct=True),
        total_items=Sum("reposiciones__lineas__cantidad", filter=Q(reposiciones__fecha__range=(desde, hasta))),
        ult_fecha=Max("reposiciones__fecha", filter=Q(reposiciones__fecha__range=(desde, hasta))),
    ).order_by("-total_repos", "nombre", "apellido")

    ctx = {
        "desde": desde, "hasta": hasta,
        "f_q": f_q, "f_tipo": f_tipo,
        "tipo_choices": Usuario.EXTERNO_INTERNO,
        "reponedores": reponedores,
    }
    return render(request, "core/informes/index.html", ctx)

# ───────── INFORME por reponedor (DETALLE) ─────────
def informes_reponedor_view(request, usuario_id):
    # 1) Parseo de rango y fijar MES de cálculo usando el mes del "hasta"
    desde_req, hasta_req = _parse_rango(request)
    mes_ini, mes_fin = _rango_mes_de(hasta_req)  # p.ej. (primer_dia_mes, ultimo_dia_mes)

    f_q = (request.GET.get("q") or "").strip()

    # 2) Reponedor
    u = get_object_or_404(
        Usuario.objects.select_related("rol"),
        pk=usuario_id, rol__nombre__iexact="Reponedor"
    )

    # 3) Reposiciones del MES (para el listado y para conteos)
    reps_qs = (Reposicion.objects
               .select_related("sucursal", "sucursal__cliente", "reponedor")
               .filter(reponedor=u, fecha__range=(mes_ini, mes_fin)))
    if f_q:
        reps_qs = reps_qs.filter(
            Q(sucursal__nombre__icontains=f_q) |
            Q(sucursal__cliente__nombre__icontains=f_q)
        )
    reps = reps_qs.order_by("-fecha", "-id")

    # Totales rápidos del mes (para cabecera)
    total_repos = reps.count()
    total_items = (ReposicionProducto.objects
                   .filter(reposicion__in=reps_qs)
                   .aggregate(s=Sum("cantidad"))["s"] or 0)

    # 4) Asignaciones activas del reponedor (normalmente 4–5)
    asg_qs = (AsignacionSucursal.objects
              .select_related("sucursal", "sucursal__cliente")
              .filter(usuario=u, activo=True, sucursal__activo=True)
              .order_by("sucursal__cliente__nombre", "sucursal__nombre"))

    # 5) Conteo de reposiciones por sucursal en el MES + última fecha
    conteo_por_sucursal = dict(
        Reposicion.objects
        .filter(reponedor=u, fecha__range=(mes_ini, mes_fin))
        .values_list("sucursal_id")
        .annotate(n=Count("id"))
        .values_list("sucursal_id", "n")
    )

    ultima_por_sucursal = dict(
        Reposicion.objects
        .filter(reponedor=u, fecha__range=(mes_ini, mes_fin))
        .values_list("sucursal_id")
        .annotate(ultima=Max("fecha"))
        .values_list("sucursal_id", "ultima")
    )

    # 6) Construir estructura que espera el template + SUBTOTAL SUCURSALES (pago prorrateado)
    asignaciones = []
    total_pago_mes = 0

    for asg in asg_qs:
        suc = asg.sucursal
        valor = int(asg.valor_mensual or 0)
        n = int(conteo_por_sucursal.get(suc.id, 0))
        n_capped = min(n, 4)  # tope mensual por sucursal

        # pago prorrateado entero (coherente con widthratio del template)
        pago = (valor * n_capped) // 4

        asignaciones.append({
            "sucursal": suc,
            "valor_mensual": valor,
            "n_repos": n_capped,
            "ultima_fecha": ultima_por_sucursal.get(suc.id),
        })
        total_pago_mes += pago

    # 7) BONOS del MES (mismo mes de mes_ini/mes_fin)
    bonos_mes = (BonoReponedor.objects
                 .select_related("sucursal", "sucursal__cliente")
                 .filter(usuario=u, anio=mes_ini.year, mes=mes_ini.month)
                 .order_by("-creado_en"))
    total_bonos_mes = bonos_mes.aggregate(s=Sum("monto"))["s"] or 0

    # 8) TOTAL mensual (sucursales + bonos)
    total_mensual = int(total_pago_mes or 0) + int(total_bonos_mes or 0)

    # 9) Contexto
    ctx = {
        "usuario": u,
        # Mostramos el rango original que envió el usuario,
        # pero los cálculos (tarjetas+resumen) son del MES (mes_ini..mes_fin)
        "desde": desde_req,
        "hasta": hasta_req,
        "f_q": f_q,

        "reps": reps,                     # listado del mes (filtrado por q)
        "total_repos": total_repos,       # del mes
        "total_items": total_items,       # del mes

        # Para la sección de Sucursales
        "asignaciones": asignaciones,     # tarjetas por sucursal
        "total_pago_mes": int(total_pago_mes),  # subtotal prorrateado (sucursales)

        # Para la sección de Bonos
        "bonos_mes": bonos_mes,                 # opcional: listar bonos del mes
        "total_bonos_mes": int(total_bonos_mes),

        # TOTAL (sucursales + bonos)
        "total_mensual": int(total_mensual),
    }
    return render(request, "core/informes/reponedor.html", ctx)

# ───────── INFORME: detalle de una reposición (igual que tenías) ─────────
def informes_reposicion_view(request, pk):
    rep = get_object_or_404(
        Reposicion.objects
        .select_related("sucursal", "sucursal__cliente", "reponedor")
        .prefetch_related(
            Prefetch("archivos", queryset=ReposicionArchivo.objects.order_by("id"))
        ),
        pk=pk
    )

    lineas = (ReposicionProducto.objects
              .select_related("producto", "producto__unidad", "producto__categoria")
              .filter(reposicion=rep)
              .order_by("producto__nombre"))

    total_items = sum(l.cantidad for l in lineas)

    preview_url = rep.foto.url if getattr(rep, "foto", None) else None
    if not preview_url:
        for a in rep.archivos.all():
            tipo = (a.tipo or "").lower()
            nombre = (a.archivo.name or "").lower()
            if tipo == "imagen" or nombre.endswith((".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff")):
                preview_url = a.archivo.url
                break

    ctx = {
        "rep": rep,
        "lineas": lineas,
        "total_items": total_items,
        "preview_url": preview_url,
    }
    return render(request, "core/informes/reposicion_detalle.html", ctx)
