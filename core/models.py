from django.db import models
from django.core.validators import RegexValidator, MinValueValidator, MaxValueValidator, EmailValidator
from django.core.exceptions import ValidationError
from django.conf import settings
from decimal import Decimal
from django.db.models import Q
from core.validators import validar_rut, limpiar_rut, formatear_rut


rut_validator = RegexValidator(
    regex=r'^[0-9]{1,2}\.?[0-9]{3}\.?[0-9]{3}-[0-9kK]$',
    message='RUT inválido. Formato esperado: 12.345.678-9'
)
phone_validator = RegexValidator(
    regex=r'^\+?[0-9\s\-]{7,20}$',
    message='Teléfono inválido'
)

codigo_validator = RegexValidator(
    regex=r'^[A-Za-z0-9_-]+$',
    message='El código solo puede contener letras, números, guion (-) y guion bajo (_), sin espacios.'
)

# =========================
# Catálogos base
# =========================

class Categoria(models.Model):
    id = models.BigAutoField(primary_key=True)
    nombre = models.CharField(max_length=100, unique=True)

    class Meta:
        db_table = 'categoria'
        verbose_name = 'Categoría'
        verbose_name_plural = 'Categorías'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class Unidad(models.Model):
    id = models.BigAutoField(primary_key=True)
    nombre = models.CharField(max_length=50, unique=True)
    cantidad = models.PositiveIntegerField( 
        default=1,
        validators=[MinValueValidator(1)],
        help_text="Cantidad que representa la unidad (ej: Caja = 50, Pack = 6).",
    )

    class Meta:
        db_table = "unidad"
        ordering = ["nombre"]
        verbose_name = "Unidad"
        verbose_name_plural = "Unidades"

    def __str__(self):
        return f"{self.nombre} (x{self.cantidad})"


class Producto(models.Model):
    id = models.BigAutoField(primary_key=True)
    nombre = models.CharField(max_length=150)
    sku = models.CharField(max_length=150)  
    descripcion = models.TextField(blank=True, null=True)
    costo = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    precio = models.DecimalField(max_digits=12, decimal_places=2, blank=True, null=True, validators=[MinValueValidator(0)])
    stock = models.PositiveIntegerField(default=0)
    stock_minimo = models.PositiveIntegerField(default=0, help_text="Cantidad mínima de stock permitida")
    stock_maximo = models.PositiveIntegerField(default=0, help_text="Cantidad máxima de stock deseada")
    imagen = models.ImageField(upload_to="productos/", blank=True, null=True)

    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    categoria = models.ForeignKey("Categoria", on_delete=models.PROTECT, related_name="productos", null=True, blank=True)
    unidad = models.ForeignKey("Unidad", on_delete=models.PROTECT, related_name="productos", null=True, blank=True)

    class Meta:
        db_table = "producto"
        indexes = [
            models.Index(fields=["nombre"]),
            models.Index(fields=["sku"]),
            models.Index(fields=["sku", "unidad"]), 
        ]
        constraints = [
            models.UniqueConstraint(fields=["sku", "unidad"], name="uq_producto_sku_unidad"),
        ]
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.nombre} ({self.sku})"



class Rol(models.Model):
    id = models.BigAutoField(primary_key=True)
    nombre = models.CharField(max_length=50, unique=True)

    class Meta:
        db_table = 'rol'
        verbose_name = 'Rol'
        verbose_name_plural = 'Roles'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


# =========================
# Usuarios (operativos)
# =========================

class Usuario(models.Model):
    id = models.BigAutoField(primary_key=True)

    EXTERNO_INTERNO = (
        ('interno', 'Interno'),
        ('externo', 'Externo'),
    )

    auth_user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='perfil_operativo',
        null=True, blank=True
    )

    rut = models.CharField(
        max_length=15,
        unique=True,
        validators=[RegexValidator(
            regex=r'^[0-9.\-kK]+$',
            message='Formato de RUT inválido.'
        )],
        help_text="Ej: 12.345.678-9 (se acepta con o sin puntos/guion; se normaliza al crear usuario)."
    )

    nombre = models.CharField(max_length=80)
    apellido = models.CharField(max_length=80)
    correo = models.EmailField(max_length=100, validators=[EmailValidator()], unique=True)
    telefono = models.CharField(max_length=20, validators=[phone_validator])
    tipo_vinculo = models.CharField(max_length=10, choices=EXTERNO_INTERNO, default='interno')
    foto = models.ImageField(upload_to='usuarios/', blank=True, null=True)
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    rol = models.ForeignKey(Rol, on_delete=models.PROTECT, related_name='usuarios')

    class Meta:
        db_table = 'usuario'
        ordering = ['nombre']

    def __str__(self):
        return f'{self.nombre} {self.apellido} ({self.rol.nombre}, {self.tipo_vinculo})'

    @property
    def nombre_completo(self):
        return f"{self.nombre} {self.apellido}".strip()


