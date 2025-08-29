from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.db.models import Q
from .models import Usuario, Rol, Producto, Categoria, Unidad, Cliente, Sucursal, Comuna
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator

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
    # Campos de contraseña NO del modelo Usuario, solo para crear auth.User si es interno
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
        Crea/actualiza el perfil Usuario y, si es INTERNO, asegura un auth.User con ese correo.
        Si es EXTERNO, NO crea auth.User (o lo desactiva si existiera).
        """
        usuario = super().save(commit=False)
        correo = (self.cleaned_data.get("correo") or "").strip()
        tipo = (self.cleaned_data.get("tipo_vinculo") or "").strip().lower()
        activo = bool(self.cleaned_data.get("activo"))

        if commit:
            usuario.save()

        # Sincronización con auth.User
        try:
            auth_user = AuthUser.objects.filter(email__iexact=correo).first()
            if tipo == "interno":
                # Debe existir y estar activo con contraseña
                if not auth_user:
                    # username puede ser el email, o genera uno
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
            else:
                # Externo: no debe poder entrar (opciones)
                # a) No crear auth_user si no existe
                # b) Si existía, lo desactivamos por seguridad
                if auth_user:
                    auth_user.is_active = False
                    auth_user.save()
        except Exception:
            # Evitar romper el flujo por errores de sync; puedes loguearlo
            pass

        return usuario


class UsuarioUpdateForm(forms.ModelForm):
    # Cambio de contraseña opcional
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
        p1 = cleaned.get("password1")
        p2 = cleaned.get("password2")
        correo = cleaned.get("correo")

        if p1 or p2:
            if p1 != p2:
                self.add_error("password2", "Las contraseñas no coinciden.")
            else:
                validate_password(p1)

        # si cambia el correo, validar colisión con auth user de otro perfil
        if self.instance and correo:
            qs = User.objects.filter(username=correo)
            if self.instance.auth_user:
                qs = qs.exclude(pk=self.instance.auth_user.pk)
            if qs.exists():
                self.add_error("correo", "Ya existe un usuario de autenticación con este correo (username).")

        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        usuario = super().save(commit=False)
        correo = self.cleaned_data.get("correo")

        # Sincronizar auth_user
        if usuario.auth_user:
            user = usuario.auth_user
        else:
            # caso raro: no tenía auth_user -> se crea
            user = User(username=correo, email=correo)

        # Datos básicos
        user.first_name = usuario.nombre
        user.last_name = usuario.apellido
        if correo:
            user.username = correo
            user.email = correo
        user.is_active = usuario.activo

        # Contraseña opcional
        p1 = self.cleaned_data.get("password1")
        if p1:
            user.set_password(p1)

        user.save()

        usuario.auth_user = user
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
            "cliente", "nombre", "direccion",
            "region", "comuna",
            "telefono", "email_contacto",
            "activo",
        ]

    def clean(self):
        cleaned = super().clean()
        nombre  = (cleaned.get("nombre") or "").strip()
        region  = cleaned.get("region")
        comuna  = cleaned.get("comuna")

        if not nombre:
            self.add_error("nombre", "Ingresa un nombre.")
        if not (cleaned.get("direccion") or "").strip():
            self.add_error("direccion", "Ingresa una dirección.")

        if region and comuna and comuna.region_id != region.id:
            self.add_error("comuna", "La comuna seleccionada no pertenece a la región elegida.")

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