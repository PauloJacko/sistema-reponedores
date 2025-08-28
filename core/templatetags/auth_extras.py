from django import template

register = template.Library()

@register.filter
def has_role(user, roles_csv: str) -> bool:
    """Uso: {% if request.user|has_role:'Reponedor,Operador' %} ... {% endif %}"""
    if not getattr(user, "is_authenticated", False):
        return False

    roles = [r.strip() for r in roles_csv.split(",") if r.strip()]

    # 1) Grupos nativos (si los usas)
    try:
        if user.groups.filter(name__in=roles).exists():
            return True
    except Exception:
        pass

    # 2) Tu tabla Usuario/Rol (ajusta import si tu modelo está en otra app)
    try:
        from core.models import Usuario
        correo = (user.email or "").strip()
        if correo:
            u = (Usuario.objects
                 .select_related("rol_id_rol")
                 .filter(correo_u=correo)
                 .first())
            nombre_rol = (u.rol_id_rol.nombre or "").strip() if (u and u.rol_id_rol) else ""
            return nombre_rol in roles
    except Exception:
        pass

    return False
