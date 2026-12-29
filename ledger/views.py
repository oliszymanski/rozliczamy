from __future__ import annotations

import csv
import json
import re
from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from ledger.ksef_client import KsefError, fetch_invoice_xml, send_invoice_xml, sync_all_invoices
from ledger.ksef_xml import build_fa3_xml

from ledger.ceidg import CeidgError, fetch_company_by_nip
from ledger.company_lookup import CompanyLookupError, fetch_company_unified
from ledger.forms import (
    ExpenseForm,
    InvoiceForm,
    JsonImportForm,
    KsefSettingsForm,
    RegisterWithKsefForm,
    SidebarProfileForm,
    TaxProfileForm,
)
from ledger.invoice_pdf import (
    InvoiceLineItem,
    PdfInvoiceContext,
    extract_amounts_from_fa_xml,
    parse_fa_xml_to_context,
    render_invoice_pdf_bytes,
)
from ledger.ksef_client import KsefError, fetch_invoice_xml, sync_all_invoices
from ledger.models import (
    Expense,
    Invoice,
    KsefInvoice,
    LegalChange,
    MonthlyPaymentStatus,
    TaxProfile,
)
from ledger.schemas import (
    ExpenseSchema,
    InvoiceSchema,
    RozliczamyBackupSchema,
    TaxProfileSchema,
)
from ledger.tax_calendar import build_payment_calendar
from ledger.validators import generate_tax_microaccount, is_valid_pl_nip
from ledger.zus_export import build_zus_dra_xml, build_zus_zza_xml
from tax_engine import (
    ZusRegime,
    build_zus_schedule_summary,
    calculate_health_insurance_liniowy,
    calculate_health_insurance_ryczalt,
    calculate_health_insurance_skala,
    calculate_liniowy_advance,
    calculate_ryczalt_advance,
    calculate_skala_advance,
    calculate_social_zus,
    calculate_social_zus_for_month,
    min_health_for_month,
    ryczalt_health_for_month,
)

MONTH_NAMES_PL = {
    1: "Styczeń",
    2: "Luty",
    3: "Marzec",
    4: "Kwiecień",
    5: "Maj",
    6: "Czerwiec",
    7: "Lipiec",
    8: "Sierpień",
    9: "Wrzesień",
    10: "Październik",
    11: "Listopad",
    12: "Grudzień",
}

ALLOWED_DASHBOARD_WIDGETS = {
    "monthly",
    "comparison",
    "invoices",
    "expenses",
    "calendar_law",
    "zus_docs",
    "analytics",
}


