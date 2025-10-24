# views_informes.py
import re
from datetime import date
from calendar import monthrange
from django.db.models import Count, Sum, Max, Q, Prefetch
from django.shortcuts import render, get_object_or_404
from django.utils.dateparse import parse_date
from django.http import HttpResponse

import openpyxl
from openpyxl.utils import get_column_letter
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from django.http import HttpResponse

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

    # ───────── 1) Determinar el rango temporal ─────────
    mes_str = request.GET.get("mes")
    if mes_str:
        try:
            y, m = map(int, mes_str.split("-"))
            mes_ini = date(y, m, 1)
            mes_fin = date(y, m, monthrange(y, m)[1])
            desde_req, hasta_req = mes_ini, mes_fin
        except Exception:
            # fallback a rango normal
            desde_req, hasta_req = _parse_rango(request)
            mes_ini, mes_fin = _rango_mes_de(hasta_req)
    else:
        desde_req, hasta_req = _parse_rango(request)
        mes_ini, mes_fin = _rango_mes_de(hasta_req)

    f_q = (request.GET.get("q") or "").strip()

    # ───────── 2) Reponedor ─────────
    u = get_object_or_404(
        Usuario.objects.select_related("rol"),
        pk=usuario_id,
        rol__nombre__iexact="Reponedor"
    )

    # ───────── 3) Reposiciones del MES ─────────
    reps_qs = (
        Reposicion.objects
        .select_related("sucursal", "sucursal__cliente", "reponedor")
        .filter(reponedor=u, fecha__range=(mes_ini, mes_fin))
    )
    if f_q:
        reps_qs = reps_qs.filter(
            Q(sucursal__nombre__icontains=f_q) |
            Q(sucursal__cliente__nombre__icontains=f_q)
        )
    reps = reps_qs.order_by("-fecha", "-id")

    # Totales rápidos del mes
    total_repos = reps.count()
    total_items = (
        ReposicionProducto.objects
        .filter(reposicion__in=reps_qs)
        .aggregate(s=Sum("cantidad"))["s"]
        or 0
    )

    # ───────── 4) Asignaciones activas ─────────
    asg_qs = (
        AsignacionSucursal.objects
        .select_related("sucursal", "sucursal__cliente")
        .filter(usuario=u, activo=True, sucursal__activo=True)
        .order_by("sucursal__cliente__nombre", "sucursal__nombre")
    )

    # ───────── 5) Conteos por sucursal (reposiciones + última fecha) ─────────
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

    # ───────── 6) Construcción de asignaciones con prorrateo ─────────
    asignaciones = []
    total_pago_mes = 0

    for asg in asg_qs:
        suc = asg.sucursal
        valor = int(asg.valor_mensual or 0)
        n = int(conteo_por_sucursal.get(suc.id, 0))
        n_capped = min(n, 4)  # Tope mensual por sucursal (4 repos)

        pago = (valor * n_capped) // 4  # prorrateo entero

        asignaciones.append({
            "sucursal": suc,
            "valor_mensual": valor,
            "n_repos": n_capped,
            "ultima_fecha": ultima_por_sucursal.get(suc.id),
        })
        total_pago_mes += pago

    # ───────── 7) Bonos del MES ─────────
    bonos_mes = (
        BonoReponedor.objects
        .select_related("sucursal", "sucursal__cliente")
        .filter(usuario=u, anio=mes_ini.year, mes=mes_ini.month)
        .order_by("-creado_en")
    )
    total_bonos_mes = bonos_mes.aggregate(s=Sum("monto"))["s"] or 0

    # ───────── 8) Totales finales ─────────
    total_mensual = int(total_pago_mes or 0) + int(total_bonos_mes or 0)

    # ───────── 9) Contexto ─────────
    ctx = {
        "usuario": u,

        # Filtros y rangos
        "desde": desde_req,
        "hasta": hasta_req,
        "f_q": f_q,

        # Listado de reposiciones
        "reps": reps,
        "total_repos": total_repos,
        "total_items": total_items,

        # Sucursales (tarjetas)
        "asignaciones": asignaciones,
        "total_pago_mes": int(total_pago_mes),

        # Bonos
        "bonos_mes": bonos_mes,
        "total_bonos_mes": int(total_bonos_mes),

        # Total general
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


def informes_reponedor_excel(request, usuario_id):
    """
    Exporta en Excel el informe mensual del reponedor:
    - Cabecera del mes y totales
    - Sucursales asignadas y pagos prorrateados
    - Bonos del mes
    - Reposiciones realizadas (sin geolocalización)
    """
    # ====== 1) Obtener mes o rango ======
    mes_str = request.GET.get("mes")
    if mes_str:
        try:
            y, m = map(int, mes_str.split("-"))
            mes_ini = date(y, m, 1)
            mes_fin = date(y, m, monthrange(y, m)[1])
        except Exception:
            hoy = date.today()
            mes_ini, mes_fin = date(hoy.year, hoy.month, 1), date(hoy.year, hoy.month, monthrange(hoy.year, hoy.month)[1])
    else:
        hoy = date.today()
        mes_ini, mes_fin = date(hoy.year, hoy.month, 1), date(hoy.year, hoy.month, monthrange(hoy.year, hoy.month)[1])

    # ====== 2) Obtener datos igual que la view principal ======
    u = get_object_or_404(
        Usuario.objects.select_related("rol"),
        pk=usuario_id, rol__nombre__iexact="Reponedor"
    )

    reps_qs = (
        Reposicion.objects
        .select_related("sucursal", "sucursal__cliente")
        .filter(reponedor=u, fecha__range=(mes_ini, mes_fin))
        .order_by("fecha")
    )

    total_repos = reps_qs.count()
    total_items = (
        ReposicionProducto.objects
        .filter(reposicion__in=reps_qs)
        .aggregate(s=Sum("cantidad"))["s"] or 0
    )

    asg_qs = (
        AsignacionSucursal.objects
        .select_related("sucursal", "sucursal__cliente")
        .filter(usuario=u, activo=True, sucursal__activo=True)
        .order_by("sucursal__cliente__nombre", "sucursal__nombre")
    )

    conteo_por_sucursal = dict(
        Reposicion.objects
        .filter(reponedor=u, fecha__range=(mes_ini, mes_fin))
        .values_list("sucursal_id")
        .annotate(n=Count("id"))
        .values_list("sucursal_id", "n")
    )

    bonos_mes = (
        BonoReponedor.objects
        .select_related("sucursal", "sucursal__cliente")
        .filter(usuario=u, anio=mes_ini.year, mes=mes_ini.month)
        .order_by("-creado_en")
    )

    # ====== 3) Crear workbook ======
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Informe {mes_ini.strftime('%Y-%m')}"

    # ====== 4) Estilos ======
    bold = Font(bold=True)
    center = Alignment(horizontal="center", vertical="center")
    money = "#,##0"
    thin = Side(border_style="thin", color="CCCCCC")
    border_all = Border(top=thin, bottom=thin, left=thin, right=thin)
    fill_header = PatternFill(start_color="E8EEF7", end_color="E8EEF7", fill_type="solid")

    # ====== 5) Cabecera ======
    ws["A1"] = f"Informe mensual de {u.nombre} {u.apellido}"
    ws["A1"].font = Font(bold=True, size=13)
    ws["A2"] = f"Mes: {mes_ini.strftime('%B %Y')}"
    ws["A3"] = f"Total reposiciones: {total_repos} · Total ítems: {total_items}"
    ws.append([])
    row = 5

    # ====== 6) Sucursales asignadas ======
    ws[f"A{row}"] = "Sucursales asignadas y pagos"
    ws[f"A{row}"].font = Font(bold=True, size=12)
    row += 1

    headers = ["Cliente", "Sucursal", "Valor mensual", "Reposiciones", "Pago prorrateado"]
    ws.append(headers)
    for col, _ in enumerate(headers, 1):
        c = ws.cell(row=row, column=col)
        c.font = bold
        c.alignment = center
        c.fill = fill_header
        c.border = border_all
    row += 1

    total_pago = 0
    for asg in asg_qs:
        cliente = asg.sucursal.cliente.nombre
        suc = asg.sucursal.nombre
        valor = int(asg.valor_mensual or 0)
        n = int(conteo_por_sucursal.get(asg.sucursal.id, 0))
        n_capped = min(n, 4)
        pago = (valor * n_capped) // 4
        total_pago += pago
        ws.append([cliente, suc, valor, n_capped, pago])
        for col in range(1, 6):
            cell = ws.cell(row=row, column=col)
            cell.border = border_all
            if col in (3, 5):
                cell.number_format = money
        row += 1

    ws.append(["", "", "", "TOTAL", total_pago])
    for col in range(4, 6):
        cell = ws.cell(row=row, column=col)
        cell.font = bold
        cell.border = border_all
        if col == 5:
            cell.number_format = money
    row += 2

    # ====== 7) Bonos del mes ======
    ws[f"A{row}"] = "Bonos del mes"
    ws[f"A{row}"].font = Font(bold=True, size=12)
    row += 1

    headers_bonos = ["Cliente", "Sucursal", "Concepto", "Monto"]
    ws.append(headers_bonos)
    for col, _ in enumerate(headers_bonos, 1):
        c = ws.cell(row=row, column=col)
        c.font = bold
        c.alignment = center
        c.fill = fill_header
        c.border = border_all
    row += 1

    total_bonos = 0
    for b in bonos_mes:
        monto = int(b.monto or 0)
        total_bonos += monto
        ws.append([
            b.sucursal.cliente.nombre,
            b.sucursal.nombre,
            b.concepto or "",
            monto
        ])
        for col in range(1, 5):
            c = ws.cell(row=row, column=col)
            c.border = border_all
            if col == 4:
                c.number_format = money
        row += 1

    ws.append(["", "", "TOTAL BONOS", total_bonos])
    for col in range(3, 5):
        c = ws.cell(row=row, column=col)
        c.font = bold
        c.border = border_all
        if col == 4:
            c.number_format = money
    row += 2

    # ====== 8) Reposiciones del mes (sin geolocalización) ======
    ws[f"A{row}"] = "Reposiciones realizadas"
    ws[f"A{row}"].font = Font(bold=True, size=12)
    row += 1

    headers_rep = ["Fecha", "Cliente", "Sucursal", "Observación"]
    ws.append(headers_rep)
    for col, _ in enumerate(headers_rep, 1):
        c = ws.cell(row=row, column=col)
        c.font = bold
        c.alignment = center
        c.fill = fill_header
        c.border = border_all
    row += 1

    for r in reps_qs:
        ws.append([
            r.fecha.strftime("%d/%m/%Y"),
            r.sucursal.cliente.nombre,
            r.sucursal.nombre,
            r.observacion or "",
        ])
        for col in range(1, 5):
            ws.cell(row=row, column=col).border = border_all
        row += 1

    # ====== 9) Totales finales ======
    row += 1
    ws[f"C{row}"] = "TOTAL MENSUAL:"
    ws[f"C{row}"].font = bold
    ws[f"D{row}"] = total_pago + total_bonos
    ws[f"D{row}"].number_format = money
    ws[f"D{row}"].font = bold

    # ====== 10) Ajustar anchos ======
    for col in range(1, ws.max_column + 1):
        ws.column_dimensions[get_column_letter(col)].width = 20

    # ====== 11) Nombre de archivo final ======
    safe_name = re.sub(r"[^\w\s-]", "", f"{u.nombre} {u.apellido}").strip()
    filename = f"Informe {mes_ini.strftime('%m-%Y')} - {safe_name}.xlsx"

    # ====== 12) Respuesta HTTP ======
    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    wb.save(response)
    return response

