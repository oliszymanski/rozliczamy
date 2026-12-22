from django import forms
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
            "founded_date": forms.DateInput(attrs={"type": "date"}),
        }
