from django.contrib import admin
from ledger.models import Expense, Invoice, TaxProfile


@admin.register(TaxProfile)
class TaxProfileAdmin(admin.ModelAdmin):
    list_display = ("owner", "tax_year", "tax_form", "zus_regime", "company_name")
    list_filter = ("tax_year", "tax_form", "zus_regime")


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ("number", "owner", "issue_date", "client_name", "net_amount", "gross_amount")
    list_filter = ("issue_date", "owner")


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("vendor", "owner", "issue_date", "category", "gross_amount", "deductible_ratio")
    list_filter = ("issue_date", "category", "owner")
