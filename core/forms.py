import re
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.db.models import Q
from .models import Usuario, Rol, Producto, Categoria, Unidad, Cliente, Sucursal, Comuna, TipoReposicion, AsignacionSucursal
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.forms import ModelForm, inlineformset_factory
from django import forms
from core.validators import validar_rut, limpiar_rut

User = get_user_model()

def rut_base_sin_dv(raw_rut: str) -> str:
    s = re.sub(r'[^0-9kK]', '', str(raw_rut or ''))
    if len(s) >= 2:
        return re.sub(r'^0+', '', s[:-1]) or s[:-1]
    return s

# EMAIL LOGIN

class EmailLoginForm(forms.Form):
    email = forms.EmailField(label="Correo", widget=forms.EmailInput(attrs={
        "class": "form-input", "placeholder": "tu@correo.cl", "autocomplete": "email"
    }))
    password = forms.CharField(label="Contraseña", widget=forms.PasswordInput(attrs={
        "class": "form-input", "placeholder": "••••••••", "autocomplete": "current-password"
    }))
    remember_me = forms.BooleanField(required=False, initial=False, label="Recuérdame")


# CREACION Y EDICION DE USUARIOS

AuthUser = get_user_model()

class UsuarioCreateForm(forms.ModelForm):
    class Meta:
        model = Usuario
        fields = ["rut", "nombre", "apellido", "correo", "telefono", "rol", "tipo_vinculo", "activo", "foto"]
        widgets = {
            "rut": forms.TextInput(attrs={"class": "form-control", "placeholder": "12.345.678-9"}),
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "apellido": forms.TextInput(attrs={"class": "form-control"}),
            "correo": forms.EmailInput(attrs={"class": "form-control"}),
            "telefono": forms.TextInput(attrs={"class": "form-control"}),
            "rol": forms.Select(attrs={"class": "form-select"}),
            "tipo_vinculo": forms.Select(attrs={"class": "form-select"}),
            "foto": forms.ClearableFileInput(attrs={"class": "form-control"}),
        }

    def clean_rut(self):
        rut = (self.cleaned_data.get("rut") or "").strip()
        # Limpieza básica de formato (permitimos puntos/guion/kK)
        if not rut:
            raise ValidationError("El RUT es obligatorio.")
        # Puedes agregar validación de DV más adelante si quieres
        return rut

    def clean(self):
        cleaned = super().clean()
        correo = (cleaned.get("correo") or "").strip()
        rut    = (cleaned.get("rut") or "").strip()

        # Evitar conflicto: que no exista otro Usuario con mismo correo/rut
        if correo and Usuario.objects.filter(correo__iexact=correo).exists():
            self.add_error("correo", "Ya existe un usuario con este correo.")
        if rut and Usuario.objects.filter(rut__iexact=rut).exists():
            self.add_error("rut", "Ya existe un usuario con este RUT.")
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        usuario: Usuario = super().save(commit=False)

        correo = (self.cleaned_data.get("correo") or "").strip()
        rut    = (self.cleaned_data.get("rut") or "").strip()
        activo = bool(self.cleaned_data.get("activo"))

        # 1) Crear/actualizar auth_user por correo
        au = AuthUser.objects.filter(Q(username__iexact=correo) | Q(email__iexact=correo)).first()
        if not au:
            au = AuthUser(username=correo, email=correo)

        # 2) Sincronizar datos básicos + activar
        au.first_name = usuario.nombre
        au.last_name  = usuario.apellido
        au.email      = correo
        au.username   = correo
        au.is_active  = activo

        # 3) Setear password = RUT base sin DV
        pwd = rut_base_sin_dv(rut)
        if not pwd:
            # Si por alguna razón el RUT no permite obtener base, evitamos dejar password vacío
            raise ValidationError("No se pudo generar la contraseña desde el RUT. Verifica el formato.")
        au.set_password(pwd)
        au.save()

        # 4) Enlazar perfil
        usuario.auth_user = au

        if commit:
            usuario.save()
            self.save_m2m()
        return usuario


class UsuarioUpdateForm(forms.ModelForm):
    class Meta:
        model = Usuario
        fields = ["rut", "nombre", "apellido", "correo", "telefono", "tipo_vinculo", "rol", "activo", "foto"]
        widgets = {
            "rut": forms.TextInput(attrs={"class": "form-control", "placeholder": "12.345.678-9"}),
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "apellido": forms.TextInput(attrs={"class": "form-control"}),
            "correo": forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
            "telefono": forms.TextInput(attrs={"class": "form-control", "autocomplete": "tel"}),
            "tipo_vinculo": forms.Select(attrs={"class": "form-select"}),
            "rol": forms.Select(attrs={"class": "form-select"}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "foto": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rol"].queryset = Rol.objects.exclude(
            Q(nombre__iexact="admin") | Q(nombre__iexact="administrador")
        ).order_by("nombre")

    def clean(self):
        cleaned = super().clean()
        correo = (cleaned.get("correo") or "").strip()
        rut    = (cleaned.get("rut") or "").strip()

        # Conflictos con otros perfiles
        if correo and Usuario.objects.filter(correo__iexact=correo).exclude(pk=self.instance.pk).exists():
            self.add_error("correo", "Este correo ya está usado por otro perfil.")
        if rut and Usuario.objects.filter(rut__iexact=rut).exclude(pk=self.instance.pk).exists():
            self.add_error("rut", "Este RUT ya está usado por otro perfil.")
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        usuario: Usuario = super().save(commit=False)

        correo_nuevo = (self.cleaned_data.get("correo") or "").strip()
        rut_nuevo    = (self.cleaned_data.get("rut") or "").strip()
        activo       = bool(self.cleaned_data.get("activo"))

        # 1) Resolver/crear auth_user
        au = usuario.auth_user
        if not au:
            au = AuthUser.objects.filter(Q(username__iexact=correo_nuevo) | Q(email__iexact=correo_nuevo)).first()
            if not au:
                au = AuthUser(username=correo_nuevo or None, email=correo_nuevo or "")

        # 2) Seguridad: el mismo auth_user no debe estar vinculado a otro perfil
        conflict = Usuario.objects.filter(auth_user=au).exclude(pk=usuario.pk).exists()
        if conflict:
            raise ValidationError("El usuario de autenticación ya está vinculado a otro perfil.")

        # 3) Sincronizar datos básicos + activar
        au.first_name = usuario.nombre
        au.last_name  = usuario.apellido
        if correo_nuevo:
            au.username = correo_nuevo
            au.email    = correo_nuevo
        au.is_active  = activo

        # 4) Si cambió el RUT (o si el usuario no tenía password razonable), reseteamos password
        pwd = rut_base_sin_dv(rut_nuevo)
        if not pwd:
            raise ValidationError("No se pudo generar la contraseña desde el RUT. Verifica el formato.")
        # Política: siempre re-sincronizamos pass según RUT actual
        au.set_password(pwd)
        au.save()

        # 5) Enlazar si no estaba
        if usuario.auth_user_id != au.pk:
            usuario.auth_user = au

        if commit:
            usuario.save()
            self.save_m2m()
        return usuario


# CREACION Y EDICION DE PRODUCTOS

class ProductoForm(forms.ModelForm):
    class Meta:
        model = Producto
        fields = [
            "nombre", "sku", "descripcion",
            "costo", "precio",
            "categoria", "unidad",  # <- unidad
            "stock", "stock_minimo", "stock_maximo",
            "activo", "imagen",
        ]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "sku": forms.TextInput(attrs={"class": "form-control"}),
            "descripcion": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
            "costo": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0"}),
            "precio": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0"}),
            "categoria": forms.Select(attrs={"class": "form-select"}),
            "unidad": forms.Select(attrs={"class": "form-select"}),  # <- unidad
            "stock": forms.NumberInput(attrs={"class": "form-control", "min": "0"}),
            "stock_minimo": forms.NumberInput(attrs={"class": "form-control", "min": "0"}),
            "stock_maximo": forms.NumberInput(attrs={"class": "form-control", "min": "0"}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "imagen": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
        }
        labels = {
            "categoria": "Categoría",
            "unidad": "Unidad",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.all().order_by("nombre")
        self.fields["unidad"].queryset = Unidad.objects.all().order_by("nombre")


class ProductoCreateForm(forms.ModelForm):
    class Meta:
        model = Producto
        fields = ["nombre", "sku", "descripcion", "costo", "precio",
                  "stock", "stock_minimo", "stock_maximo",
                  "categoria", "activo", "imagen"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "sku": forms.TextInput(attrs={"class": "form-control"}),
            "descripcion": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
            "costo": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0"}),
            "precio": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0"}),
            "stock": forms.NumberInput(attrs={"class": "form-control", "min": "0"}),
            "stock_minimo": forms.NumberInput(attrs={"class": "form-control", "min": "0"}),
            "stock_maximo": forms.NumberInput(attrs={"class": "form-control", "min": "0"}),
            "categoria": forms.Select(attrs={"class": "form-select"}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "imagen": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
        }
        labels = {
            "nombre": "Nombre", "sku": "SKU", "descripcion": "Descripción",
            "costo": "Costo", "precio": "Precio", "stock": "Stock",
            "stock_minimo": "Stock mínimo", "stock_maximo": "Stock máximo",
            "categoria": "Categoría", "activo": "Activo", "imagen": "Imagen (opcional)",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.order_by("nombre")


class ProductoUpdateForm(ProductoCreateForm):
    class Meta(ProductoCreateForm.Meta):
        pass

# CREACION Y EDICION DE CLIENTES Y SUCURSALES

class ClienteForm(forms.ModelForm):
    class Meta:
        model = Cliente
        fields = ["rut", "nombre", "activo"]  # ← incluye RUT

        # (Opcional) widgets/mensajes amigables:
        widgets = {
            "rut": forms.TextInput(attrs={"placeholder": "12.345.678-5", "maxlength": 12}),
            "nombre": forms.TextInput(attrs={"maxlength": 100}),
        }
        error_messages = {
            "rut": {
                "unique": "Ya existe un cliente con ese RUT.",
                "required": "El RUT es obligatorio.",
            },
            "nombre": {
                "unique": "Ya existe un cliente con ese nombre.",
                "required": "El nombre es obligatorio.",
            },
        }

    def clean_rut(self):
        rut_raw = (self.cleaned_data.get("rut") or "").strip()
        if not rut_raw:
            raise ValidationError("El RUT es obligatorio.")
        # Valida DV y formato; luego normaliza a 'XXXXXXXXDV'
        validar_rut(rut_raw)
        return limpiar_rut(rut_raw)

    def clean_nombre(self):
        nombre = (self.cleaned_data.get("nombre") or "").strip()
        if not nombre:
            raise ValidationError("Ingresa un nombre.")
        qs = Cliente.objects.filter(nombre__iexact=nombre)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise ValidationError("Ya existe un cliente con ese nombre.")
        return nombre


class SucursalForm(forms.ModelForm):
    class Meta:
        model = Sucursal
        fields = [
            "cliente",
            "codigo",
            "nombre",
            "direccion",
            "region",
            "comuna",
            "telefono",
            "email_contacto",
            "tipos_reposicion",  
            "activo",
        ]
        widgets = {
            "codigo": forms.TextInput(attrs={
                "placeholder": "Ej: SCL-ALTO_LAS_CONDES",
                "autocomplete": "off",
            }),
            "nombre": forms.TextInput(attrs={"placeholder": "Nombre de la sucursal"}),
            "direccion": forms.TextInput(attrs={"placeholder": "Dirección"}),
            "telefono": forms.TextInput(attrs={"placeholder": "+56 9 1234 5678"}),
            "email_contacto": forms.EmailInput(attrs={"placeholder": "contacto@ejemplo.cl"}),
            "tipos_reposicion": forms.CheckboxSelectMultiple(),  # checklist
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["tipos_reposicion"].queryset = TipoReposicion.objects.all().order_by("nombre")
        self.fields["tipos_reposicion"].help_text = "Selecciona uno o más tipos que aplican a la sucursal."

    # --- Normalización + unicidad de 'codigo' ---
    def clean_codigo(self):
        codigo = (self.cleaned_data.get("codigo") or "").strip().upper()
        if not codigo:
            raise forms.ValidationError("Ingresa un código.")

        qs = Sucursal.objects.filter(codigo=codigo)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("Ya existe una sucursal con este código.")

        return codigo

    def clean(self):
        cleaned = super().clean()

        nombre = (cleaned.get("nombre") or "").strip()
        direccion = (cleaned.get("direccion") or "").strip()
        region = cleaned.get("region")
        comuna = cleaned.get("comuna")

        if not nombre:
            self.add_error("nombre", "Ingresa un nombre.")
        if not direccion:
            self.add_error("direccion", "Ingresa una dirección.")

        # Región vs Comuna coherentes
        if region and comuna and comuna.region_id != region.id:
            self.add_error("comuna", "La comuna seleccionada no pertenece a la región elegida.")

        # Si quisieras obligar al menos un tipo de reposición, descomenta:
        # tipos = cleaned.get("tipos_reposicion")
        # if not tipos or tipos.count() == 0:
        #     self.add_error("tipos_reposicion", "Selecciona al menos un tipo de reposición.")

        return cleaned

# CREACION Y EDICION DE CATEGORIAS Y UNIDADES

class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ["nombre"]
        widgets = {
            "nombre": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Ej: Bebidas"
            })
        }

class UnidadForm(forms.ModelForm):
    class Meta:
        model = Unidad
        fields = ["nombre", "cantidad"]
        widgets = {
            "nombre": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Ej: Caja, Pack, Unidad"
            }),
            "cantidad": forms.NumberInput(attrs={
                "class": "form-control",
                "min": 1
            }),
        }


class AsignacionSucursalForm(ModelForm):
    sucursal = forms.ModelChoiceField(
        queryset=Sucursal.objects.all().order_by('codigo', 'nombre'),
        widget=forms.Select(attrs={
            "class": "form-select form-select-sm js-sucursal-picker",
            "placeholder": "Buscar por código o nombre..."
        })
    )

    class Meta:
        model = AsignacionSucursal
        fields = ["sucursal", "valor_mensual", "activo"]
        widgets = {
            "valor_mensual": forms.NumberInput(attrs={
                "class": "form-control form-control-sm",
                "min": "0",
                "inputmode": "numeric"
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['sucursal'].label_from_instance = lambda obj: f"{obj.codigo} — {obj.nombre}"


AsignacionSucursalFormSet = inlineformset_factory(
    parent_model=Usuario,
    model=AsignacionSucursal,
    form=AsignacionSucursalForm,
    extra=0,          
    can_delete=True,
)