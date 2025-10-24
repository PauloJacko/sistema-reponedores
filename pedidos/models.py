# pedidos/models.py
from decimal import Decimal
from django.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
import os

class PedidoEstados:
    RECIBIDO   = "recibido"
    FACTURA    = "factura"
    ARMADO     = "armado"
    EN_RUTA    = "en_ruta"
    ENTREGADO  = "entregado"
    CANCELADO  = "cancelado"
    CHOICES = [
        (RECIBIDO,  "Recibido"),
        (FACTURA,   "Factura"),
        (ARMADO,    "Armado"),
        (EN_RUTA,   "En ruta"),
        (ENTREGADO, "Entregado"),
        (CANCELADO, "Cancelado"),
    ]
    GRAPH = {
        RECIBIDO:  {FACTURA, ARMADO, CANCELADO},
        FACTURA:   {ARMADO, CANCELADO},
        ARMADO:    {EN_RUTA, CANCELADO},
        EN_RUTA:   {ENTREGADO, CANCELADO},
        ENTREGADO: set(),
        CANCELADO: set(),
    }
    BADGES = {
        RECIBIDO:  "text-bg-primary",
        FACTURA:   "text-bg-primary",
        ARMADO:    "text-bg-warning text-dark",
        EN_RUTA:   "text-bg-info",
        ENTREGADO: "text-bg-success",
        CANCELADO: "text-bg-danger",
    }

class Pedido(models.Model):
    numero = models.CharField(max_length=20, unique=True, blank=True)
    cliente = models.ForeignKey("core.Cliente", on_delete=models.PROTECT, related_name="pedidos", null=True, blank=True)
    estado = models.CharField(max_length=20, choices=PedidoEstados.CHOICES, default=PedidoEstados.RECIBIDO)

    factura_numero = models.PositiveIntegerField(
        null=True, blank=True, unique=True, db_index=True,
        help_text="Folio/Num. de factura (opcional, único si se define)."
    )
    fecha_factura = models.DateField(null=True, blank=True, help_text="Fecha de la factura (opcional).")

    monto  = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    fecha_creado  = models.DateTimeField(default=timezone.now)
    fecha_actualizado = models.DateTimeField(auto_now=True)
    notas = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ["-fecha_creado"]

    def __str__(self):
        cli = self.cliente.nombre if self.cliente_id else "—"
        fac = f" • Factura #{self.factura_numero}" if self.factura_numero else ""
        return f"#{self.numero or '—'} - {cli}{fac}"

    def save(self, *args, **kwargs):
        creating = self._state.adding
        super().save(*args, **kwargs)
        if creating and not self.numero:
            self.numero = f"P-{self.pk:06d}"
            super().save(update_fields=["numero"])

    def can_change_to(self, nuevo_estado: str) -> bool:
        if self.estado == nuevo_estado:
            return True
        return nuevo_estado in PedidoEstados.GRAPH.get(self.estado, set())

    def change_estado(self, nuevo_estado: str, nota: str = "", *, factura_numero=None, fecha_factura=None):

        if not self.can_change_to(nuevo_estado):
            raise ValidationError(...)

        requiere_factura = nuevo_estado in {
            PedidoEstados.FACTURA, PedidoEstados.ARMADO,
            PedidoEstados.EN_RUTA, PedidoEstados.ENTREGADO
        }

        # ✅ Refrescar desde BD para tener el valor real antes de validar
        self.refresh_from_db(fields=['factura_numero', 'fecha_factura'])

        if requiere_factura:
            if not self.factura_numero and not factura_numero:
                raise ValidationError("Debes indicar el número de factura antes de continuar.")


        # Si nos entregan el folio al momento del cambio, lo guardamos
        if factura_numero is not None:
            self.set_factura(factura_numero, fecha=fecha_factura, save=False)

        anterior = self.estado
        self.estado = nuevo_estado
        self.save(update_fields=["estado", "factura_numero", "fecha_factura", "fecha_actualizado"])
        PedidoHistorial.objects.create(
            pedido=self, estado_anterior=anterior, estado_nuevo=nuevo_estado, nota=nota
        )

    def set_factura(self, numero: int, fecha=None, save=True):
        if numero is None:
            # Permite limpiar (no recomendado si ya está en FACTURA+)
            self.factura_numero = None
            self.fecha_factura = None
        else:
            self.factura_numero = int(numero)
            self.fecha_factura = (fecha or timezone.now().date())
        if save:
            self.save(update_fields=["factura_numero", "fecha_factura", "fecha_actualizado"])

    def recalc_monto(self, save=True):
        total = Decimal("0.00")
        for it in self.items.all():
            total += (it.precio_unitario or Decimal("0.00")) * it.cantidad
        self.monto = total
        if save:
            self.save(update_fields=["monto", "fecha_actualizado"])

    def estado_badge_class(self) -> str:
        return PedidoEstados.BADGES.get(self.estado, "text-bg-secondary")

    def allowed_states(self, include_current=True):
        labels = dict(PedidoEstados.CHOICES)
        options = []
        if include_current:
            options.append((self.estado, labels.get(self.estado, self.estado)))
        for v in sorted(PedidoEstados.GRAPH.get(self.estado, set())):
            options.append((v, labels.get(v, v)))
        return options


class PedidoItem(models.Model):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="items")
    producto = models.ForeignKey("core.Producto", on_delete=models.PROTECT, related_name="pedido_items")
    cantidad = models.PositiveIntegerField(validators=[MinValueValidator(1)], default=1)
    precio_unitario = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)], default=0)

    class Meta:
        ordering = ["id"]

    @property
    def subtotal(self):
        return (self.precio_unitario or 0) * self.cantidad

    def __str__(self):
        return f"{self.producto} x {self.cantidad}"


class PedidoHistorial(models.Model):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="historial")
    estado_anterior = models.CharField(max_length=20, choices=PedidoEstados.CHOICES)
    estado_nuevo    = models.CharField(max_length=20, choices=PedidoEstados.CHOICES)
    nota  = models.TextField(blank=True, null=True)
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-fecha"]


def pedido_adjunto_upload_to(instance, filename):
    base, ext = os.path.splitext(filename)
    num = instance.pedido.numero or f"pedido_{instance.pedido_id}"
    return f"pedidos/adjuntos/{instance.subido_en.year}/{instance.subido_en.month:02d}/{num}__{base}{ext}"

class PedidoAdjunto(models.Model):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="adjuntos")
    archivo = models.FileField(upload_to=pedido_adjunto_upload_to)
    nombre = models.CharField(max_length=200, blank=True)  # título opcional mostrado al usuario
    subido_en = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-subido_en"]

    def __str__(self):
        return self.nombre or (self.archivo.name.split("/")[-1] if self.archivo else "Adjunto")
