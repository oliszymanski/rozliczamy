from datetime import date

from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.contrib.auth.forms import UserCreationForm

from ledger.models import Expense, Invoice, TaxProfile
from ledger.validators import normalize_and_validate_pl_nrb



def _clean_optional_nrb(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    try:
        return normalize_and_validate_pl_nrb(raw)
    except ValueError as exc:
        raise forms.ValidationError(str(exc)) from exc



class RyczaltPercentField(forms.DecimalField):
    """Displays 0.12 / 0.085 as 12 / 8.5 and converts user input (e.g. '8,5' or '12%') back to a decimal fraction."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("min_value", Decimal("0"))
        kwargs.setdefault("max_value", Decimal("100"))
        kwargs.setdefault("max_digits", 5)
        kwargs.setdefault("decimal_places", 2)
        kwargs.setdefault(
            "widget",
            forms.TextInput(
                attrs={
                    "placeholder": "np. 12 lub 8.5",
                    "inputmode": "decimal",
                }
            ),
        )
        super().__init__(*args, **kwargs)

    def prepare_value(self, value):
        if value in (None, ""):
            return value
        # If Django passes an already-rendered string back after a validation error, leave it alone
        if isinstance(value, str):
            return value
        try:
            pct = (Decimal(str(value)) * Decimal("100")).normalize()
            # Format without scientific notation (e.g. 12, 8.5, 17, 5.5)
            return format(pct, "f")
        except Exception:
            return value

    def to_python(self, value):
        if value in self.empty_values:
            return None
        cleaned = str(value).strip().replace("%", "").replace(" ", "").replace(",", ".")
        pct = super().to_python(cleaned)
        if pct is None:
            return None
        return (pct / Decimal("100")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    def validate(self, value):
        if value is None:
            if self.required:
                raise forms.ValidationError(self.error_messages["required"], code="required")
            return
        pct = value * Decimal("100")
        if pct < self.min_value:
            raise forms.ValidationError(f"Stawka nie może być mniejsza niż {self.min_value}%.")
        if pct > self.max_value:
            raise forms.ValidationError(f"Stawka nie może być większa niż {self.max_value}%.")



class TaxProfileForm(forms.ModelForm):
    default_ryczalt_rate = RyczaltPercentField(
            label="Domyślna stawka ryczałtu (%)",
            required=False,
            help_text="Wpisz normalną wartość procentową, np. 12 lub 8.5.",
        )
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


        def clean_bank_account(self):
                return _clean_optional_nrb(self.cleaned_data.get("bank_account", ""))

        def clean_zus_account_number(self):
            return _clean_optional_nrb(self.cleaned_data.get("zus_account_number", ""))

        def clean_tax_microaccount(self):
            return _clean_optional_nrb(self.cleaned_data.get("tax_microaccount", ""))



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
    JST_GV_CHOICES = [
        ("2", "Nie (standardowa firma)"),
        ("1", "Tak"),
    ]

    # Step 1: Podstawy faktury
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
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    currency = forms.ChoiceField(
        label="Waluta",
        choices=CURRENCY_CHOICES,
        initial="PLN",
        required=True,
    )

    # Step 2: Nabywca
    client_nip = forms.CharField(
        label="NIP nabywcy (opcjonalnie dla osób prywatnych)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "np. 5252438017"}),
    )
    client_name = forms.CharField(label="Nazwa nabywcy", required=True)
    client_address = forms.CharField(
        label="Adres nabywcy",
        required=True,
        widget=forms.TextInput(attrs={"placeholder": "ul. Przykładowa 1, 00-001 Warszawa"}),
    )

    # Step 3: Pozycja na fakturze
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
    ryczalt_rate = RyczaltPercentField(
        label="Stawka ryczałtu (%)",
        required=False,
        help_text="Opcjonalna stawka ryczałtu dla tej faktury (np. 12 lub 8.5).",
    )

    # Step 4: Płatność i uwagi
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

    # Step 5: Dodatkowe dane KSeF FA(3)
    client_correspondence_address = forms.CharField(
        label="Adres korespondencyjny nabywcy (opcjonalnie)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Jeśli inny niż adres siedziby"}),
    )
    client_email = forms.EmailField(
        label="E-mail nabywcy (opcjonalnie)",
        required=False,
        widget=forms.EmailInput(attrs={"placeholder": "faktury@firma.pl"}),
    )
    client_phone = forms.CharField(
        label="Telefon nabywcy (opcjonalnie)",
        required=False,
        max_length=16,
        widget=forms.TextInput(attrs={"placeholder": "+48 600 000 000"}),
    )
    client_number = forms.CharField(
        label="Numer klienta / ID nabywcy (opcjonalnie)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Twój wewnętrzny nr kontrahenta"}),
    )
    client_is_jst = forms.ChoiceField(
        label="Czy nabywca to jednostka podrzędna JST?",
        choices=JST_GV_CHOICES,
        initial="2",
        required=True,
        help_text="Wymagane w KSeF FA(3). Dla zwykłych firm zostaw 'Nie'.",
    )
    client_is_gv = forms.ChoiceField(
        label="Czy nabywca jest członkiem grupy VAT (GV)?",
        choices=JST_GV_CHOICES,
        initial="2",
        required=True,
        help_text="Wymagane w KSeF FA(3). Dla zwykłych firm zostaw 'Nie'.",
    )

    class Meta:
        model = Invoice
        fields = [
            "number",
            "issue_date",
            "sale_date",
            "due_date",
            "currency",
            "client_nip",
            "client_name",
            "client_address",
            "payment_method",
            "bank_account",
            "ryczalt_rate",
            "notes",
            "attachment",
        ]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 3, "placeholder": "Opcjonalne uwagi na fakturze"}),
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
    # Company data (can be pre-filled via CEIDG / Biała Lista / KRS)
    nip = forms.CharField(
        label="NIP firmy (opcjonalnie — uzupełni dane z CEIDG / KRS)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "np. 1234567890"}),
    )
    company_name = forms.CharField(label="Nazwa firmy", required=False)
    regon = forms.CharField(label="REGON", required=False)
    business_address = forms.CharField(label="Adres siedziby", required=False)
    pkd_main = forms.CharField(label="Główne PKD", required=False)
    ceidg_status = forms.CharField(label="Status w rejestrze", required=False)
    founded_date = forms.DateField(
        label="Data założenia JDG",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Na tej podstawie wyliczymy dokładny harmonogram ZUS (Ulga na start → Preferencyjny → Duży ZUS).",
    )

    # Tax & ZUS path
    tax_form = forms.ChoiceField(
        label="Forma opodatkowania",
        choices=[
            ("skala", "Skala podatkowa (12% / 32%)"),
            ("liniowy", "Podatek liniowy (19%)"),
            ("ryczalt", "Ryczałt od przychodów ewidencjonowanych"),
        ],
        initial="ryczalt",
    )

    default_ryczalt_rate = RyczaltPercentField(
        label="Stawka ryczałtu (%)",
        initial=Decimal("0.12"),
        required=False,
        help_text="Wpisz normalną wartość procentową, np. 12 lub 8.5.",
    )

    zus_start_regime = forms.ChoiceField(
        label="Od jakiej ulgi ZUS rozpoczynasz?",
        choices=TaxProfile.ZUS_START_CHOICES,
        initial="ulga_na_start",
        help_text="Wybierz inną opcję, jeśli w ostatnich 60 mies. miałeś JDG lub pracujesz dla byłego pracodawcy.",
    )
    zus_regime = forms.ChoiceField(
        label="Rodzaj ZUS (fallback, gdy brak daty założenia)",
        choices=[
            ("ulga_na_start", "Ulga na start (tylko zdrowotna)"),
            ("preferencyjny", "Preferencyjny ZUS (Mały ZUS)"),
            ("duzy_zus", "Pełny / Duży ZUS"),
        ],
        initial="ulga_na_start",
        required=False,
    )
    include_sickness_zus = forms.BooleanField(
        label="Dobrowolne ubezpieczenie chorobowe (2,45%)",
        required=False,
        initial=False,
    )
    settlement_period = forms.ChoiceField(
        label="Okres rozliczenia podatku (US)",
        choices=TaxProfile.SETTLEMENT_PERIOD_CHOICES,
        initial="monthly",
    )

    # Optional bank / ZUS / US accounts (editable later in Account Settings)
    bank_account = forms.CharField(
        label="Firmowy numer rachunku bankowego (opcjonalnie)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "PL 00 0000 0000 0000 0000 0000 0000"}),
    )
    zus_account_number = forms.CharField(
        label="Indywidualny numer rachunku ZUS / NRS (opcjonalnie)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "26 cyfr z listu/PUE ZUS"}),
    )
    tax_microaccount = forms.CharField(
        label="Mikrorachunek podatkowy US (opcjonalnie)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Możesz wyliczyć z NIP lub wkleić"}),
    )
    ksef_token = forms.CharField(
        label="Token KSeF (opcjonalnie)",
        required=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={"placeholder": "Możesz uzupełnić później w panelu"},
        ),
    )

    def clean_bank_account(self):
        return _clean_optional_nrb(self.cleaned_data.get("bank_account", ""))

    def clean_zus_account_number(self):
        return _clean_optional_nrb(self.cleaned_data.get("zus_account_number", ""))

    def clean_tax_microaccount(self):
        return _clean_optional_nrb(self.cleaned_data.get("tax_microaccount", ""))


class SidebarProfileForm(forms.ModelForm):
    default_ryczalt_rate = RyczaltPercentField(
        label="Stawka ryczałtu (%)",
        required=False,
        help_text="Edytowalne tylko dla ryczałtu (np. 12 lub 8.5).",
    )
    class Meta:
        model = TaxProfile
        fields = [
            "company_name",
            "founded_date",
            "nip",
            "regon",
            "tax_form",
            "default_ryczalt_rate",
            "zus_start_regime",
            "zus_regime",
            "include_sickness_zus",
            "settlement_period",
            "bank_account",
            "zus_account_number",
            "tax_microaccount",
        ]

        widgets = {
            "founded_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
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
