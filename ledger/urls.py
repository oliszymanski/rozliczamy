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
    path("zus/export/<str:doc_type>/", views.export_zus_xml, name="export_zus_xml"),
    path("invoices/<int:invoice_id>/pdf/", views.download_invoice_pdf, name="download_invoice_pdf"),
    path("ksef/<int:ksef_invoice_id>/pdf/", views.download_ksef_invoice_pdf, name="download_ksef_invoice_pdf"),
    path("invoices/<int:invoice_id>/delete/", views.delete_invoice, name="delete_invoice"),
    path("dashboard/layout/", views.save_dashboard_layout, name="save_dashboard_layout"),
    path("export/csv/<str:dataset>/", views.export_csv, name="export_csv"),
    path("ceidg/lookup/", views.lookup_ceidg_json, name="lookup_ceidg_json"),
    path("dashboard/payment-status/", views.toggle_monthly_payment, name="toggle_monthly_payment"),
]
