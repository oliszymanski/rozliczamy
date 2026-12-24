from __future__ import annotations

import json
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render

from ledger.forms import ExpenseForm, InvoiceForm, JsonImportForm, TaxProfileForm
from ledger.models import Expense, Invoice, TaxProfile
from ledger.schemas import (
    ExpenseSchema,
    InvoiceSchema,
    RozliczamyBackupSchema,
    TaxProfileSchema,
)

from django.http import JsonResponse

from ledger.ksef_client import KsefError, sync_all_invoices

from datetime import date
from django.utils import timezone
from ledger.forms import KsefSettingsForm, RegisterWithKsefForm, SidebarProfileForm

from ledger.ceidg import CeidgError, fetch_company_by_nip

from tax_engine import (
    ZusRegime,
    calculate_health_insurance_liniowy,
    calculate_health_insurance_ryczalt,
    calculate_health_insurance_skala,
    calculate_liniowy_advance,
    calculate_ryczalt_advance,
    calculate_skala_advance,
    calculate_social_zus,
)


def landing(request):
    """Strona główna (wizytówka) dla niezalogowanych; zalogowanych kieruje na dashboard."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    return render(request, "ledger/landing.html")


def register(request):
    """Rejestracja nowego konta przedsiębiorcy z opcjonalnym tokenem KSeF."""
    if request.method == "POST":
        form = RegisterWithKsefForm(request.POST)
        if form.is_valid():
            user = form.save()
            TaxProfile.objects.create(
                owner=user,
                tax_year=2026,
                ksef_token=form.cleaned_data.get("ksef_token", "").strip(),
            )
            login(request, user)
            return redirect("dashboard")
    else:
        form = RegisterWithKsefForm()
    return render(request, "registration/register.html", {"form": form})


@login_required
def dashboard(request):
    """Główny panel z KPI, mini-podglądem rozliczeń miesięcznych, porównaniem form, fakturami i kosztami."""
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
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

    # 1. Rozliczenia miesięczne (skrócone do 12 wierszy dla karty na dashboardzie)
    monthly_rows = []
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
        monthly_rows.append(
            {
                "month_name": MONTH_NAMES_PL[month],
                "revenue": rev_m,
                "tax_advance": tax_res.advance_to_pay,
                "total_to_pay": total_to_pay_m,
                "net_left": rev_m - cost_m - total_to_pay_m,
            }
        )

    # 2. Porównanie 3 form opodatkowania (rocznie)
    income_after_costs = max(Decimal("0.00"), total_revenue - total_costs - social_zus_yearly)
    skala_health_y = calculate_health_insurance_skala(income_after_costs / Decimal("12")) * Decimal("12")
    skala_tax_y = calculate_skala_advance(12, total_revenue, total_costs, social_zus_yearly, Decimal("0.00")).tax_due_ytd

    liniowy_health_y = calculate_health_insurance_liniowy(income_after_costs / Decimal("12")) * Decimal("12")
    liniowy_tax_y = calculate_liniowy_advance(12, total_revenue, total_costs, social_zus_yearly, liniowy_health_y, Decimal("0.00")).tax_due_ytd

    ryczalt_health_y = calculate_health_insurance_ryczalt(total_revenue) * Decimal("12")
    ryczalt_tax_y = calculate_ryczalt_advance(12, total_revenue, profile.default_ryczalt_rate, social_zus_yearly, ryczalt_health_y).tax_due_ytd

    comparisons = [
        {"name": "Skala (12%/32%)", "burden": skala_tax_y + skala_health_y + social_zus_yearly, "net_left": total_revenue - total_costs - skala_tax_y - skala_health_y - social_zus_yearly},
        {"name": "Liniowy (19%)", "burden": liniowy_tax_y + liniowy_health_y + social_zus_yearly, "net_left": total_revenue - total_costs - liniowy_tax_y - liniowy_health_y - social_zus_yearly},
        {"name": f"Ryczałt ({profile.default_ryczalt_rate * 100:.1f}%)", "burden": ryczalt_tax_y + ryczalt_health_y + social_zus_yearly, "net_left": total_revenue - total_costs - ryczalt_tax_y - ryczalt_health_y - social_zus_yearly},
    ]
    best_form = max(comparisons, key=lambda c: c["net_left"])["name"]

    # KPI bieżącej formy
    health_monthly = monthly_rows[-1]["total_to_pay"] - social_zus_monthly - monthly_rows[-1]["tax_advance"]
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

    ksef_sent_invoices = request.session.get("ksef_issued", []) if profile.ksef_token else []
    ksef_received_invoices = request.session.get("ksef_received", []) if profile.ksef_token else []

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
    }

    return render(request, "ledger/dashboard.html", context)

@login_required
def add_invoice(request):
    if request.method == "POST":
        form = InvoiceForm(request.POST, request.FILES)
        if form.is_valid():
            invoice = form.save(commit=False)
            invoice.owner = request.user
            invoice.save()
            messages.success(request, f"Dodano fakturę {invoice.number}.")
            return redirect("dashboard")
    else:
        form = InvoiceForm()
    return render(request, "ledger/entry_form.html", {"form": form, "title": "Dodaj fakturę przychodową"})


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
        # User clicked "Pobierz dane z CEIDG"
        if "fetch_ceidg" in request.POST:
            raw_nip = request.POST.get("nip", "")
            try:
                data = fetch_company_by_nip(raw_nip)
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
                    f"Pobrano dane z CEIDG dla NIP {data.nip} ({data.company_name}).",
                )
            except CeidgError as exc:
                messages.error(request, str(exc))
            return redirect("edit_profile")

        # Regular profile save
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
    """Porównuje roczny podatek i składki dla Skali, Liniowego i Ryczałtu na bieżących danych."""
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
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

    # 1. Skala podatkowa (szacunek roczny)
    income_after_costs = max(Decimal("0.00"), total_revenue - total_costs - social_zus_yearly)
    skala_health_yearly = calculate_health_insurance_skala(income_after_costs / Decimal("12")) * Decimal("12")
    skala_tax = calculate_skala_advance(
        month=12,
        revenue_ytd=total_revenue,
        costs_ytd=total_costs,
        zus_social_ytd=social_zus_yearly,
        previous_advances_paid=Decimal("0.00"),
    ).tax_due_ytd

    # 2. Podatek liniowy (szacunek roczny)
    liniowy_health_yearly = calculate_health_insurance_liniowy(income_after_costs / Decimal("12")) * Decimal("12")
    liniowy_tax = calculate_liniowy_advance(
        month=12,
        revenue_ytd=total_revenue,
        costs_ytd=total_costs,
        zus_social_ytd=social_zus_yearly,
        health_insurance_paid_ytd=liniowy_health_yearly,
        previous_advances_paid=Decimal("0.00"),
    ).tax_due_ytd

    # 3. Ryczałt (szacunek roczny)
    ryczalt_health_yearly = calculate_health_insurance_ryczalt(total_revenue) * Decimal("12")
    ryczalt_tax = calculate_ryczalt_advance(
        month=12,
        revenue_month=total_revenue,
        ryczalt_rate=profile.default_ryczalt_rate,
        zus_social_month=social_zus_yearly,
        health_insurance_paid_month=ryczalt_health_yearly,
    ).tax_due_ytd

    comparisons = [
        {
            "name": "Skala podatkowa (12% / 32%)",
            "tax": skala_tax,
            "health": skala_health_yearly,
            "zus": social_zus_yearly,
            "total_burden": skala_tax + skala_health_yearly + social_zus_yearly,
            "net_left": total_revenue - total_costs - skala_tax - skala_health_yearly - social_zus_yearly,
        },
        {
            "name": "Podatek liniowy (19%)",
            "tax": liniowy_tax,
            "health": liniowy_health_yearly,
            "zus": social_zus_yearly,
            "total_burden": liniowy_tax + liniowy_health_yearly + social_zus_yearly,
            "net_left": total_revenue - total_costs - liniowy_tax - liniowy_health_yearly - social_zus_yearly,
        },
        {
            "name": f"Ryczałt ({profile.default_ryczalt_rate * 100:.1f}%)",
            "tax": ryczalt_tax,
            "health": ryczalt_health_yearly,
            "zus": social_zus_yearly,
            "total_burden": ryczalt_tax + ryczalt_health_yearly + social_zus_yearly,
            "net_left": total_revenue - total_costs - ryczalt_tax - ryczalt_health_yearly - social_zus_yearly,
        },
    ]

    best = max(comparisons, key=lambda c: c["net_left"])

    return render(
        request,
        "ledger/compare.html",
        {
            "profile": profile,
            "total_revenue": total_revenue,
            "total_costs": total_costs,
            "comparisons": comparisons,
            "best_name": best["name"],
        },
    )


MONTH_NAMES_PL = {
    1: "Styczeń", 2: "Luty", 3: "Marzec", 4: "Kwiecień",
    5: "Maj", 6: "Czerwiec", 7: "Lipiec", 8: "Sierpień",
    9: "Wrzesień", 10: "Październik", 11: "Listopad", 12: "Grudzień",
}


@login_required
def monthly_settlement(request):
    """Generuje tabelę rozliczeń miesiąc po miesiącu (styczeń–grudzień)."""
    profile, _ = TaxProfile.objects.get_or_create(owner=request.user, tax_year=2026)
    invoices = Invoice.objects.filter(owner=request.user, issue_date__year=profile.tax_year)
    expenses = Expense.objects.filter(owner=request.user, issue_date__year=profile.tax_year)

    # Grupowanie przychodów i kosztów KUP per miesiąc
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

        # Składka zdrowotna wg zasad dla danej formy opodatkowania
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

    # Experimental placeholder — replace with real KSeF 2.0 FA(3) send call
    invoice.ksef_reference = f"TE-{profile.nip or 'NIP'}-{invoice.issue_date:%Y%m%d}-{invoice.pk}"
    invoice.ksef_sent_at = timezone.now()
    invoice.save(update_fields=["ksef_reference", "ksef_sent_at"])
    messages.success(request, f"Faktura {invoice.number} oznaczona do wysyłki KSeF ({invoice.ksef_reference}).")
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

    request.session["ksef_issued"] = issued
    request.session["ksef_received"] = received
    return JsonResponse({
        "ok": True,
        "message": f"Zsynchronizowano z KSeF: wystawione: {len(issued)}, otrzymane: {len(received)}.",
        "issued": issued,
        "received": received,
    })