def landing(request):
    """Strona główna (wizytówka) dla niezalogowanych; zalogowanych kieruje na dashboard."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    return render(request, "ledger/landing.html")


def register(request):
    """Rejestracja nowego konta przedsiębiorcy z ustawieniami podatkowymi i opcjonalnym tokenem KSeF."""
    if request.method == "POST":
        form = RegisterWithKsefForm(request.POST)
        if form.is_valid():
            user = form.save()
            TaxProfile.objects.update_or_create(
                owner=user,
                tax_year=2026,
                defaults={
                    "tax_form": form.cleaned_data.get("tax_form", "ryczalt"),
                    "zus_regime": form.cleaned_data.get("zus_regime", "preferencyjny"),
                    "settlement_period": form.cleaned_data.get("settlement_period", "monthly"),
                    "default_ryczalt_rate": form.cleaned_data.get("default_ryczalt_rate") or Decimal("0.12"),
                    "ksef_token": form.cleaned_data.get("ksef_token", "").strip(),
                },
            )
            login(request, user)
            return redirect("dashboard")
    else:
        form = RegisterWithKsefForm()
    return render(request, "registration/register.html", {"form": form})


@login_required
def dashboard(request):
    """Główny panel z KPI, mini-podglądem rozliczeń miesięcznych, porównaniem form, fakturami i kosztami."""
    raw_year = request.GET.get("year")
    try:
        selected_year = int(raw_year) if raw_year else 2026
    except ValueError:
        selected_year = 2026

    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=selected_year)
    invoices = Invoice.objects.filter(owner=request.user, issue_date__year=profile.tax_year)
    expenses = Expense.objects.filter(owner=request.user, issue_date__year=profile.tax_year)

    rev_by_month = {m: Decimal("0.00") for m in range(1, 13)}
    cost_by_month = {m: Decimal("0.00") for m in range(1, 13)}
    for inv in invoices:
        rev_by_month[inv.issue_date.month] += inv.net_amount
    for exp in expenses:
        cost_by_month[exp.issue_date.month] += exp.net_amount * exp.deductible_ratio

    total_revenue = sum(rev_by_month.values(), Decimal("0.00"))
    total_costs = sum(cost_by_month.values(), Decimal("0.00"))

    social_zus_monthly = calculate_social_zus(
        ZusRegime(profile.zus_regime), include_sickness=profile.include_sickness_zus
    )
    social_zus_yearly = social_zus_monthly * Decimal("12")

    tax_deadlines = build_payment_calendar(
        settlement_period=profile.settlement_period,
        tax_form=profile.tax_form,
        months_ahead=4,
    )
    legal_changes = LegalChange.objects.all()[:5]

    # 1. Rozliczenia miesięczne (12 wierszy dla karty na dashboardzie)
    monthly_rows = []
    payment_statuses = {
        ps.month: ps
        for ps in MonthlyPaymentStatus.objects.filter(
            owner=request.user, tax_year=profile.tax_year
        )
    }
    revenue_ytd = Decimal("0.00")
    costs_ytd = Decimal("0.00")
    zus_social_ytd = Decimal("0.00")
    health_paid_ytd = Decimal("0.00")
    previous_advances_paid = Decimal("0.00")
    prev_month_income = Decimal("0.00")

    for month in range(1, 13):
        rev_m = rev_by_month[month]
        cost_m = cost_by_month[month]
        revenue_ytd += rev_m
        costs_ytd += cost_m
        zus_social_ytd += social_zus_monthly

        if profile.tax_form == "skala":
            health_m = calculate_health_insurance_skala(prev_month_income)
            tax_res = calculate_skala_advance(
                month=month,
                revenue_ytd=revenue_ytd,
                costs_ytd=costs_ytd,
                zus_social_ytd=zus_social_ytd,
                previous_advances_paid=previous_advances_paid,
            )
            previous_advances_paid += tax_res.advance_to_pay
        elif profile.tax_form == "liniowy":
            health_m = calculate_health_insurance_liniowy(prev_month_income)
            health_paid_ytd += health_m
            tax_res = calculate_liniowy_advance(
                month=month,
                revenue_ytd=revenue_ytd,
                costs_ytd=costs_ytd,
                zus_social_ytd=zus_social_ytd,
                health_insurance_paid_ytd=health_paid_ytd,
                previous_advances_paid=previous_advances_paid,
            )
            previous_advances_paid += tax_res.advance_to_pay
        else:
            health_m = calculate_health_insurance_ryczalt(revenue_ytd)
            tax_res = calculate_ryczalt_advance(
                month=month,
                revenue_month=rev_m,
                ryczalt_rate=profile.default_ryczalt_rate,
                zus_social_month=social_zus_monthly,
                health_insurance_paid_month=health_m,
            )

        prev_month_income = max(Decimal("0.00"), rev_m - cost_m - social_zus_monthly)
        total_to_pay_m = social_zus_monthly + health_m + tax_res.advance_to_pay

        ps = payment_statuses.get(month)
        monthly_rows.append(
            {
                "month_num": month,
                "month_name": MONTH_NAMES_PL[month],
                "revenue": rev_m,
                "social_zus": social_zus_monthly,
                "health": health_m,
                "zus_total": social_zus_monthly + health_m,
                "tax_advance": tax_res.advance_to_pay,
                "total_to_pay": total_to_pay_m,
                "net_left": rev_m - cost_m - total_to_pay_m,
                "zus_paid": bool(ps and ps.zus_paid),
                "tax_paid": bool(ps and ps.tax_paid),
            }
        )

    current_month = date.today().month if profile.tax_year == date.today().year else 12
    current_row = monthly_rows[current_month - 1]
    zus_due_current = current_row["zus_total"]
    tax_due_current = current_row["tax_advance"]
    current_zus_paid = current_row["zus_paid"]
    current_tax_paid = current_row["tax_paid"]

    # 2. Porównanie 3 form opodatkowania (rocznie)
    income_after_costs = max(Decimal("0.00"), total_revenue - total_costs - social_zus_yearly)
    skala_health_y = calculate_health_insurance_skala(income_after_costs / Decimal("12")) * Decimal("12")
    skala_tax_y = calculate_skala_advance(
        12, total_revenue, total_costs, social_zus_yearly, Decimal("0.00")
    ).tax_due_ytd

    liniowy_health_y = calculate_health_insurance_liniowy(income_after_costs / Decimal("12")) * Decimal("12")
    liniowy_tax_y = calculate_liniowy_advance(
        12, total_revenue, total_costs, social_zus_yearly, liniowy_health_y, Decimal("0.00")
    ).tax_due_ytd

    ryczalt_health_y = calculate_health_insurance_ryczalt(total_revenue) * Decimal("12")
    ryczalt_tax_y = calculate_ryczalt_advance(
        12, total_revenue, profile.default_ryczalt_rate, social_zus_yearly, ryczalt_health_y
    ).tax_due_ytd

    comparisons = [
        {
            "name": "Skala (12%/32%)",
            "burden": skala_tax_y + skala_health_y + social_zus_yearly,
            "net_left": total_revenue - total_costs - skala_tax_y - skala_health_y - social_zus_yearly,
        },
        {
            "name": "Liniowy (19%)",
            "burden": liniowy_tax_y + liniowy_health_y + social_zus_yearly,
            "net_left": total_revenue - total_costs - liniowy_tax_y - liniowy_health_y - social_zus_yearly,
        },
        {
            "name": f"Ryczałt ({profile.default_ryczalt_rate * 100:.1f}%)",
            "burden": ryczalt_tax_y + ryczalt_health_y + social_zus_yearly,
            "net_left": total_revenue - total_costs - ryczalt_tax_y - ryczalt_health_y - social_zus_yearly,
        },
    ]
    best_form = max(comparisons, key=lambda c: c["net_left"])["name"]

    # KPI bieżącej formy
    health_monthly = current_row["health"]
    est_tax_ytd = sum((r["tax_advance"] for r in monthly_rows), Decimal("0.00"))

    # Expenses grouped by category (for the bottom breakdown chart)
    category_totals: dict[str, Decimal] = {}
    for exp in expenses:
        cat = exp.category.strip() if exp.category else "Inne"
        category_totals[cat] = category_totals.get(cat, Decimal("0.00")) + (
            exp.net_amount * exp.deductible_ratio
        )
    sorted_categories = sorted(
        category_totals.items(), key=lambda item: item[1], reverse=True
    )

    # Cumulative revenue, costs, and net left over the year
    cum_revenue = []
    cum_costs = []
    cum_net = []
    running_rev = Decimal("0.00")
    running_cost = Decimal("0.00")
    running_net = Decimal("0.00")
    for m, r in enumerate(monthly_rows, start=1):
        running_rev += r["revenue"]
        running_cost += cost_by_month[m]
        running_net += r["net_left"]
        cum_revenue.append(float(running_rev))
        cum_costs.append(float(running_cost))
        cum_net.append(float(running_net))

    chart_data_json = json.dumps(
        {
            "paid_zus": [bool(r["zus_paid"]) for r in monthly_rows],
            "paid_tax": [bool(r["tax_paid"]) for r in monthly_rows],
            "labels": [r["month_name"][:3] for r in monthly_rows],
            "revenue": [float(r["revenue"]) for r in monthly_rows],
            "costs": [float(cost_by_month[m]) for m in range(1, 13)],
            "burden": [float(r["total_to_pay"]) for r in monthly_rows],
            "net_left": [float(r["net_left"]) for r in monthly_rows],
            "summary": {
                "net_left": max(
                    0.0,
                    float(
                        total_revenue
                        - total_costs
                        - est_tax_ytd
                        - (social_zus_yearly + (health_monthly * Decimal("12")))
                    ),
                ),
                "zus_social": float(social_zus_yearly),
                "health": float(health_monthly * Decimal("12")),
                "tax": float(est_tax_ytd),
            },
            "categories": {
                "labels": [k for k, _ in sorted_categories],
                "values": [float(v) for _, v in sorted_categories],
            },
            "cumulative": {
                "revenue": cum_revenue,
                "costs": cum_costs,
                "net_left": cum_net,
            },
        }
    )

    ksef_days_left = None
    if profile.ksef_token_expires_at:
        ksef_days_left = (profile.ksef_token_expires_at - date.today()).days

    ksef_sent_invoices = (
        KsefInvoice.objects.filter(owner=request.user, direction="issued")
        if profile.ksef_token
        else []
    )
    ksef_received_invoices = (
        KsefInvoice.objects.filter(owner=request.user, direction="received")
        if profile.ksef_token
        else []
    )

    context = {
        "profile": profile,
        "invoices": invoices,
        "expenses": expenses,
        "total_revenue": total_revenue,
        "total_costs": total_costs,
        "social_zus_monthly": social_zus_monthly,
        "health_monthly": health_monthly,
        "est_tax_ytd": est_tax_ytd,
        "monthly_rows": monthly_rows,
        "comparisons": comparisons,
        "best_form": best_form,
        "import_form": JsonImportForm(),
        "chart_data_json": chart_data_json,
        "sidebar_profile_form": SidebarProfileForm(instance=profile),
        "ksef_settings_form": KsefSettingsForm(instance=profile),
        "ksef_days_left": ksef_days_left,
        "ksef_sent_invoices": ksef_sent_invoices,
        "ksef_received_invoices": ksef_received_invoices,
        "dashboard_layout": profile.dashboard_layout or {},
        "tax_deadlines": tax_deadlines,
        "legal_changes": legal_changes,
        "has_income": total_revenue > Decimal("0.00"),
        "has_ksef_token": bool(profile.ksef_token),
        "current_month": current_month,
        "current_month_name": current_row["month_name"],
        "zus_due_current": zus_due_current,
        "tax_due_current": tax_due_current,
        "current_zus_paid": current_zus_paid,
        "current_tax_paid": current_tax_paid,
    }
    return render(request, "ledger/dashboard.html", context)


def _submit_invoice_to_ksef(invoice: Invoice, profile: TaxProfile, ksef_extra: dict | None = None) -> str:
    xml_str = build_fa3_xml(profile, invoice, ksef_extra=ksef_extra)
    ksef_number = send_invoice_xml(
        env=profile.ksef_env,
        nip=profile.nip,
        ksef_token=profile.ksef_token,
        invoice_xml=xml_str,
    )
    invoice.ksef_reference = ksef_number
    invoice.ksef_xml = xml_str
    invoice.source = "ksef"
    invoice.ksef_sent_at = timezone.now()
    invoice.save(update_fields=["ksef_reference", "ksef_xml", "source", "ksef_sent_at"])
    return ksef_number


@login_required
def add_invoice(request):
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)

    if request.method == "POST":
        form = InvoiceForm(request.POST, request.FILES)
        if form.is_valid():
            invoice = form.save(commit=False)
            invoice.owner = request.user
            invoice.save()

            ksef_extra = {
                "corresp_address": form.cleaned_data.get("client_correspondence_address", ""),
                "email": form.cleaned_data.get("client_email", ""),
                "phone": form.cleaned_data.get("client_phone", ""),
                "client_number": form.cleaned_data.get("client_number", ""),
                "is_jst": form.cleaned_data.get("client_is_jst", "2"),
                "is_gv": form.cleaned_data.get("client_is_gv", "2"),
            }

            if "send_ksef" in request.POST:
                if not profile.ksef_token:
                    messages.warning(
                        request,
                        f"Zapisano fakturę {invoice.number}, ale najpierw dodaj token KSeF w ustawieniach, aby ją wysłać.",
                    )
                else:
                    try:
                        ksef_no = _submit_invoice_to_ksef(invoice, profile, ksef_extra=ksef_extra)
                        messages.success(
                            request,
                            f"Wysłano fakturę {invoice.number} do KSeF ({ksef_no}).",
                        )
                    except KsefError as exc:
                        messages.error(
                            request,
                            f"Zapisano fakturę {invoice.number}, ale wysyłka do KSeF nie powiodła się: {exc}",
                        )
            else:
                messages.success(request, f"Dodano fakturę {invoice.number}.")
            return redirect("dashboard")
    else:
        form = InvoiceForm()

    return render(
        request,
        "ledger/entry_form.html",
        {
            "form": form,
            "title": "Dodaj fakturę przychodową",
            "is_invoice_form": True,
            "has_ksef_token": bool(profile.ksef_token),
        },
    )

@login_required
def add_expense(request):
    if request.method == "POST":
        form = ExpenseForm(request.POST, request.FILES)
        if form.is_valid():
            expense = form.save(commit=False)
            expense.owner = request.user
            expense.save()
            messages.success(request, f"Dodano koszt: {expense.vendor}.")
            return redirect("dashboard")
    else:
        form = ExpenseForm()
    return render(request, "ledger/entry_form.html", {"form": form, "title": "Dodaj koszt / paragon"})


@login_required
def edit_profile(request):
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)

    if request.method == "POST":
        if "fetch_ceidg" in request.POST:
            raw_nip = request.POST.get("nip", "")
            try:
                data = fetch_company_unified(raw_nip)
                profile.nip = data.nip
                if data.company_name:
                    profile.company_name = data.company_name
                profile.regon = data.regon
                profile.founded_date = data.founded_date
                profile.ceidg_status = data.status
                profile.business_address = data.address
                profile.pkd_main = data.pkd_main
                if data.suggested_zus:
                    profile.zus_regime = data.suggested_zus
                profile.save()
                messages.success(
                    request,
                    f"Pobrano dane ({data.source.upper()}) dla NIP {data.nip} ({data.company_name}).",
                )
            except CompanyLookupError as exc:
                messages.error(request, str(exc))
            return redirect("edit_profile")

        form = TaxProfileForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, "Zapisano ustawienia podatkowe.")
            return redirect("dashboard")
    else:
        form = TaxProfileForm(instance=profile)

    return render(
        request,
        "ledger/entry_form.html",
        {
            "form": form,
            "title": "Ustawienia podatkowe JDG",
            "show_ceidg": True,
        },
    )


@login_required
def export_json(request):
    """Eksportuje cały rok podatkowy użytkownika do walidowanego pliku JSON."""
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
    invoices = Invoice.objects.filter(owner=request.user, issue_date__year=profile.tax_year)
    expenses = Expense.objects.filter(owner=request.user, issue_date__year=profile.tax_year)

    backup = RozliczamyBackupSchema(
        profile=TaxProfileSchema(
            tax_year=profile.tax_year,
            company_name=profile.company_name,
            nip=profile.nip,
            tax_form=profile.tax_form,
            zus_regime=profile.zus_regime,
            include_sickness_zus=profile.include_sickness_zus,
            default_ryczalt_rate=profile.default_ryczalt_rate,
        ),
        invoices=[
            InvoiceSchema(
                number=i.number,
                issue_date=i.issue_date,
                client_name=i.client_name,
                net_amount=i.net_amount,
                vat_amount=i.vat_amount,
                gross_amount=i.gross_amount,
                ryczalt_rate=i.ryczalt_rate,
                attachment_path=i.attachment.name if i.attachment else None,
            )
            for i in invoices
        ],
        expenses=[
            ExpenseSchema(
                issue_date=e.issue_date,
                vendor=e.vendor,
                description=e.description,
                category=e.category,
                net_amount=e.net_amount,
                vat_amount=e.vat_amount,
                gross_amount=e.gross_amount,
                deductible_ratio=e.deductible_ratio,
                attachment_path=e.attachment.name if e.attachment else None,
            )
            for e in expenses
        ],
    )

    payload = backup.model_dump_json(indent=2)
    response = HttpResponse(payload, content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="rozliczamy_{profile.tax_year}_backup.json"'
    )
    return response


@login_required
def import_json(request):
    """Importuje i waliduje backup JSON (Pydantic v2) w atomowej transakcji."""
    if request.method == "POST":
        form = JsonImportForm(request.POST, request.FILES)
        if form.is_valid():
            raw_bytes = request.FILES["json_file"].read()
            try:
                data = json.loads(raw_bytes.decode("utf-8"))
                backup = RozliczamyBackupSchema.model_validate(data)
            except Exception as exc:
                messages.error(request, f"Nieprawidłowy plik JSON: {exc}")
                return redirect("dashboard")

            with transaction.atomic():
                profile, _ = TaxProfile.objects.update_or_create(
                    owner=request.user,
                    tax_year=backup.profile.tax_year,
                    defaults={
                        "company_name": backup.profile.company_name,
                        "nip": backup.profile.nip,
                        "tax_form": backup.profile.tax_form,
                        "zus_regime": backup.profile.zus_regime,
                        "include_sickness_zus": backup.profile.include_sickness_zus,
                        "default_ryczalt_rate": backup.profile.default_ryczalt_rate,
                    },
                )
                for inv in backup.invoices:
                    Invoice.objects.create(
                        owner=request.user,
                        number=inv.number,
                        issue_date=inv.issue_date,
                        client_name=inv.client_name,
                        net_amount=inv.net_amount,
                        vat_amount=inv.vat_amount,
                        gross_amount=inv.gross_amount,
                        ryczalt_rate=inv.ryczalt_rate,
                    )
                for exp in backup.expenses:
                    Expense.objects.create(
                        owner=request.user,
                        issue_date=exp.issue_date,
                        vendor=exp.vendor,
                        description=exp.description,
                        category=exp.category,
                        net_amount=exp.net_amount,
                        vat_amount=exp.vat_amount,
                        gross_amount=exp.gross_amount,
                        deductible_ratio=exp.deductible_ratio,
                    )
            messages.success(
                request,
                f"Zaimportowano profil {profile.tax_year} "
                f"({len(backup.invoices)} faktur, {len(backup.expenses)} kosztów).",
            )
    return redirect("dashboard")


@login_required
def compare_tax_forms(request):
    """Szczegółowe porównanie Skali, Liniowego i Ryczałtu z pełnym rozpisaniem obliczeń i uzasadnieniem."""
    raw_year = request.GET.get("year")
    try:
        selected_year = int(raw_year) if raw_year else date.today().year
    except ValueError:
        selected_year = date.today().year

    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=selected_year)
    invoices = Invoice.objects.filter(owner=request.user, issue_date__year=profile.tax_year)
    expenses = Expense.objects.filter(owner=request.user, issue_date__year=profile.tax_year)

    total_revenue = sum((inv.net_amount for inv in invoices), Decimal("0.00"))
    total_costs = sum(
        (exp.net_amount * exp.deductible_ratio for exp in expenses), Decimal("0.00")
    )
    social_zus_monthly = calculate_social_zus(
        ZusRegime(profile.zus_regime), include_sickness=profile.include_sickness_zus
    )
    social_zus_yearly = social_zus_monthly * Decimal("12")

    zero = Decimal("0.00")
    cost_ratio = (total_costs / total_revenue * Decimal("100")) if total_revenue > zero else zero
    income_after_costs = max(zero, total_revenue - total_costs - social_zus_yearly)

    # --- 1. Skala podatkowa (12% / 32%) ---
    skala_health_y = calculate_health_insurance_skala(income_after_costs / Decimal("12")) * Decimal("12")
    skala_res = calculate_skala_advance(
        month=12,
        revenue_ytd=total_revenue,
        costs_ytd=total_costs,
        zus_social_ytd=social_zus_yearly,
        previous_advances_paid=zero,
    )
    skala_tax = skala_res.tax_due_ytd
    skala_base = income_after_costs
    skala_note = (
        "Dochód mieści się w kwocie wolnej 30 000 zł (0% PIT)."
        if skala_base <= Decimal("30000.00")
        else (
            "Dochód mieści się w I progu (12% powyżej 30 000 zł)."
            if skala_base <= Decimal("120000.00")
            else "Część dochodu powyżej 120 000 zł wchodzi w II próg (32%)."
        )
    )

    # --- 2. Podatek liniowy (19%) ---
    liniowy_health_y = calculate_health_insurance_liniowy(income_after_costs / Decimal("12")) * Decimal("12")
    liniowy_res = calculate_liniowy_advance(
        month=12,
        revenue_ytd=total_revenue,
        costs_ytd=total_costs,
        zus_social_ytd=social_zus_yearly,
        health_insurance_paid_ytd=liniowy_health_y,
        previous_advances_paid=zero,
    )
    liniowy_tax = liniowy_res.tax_due_ytd
    liniowy_base = getattr(liniowy_res, "tax_base", income_after_costs)

    # --- 3. Ryczałt ---
    ryczalt_pct = profile.default_ryczalt_rate * Decimal("100")
    ryczalt_health_y = calculate_health_insurance_ryczalt(total_revenue) * Decimal("12")
    ryczalt_health_deducted = (ryczalt_health_y * Decimal("0.5")).quantize(Decimal("0.01"))
    ryczalt_res = calculate_ryczalt_advance(
        month=12,
        revenue_month=total_revenue,
        ryczalt_rate=profile.default_ryczalt_rate,
        zus_social_month=social_zus_yearly,
        health_insurance_paid_month=ryczalt_health_y,
    )
    ryczalt_tax = ryczalt_res.tax_due_ytd
    ryczalt_base = max(zero, total_revenue - social_zus_yearly - ryczalt_health_deducted)
    if total_revenue <= Decimal("60000.00"):
        ryczalt_tier_note = "I próg zdrowotnej (przychód ≤ 60 000 zł)."
    elif total_revenue <= Decimal("300000.00"):
        ryczalt_tier_note = "II próg zdrowotnej (60 000 – 300 000 zł)."
    else:
        ryczalt_tier_note = "III próg zdrowotnej (przychód > 300 000 zł)."

    def _pack(code, name, short_name, tax, health, health_deducted, costs_used, base, rule_note):
        burden = tax + health + social_zus_yearly
        net_left = total_revenue - total_costs - burden
        eff_rate = (burden / total_revenue * Decimal("100")) if total_revenue > zero else zero
        return {
            "code": code,
            "name": name,
            "short_name": short_name,
            "is_current": profile.tax_form == code,
            "costs_used": costs_used,
            "costs_ignored": code == "ryczalt",
            "zus": social_zus_yearly,
            "health": health,
            "health_deducted": health_deducted,
            "tax_base": base,
            "tax": tax,
            "total_burden": burden,
            "net_left": net_left,
            "net_left_monthly": (net_left / Decimal("12")).quantize(Decimal("0.01")),
            "effective_rate": eff_rate.quantize(Decimal("0.1")),
            "rule_note": rule_note,
        }

    comparisons = [
        _pack(
            "skala",
            "Skala podatkowa (12% / 32%)",
            "Skala (12%/32%)",
            skala_tax,
            skala_health_y,
            zero,
            total_costs,
            skala_base,
            skala_note,
        ),
        _pack(
            "liniowy",
            "Podatek liniowy (19%)",
            "Liniowy (19%)",
            liniowy_tax,
            liniowy_health_y,
            min(liniowy_health_y, max(zero, income_after_costs - liniowy_base)),
            total_costs,
            liniowy_base,
            "Stała stawka 19% niezależnie od wysokości dochodu; brak kwoty wolnej.",
        ),
        _pack(
            "ryczalt",
            f"Ryczałt ({ryczalt_pct:.1f}%)",
            f"Ryczałt ({ryczalt_pct:.1f}%)",
            ryczalt_tax,
            ryczalt_health_y,
            ryczalt_health_deducted,
            zero,
            ryczalt_base,
            f"Koszty KUP nie pomniejszają podatku. {ryczalt_tier_note}",
        ),
    ]

    ranked = sorted(comparisons, key=lambda c: c["net_left"], reverse=True)
    best = ranked[0]
    current_obj = next((c for c in comparisons if c["is_current"]), None)

    for item in comparisons:
        item["diff_vs_best"] = (best["net_left"] - item["net_left"]).quantize(Decimal("0.01"))
        item["diff_vs_best_monthly"] = (item["diff_vs_best"] / Decimal("12")).quantize(Decimal("0.01"))
        item["is_best"] = item["code"] == best["code"]

    # --- Human-readable "Dlaczego ta forma wygrywa?" ---
    why_reasons: list[str] = []
    if total_revenue <= zero:
        why_reasons.append(
            "Brak jeszcze przychodów w tym roku — dodaj faktury, aby zobaczyć realne porównanie podatkowe."
        )
    else:
        runner_up = ranked[1]
        third = ranked[2]
        gap_2 = best["net_left"] - runner_up["net_left"]
        gap_3 = best["net_left"] - third["net_left"]
        why_reasons.append(
            f"{best['name']} zostawia w kieszeni o {gap_2:,.2f} zł/rok "
            f"({(gap_2 / Decimal('12')):,.2f} zł/m-c) więcej niż {runner_up['short_name']} "
            f"oraz o {gap_3:,.2f} zł/rok więcej niż {third['short_name']}.".replace(",", " ")
        )

        # Costs insight
        if best["code"] == "ryczalt":
            why_reasons.append(
                f"Twoje koszty KUP to {cost_ratio:.1f}% przychodu — przy niskich kosztach "
                f"niższa stawka ryczałtu ({ryczalt_pct:.1f}%) i ryczałtowa składka zdrowotna "
                "przeważają nad brakiem możliwości odliczania wydatków."
            )
        elif cost_ratio >= Decimal("25"):
            why_reasons.append(
                f"Twoje koszty KUP stanowią aż {cost_ratio:.1f}% przychodu "
                f"({total_costs:,.2f} zł). Ryczałt nie pozwala ich odliczyć, więc "
                f"forma na dochodzie ({best['short_name']}) wypada korzystniej.".replace(",", " ")
            )

        # Bracket / allowance insight
        if best["code"] == "skala":
            why_reasons.append(skala_note)
        elif best["code"] == "liniowy":
            why_reasons.append(
                "Przy tym poziomie dochodu Skala wchodzi w drugi próg (32%), "
                "a liniowy (19%) ogranicza zarówno podatek, jak i składkę zdrowotną (4,9% vs 9%)."
            )

        # Note about reliefs not modeled automatically
        if best["code"] != "skala":
            why_reasons.append(
                "Uwaga: jeśli możesz rozliczać się wspólnie z małżonkiem lub korzystasz z ulg (np. na dzieci), "
                "Skala podatkowa może w praktyce wypaść korzystniej niż wynika z samej kwoty."
            )

    savings_vs_current = (
        (best["net_left"] - current_obj["net_left"]).quantize(Decimal("0.01"))
        if current_obj
        else zero
    )

    compare_chart_json = json.dumps(
        {
            "labels": [c["short_name"] for c in comparisons],
            "net_left": [float(c["net_left"]) for c in comparisons],
            "tax": [float(c["tax"]) for c in comparisons],
            "health": [float(c["health"]) for c in comparisons],
            "zus": [float(c["zus"]) for c in comparisons],
        }
    )

    return render(
        request,
        "ledger/compare.html",
        {
            "profile": profile,
            "total_revenue": total_revenue,
            "total_costs": total_costs,
            "cost_ratio": cost_ratio.quantize(Decimal("0.1")),
            "comparisons": comparisons,
            "ranked": ranked,
            "best": best,
            "best_name": best["name"],
            "current_form": current_obj,
            "savings_vs_current": savings_vs_current,
            "savings_vs_current_monthly": (savings_vs_current / Decimal("12")).quantize(Decimal("0.01")),
            "why_reasons": why_reasons,
            "compare_chart_json": compare_chart_json,
        },
    )


@login_required
def monthly_settlement(request):
    """Generuje tabelę rozliczeń miesiąc po miesiącu (styczeń–grudzień)."""
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
    invoices = Invoice.objects.filter(owner=request.user, issue_date__year=profile.tax_year)
    expenses = Expense.objects.filter(owner=request.user, issue_date__year=profile.tax_year)

    rev_by_month = {m: Decimal("0.00") for m in range(1, 13)}
    cost_by_month = {m: Decimal("0.00") for m in range(1, 13)}

    for inv in invoices:
        rev_by_month[inv.issue_date.month] += inv.net_amount
    for exp in expenses:
        cost_by_month[exp.issue_date.month] += exp.net_amount * exp.deductible_ratio

    social_zus_monthly = calculate_social_zus(
        ZusRegime(profile.zus_regime), include_sickness=profile.include_sickness_zus
    )

    rows = []
    revenue_ytd = Decimal("0.00")
    costs_ytd = Decimal("0.00")
    zus_social_ytd = Decimal("0.00")
    health_paid_ytd = Decimal("0.00")
    previous_advances_paid = Decimal("0.00")
    prev_month_income = Decimal("0.00")

    for month in range(1, 13):
        rev_m = rev_by_month[month]
        cost_m = cost_by_month[month]

        revenue_ytd += rev_m
        costs_ytd += cost_m
        zus_social_ytd += social_zus_monthly

        if profile.tax_form == "skala":
            health_m = calculate_health_insurance_skala(prev_month_income)
            tax_res = calculate_skala_advance(
                month=month,
                revenue_ytd=revenue_ytd,
                costs_ytd=costs_ytd,
                zus_social_ytd=zus_social_ytd,
                previous_advances_paid=previous_advances_paid,
            )
            previous_advances_paid += tax_res.advance_to_pay
        elif profile.tax_form == "liniowy":
            health_m = calculate_health_insurance_liniowy(prev_month_income)
            health_paid_ytd += health_m
            tax_res = calculate_liniowy_advance(
                month=month,
                revenue_ytd=revenue_ytd,
                costs_ytd=costs_ytd,
                zus_social_ytd=zus_social_ytd,
                health_insurance_paid_ytd=health_paid_ytd,
                previous_advances_paid=previous_advances_paid,
            )
            previous_advances_paid += tax_res.advance_to_pay
        else:
            health_m = calculate_health_insurance_ryczalt(revenue_ytd)
            tax_res = calculate_ryczalt_advance(
                month=month,
                revenue_month=rev_m,
                ryczalt_rate=profile.default_ryczalt_rate,
                zus_social_month=social_zus_monthly,
                health_insurance_paid_month=health_m,
            )

        prev_month_income = max(Decimal("0.00"), rev_m - cost_m - social_zus_monthly)
        total_zus_m = social_zus_monthly + health_m
        total_to_pay_m = total_zus_m + tax_res.advance_to_pay

        rows.append(
            {
                "month_num": month,
                "month_name": MONTH_NAMES_PL[month],
                "revenue": rev_m,
                "costs": cost_m,
                "social_zus": social_zus_monthly,
                "health": health_m,
                "total_zus": total_zus_m,
                "tax_advance": tax_res.advance_to_pay,
                "total_to_pay": total_to_pay_m,
                "net_left": rev_m - cost_m - total_to_pay_m,
            }
        )

    totals = {
        "revenue": sum((r["revenue"] for r in rows), Decimal("0.00")),
        "costs": sum((r["costs"] for r in rows), Decimal("0.00")),
        "social_zus": sum((r["social_zus"] for r in rows), Decimal("0.00")),
        "health": sum((r["health"] for r in rows), Decimal("0.00")),
        "total_zus": sum((r["total_zus"] for r in rows), Decimal("0.00")),
        "tax_advance": sum((r["tax_advance"] for r in rows), Decimal("0.00")),
        "total_to_pay": sum((r["total_to_pay"] for r in rows), Decimal("0.00")),
        "net_left": sum((r["net_left"] for r in rows), Decimal("0.00")),
    }

    return render(
        request,
        "ledger/monthly.html",
        {
            "profile": profile,
            "rows": rows,
            "totals": totals,
        },
    )


@login_required
def update_profile_sidebar(request):
    if request.method != "POST":
        return redirect("dashboard")
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
    form = SidebarProfileForm(request.POST, instance=profile)
    if form.is_valid():
        form.save()
        messages.success(request, "Zaktualizowano profil firmy.")
    else:
        messages.error(request, "Nie udało się zapisać profilu. Sprawdź poprawność pól.")
    return redirect("dashboard")


@login_required
def update_ksef_settings(request):
    if request.method != "POST":
        return redirect("dashboard")
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
    form = KsefSettingsForm(request.POST, instance=profile)
    if form.is_valid():
        form.save()
        messages.success(request, "Zapisano ustawienia KSeF.")
    else:
        messages.error(request, "Nie udało się zapisać ustawień KSeF.")
    return redirect("dashboard")


@login_required
def send_invoice_ksef(request, invoice_id: int):
    if request.method != "POST":
        return redirect("dashboard")

    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
    if not profile.ksef_token:
        messages.error(request, "Najpierw dodaj token KSeF w menu po lewej stronie.")
        return redirect("dashboard")

    invoice = Invoice.objects.filter(owner=request.user, pk=invoice_id).first()
    if not invoice:
        messages.error(request, "Nie znaleziono faktury.")
        return redirect("dashboard")

    if invoice.source == "ksef" and invoice.ksef_reference:
        invoice.ksef_sent_at = timezone.now()
        invoice.save(update_fields=["ksef_sent_at"])
        messages.info(
            request,
            f"Faktura {invoice.number} jest już w KSeF ({invoice.ksef_reference}). "
            "Ponowna wysyłka identycznego dokumentu FA(3) wymaga korekty lub osobnego wywołania API (duplikaty dostają kod 440).",
        )
        return redirect("dashboard")

    try:
        ksef_no = _submit_invoice_to_ksef(invoice, profile)
        messages.success(
            request,
            f"Wysłano fakturę {invoice.number} do KSeF ({ksef_no}).",
        )
    except KsefError as exc:
        messages.error(request, f"Nie udało się wysłać faktury do KSeF: {exc}")

    return redirect("dashboard")


@login_required
def sync_ksef(request):
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "Invalid method."}, status=405)

    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
    if not profile.ksef_token:
        return JsonResponse(
            {"ok": False, "error": "Najpierw dodaj token KSeF w menu po lewej stronie."},
            status=400,
        )

    try:
        issued, received = sync_all_invoices(
            env=profile.ksef_env,
            nip=profile.nip,
            ksef_token=profile.ksef_token,
        )
    except KsefError as exc:
        return JsonResponse({"ok": False, "error": f"KSeF: {exc}"}, status=400)

    _persist_ksef_list(request.user, "issued", issued)
    _persist_ksef_list(request.user, "received", received)

    for kinv in KsefInvoice.objects.filter(owner=request.user, direction="issued"):
        _promote_ksef_issued_to_invoice(request.user, kinv, profile)

    return JsonResponse(
        {
            "ok": True,
            "message": f"Zsynchronizowano z KSeF: wystawione: {len(issued)}, otrzymane: {len(received)}.",
            "issued": issued,
            "received": received,
        }
    )


def _persist_ksef_list(user, direction: str, items: list[dict]) -> None:
    for item in items:
        ksef_no = (item.get("ksef_number") or "").strip()
        if not ksef_no:
            continue
        raw_date = (item.get("issue_date") or "")[:10]
        try:
            dt = date.fromisoformat(raw_date)
        except ValueError:
            dt = None
        KsefInvoice.objects.update_or_create(
            owner=user,
            ksef_number=ksef_no,
            defaults={
                "direction": direction,
                "invoice_number": item.get("invoice_number") or "",
                "issue_date": dt,
                "counterparty_name": item.get("counterparty_name") or "—",
                "counterparty_nip": item.get("counterparty_nip") or "",
                "gross_amount": Decimal(str(item.get("gross_amount") or "0.00")),
                "raw_meta": item,
            },
        )


@login_required
def export_zus_xml(request, doc_type: str):
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
    today = date.today()

    if doc_type == "zza":
        code = "054000" if profile.zus_regime == "ulga_na_start" else "057000"
        xml_bytes = build_zus_zza_xml(
            nip=profile.nip,
            regon=profile.regon,
            company_name=profile.company_name,
            founded_date=profile.founded_date,
            insurance_title_code=code,
        )
        filename = f"ZUS_ZZA_{profile.nip or 'draft'}.xml"
    else:
        xml_bytes = build_zus_dra_xml(
            nip=profile.nip,
            regon=profile.regon,
            company_name=profile.company_name,
            year=profile.tax_year,
            month=today.month,
            social_zus=Decimal("0.00"),  # replace with social_zus_monthly
            health_zus=Decimal("0.00"),  # replace with health_monthly
        )
        filename = f"ZUS_DRA_{profile.tax_year}_{today.month:02d}.xml"

    resp = HttpResponse(xml_bytes, content_type="application/xml")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def group_tax_quarterly(monthly_rows: list[dict]) -> list[dict]:
    """Combines monthly tax advances into Q1–Q4 buckets while keeping ZUS monthly."""
    quarters = [
        ("Q1 (Sty–Mar)", [1, 2, 3], "20.04"),
        ("Q2 (Kwi–Cze)", [4, 5, 6], "20.07"),
        ("Q3 (Lip–Wrz)", [7, 8, 9], "20.10"),
        ("Q4 (Paź–Gru)", [10, 11, 12], "20.01"),
    ]
    rows_by_m = {r["month"]: r for r in monthly_rows}
    out = []
    for label, months, due_label in quarters:
        bucket = [rows_by_m[m] for m in months if m in rows_by_m]
        revenue = sum((r["revenue"] for r in bucket), Decimal("0.00"))
        tax = sum((r.get("tax_due", r.get("tax", Decimal("0.00"))) for r in bucket), Decimal("0.00"))
        zus = sum((r.get("zus_total", Decimal("0.00")) for r in bucket), Decimal("0.00"))
        out.append(
            {
                "label": label,
                "due_date": due_label,
                "revenue": revenue,
                "zus": zus,
                "tax_due": tax,
            }
        )
    return out


def _norm_inv_no(val: str) -> str:
    return re.sub(r"\s+", "", (val or "").strip().lower()).rstrip("/")


def _promote_ksef_issued_to_invoice(user, kinv: KsefInvoice, profile: TaxProfile) -> Invoice | None:
    """Links or creates an Invoice row for an issued KSeF invoice without double-counting."""
    if kinv.direction != "issued" or not kinv.ksef_number or not kinv.issue_date:
        return None

    # 1. Exact KSeF match already exists
    existing = Invoice.objects.filter(owner=user, ksef_reference=kinv.ksef_number).first()
    if existing:
        if kinv.raw_xml and not existing.ksef_xml:
            existing.ksef_xml = kinv.raw_xml
            existing.save(update_fields=["ksef_xml"])
        return existing

    # 2. Match a manually entered invoice with the same normalized number & date
    target_no = _norm_inv_no(kinv.invoice_number)
    for manual in Invoice.objects.filter(
        owner=user, issue_date__year=kinv.issue_date.year, ksef_reference=""
    ):
        if _norm_inv_no(manual.number) == target_no and manual.issue_date == kinv.issue_date:
            manual.ksef_reference = kinv.ksef_number
            manual.source = "ksef"
            if kinv.raw_xml:
                manual.ksef_xml = kinv.raw_xml
            manual.save(update_fields=["ksef_reference", "source", "ksef_xml"])
            return manual

    # 3. Extract net/vat from XML if cached, otherwise from raw_meta, else treat as VAT-exempt (net = gross)
    meta = kinv.raw_meta or {}
    net_val = None
    vat_val = None
    gross_val = kinv.gross_amount
    if kinv.raw_xml:
        net_val, vat_val, xml_gross = extract_amounts_from_fa_xml(kinv.raw_xml)
        if xml_gross:
            gross_val = xml_gross
    if net_val is None and meta.get("netAmount") is not None:
        net_val = Decimal(str(meta["netAmount"]))
    if vat_val is None and meta.get("vatAmount") is not None:
        vat_val = Decimal(str(meta["vatAmount"]))

    if net_val is None:
        net_val = gross_val - (vat_val or Decimal("0.00"))
    if vat_val is None:
        vat_val = max(Decimal("0.00"), gross_val - net_val)

    return Invoice.objects.create(
        owner=user,
        number=kinv.invoice_number or kinv.ksef_number[:25],
        issue_date=kinv.issue_date,
        client_name=kinv.counterparty_name or "—",
        net_amount=net_val,
        vat_amount=vat_val,
        gross_amount=gross_val,
        ryczalt_rate=profile.default_ryczalt_rate,
        source="ksef",
        ksef_reference=kinv.ksef_number,
        ksef_xml=kinv.raw_xml,
    )


def _safe_pdf_filename(number: str, fallback: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", number or "").strip("_")
    return f"Faktura_{clean or fallback}.pdf"


@login_required
def download_invoice_pdf(request, invoice_id: int):
    invoice = get_object_or_404(Invoice, pk=invoice_id, owner=request.user)
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=invoice.issue_date.year)

    is_real_ksef = bool(invoice.ksef_reference) and invoice.source == "ksef"
    xml_str = invoice.ksef_xml

    if is_real_ksef and not xml_str and profile.ksef_token:
        try:
            xml_str = fetch_invoice_xml(
                env=profile.ksef_env,
                nip=profile.nip,
                ksef_token=profile.ksef_token,
                ksef_number=invoice.ksef_reference,
            )
            invoice.ksef_xml = xml_str
            invoice.save(update_fields=["ksef_xml"])
        except KsefError as exc:
            messages.error(
                request,
                f"Nie udało się pobrać pełnego XML z KSeF ({exc}). Wygenerowano podgląd uproszczony.",
            )

    if xml_str and is_real_ksef:
        ctx = parse_fa_xml_to_context(xml_str, invoice.ksef_reference, profile.ksef_env)
    else:
        manual_items = [
            InvoiceLineItem(
                lp=str(row.get("lp", idx)),
                name=str(row.get("name", "—")),
                unit=str(row.get("unit", "szt.")),
                quantity=str(row.get("quantity", "1")),
                unit_price_net=str(row.get("unit_price_net", "—")),
                net_value=str(row.get("net_value", "—")),
                vat_rate=str(row.get("vat_rate", "—")),
            )
            for idx, row in enumerate(invoice.line_items or [], start=1)
        ]
        ctx = PdfInvoiceContext(
            invoice_number=invoice.number,
            issue_date=invoice.issue_date.strftime("%d-%m-%Y"),
            sale_date=invoice.sale_date.strftime("%d-%m-%Y") if invoice.sale_date else "",
            due_date=invoice.due_date.strftime("%d-%m-%Y") if invoice.due_date else "",
            currency=invoice.currency or "PLN",
            seller_name=profile.company_name or request.user.username,
            seller_nip=profile.nip,
            seller_address=profile.business_address,
            buyer_name=invoice.client_name,
            buyer_nip=invoice.client_nip,
            buyer_address=invoice.client_address,
            net_total=invoice.net_amount,
            vat_total=invoice.vat_amount,
            gross_total=invoice.gross_amount,
            payment_method=invoice.payment_method,
            bank_account=invoice.bank_account,
            notes=invoice.notes,
            items=manual_items,
            ksef_number="",
            qr_svg="",
            is_ksef_xml=False,
        )

    pdf_bytes = render_invoice_pdf_bytes(ctx)
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{_safe_pdf_filename(invoice.number, str(invoice.pk))}"'
    return resp


@login_required
def download_ksef_invoice_pdf(request, ksef_invoice_id: int):
    """PDF download for received (purchase) KSeF invoices shown under Koszty i paragony."""
    kinv = get_object_or_404(KsefInvoice, pk=ksef_invoice_id, owner=request.user)
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)

    xml_str = kinv.raw_xml
    if not xml_str and profile.ksef_token:
        try:
            xml_str = fetch_invoice_xml(
                env=profile.ksef_env,
                nip=profile.nip,
                ksef_token=profile.ksef_token,
                ksef_number=kinv.ksef_number,
            )
            kinv.raw_xml = xml_str
            kinv.save(update_fields=["raw_xml"])
        except KsefError as exc:
            messages.error(request, f"KSeF: {exc}")
            return redirect("dashboard")

    ctx = parse_fa_xml_to_context(xml_str, kinv.ksef_number, profile.ksef_env)
    pdf_bytes = render_invoice_pdf_bytes(ctx)
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{_safe_pdf_filename(kinv.invoice_number, str(kinv.pk))}"'
    return resp


@login_required
def delete_invoice(request, invoice_id: int):
    if request.method != "POST":
        return redirect("dashboard")
    invoice = get_object_or_404(Invoice, pk=invoice_id, owner=request.user)
    if invoice.source == "ksef":
        messages.error(request, "Nie można usunąć faktury pobranej z KSeF.")
        return redirect("dashboard")
    number = invoice.number
    invoice.delete()
    messages.success(request, f"Usunięto fakturę {number}.")
    return redirect("dashboard")


@login_required
def save_dashboard_layout(request):
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "Invalid method."}, status=405)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "Nieprawidłowy JSON."}, status=400)

    order = [w for w in (payload.get("order") or []) if w in ALLOWED_DASHBOARD_WIDGETS]
    hidden = [w for w in (payload.get("hidden") or []) if w in ALLOWED_DASHBOARD_WIDGETS]
    raw_widths = payload.get("widths") or {}
    widths = {
        k: v
        for k, v in raw_widths.items()
        if k in ALLOWED_DASHBOARD_WIDGETS and v in ("half", "full")
    }

    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
    profile.dashboard_layout = {
        "order": order,
        "hidden": hidden,
        "widths": widths,
    }
    profile.save(update_fields=["dashboard_layout"])
    return JsonResponse({"ok": True})


def _pl_dec(val: Decimal) -> str:
    """Formats Decimal with a comma for Polish Excel."""
    return f"{val:.2f}".replace(".", ",")


@login_required
def export_csv(request, dataset: str):
    """Exports dashboard datasets as Excel-friendly CSV (UTF-8 BOM, ';' separator)."""
    raw_year = request.GET.get("year")
    try:
        tax_year = int(raw_year) if raw_year else 2026
    except ValueError:
        tax_year = 2026

    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=tax_year)
    invoices = Invoice.objects.filter(owner=request.user, issue_date__year=tax_year).order_by("issue_date", "id")
    expenses = Expense.objects.filter(owner=request.user, issue_date__year=tax_year).order_by("issue_date", "id")

    filename_map = {
        "monthly": f"rozliczenia_miesieczne_{tax_year}.csv",
        "comparison": f"porownanie_form_{tax_year}.csv",
        "invoices": f"faktury_przychodowe_{tax_year}.csv",
        "expenses": f"koszty_paragony_{tax_year}.csv",
        "monthly_net": f"wynik_netto_mm_{tax_year}.csv",
        "expenses_categories": f"koszty_kup_kategorie_{tax_year}.csv",
    }
    if dataset not in filename_map:
        return HttpResponse("Nieznany zestaw danych.", status=404)

    response = HttpResponse(content_type="text/csv; charset=utf-8-sig")
    response["Content-Disposition"] = f'attachment; filename="{filename_map[dataset]}"'
    writer = csv.writer(response, delimiter=";")

    if dataset == "invoices":
        writer.writerow([
            "Numer", "Data wystawienia", "Data sprzedaży", "Termin płatności",
            "Kontrahent", "NIP nabywcy", "Źródło", "Nr KSeF",
            "Netto (PLN)", "VAT (PLN)", "Brutto (PLN)", "Waluta", "Forma płatności",
        ])
        for inv in invoices:
            writer.writerow([
                inv.number,
                inv.issue_date.strftime("%d-%m-%Y"),
                inv.sale_date.strftime("%d-%m-%Y") if inv.sale_date else "",
                inv.due_date.strftime("%d-%m-%Y") if inv.due_date else "",
                inv.client_name,
                inv.client_nip,
                "KSeF" if inv.source == "ksef" else "Ręczna",
                inv.ksef_reference,
                _pl_dec(inv.net_amount),
                _pl_dec(inv.vat_amount),
                _pl_dec(inv.gross_amount),
                inv.currency or "PLN",
                inv.payment_method,
            ])
        return response

    if dataset == "expenses":
        writer.writerow([
            "Data", "Sprzedawca", "Opis", "Kategoria",
            "Netto (PLN)", "VAT (PLN)", "Brutto (PLN)",
            "Udział KUP", "Koszt KUP (PLN)",
        ])
        for exp in expenses:
            kup_val = exp.net_amount * exp.deductible_ratio
            writer.writerow([
                exp.issue_date.strftime("%d-%m-%Y"),
                exp.vendor,
                exp.description,
                exp.category,
                _pl_dec(exp.net_amount),
                _pl_dec(exp.vat_amount),
                _pl_dec(exp.gross_amount),
                _pl_dec(exp.deductible_ratio),
                _pl_dec(kup_val),
            ])
        return response

    if dataset == "expenses_categories":
        category_totals: dict[str, Decimal] = {}
        for exp in expenses:
            cat = exp.category.strip() if exp.category else "Inne"
            category_totals[cat] = category_totals.get(cat, Decimal("0.00")) + (
                exp.net_amount * exp.deductible_ratio
            )
        writer.writerow(["Kategoria", "Koszty KUP (PLN)"])
        for cat, total in sorted(category_totals.items(), key=lambda item: item[1], reverse=True):
            writer.writerow([cat, _pl_dec(total)])
        return response

    # Shared monthly calculation for: monthly, monthly_net, comparison
    rev_by_month = {m: Decimal("0.00") for m in range(1, 13)}
    cost_by_month = {m: Decimal("0.00") for m in range(1, 13)}
    for inv in invoices:
        rev_by_month[inv.issue_date.month] += inv.net_amount
    for exp in expenses:
        cost_by_month[exp.issue_date.month] += exp.net_amount * exp.deductible_ratio

    social_zus_monthly = calculate_social_zus(
        ZusRegime(profile.zus_regime), include_sickness=profile.include_sickness_zus
    )
    social_zus_yearly = social_zus_monthly * Decimal("12")

    if dataset == "comparison":
        total_revenue = sum(rev_by_month.values(), Decimal("0.00"))
        total_costs = sum(cost_by_month.values(), Decimal("0.00"))
        income_after_costs = max(Decimal("0.00"), total_revenue - total_costs - social_zus_yearly)

        skala_health_y = calculate_health_insurance_skala(income_after_costs / Decimal("12")) * Decimal("12")
        skala_tax_y = calculate_skala_advance(
            12, total_revenue, total_costs, social_zus_yearly, Decimal("0.00")
        ).tax_due_ytd

        liniowy_health_y = calculate_health_insurance_liniowy(income_after_costs / Decimal("12")) * Decimal("12")
        liniowy_tax_y = calculate_liniowy_advance(
            12, total_revenue, total_costs, social_zus_yearly, liniowy_health_y, Decimal("0.00")
        ).tax_due_ytd

        ryczalt_health_y = calculate_health_insurance_ryczalt(total_revenue) * Decimal("12")
        ryczalt_tax_y = calculate_ryczalt_advance(
            12, total_revenue, profile.default_ryczalt_rate, social_zus_yearly, ryczalt_health_y
        ).tax_due_ytd

        writer.writerow([
            "Forma", "Podatek (PLN)", "Zdrowotna (PLN)",
            "ZUS społeczny (PLN)", "Daniny razem (PLN)", "Zostaje netto (PLN)",
        ])
        for name, tax_y, health_y in [
            ("Skala (12%/32%)", skala_tax_y, skala_health_y),
            ("Liniowy (19%)", liniowy_tax_y, liniowy_health_y),
            (f"Ryczałt ({profile.default_ryczalt_rate * 100:.1f}%)", ryczalt_tax_y, ryczalt_health_y),
        ]:
            burden = tax_y + health_y + social_zus_yearly
            net_left = total_revenue - total_costs - burden
            writer.writerow([
                name, _pl_dec(tax_y), _pl_dec(health_y),
                _pl_dec(social_zus_yearly), _pl_dec(burden), _pl_dec(net_left),
            ])
        return response

    revenue_ytd = Decimal("0.00")
    costs_ytd = Decimal("0.00")
    zus_social_ytd = Decimal("0.00")
    health_paid_ytd = Decimal("0.00")
    previous_advances_paid = Decimal("0.00")
    prev_month_income = Decimal("0.00")

    if dataset == "monthly_net":
        writer.writerow(["Miesiąc", "Wynik netto (PLN)"])
    else:
        writer.writerow([
            "Miesiąc", "Przychód netto (PLN)", "Koszty KUP (PLN)",
            "ZUS społeczny (PLN)", "Zdrowotna (PLN)", "Podatek (PLN)",
            "ZUS + US (PLN)", "Zostaje netto (PLN)",
        ])

    for month in range(1, 13):
        rev_m = rev_by_month[month]
        cost_m = cost_by_month[month]
        revenue_ytd += rev_m
        costs_ytd += cost_m
        zus_social_ytd += social_zus_monthly

        if profile.tax_form == "skala":
            health_m = calculate_health_insurance_skala(prev_month_income)
            tax_res = calculate_skala_advance(
                month, revenue_ytd, costs_ytd, zus_social_ytd, previous_advances_paid
            )
            previous_advances_paid += tax_res.advance_to_pay
        elif profile.tax_form == "liniowy":
            health_m = calculate_health_insurance_liniowy(prev_month_income)
            health_paid_ytd += health_m
            tax_res = calculate_liniowy_advance(
                month, revenue_ytd, costs_ytd, zus_social_ytd, health_paid_ytd, previous_advances_paid
            )
            previous_advances_paid += tax_res.advance_to_pay
        else:
            health_m = calculate_health_insurance_ryczalt(revenue_ytd)
            tax_res = calculate_ryczalt_advance(
                month, rev_m, profile.default_ryczalt_rate, social_zus_monthly, health_m
            )

        prev_month_income = max(Decimal("0.00"), rev_m - cost_m - social_zus_monthly)
        total_to_pay_m = social_zus_monthly + health_m + tax_res.advance_to_pay
        net_left_m = rev_m - cost_m - total_to_pay_m

        if dataset == "monthly_net":
            writer.writerow([MONTH_NAMES_PL[month], _pl_dec(net_left_m)])
        else:
            writer.writerow([
                MONTH_NAMES_PL[month],
                _pl_dec(rev_m),
                _pl_dec(cost_m),
                _pl_dec(social_zus_monthly),
                _pl_dec(health_m),
                _pl_dec(tax_res.advance_to_pay),
                _pl_dec(total_to_pay_m),
                _pl_dec(net_left_m),
            ])
    return response


@login_required
def lookup_ceidg_json(request):
    raw_nip = (request.GET.get("nip") or "").strip()
    try:
        data = fetch_company_unified(raw_nip)
    except CompanyLookupError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)

    return JsonResponse(
        {
            "ok": True,
            "nip": data.nip,
            "company_name": data.company_name,
            "address": data.address,
            "regon": data.regon,
            "krs": data.krs,
            "source": data.source,
        }
    )


@login_required
def toggle_monthly_payment(request):
    """Toggles paid status for ZUS or Tax (US) for a given year and month."""
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "Invalid method."}, status=405)

    try:
        payload = json.loads(request.body.decode("utf-8"))
        year = int(payload.get("year"))
        month = int(payload.get("month"))
        kind = str(payload.get("kind") or "")
    except (ValueError, TypeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "Nieprawidłowe dane."}, status=400)

    if kind not in ("zus", "tax") or not (1 <= month <= 12):
        return JsonResponse({"ok": False, "error": "Nieprawidłowy parametr."}, status=400)

    obj, _ = MonthlyPaymentStatus.objects.get_or_create(
        owner=request.user,
        tax_year=year,
        month=month,
    )
    if kind == "zus":
        obj.zus_paid = not obj.zus_paid
        obj.zus_paid_at = timezone.now() if obj.zus_paid else None
        obj.save(update_fields=["zus_paid", "zus_paid_at"])
        is_paid = obj.zus_paid
    else:
        obj.tax_paid = not obj.tax_paid
        obj.tax_paid_at = timezone.now() if obj.tax_paid else None
        obj.save(update_fields=["tax_paid", "tax_paid_at"])
        is_paid = obj.tax_paid

    return JsonResponse(
        {
            "ok": True,
            "year": year,
            "month": month,
            "kind": kind,
            "paid": is_paid,
        }
    )
