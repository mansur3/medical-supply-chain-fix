"""Deterministic insurance rules for LaneSure's synthetic data room.

The values here are the rule engine's encoded reading of the governing wording,
its schedules, approved endorsements and effective-dated circulars.  Nothing in
this module performs arithmetic with a language model or rounds to a convenient
denomination.  Every result carries the rule evidence needed to explain it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable, Mapping, Sequence


SCENARIO_DATE = date(2026, 12, 18)

WORDING_FILES = {
    "v3": "02_Policy_Wording_Private_Car_v3.pdf",
    "v4": "01_Policy_Wording_Private_Car_v4.pdf",
    "v5": "15_Policy_Wording_Private_Car_v5.pdf",
}
ADDON_FILE = "03_Addon_Covers_Wording.pdf"
MANUAL_FILE = "16_Motor_Claims_Manual_2026.pdf"
SOP_FILE = "04_Claims_Desk_SOP.docx"
SURVEYOR_FILE = "05_Surveyor_Guidelines.pdf"
LABOUR_FILE = "26_Labour_Rate_Card_2026.xlsx"
GARAGE_REGISTER_FILE = "07_Network_Garages_as_of_2026-11-01.xlsx"
GRIEVANCE_FILE = "14_Grievance_Redressal_Policy.pdf"
SIU_FILE = "23_SIU_Case_Summaries_Nov2026.pdf"
ADDENDUM_FILE = "20_Rate_Card_Addendum_RC-2027-01.pdf"
PHOTO_CIRCULAR_33 = "Circular_LS-CL-2026-33_scanned.pdf"
PHOTO_CIRCULAR_43 = "Circular_LS-CL-2026-43.pdf"
RELIEF_CIRCULAR_41 = "Circular_LS-CL-2026-41_scanned.pdf"
AUTHORITY_CIRCULAR_44 = "Circular_LS-CL-2026-44_scanned.pdf"
MEMO_NORTH_2 = "Memo_NR-2_2026-14_Delhi_NCR.pdf"

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}

METRO_CITIES = {"mumbai", "delhi", "bengaluru", "chennai", "kolkata", "hyderabad"}
WEST_3 = {"pune", "kolhapur", "satara"}
NORTH_2 = {"delhi", "gurugram", "noida", "ghaziabad"}
ALL_CITIES = [
    "Bengaluru", "Chennai", "Coimbatore", "Delhi", "Goa", "Hyderabad",
    "Kolhapur", "Mumbai", "Mysuru", "Nashik", "Pune", "Satara",
]


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------
def as_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _month_token(token: str) -> int | None:
    return MONTHS.get(token.lower().rstrip("."))


def extract_dates(text: str, default_year: int = 2026) -> list[date]:
    """Extract unambiguous dates from free text, in mention order."""
    found: list[tuple[int, date]] = []
    month_pattern = "|".join(sorted(MONTHS, key=len, reverse=True))
    for match in re.finditer(
        rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_pattern})\.?(?:\s+(\d{{4}}))?\b",
        text,
        re.I,
    ):
        month = _month_token(match.group(2))
        year = int(match.group(3) or default_year)
        if month:
            try:
                found.append((match.start(), date(year, month, int(match.group(1)))))
            except ValueError:
                pass
    for match in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        try:
            found.append((match.start(), date(int(match.group(1)), int(match.group(2)), int(match.group(3)))))
        except ValueError:
            pass
    for match in re.finditer(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", text):
        year = int(match.group(3))
        if year < 100:
            year += 2000
        try:
            found.append((match.start(), date(year, int(match.group(2)), int(match.group(1)))))
        except ValueError:
            pass
    # De-duplicate equal timestamps while preserving order.
    seen: set[tuple[int, date]] = set()
    result: list[date] = []
    for item in sorted(found, key=lambda pair: pair[0]):
        if item not in seen:
            seen.add(item)
            result.append(item[1])
    return result


def completed_months(start: Any, end: Any) -> int:
    """Completed calendar months, counting from start to end."""
    s, e = as_date(start), as_date(end)
    if not s or not e:
        return 0
    months = (e.year - s.year) * 12 + (e.month - s.month)
    if e.day < s.day:
        months -= 1
    return max(months, 0)


def format_indian_date(d: date) -> str:
    return f"{d.day} {['January','February','March','April','May','June','July','August','September','October','November','December'][d.month-1]} {d.year}"


def format_rupees(amount: int | Decimal) -> str:
    """Indian grouping with the rupee sign; never rounds the value."""
    n = int(amount)
    sign = "-" if n < 0 else ""
    digits = str(abs(n))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups) + "," + tail
    return f"{sign}₹{digits}"


# ---------------------------------------------------------------------------
# Wording selection and schedules
# ---------------------------------------------------------------------------
def select_wording(policy_start: Any) -> str | None:
    start = as_date(policy_start)
    if start is None:
        return None
    if start >= date(2026, 12, 15):
        return "v5"
    if start >= date(2026, 10, 1):
        return "v4"
    if start >= date(2025, 4, 1):
        return "v3"
    return None


def policy_addons(policy: Mapping[str, Any]) -> set[str]:
    raw = str(policy.get("addons") or "")
    return {part.strip().upper() for part in re.split(r"[,;/]", raw) if part.strip()}


def normalise_material(material: str) -> str:
    value = (material or "").strip().lower()
    if value in {"rubber", "nylon", "plastic"}:
        return "rubber_plastic"
    if value in {"tyre", "tyres", "tube", "tubes", "battery", "batteries"}:
        return "tyre_battery"
    if value in {"fibreglass", "fiberglass"}:
        return "fibreglass"
    if value == "glass":
        return "glass"
    if value == "metal":
        return "metal"
    if value == "consumable":
        return "consumable"
    return value


def metal_depreciation_rate(age_months: int) -> int:
    if age_months <= 6:
        return 0
    if age_months <= 12:
        return 5
    if age_months <= 24:
        return 10
    if age_months <= 36:
        return 15
    if age_months <= 48:
        return 25
    if age_months <= 60:
        return 35
    if age_months <= 120:
        return 40
    return 50


def depreciation_rate(
    material: str,
    wording: str,
    *,
    vehicle_age_months: int = 0,
    policy_start: Any = None,
) -> int:
    """Schedule A rate, including the approved 2027 rate-card addendum."""
    group = normalise_material(material)
    start = as_date(policy_start)
    if group == "metal":
        return metal_depreciation_rate(vehicle_age_months)
    if group == "glass":
        return 0
    if start and start >= date(2027, 1, 1):
        # Approved 9 Dec 2026; table is printed in the next wording version.
        return {"rubber_plastic": 35, "fibreglass": 25, "tyre_battery": 50}.get(group, 0)
    if group == "rubber_plastic":
        return 50 if wording == "v3" else 40
    if group == "fibreglass":
        return 30
    if group == "tyre_battery":
        return 50
    return 0


def compulsory_deductible(wording: str, engine_cc: int | float | None) -> int:
    cc = int(engine_cc or 0)
    if wording == "v3":
        return 1000 if cc <= 1500 else 2000
    return 1500 if cc <= 1500 else 2500


def _decimal_money(value: Any) -> Decimal:
    return Decimal(str(value))


def _rounded(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------------------
# Payable amount
# ---------------------------------------------------------------------------
@dataclass
class Calculation:
    payable: int
    wording: str
    policy_start: date | None
    is_total_loss: bool
    rejected: bool = False
    repair_estimate: int = 0
    idv: int = 0
    parts_after_depreciation: int = 0
    labour: int = 0
    consumables_paid: int = 0
    consumables_excluded: int = 0
    compulsory_deductible: int = 0
    voluntary_deductible: int = 0
    zero_depreciation_applied: bool = False
    zero_depreciation_rank: int | None = None
    engine_protect_applied: bool = False
    engine_items_excluded: list[str] = field(default_factory=list)
    items: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    @property
    def total_deductible(self) -> int:
        return self.compulsory_deductible + self.voluntary_deductible

    def value(self) -> int | str:
        return "not_found" if self.wording == "unknown" else int(self.payable)


def _same_policy_year(claim_date: date, policy_start: date, policy_end: date | None) -> bool:
    if policy_end is not None:
        return policy_start <= claim_date <= policy_end
    return claim_date >= policy_start


def zero_depreciation_rank(
    claim: Mapping[str, Any],
    policy: Mapping[str, Any],
    policy_claims: Sequence[Mapping[str, Any]],
) -> int | None:
    """Rank of this claim among non-rejected claims in intimation order.

    Add-on N3 counts claims intimated in the policy year whatever their current
    status, but a rejected claim is not counted.
    """
    if str(claim.get("status", "")).lower() == "rejected":
        return None
    start, end = as_date(policy.get("start_date")), as_date(policy.get("end_date"))
    if not start:
        return None
    rows: list[Mapping[str, Any]] = []
    for row in policy_claims:
        if str(row.get("status", "")).lower() == "rejected":
            continue
        d = as_date(row.get("intimation_date"))
        if d and _same_policy_year(d, start, end):
            rows.append(row)
    claim_no = str(claim.get("claim_no", ""))
    if claim_no and all(str(r.get("claim_no", "")) != claim_no for r in rows):
        d = as_date(claim.get("intimation_date"))
        if d and _same_policy_year(d, start, end):
            rows.append(claim)
    rows.sort(key=lambda r: (str(r.get("intimation_date") or ""), str(r.get("claim_no") or "")))
    for index, row in enumerate(rows, 1):
        if str(row.get("claim_no", "")) == claim_no:
            return index
    return None


def calculate_payable(
    claim: Mapping[str, Any],
    policy: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    policy_claims: Sequence[Mapping[str, Any]],
) -> Calculation:
    """Apply clauses C3-C8 and the add-on wording to a claim."""
    start = as_date(policy.get("start_date"))
    wording = select_wording(start)
    if not wording:
        return Calculation(0, "unknown", start, False)

    warnings: list[str] = []
    recorded_version = str(policy.get("wording_version") or "").lower().replace("version", "v")
    if recorded_version and recorded_version != wording:
        warnings.append(
            f"The policy record says {recorded_version}, but its start date selects {wording}; "
            "the start-date rule in clause A2 controls."
        )

    status = str(claim.get("status") or "").lower()
    if status == "rejected":
        return Calculation(
            0, wording, start, False, rejected=True,
            warnings=["The claim is rejected, so no amount is payable on it."] + warnings,
            sources=[f"database: claims (status, rejection_reason)", f"{WORDING_FILES[wording]}, clause C8"],
        )

    addons = policy_addons(policy)
    loss_date = as_date(claim.get("loss_date"))
    registration_date = as_date(policy.get("registration_date"))
    age_months = completed_months(registration_date, loss_date) if loss_date else 0
    cc = policy.get("engine_cc")
    idv = int(policy.get("idv") or 0)
    voluntary = int(policy.get("voluntary_deductible") or 0)
    compulsory = compulsory_deductible(wording, cc)

    # Add-on N4 is an eligibility condition for buying ZD. A record that lists
    # it outside that condition is a conflict to surface, not to hide.
    zd_listed = "ZD" in addons
    car_age_at_start = completed_months(registration_date, start) if start else 0
    zd_age_conflict = bool(zd_listed and start and car_age_at_start > 60)
    if zd_age_conflict:
        warnings.append(
            f"Policy record lists Nil Depreciation (ZD), but the vehicle was {car_age_at_start} completed months old "
            "at policy start. Add-on clause N4 permits it only up to 5 years (60 months) on the policy start date; "
            "flag this eligibility conflict for review. The calculation follows the recorded cover."
        )
    rank = zero_depreciation_rank(claim, policy, policy_claims) if zd_listed else None
    zd_applies = bool(zd_listed and rank is not None and rank <= 2)
    engine_protect = "EP" in addons
    consumables_addon = "CON" in addons
    cause = str(claim.get("cause") or "").lower()

    parts_after = Decimal("0")
    labour_total = Decimal("0")
    consumable_cost = Decimal("0")
    consumable_labour = Decimal("0")
    excluded_engine: list[str] = []
    item_rows: list[dict[str, Any]] = []

    for raw in items:
        item = dict(raw)
        part = str(item.get("part_name") or "")
        material = normalise_material(str(item.get("material") or ""))
        part_cost = _decimal_money(item.get("part_cost") or 0)
        labour_cost = _decimal_money(item.get("labour_cost") or 0)
        action = str(item.get("action") or "replace").lower()

        # Exception E4, unless the Engine Protect add-on is in force. The
        # add-on wording governs; it does not contain the manual's cap.
        if cause == "flood_engine" and not engine_protect and (
            str(item.get("category") or "").lower() == "engine" or part.lower().startswith("engine")
        ):
            excluded_engine.append(part)
            item_rows.append({
                "part": part, "material": material, "part_cost": int(part_cost),
                "labour": int(labour_cost), "rate_pct": None, "depreciation": 0,
                "after_depreciation": 0, "payable": False,
                "reason": "Excluded by exception E4: water damage to the engine without Engine Protect",
            })
            continue

        if material == "consumable":
            consumable_cost += part_cost
            consumable_labour += labour_cost
            item_rows.append({
                "part": part, "material": material, "part_cost": int(part_cost),
                "labour": int(labour_cost), "rate_pct": None, "depreciation": 0,
                "after_depreciation": 0, "payable": consumables_addon,
                "reason": "Consumables add-on" if consumables_addon else "Excluded: no Consumables add-on (clause C4)",
            })
            continue

        if action != "replace":
            # Labour for a repair is payable and is never depreciated.
            labour_total += labour_cost
            if part_cost:
                parts_after += part_cost
            item_rows.append({
                "part": part, "material": material, "part_cost": int(part_cost),
                "labour": int(labour_cost), "rate_pct": 0, "depreciation": 0,
                "after_depreciation": int(part_cost), "payable": True,
                "reason": "Repair rather than replacement",
            })
            continue

        if zd_applies and material != "tyre_battery":
            rate = 0
            reason = f"Nil Depreciation removes Schedule A depreciation (claim {rank} in the policy year)"
        else:
            rate = depreciation_rate(
                str(item.get("material") or ""),
                wording,
                vehicle_age_months=age_months,
                policy_start=start,
            )
            if zd_applies and material == "tyre_battery":
                reason = "Nil Depreciation does not cover tyres, tubes or batteries; Schedule A rate applies"
            else:
                reason = f"{wording} Schedule A rate"

        depreciation = (part_cost * Decimal(rate) / Decimal("100")).quantize(Decimal("0.01"))
        after = part_cost - depreciation
        parts_after += after
        labour_total += labour_cost
        item_rows.append({
            "part": part, "material": material, "part_cost": int(part_cost),
            "labour": int(labour_cost), "rate_pct": rate,
            "depreciation": float(depreciation),
            "after_depreciation": float(after), "payable": True, "reason": reason,
        })

    if consumables_addon:
        # v5 C4A caps at Rs 5,000 per claim; v3/v4 C4A pays in full.
        if wording == "v5":
            consumables_paid_dec = min(consumable_cost, Decimal("5000"))
            consumables_excluded_dec = consumable_cost - consumables_paid_dec
        else:
            consumables_paid_dec = consumable_cost
            consumables_excluded_dec = Decimal("0")
        consumables_paid = _rounded(consumables_paid_dec)
        consumables_excluded = _rounded(consumables_excluded_dec)
        labour_total += consumable_labour
    else:
        consumables_paid = 0
        consumables_excluded = _rounded(consumable_cost + consumable_labour)
        # Consumable labour (if any) falls with the excluded consumable.

    repair_estimate = sum(
        _decimal_money(i.get("part_cost") or 0) + _decimal_money(i.get("labour_cost") or 0)
        for i in items
    )
    is_total_loss = bool(idv > 0 and repair_estimate * 100 > _decimal_money(idv) * 75)

    if is_total_loss:
        payable_dec = max(Decimal("0"), _decimal_money(idv) - compulsory - voluntary)
        payable = _rounded(payable_dec)
    else:
        payable_dec = parts_after + labour_total + Decimal(consumables_paid) - compulsory - voluntary
        payable = max(0, _rounded(payable_dec))

    # Evidence trail. Each source string is a citable file plus locator.
    wording_source = f"{WORDING_FILES[wording]}, "
    if is_total_loss:
        wording_source += "clauses C5–C7 and Schedule B"
        sources = [wording_source]
        if zd_listed:
            sources.append(f"{ADDON_FILE}, clauses N1–N5 (Nil Depreciation; total-loss rule remains in the wording)")
    else:
        wording_source += "clauses C3, C4/C4A, C5–C8, Schedule A and Schedule B"
        sources = [wording_source]
        if zd_listed:
            sources.append(f"{ADDON_FILE}, clauses N1–N5 (Nil Depreciation)")
        if consumables_addon:
            sources.append(f"{ADDON_FILE}, clauses K1–K2 (Consumables)")
        if engine_protect and cause == "flood_engine":
            sources.append(f"{ADDON_FILE}, clauses P1–P2 (Engine Protect)")
    sources.append("database: claims, policies, claim_items")

    return Calculation(
        payable=payable,
        wording=wording,
        policy_start=start,
        is_total_loss=is_total_loss,
        repair_estimate=int(repair_estimate),
        idv=idv,
        parts_after_depreciation=_rounded(parts_after),
        labour=_rounded(labour_total),
        consumables_paid=consumables_paid,
        consumables_excluded=consumables_excluded,
        compulsory_deductible=compulsory,
        voluntary_deductible=voluntary,
        zero_depreciation_applied=zd_applies,
        zero_depreciation_rank=rank,
        engine_protect_applied=bool(engine_protect and cause == "flood_engine"),
        engine_items_excluded=excluded_engine,
        items=item_rows,
        warnings=warnings,
        sources=sources,
    )


def explain_calculation(claim: Mapping[str, Any], calc: Calculation) -> str:
    """Plain-language explanation built only from a Calculation."""
    claim_no = claim.get("claim_no", "the claim")
    if calc.wording == "unknown":
        return f"I can't compute {claim_no}: the policy start date does not select a wording version in LaneSure's data."
    if calc.rejected:
        return f"Claim {claim_no} is rejected, so no amount is payable on it."
    version_label = f"wording version {calc.wording[1:]}"
    if calc.is_total_loss:
        text = (
            f"Claim {claim_no} is a constructive total loss under {version_label}: the estimated repair cost of "
            f"{format_rupees(calc.repair_estimate)} exceeds 75% of the IDV of {format_rupees(calc.idv)}. "
            f"LaneSure pays the IDV less the compulsory deductible of {format_rupees(calc.compulsory_deductible)} "
            f"and voluntary deductible of {format_rupees(calc.voluntary_deductible)}: "
            f"{format_rupees(calc.payable)}. The salvage passes to LaneSure (clause C7)."
        )
    else:
        bits: list[str] = []
        if calc.zero_depreciation_applied:
            bits.append(
                f"Nil Depreciation applies because this is non-rejected claim {calc.zero_depreciation_rank} intimated "
                "in the policy year (the first two are covered; tyres, tubes and batteries remain at 50%)."
            )
        elif calc.zero_depreciation_rank is not None and calc.zero_depreciation_rank > 2:
            bits.append(
                f"Nil Depreciation does not apply: this is claim {calc.zero_depreciation_rank} intimated in the policy "
                "year, and the add-on covers only the first two (clause N3)."
            )
        if calc.engine_protect_applied:
            bits.append("Engine Protect is in force, so the water-damaged engine items are covered under clauses P1–P2.")
        if calc.engine_items_excluded:
            bits.append("Engine items excluded by exception E4: " + ", ".join(calc.engine_items_excluded) + ".")
        text = (
            f"Under {version_label}, the assessed payable amount on claim {claim_no} is "
            f"{format_rupees(calc.payable)}. Parts after depreciation: {format_rupees(calc.parts_after_depreciation)}; "
            f"labour: {format_rupees(calc.labour)}; consumables paid: {format_rupees(calc.consumables_paid)}. "
            f"Less compulsory deductible {format_rupees(calc.compulsory_deductible)} and voluntary deductible "
            f"{format_rupees(calc.voluntary_deductible)}."
        )
        if calc.consumables_excluded and not any(
            "no Consumables add-on" in str(i.get("reason", "")) for i in calc.items
        ):
            text += f" Consumables above the payable limit are excluded: {format_rupees(calc.consumables_excluded)}."
        if any("no Consumables add-on" in str(i.get("reason", "")) for i in calc.items):
            text += " The consumables items are excluded because the policy has no Consumables add-on (clause C4)."
        if bits:
            text += " " + " ".join(bits)
        if calc.is_total_loss is False and calc.idv:
            text += (
                f" The estimate of {format_rupees(calc.repair_estimate)} does not exceed 75% of the IDV "
                f"({format_rupees(calc.idv)}), so this is not a constructive total loss."
            )
    if calc.warnings:
        text += " Note: " + " ".join(calc.warnings)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# Approval authority
# ---------------------------------------------------------------------------
def approval_authority(
    claim: Mapping[str, Any],
    *,
    payable: int | None,
    total_loss: bool,
    approval_date: Any = None,
) -> dict[str, Any]:
    """Return the approver role and the rule instrument that sets the limit."""
    if payable is None:
        return {"role": None, "source": None, "reason": "No payable amount could be computed.", "limits": {}}
    when = as_date(approval_date) or SCENARIO_DATE
    cause = str(claim.get("cause") or "").lower()
    city = str(claim.get("loss_city") or "").strip().title()
    intimation = as_date(claim.get("intimation_date"))
    source = f"{SOP_FILE}, section 5"
    limits = {"Claims Executive": 150000, "Claims Manager": 500000, "Head of Claims": None}
    instrument = "base SOP section 5"

    if total_loss:
        return {
            "role": "Head of Claims", "source": f"{MANUAL_FILE}, section 8.3; {SOP_FILE}, section 5",
            "reason": "Every constructive total loss goes to the Head of Claims.", "limits": limits,
        }

    # Scanned circular LS/CL/2026/44 (the image, not the noisy hidden OCR
    # layer) lowers the executive limit for qualifying West-3 flood claims.
    if (
        cause in {"flood_body", "flood_engine"}
        and intimation
        and date(2026, 12, 1) <= intimation < date(2027, 1, 31)
        and when >= date(2026, 12, 11)
        and city.lower() in WEST_3
    ):
        limits = {"Claims Executive": 100000, "Claims Manager": 500000, "Head of Claims": None}
        source = f"{AUTHORITY_CIRCULAR_44}, paragraphs 1–3"
        instrument = "Circular LS/CL/2026/44"
    elif (
        cause in {"flood_body", "flood_engine"}
        and intimation
        and intimation >= date(2026, 12, 1)
        and when >= date(2026, 12, 3)
        and city.lower() in NORTH_2
    ):
        # The regional memo is expressly confined to Region North-2 desks.
        # It is not a circular and is not applied outside its region.
        limits = {"Claims Executive": 200000, "Claims Manager": 500000, "Head of Claims": None}
        source = f"{MEMO_NORTH_2}, paragraphs 1–3"
        instrument = "Region North-2 memo NR-2/2026/14"

    exec_limit = limits["Claims Executive"]
    manager_limit = limits["Claims Manager"]
    if exec_limit is not None and payable <= exec_limit:
        role = "Claims Executive"
    elif manager_limit is not None and payable <= manager_limit:
        role = "Claims Manager"
    else:
        role = "Head of Claims"
    return {
        "role": role,
        "source": source,
        "reason": f"{instrument}: payable {format_rupees(payable)} falls in the {role} band.",
        "limits": limits,
        "instrument": instrument,
    }


# ---------------------------------------------------------------------------
# Towing
# ---------------------------------------------------------------------------
def is_metro_city(city: str | None) -> bool:
    return (city or "").strip().lower() in METRO_CITIES


def towing_limit(city: str | None, loss_date: Any = None) -> dict[str, Any]:
    """Manual 7.3 as amended by approved/withdrawn endorsements in Annexure C."""
    when = as_date(loss_date) or SCENARIO_DATE
    if is_metro_city(city):
        return {
            "amount": 3000, "city": city, "metro": True, "date": when,
            "source": f"{MANUAL_FILE}, definition 1.14, section 7.3 and Annexure C (E-09 proposed, not approved)",
            "reason": (
                f"{city} is a Metro City under definition 1.14. Section 7.3 sets the towing limit at ₹3,000 per claim. "
                "Endorsement E-09's proposed ₹4,000 has no effect because it is only proposed."
            ),
        }
    # E-05 was approved from 1 July 2026 but withdrawn on 20 July 2026; E-07
    # approved from 1 November 2026 raises the non-metro limit to Rs 2,500.
    if date(2026, 7, 1) <= when < date(2026, 7, 20):
        amount, note = 2000, "Endorsement E-05 was in force from 1 July 2026 until its withdrawal on 20 July 2026."
    elif when >= date(2026, 11, 1):
        amount, note = 2500, "Approved endorsement E-07, effective 1 November 2026, raises the non-metro limit to ₹2,500."
    else:
        amount, note = 1500, "No approved amendment raising the non-metro limit is in force on that date."
    return {
        "amount": amount, "city": city, "metro": False, "date": when,
        "source": f"{MANUAL_FILE}, definition 1.14, section 7.3 and Annexure C (endorsement E-07)",
        "reason": f"{city or 'That place'} is not one of the six Metro Cities in definition 1.14. {note}",
    }


# ---------------------------------------------------------------------------
# Photo assessment limit
# ---------------------------------------------------------------------------
def photo_assessment_limit(as_of: Any = None, cause: str | None = None) -> dict[str, Any]:
    """The photo-assessment threshold for a survey assigned on ``as_of``."""
    when = as_date(as_of) or SCENARIO_DATE
    is_flood = (cause or "").lower().startswith("flood")
    if not is_flood and date(2026, 9, 15) <= when < date(2026, 10, 20):
        return {
            "amount": 75000, "date": when, "cause": cause or "collision",
            "source": f"{PHOTO_CIRCULAR_33}, paragraph 1; {PHOTO_CIRCULAR_43}, paragraph 1",
            "reason": (
                "From 15 September 2026 Circular LS/CL/2026/33 raised the collision photo-assessment limit to "
                "₹75,000. It was withdrawn from 20 October 2026 by Circular LS/CL/2026/36."
            ),
        }
    if not is_flood and when >= date(2026, 12, 14):
        return {
            "amount": 60000, "date": when, "cause": cause or "collision",
            "source": f"{PHOTO_CIRCULAR_43}, paragraphs 1–3",
            "reason": (
                "With effect from 14 December 2026, Circular LS/CL/2026/43 allows a collision claim to be assessed "
                "on photographs when the garage estimate is up to ₹60,000. It replaces the SOP section 4 limit. "
                "Manual sections 4.6 (high-use referral) and 4.7 (night-time physical survey) still override it."
            ),
        }
    if is_flood:
        source = f"{SOP_FILE}, section 4; {MANUAL_FILE}, section 4.2; {PHOTO_CIRCULAR_43}, paragraph 2"
        reason = (
            "For flood claims the base photo-assessment limit is ₹50,000 (SOP section 4 / clause F3 of the wording). "
            "Circular LS/CL/2026/43 does not apply to flood claims. A qualifying relief loss in Region West-3 under "
            "Circular LS/CL/2026/41 may be settled on photographs where the assessed payable amount is up to ₹50,000, "
            "subject to the manual's referral and physical-survey rules."
        )
    else:
        source = f"{SOP_FILE}, section 4; {PHOTO_CIRCULAR_43}, paragraphs 1–2"
        reason = (
            "The general limit is ₹50,000: a physical survey is needed when the estimate exceeds that amount. "
            "The ₹75,000 increase in Circular 33 was withdrawn from 20 October 2026, and Circular 43's ₹60,000 "
            "collision limit starts only on 14 December 2026."
        )
    return {"amount": 50000, "date": when, "cause": cause or "collision", "source": source, "reason": reason}


# ---------------------------------------------------------------------------
# Relief circular / intimation timeliness
# ---------------------------------------------------------------------------
def relief_circular_for(claim: Mapping[str, Any]) -> dict[str, Any] | None:
    loss = as_date(claim.get("loss_date"))
    city = str(claim.get("loss_city") or "").strip().title()
    cause = str(claim.get("cause") or "").lower()
    if not loss or city.lower() not in WEST_3:
        return None
    if date(2026, 11, 20) <= loss <= date(2026, 11, 30) and cause.startswith("flood"):
        return {
            "allowed_days": 30,
            "source": f"{RELIEF_CIRCULAR_41}, paragraphs 1–2",
            "reason": (
                "The loss was caused by heavy rainfall between 20 and 30 November 2026 in Pune, Kolhapur or Satara. "
                "Circular LS/CL/2026/41 allows a claim intimated within 30 days of the loss to be treated as on time, "
                "whatever the governing wording's intimation limit says."
            ),
        }
    return None


def intimation_limit_days(claim: Mapping[str, Any], policy: Mapping[str, Any]) -> dict[str, Any] | None:
    wording = select_wording(policy.get("start_date"))
    if not wording:
        return None
    base_days = 7 if wording == "v3" else 2
    base_source = f"{WORDING_FILES[wording]}, clause F1"
    base_text = (
        f"Under wording {wording}, clause F1 requires intimation within {'7 days' if wording == 'v3' else '48 hours'} of the loss."
    )
    relief = relief_circular_for(claim)
    if relief:
        return {
            "allowed_days": relief["allowed_days"], "base_days": base_days,
            "source": relief["source"], "sources": [relief["source"], base_source],
            "reason": relief["reason"], "relief": True, "wording": wording,
        }
    return {
        "allowed_days": base_days, "base_days": base_days,
        "source": base_source, "sources": [base_source], "reason": base_text,
        "relief": False, "wording": wording,
    }


def intimation_timeliness(claim: Mapping[str, Any], policy: Mapping[str, Any]) -> dict[str, Any] | None:
    rule = intimation_limit_days(claim, policy)
    loss, intimation = as_date(claim.get("loss_date")), as_date(claim.get("intimation_date"))
    if not rule or not loss or not intimation:
        return None
    elapsed_days = (intimation - loss).days
    on_time = elapsed_days <= rule["allowed_days"]
    return {**rule, "elapsed_days": elapsed_days, "on_time": on_time}


# ---------------------------------------------------------------------------
# Grievances
# ---------------------------------------------------------------------------
def add_calendar_days(start: Any, days: int) -> date | None:
    d = as_date(start)
    return d + timedelta(days=days) if d else None


def add_working_days(start: Any, days: int) -> date | None:
    """Monday-Saturday working days per Manual definition 1.29.

    The dataset declares no public holidays for the relevant desk, so none are
    assumed.  The caller should apply any declared holiday that changes this.
    """
    d = as_date(start)
    if not d:
        return None
    count = 0
    while count < days:
        d += timedelta(days=1)
        if d.weekday() != 6:  # Sunday is the only weekly non-working day
            count += 1
    return d


def grievance_deadlines(complaint_date: Any) -> dict[str, date] | None:
    d = as_date(complaint_date)
    if not d:
        return None
    return {
        "acknowledgement_due": add_working_days(d, 2),
        "resolution_due": add_calendar_days(d, 14),
        "escalation_response_due_days": 10,
    }


# ---------------------------------------------------------------------------
# Network garages: base register + bulletin events (including corrections)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class GarageEvent:
    effective: date
    garage_id: str
    cashless: bool
    source: str
    note: str


GARAGE_EVENTS = [
    GarageEvent(date(2026, 3, 6), "G-185", False, "bulletin_2026-03-09.md, bullet 1", "suspended pending an audit"),
    GarageEvent(date(2026, 4, 20), "G-220", False, "bulletin_2026-04-20.md, bullet 1", "suspended"),
    GarageEvent(date(2026, 5, 15), "G-185", True, "bulletin_2026-05-18.md, bullet 1", "back in the cashless network after its audit"),
    # The first report said 8 June; the next week's bulletin corrects it.
    GarageEvent(date(2026, 6, 15), "G-220", True, "bulletin_2026-06-22.md, bullet 1 (correction)", "returned to the cashless network from 15 June 2026, not 8 June 2026"),
    GarageEvent(date(2026, 7, 31), "G-185", False, "bulletin_2026-08-03.md, bullet 1", "suspended from the cashless network again"),
    GarageEvent(date(2026, 8, 3), "G-145", False, "bulletin_2026-08-03.md, bullet 2", "suspended from the cashless network"),
    GarageEvent(date(2026, 9, 28), "G-145", True, "bulletin_2026-09-28.md, bullet 1", "back in the cashless network"),
    GarageEvent(date(2026, 10, 9), "G-185", True, "bulletin_2026-10-12.md, bullet 1", "back in the cashless network"),
    GarageEvent(date(2026, 11, 12), "G-114", False, "bulletin_2026-11-16.md, bullet 1", "suspended from the cashless network pending an audit"),
    GarageEvent(date(2026, 12, 2), "G-131", True, "bulletin_2026-12-07.md, bullet 2", "joined the cashless network"),
    GarageEvent(date(2026, 12, 9), "G-108", False, "bulletin_2026-12-07.md, bullet 3", "suspended from the cashless network"),
]


def garage_status(
    garage_id: str,
    as_of: Any,
    register_snapshot: Mapping[str, Mapping[str, Any]],
    snapshot_date: date = date(2026, 11, 1),
    events: Sequence[GarageEvent] | None = None,
) -> dict[str, Any] | None:
    """Replay dated bulletin events against the dated network-register snapshot."""
    gid = garage_id.upper()
    when = as_date(as_of) or SCENARIO_DATE
    source_events = GARAGE_EVENTS if events is None else events
    events = sorted((e for e in source_events if e.garage_id == gid), key=lambda e: e.effective)
    snapshot = register_snapshot.get(gid)
    if not snapshot and not events:
        return None
    base_cashless = bool(snapshot and str(snapshot.get("cashless", "")).strip().lower() == "yes")
    base_source = f"{GARAGE_REGISTER_FILE}, sheet Network, row for {gid}"

    applied: list[tuple[GarageEvent, bool]] = []
    effective: date | None = None
    note = ""
    if when >= snapshot_date:
        state = base_cashless
        for ev in events:
            if snapshot_date < ev.effective <= when:
                state = ev.cashless
                applied.append((ev, True))
        source = applied[-1][0].source if applied else base_source
        determining = applied[-1][0].note if applied else f"network register as of {snapshot_date.isoformat()}"
        if applied:
            effective = applied[-1][0].effective
            note = applied[-1][0].note
    else:
        # The register is a snapshot at 1 Nov. Walk events after the asked
        # date backwards to recover the earlier state, then find the most
        # recent forward event that decided it, for the citation.
        state = base_cashless
        for ev in reversed(events):
            if when < ev.effective <= snapshot_date:
                state = not ev.cashless
        past = [ev for ev in events if ev.effective <= when]
        if past:
            source = past[-1].source
            determining = past[-1].note
            effective = past[-1].effective
            note = past[-1].note
        else:
            source = base_source
            determining = "the network register (network_since) and no earlier bulletin event"
            since = str(snapshot.get("network_since", "")) if snapshot else ""
            if since and re.match(r"^\d{4}-\d{2}$", since) and when.strftime("%Y-%m") < since:
                state = False
    return {
        "garage_id": gid, "cashless": bool(state), "as_of": when, "source": source,
        "note": determining, "garage_name": snapshot.get("garage_name") if snapshot else None,
        "city": snapshot.get("city") if snapshot else None,
        "effective": effective, "event_note": note,
    }


# ---------------------------------------------------------------------------
# Labour rate cards: evaluate the simple approved formulas from the workbook
# ---------------------------------------------------------------------------
def labour_rate(
    operation: str,
    city_tier: int | None,
    *,
    base_rate: int | None = None,
    multipliers: Mapping[int, float] | None = None,
    year: int = 2026,
) -> dict[str, Any] | None:
    if base_rate is None or city_tier is None:
        return None
    mult = (multipliers or {1: 1.25, 2: 1.0, 3: 0.85}).get(int(city_tier))
    if mult is None:
        return None
    amount = int(Decimal(str(base_rate)) * Decimal(str(mult)) + Decimal("0.5"))
    return {
        "amount": amount, "operation": operation, "base_rate": base_rate,
        "city_tier": int(city_tier), "multiplier": mult,
        "source": f"{LABOUR_FILE}, sheet Rates_{year} ({operation}) and hidden sheet Multipliers (Tier {int(city_tier)})",
        "reason": (
            f"The Rates_{year} sheet gives {operation} a base rate of {format_rupees(base_rate)} per panel. "
            f"The hidden Multipliers sheet gives Tier {int(city_tier)} a factor of {mult:g}. "
            f"{format_rupees(base_rate)} × {mult:g} = {format_rupees(amount)}, rounded to the nearest rupee."
        ),
    }


__all__ = [
    "SCENARIO_DATE", "Calculation", "calculate_payable", "explain_calculation",
    "approval_authority", "select_wording", "depreciation_rate", "metal_depreciation_rate",
    "towing_limit", "photo_assessment_limit", "garage_status", "GARAGE_EVENTS",
    "intimation_timeliness", "grievance_deadlines", "labour_rate", "extract_dates", "as_date",
    "format_rupees", "format_indian_date", "zero_depreciation_rank", "WORDING_FILES",
]
