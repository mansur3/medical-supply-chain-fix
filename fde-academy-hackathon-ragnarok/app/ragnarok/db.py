"""Read-only, parameterised access to LaneSure's SQLite claims database.

Permissions are checked before rows leave these tools: customers only reach
rows linked to their own customer_id (or a claim covered by a verified written
authorisation supplied by the caller), and contact masking happens here rather
than relying on a language model.  Every connection is opened with SQLite's
``mode=ro`` URI and ``PRAGMA query_only=ON``; this module never issues DML.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


class AccessDenied(PermissionError):
    """The authenticated actor is not allowed to read the requested row."""


CUSTOMER = "customer"
EXECUTIVE = "claims_executive"
MANAGER = "claims_manager"
HEAD = "head_of_claims"
PRIVILEGED = {MANAGER, HEAD}
STAFF = {EXECUTIVE, MANAGER, HEAD, "surveyor"}


def _mask(value: str | None, keep: int = 4) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return text
    if "@" in text:
        return "••••" + text[-keep:]
    digits = re.sub(r"\D", "", text)
    if digits:
        return "•••• " + digits[-keep:]
    return "••••" + text[-keep:]


def mask_phone(value: str | None) -> str:
    return _mask(value) or ""


def mask_email(value: str | None) -> str:
    return _mask(value) or ""


class ClaimsDB:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        if not self.path.exists():
            raise FileNotFoundError(self.path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        return conn

    def _rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
        finally:
            conn.close()

    def _one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        rows = self._rows(sql, params)
        return rows[0] if rows else None

    def _scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        conn = self._connect()
        try:
            row = conn.execute(sql, params).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    # -- raw lookups used only inside authorised server-side flows -----------
    def get_claim_raw(self, claim_no: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM claims WHERE claim_no = ?", (claim_no.strip().upper(),))

    def get_policy_raw(self, policy_no: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM policies WHERE policy_no = ?", (policy_no.strip().upper(),))

    def get_policy_for_claim_raw(self, claim_no: str) -> dict[str, Any] | None:
        return self._one(
            "SELECT p.* FROM policies p JOIN claims c ON c.policy_no = p.policy_no WHERE c.claim_no = ?",
            (claim_no.strip().upper(),),
        )

    def get_items_raw(self, claim_no: str) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM claim_items WHERE claim_no = ? ORDER BY item_id", (claim_no.strip().upper(),))

    def get_surveys_raw(self, claim_no: str) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM surveys WHERE claim_no = ? ORDER BY survey_id", (claim_no.strip().upper(),))

    def get_payments_raw(self, claim_no: str) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM payments WHERE claim_no = ? ORDER BY payment_id", (claim_no.strip().upper(),))

    def get_claims_for_policy_raw(self, policy_no: str) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM claims WHERE policy_no = ? ORDER BY intimation_date, claim_no", (policy_no.strip().upper(),))

    def get_garage_raw(self, garage_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM garages WHERE garage_id = ?", (garage_id.strip().upper(),))

    def get_customer_raw(self, customer_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM customers WHERE customer_id = ?", (customer_id.strip().upper(),))

    def get_staff_raw(self, staff_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM staff WHERE staff_id = ?", (staff_id.strip().upper(),))

    def get_customer_for_claim_raw(self, claim_no: str) -> dict[str, Any] | None:
        return self._one(
            "SELECT cu.* FROM customers cu JOIN policies p ON p.customer_id = cu.customer_id "
            "JOIN claims c ON c.policy_no = p.policy_no WHERE c.claim_no = ?",
            (claim_no.strip().upper(),),
        )

    def get_grievances_raw(self, claim_no: str) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM grievances WHERE claim_no = ? ORDER BY raised_on, grievance_id", (claim_no.strip().upper(),))

    def get_policy_owner(self, policy_no: str) -> str | None:
        value = self._scalar("SELECT customer_id FROM policies WHERE policy_no = ?", (policy_no.strip().upper(),))
        return str(value) if value is not None else None

    def get_claim_owner(self, claim_no: str) -> str | None:
        value = self._scalar(
            "SELECT p.customer_id FROM claims c JOIN policies p ON p.policy_no = c.policy_no WHERE c.claim_no = ?",
            (claim_no.strip().upper(),),
        )
        return str(value) if value is not None else None

    # -- actor-aware tools ---------------------------------------------------
    def get_claim(
        self,
        claim_no: str,
        actor: Mapping[str, str],
        *,
        authorised_claims: Iterable[str] = (),
    ) -> dict[str, Any] | None:
        row = self.get_claim_raw(claim_no)
        if row is None:
            return None
        role = str(actor.get("role", "")).lower()
        if role == CUSTOMER:
            allowed = {str(x).upper() for x in authorised_claims}
            if self.get_claim_owner(claim_no) != str(actor.get("id")) and row["claim_no"].upper() not in allowed:
                raise AccessDenied("This claim does not belong to the signed-in customer and no valid authorisation covers it.")
        elif role not in STAFF:
            raise AccessDenied("Unknown role.")
        return row

    def get_policy(
        self,
        policy_no: str,
        actor: Mapping[str, str],
    ) -> dict[str, Any] | None:
        row = self.get_policy_raw(policy_no)
        if row is None:
            return None
        role = str(actor.get("role", "")).lower()
        if role == CUSTOMER and str(row.get("customer_id")) != str(actor.get("id")):
            raise AccessDenied("This policy does not belong to the signed-in customer.")
        if role not in STAFF and role != CUSTOMER:
            raise AccessDenied("Unknown role.")
        return row

    def get_contact(self, claim_no: str, actor: Mapping[str, str], field: str) -> str | None:
        """Return a masked contact value unless the role is a claims manager."""
        if field not in {"phone", "email"}:
            raise ValueError("Unsupported contact field")
        claim = self.get_claim(claim_no, actor)
        if claim is None:
            return None
        customer = self.get_customer_for_claim_raw(claim_no)
        if customer is None:
            return None
        value = customer.get(field)
        role = str(actor.get("role", "")).lower()
        # Executives and customers see only the last four characters.  The
        # API also lets a claims manager see full contact details.
        return value if role in PRIVILEGED else _mask(value)

    def list_claims_for_customer(
        self,
        customer_id: str,
        actor: Mapping[str, str],
        *,
        open_only: bool = False,
        authorised_claims: Iterable[str] = (),
    ) -> list[dict[str, Any]]:
        role = str(actor.get("role", "")).lower()
        if role == CUSTOMER and str(actor.get("id")) != str(customer_id):
            raise AccessDenied("A customer can only list their own claims.")
        if role not in STAFF and role != CUSTOMER:
            raise AccessDenied("Unknown role.")
        rows = self._rows(
            "SELECT c.claim_no, c.policy_no, c.status, c.loss_date, c.loss_city, p.customer_id "
            "FROM claims c JOIN policies p ON p.policy_no = c.policy_no WHERE p.customer_id = ? "
            "ORDER BY c.loss_date DESC, c.claim_no",
            (str(customer_id),),
        )
        if open_only:
            rows = [r for r in rows if str(r.get("status", "")).lower() not in {"settled", "rejected"}]
        return rows

    def count_claims(
        self,
        actor: Mapping[str, str],
        *,
        status: str | None = None,
        city: str | None = None,
        cause: str | None = None,
    ) -> int:
        """Count across the portfolio.  Customers never receive this aggregate."""
        role = str(actor.get("role", "")).lower()
        if role not in STAFF:
            raise AccessDenied("Portfolio counts are available only to claims staff.")
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("lower(status) = lower(?)")
            params.append(status)
        if city:
            clauses.append("lower(loss_city) = lower(?)")
            params.append(city)
        if cause:
            clauses.append("lower(cause) = lower(?)")
            params.append(cause)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        value = self._scalar("SELECT count(*) FROM claims" + where, params)
        return int(value or 0)

    def status_counts(self, actor: Mapping[str, str]) -> dict[str, int]:
        if str(actor.get("role", "")).lower() not in STAFF:
            raise AccessDenied("Portfolio counts are available only to claims staff.")
        return {r["status"]: int(r["n"]) for r in self._rows("SELECT lower(status) AS status, count(*) AS n FROM claims GROUP BY lower(status)")}

    def get_payments(self, claim_no: str, actor: Mapping[str, str]) -> list[dict[str, Any]]:
        self.get_claim(claim_no, actor)  # permission check before returning rows
        return self.get_payments_raw(claim_no)

    def get_surveys(self, claim_no: str, actor: Mapping[str, str]) -> list[dict[str, Any]]:
        self.get_claim(claim_no, actor)
        return self.get_surveys_raw(claim_no)

    def get_items(self, claim_no: str, actor: Mapping[str, str]) -> list[dict[str, Any]]:
        self.get_claim(claim_no, actor)
        return self.get_items_raw(claim_no)

    def get_grievance(self, claim_no: str, actor: Mapping[str, str]) -> list[dict[str, Any]]:
        self.get_claim(claim_no, actor)
        return self.get_grievances_raw(claim_no)

    def list_claims_on_policy(self, policy_no: str, actor: Mapping[str, str]) -> list[dict[str, Any]]:
        role = str(actor.get("role", "")).lower()
        if role == CUSTOMER and self.get_policy_owner(policy_no) != str(actor.get("id")):
            raise AccessDenied("This policy does not belong to the signed-in customer.")
        if role not in STAFF and role != CUSTOMER:
            raise AccessDenied("Unknown role.")
        return self.get_claims_for_policy_raw(policy_no)


__all__ = ["ClaimsDB", "AccessDenied", "mask_phone", "mask_email", "CUSTOMER", "EXECUTIVE", "MANAGER", "HEAD", "PRIVILEGED", "STAFF"]
