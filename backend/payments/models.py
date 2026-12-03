import uuid

from django.db import models

from banking.models import Client, Counterparty


class PaymentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Черновик"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION", "Ожидает подтверждения"
    PROCESSING = "PROCESSING", "Обрабатывается"
    SUCCEEDED = "SUCCEEDED", "Исполнен (имитация)"
    FAILED = "FAILED", "Не исполнен"
    CANCELLED = "CANCELLED", "Отменён"


class PaymentKind(models.TextChoices):
    EXTERNAL = "EXTERNAL", "Платёж контрагенту"
    INTERNAL = "INTERNAL", "Между своими счетами"


ALLOWED_TRANSITIONS = {
    PaymentStatus.DRAFT: {PaymentStatus.AWAITING_CONFIRMATION, PaymentStatus.CANCELLED},
    PaymentStatus.AWAITING_CONFIRMATION: {PaymentStatus.PROCESSING, PaymentStatus.CANCELLED},
    PaymentStatus.PROCESSING: {PaymentStatus.SUCCEEDED, PaymentStatus.FAILED},
    PaymentStatus.SUCCEEDED: set(),
    PaymentStatus.FAILED: set(),
    PaymentStatus.CANCELLED: set(),
}


def new_payment_id():
    return f"pay_{uuid.uuid4().hex[:16]}"


class Payment(models.Model):
    id = models.CharField(max_length=40, primary_key=True, default=new_payment_id)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="payments")
    account_iban = models.CharField(max_length=34)
    # Внутренний перевод не связан с контрагентом: получатель — собственный счёт клиента.
    kind = models.CharField(max_length=10, choices=PaymentKind.choices, default=PaymentKind.EXTERNAL)
    counterparty = models.ForeignKey(
        Counterparty, on_delete=models.PROTECT, related_name="payments", null=True, blank=True,
    )
    recipient_name = models.CharField(max_length=200)
    recipient_unp = models.CharField(max_length=20)
    recipient_iban = models.CharField(max_length=34)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    currency = models.CharField(max_length=3)
    # Исходная сумма в валюте пользователя и зафиксированный курс НБРБ.
    # amount/currency всегда хранят сумму списания в валюте демо-счёта.
    source_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    source_currency = models.CharField(max_length=3, blank=True, default="")
    exchange_rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    rate_date = models.DateField(null=True, blank=True)
    rate_source = models.CharField(max_length=20, blank=True, default="")
    purpose = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(max_length=30, choices=PaymentStatus.choices, default=PaymentStatus.DRAFT)
    idempotency_key = models.CharField(max_length=80, blank=True, null=True, unique=True)
    bank_reference = models.CharField(max_length=40, blank=True, default="")
    error_code = models.CharField(max_length=60, blank=True, default="")
    error_message = models.CharField(max_length=300, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]


class AuditEvent(models.Model):
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="audit", null=True, blank=True)
    client_id = models.PositiveIntegerField()
    event = models.CharField(max_length=60)
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class PaymentPasskey(models.Model):
    # One owner for the entire local demo, including all selectable profiles.
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    credential_id = models.BinaryField()
    public_key = models.BinaryField()
    sign_count = models.PositiveBigIntegerField()


def new_eds_key_id():
    return f"eds_{uuid.uuid4().hex[:16]}"


class PaymentEdsKey(models.Model):
    """Публичная часть демо-ЭЦП. Приватный ключ остаётся в браузере пользователя."""

    ALGORITHM = "ECDSA_P256_SHA256"

    id = models.CharField(max_length=40, primary_key=True, default=new_eds_key_id)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="eds_keys")
    label = models.CharField(max_length=80, default="Демо-ЭЦП")
    algorithm = models.CharField(max_length=40, default=ALGORITHM)
    public_jwk = models.JSONField()
    fingerprint = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["client", "revoked_at"])]
