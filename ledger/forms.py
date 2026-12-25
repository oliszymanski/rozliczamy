from datetime import date

from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.contrib.auth.forms import UserCreationForm

from ledger.models import Expense, Invoice, TaxProfile


class TaxProfileForm(forms.ModelForm):
    class Meta:
        model = TaxProfile
        fields = [
            "tax_year",
            "nip",
            "company_name",
            "regon",
            "founded_date",
            "ceidg_status",
            "business_address",
            "pkd_main",
            "tax_form",
            "zus_regime",
            "settlement_period",
            "include_sickness_zus",
            "default_ryczalt_rate",
        ]
        widgets = {
            "founded_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"type": "text", "class": "date-picker", "readonly": True},
            ),
        }


class InvoiceForm(forms.ModelForm):
    VAT_CHOICES = [
        ("23", "23%"),
        ("8", "8%"),
        ("5", "5%"),
        ("0", "0%"),
        ("zw", "zw."),
        ("np", "np."),
    ]
    PAYMENT_CHOICES = [
        ("Przelew", "Przelew"),
        ("Gotówka", "Gotówka"),
        ("Karta", "Karta"),
        ("Płatność mobilna", "Płatność mobilna (np. BLIK)"),
    ]
    CURRENCY_CHOICES = [
        ("PLN", "PLN"),
        ("EUR", "EUR"),
        ("USD", "USD"),
        ("GBP", "GBP"),
    ]

    # Required invoice header / buyer fields
    number = forms.CharField(label="Numer faktury", required=True)
    issue_date = forms.DateField(
        label="Data wystawienia",
        required=True,
        initial=date.today,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    sale_date = forms.DateField(
        label="Data sprzedaży / wykonania usługi",
        required=True,
        initial=date.today,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    due_date = forms.DateField(
        label="Termin płatności",
        required=True,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    client_name = forms.CharField(label="Nazwa nabywcy", required=True)
    client_address = forms.CharField(
        label="Adres nabywcy",
        required=True,
        widget=forms.TextInput(attrs={"placeholder": "ul. Przykładowa 1, 00-001 Warszawa"}),
    )
    client_nip = forms.CharField(
        label="NIP nabywcy (opcjonalnie dla osób prywatnych)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "np. 1234567890"}),
    )
    payment_method = forms.ChoiceField(
        label="Forma płatności",
        choices=PAYMENT_CHOICES,
        initial="Przelew",
        required=True,
    )
    bank_account = forms.CharField(
        label="Numer rachunku bankowego (wymagany dla przelewu)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "PL 00 0000 0000 0000 0000 0000 0000"}),
    )
    currency = forms.ChoiceField(
        label="Waluta",
        choices=CURRENCY_CHOICES,
        initial="PLN",
        required=True,
    )

    # Required primary line item (auto-calculates net / VAT / gross)
    item_name = forms.CharField(
        label="Nazwa towaru / usługi",
        required=True,
        widget=forms.TextInput(attrs={"placeholder": "np. Usługi programistyczne"}),
    )
    item_unit = forms.CharField(label="Jednostka miary", initial="usł.", required=True)
    item_quantity = forms.DecimalField(
        label="Ilość",
        initial=Decimal("1"),
        min_value=Decimal("0.0001"),
        max_digits=12,
        decimal_places=4,
        required=True,
    )
    item_unit_price_net = forms.DecimalField(
        label="Cena jednostkowa netto",
        min_value=Decimal("0.00"),
        max_digits=12,
        decimal_places=2,
        required=True,
    )
    item_vat_rate = forms.ChoiceField(
        label="Stawka VAT",
        choices=VAT_CHOICES,
        initial="23",
        required=True,
    )

    class Meta:
        model = Invoice
        fields = [
            "number",
            "issue_date",
            "sale_date",
            "due_date",
            "client_name",
            "client_nip",
            "client_address",
            "payment_method",
            "bank_account",
            "currency",
            "ryczalt_rate",
            "notes",
            "attachment",
        ]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 2, "placeholder": "Opcjonalne uwagi na fakturze"}),
        }

    def clean(self):
        cleaned = super().clean()
        issue_date = cleaned.get("issue_date")
        due_date = cleaned.get("due_date")
        payment_method = cleaned.get("payment_method")
        bank_account = (cleaned.get("bank_account") or "").strip()

        if issue_date and due_date and due_date < issue_date:
            self.add_error(
                "due_date",
                "Termin płatności nie może być wcześniejszy niż data wystawienia.",
            )
        if payment_method == "Przelew" and not bank_account:
            self.add_error(
                "bank_account",
                "Podaj numer rachunku bankowego dla płatności przelewem.",
            )
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        qty = self.cleaned_data["item_quantity"]
        unit_net = self.cleaned_data["item_unit_price_net"]
        vat_code = self.cleaned_data["item_vat_rate"]

        net_total = (qty * unit_net).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        vat_map = {"23": Decimal("0.23"), "8": Decimal("0.08"), "5": Decimal("0.05")}
        vat_total = (net_total * vat_map.get(vat_code, Decimal("0.00"))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        gross_total = net_total + vat_total

        instance.net_amount = net_total
        instance.vat_amount = vat_total
        instance.gross_amount = gross_total
        instance.line_items = [
            {
                "lp": "1",
                "name": self.cleaned_data["item_name"],
                "unit": self.cleaned_data["item_unit"],
                "quantity": f"{qty.normalize():f}",
                "unit_price_net": f"{unit_net:.2f}",
                "net_value": f"{net_total:.2f}",
                "vat_rate": f"{vat_code}%" if vat_code.isdigit() else vat_code,
            }
        ]
        if commit:
            instance.save()
        return instance


class ExpenseForm(forms.ModelForm):
    class Meta:
        model = Expense
        fields = [
            "issue_date",
            "vendor",
            "description",
            "category",
            "net_amount",
            "vat_amount",
            "gross_amount",
            "deductible_ratio",
            "attachment",
        ]
        widgets = {
            "issue_date": forms.DateInput(attrs={"type": "date"}),
        }


class JsonImportForm(forms.Form):
    json_file = forms.FileField(label="Plik backupu JSON (np. rozliczamy_2026_backup.json)")


class RegisterWithKsefForm(UserCreationForm):
    tax_form = forms.ChoiceField(
        label="Forma opodatkowania",
        choices=[
            ("skala", "Skala podatkowa (12% / 32%)"),
            ("liniowy", "Podatek liniowy (19%)"),
            ("ryczalt", "Ryczałt od przychodów ewidencjonowanych"),
        ],
        initial="ryczalt",
    )
    zus_regime = forms.ChoiceField(
        label="Rodzaj ZUS",
        choices=[
            ("ulga_na_start", "Ulga na start (tylko zdrowotna)"),
            ("preferencyjny", "Preferencyjny ZUS (Mały ZUS)"),
            ("duzy_zus", "Pełny / Duży ZUS"),
        ],
        initial="preferencyjny",
    )
    settlement_period = forms.ChoiceField(
        label="Okres rozliczenia podatku (US)",
        choices=TaxProfile.SETTLEMENT_PERIOD_CHOICES,
        initial="monthly",
        help_text=(
            "ZUS jest zawsze opłacany co miesiąc. Kwartalnie można rozliczać "
            "podatek (PIT / ryczałt), jeśli spełniasz warunki małego podatnika lub nowej firmy."
        ),
    )
    default_ryczalt_rate = forms.DecimalField(
        label="Stawka ryczałtu (np. 0.12 = 12%)",
        max_digits=4,
        decimal_places=2,
        initial=Decimal("0.12"),
        required=False,
    )
    ksef_token = forms.CharField(
        label="Token KSeF (opcjonalnie)",
        required=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={"placeholder": "Możesz uzupełnić później w panelu"},
        ),
    )


class SidebarProfileForm(forms.ModelForm):
    class Meta:
        model = TaxProfile
        fields = [
            "company_name",
            "founded_date",
            "nip",
            "regon",
            "tax_form",
            "default_ryczalt_rate",
            "zus_regime",
            "settlement_period",
        ]
        widgets = {
            "founded_date": forms.DateInput(attrs={"type": "date", "readonly": True}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Founding date is read-only (cannot be modified from sidebar)
        self.fields["founded_date"].disabled = True
        self.fields["founded_date"].required = False

    def clean_default_ryczalt_rate(self):
        tax_form = self.cleaned_data.get("tax_form")
        if tax_form != "ryczalt":
            # Keep existing rate when tax form is not Ryczałt
            return self.instance.default_ryczalt_rate
        return self.cleaned_data.get("default_ryczalt_rate")


class KsefSettingsForm(forms.ModelForm):
    class Meta:
        model = TaxProfile
        fields = ["ksef_env", "ksef_token", "ksef_token_expires_at"]
        widgets = {
            "ksef_token": forms.PasswordInput(
                render_value=True,
                attrs={"placeholder": "Wklej token KSeF"},
            ),
            "ksef_token_expires_at": forms.DateInput(attrs={"type": "date"}),
        }
