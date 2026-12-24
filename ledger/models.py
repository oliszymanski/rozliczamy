from __future__ import annotations

from decimal import Decimal
from django.conf import settings
from django.db import models

# Create your models here.
def user_receipt_path(instance: "Expense", filename: str) -> str:
    """Zapisuje dokumenty w katalogu per użytkownik i rok/miesiąc."""
    return f"receipts/user_{instance.owner_id}/{instance.issue_date:%Y/%m}/{filename}"


def user_invoice_path(instance: "Invoice", filename: str) -> str:
    return f"invoices/user_{instance.owner_id}/{instance.issue_date:%Y/%m}/{filename}"


class TaxFormChoices(models.TextChoices):
    SKALA = "skala", "Skala podatkowa (12% / 32%)"
    LINIOWY = "liniowy", "Podatek liniowy (19%)"
    RYCZALT = "ryczalt", "Ryczałt ewidencjonowany"


class ZusRegimeChoices(models.TextChoices):
    ULGA_NA_START = "ulga_na_start", "Ulga na start"
    PREFERENCYJNY = "preferencyjny", "Preferencyjny ZUS"
    DUZY_ZUS = "duzy_zus", "Duży ZUS"


class TaxProfile(models.Model):
    """Ustawienia podatkowe JDG przypisane do konkretnego użytkownika i roku."""

    regon = models.CharField(max_length=14, blank=True)
    founded_date = models.DateField(null=True, blank=True)
    ceidg_status = models.CharField(max_length=64, blank=True)
    business_address = models.CharField(max_length=255, blank=True)
    pkd_main = models.CharField(max_length=32, blank=True)

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tax_profiles",
    )
    tax_year = models.PositiveIntegerField(default=2026)
    company_name = models.CharField(max_length=150, blank=True)
    nip = models.CharField(max_length=10, blank=True)
    tax_form = models.CharField(
        max_length=16,
        choices=TaxFormChoices.choices,
        default=TaxFormChoices.RYCZALT,
    )
    zus_regime = models.CharField(
        max_length=20,
        choices=ZusRegimeChoices.choices,
        default=ZusRegimeChoices.PREFERENCYJNY,
    )
    include_sickness_zus = models.BooleanField(default=False)
    default_ryczalt_rate = models.DecimalField(
        max_digits=5, decimal_places=4, default=Decimal("0.1200")
    )

    KSEF_ENV_CHOICES = [
            ("test", "Testowy (TE)"),
            ("demo", "Demo (TR)"),
            ("prod", "Produkcyjny (PRD)"),
        ]
    ksef_env = models.CharField(max_length=10, choices=KSEF_ENV_CHOICES, default="test")
    ksef_token = models.CharField(max_length=512, blank=True)
    ksef_token_expires_at = models.DateField(null=True, blank=True)

    class Meta:
        unique_together = ("owner", "tax_year")
        ordering = ["-tax_year"]

    def __str__(self) -> str:
        return f"{self.owner.username} ({self.tax_year}) — {self.get_tax_form_display()}"


class Invoice(models.Model):
    """Faktura przychodowa (B2B)."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="invoices",
    )
    number = models.CharField(max_length=64)
    issue_date = models.DateField()
    client_name = models.CharField(max_length=150)
    net_amount = models.DecimalField(max_digits=12, decimal_places=2)
    vat_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    gross_amount = models.DecimalField(max_digits=12, decimal_places=2)
    ryczalt_rate = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Opcjonalna stawka ryczałtu dla tej faktury (np. 0.1200 dla 12%).",
    )
    attachment = models.FileField(
        upload_to=user_invoice_path,
        null=True,
        blank=True,
        help_text="Opcjonalny plik PDF lub zdjęcie faktury.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    ksef_reference = models.CharField(max_length=100, blank=True)
    ksef_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-issue_date", "-id"]

    def __str__(self) -> str:
        return f"{self.number} ({self.issue_date}) — {self.net_amount} PLN"


class Expense(models.Model):
    """Koszt firmowy (KUP) wraz ze zdjęciem paragonu / potwierdzenia / faktury."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="expenses",
    )
    issue_date = models.DateField()
    vendor = models.CharField(max_length=150)
    description = models.CharField(max_length=255, blank=True)
    category = models.CharField(max_length=64, default="Ogólne")
    net_amount = models.DecimalField(max_digits=12, decimal_places=2)
    vat_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    gross_amount = models.DecimalField(max_digits=12, decimal_places=2)
    deductible_ratio = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        default=Decimal("1.00"),
        help_text="1.00 = 100% w koszty, 0.75 = 75% (np. samochód osobowy).",
    )
    attachment = models.FileField(
        upload_to=user_receipt_path,
        null=True,
        blank=True,
        help_text="Zdjęcie paragonu, potwierdzenia przelewu lub PDF faktury kosztowej.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-issue_date", "-id"]

    def __str__(self) -> str:
        return f"{self.vendor} ({self.issue_date}) — {self.gross_amount} PLN"
