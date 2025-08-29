from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from .forms import EmailLoginForm, UsuarioUpdateForm, UsuarioCreateForm, ProductoCreateForm, ProductoUpdateForm, ProductoForm, ClienteForm, SucursalForm, CategoriaForm, UnidadForm
from .models import Usuario, Producto, Cliente, Sucursal, Reposicion, Rol, Categoria, Unidad, Region, Comuna, BonoReponedor, ComisionFijaReponedor, ReposicionArchivo, ReposicionProducto
from django.views.decorators.http import require_POST
from django.db.models.deletion import ProtectedError
from django.db.models import Q, F, Count, Sum
from django.db import transaction, IntegrityError
from datetime import date, datetime
from calendar import monthrange
from django.urls import reverse
from .forms_pagos import UpdateComisionFijaForm, BonoReponedorForm
from decimal import Decimal
from .decorators import role_required
from django.utils import timezone

def _next_or_clientes(request):
    return request.POST.get("next") or request.GET.get("next") or "clientes"

#BASE.HTML

def base(request):
    return render(request, "core/base.html")

#===== LOGIN/LOGOUT ======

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

            perfil = (Usuario.objects
                      .filter(correo__iexact=user.email)
                      .select_related("rol")
                      .first())
            if not perfil:
                messages.error(request, "No se encontró un perfil asociado a tu correo. Contacta al administrador.")
            elif not perfil.activo:
                messages.error(request, "Tu perfil está inactivo. Contacta al administrador.")
            elif (perfil.tipo_vinculo or "").strip().lower() != "interno":
                messages.error(request, "Solo los usuarios internos pueden ingresar al sistema.")
            else:
                login(request, user)
                request.session.set_expiry(60*60*24*14 if remember else 0)
                return redirect(next_url or "router_dashboard")

    return render(request, "core/login.html", {"form": form, "next": next_url})

@login_required
def router_dashboard(request):
    u = request.user
    if u.is_superuser:
        return redirect("dashboard")

    perfil = (Usuario.objects
              .filter(correo__iexact=u.email)
              .select_related("rol")
              .first())
    if not perfil:
        logout(request)
        messages.error(request, "No se encontró un perfil asociado a tu correo. Contacta al administrador.")
        return redirect("login")

    if not perfil.activo:
        logout(request)
        messages.error(request, "Tu perfil está inactivo. Contacta al administrador.")
        return redirect("login")

    if (perfil.tipo_vinculo or "").strip().lower() != "interno":
        logout(request)
        messages.error(request, "Solo los usuarios internos pueden ingresar al sistema.")
        return redirect("login")

    rol = (perfil.rol.nombre or "").strip().lower()
    if   rol == "vendedor":
        return redirect("dashboard_vendedor")
    elif rol in ("reponedor", "operador"):
        return redirect("reposicion")
    else:
        logout(request)
        messages.error(request, "Tu perfil no tiene permisos para acceder al sistema. Contacta al administrador.")
        return redirect("login")

#DASHBOARDS

@login_required
def dashboard_superuser(request):
    # KPIs simples para arrancar
    kpis = {
        "productos":  Producto.objects.count(),
        "clientes":   Cliente.objects.count(),
        "sucursales": Sucursal.objects.count(),
        "repos":      Reposicion.objects.count(),
        "usuarios":   Usuario.objects.count(),
    }
    return render(request, "core/dashboards/dashboard.html", {"kpis": kpis})


# USUARIOS/EDITAR/ELIMINAR

@login_required
def usuarios_view(request):
    # filtros
    q = (request.GET.get("q") or "").strip()
    rol_id = request.GET.get("rol") or ""
    tipo = request.GET.get("tipo") or ""
    activo = request.GET.get("activo") or ""

    usuarios_qs = (
        Usuario.objects
        .select_related("rol", "auth_user")
        .exclude(Q(rol__nombre__iexact="admin") | Q(rol__nombre__iexact="administrador"))
        .order_by("nombre")
    )
    if q:
        usuarios_qs = usuarios_qs.filter(Q(nombre__icontains=q) | Q(apellido__icontains=q) | Q(correo__icontains=q))
    if rol_id:
        usuarios_qs = usuarios_qs.filter(rol_id=rol_id)
    if tipo in {"interno", "externo"}:
        usuarios_qs = usuarios_qs.filter(tipo_vinculo=tipo)
    if activo in {"1", "0"}:
        usuarios_qs = usuarios_qs.filter(activo=(activo == "1"))

    # POST crear desde modal
    if request.method == "POST":
        form = UsuarioCreateForm(request.POST, request.FILES)
        if form.is_valid():
            form.save()
            messages.success(request, "Usuario creado correctamente.")
            return redirect("usuarios")
        else:
            messages.error(request, "Revisa los errores del formulario.")
    else:
        form = UsuarioCreateForm()

    roles = Rol.objects.exclude(Q(nombre__iexact="admin") | Q(nombre__iexact="administrador")).order_by("nombre")

    contexto = {
        "usuarios": usuarios_qs,
        "form": form,
        "roles": roles,
        "f_q": q, "f_rol": rol_id, "f_tipo": tipo, "f_activo": activo,
        "tipo_choices": Usuario.EXTERNO_INTERNO,
    }
    return render(request, "core/usuarios/usuarios.html", contexto)

@login_required
@require_POST
def usuario_edit_view(request, pk):
    usuario = get_object_or_404(Usuario, pk=pk)
    form = UsuarioUpdateForm(request.POST, request.FILES, instance=usuario)
    if form.is_valid():
        form.save()
        messages.success(request, "Usuario actualizado correctamente.")
    else:
        messages.error(request, "Revisa los datos del formulario.")
    return redirect(request.POST.get("next") or "usuarios")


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

# PRODUCTOS/EDITAR/ELIMINAR

@login_required
def productos_view(request):
    # filtros (si los usas)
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
        "unidades": Unidad.objects.order_by("nombre"),  # <- para selects
        # filtros actuales si aplican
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

# CLIENTES

@login_required
def clientes_view(request):
    q = (request.GET.get("q") or "").strip()
    f_activo = request.GET.get("activo") or ""
    f_region = request.GET.get("region") or ""
    f_comuna = request.GET.get("comuna") or ""

    clientes = (Cliente.objects
                .all()
                .prefetch_related(
                    "sucursales",
                    "sucursales__region",
                    "sucursales__comuna"
                )
                .annotate(suc_count=Count("sucursales"))
                .order_by("nombre"))

    if q:
        clientes = clientes.filter(nombre__icontains=q)

    if f_activo in ("0", "1"):
        clientes = clientes.filter(activo=(f_activo == "1"))

    # Filtros por geografía a través de sucursales
    if f_region:
        clientes = clientes.filter(sucursales__region_id=f_region)
    if f_comuna:
        clientes = clientes.filter(sucursales__comuna_id=f_comuna)

    # Distinct porque filtramos por sucursales
    clientes = clientes.distinct()

    context = {
        "clientes": clientes,
        "regiones": Region.objects.all(),
        "comunas": Comuna.objects.select_related("region").all(),
        # persistencia de filtros
        "f_q": q,
        "f_activo": f_activo,
        "f_region": f_region,
        "f_comuna": f_comuna,
    }
    return render(request, "core/clientes/clientes.html", context)

# ----------------- CLIENTE -----------------

@login_required
@require_POST
@transaction.atomic
def cliente_crear(request):
    form = ClienteForm(request.POST)
    if form.is_valid():
        form.save()
        messages.success(request, "Cliente creado correctamente.")
        return redirect(_next_or_clientes(request))
    # Si falló, devolvemos los errores como flash y redirigimos
    for field, errs in form.errors.items():
        for err in errs:
            messages.error(request, f"[{field}] {err}")
    return redirect(_next_or_clientes(request))


@login_required
@require_POST
@transaction.atomic
def cliente_editar(request, pk):
    obj = get_object_or_404(Cliente, pk=pk)
    form = ClienteForm(request.POST, instance=obj)
    if form.is_valid():
        form.save()
        messages.success(request, "Cliente actualizado correctamente.")
        return redirect(_next_or_clientes(request))
    for field, errs in form.errors.items():
        for err in errs:
            messages.error(request, f"[{field}] {err}")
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


# ----------------- SUCURSAL -----------------

@login_required
@require_POST
@transaction.atomic
def sucursal_crear(request):

    post = request.POST.copy()
    # Mapear cliente_id -> cliente (pk)
    if post.get("cliente_id"):
        post["cliente"] = post["cliente_id"]

    form = SucursalForm(post)
    if form.is_valid():
        try:
            form.save()
            messages.success(request, "Sucursal creada correctamente.")
        except IntegrityError:
            messages.error(request, "No se pudo crear la sucursal (clave duplicada o restricción).")
        return redirect(_next_or_clientes(request))

    for field, errs in form.errors.items():
        for err in errs:
            messages.error(request, f"[{field}] {err}")
    return redirect(_next_or_clientes(request))


