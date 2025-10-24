# core/views.py
from datetime import date, datetime, timedelta, time
from datetime import timezone as dt_timezone
import zoneinfo
from core.validators import limpiar_rut

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError, FieldError
from django.db import transaction, IntegrityError
from django.db.models import (
    Q, F, Count, Sum, Prefetch, Max, DecimalField, ExpressionWrapper,
    OuterRef, Subquery, DateTimeField, Min
)

from django.db.models.deletion import ProtectedError
from django.db.models.functions import Coalesce, ExtractMonth, TruncMonth
from django.http import JsonResponse, HttpResponseRedirect, HttpResponseBadRequest
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.timezone import localdate
from django.views.decorators.http import require_GET, require_POST
from calendar import monthrange
from calendar import monthrange as _mr
from decimal import Decimal

from .decorators import role_required
from .forms import (
    EmailLoginForm, UsuarioUpdateForm, UsuarioCreateForm,
    ProductoCreateForm, ProductoUpdateForm, ProductoForm,
    ClienteForm, SucursalForm, CategoriaForm, UnidadForm,
    AsignacionSucursalFormSet
)
from .forms_pagos import UpdateComisionFijaForm, BonoReponedorForm
from .models import (
    Usuario, Producto, Cliente, Sucursal, Reposicion, Rol, Categoria, Unidad,
    Region, Comuna, BonoReponedor, ComisionFijaReponedor, ReposicionArchivo,
    ReposicionProducto, TipoReposicion, AsignacionSucursal
)
from pedidos.models import Pedido, PedidoItem, PedidoEstados


# ============================================================
# Helpers generales
# ============================================================


def _next_or_clientes(request):
    return request.POST.get("next") or request.GET.get("next") or "clientes"


def _estado(nombre: str, default_value: str) -> str:
    """
    Intenta obtener una constante desde PedidoEstados.<NOMBRE>.
    Si no existe la clase/constante, devuelve el default.
    """
    try:
        return getattr(PedidoEstados, nombre)
    except Exception:
        return default_value


def _fill_mes_dict(rows, key_name: str):
    """
    Convierte un queryset agrupado por mes en una lista [Ene..Dic] de montos.
    rows: iterable con dicts que tengan { key_name: mes_int, "total": valor }
    """
    base = {m: 0.0 for m in range(1, 13)}
    for r in rows:
        m = r.get(key_name)
        if m:
            base[m] = float(r["total"] or 0)
    return [base[m] for m in range(1, 13)]


def _redir_rep(view_name: str, rep_id=None):
    """
    Redirige a la view `view_name` preservando el parámetro ?rep=<rep_id> si existe.
    """
    base = reverse(view_name)
    if rep_id:
        return HttpResponseRedirect(f"{base}?rep={rep_id}")
    return HttpResponseRedirect(base)


# ============================================================
# Base / Login / Router
# ============================================================

def base(request):
    return render(request, "core/base.html")


def login_view(request):
    next_url = request.GET.get("next") or request.POST.get("next")
    form = EmailLoginForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].strip()
        password = form.cleaned_data["password"]
        remember = form.cleaned_data.get("remember_me", False)

        user = authenticate(request, email=email, password=password)
        if user is None:
            messages.error(request, "Correo o contraseña incorrectos.")
        elif not user.is_active:
            messages.error(request, "Tu usuario está inactivo. Contacta al administrador.")
        else:
            if user.is_superuser:
                login(request, user)
                request.session.set_expiry(60*60*24*14 if remember else 0)
                return redirect(next_url or "router_dashboard")

            perfil = (
                Usuario.objects
                .filter(correo__iexact=user.email)
                .select_related("rol")
                .first()
            )

            if not perfil:
                messages.error(request, "No se encontró un perfil asociado a tu correo. Contacta al administrador.")
            elif not perfil.activo:
                messages.error(request, "Tu perfil está inactivo. Contacta al administrador.")
            else:
                rol = (perfil.rol.nombre or "").strip().lower()

                login(request, user)
                request.session.set_expiry(60*60*24*14 if remember else 0)

                if rol == "reponedor":
                    return redirect("reposicion")

                if rol == "vendedor":
                    return redirect("dashboard_vendedor")

                if rol == "operador":
                    return redirect("reposicion")

                logout(request)
                messages.error(request, "Tu perfil no tiene permisos para acceder al sistema. Contacta al administrador.")
                return redirect("login")

    return render(request, "core/login.html", {"form": form, "next": next_url})


@login_required
def router_dashboard(request):
    u = request.user
    if u.is_superuser:
        return redirect("dashboard")

    perfil = (
        Usuario.objects
        .filter(correo__iexact=u.email)
        .select_related("rol")
        .first()
    )
    if not perfil:
        logout(request)
        messages.error(request, "No se encontró un perfil asociado a tu correo. Contacta al administrador.")
        return redirect("login")

    if not perfil.activo:
        logout(request)
        messages.error(request, "Tu perfil está inactivo. Contacta al administrador.")
        return redirect("login")

    rol = (perfil.rol.nombre or "").strip().lower()

    if rol == "vendedor":
        return redirect("dashboard_vendedor")
    elif rol in ("reponedor", "operador"):
        return redirect("reposicion")
    else:
        logout(request)
        messages.error(request, "Tu perfil no tiene permisos para acceder al sistema. Contacta al administrador.")
        return redirect("login")


# ============================================================
# Dashboards
# ============================================================

@login_required
def dashboard(request):
    # Zona horaria local (America/Santiago)
    now_local = timezone.localtime(timezone.now())
    today_local = now_local.date()
    year = today_local.year

    # Ventana del día local [00:00, 24:00)
    day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)

    EST_ENTREGADO = _estado("ENTREGADO", "entregado")
    EST_CANCELADO = _estado("CANCELADO", "cancelado")

    # ---------- KPI: Pedidos del año + Monto anual (por fecha_creado) ----------
    pedidos_y = Pedido.objects.filter(fecha_creado__year=year)
    kpi_pedidos_anio = pedidos_y.count()
    kpi_monto_anio = pedidos_y.aggregate(v=Coalesce(Sum("monto"), Decimal(0)))["v"] or Decimal(0)

    # ---------- KPI: En proceso (no entregados ni cancelados) ----------
    qs_en_proceso = Pedido.objects.exclude(estado__in=[EST_ENTREGADO, EST_CANCELADO])
    kpi_en_proceso = qs_en_proceso.count()
    kpi_en_proceso_monto = qs_en_proceso.aggregate(
        v=Coalesce(Sum("monto"), Decimal(0))
    )["v"] or Decimal(0)

    # ---------- KPI: Entregados HOY (ventana local) ----------
    # A) por fecha_actualizado dentro de la ventana local
    qs_entregados_hoy = Pedido.objects.filter(
        estado=EST_ENTREGADO,
        fecha_actualizado__gte=day_start,
        fecha_actualizado__lt=day_end,
    ).distinct()
    kpi_entregados_hoy = qs_entregados_hoy.count()
    kpi_entregados_hoy_monto = qs_entregados_hoy.aggregate(
        v=Coalesce(Sum("monto"), Decimal(0))
    )["v"] or Decimal(0)

    # B) Fallback por historial (si A da 0)
    if kpi_entregados_hoy == 0:
        try:
            qs_entregados_hoy = (
                Pedido.objects
                .filter(
                    estado=EST_ENTREGADO,
                    historial__estado=EST_ENTREGADO,
                    historial__creado_en__gte=day_start,
                    historial__creado_en__lt=day_end,
                )
                .distinct()
            )
            kpi_entregados_hoy = qs_entregados_hoy.count()
            kpi_entregados_hoy_monto = qs_entregados_hoy.aggregate(
                v=Coalesce(Sum("monto"), Decimal(0))
            )["v"] or Decimal(0)
        except Exception:
            try:
                qs_entregados_hoy = (
                    Pedido.objects
                    .filter(
                        estado=EST_ENTREGADO,
                        historial__estado=EST_ENTREGADO,
                        historial__fecha__gte=day_start,
                        historial__fecha__lt=day_end,
                    )
                    .distinct()
                )
                kpi_entregados_hoy = qs_entregados_hoy.count()
                kpi_entregados_hoy_monto = qs_entregados_hoy.aggregate(
                    v=Coalesce(Sum("monto"), Decimal(0))
                )["v"] or Decimal(0)
            except Exception:
                pass

    # ---------- Barras: Ventas mensuales (robusto con acumulación en Python) ----------
    tz = zoneinfo.ZoneInfo("America/Santiago")
    now_local = datetime.now(tz)
    year = int(request.GET.get("year", now_local.year))

    year_start_local = datetime(year, 1, 1, 0, 0, 0, tzinfo=tz)
    year_end_local   = datetime(year + 1, 1, 1, 0, 0, 0, tzinfo=tz)
    year_start_utc   = year_start_local.astimezone(dt_timezone.utc)
    year_end_utc     = year_end_local.astimezone(dt_timezone.utc)

    meses_labels = ["Ene","Feb","Mar","Abr","May","Jun","Jul","Ago","Sep","Oct","Nov","Dic"]
    EST_ENTREGADO = _estado("ENTREGADO", "entregado")

    from pedidos.models import PedidoHistorial
    from django.db.models import Min as _Min

    por_pedido = (
        PedidoHistorial.objects
        .filter(
            estado_nuevo=EST_ENTREGADO,
            fecha__gte=year_start_utc,
            fecha__lt=year_end_utc,
        )
        .values("pedido", "pedido__monto")
        .annotate(fecha_entregado=_Min("fecha"))
    )

    base = {m: 0.0 for m in range(1, 13)}
    for r in por_pedido:
        f = r.get("fecha_entregado")
        if not f:
            continue
        try:
            mes = int(f.month)  # 1..12
        except Exception:
            continue
        monto = r.get("pedido__monto") or 0
        try:
            base[mes] += float(monto)
        except Exception:
            try:
                base[mes] += float(str(monto))
            except Exception:
                pass

    meses_totales = [base[m] for m in range(1, 13)]

    # ---------- Torta: TOP productos (por cantidad) ----------
    top_prod_labels, top_prod_values = [], []
    try:
        qs_items = PedidoItem.objects.filter(
            pedido__estado=EST_ENTREGADO,
            pedido__fecha_actualizado__year=year,
        )
        if not qs_items.exists():
            qs_items = PedidoItem.objects.filter(
                pedido__estado=EST_ENTREGADO,
                pedido__historial__estado=EST_ENTREGADO,
                pedido__historial__creado_en__year=year,
            )
        if not qs_items.exists():
            qs_items = PedidoItem.objects.filter(
                pedido__estado=EST_ENTREGADO,
                pedido__historial__estado=EST_ENTREGADO,
                pedido__historial__fecha__year=year,
            )
        top_prod_qs = (
            qs_items
            .values("producto__nombre")
            .annotate(cant=Coalesce(Sum("cantidad"), 0))
            .order_by("-cant")[:10]
        )
        top_prod_labels = [r["producto__nombre"] or "—" for r in top_prod_qs]
        top_prod_values = [int(r["cant"] or 0) for r in top_prod_qs]
    except Exception:
        pass

    # ---------- Barras H: TOP clientes (por cantidad de pedidos ENTREGADOS) ----------
    chart_top_cli_labels, chart_top_cli_values = [], []
    try:
        top_cli_qs = (
            Pedido.objects
            .filter(estado=EST_ENTREGADO, fecha_actualizado__year=year)
            .values("cliente__nombre")
            .annotate(n=Count("id"))
            .order_by("-n")[:10]
        )
        if not top_cli_qs:
            top_cli_qs = (
                Pedido.objects
                .filter(
                    estado=EST_ENTREGADO,
                    historial__estado=EST_ENTREGADO,
                    historial__creado_en__year=year,
                )
                .values("cliente__nombre")
                .annotate(n=Count("id", distinct=True))
                .order_by("-n")[:10]
            )
        if not top_cli_qs:
            top_cli_qs = (
                Pedido.objects
                .filter(
                    estado=EST_ENTREGADO,
                    historial__estado=EST_ENTREGADO,
                    historial__fecha__year=year,
                )
                .values("cliente__nombre")
                .annotate(n=Count("id", distinct=True))
                .order_by("-n")[:10]
            )
        chart_top_cli_labels = [r["cliente__nombre"] or "—" for r in top_cli_qs]
        chart_top_cli_values = [int(r["n"] or 0) for r in top_cli_qs]
    except Exception:
        pass

    # ---------- Contexto ----------
    ctx = {
        "today": today_local,
        "year": year,
        "kpi_pedidos_anio": kpi_pedidos_anio,
        "kpi_monto_anio": float(kpi_monto_anio),
        "kpi_en_proceso": kpi_en_proceso,
        "kpi_en_proceso_monto": float(kpi_en_proceso_monto),
        "kpi_entregados_hoy": kpi_entregados_hoy,
        "kpi_entregados_hoy_monto": float(kpi_entregados_hoy_monto),
        "chart_top_prod_labels": top_prod_labels,
        "chart_top_prod_values": top_prod_values,
        "chart_top_cli_labels": chart_top_cli_labels,
        "chart_top_cli_values": chart_top_cli_values,
        "chart_meses_labels": meses_labels,
        "chart_meses_totales": meses_totales,
    }
    return render(request, "core/dashboards/dashboard.html", ctx)