class TipoCuenta(models.TextChoices):
    CORRIENTE = "corriente", "Cuenta Corriente"
    VISTA     = "vista", "Cuenta Vista / Chequera"
    AHORRO    = "ahorro", "Cuenta de Ahorro"
    RUT       = "rut", "CuentaRUT"

class UsuarioDatosBancarios(models.Model):
    usuario = models.OneToOneField(
        'Usuario',
        on_delete=models.CASCADE,
        related_name='datos_bancarios'
    )
    banco = models.CharField(max_length=120)
    tipo_cuenta = models.CharField(max_length=20, choices=TipoCuenta.choices)
    numero_cuenta = models.CharField(
        max_length=40,
        help_text="Solo dígitos; sin puntos ni guiones.",
        validators=[RegexValidator(regex=r'^[0-9]+$', message="Usa solo dígitos.")]
    )

    rut_titular = models.CharField(
        max_length=15,
        blank=True, null=True,
        help_text="Ej: 12.345.678-9 (se normaliza en import).",
        validators=[RegexValidator(regex=r'^[0-9.\-kK]+$', message='Formato de RUT inválido.')]
    )
    nombre_titular = models.CharField(max_length=160, blank=True, null=True)

    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'usuario_datos_bancarios'
        indexes = [
            models.Index(fields=['banco']),
            models.Index(fields=['numero_cuenta']),
        ]

    def __str__(self):
        return f"{self.usuario.nombre} {self.usuario.apellido} - {self.banco} ({self.get_tipo_cuenta_display()})"

# =========================
# Comisiones por ROL (global)
# =========================

