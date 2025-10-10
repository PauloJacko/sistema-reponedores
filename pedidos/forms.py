from django import forms
from django.forms import inlineformset_factory
from .models import Pedido, PedidoItem, PedidoEstados

class PedidoForm(forms.ModelForm):
    class Meta:
        model = Pedido
        fields = ["cliente", "estado", "notas"]
        widgets = {
            "cliente": forms.Select(attrs={"class": "form-select"}),
            "estado": forms.Select(attrs={"class": "form-select"}),
            "notas": forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "Notas..."}),
        }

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
    """Form sencillo para cambiar estado respetando el grafo."""
    class Meta:
        model = Pedido
        fields = ["estado"]
        widgets = {
            "estado": forms.Select(attrs={"class": "form-select form-select-sm"})
        }

    def __init__(self, *args, **kwargs):
        self.pedido = kwargs.pop("pedido", None)
        super().__init__(*args, **kwargs)
        if self.pedido:
            actuales = [self.pedido.estado] + list(PedidoEstados.GRAPH.get(self.pedido.estado, set()))
            self.fields["estado"].choices = [(k, v) for k, v in self.fields["estado"].choices if k in actuales]

    def clean_estado(self):
        nuevo = self.cleaned_data["estado"]
        if self.pedido and not self.pedido.can_change_to(nuevo):
            raise forms.ValidationError("Transición de estado no permitida.")
        return nuevo