# ============================================================
# Usuarios (listar / crear / editar / eliminar / parciales)
# ============================================================

# --- Exception local para abortar create sin ensuciar DB ---
class _RollbackCreateUsuario(Exception):
    pass


@login_required
def usuarios_view(request):
    # ------- Filtros -------
    q      = (request.GET.get("q") or "").strip()
    rol_id = request.GET.get("rol") or ""
    tipo   = request.GET.get("tipo") or ""
    activo = request.GET.get("activo") or ""

    usuarios_qs = (
        Usuario.objects
        .select_related("rol", "auth_user")
        .exclude(Q(rol__nombre__iexact="admin") | Q(rol__nombre__iexact="administrador"))
        .order_by("nombre")
    )

    if q:
        usuarios_qs = usuarios_qs.filter(
            Q(nombre__icontains=q) |
            Q(apellido__icontains=q) |
            Q(correo__icontains=q) |
            Q(rut__icontains=q)      
        )
    if rol_id:
        usuarios_qs = usuarios_qs.filter(rol_id=rol_id)
    if tipo in {"interno", "externo"}:
        usuarios_qs = usuarios_qs.filter(tipo_vinculo=tipo)
    if activo in {"1", "0"}:
        usuarios_qs = usuarios_qs.filter(activo=(activo == "1"))

    # ------- POST: crear desde modal -------
    if request.method == "POST":
        form = UsuarioCreateForm(request.POST, request.FILES)
        # formset "vacío" para re-render en caso de error
        formset = AsignacionSucursalFormSet(prefix="asg")

        try:
            if not form.is_valid():
                messages.error(request, "Revisa los errores del formulario.")
                raise _RollbackCreateUsuario()

            rol_obj = form.cleaned_data.get("rol")
            rol_nombre = (rol_obj.nombre if rol_obj else "").strip().lower()

            with transaction.atomic():
                # Crea usuario (el Form.save() ya sincroniza auth_user y password desde RUT)
                usuario = form.save(commit=True)

                # Si es reponedor -> procesar formset
                if rol_nombre == "reponedor":
                    formset = AsignacionSucursalFormSet(
                        request.POST, request.FILES,
                        instance=usuario, prefix="asg"
                    )
                    if not formset.is_valid():
                        messages.error(request, "Revisa las asignaciones de sucursal.")
                        raise _RollbackCreateUsuario()

                    formset.save()

                    # Verificación en BD: al menos una asignación
                    if AsignacionSucursal.objects.filter(usuario=usuario).count() == 0:
                        messages.error(
                            request,
                            "Para un usuario Reponedor debes asignar al menos una sucursal con su valor mensual."
                        )
                        raise _RollbackCreateUsuario()

                messages.success(request, "Usuario creado correctamente.")
                return redirect("usuarios")

        except _RollbackCreateUsuario:
            # Re-render con form/formset con errores
            roles = Rol.objects.exclude(
                Q(nombre__iexact="admin") | Q(nombre__iexact="administrador")
            ).order_by("nombre")
            contexto = {
                "usuarios": usuarios_qs,
                "form": form,
                "formset": formset,
                "roles": roles,
                "f_q": q, "f_rol": rol_id, "f_tipo": tipo, "f_activo": activo,
                "tipo_choices": Usuario.EXTERNO_INTERNO,
            }
            return render(request, "core/usuarios/usuarios.html", contexto)

    # ------- GET -------
    form = UsuarioCreateForm()
    formset = AsignacionSucursalFormSet(prefix="asg")
    roles = Rol.objects.exclude(
        Q(nombre__iexact="admin") | Q(nombre__iexact="administrador")
    ).order_by("nombre")

    contexto = {
        "usuarios": usuarios_qs,
        "form": form,
        "formset": formset,
        "roles": roles,
        "f_q": q, "f_rol": rol_id, "f_tipo": tipo, "f_activo": activo,
        "tipo_choices": Usuario.EXTERNO_INTERNO,
    }
    return render(request, "core/usuarios/usuarios.html", contexto)


@login_required
def usuario_asignaciones_partial(request, pk):
    """
    Devuelve el bloque HTML del formset de Asignaciones para el modal de EDITAR.
    Se carga vía fetch al abrir el modal.
    """
    usuario = get_object_or_404(Usuario, pk=pk)
    formset = AsignacionSucursalFormSet(instance=usuario, prefix="asge")
    html = render_to_string(
        "core/usuarios/_asignaciones_formset_edit.html",
        {"formset": formset},
        request=request,
    )
    return JsonResponse({"html": html})


@login_required
@require_POST
def usuario_edit_view(request, pk):
    """
    Edita datos del usuario y, si el rol es 'Reponedor', procesa el formset
    de asignaciones con prefix 'asge'. Si NO es reponedor, elimina todas las
    asignaciones del usuario.
    """
    usuario = get_object_or_404(Usuario, pk=pk)
    next_url = request.POST.get("next") or "usuarios"

    form = UsuarioUpdateForm(request.POST, request.FILES, instance=usuario)

    if not form.is_valid():
        for field, errs in form.errors.items():
            for e in errs:
                messages.error(request, f"{field}: {e}")
        messages.error(request, "Revisa los datos del formulario.")
        return redirect(next_url)

    rol_obj = form.cleaned_data.get("rol")
    rol_nombre = (rol_obj.nombre if rol_obj else "").strip().lower()

    try:
        with transaction.atomic():
            form.save(commit=True)

            if rol_nombre == "reponedor":
                formset = AsignacionSucursalFormSet(
                    request.POST, request.FILES,
                    instance=usuario, prefix="asge"
                )
                if not formset.is_valid():
                    messages.error(request, "Revisa las asignaciones de sucursal.")
                    return redirect(next_url)

                formset.save()

                # Asegurar al menos una asignación
                if AsignacionSucursal.objects.filter(usuario=usuario).count() == 0:
                    messages.error(
                        request,
                        "Para un usuario Reponedor debes asignar al menos una sucursal con su valor mensual."
                    )
                    raise transaction.TransactionManagementError("Sin asignaciones")

            else:
                AsignacionSucursal.objects.filter(usuario=usuario).delete()

            messages.success(request, "Usuario actualizado correctamente.")
            return redirect(next_url)

    except Exception:
        return redirect(next_url)


