from django.conf import settings
from django.shortcuts import redirect
from django.urls import resolve
from django.contrib import messages

from core.models import Usuario 

class RoleRouteGuardMiddleware:
    """
    Restringe qué rutas puede visitar cada rol.
    - Reponedor: solo Reposiciones (y auth básico).
    """

    def __init__(self, get_response):
        self.get_response = get_response

        self._public_path_prefixes = {
            getattr(settings, "STATIC_URL", "/static/"),
            getattr(settings, "MEDIA_URL", "/media/"),
        }

        self._rep_allowed_names = {
            "reposicion",           # vista principal Reposiciones
            "login",
            "logout",
            "router_dashboard",
        }

        self._rep_allowed_prefix = "reposicion"

    def __call__(self, request):
        path = (request.path or "")
        for pfx in self._public_path_prefixes:
            if pfx and path.startswith(pfx):
                return self.get_response(request)

        # Si no está autenticado, no filtramos aquí (lo hará @login_required)
        user = getattr(request, "user", None)
        if not (user and user.is_authenticated):
            return self.get_response(request)

        # Superuser: sin restricciones
        if user.is_superuser:
            return self.get_response(request)

        # Obtén el perfil para ver el rol
        perfil = Usuario.objects.filter(correo__iexact=user.email).select_related("rol").first()
        if not perfil or not perfil.rol:
            # Sin perfil o sin rol, mándalo al login con mensaje genérico
            messages.error(request, "Tu perfil no tiene permisos para acceder al sistema. Contacta al administrador.")
            return redirect("login")

        rol = (perfil.rol.nombre or "").strip().lower()

        # Solo aplicamos cerrojo estricto a reponedor
        if rol == "reponedor":
            try:
                match = resolve(request.path_info)
                url_name = match.url_name or ""
            except Exception:
                # Si no se pudo resolver, bloquea por defecto
                messages.error(request, "No tienes permiso para acceder a esa sección.")
                return redirect("reposicion")

            allowed = (
                url_name in self._rep_allowed_names
                or url_name.startswith(self._rep_allowed_prefix)
            )

            if not allowed:
                messages.error(request, "No tienes permiso para acceder a esa sección.")
                return redirect("reposicion")

        return self.get_response(request)