@login_required
@require_POST
@transaction.atomic
def sucursal_editar(request, pk):
    obj = get_object_or_404(Sucursal, pk=pk)
    post = request.POST.copy()
    # Si por UX siempre mandas cliente_id, lo mapeamos a cliente también
    if post.get("cliente_id"):
        post["cliente"] = post["cliente_id"]

    form = SucursalForm(post, instance=obj)
    if form.is_valid():
        try:
            form.save()
            messages.success(request, "Sucursal actualizada correctamente.")
        except IntegrityError:
            messages.error(request, "No se pudo actualizar la sucursal (restricción de integridad).")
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

# ------------ CONFIGURACIÓN ------------

def configuracion_view(request):
    categorias = Categoria.objects.all()
    unidades = Unidad.objects.all()
    return render(request, "core/configuracion/configuracion.html", {
        "categorias": categorias,
        "unidades": unidades,
        "form_categoria": CategoriaForm(),
        "form_unidad": UnidadForm(),
    })

# ------------ CATEGORÍAS ------------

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

# ------------- UNIDADES -------------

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

# ------------- PAGOS -------------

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

    # Comisión fija (para internos)
    comision_cfg, comision_monto = _get_comision_fija()
    form_comision = UpdateComisionFijaForm.for_reponedor()

    # Base: solo reponedores
    reponedores = Usuario.objects.select_related('rol').filter(
        rol__nombre__iexact='Reponedor'
    )

    # Activo: por defecto mostrar activos si no viene filtro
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

    # Bonos del período
    bonos_qs = BonoReponedor.objects.filter(anio=anio, mes=mes, usuario__in=reponedores)
    bonos_map = {
        row['usuario']: row['total'] or 0
        for row in bonos_qs.values('usuario').annotate(total=Sum('monto'))
    }

    # Armar filas
    filas = []
    for u in reponedores:
        bonos = bonos_map.get(u.id, 0) or 0
        comision_aplica = comision_monto if u.tipo_vinculo == 'interno' else 0
        total = (comision_aplica or 0) + (bonos or 0)
        filas.append({
            'usuario': u,
            'bonos': bonos,
            'comision': comision_aplica,
            'total': total,
        })

    # Form bono (modal crear) restringido al queryset filtrado actual
    form_bono = BonoReponedorForm(initial={'periodo': periodo})
    form_bono.fields['usuario'].queryset = reponedores

    ctx = {
        'periodo': periodo,
        'anio': anio,
        'mes': mes,
        'dias_mes': monthrange(anio, mes)[1],

        'filas': filas,
        'form_comision': form_comision,
        'comision_cfg': comision_cfg,
        'comision_monto': comision_monto,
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

    # Usar el instance del for_reponedor() para asegurar 1 sola fila por rol
    base_form = UpdateComisionFijaForm.for_reponedor()
    form = UpdateComisionFijaForm(request.POST, instance=base_form.instance)

    if form.is_valid():
        form.save()
        messages.success(request, "Comisión fija mensual actualizada.")
    else:
        messages.error(request, "No se pudo actualizar la comisión.")

    # Mantener período y filtros al volver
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
    # Limitar a reponedores activos
    form.fields['usuario'].queryset = Usuario.objects.filter(
        rol__nombre__iexact='Reponedor',
        activo=True
    )

    if form.is_valid():
        bono = form.save()
        messages.success(request, f"Bono agregado a {bono.usuario.nombre_completo} por ${bono.monto}.")
        periodo = form.cleaned_data.get('periodo', '')
        # Preservar periodo al volver
        url = reverse('pagos')
        if periodo:
            url = f"{url}?periodo={periodo}"
        return redirect(url)

    messages.error(request, "Revisa los datos del bono.")
    return redirect('pagos')


def bono_delete(request, pk):
    bono = get_object_or_404(BonoReponedor, pk=pk)
    # reconstruir periodo para volver al mismo lugar
    periodo = f"{bono.anio}-{bono.mes:02d}"
    bono.delete()
    messages.success(request, "Bono eliminado.")
    return redirect(f"{reverse('pagos')}?periodo={periodo}")


def pagos_historial(request, usuario_id):
    u = get_object_or_404(Usuario, pk=usuario_id, rol__nombre__iexact='Reponedor')

    q = (request.GET.get('q') or '').strip()

    bonos = (BonoReponedor.objects
             .select_related('sucursal', 'sucursal__cliente')
             .filter(usuario=u))

    if q:
        bonos = bonos.filter(
            Q(sucursal__nombre__icontains=q) |
            Q(sucursal__cliente__nombre__icontains=q)
        )

    bonos = bonos.order_by('-anio', '-mes', '-creado_en')

    agrupado = (bonos.values('anio', 'mes')
                .annotate(bonos_total=Sum('monto'))
                .order_by('-anio', '-mes'))

    _, comision_monto = _get_comision_fija()
    es_interno = (u.tipo_vinculo == 'interno')

    resumen = []
    for row in agrupado:
        bonos_total = row['bonos_total'] or 0
        comision = comision_monto if es_interno else 0
        resumen.append({
            'anio': row['anio'],
            'mes': row['mes'],
            'bonos': bonos_total,
            'comision': comision,
            'total': (bonos_total or 0) + (comision or 0),
        })

    # Para el modal de edición
    clientes = Cliente.objects.order_by('nombre')
    sucursales = Sucursal.objects.select_related('cliente').order_by('cliente__nombre', 'nombre')

    return render(request, "core/pagos/historial.html", {
        'usuario': u,
        'bonos': bonos,        # detalle
        'resumen': resumen,    # totales por mes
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

    # monto: acepta coma/punto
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

# ------------- REPOSICIÓN -------------


MAX_LINEAS = 10

@role_required(["Reponedor", "Operador"], solo_interno=True)
def reposicion_view(request):
    user = request.user
    perfil = (Usuario.objects
              .filter(correo__iexact=user.email)
              .select_related("rol")
              .first())
    rol_label = (perfil.rol.nombre if perfil and perfil.rol else "").strip() or "—"
    es_operador = rol_label.lower() == "operador"

    # ---------- Datos para selects ----------
    clientes = list(
        Cliente.objects.filter(activo=True)
        .order_by("nombre")
        .values("id", "nombre")
    )

    sucursales = list(
        Sucursal.objects.filter(activo=True)
        .order_by("cliente__nombre", "nombre")
        .values("id", "nombre", "direccion", "cliente_id")
    )

    unidades = list(
        Unidad.objects.all()
        .order_by("nombre")
        .values("id", "nombre", "cantidad")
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

    reponedores = []
    if es_operador:
        reps_qs = (Usuario.objects
                   .filter(rol__nombre__iexact="Reponedor",
                           activo=True,
                           tipo_vinculo__iexact="Interno")
                   .order_by("apellido", "nombre")
                   .values("id", "nombre", "apellido", "correo"))
        reponedores = [{
            "id": r["id"],
            "correo": r["correo"],
            "nombre_completo": f'{r["nombre"]} {r["apellido"]}'.strip(),
        } for r in reps_qs]

    # ---------- POST ----------
    if request.method == "POST":
        reponedor_id = request.POST.get("reponedor_id")
        cliente_id   = request.POST.get("cliente_id")
        sucursal_id  = request.POST.get("sucursal_id")
        fecha_str    = request.POST.get("fecha")
        comentario   = (request.POST.get("comentario") or "").strip()

        # === GEO === (opcionales)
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
        # === /GEO ===

        # líneas (arrays)
        prod_ids   = request.POST.getlist("producto_id[]") or request.POST.getlist("producto_id")
        cantidades = request.POST.getlist("cantidad[]")    or request.POST.getlist("cantidad")
        unidad_ids = request.POST.getlist("unidad_id[]")   or request.POST.getlist("unidad_id")

        if not es_operador:
            reponedor_id = str(perfil.id)

        # Cabecera obligatoria
        if not (reponedor_id and sucursal_id and fecha_str):
            messages.error(request, "Faltan campos obligatorios (reponedor, fecha, sucursal).")
            return redirect("reposicion")

        # Validar reponedor elegido por operador
        if es_operador:
            rep_ok = Usuario.objects.filter(
                id=reponedor_id,
                rol__nombre__iexact="Reponedor",
                activo=True,
                tipo_vinculo__iexact="Interno",
            ).exists()
            if not rep_ok:
                messages.error(request, "El reponedor seleccionado no es válido.")
                return redirect("reposicion")

        # Fecha
        try:
            fecha_obj = datetime.fromisoformat(fecha_str).date()
        except Exception:
            messages.error(request, "La fecha enviada no es válida.")
            return redirect("reposicion")

        # Sucursal
        suc = get_object_or_404(Sucursal, pk=sucursal_id, activo=True)
        if cliente_id and int(cliente_id) != suc.cliente_id:
            messages.error(request, "La sucursal no corresponde al cliente seleccionado.")
            return redirect("reposicion")

        # Parsear líneas
        lineas = []
        total_lineas_enviadas = max(len(prod_ids), len(cantidades), len(unidad_ids))
        for i in range(total_lineas_enviadas):
            pid = (prod_ids[i] if i < len(prod_ids) else "").strip()
            qty = (cantidades[i] if i < len(cantidades) else "").strip()
            uid = (unidad_ids[i] if i < len(unidad_ids) else "").strip()

            # Salta filas vacías
            if not pid and not qty and not uid:
                continue

            # Producto requerido por fila
            if not pid:
                messages.error(request, f"Línea {i+1}: debes seleccionar un producto.")
                return redirect("reposicion")

            # Cantidad requerida (>= 0)
            try:
                qty_int = int(qty)
                if qty_int < 0:
                    raise ValueError()
            except Exception:
                messages.error(request, f"Línea {i+1}: la cantidad debe ser un entero ≥ 0.")
                return redirect("reposicion")

            # Producto activo
            prod = Producto.objects.filter(id=pid, activo=True).select_related("unidad").first()
            if not prod:
                messages.error(request, f"Línea {i+1}: producto inválido o inactivo.")
                return redirect("reposicion")

            # Unidad (opcional pero si viene debe existir)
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

        files = request.FILES.getlist("archivos")

        try:
            with transaction.atomic():
                # === GEO === armamos kwargs condicionales
                geo_kwargs = {}
                if lat_val is not None:
                    geo_kwargs["latitud"] = lat_val
                if lng_val is not None:
                    geo_kwargs["longitud"] = lng_val
                # === /GEO ===

                repo = Reposicion.objects.create(
                    fecha=fecha_obj,
                    observacion=comentario,
                    sucursal=suc,
                    reponedor_id=reponedor_id,
                    **geo_kwargs,  # guarda geo si vino
                )

                # Adjuntos (si usas ReposicionArchivo)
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
    if es_operador and (rep_q := request.GET.get("rep")):
        filtro_reponedor_id = rep_q
    else:
        filtro_reponedor_id = perfil.id

    repos_qs = (Reposicion.objects
                .filter(reponedor_id=filtro_reponedor_id)
                .select_related("sucursal__cliente")
                .prefetch_related("archivos", "lineas__producto__unidad", "lineas__unidad")
                .order_by("-fecha", "-id"))

    reposiciones = []
    for r in repos_qs:
        adj = [{"url": a.archivo.url, "nombre": a.nombre or a.archivo.name} for a in getattr(r, "archivos", []).all()]
        lineas = []
        for ln in r.lineas.all():
            # Texto: "10 Cajas x 50 — Producto X"
            u_nom = getattr(ln.unidad, "nombre", "") or getattr(ln.producto.unidad, "nombre", "")
            u_qty = getattr(ln.unidad, "cantidad", None) or getattr(ln.producto.unidad, "cantidad", None)
            unidad_txt = f' {u_nom}' + (f' x {u_qty}' if u_qty else '') if u_nom else ''
            lineas.append(f'{ln.cantidad}{unidad_txt} — {ln.producto.nombre}')
        reposiciones.append({
            "fecha": r.fecha,
            "sucursal_nombre": r.sucursal.nombre,
            "sucursal_direccion": r.sucursal.direccion,
            "comentario": r.observacion,
            "estado": "pendiente",
            "archivos": adj,
            "lineas_resumen": lineas,
            "ver_url": "#",
            "borrar_url": "#",
            "puede_borrar": es_operador or (perfil and perfil.id == r.reponedor_id),
            # === GEO === expón lat/lng para usar en el front (modal o link)
            "latitud": getattr(r, "latitud", None),
            "longitud": getattr(r, "longitud", None),
            # === /GEO ===
        })

    ctx = {
        "rol_label": rol_label,
        "es_operador": es_operador,
        "reponedores": reponedores,
        "usuario_actual": perfil,
        "clientes": clientes,
        "sucursales": sucursales,
        "unidades": unidades,
        "productos": productos,
        "reposiciones": reposiciones,
        "hoy": date.today().isoformat(),
        "max_lineas": MAX_LINEAS,
    }
    return render(request, "core/reposicion/reposicion.html", ctx)