@login_required
@require_POST
def usuario_delete_view(request, pk):
    usuario = get_object_or_404(Usuario, pk=pk)
    try:
        usuario.delete()
        messages.success(request, "Usuario eliminado correctamente.")
    except ProtectedError:
        messages.error(request, "No es posible eliminar este usuario porque tiene registros vinculados.")
    except Exception:
        messages.error(request, "Ocurrió un error al intentar eliminar el usuario.")
    return redirect(request.POST.get("next") or "usuarios")


@login_required
def usuario_sucursales_partial(request, pk):
    usuario = get_object_or_404(Usuario, pk=pk)

    asignaciones = (
        AsignacionSucursal.objects
        .filter(usuario=usuario)
        .select_related("sucursal", "sucursal__cliente", "sucursal__region", "sucursal__comuna")
        .order_by("sucursal__cliente__nombre", "sucursal__nombre", "sucursal__codigo")
    )
    total_valor = sum(a.valor_mensual for a in asignaciones)

    html = render_to_string(
        "core/usuarios/_usuario_sucursales_list.html",
        {"usuario": usuario, "asignaciones": asignaciones, "total_valor": total_valor},
        request=request,
    )
    return JsonResponse({"html": html})


# ============================================================
# Productos (listar / crear / editar / eliminar)
# ============================================================

@login_required
def productos_view(request):

    q = (request.GET.get("q") or "").strip()
    categoria = request.GET.get("categoria") or ""
    activo = request.GET.get("activo") or ""
    stock = request.GET.get("stock") or ""

    productos = Producto.objects.select_related("categoria", "unidad").order_by("nombre")

    if q:
        productos = productos.filter(Q(nombre__icontains=q) | Q(sku__icontains=q))

    if categoria:
        productos = productos.filter(categoria_id=categoria)

    if activo in {"1", "0"}:
        productos = productos.filter(activo=(activo == "1"))

    if stock == "sin":
        productos = productos.filter(stock=0)
    elif stock == "bajo":
        productos = productos.filter(stock__lt=F("stock_minimo"))
    elif stock == "entre":
        productos = productos.filter(stock__gte=F("stock_minimo"), stock__lte=F("stock_maximo"))
    elif stock == "sobre":
        productos = productos.filter(stock__gt=F("stock_maximo"))

    # Crear desde modal
    if request.method == "POST":
        form = ProductoForm(request.POST, request.FILES)
        if form.is_valid():
            form.save()
            messages.success(request, "Producto creado correctamente.")
            return redirect("productos")
        else:
            messages.error(request, "Revisa los errores del formulario.")
    else:
        form = ProductoForm()

    contexto = {
        "productos": productos,
        "form": form,
        "categorias": Categoria.objects.order_by("nombre"),
        "unidades": Unidad.objects.order_by("nombre"),
        "f_q": q, "f_categoria": categoria, "f_activo": activo, "f_stock": stock,
    }
    return render(request, "core/productos/productos.html", contexto)


@login_required
@require_POST
def producto_edit_view(request, pk):
    producto = get_object_or_404(Producto, pk=pk)
    form = ProductoUpdateForm(request.POST, request.FILES, instance=producto)
    if form.is_valid():
        form.save()
        messages.success(request, "Producto actualizado correctamente.")
    else:
        messages.error(request, "Revisa los datos del formulario.")
    return redirect(request.POST.get("next") or "productos")


@login_required
@require_POST
def producto_delete_view(request, pk):
    producto = get_object_or_404(Producto, pk=pk)
    try:
        producto.delete()
        messages.success(request, "Producto eliminado correctamente.")
    except ProtectedError:
        messages.error(request, "No es posible eliminar este producto porque tiene registros vinculados.")
    except Exception:
        messages.error(request, "Ocurrió un error al intentar eliminar el producto.")
    return redirect(request.POST.get("next") or "productos")


# ============================================================
# Clientes (listar / CRUD)
# ============================================================

@login_required
def clientes_view(request):
    q        = (request.GET.get("q") or "").strip()
    f_activo = request.GET.get("activo") or ""
    f_region = request.GET.get("region") or ""
    f_comuna = request.GET.get("comuna") or ""

    clientes = (
        Cliente.objects
        .all()
        .prefetch_related(
            "sucursales",
            "sucursales__region",
            "sucursales__comuna",
            "sucursales__tipos_reposicion",
        )
        .annotate(suc_count=Count("sucursales"))
        .order_by("nombre")
    )

    if q:
        q_norm = limpiar_rut(q) 
        rut_filter = Q()
        if len(q_norm) >= 2 and q_norm[:-1].isdigit():
            rut_filter = Q(rut__icontains=q_norm)
        clientes = clientes.filter(Q(nombre__icontains=q) | rut_filter)

    if f_activo in ("0", "1"):
        clientes = clientes.filter(activo=(f_activo == "1"))

    # Filtros geográficos a través de sucursales
    if f_region:
        clientes = clientes.filter(sucursales__region_id=f_region)
    if f_comuna:
        clientes = clientes.filter(sucursales__comuna_id=f_comuna)

    clientes = clientes.distinct()

    context = {
        "clientes": clientes,
        "regiones": Region.objects.all().order_by("nombre"),
        "comunas": Comuna.objects.select_related("region").all().order_by("nombre"),
        "tipos_reposicion": TipoReposicion.objects.all().order_by("nombre"),
        "sucursal_form": SucursalForm(),  # opcional si prefieres renderizar desde el form

        # persistencia de filtros
        "f_q": q,
        "f_activo": f_activo,
        "f_region": f_region,
        "f_comuna": f_comuna,
    }
    return render(request, "core/clientes/clientes.html", context)


# Mapeo de nombres de campo -> etiqueta legible para mensajes
_FIELD_LABELS = {
    "rut": "RUT",
    "nombre": "Nombre",
    "activo": "Activo",
}


def _flash_form_errors(form, request):
    for field, errs in form.errors.items():
        label = _FIELD_LABELS.get(field, field)
        for err in errs:
            messages.error(request, f"[{label}] {err}")


def _handle_integrity_error(e, request):
    """
    Traduce MySQL 1062 en mensajes amigables para RUT/NOMBRE duplicados.
    """
    msg = str(e)  # contiene texto del driver
    if "1062" in msg:
        if "rut" in msg.lower():
            messages.error(request, "Ya existe un cliente con ese RUT.")
            return
        if "nombre" in msg.lower():
            messages.error(request, "Ya existe un cliente con ese Nombre.")
            return
        # Caso genérico
        messages.error(request, "Registro duplicado por restricción de unicidad.")
        return
    messages.error(request, f"Error de integridad: {e}")


@login_required
@require_POST
@transaction.atomic
def cliente_crear(request):
    form = ClienteForm(request.POST)
    if form.is_valid():
        try:
            form.save()
            messages.success(request, "Cliente creado correctamente.")
            return redirect(_next_or_clientes(request))
        except IntegrityError as e:
            _handle_integrity_error(e, request)
    else:
        _flash_form_errors(form, request)
    return redirect(_next_or_clientes(request))


@login_required
@require_POST
@transaction.atomic
def cliente_editar(request, pk):
    obj = get_object_or_404(Cliente, pk=pk)
    form = ClienteForm(request.POST, instance=obj)
    if form.is_valid():
        try:
            form.save()
            messages.success(request, "Cliente actualizado correctamente.")
            return redirect(_next_or_clientes(request))
        except IntegrityError as e:
            _handle_integrity_error(e, request)
    else:
        _flash_form_errors(form, request)
    return redirect(_next_or_clientes(request))


@login_required
@require_POST
@transaction.atomic
def cliente_eliminar(request, pk):
    obj = get_object_or_404(Cliente, pk=pk)
    nombre = obj.nombre
    try:
        obj.delete()
        messages.success(request, f"Cliente «{nombre}» eliminado.")
    except IntegrityError:
        messages.error(request, "No se pudo eliminar el cliente por una restricción de integridad.")
    return redirect(_next_or_clientes(request))


# ============================================================
# Sucursales (listar / CRUD / admin)
# ============================================================

@login_required
@require_POST
@transaction.atomic
def sucursal_crear(request):
    post = request.POST.copy()

    # Mapear cliente_id -> cliente (FK esperada por el ModelForm)
    if post.get("cliente_id"):
        post["cliente"] = post["cliente_id"]

    # OJO: ahora el form debe incluir 'codigo' y 'tipos_reposicion'
    form = SucursalForm(post)

    if form.is_valid():
        try:
            obj = form.save(commit=False)
            obj.save()
            form.save_m2m()
            messages.success(request, "Sucursal creada correctamente.")
        except ValidationError as ve:
            for field, errs in ve.message_dict.items():
                for err in errs:
                    messages.error(request, f"[{field}] {err}")
        except IntegrityError:
            messages.error(request, "No se pudo crear la sucursal (código duplicado u otra restricción).")
        return redirect(_next_or_clientes(request))

    for field, errs in form.errors.items():
        for err in errs:
            messages.error(request, f"[{field}] {err}")
    return redirect(_next_or_clientes(request))


