from django.db import models


class Client(models.Model):
    id = models.PositiveIntegerField(primary_key=True)
    name = models.CharField(max_length=200)
    # Основной счёт профиля: его ассистент предлагает для черновика, если счёт не назван явно.
    primary_account_iban = models.CharField(max_length=34, blank=True, default="")
    counterparties = models.ManyToManyField("Counterparty", blank=True, related_name="clients")

    class Meta:
        ordering = ["id"]


class Account(models.Model):
    iban = models.CharField(max_length=34)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="accounts")
    balance = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    note = models.CharField(max_length=300, blank=True, default="")
    name = models.CharField(max_length=80, blank=True, default="")

    class Meta:
        ordering = ["iban"]
        constraints = [models.UniqueConstraint(fields=["client", "iban"], name="unique_client_account")]


class Counterparty(models.Model):
    id = models.CharField(max_length=20, primary_key=True)
    name = models.CharField(max_length=200)
    unp = models.CharField(max_length=20)
    owner = models.ForeignKey(Client, null=True, blank=True, on_delete=models.CASCADE, related_name="private_counterparties")
    # Личный контакт не удаляется физически, если на него ссылаются платежи.
    # Архив скрывает его из справочника, а повторное добавление восстанавливает запись.
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]


class CounterpartyAccount(models.Model):
    counterparty = models.ForeignKey(Counterparty, on_delete=models.CASCADE, related_name="accounts")
    iban = models.CharField(max_length=34, unique=True)
    owner = models.ForeignKey(Client, null=True, blank=True, on_delete=models.CASCADE)

    class Meta:
        ordering = ["iban"]


class CurrencyRate(models.Model):
    """Официальный курс НБРБ: BYN за Cur_Scale единиц валюты."""

    code = models.CharField(max_length=3, unique=True)
    name = models.CharField(max_length=100)
    scale = models.PositiveIntegerField(default=1)
    official_rate = models.DecimalField(max_digits=18, decimal_places=6)
    rate_date = models.DateField()
    fetched_at = models.DateTimeField()
    source = models.CharField(max_length=20, default="НБРБ")

    class Meta:
        ordering = ["code"]


class BankTransaction(models.Model):
    """Исполненная операция: из истории демо-данных или выполненный платёж (mock)."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="transactions")
    account_iban = models.CharField(max_length=34, blank=True, default="")
    date = models.DateField()
    counterparty_name = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    direction = models.CharField(max_length=3, default="OUT")
    status = models.CharField(max_length=50, default="Исполнен")
    doc_no = models.CharField(max_length=40, blank=True, default="")
    purpose = models.CharField(max_length=200, blank=True, default="")
    payment_id = models.CharField(max_length=40, blank=True, default="")

    class Meta:
        ordering = ["-date", "-id"]
