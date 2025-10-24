# core/validators.py
import re
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

_RUT_CLEAN_RE = re.compile(r"[^0-9kK]")

def limpiar_rut(value: str) -> str:
    """Elimina puntos/guiones/espacios y retorna RUT en forma 'XXXXXXXXDV' con DV en mayúscula."""
    val = (value or "").strip()
    val = _RUT_CLEAN_RE.sub("", val).upper()
    return val

def calcular_dv(cuerpo: str) -> str:
    """Calcula dígito verificador (K para 10). `cuerpo` solo dígitos."""
    suma, multiplicador = 0, 2
    for d in reversed(cuerpo):
        suma += int(d) * multiplicador
        multiplicador = 2 if multiplicador == 7 else multiplicador + 1
    resto = 11 - (suma % 11)
    if resto == 11:
        return "0"
    if resto == 10:
        return "K"
    return str(resto)

def validar_rut(value: str):
    """
    Valida formato y DV. Acepta '12.345.678-5', '12345678-5', '123456785', etc.
    Guarda limpio en BD (normalizaremos en save()).
    """
    raw = limpiar_rut(value)
    if len(raw) < 2:
        raise ValidationError(_("RUT inválido."))

    cuerpo, dv = raw[:-1], raw[-1]
    if not cuerpo.isdigit():
        raise ValidationError(_("RUT inválido: el cuerpo debe ser numérico."))

    # Largo típico 7–9 dígitos; permitimos 6–9 para flexibilidad
    if not (6 <= len(cuerpo) <= 9):
        raise ValidationError(_("RUT inválido: largo fuera de rango."))

    esperado = calcular_dv(cuerpo)
    if dv != esperado:
        raise ValidationError(_("RUT inválido: dígito verificador no coincide."))
    
def formatear_rut(value: str) -> str:
    raw = limpiar_rut(value)
    if len(raw) < 2:
        return value or ""
    cuerpo, dv = raw[:-1], raw[-1]
    partes = []
    while cuerpo:
        partes.append(cuerpo[-3:])
        cuerpo = cuerpo[:-3]
    return f"{'.'.join(reversed(partes))}-{dv}"