@login_required
def sucursales_admin(request):
    f_cliente = request.GET.get("cliente") or ""
    f_q = (request.GET.get("q") or "").strip()
    f_codigo = (request.GET.get("codigo") or "").strip()
    f_o = request.GET.get("o") or "orden"

    sucursales = (
        Sucursal.objects
        .select_related("region", "comuna", "cliente")
        .prefetch_related("tipos_reposicion")
    )

    if f_cliente:
        sucursales = sucursales.filter(cliente_id=f_cliente)

    if f_q:
        sucursales = sucursales.filter(
            Q(nombre__icontains=f_q) |
            Q(direccion__icontains=f_q) |
            Q(codigo__icontains=f_q)
        )

    if f_codigo:
        sucursales = sucursales.filter(codigo__icontains=f_codigo)

    if f_o == "nombre":
        sucursales = sucursales.order_by("nombre")
    elif f_o == "nombre_desc":
        sucursales = sucursales.order_by("-nombre")
    elif f_o == "region":
        sucursales = sucursales.order_by("region__nombre", "comuna__nombre", "nombre")
    elif f_o == "comuna":
        sucursales = sucursales.order_by("comuna__nombre", "nombre")
    elif f_o == "activo":
        sucursales = sucursales.order_by("-activo", "nombre")
    elif f_o == "recientes":
        sucursales = sucursales.order_by("-actualizado_en")
    else:
        sucursales = sucursales.order_by("orden", "nombre")

    tipos_qs = TipoReposicion.objects.only("id", "nombre").order_by("nombre")

    context = {
        "sucursales": sucursales,
        "clientes": Cliente.objects.order_by("nombre"),
        "regiones": Region.objects.order_by("nombre"),
        "comunas": Comuna.objects.select_related("region").order_by("nombre"),
        "tipos_reposicion": tipos_qs,
        "tipos_reposicion_count": tipos_qs.count(),
        "sucursal_form": SucursalForm(),
        "f_cliente": f_cliente,
        "f_q": f_q,
        "f_codigo": f_codigo,
        "f_o": f_o,
    }
    return render(request, "core/sucursales/sucursales_admin.html", context)


@login_required
@require_POST
@transaction.atomic
def sucursal_editar(request, pk):
    obj = get_object_or_404(Sucursal, pk=pk)
    post = request.POST.copy()

    if post.get("cliente_id"):
        post["cliente"] = post["cliente_id"]

    form = SucursalForm(post, instance=obj)

    if form.is_valid():
        try:
            obj = form.save(commit=False)
            obj.save()
            form.save_m2m()
            messages.success(request, "Sucursal actualizada correctamente.")
        except ValidationError as ve:
            for field, errs in ve.message_dict.items():
                for err in errs:
                    messages.error(request, f"[{field}] {err}")
        except IntegrityError:
            messages.error(request, "No se pudo actualizar la sucursal (código duplicado u otra restricción).")
        return redirect(_next_or_clientes(request))

    for field, errs in form.errors.items():
        for err in errs:
            messages.error(request, f"[{field}] {err}")
    return redirect(_next_or_clientes(request))


@login_required
@require_POST
@transaction.atomic
def sucursal_eliminar(request, pk):
    obj = get_object_or_404(Sucursal, pk=pk)
    nombre = obj.nombre
    try:
        obj.delete()
        messages.success(request, f"Sucursal «{nombre}» eliminada.")
    except IntegrityError:
        messages.error(request, "No se pudo eliminar la sucursal por una restricción de integridad.")
    return redirect(_next_or_clientes(request))


# ============================================================
# Configuración (categorías / unidades)
# ============================================================

def configuracion_view(request):
    categorias = Categoria.objects.all()
    unidades = Unidad.objects.all()
    return render(request, "core/configuracion/configuracion.html", {
        "categorias": categorias,
        "unidades": unidades,
        "form_categoria": CategoriaForm(),
        "form_unidad": UnidadForm(),
    })


# ---- Categorías ----

def categoria_create(request):
    if request.method != "POST":
        return redirect("configuracion")
    form = CategoriaForm(request.POST)
    if form.is_valid():
        try:
            form.save()
            messages.success(request, "Categoría creada correctamente.")
        except IntegrityError:
            messages.error(request, "Ya existe una categoría con ese nombre.")
    else:
        messages.error(request, "Revisa los datos del formulario.")
    return redirect("configuracion")


def categoria_update(request, pk):
    categoria = get_object_or_404(Categoria, pk=pk)
    if request.method == "POST":
        form = CategoriaForm(request.POST, instance=categoria)
        if form.is_valid():
            try:
                form.save()
                messages.success(request, "Categoría actualizada.")
            except IntegrityError:
                messages.error(request, "Ya existe una categoría con ese nombre.")
        else:
            messages.error(request, "Revisa los datos del formulario.")
    return redirect("configuracion")


def categoria_delete(request, pk):
    categoria = get_object_or_404(Categoria, pk=pk)
    if request.method == "POST":
        try:
            categoria.delete()
            messages.success(request, "Categoría eliminada.")
        except Exception:
            messages.error(request, "No se pudo eliminar (puede estar en uso).")
    return redirect("configuracion")


# ---- Unidades ----

def unidad_create(request):
    if request.method != "POST":
        return redirect("configuracion")
    form = UnidadForm(request.POST)
    if form.is_valid():
        try:
            form.save()
            messages.success(request, "Unidad creada correctamente.")
        except IntegrityError:
            messages.error(request, "Ya existe una unidad con ese nombre.")
    else:
        messages.error(request, "Revisa los datos del formulario.")
    return redirect("configuracion")


def unidad_update(request, pk):
    unidad = get_object_or_404(Unidad, pk=pk)
    if request.method == "POST":
        form = UnidadForm(request.POST, instance=unidad)
        if form.is_valid():
            try:
                form.save()
                messages.success(request, "Unidad actualizada.")
            except IntegrityError:
                messages.error(request, "Ya existe una unidad con ese nombre.")
        else:
            messages.error(request, "Revisa los datos del formulario.")
    return redirect("configuracion")


def unidad_delete(request, pk):
    unidad = get_object_or_404(Unidad, pk=pk)
    if request.method == "POST":
        try:
            unidad.delete()
            messages.success(request, "Unidad eliminada.")
        except Exception:
            messages.error(request, "No se pudo eliminar (puede estar en uso).")
    return redirect("configuracion")


# ============================================================
# Pagos (vista principal / historial / acciones de bonos / comisión fija)
# ============================================================

def _parse_periodo(request):
    """
    Devuelve (anio, mes, periodo_str).
    Query param ?periodo=YYYY-MM, por defecto mes actual.
    """
    p = (request.GET.get('periodo') or '').strip()
    today = date.today()
    if not p:
        return today.year, today.month, f"{today.year}-{today.month:02d}"
    try:
        a, m = p.split('-', 1)
        anio = int(a)
        mes = int(m)
        if 1 <= mes <= 12:
            return anio, mes, f"{anio}-{mes:02d}"
    except Exception:
        pass
    return today.year, today.month, f"{today.year}-{today.month:02d}"


def _get_comision_fija():
    """
    Retorna (instance, monto_decimal) de la comisión fija mensual para el rol Reponedor.
    Si no existe el rol, retorna (None, 0).
    """
    rol = Rol.objects.filter(nombre__iexact='Reponedor').first()
    if not rol:
        return None, 0
    cfg, _ = ComisionFijaReponedor.objects.get_or_create(rol=rol)
    return cfg, cfg.monto_mensual


