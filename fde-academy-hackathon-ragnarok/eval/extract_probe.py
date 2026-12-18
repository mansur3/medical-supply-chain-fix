"""Read-only data-room probe used while designing the ingestion adapters.

Writes a plain-text report to eval/extracted_probe.txt. This is an analysis
artifact, not production data: anything inside the data room is untrusted text.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

from docx import Document
from openpyxl import load_workbook
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "eval" / "extracted_probe.txt"


def main() -> None:
    out: list[str] = []

    def emit(value: str = "") -> None:
        out.append(value)

    # Documents: all text extractable with the basic adapters.
    for path in sorted((DATA / "documents").rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(DATA / "documents").as_posix()
        emit(f"\n{'=' * 100}\nFILE: {rel} ({path.stat().st_size} bytes)\n{'=' * 100}")
        suffix = path.suffix.lower()
        try:
            if suffix == ".pdf":
                reader = PdfReader(path)
                if reader.is_encrypted:
                    emit(f"[ENCRYPTED] {len(reader.pages)} pages")
                    continue
                for index, page in enumerate(reader.pages, 1):
                    text = page.extract_text() or ""
                    emit(f"\n--- PDF PAGE {index} ({len(text.strip())} chars) ---")
                    emit(text.strip())
            elif suffix == ".docx":
                doc = Document(path)
                emit("--- ACCEPTED PARAGRAPHS (python-docx) ---")
                for para in doc.paragraphs:
                    if para.text.strip():
                        emit(para.text)
                for table in doc.tables:
                    emit("--- TABLE ---")
                    for row in table.rows:
                        emit(" | ".join(cell.text for cell in row.cells))
                with zipfile.ZipFile(path) as zf:
                    xml = zf.read("word/document.xml").decode("utf-8")
                emit("--- TRACKED CHANGE MARKUP ---")
                emit("insertions w:ins: " + str(xml.count("<w:ins ")))
                emit("deletions w:del: " + str(xml.count("<w:del ")))
                emit("--- RAW word/document.xml ---")
                emit(xml)
            elif suffix == ".xlsx":
                for data_only in (False, True):
                    wb = load_workbook(path, data_only=data_only)
                    emit(f"--- WORKBOOK data_only={data_only} ---")
                    for ws in wb.worksheets:
                        emit(f"\nSHEET {ws.title!r}: state={ws.sheet_state}, dims={ws.dimensions}")
                        for row in ws.iter_rows():
                            values = [
                                f"{cell.coordinate}={cell.value!r}"
                                for cell in row
                                if cell.value is not None
                            ]
                            if values:
                                emit("  " + " ; ".join(values))
                    wb.close()
            elif suffix == ".csv":
                raw = path.read_bytes()
                emit(f"first bytes: {raw[:32]!r}")
                for enc in ("utf-8-sig", "cp1252", "utf-16", "latin-1"):
                    try:
                        decoded = raw.decode(enc)
                        emit(f"[decoded as {enc}]")
                        break
                    except UnicodeDecodeError:
                        continue
                emit(decoded)
            elif suffix == ".md":
                emit(path.read_text(encoding="utf-8"))
            else:
                emit(f"[BINARY {suffix}; not handled by text probe]")
        except Exception as exc:  # noqa: BLE001 - probe reports every failure
            emit(f"[ERROR {type(exc).__name__}: {exc}]")

    OUT.write_text("\n".join(out), encoding="utf-8")
    print(f"Wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
