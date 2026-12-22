from django.urls import path
from ledger import views

urlpatterns = [
    path("", views.landing, name="landing"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("register/", views.register, name="register"),
    path("profile/", views.edit_profile, name="edit_profile"),
    path("invoices/add/", views.add_invoice, name="add_invoice"),
    path("expenses/add/", views.add_expense, name="add_expense"),
    path("compare/", views.compare_tax_forms, name="compare_tax_forms"),
    path("monthly/", views.monthly_settlement, name="monthly_settlement"),
    path("export/json/", views.export_json, name="export_json"),
    path("import/json/", views.import_json, name="import_json"),
]