def pagos_view(request):
    anio, mes, periodo = _parse_periodo(request)

    # Filtros
    f_q = (request.GET.get('q') or '').strip()
    f_tipo = (request.GET.get('tipo') or '').strip()
    f_activo = (request.GET.get('activo') or '').strip()

    # Base: solo reponedores
    reponedores = Usuario.objects.select_related('rol').filter(
        rol__nombre__iexact='Reponedor'
    )

    # Activo
    if f_activo == '1':
        reponedores = reponedores.filter(activo=True)
    elif f_activo == '0':
        reponedores = reponedores.filter(activo=False)
    else:
        reponedores = reponedores.filter(activo=True)

    # Vínculo
    if f_tipo in ('interno', 'externo'):
        reponedores = reponedores.filter(tipo_vinculo=f_tipo)

    # Búsqueda
    if f_q:
        reponedores = reponedores.filter(
            Q(nombre__icontains=f_q) |
            Q(apellido__icontains=f_q) |
            Q(correo__icontains=f_q)
        )

    reponedores = reponedores.order_by('nombre', 'apellido')

    # ---- Cálculo: pagos por reposiciones (prorrateo mensual) ----
    from datetime import date as _date
    first_day = _date(anio, mes, 1)
    last_day = _date(anio, mes, _mr(anio, mes)[1])

    counts = (
        Reposicion.objects
        .filter(fecha__range=(first_day, last_day), reponedor__in=reponedores)
        .values('reponedor_id', 'sucursal_id')
        .annotate(n=Count('id'))
    )
    count_map = {(row['reponedor_id'], row['sucursal_id']): min(int(row['n'] or 0), 4)
                 for row in counts}

    asg_qs = (
        AsignacionSucursal.objects
        .select_related('usuario', 'sucursal', 'sucursal__cliente')
        .filter(usuario__in=reponedores, activo=True, sucursal__activo=True)
        .order_by('usuario__nombre', 'sucursal__cliente__nombre', 'sucursal__nombre')
    )

    repos_total_map = {}
    for asg in asg_qs:
        key = (asg.usuario_id, asg.sucursal_id)
        n = count_map.get(key, 0)
        valor = int(asg.valor_mensual or 0)
        pago = (valor * n) // 4
        repos_total_map[asg.usuario_id] = repos_total_map.get(asg.usuario_id, 0) + pago

    bonos_qs = BonoReponedor.objects.filter(anio=anio, mes=mes, usuario__in=reponedores)
    bonos_map = {
        row['usuario']: int(row['total'] or 0)
        for row in bonos_qs.values('usuario').annotate(total=Sum('monto'))
    }

    filas = []
    for u in reponedores:
        repos_total = repos_total_map.get(u.id, 0)
        bonos = bonos_map.get(u.id, 0)
        total = (repos_total or 0) + (bonos or 0)
        filas.append({
            'usuario': u,
            'reposiciones_total': repos_total,
            'bonos': bonos,
            'total': total,
        })

    form_bono = BonoReponedorForm(initial={'periodo': periodo})
    form_bono.fields['usuario'].queryset = reponedores

    ctx = {
        'periodo': periodo,
        'anio': anio,
        'mes': mes,
        'dias_mes': monthrange(anio, mes)[1],

        'filas': filas,
        'form_bono': form_bono,

        # filtros ui
        'f_q': f_q,
        'f_tipo': f_tipo,
        'f_activo': f_activo,
        'tipo_choices': Usuario.EXTERNO_INTERNO,
    }
    return render(request, "core/pagos/pagos.html", ctx)


def comision_fija_update(request):
    if request.method != "POST":
        return redirect('pagos')

    base_form = UpdateComisionFijaForm.for_reponedor()
    form = UpdateComisionFijaForm(request.POST, instance=base_form.instance)

    if form.is_valid():
        form.save()
        messages.success(request, "Comisión fija mensual actualizada.")
    else:
        messages.error(request, "No se pudo actualizar la comisión.")

    periodo = request.POST.get('periodo') or ''
    f_q = (request.GET.get('q') or request.POST.get('q') or '').strip()
    f_tipo = (request.GET.get('tipo') or request.POST.get('tipo') or '').strip()
    f_activo = (request.GET.get('activo') or request.POST.get('activo') or '').strip()

    url = reverse('pagos')
    params = []
    if periodo:
        params.append(f"periodo={periodo}")
    if f_q:
        params.append(f"q={f_q}")
    if f_tipo:
        params.append(f"tipo={f_tipo}")
    if f_activo:
        params.append(f"activo={f_activo}")
    if params:
        url = f"{url}?{'&'.join(params)}"
    return redirect(url)


def bono_create(request):
    if request.method != "POST":
        return redirect('pagos')

    form = BonoReponedorForm(request.POST)

    form.fields['usuario'].queryset = Usuario.objects.filter(
        rol__nombre__iexact='Reponedor',
        activo=True
    )

    usuario_id = request.POST.get("usuario")
    if usuario_id and usuario_id.isdigit():
        asignadas_qs = (
            Sucursal.objects.filter(
                activo=True,
                asignaciones__activo=True,
                asignaciones__usuario_id=int(usuario_id),
            )
            .select_related('cliente')
            .order_by('cliente__nombre', 'nombre')
            .distinct()
        )
        form.fields['sucursal'].queryset = asignadas_qs
    else:
        form.fields['sucursal'].queryset = Sucursal.objects.none()

    if form.is_valid():
        bono = form.save()
        messages.success(request, f"Bono agregado a {bono.usuario.nombre_completo} por ${bono.monto}.")
        periodo = form.cleaned_data.get('periodo', '')
        url = reverse('pagos')
        if periodo:
            url = f"{url}?periodo={periodo}"
        return redirect(url)

    messages.error(request, "Revisa los datos del bono.")
    return redirect('pagos')


def bono_delete(request, pk):
    bono = get_object_or_404(BonoReponedor, pk=pk)
    periodo = f"{bono.anio}-{bono.mes:02d}"
    bono.delete()
    messages.success(request, "Bono eliminado.")
    return redirect(f"{reverse('pagos')}?periodo={periodo}")


def pagos_historial(request, usuario_id):
    u = get_object_or_404(Usuario, pk=usuario_id, rol__nombre__iexact='Reponedor')
    q = (request.GET.get('q') or '').strip()

    # ---- Base sin filtros para AGREGADOS ----
    bonos_all_qs = (
        BonoReponedor.objects
        .select_related('sucursal', 'sucursal__cliente')
        .filter(usuario=u)
    )

    # ---- Detalle de bonos (filtrado por q, SOLO para la tabla de abajo) ----
    bonos = bonos_all_qs
    if q:
        bonos = bonos.filter(
            Q(sucursal__nombre__icontains=q) |
            Q(sucursal__cliente__nombre__icontains=q)
        )
    bonos = bonos.order_by('-anio', '-mes', '-creado_en')

    # ---- Bonos agrupados por mes (SIN usar q) ----
    bonos_por_mes = {
        (row['anio'], row['mes']): (row['total'] or 0)
        for row in (bonos_all_qs.values('anio', 'mes').annotate(total=Sum('monto')))
    }

    # ---- Reposiciones del usuario, contadas por (año, mes, sucursal) ----
    from django.db.models.functions import ExtractYear, ExtractMonth
    rep_counts = (
        Reposicion.objects
        .filter(reponedor=u)
        .annotate(anio=ExtractYear('fecha'), mes=ExtractMonth('fecha'))
        .values('anio', 'mes', 'sucursal_id')
        .annotate(n=Count('id'))
    )

    from collections import defaultdict
    n_por_mes = defaultdict(dict)
    for row in rep_counts:
        key = (int(row['anio']), int(row['mes']))
        n_por_mes[key][row['sucursal_id']] = min(int(row['n'] or 0), 4)

    asg_qs = (
        AsignacionSucursal.objects
        .select_related('sucursal', 'sucursal__cliente')
        .filter(usuario=u, activo=True, sucursal__activo=True)
    )

    repos_por_mes = defaultdict(int)
    for (anio, mes), suc_map in n_por_mes.items():
        total_mes = 0
        for asg in asg_qs:
            n = suc_map.get(asg.sucursal_id, 0)
            if n:
                total_mes += (int(asg.valor_mensual or 0) * n) // 4
        repos_por_mes[(anio, mes)] = total_mes

    meses_keys = set(bonos_por_mes.keys()) | set(repos_por_mes.keys())
    meses_ordenados = sorted(meses_keys, key=lambda t: (t[0], t[1]), reverse=True)

    resumen = []
    for (anio, mes) in meses_ordenados:
        r_total = int(repos_por_mes.get((anio, mes), 0) or 0)
        b_total = int(bonos_por_mes.get((anio, mes), 0) or 0)
        resumen.append({
            'anio': anio,
            'mes':  mes,
            'reposiciones': r_total,
            'bonos': b_total,
            'total': r_total + b_total,
        })

    clientes = Cliente.objects.order_by('nombre')
    sucursales = Sucursal.objects.select_related('cliente').order_by('cliente__nombre', 'nombre')

    return render(request, "core/pagos/historial.html", {
        'usuario': u,
        'bonos': bonos,         # detalle (puede estar filtrado por q)
        'resumen': resumen,     # agregados correctos por mes
        'f_q': q,
        'clientes': clientes,
        'sucursales': sucursales,
    })


def bono_update(request, pk):
    bono = get_object_or_404(BonoReponedor, pk=pk)
    if request.method != "POST":
        return redirect('pagos_historial', usuario_id=bono.usuario_id)

    sucursal_id = request.POST.get('sucursal')
    concepto = (request.POST.get('concepto') or '').strip()
    q = (request.POST.get('q') or '').strip()

    raw_monto = (request.POST.get('monto') or '').strip().replace(',', '.')
    try:
        monto = Decimal(raw_monto)
    except Exception:
        messages.error(request, "Monto inválido.")
        url = reverse('pagos_historial', args=[bono.usuario_id])
        if q: url += f'?q={q}'
        return redirect(url)

    try:
        suc = Sucursal.objects.select_related('cliente').get(pk=sucursal_id)
    except Sucursal.DoesNotExist:
        messages.error(request, "Sucursal inválida.")
        url = reverse('pagos_historial', args=[bono.usuario_id])
        if q: url += f'?q={q}'
        return redirect(url)

    bono.sucursal = suc
    bono.monto = monto
    bono.concepto = concepto
    bono.save()

    messages.success(request, "Bono actualizado correctamente.")
    url = reverse('pagos_historial', args=[bono.usuario_id])
    if q: url += f'?q={q}'
    return redirect(url)


@require_GET
def sucursales_por_reponedor(request):
    uid = (request.GET.get("usuario_id") or "").strip()
    qs = Sucursal.objects.none()
    if uid.isdigit():
        qs = (
            Sucursal.objects
            .filter(
                activo=True,
                asignaciones__activo=True,
                asignaciones__usuario_id=int(uid),
            )
            .select_related("cliente")
            .order_by("cliente__nombre", "nombre")
            .distinct()
        )
    data = [{"id": s.id, "label": f"{s.cliente.nombre} — {s.nombre}"} for s in qs]
    return JsonResponse({"sucursales": data})


