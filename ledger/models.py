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


    SETTLEMENT_PERIOD_CHOICES = [
            ("monthly", "Miesięcznie (do 20. dnia kolejnego miesiąca)"),
            ("quarterly", "Kwartalnie (do 20. kwietnia, lipca, października i stycznia)"),
        ]


    settlement_period = models.CharField(
            max_length=10,
            choices=SETTLEMENT_PERIOD_CHOICES,
            default="monthly",
            verbose_name="Rozliczenie podatku (US)",
        )

    dashboard_layout = models.JSONField(default=dict, blank=True)
    ZUS_START_CHOICES = [
            ("ulga_na_start", "Ulga na start → Preferencyjny → Duży ZUS"),
            ("preferencyjny", "Od razu Preferencyjny → Duży ZUS (bez ulgi na start)"),
            ("duzy_zus", "Od razu Pełny / Duży ZUS"),
        ]
    zus_start_regime = models.CharField(
        max_length=20,
        choices=ZUS_START_CHOICES,
        default="ulga_na_start",
        verbose_name="Ścieżka startu ZUS",
    )

    bank_account = models.CharField(
        max_length=40,
        blank=True,
        default="",
        verbose_name="Firmowy numer rachunku bankowego",
    )

    zus_account_number = models.CharField(
        max_length=40,
        blank=True,
        default="",
        verbose_name="Indywidualny numer rachunku ZUS (NRS)",
    )

    tax_microaccount = models.CharField(
        max_length=40,
        blank=True,
        default="",
        verbose_name="Mikrorachunek podatkowy (US)",
    )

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

    SOURCE_CHOICES = [
            ("manual", "Ręczna"),
            ("ksef", "KSeF"),
        ]

    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default="manual")
    ksef_xml = models.TextField(blank=True, default="")
    sale_date = models.DateField(null=True, blank=True, verbose_name="Data sprzedaży")
    due_date = models.DateField(null=True, blank=True, verbose_name="Termin płatności")
    payment_method = models.CharField(
        max_length=30, blank=True, default="Przelew", verbose_name="Forma płatności"
    )
    bank_account = models.CharField(
        max_length=40, blank=True, default="", verbose_name="Numer rachunku bankowego"
    )
    currency = models.CharField(
        max_length=10, blank=True, default="PLN", verbose_name="Waluta"
    )
    client_nip = models.CharField(
        max_length=20, blank=True, default="", verbose_name="NIP nabywcy"
    )
    client_address = models.CharField(
        max_length=255, blank=True, default="", verbose_name="Adres nabywcy"
    )
    line_items = models.JSONField(default=list, blank=True, verbose_name="Pozycje faktury")
    notes = models.TextField(blank=True, default="", verbose_name="Uwagi")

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



class TaxParameters(models.Model):
    year = models.PositiveIntegerField(unique=True)
    min_wage = models.DecimalField(max_digits=10, decimal_places=2)
    projected_avg_wage = models.DecimalField(max_digits=10, decimal_places=2)
    zus_30x_limit = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    tax_free_amount = models.DecimalField(max_digits=10, decimal_places=2, default=30000)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def pref_zus_base(self):
        return (self.min_wage * Decimal("0.30")).quantize(Decimal("0.01"))

    @property
    def big_zus_base(self):
        return (self.projected_avg_wage * Decimal("0.60")).quantize(Decimal("0.01"))

    def __str__(self):
        return f"Parametry podatkowe {self.year} (min: {self.min_wage} PLN)"



class KsefInvoice(models.Model):
    DIRECTION_CHOICES = [
        ("issued", "Wystawiona (Subject1)"),
        ("received", "Otrzymana (Subject2)"),
    ]

    raw_xml = models.TextField(blank=True, default="")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    direction = models.CharField(max_length=10, choices=DIRECTION_CHOICES)
    ksef_number = models.CharField(max_length=80)
    invoice_number = models.CharField(max_length=120, blank=True)
    issue_date = models.DateField(null=True, blank=True)
    counterparty_name = models.CharField(max_length=255, blank=True)
    counterparty_nip = models.CharField(max_length=20, blank=True)
    gross_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    raw_meta = models.JSONField(default=dict, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("owner", "ksef_number")
        ordering = ["-issue_date", "-id"]

    def __str__(self):
        return f"{self.invoice_number} ({self.ksef_number})"



class LegalChange(models.Model):
    eli_id = models.CharField(max_length=120, unique=True)
    title = models.TextField()
    effective_date = models.DateField(null=True, blank=True)
    published_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=120, blank=True)
    source_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-effective_date", "-published_date"]

    def __str__(self):
        return f"{self.eli_id}: {self.title[:60]}"



class MonthlyPaymentStatus(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="monthly_payments",
    )
    tax_year = models.PositiveIntegerField()
    month = models.PositiveSmallIntegerField()  # 1..12
    zus_paid = models.BooleanField(default=False)
    zus_paid_at = models.DateTimeField(null=True, blank=True)
    tax_paid = models.BooleanField(default=False)
    tax_paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ("owner", "tax_year", "month")
        ordering = ["tax_year", "month"]

    def __str__(self) -> str:
        return f"{self.owner} {self.tax_year}-{self.month:02d} (ZUS={self.zus_paid}, US={self.tax_paid})"
