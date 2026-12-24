from django import forms
from django import forms
from django.contrib.auth.forms import UserCreationForm
from ledger.models import TaxProfile

from ledger.models import Expense, Invoice, TaxProfile


class TaxProfileForm(forms.ModelForm):
    class Meta:
        model = TaxProfile
        fields = [
            "tax_year",
            "company_name",
            "nip",
            "tax_form",
            "zus_regime",
            "include_sickness_zus",
            "default_ryczalt_rate",
        ]


class InvoiceForm(forms.ModelForm):
    class Meta:
        model = Invoice
        fields = [
            "number",
            "issue_date",
            "client_name",
            "net_amount",
            "vat_amount",
            "gross_amount",
            "ryczalt_rate",
            "attachment",
        ]
        widgets = {
            "issue_date": forms.DateInput(attrs={"type": "date"}),
        }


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
            "include_sickness_zus",
            "default_ryczalt_rate",
        ]
        widgets = {
            "founded_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"type": "text", "class": "date-picker", "readonly": True},
            ),
        }

class RegisterWithKsefForm(UserCreationForm):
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