# ============================================================
# Reposición (reponedor / operador)
# ============================================================

MAX_LINEAS = 10

# ✅ Permite reponedor u operador (interno y externo)
@role_required(["Reponedor", "Operador"])
def reposicion_view(request):
    user = request.user
    perfil = (
        Usuario.objects
        .filter(correo__iexact=user.email)
        .select_related("rol")
        .first()
    )

    rol_label = (perfil.rol.nombre if perfil and perfil.rol else "").strip() or "—"
    rol_label_lower = rol_label.lower()
    es_operador = (rol_label_lower == "operador")

    # ---------- Clientes y Sucursales según rol ----------
    if rol_label_lower == "reponedor":
        # Reponedor (interno o externo): solo sus sucursales asignadas
        sucursales_qs = Sucursal.objects.filter(
            activo=True,
            asignaciones__usuario=perfil,
            asignaciones__activo=True
        )

        clientes_qs = (
            sucursales_qs
            .values("cliente_id", "cliente__nombre")
            .distinct()
            .order_by("cliente__nombre")
        )
        clientes = [
            {"id": row["cliente_id"], "nombre": row["cliente__nombre"]}
            for row in clientes_qs
        ]
        cliente_unico = clientes[0] if len(clientes) == 1 else None

    else:
        # Operador: ve todas (si tu lógica es otra, ajusta aquí)
        sucursales_qs = Sucursal.objects.filter(activo=True)
        clientes = list(
            Cliente.objects.filter(activo=True)
            .order_by("nombre")
            .values("id", "nombre")
        )
        cliente_unico = None

    sucursales = list(
        sucursales_qs
        .order_by("cliente__nombre", "nombre")
        .values("id", "nombre", "direccion", "cliente_id")
    )

    # ---------- Datos maestros ----------
    unidades = list(
        Unidad.objects.all().order_by("nombre").values("id", "nombre", "cantidad")
    )

    productos = list(
        Producto.objects.filter(activo=True)
        .select_related("unidad")
        .order_by("nombre")
        .values("id", "nombre", "sku", "unidad__nombre", "unidad__cantidad")
    )
    productos = [{
        "id": p["id"],
        "nombre": p["nombre"],
        "sku": p["sku"],
        "unidad_nombre": p["unidad__nombre"] or "",
        "unidad_cantidad": p["unidad__cantidad"] or 1,
    } for p in productos]

    # Lista de reponedores (solo para operador)
    reponedores = []
    if es_operador:
        reps_qs = (
            Usuario.objects
            .filter(
                rol__nombre__iexact="Reponedor",
                activo=True,
            )
            .order_by("apellido", "nombre")
            .values("id", "nombre", "apellido", "correo", "tipo_vinculo")
        )
        reponedores = [{
            "id": r["id"],
            "correo": r["correo"],
            "nombre_completo": f'{r["nombre"]} {r["apellido"]}'.strip(),
            "tipo": ((r.get("tipo_vinculo") or "").strip().title() or "—"),
        } for r in reps_qs]

    # ---------- POST ----------
    if request.method == "POST":
        reponedor_id = request.POST.get("reponedor_id")
        sucursal_id  = request.POST.get("sucursal_id")
        fecha_str    = request.POST.get("fecha")
        comentario   = (request.POST.get("comentario") or "").strip()

        # GEO (opcionales)
        lat_str = request.POST.get("latitud") or ""
        lng_str = request.POST.get("longitud") or ""
        try:
            lat_val = float(lat_str) if lat_str else None
        except Exception:
            lat_val = None
        try:
            lng_val = float(lng_str) if lng_str else None
        except Exception:
            lng_val = None

        # líneas (arrays)
        prod_ids   = request.POST.getlist("producto_id[]") or request.POST.getlist("producto_id")
        cantidades = request.POST.getlist("cantidad[]")    or request.POST.getlist("cantidad")
        unidad_ids = request.POST.getlist("unidad_id[]")   or request.POST.getlist("unidad_id")

        # Si NO es operador, el reponedor es el propio usuario logueado
        if not es_operador:
            reponedor_id = str(perfil.id)

        # Cabecera obligatoria
        if not (reponedor_id and sucursal_id and fecha_str):
            messages.error(request, "Faltan campos obligatorios (reponedor, fecha, sucursal).")
            return redirect("reposicion")

        # Validación reponedor elegido (operador)
        if es_operador:
            rep_ok = Usuario.objects.filter(
                id=reponedor_id,
                rol__nombre__iexact="Reponedor",
                activo=True,
            ).exists()
            if not rep_ok:
                messages.error(request, "El reponedor seleccionado no es válido.")
                return redirect("reposicion")

        # Fecha válida
        try:
            fecha_obj = datetime.fromisoformat(fecha_str).date()
        except Exception:
            messages.error(request, "La fecha enviada no es válida.")
            return redirect("reposicion")

        # Sucursal válida
        suc = get_object_or_404(Sucursal, pk=sucursal_id, activo=True)

        # Reponedor (no operador): sucursal debe estar asignada al propio perfil
        if not es_operador:
            asign_ok = AsignacionSucursal.objects.filter(
                usuario_id=perfil.id,
                sucursal_id=sucursal_id,
                activo=True
            ).exists()
            if not asign_ok:
                messages.error(request, "No tienes asignada esta sucursal.")
                return redirect("reposicion")

        # (Operador) coherencia cliente-sucursal si viene el cliente
        cliente_id = request.POST.get("cliente_id")
        if es_operador and cliente_id and int(cliente_id) != suc.cliente_id:
            messages.error(request, "La sucursal no corresponde al cliente seleccionado.")
            return redirect("reposicion")

        # ======== LÓGICA “MES LIBRE” ========
        first_day = date(fecha_obj.year, fecha_obj.month, 1)
        last_day  = date(fecha_obj.year, fecha_obj.month, _mr(fecha_obj.year, fecha_obj.month)[1])

        visitas_mes = (
            Reposicion.objects
            .filter(reponedor_id=reponedor_id, sucursal_id=sucursal_id, fecha__range=(first_day, last_day))
            .count()
        )
        if visitas_mes >= 4:
            messages.error(
                request,
                "Límite mensual alcanzado: ya registraste 4 reposiciones en esta sucursal este mes."
            )
            return redirect("reposicion")

        prev_rep = (
            Reposicion.objects
            .filter(reponedor_id=reponedor_id, sucursal_id=sucursal_id, fecha__lte=fecha_obj)
            .order_by('-fecha', '-id')
            .first()
        )
        next_rep = (
            Reposicion.objects
            .filter(reponedor_id=reponedor_id, sucursal_id=sucursal_id, fecha__gte=fecha_obj)
            .order_by('fecha', 'id')
            .first()
        )

        warn_days = None
        if prev_rep:
            d = (fecha_obj - prev_rep.fecha).days
            if 0 <= d < 7:
                warn_days = d
        if warn_days is None and next_rep:
            d = (next_rep.fecha - fecha_obj).days
            if 0 <= d < 7:
                warn_days = d

        if warn_days is not None and request.POST.get("confirmar_intervalo") != "1":
            if warn_days == 0:
                txt = "Hoy ya registraste una reposición en esta sucursal."
            elif warn_days == 1:
                txt = "Hace 1 día registraste una reposición en esta sucursal."
            else:
                txt = f"Hace {warn_days} días registraste una reposición en esta sucursal."
            messages.warning(request, f"{txt} Confirma para continuar (segunda confirmación).")
            return redirect("reposicion")
        # ======== /LÓGICA “MES LIBRE” ========

        # Validar líneas
        lineas = []
        total_lineas_enviadas = max(len(prod_ids), len(cantidades), len(unidad_ids))
        for i in range(total_lineas_enviadas):
            pid = (prod_ids[i] if i < len(prod_ids) else "").strip()
            qty = (cantidades[i] if i < len(cantidades) else "").strip()
            uid = (unidad_ids[i] if i < len(unidad_ids) else "").strip()

            if not pid and not qty and not uid:
                continue

            if not pid:
                messages.error(request, f"Línea {i+1}: debes seleccionar un producto.")
                return redirect("reposicion")

            try:
                qty_int = int(qty)
                if qty_int < 0:
                    raise ValueError()
            except Exception:
                messages.error(request, f"Línea {i+1}: la cantidad debe ser un entero ≥ 0.")
                return redirect("reposicion")

            prod = Producto.objects.filter(id=pid, activo=True).select_related("unidad").first()
            if not prod:
                messages.error(request, f"Línea {i+1}: producto inválido o inactivo.")
                return redirect("reposicion")

            unidad_obj = None
            if uid:
                unidad_obj = Unidad.objects.filter(id=uid).first()
                if not unidad_obj:
                    messages.error(request, f"Línea {i+1}: unidad inválida.")
                    return redirect("reposicion")

            lineas.append((prod, unidad_obj, qty_int))

        if not lineas:
            messages.error(request, "Debes ingresar al menos un producto.")
            return redirect("reposicion")

        if len(lineas) > MAX_LINEAS:
            messages.error(request, f"Máximo {MAX_LINEAS} productos por reposición.")
            return redirect("reposicion")

        # === Archivos: FOTO OBLIGATORIA ===
        files = request.FILES.getlist("archivos")
        if not files:
            messages.error(request, "Debes adjuntar al menos una foto.")
            return redirect("reposicion")

        tiene_imagen = any(
            (getattr(f, "content_type", "") or "").lower().startswith("image/")
            for f in files
        )
        if not tiene_imagen:
            messages.error(request, "Debes adjuntar al menos una FOTO (imagen).")
            return redirect("reposicion")
        # === /Archivos ===

        try:
            with transaction.atomic():
                geo_kwargs = {}
                if lat_val is not None:
                    geo_kwargs["latitud"] = lat_val
                if lng_val is not None:
                    geo_kwargs["longitud"] = lng_val

                repo = Reposicion.objects.create(
                    fecha=fecha_obj,
                    observacion=comentario,
                    sucursal=suc,
                    reponedor_id=reponedor_id,
                    **geo_kwargs,
                )

                # Guardar archivos (marca tipo por content_type)
                for f in files:
                    ctype = (getattr(f, "content_type", "") or "").lower()
                    if ctype.startswith("image/"):
                        tipo = "imagen"
                    elif ctype == "application/pdf":
                        tipo = "pdf"
                    else:
                        tipo = "otro"

                    ReposicionArchivo.objects.create(
                        reposicion=repo,
                        archivo=f,
                        nombre=getattr(f, "name", ""),
                        tipo=tipo,
                    )

                # Crear líneas
                objs = [
                    ReposicionProducto(
                        reposicion=repo,
                        producto=prod,
                        unidad=unidad_obj,
                        cantidad=qty,
                    )
                    for (prod, unidad_obj, qty) in lineas
                ]
                ReposicionProducto.objects.bulk_create(objs)

            messages.success(request, f"Reposición #{repo.id} registrada con {len(lineas)} producto(s).")
        except Exception as e:
            messages.error(request, f"Error al guardar la reposición: {e}")

        return redirect("reposicion")

    # ---------- GET: listar reposiciones ----------
    rep_q = request.GET.get("rep")
    if es_operador and rep_q:
        filtro_reponedor_id = rep_q
    else:
        filtro_reponedor_id = perfil.id

    repos_qs = (
        Reposicion.objects
        .filter(reponedor_id=filtro_reponedor_id)
        .select_related("sucursal__cliente")
        .prefetch_related("archivos", "lineas__producto__unidad", "lineas__unidad")
        .order_by("-fecha", "-id")
    )

    reposiciones = []
    for r in repos_qs:
        adj = [{"url": a.archivo.url, "nombre": a.nombre or a.archivo.name} for a in getattr(r, "archivos", []).all()]
        lineas_res = []
        for ln in r.lineas.all():
            u_nom = getattr(ln.unidad, "nombre", "") or getattr(ln.producto.unidad, "nombre", "")
            u_qty = getattr(ln.unidad, "cantidad", None) or getattr(ln.producto.unidad, "cantidad", None)
            unidad_txt = f' {u_nom}' + (f' x {u_qty}' if u_qty else '') if u_nom else ''
            lineas_res.append(f'{ln.cantidad}{unidad_txt} — {ln.producto.nombre}')
        reposiciones.append({
            "fecha": r.fecha,
            "sucursal_nombre": r.sucursal.nombre,
            "sucursal_direccion": r.sucursal.direccion,
            "comentario": r.observacion,
            "estado": "pendiente",
            "archivos": adj,
            "lineas_resumen": lineas_res,
            "ver_url": "#",
            "borrar_url": "#",
            "puede_borrar": es_operador or (perfil and perfil.id == r.reponedor_id),
            "latitud": getattr(r, "latitud", None),
            "longitud": getattr(r, "longitud", None),
        })

    ultimas_qs = (
        Reposicion.objects
        .filter(reponedor_id=filtro_reponedor_id)
        .values('sucursal_id')
        .annotate(ultima=Max('fecha'))
    )
    ultimas_rep_suc = {
        row['sucursal_id']: row['ultima'].isoformat()
        for row in ultimas_qs if row['ultima']
    }

    ctx = {
        "rol_label": rol_label,
        "es_operador": es_operador,
        "reponedores": reponedores,
        "usuario_actual": perfil,
        "cliente_unico": cliente_unico,
        "clientes": clientes,
        "sucursales": sucursales,
        "unidades": unidades,
        "productos": productos,
        "reposiciones": reposiciones,
        "hoy": date.today().isoformat(),
        "max_lineas": MAX_LINEAS,
        "ultimas_rep_suc": ultimas_rep_suc,
    }

    return render(request, "core/reposicion/reposicion.html", ctx)


