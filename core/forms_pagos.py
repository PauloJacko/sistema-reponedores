from django import forms
from decimal import Decimal
from .models import BonoReponedor, ComisionFijaReponedor, Rol, Sucursal

class PeriodoField(forms.CharField):
    """
    Espera 'YYYY-MM'. Úsalo para mantener/volver al periodo en la UI.
    """
    def clean(self, value):
        value = super().clean(value or '')
        if not value:
            return ''
        try:
            anio_str, mes_str = value.split('-', 1)
            anio = int(anio_str)
            mes = int(mes_str)
            if not (1 <= mes <= 12):
                raise ValueError
        except Exception:
            raise forms.ValidationError("Período inválido. Usa formato YYYY-MM.")
        return value

class UpdateComisionFijaForm(forms.ModelForm):
    class Meta:
        model = ComisionFijaReponedor
        fields = ['monto_mensual']
        widgets = {
            'monto_mensual': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.01'}),
        }

    @classmethod
    def for_reponedor(cls):
        rol = Rol.objects.filter(nombre__iexact='Reponedor').first()
        instance = None
        if rol:
            instance, _ = ComisionFijaReponedor.objects.get_or_create(rol=rol, defaults={'monto_mensual': Decimal('0.00')})
        return cls(instance=instance)

class BonoReponedorForm(forms.ModelForm):
    periodo = PeriodoField(required=True, widget=forms.HiddenInput())

    class Meta:
        model = BonoReponedor
        fields = ['usuario', 'sucursal', 'monto', 'concepto']
        widgets = {
            'usuario': forms.Select(attrs={'class':'form-select'}),
            'sucursal': forms.Select(attrs={'class':'form-select'}),
            'monto': forms.NumberInput(attrs={'class':'form-control', 'min': 0, 'step': '0.01'}),
            'concepto': forms.TextInput(attrs={'class':'form-control', 'placeholder':'Ej: Meta reposiciones, desempeño, etc.'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Ordenar sucursales por cliente y nombre
        self.fields['sucursal'].queryset = (Sucursal.objects
                                            .select_related('cliente')
                                            .order_by('cliente__nombre', 'nombre'))

    def save(self, commit=True):
        obj = super().save(commit=False)
        anio_str, mes_str = self.cleaned_data['periodo'].split('-', 1)
        obj.anio = int(anio_str)
        obj.mes = int(mes_str)
        if commit:
            obj.save()
        return obj
