from django import forms
from django.forms import inlineformset_factory
from django.core.exceptions import ValidationError

from .models import Pedido, PedidoItem, PedidoEstados


# --- Helper: estados que requieren factura ---
def _estado_requiere_factura(estado: str) -> bool:
    return estado in {
        PedidoEstados.FACTURA,
        PedidoEstados.ARMADO,
        PedidoEstados.EN_RUTA,
        PedidoEstados.ENTREGADO,
    }


class PedidoForm(forms.ModelForm):
    class Meta:
        model = Pedido
        fields = ["cliente", "estado", "factura_numero", "fecha_factura", "notas"]
        widgets = {
            "cliente": forms.Select(attrs={"class": "form-select"}),
            "estado": forms.Select(attrs={"class": "form-select"}),
            "factura_numero": forms.NumberInput(attrs={
                "class": "form-control", "min": "1", "step": "1", "inputmode": "numeric",
                "placeholder": "Ej: 123456"
            }),
            "fecha_factura": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
            "notas": forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "Notas..."}),
        }

    def clean(self):
        cleaned = super().clean()
        estado = cleaned.get("estado")
        factura_numero = cleaned.get("factura_numero")
        # Si quisieras exigir también la fecha cuando se requiere factura:
        # fecha_factura = cleaned.get("fecha_factura")

        if estado and _estado_requiere_factura(estado) and not factura_numero:
            raise ValidationError("Debes indicar el número de factura para este estado.")

        return cleaned


class PedidoItemForm(forms.ModelForm):
    class Meta:
        model = PedidoItem
        fields = ["producto", "cantidad", "precio_unitario"]
        widgets = {
            "producto": forms.Select(attrs={"class": "form-select producto-select"}),
            "cantidad": forms.NumberInput(attrs={
                "class": "form-control", "min": "1", "step": "1", "inputmode": "numeric"
            }),
            "precio_unitario": forms.NumberInput(attrs={
                "class": "form-control", "min": "0", "step": "1", "inputmode": "numeric"
            }),
        }


# === Formsets ===
# Crear: al menos 1 ítem, sin checkbox DELETE
PedidoItemFormSetCreate = inlineformset_factory(
    parent_model=Pedido,
    model=PedidoItem,
    form=PedidoItemForm,
    fields=["producto", "cantidad", "precio_unitario"],
    extra=1,
    can_delete=False,
    min_num=1,
    validate_min=True,
)

# Editar: sin filas extra, con checkbox DELETE
PedidoItemFormSetEdit = inlineformset_factory(
    parent_model=Pedido,
    model=PedidoItem,
    form=PedidoItemForm,
    fields=["producto", "cantidad", "precio_unitario"],
    extra=0,
    can_delete=True,
)


class PedidoEstadoForm(forms.ModelForm):
    """
    Form sencillo para cambiar estado respetando el grafo.
    Ahora permite capturar factura_numero/fecha_factura cuando el estado destino lo requiere.
    """
    class Meta:
        model = Pedido
        fields = ["estado", "factura_numero", "fecha_factura"]
        widgets = {
            "estado": forms.Select(attrs={"class": "form-select form-select-sm"}),
            "factura_numero": forms.NumberInput(attrs={
                "class": "form-control form-control-sm",
                "min": "1", "step": "1", "inputmode": "numeric",
                "placeholder": "Nº factura"
            }),
            "fecha_factura": forms.DateInput(attrs={"class": "form-control form-control-sm", "type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        self.pedido = kwargs.pop("pedido", None)
        super().__init__(*args, **kwargs)

        # Limitar choices a los permitidos desde el estado actual
        if self.pedido:
            actuales = [self.pedido.estado] + list(PedidoEstados.GRAPH.get(self.pedido.estado, set()))
            self.fields["estado"].choices = [
                (k, v) for k, v in self.fields["estado"].choices if k in actuales
            ]

    def clean(self):
        cleaned = super().clean()
        nuevo = cleaned.get("estado")
        factura_numero = cleaned.get("factura_numero")
        # fecha_factura = cleaned.get("fecha_factura")  # opcional

        # Validar transición en sí
        if self.pedido and nuevo and not self.pedido.can_change_to(nuevo):
            raise ValidationError("Transición de estado no permitida.")

        # Si el estado destino requiere factura, debe existir ya en el pedido o venir en el formulario
        if nuevo and _estado_requiere_factura(nuevo):
            if not (getattr(self.instance, "factura_numero", None) or factura_numero):
                raise ValidationError("Debes indicar el número de factura para este estado.")

        return cleaned
