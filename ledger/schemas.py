from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field


class InvoiceSchema(BaseModel):
    number: str
    issue_date: date
    client_name: str
    net_amount: Decimal = Field(ge=Decimal("0.00"))
    vat_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    gross_amount: Decimal = Field(ge=Decimal("0.00"))
    ryczalt_rate: Optional[Decimal] = None
    attachment_path: Optional[str] = None


class ExpenseSchema(BaseModel):
    issue_date: date
    vendor: str
    description: str = ""
    category: str = "Ogólne"
    net_amount: Decimal = Field(ge=Decimal("0.00"))
    vat_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    gross_amount: Decimal = Field(ge=Decimal("0.00"))
    deductible_ratio: Decimal = Field(
        default=Decimal("1.00"), ge=Decimal("0.00"), le=Decimal("1.00")
    )
    attachment_path: Optional[str] = None


class TaxProfileSchema(BaseModel):
    tax_year: int = 2026
    company_name: str = ""
    nip: str = ""
    tax_form: Literal["skala", "liniowy", "ryczalt"] = "ryczalt"
    zus_regime: Literal["ulga_na_start", "preferencyjny", "duzy_zus"] = "preferencyjny"
    include_sickness_zus: bool = False
    default_ryczalt_rate: Decimal = Decimal("0.1200")


class RozliczamyBackupSchema(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    profile: TaxProfileSchema
    invoices: list[InvoiceSchema] = Field(default_factory=list)
    expenses: list[ExpenseSchema] = Field(default_factory=list)
