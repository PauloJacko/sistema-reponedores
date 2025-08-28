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

class UsuarioCreateForm(forms.ModelForm):
    password1 = forms.CharField(
        label="Contraseña",
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Repetir contraseña",
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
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
        labels = {
            "nombre": "Nombre",
            "apellido": "Apellido",
            "correo": "Correo",
            "telefono": "Teléfono",
            "tipo_vinculo": "Tipo de vínculo",
            "rol": "Rol",
            "activo": "Activo",
            "foto": "Foto (opcional)",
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

        if p1 != p2:
            self.add_error("password2", "Las contraseñas no coinciden.")
        if p1:
            validate_password(p1)

        # Evitar colisión en auth_user.username si usaremos el correo como username
        if correo and User.objects.filter(username=correo).exists():
            self.add_error("correo", "Ya existe un usuario de autenticación con este correo (username).")

        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        usuario = super().save(commit=False)
        correo = self.cleaned_data["correo"]
        password = self.cleaned_data["password1"]

        # Crear auth user
        user = User(
            username=correo,          # usamos correo como username
            email=correo,
            first_name=usuario.nombre,
            last_name=usuario.apellido,
            is_active=usuario.activo,
        )
        user.set_password(password)
        user.save()

        usuario.auth_user = user
        if commit:
            usuario.save()
            self.save_m2m()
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