class ComisionRol(models.Model):
    """
    Comisión global aplicable por rol (Vendedor/Reponedor/Operador).
    Única por rol, editable cuando quieras; sin fechas de vigencia.
    """
    id = models.BigAutoField(primary_key=True)
    porcentaje = models.DecimalField(
        max_digits=5, decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text='Porcentaje de comisión global (0 a 100) para este rol'
    )
    actualizado_en = models.DateTimeField(auto_now=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    rol = models.OneToOneField(Rol, on_delete=models.CASCADE, related_name='comision')

    class Meta:
        db_table = 'comision_rol'

    def __str__(self):
        return f'{self.rol.nombre}: {self.porcentaje}%'


# =========================
# Geografía CHILE
# =========================

class Region(models.Model):
    """
    Regiones de Chile. Ej: 'Región Metropolitana', código 'RM', ordinal 13.
    """
    id = models.BigAutoField(primary_key=True)
    nombre = models.CharField(max_length=80, unique=True)
    codigo = models.CharField(max_length=6, unique=True)
    ordinal = models.PositiveSmallIntegerField(
        help_text="Orden numérico oficial (1..16, por ejemplo: RM=13)"
    )

    class Meta:
        db_table = 'region'
        ordering = ['ordinal']
        indexes = [
            models.Index(fields=['ordinal']),
            models.Index(fields=['codigo']),
        ]

    def __str__(self):
        return f'{self.nombre} ({self.codigo})'


class Comuna(models.Model):
    """
    Comunas de Chile, vinculadas a una región.
    """
    id = models.BigAutoField(primary_key=True)
    nombre = models.CharField(max_length=60)

    region = models.ForeignKey(
        Region,
        on_delete=models.PROTECT,
        related_name='comunas',
        null=True,  
        blank=True
    )

    class Meta:
        db_table = 'comuna'
        ordering = ['region__ordinal', 'nombre']
        constraints = [
            models.UniqueConstraint(fields=['region', 'nombre'], name='uq_comuna_region_nombre')
        ]
        indexes = [
            models.Index(fields=['region', 'nombre']),
        ]

    def __str__(self):
        return f'{self.nombre} – {self.region.codigo if self.region_id else "s/ región"}'



# =========================
# Clientes y Sucursales
# =========================

class Cliente(models.Model):

    id = models.BigAutoField(primary_key=True)
    rut = models.CharField(
        max_length=12,
        unique=True,
        validators=[validar_rut],
        help_text="Ej: 12.345.678-5 (se valida DV; se almacena sin puntos ni guion).",
        verbose_name="RUT",
    )

    nombre = models.CharField(max_length=100, unique=True)
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'cliente'
        ordering = ['nombre']

    def save(self, *args, **kwargs):
        if self.rut:
            self.rut = limpiar_rut(self.rut)
        super().save(*args, **kwargs)

    @property
    def rut_formateado(self) -> str:
        return formatear_rut(self.rut)

    def __str__(self):
        return self.nombre


class TipoReposicion(models.Model):
    """
    Catálogo fijo: Dark, Vegetales, Góndola, Mundo saludable.
    """
    id = models.BigAutoField(primary_key=True)
    nombre = models.CharField(max_length=50, unique=True)
    

    class Meta:
        db_table = 'tipo_reposicion'
        verbose_name = 'Tipo de reposición'
        verbose_name_plural = 'Tipos de reposición'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class Sucursal(models.Model):
    id = models.BigAutoField(primary_key=True)

    # NUEVO: código único y obligatorio
    codigo = models.CharField(
        max_length=40,
        unique=True,
        db_index=True,
        validators=[codigo_validator],
        help_text="Identificador único de la sucursal. Ej.: SCL-ALTO_LAS_CONDES"
    )

    nombre = models.CharField(max_length=100)
    direccion = models.CharField(max_length=150)
    telefono = models.CharField(max_length=20, validators=[phone_validator], blank=True, null=True)
    email_contacto = models.EmailField(max_length=100, blank=True, null=True)
    orden = models.PositiveIntegerField(default=0, db_index=True)
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    cliente = models.ForeignKey(Cliente, on_delete=models.CASCADE, related_name='sucursales')
    region  = models.ForeignKey(Region,  on_delete=models.SET_NULL, null=True, blank=True, related_name='sucursales')
    comuna  = models.ForeignKey(Comuna,  on_delete=models.SET_NULL, null=True, blank=True, related_name='sucursales')

    tipos_reposicion = models.ManyToManyField(
        TipoReposicion,
        related_name='sucursales',
        blank=True,
        help_text="Selecciona uno o más tipos que aplican a la sucursal."
    )

    class Meta:
        db_table = 'sucursal'
        ordering = ['cliente__nombre', 'nombre']
        indexes = [
            models.Index(fields=['cliente', 'nombre']),
            models.Index(fields=['region', 'comuna']),
            # el 'codigo' ya tiene db_index por el unique=True
        ]

    def clean(self):
        # Región vs Comuna coherentes
        if self.region and self.comuna and self.comuna.region_id != self.region_id:
            raise ValidationError({'comuna': 'La comuna seleccionada no pertenece a la región elegida.'})

        # Normalización de código (opcional: upper)
        if self.codigo:
            self.codigo = self.codigo.strip()
            # Si quieres forzar mayúsculas siempre:
            self.codigo = self.codigo.upper()

    def __str__(self):
        etiqueta_geo = f' – {self.comuna.nombre}, {self.region.codigo}' if (self.comuna and self.region) else ''
        # Incluimos el código para identificar rápido
        return f'[{self.codigo}] {self.cliente.nombre} – {self.nombre}{etiqueta_geo}'

class AsignacionSucursal(models.Model):
    id = models.BigAutoField(primary_key=True)

    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name="asignaciones"
    )
    sucursal = models.ForeignKey(
        Sucursal,
        on_delete=models.PROTECT,
        related_name="asignaciones"
    )
    valor_mensual = models.PositiveIntegerField(help_text="Monto mensual en CLP (sin puntos).")

    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "asignacion_sucursal"
        constraints = [
            models.UniqueConstraint(fields=["usuario", "sucursal"], name="uq_usuario_sucursal"),
            models.CheckConstraint(check=Q(valor_mensual__gte=0), name="ck_valor_mensual_gte_0"),
        ]
        ordering = ["usuario__nombre", "sucursal__nombre"]

    def clean(self):
        rol_nombre = (self.usuario.rol.nombre or "").strip().lower() if self.usuario and self.usuario.rol else ""
        if rol_nombre != "reponedor":
            raise ValidationError({"usuario": "Solo usuarios con rol 'Reponedor' pueden tener asignaciones de sucursal."})

    def __str__(self):
        return f"{self.usuario.nombre_completo} → {self.sucursal.nombre} (${self.valor_mensual:,})"
    