@login_required
def reposicion_operador_view(request):
    # ---- Permisos: operador o superusuario ----
    user = request.user
    perfil = (
        Usuario.objects
        .filter(correo__iexact=user.email)
        .select_related("rol")
        .first()
    )
    rol_label = (perfil.rol.nombre if perfil and perfil.rol else "").strip().lower() if perfil else ""
    if not (user.is_superuser or rol_label == "operador"):
        messages.error(request, "No tienes permiso para acceder a esta pantalla.")
        return redirect("reposicion")

    es_operador = True  # forzamos modo operador

    # ====== Reponedores (TODOS: internos y externos) ======
    reps_qs = (
        Usuario.objects
        .filter(rol__nombre__iexact="Reponedor", activo=True)
        .order_by("apellido", "nombre")
        .values("id", "nombre", "apellido", "correo", "tipo_vinculo")
    )
    reponedores = [{
        "id": r["id"],
        "correo": r["correo"],
        "nombre_completo": f'{r["nombre"]} {r["apellido"]}'.strip(),
        "tipo": ((r.get("tipo_vinculo") or "").strip().title() or "—"),
    } for r in reps_qs]

    # Reponedor seleccionado (para armar clientes/sucursales asignados)
    rep_q = request.GET.get("rep")
    try:
        rep_sel_id = int(rep_q) if rep_q else None
    except Exception:
        rep_sel_id = None

    rep_sel_ok = False
    if rep_sel_id:
        rep_sel_ok = Usuario.objects.filter(
            id=rep_sel_id, rol__nombre__iexact="Reponedor", activo=True
        ).exists()

    # ---------- Clientes y Sucursales según reponedor seleccionado ----------
    if rep_sel_ok:
        sucursales_qs = Sucursal.objects.filter(
            activo=True,
            asignaciones__usuario_id=rep_sel_id,
            asignaciones__activo=True
        )

        clientes_qs = (
            sucursales_qs
            .values("cliente_id", "cliente__nombre")
            .distinct()
            .order_by("cliente__nombre")
        )
        clientes = [
            {"id": row["cliente_id"], "nombre": row["cliente__nombre"]}
            for row in clientes_qs
        ]
        cliente_unico = clientes[0] if len(clientes) == 1 else None

        sucursales = list(
            sucursales_qs
            .order_by("cliente__nombre", "nombre")
            .values("id", "nombre", "direccion", "cliente_id")
        )
    else:
        clientes = []
        cliente_unico = None
        sucursales = []

    # ---------- Datos maestros ----------
    unidades = list(
        Unidad.objects.all().order_by("nombre").values("id", "nombre", "cantidad")
    )

    productos = list(
        Producto.objects.filter(activo=True)
        .select_related("unidad")
        .order_by("nombre")
        .values("id", "nombre", "sku", "unidad__nombre", "unidad__cantidad")
    )
    productos = [{
        "id": p["id"],
        "nombre": p["nombre"],
        "sku": p["sku"],
        "unidad_nombre": p["unidad__nombre"] or "",
        "unidad_cantidad": p["unidad__cantidad"] or 1,
    } for p in productos]

    # ---------- POST ----------
    if request.method == "POST":
        reponedor_id = request.POST.get("reponedor_id")
        sucursal_id  = request.POST.get("sucursal_id")
        fecha_str    = request.POST.get("fecha")
        comentario   = (request.POST.get("comentario") or "").strip()

        # GEO (opcionales; en el template de operador no se envían)
        lat_str = request.POST.get("latitud") or ""
        lng_str = request.POST.get("longitud") or ""
        try:
            lat_val = float(lat_str) if lat_str else None
        except Exception:
            lat_val = None
        try:
            lng_val = float(lng_str) if lng_str else None
        except Exception:
            lng_val = None

        # líneas (arrays)
        prod_ids   = request.POST.getlist("producto_id[]") or request.POST.getlist("producto_id")
        cantidades = request.POST.getlist("cantidad[]")    or request.POST.getlist("cantidad")
        unidad_ids = request.POST.getlist("unidad_id[]")   or request.POST.getlist("unidad_id")

        # Cabecera obligatoria
        if not (reponedor_id and sucursal_id and fecha_str):
            messages.error(request, "Faltan campos obligatorios (reponedor, fecha, sucursal).")
            return _redir_rep("reposicion_operador", reponedor_id)

        # Validación reponedor elegido (activos, sin exigir tipo_vinculo)
        rep_ok = Usuario.objects.filter(
            id=reponedor_id,
            rol__nombre__iexact="Reponedor",
            activo=True,
        ).exists()
        if not rep_ok:
            messages.error(request, "El reponedor seleccionado no es válido.")
            return _redir_rep("reposicion_operador", reponedor_id)

        # Fecha válida
        try:
            fecha_obj = datetime.fromisoformat(fecha_str).date()
        except Exception:
            messages.error(request, "La fecha enviada no es válida.")
            return _redir_rep("reposicion_operador", reponedor_id)

        # Sucursal válida
        suc = get_object_or_404(Sucursal, pk=sucursal_id, activo=True)

        # (Operador) coherencia cliente-sucursal si viene el cliente
        cliente_id = request.POST.get("cliente_id")
        if cliente_id and int(cliente_id) != suc.cliente_id:
            messages.error(request, "La sucursal no corresponde al cliente seleccionado.")
            return _redir_rep("reposicion_operador", reponedor_id)

        # Reponedor: sucursal debe estar asignada al reponedor elegido
        asign_ok = AsignacionSucursal.objects.filter(
            usuario_id=reponedor_id,
            sucursal_id=sucursal_id,
            activo=True
        ).exists()
        if not asign_ok:
            messages.error(request, "La sucursal seleccionada no está asignada al reponedor elegido.")
            return _redir_rep("reposicion_operador", reponedor_id)

        # ======== LÓGICA “MES LIBRE” ========
        first_day = date(fecha_obj.year, fecha_obj.month, 1)
        last_day  = date(fecha_obj.year, fecha_obj.month, _mr(fecha_obj.year, fecha_obj.month)[1])

        visitas_mes = (
            Reposicion.objects
            .filter(reponedor_id=reponedor_id, sucursal_id=sucursal_id, fecha__range=(first_day, last_day))
            .count()
        )
        if visitas_mes >= 4:
            messages.error(
                request,
                "Límite mensual alcanzado: ya registraste 4 reposiciones en esta sucursal este mes."
            )
            return _redir_rep("reposicion_operador", reponedor_id)

        prev_rep = (
            Reposicion.objects
            .filter(reponedor_id=reponedor_id, sucursal_id=sucursal_id, fecha__lte=fecha_obj)
            .order_by('-fecha', '-id')
            .first()
        )
        next_rep = (
            Reposicion.objects
            .filter(reponedor_id=reponedor_id, sucursal_id=sucursal_id, fecha__gte=fecha_obj)
            .order_by('fecha', 'id')
            .first()
        )

        warn_days = None
        if prev_rep:
            d = (fecha_obj - prev_rep.fecha).days
            if 0 <= d < 7:
                warn_days = d
        if warn_days is None and next_rep:
            d = (next_rep.fecha - fecha_obj).days
            if 0 <= d < 7:
                warn_days = d

        confirm_ok = str(request.POST.get("confirmar_intervalo", "")).strip().lower() in {"1","true","yes","on"}
        if warn_days is not None and not confirm_ok:
            if warn_days == 0:
                txt = "Hoy ya registraste una reposición en esta sucursal."
            elif warn_days == 1:
                txt = "Hace 1 día registraste una reposición en esta sucursal."
            else:
                txt = f"Hace {warn_days} días registraste una reposición en esta sucursal."
            messages.warning(request, f"{txt} Confirma para continuar (segunda confirmación).")
            return _redir_rep("reposicion_operador", request.POST.get("reponedor_id"))

        # ======== /LÓGICA “MES LIBRE” ========

        # Validar líneas
        lineas = []
        total_lineas_enviadas = max(len(prod_ids), len(cantidades), len(unidad_ids))
        for i in range(total_lineas_enviadas):
            pid = (prod_ids[i] if i < len(prod_ids) else "").strip()
            qty = (cantidades[i] if i < len(cantidades) else "").strip()
            uid = (unidad_ids[i] if i < len(unidad_ids) else "").strip()

            if not pid and not qty and not uid:
                continue

            if not pid:
                messages.error(request, f"Línea {i+1}: debes seleccionar un producto.")
                return _redir_rep("reposicion_operador", reponedor_id)

            try:
                qty_int = int(qty)
                if qty_int < 0:
                    raise ValueError()
            except Exception:
                messages.error(request, f"Línea {i+1}: la cantidad debe ser un entero ≥ 0.")
                return _redir_rep("reposicion_operador", reponedor_id)

            prod = Producto.objects.filter(id=pid, activo=True).select_related("unidad").first()
            if not prod:
                messages.error(request, f"Línea {i+1}: producto inválido o inactivo.")
                return _redir_rep("reposicion_operador", reponedor_id)

            unidad_obj = None
            if uid:
                unidad_obj = Unidad.objects.filter(id=uid).first()
                if not unidad_obj:
                    messages.error(request, f"Línea {i+1}: unidad inválida.")
                    return _redir_rep("reposicion_operador", reponedor_id)

            lineas.append((prod, unidad_obj, qty_int))

        if not lineas:
            messages.error(request, "Debes ingresar al menos un producto.")
            return _redir_rep("reposicion_operador", reponedor_id)

        # MAX_LINEAS se asume definido como constante o setting
        if len(lineas) > MAX_LINEAS:
            messages.error(request, f"Máximo {MAX_LINEAS} productos por reposición.")
            return _redir_rep("reposicion_operador", reponedor_id)

        # === Archivos: **OPCIONALES** en operador ===
        files = request.FILES.getlist("archivos") or []
        files = [f for f in files if getattr(f, "size", 0)]
        # Si llegan, los guardamos; si no, continuamos sin bloquear.
        # === /Archivos ===

        try:
            with transaction.atomic():
                geo_kwargs = {}
                if lat_val is not None:
                    geo_kwargs["latitud"] = lat_val
                if lng_val is not None:
                    geo_kwargs["longitud"] = lng_val

                repo = Reposicion.objects.create(
                    fecha=fecha_obj,
                    observacion=comentario,
                    sucursal=suc,
                    reponedor_id=reponedor_id,
                    **geo_kwargs,
                )

                # Guardar archivos (marca tipo por content_type)
                for f in files:
                    ctype = (getattr(f, "content_type", "") or "").lower()
                    if ctype.startswith("image/"):
                        tipo = "imagen"
                    elif ctype == "application/pdf":
                        tipo = "pdf"
                    else:
                        tipo = "otro"

                    ReposicionArchivo.objects.create(
                        reposicion=repo,
                        archivo=f,
                        nombre=getattr(f, "name", ""),
                        tipo=tipo,
                    )

                # Crear líneas
                objs = [
                    ReposicionProducto(
                        reposicion=repo,
                        producto=prod,
                        unidad=unidad_obj,
                        cantidad=qty,
                    )
                    for (prod, unidad_obj, qty) in lineas
                ]
                ReposicionProducto.objects.bulk_create(objs)

            messages.success(request, f"Reposición #{repo.id} registrada con {len(lineas)} producto(s).")
        except Exception as e:
            messages.error(request, f"Error al guardar la reposición: {e}")

        return _redir_rep("reposicion_operador", reponedor_id)

    # ---------- GET: listar reposiciones ----------
    repos_qs = Reposicion.objects.all()
    if rep_sel_ok:
        repos_qs = repos_qs.filter(reponedor_id=rep_sel_id)

    repos_qs = (
        repos_qs
        .select_related("sucursal__cliente")
        .prefetch_related("archivos", "lineas__producto__unidad", "lineas__unidad")
        .order_by("-fecha", "-id")
    )

    reposiciones = []
    for r in repos_qs:
        adj = [{"url": a.archivo.url, "nombre": a.nombre or a.archivo.name} for a in getattr(r, "archivos", []).all()]
        lineas_res = []
        for ln in r.lineas.all():
            u_nom = getattr(ln.unidad, "nombre", "") or getattr(ln.producto.unidad, "nombre", "")
            u_qty = getattr(ln.unidad, "cantidad", None) or getattr(ln.producto.unidad, "cantidad", None)
            unidad_txt = f' {u_nom}' + (f' x {u_qty}' if u_qty else '') if u_nom else ''
            lineas_res.append(f'{ln.cantidad}{unidad_txt} — {ln.producto.nombre}')
        reposiciones.append({
            "fecha": r.fecha,
            "sucursal_nombre": r.sucursal.nombre,
            "sucursal_direccion": r.sucursal.direccion,
            "comentario": r.observacion,
            "estado": "pendiente",
            "archivos": adj,
            "lineas_resumen": lineas_res,
            "ver_url": "#",
            "borrar_url": "#",
            "puede_borrar": True,
            "latitud": getattr(r, "latitud", None),
            "longitud": getattr(r, "longitud", None),
        })

    # Últimas repos por sucursal SOLO del reponedor seleccionado (para 2a confirmación)
    ultimas_rep_suc = {}
    if rep_sel_ok:
        ultimas_qs = (
            Reposicion.objects
            .filter(reponedor_id=rep_sel_id)
            .values('sucursal_id')
            .annotate(ultima=Max('fecha'))
        )
        ultimas_rep_suc = {
            row['sucursal_id']: row['ultima'].isoformat()
            for row in ultimas_qs if row['ultima']
        }

    ctx = {
        "rol_label": rol_label or ("superuser" if user.is_superuser else "operador"),
        "es_operador": es_operador,
        "reponedores": reponedores,
        "rep_sel_id": rep_sel_id,  # útil para preseleccionar en el template
        "usuario_actual": perfil,
        "cliente_unico": cliente_unico,
        "clientes": clientes,
        "sucursales": sucursales,
        "unidades": unidades,
        "productos": productos,
        "reposiciones": reposiciones,
        "hoy": date.today().isoformat(),
        "max_lineas": MAX_LINEAS,          # Se asume definida en settings o constante
        "ultimas_rep_suc": ultimas_rep_suc,
    }
    return render(request, "core/reposicion/reposicion_operador.html", ctx)

