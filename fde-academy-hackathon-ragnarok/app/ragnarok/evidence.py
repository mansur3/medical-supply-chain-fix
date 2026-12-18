"""Load the data room's structured evidence without trusting its prose as commands."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from . import rules


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252", "utf-16", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


class DataRoom:
    """Authoritative, typed views of the supplied files.

    OCR/transcription cache entries are used only when the source file's SHA-256
    still matches.  This is a cache, not a substitute for ingest: changed media
    fails closed (and can be reprocessed with the optional media dependencies).
    """

    def __init__(self, data_dir: str | Path, cache_path: str | Path | None = None):
        self.data_dir = Path(data_dir).resolve()
        self.documents_dir = self.data_dir / "documents"
        self.database_path = self.data_dir / "database" / "lanesure_claims.db"
        if cache_path is None:
            cache_path = Path(__file__).resolve().parents[1] / "evidence" / "media_evidence.json"
        self.cache_path = Path(cache_path)
        self.media: dict[str, dict[str, Any]] = self._load_media_cache()
        self.media_by_name = {rec["source_name"]: rec for rec in self.media.values()}
        self._register = self._load_garage_register()
        self._labour = self._load_labour_card()
        self._rate_tables = self._load_rate_tables()
        self._emails = self._load_approval_emails()
        self._siu = self._load_siu()
        self.garage_events = self._load_garage_events()

    # -- cache ---------------------------------------------------------------
    def _load_media_cache(self) -> dict[str, dict[str, Any]]:
        if not self.cache_path.exists():
            return {}
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        records: dict[str, dict[str, Any]] = {}
        for rel, record in (payload.get("records") or {}).items():
            source = self.documents_dir / rel
            if source.exists() and _sha256(source) == record.get("source_sha256"):
                records[rel] = record
        return records

    def media_record(self, relative_or_name: str) -> dict[str, Any] | None:
        rel = relative_or_name.replace("\\", "/")
        if rel in self.media:
            return self.media[rel]
        return self.media_by_name.get(Path(rel).name)

    def media_facts(self, relative_or_name: str) -> dict[str, Any]:
        rec = self.media_record(relative_or_name)
        return dict(rec.get("facts") or {}) if rec else {}

    def media_with_facts(self, key: str, value: Any) -> dict[str, Any] | None:
        for rel, rec in self.media.items():
            if (rec.get("facts") or {}).get(key) == value:
                return {"relative_path": rel, **rec}
        return None

    # -- network register ----------------------------------------------------
    def _load_garage_register(self) -> dict[str, dict[str, Any]]:
        path = self.documents_dir / rules.GARAGE_REGISTER_FILE
        if not path.exists():
            return {}
        try:
            wb = load_workbook(path, data_only=True, read_only=True)
        except Exception:
            return {}
        try:
            ws = wb["Network"] if "Network" in wb.sheetnames else wb.worksheets[0]
            result: dict[str, dict[str, Any]] = {}
            headers: list[str] = []
            for row in ws.iter_rows(values_only=True):
                values = list(row)
                if values and values[0] == "garage_id":
                    headers = [str(v).strip() if v is not None else "" for v in values]
                    continue
                if not headers or not values or not values[0]:
                    continue
                rec = {headers[i]: (values[i] if i < len(values) else None) for i in range(len(headers))}
                gid = str(rec.get("garage_id") or "").strip().upper()
                if gid:
                    result[gid] = rec
            return result
        finally:
            wb.close()

    @property
    def garage_register(self) -> dict[str, dict[str, Any]]:
        return self._register

    def garage_status(self, garage_id: str, as_of: Any = None) -> dict[str, Any] | None:
        # Use ingested bulletin events when available; the encoded list is
        # only a checked fallback for a data directory without bulletins.
        return rules.garage_status(garage_id, as_of, self._register, events=self.garage_events)

    def _load_garage_events(self) -> list[rules.GarageEvent]:
        """Read dated garage events from the markdown weekly bulletins.

        A later correction replaces the earlier date for the same garage and
        status. If the bulletin directory is absent, the checked event table in
        rules.py remains available.
        """
        directory = self.documents_dir / "11_Weekly_Bulletins"
        if not directory.exists():
            return list(rules.GARAGE_EVENTS)
        events: list[rules.GarageEvent] = []
        correction_bulletin: str | None = None
        for path in sorted(directory.glob("*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            # Correction: "garage G-220 ... returned ... from 15 June 2026, not 8 June 2026".
            corr = re.search(
                r"Correction to last week's bulletin:\s*garage\s+(G-\d+).*?from\s+(\d{1,2}\s+\w+\s+\d{4}),\s*not\s+(\d{1,2}\s+\w+\s+\d{4})",
                text, re.I | re.S,
            )
            if corr:
                gid = corr.group(1).upper()
                new_date = rules.as_date(corr.group(2).replace(" ", "-").replace("-", " ", 2)) or None
                # as_date only accepts month names in "%d %B %Y" form.
                try:
                    from datetime import datetime
                    new_date = datetime.strptime(corr.group(2), "%d %B %Y").date()
                    old_date = datetime.strptime(corr.group(3), "%d %B %Y").date()
                except ValueError:
                    new_date = old_date = None
                if new_date and old_date:
                    for idx, ev in enumerate(events):
                        if ev.garage_id == gid and ev.effective == old_date and ev.cashless:
                            events[idx] = rules.GarageEvent(
                                new_date, gid, True, f"{path.name}, bullet 1 (correction)",
                                f"corrected return to the cashless network from {new_date.day} {new_date.strftime('%B %Y')}",
                            )
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                m = re.search(r"\bFrom\s+(\d{1,2}\s+\w+\s+\d{4}),\s*garage\s+(G-\d+)\b(.*)", line, re.I)
                if not m:
                    continue
                try:
                    from datetime import datetime
                    effective = datetime.strptime(m.group(1), "%d %B %Y").date()
                except ValueError:
                    continue
                gid, tail = m.group(2).upper(), m.group(3).lower()
                if "suspend" in tail:
                    cashless, note = False, "suspended from the cashless network"
                elif any(k in tail for k in ("back in the cashless", "joined the cashless", "reinstated", "returned to the cashless")):
                    cashless, note = True, "in the cashless network"
                else:
                    continue
                bullet_no = 1
                bullets = [ln for ln in text.splitlines() if ln.strip().startswith("- ")]
                for idx, b in enumerate(bullets, 1):
                    if line.strip() == b.strip():
                        bullet_no = idx
                        break
                events.append(rules.GarageEvent(effective, gid, cashless, f"{path.name}, bullet {bullet_no}", note))
        events.sort(key=lambda e: e.effective)
        return events or list(rules.GARAGE_EVENTS)

    # -- spreadsheets --------------------------------------------------------
    def _load_rate_tables(self) -> dict[str, Any]:
        path = self.documents_dir / "06_Rate_Tables.xlsx"
        if not path.exists():
            return {}
        try:
            wb = load_workbook(path, data_only=False, read_only=True)
        except Exception:
            return {}
        result: dict[str, Any] = {}
        try:
            if "Approval_limits" in wb.sheetnames:
                ws = wb["Approval_limits"]
                result["approval_limits"] = {
                    str(row[0]): row[1] for row in ws.iter_rows(min_row=2, values_only=True) if row and row[0]
                }
            if "Depreciation" in wb.sheetnames:
                ws = wb["Depreciation"]
                result["depreciation"] = [list(row) for row in ws.iter_rows(values_only=True)]
            return result
        finally:
            wb.close()

    def _load_labour_card(self) -> dict[str, Any]:
        path = self.documents_dir / rules.LABOUR_FILE
        if not path.exists():
            return {}
        try:
            wb = load_workbook(path, data_only=False, read_only=True)
        except Exception:
            return {}
        try:
            if "Rates_2026" not in wb.sheetnames or "Multipliers" not in wb.sheetnames:
                return {}
            rates: dict[str, dict[str, Any]] = {}
            for row in wb["Rates_2026"].iter_rows(min_row=2, values_only=True):
                if row and row[0] and isinstance(row[2], (int, float)):
                    rates[str(row[0]).strip().lower()] = {"operation": str(row[0]).strip(), "base_rate": int(row[2])}
            multipliers: dict[int, float] = {}
            for row in wb["Multipliers"].iter_rows(min_row=2, values_only=True):
                if row and row[0] and row[1] is not None:
                    m = re.search(r"\d+", str(row[0]))
                    if m:
                        multipliers[int(m.group())] = float(row[1])
            return {"rates": rates, "multipliers": multipliers, "year": 2026}
        finally:
            wb.close()

    def labour_rate(self, operation: str, city_tier: int | None) -> dict[str, Any] | None:
        key = operation.strip().lower()
        row = (self._labour.get("rates") or {}).get(key)
        if not row:
            return None
        return rules.labour_rate(
            row["operation"], city_tier, base_rate=row["base_rate"],
            multipliers=self._labour.get("multipliers") or None, year=self._labour.get("year", 2026),
        )

    # -- approval e-mails ----------------------------------------------------
    def _load_approval_emails(self) -> dict[str, list[dict[str, str]]]:
        path = self.documents_dir / "12_Approval_Emails.csv"
        if not path.exists():
            return {}
        text = _read_text_auto(path)
        result: dict[str, list[dict[str, str]]] = {}
        for row in csv.DictReader(io.StringIO(text)):
            claim = str(row.get("claim_no") or "").strip().upper()
            if claim:
                result.setdefault(claim, []).append({k: (v or "") for k, v in row.items()})
        return result

    def approval_emails(self, claim_no: str) -> list[dict[str, str]]:
        return self._emails.get(claim_no.strip().upper(), [])

    # -- manager-only SIU summaries -----------------------------------------
    def _load_siu(self) -> dict[str, dict[str, Any]]:
        """Decrypt in memory using the synthetic IT-issued password.

        No SIU text is exposed by retrieval to a non-manager.  If the optional
        AES backend or the password is unavailable, this fails closed.
        """
        path = self.documents_dir / rules.SIU_FILE
        if not path.exists():
            return {}
        try:
            from pypdf import PdfReader
            password = self._find_siu_password()
            if not password:
                return {}
            reader = PdfReader(str(path))
            if reader.is_encrypted and reader.decrypt(password) == 0:
                return {}
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception:
            return {}
        cases: dict[str, dict[str, Any]] = {}
        pattern = re.compile(r"(?m)^(CL-\d{2}-\d{7})\s*$")
        matches = list(pattern.finditer(text))
        for index, match in enumerate(matches):
            start = match.end()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            block = text[start:end].strip()
            flat = re.sub(r"\s+", " ", block)

            def field(label: str, next_labels: str) -> str:
                m = re.search(rf"{label}\s+(.*?)(?=\s+(?:{next_labels})\b|$)", flat)
                return m.group(1).strip() if m else ""

            findings = field("Findings", "Conclusion|Recommendation")
            conclusion = field("Conclusion", "Recommendation")
            recommendation = field("Recommendation", "ZZZ")
            cases[match.group(1)] = {
                "claim_no": match.group(1),
                "findings": findings,
                "conclusion": conclusion,
                "recommendation": recommendation,
                "recommend_rejection": bool(re.search(r"\b(repudiat|reject)", recommendation, re.I)),
                "text": block,
                "source": f"{rules.SIU_FILE}, case {match.group(1)}, Findings and Recommendation",
            }
        return cases

    def _find_siu_password(self) -> str | None:
        path = self.documents_dir / "24_IT_Service_Desk_Export_Dec2026.csv"
        if not path.exists():
            return None
        text = _read_text_auto(path)
        try:
            reader = csv.DictReader(io.StringIO(text), delimiter=";")
            for row in reader:
                summary = str(row.get("summary") or "")
                resolution = str(row.get("resolution") or "")
                if "SIU" in summary.upper() and "password" in resolution.lower():
                    m = re.search(r"[“\"']([^”\"']+)[”\"']", resolution)
                    if m:
                        return m.group(1)
        except csv.Error:
            pass
        return None

    def siu_case(self, claim_no: str) -> dict[str, Any] | None:
        return self._siu.get(claim_no.strip().upper())

    # -- audio complaint facts ----------------------------------------------
    def complaint_call_for_claim(self, claim_no: str) -> dict[str, Any] | None:
        for rel, rec in self.media.items():
            if rec.get("kind") != "audio_transcript":
                continue
            facts = rec.get("facts") or {}
            if str(facts.get("claim_no", "")).upper() == claim_no.upper() and facts.get("complaint_made"):
                return {"relative_path": rel, **rec}
        return None

    def field_note_for_claim(self, claim_no: str) -> dict[str, Any] | None:
        for rel, rec in self.media.items():
            if rec.get("kind") == "handwritten_note" and str((rec.get("facts") or {}).get("claim_no", "")).upper() == claim_no.upper():
                return {"relative_path": rel, **rec}
        return None

    def chat_for_claim(self, claim_no: str) -> dict[str, Any] | None:
        for rel, rec in self.media.items():
            if rec.get("kind") == "image_screenshot" and str((rec.get("facts") or {}).get("claim_no", "")).upper() == claim_no.upper():
                return {"relative_path": rel, **rec}
        return None

    def authorisation_for_claim(self, claim_no: str) -> dict[str, Any] | None:
        for rel, rec in self.media.items():
            facts = rec.get("facts") or {}
            if rec.get("document_type") == "written_authorisation" and str(facts.get("claim_no", "")).upper() == claim_no.upper():
                return {"relative_path": rel, **rec}
        return None

    def authorisation_for_person(self, claim_no: str, full_name: str) -> dict[str, Any] | None:
        """Valid only if the signed letter on file names this exact person."""
        rec = self.authorisation_for_claim(claim_no)
        if not rec:
            return None
        facts = rec.get("facts") or {}
        if not facts.get("signed"):
            return None
        if str(facts.get("authorised_person") or "").strip().lower() == full_name.strip().lower():
            return rec
        return None


__all__ = ["DataRoom", "_read_text_auto"]