# =========================
# Reposición en sala y sus líneas
# =========================

class Reposicion(models.Model):
    id = models.BigAutoField(primary_key=True)
    fecha = models.DateField()
    foto = models.ImageField(upload_to='reposiciones/', blank=True, null=True)
    observacion = models.TextField(blank=True, null=True)
    latitud  = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, db_index=True)
    longitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, db_index=True)
    geo_accuracy = models.FloatField(null=True, blank=True)   # en metros
    geo_source   = models.CharField(max_length=20, null=True, blank=True)

    sucursal = models.ForeignKey('Sucursal', on_delete=models.PROTECT, related_name='reposiciones')
    reponedor = models.ForeignKey('Usuario', on_delete=models.PROTECT, related_name='reposiciones')

    class Meta:
        db_table = 'reposicion'
        ordering = ['-fecha', '-id']

    def __str__(self):
        c = self.sucursal.cliente.nombre
        s = self.sucursal.nombre
        return f'Reposición #{self.id} - {c} – {s} ({self.fecha})'

    @property
    def cliente(self):
        return self.sucursal.cliente

    @property
    def region(self):
        return self.sucursal.region

    @property
    def comuna(self):
        return self.sucursal.comuna

class ReposicionProducto(models.Model):
    id = models.BigAutoField(primary_key=True)
    cantidad = models.PositiveIntegerField(validators=[MinValueValidator(0)])
    reposicion = models.ForeignKey(Reposicion, on_delete=models.CASCADE, related_name='lineas')
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name='lineas_reposicion')
    unidad = models.ForeignKey(Unidad, on_delete=models.PROTECT, related_name='lineas_reposicion', null=True, blank=True)

    class Meta:
        db_table = 'reposicion_producto'
        constraints = [
            models.UniqueConstraint(fields=['reposicion', 'producto', 'unidad'],
                                    name='uq_reposicion_producto_unico'),
        ]

    def __str__(self):
        return f'{self.producto.nombre} -> {self.cantidad} (Reposición {self.reposicion_id})'
    

class ReposicionArchivo(models.Model):
    id = models.BigAutoField(primary_key=True)
    reposicion = models.ForeignKey('Reposicion', on_delete=models.CASCADE, related_name='archivos')
    archivo = models.FileField(upload_to='reposiciones/')
    nombre  = models.CharField(max_length=200, blank=True)
    tipo    = models.CharField(max_length=20, blank=True)  # 'imagen' | 'pdf' | 'otro'
    subido_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'reposicion_archivo'
        ordering = ['id']

    def __str__(self):
        return self.nombre or self.archivo.name



# ─── Comisión fija mensual solo para rol Reponedor ──────────────────────────────

class ComisionFijaReponedor(models.Model):
    id = models.BigAutoField(primary_key=True)
    rol = models.OneToOneField('Rol', on_delete=models.CASCADE, related_name='comision_fija_reponedor')
    monto_mensual = models.DecimalField(max_digits=12, decimal_places=0, validators=[MinValueValidator(0)], default=0)
    actualizado_en = models.DateTimeField(auto_now=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'comision_fija_reponedor'

    def __str__(self):
        return f'Comisión fija {self.rol.nombre}: ${self.monto_mensual}'

# ─── Bono individual por reponedor y mes ────────────────────────────────────────

class BonoReponedor(models.Model):
    id = models.BigAutoField(primary_key=True)
    usuario = models.ForeignKey('Usuario', on_delete=models.CASCADE, related_name='bonos_reponedor')
    anio = models.PositiveIntegerField()
    mes = models.PositiveSmallIntegerField()
    monto = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    concepto = models.CharField(max_length=150, blank=True, default='')
    sucursal = models.ForeignKey('Sucursal', on_delete=models.PROTECT, related_name='bonos_reponedor', null=True, blank=True,)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'bono_reponedor'
        indexes = [
            models.Index(fields=['usuario', 'anio', 'mes']),
            models.Index(fields=['sucursal']),
        ]
        constraints = [
            models.CheckConstraint(check=models.Q(mes__gte=1, mes__lte=12), name='bono_mes_1_12'),
        ]

    def __str__(self):
        return f'{self.usuario.nombre_completo} {self.anio}-{self.mes:02d}: ${self.monto} ({self.concepto})'
    

# ─── Geolocalización opcional para Sucursales ──────────────────────────────────

latitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
longitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
gps_precision = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)  # en metros (opcional)
geo_capturado_en = models.DateTimeField(null=True, blank=True)
