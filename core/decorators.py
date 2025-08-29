from functools import wraps
from django.contrib import messages
from django.shortcuts import redirect
from django.contrib.auth.decorators import login_required
from .models import Usuario

def role_required(roles: list[str], solo_interno: bool = True):
    """
    Requiere login, que exista perfil activo y (opcional) que sea interno,
    y que el rol esté dentro de `roles` (case-insensitive).
    """
    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            u = request.user
            # Superuser siempre pasa
            if u.is_superuser:
                return view_func(request, *args, **kwargs)

            perfil = (Usuario.objects
                      .filter(correo__iexact=u.email)
                      .select_related("rol")
                      .first())
            if not perfil:
                messages.error(request, "No se encontró un perfil asociado a tu correo.")
                return redirect("login")

            if not perfil.activo:
                messages.error(request, "Tu perfil está inactivo. Contacta al administrador.")
                return redirect("login")

            if solo_interno and (perfil.tipo_vinculo or "").strip().lower() != "interno":
                messages.error(request, "Solo los usuarios internos pueden acceder a esta sección.")
                return redirect("login")

            rol = (perfil.rol.nombre or "").strip().lower()
            rol_permitido = any(rol == r.strip().lower() for r in roles)
            if not rol_permitido:
                messages.error(request, "No tienes permiso para acceder a esta sección.")
                return redirect("login")

            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator
