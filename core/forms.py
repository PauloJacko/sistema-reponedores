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

User = get_user_model()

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
    password1 = forms.CharField(
        label="Contraseña",
        widget=forms.PasswordInput(attrs={"class": "form-control"}),
        required=False
    )
    password2 = forms.CharField(
        label="Repetir contraseña",
        widget=forms.PasswordInput(attrs={"class": "form-control"}),
        required=False
    )

    class Meta:
        model = Usuario
        fields = ["nombre", "apellido", "correo", "telefono", "rol", "tipo_vinculo", "activo", "foto"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "apellido": forms.TextInput(attrs={"class": "form-control"}),
            "correo": forms.EmailInput(attrs={"class": "form-control"}),
            "telefono": forms.TextInput(attrs={"class": "form-control"}),
            "rol": forms.Select(attrs={"class": "form-select"}),
            "tipo_vinculo": forms.Select(attrs={"class": "form-select"}),  # choices: Interno / Externo
            "foto": forms.ClearableFileInput(attrs={"class": "form-control"}),
        }

    def clean(self):
        cleaned = super().clean()
        tipo = (cleaned.get("tipo_vinculo") or "").strip().lower()
        p1 = cleaned.get("password1")
        p2 = cleaned.get("password2")

        if tipo == "interno":
            # Para internos, la contraseña es obligatoria
            if not p1 or not p2:
                raise forms.ValidationError("Para usuarios internos, la contraseña es obligatoria.")
            if p1 != p2:
                raise forms.ValidationError("Las contraseñas no coinciden.")
        else:
            # Para externos, asegúrate de que NO se esté intentando setear password
            if p1 or p2:
                raise forms.ValidationError("Los usuarios externos no requieren contraseña.")
        return cleaned

    def save(self, commit=True):
            """
            Crea/actualiza el perfil Usuario y, si es INTERNO, asegura un auth.User con ese correo,
            y **lo enlaza** en usuario.auth_user. Si es EXTERNO, desactiva/unlink si existiera.
            """
            usuario = super().save(commit=False)
            correo = (self.cleaned_data.get("correo") or "").strip()
            tipo   = (self.cleaned_data.get("tipo_vinculo") or "").strip().lower()
            activo = bool(self.cleaned_data.get("activo"))

            if commit:
                usuario.save()

            AuthUser = get_user_model()
            try:
                auth_user = AuthUser.objects.filter(email__iexact=correo).first()

                if tipo == "interno":
                    if not auth_user:
                        auth_user = AuthUser.objects.create(
                            username=correo,
                            email=correo,
                            is_active=activo,
                        )
                    # Setear/actualizar password
                    password = self.cleaned_data.get("password1")
                    if password:
                        auth_user.set_password(password)
                    auth_user.is_active = activo
                    auth_user.save()

                    if usuario.auth_user_id != auth_user.pk:
                        usuario.auth_user = auth_user
                        usuario.save(update_fields=["auth_user"])

                else:
                    # EXTERNO: no debe poder entrar
                    if auth_user:
                        auth_user.is_active = False
                        auth_user.save()

                    if usuario.auth_user_id is not None:
                        usuario.auth_user = None
                        usuario.save(update_fields=["auth_user"])

            except Exception:
                # evita romper el flujo por errores de sync; loguéalo si quieres
                pass

            return usuario


class UsuarioUpdateForm(forms.ModelForm):
    password1 = forms.CharField(
        label="Nueva contraseña",
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
        required=False,
    )
    password2 = forms.CharField(
        label="Repetir nueva contraseña",
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
        required=False,
    )

    class Meta:
        model = Usuario
        fields = ["nombre", "apellido", "correo", "telefono", "tipo_vinculo", "rol", "activo", "foto"]
        widgets = {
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
        p1 = (cleaned.get("password1") or "").strip()
        p2 = (cleaned.get("password2") or "").strip()
        correo = (cleaned.get("correo") or "").strip()
        tipo = (cleaned.get("tipo_vinculo") or "").strip().lower()

        # Password opcional
        if p1 or p2:
            if p1 != p2:
                self.add_error("password2", "Las contraseñas no coinciden.")
            else:
                try:
                    validate_password(p1)
                except ValidationError as e:
                    self.add_error("password1", "; ".join(e.messages))

        # INTERNOS: si existe un auth_user con ese correo y está enlazado a OTRO perfil, bloquear
        if tipo == "interno" and correo:
            AuthUser = get_user_model()
            au = AuthUser.objects.filter(Q(username__iexact=correo) | Q(email__iexact=correo)).first()
            if au:
                # ¿Ese auth_user ya está usado por otro perfil?
                conflict = Usuario.objects.filter(auth_user=au).exclude(pk=self.instance.pk).exists()
                if conflict:
                    self.add_error("correo", "Este correo ya está vinculado a otro perfil interno.")
        # EXTERNOS: no bloqueamos; en save() se desenlaza y desactiva si corresponde.

        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        usuario: Usuario = super().save(commit=False)
        correo  = (self.cleaned_data.get("correo") or "").strip()
        tipo    = (self.cleaned_data.get("tipo_vinculo") or "").strip().lower()
        activo  = bool(self.cleaned_data.get("activo"))

        AuthUser = get_user_model()

        if tipo == "interno":
            # Reusar enlazado o buscar por correo; crear si no existe
            user = usuario.auth_user
            if not user and correo:
                user = AuthUser.objects.filter(Q(username__iexact=correo) | Q(email__iexact=correo)).first()
            if not user:
                user = AuthUser(username=correo or None, email=correo or "")

            # Seguridad: evitar robar un auth_user ya usado por OTRO perfil
            if Usuario.objects.filter(auth_user=user).exclude(pk=usuario.pk).exists():
                raise ValidationError("El usuario de autenticación ya está vinculado a otro perfil.")

            # Sincronizar datos básicos
            user.first_name = usuario.nombre
            user.last_name  = usuario.apellido
            if correo:
                user.username = correo
                user.email    = correo
            user.is_active = activo

            p1 = (self.cleaned_data.get("password1") or "").strip()
            if p1:
                user.set_password(p1)

            user.save()

            # Enlazar si no estaba
            if usuario.auth_user_id != user.pk:
                usuario.auth_user = user

        else:
            # EXTERNO: desenlazar y desactivar si tuviera auth_user
            if usuario.auth_user_id:
                usuario.auth_user.is_active = False
                usuario.auth_user.save(update_fields=["is_active"])
                usuario.auth_user = None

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
        fields = ["nombre", "activo"]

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