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
    path("profile/sidebar/", views.update_profile_sidebar, name="update_profile_sidebar"),
    path("ksef/settings/", views.update_ksef_settings, name="update_ksef_settings"),
    path("ksef/send/<int:invoice_id>/", views.send_invoice_ksef, name="send_invoice_ksef"),
    path("ksef/sync/", views.sync_ksef, name="sync_ksef"),
]
