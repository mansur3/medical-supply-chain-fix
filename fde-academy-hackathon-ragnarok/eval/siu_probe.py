"""Decrypt the manager-only SIU summary using the synthetic IT-issued password."""
import csv
import re
from pathlib import Path
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
docs = ROOT / "data" / "documents"
text = (docs / "24_IT_Service_Desk_Export_Dec2026.csv").read_text(encoding="cp1252")
password = None
for row in csv.DictReader(text.splitlines(), delimiter=";"):
    if "SIU" in row["summary"] and "Password" in row["resolution"]:
        password = re.search(r"“(.+?)”", row["resolution"]).group(1)
print("password found:", bool(password))
reader = PdfReader(docs / "23_SIU_Case_Summaries_Nov2026.pdf")
result = reader.decrypt(password)
print("decrypt result:", result)
out = []
for i, page in enumerate(reader.pages, 1):
    out.append(f"--- page {i} ---")
    out.append(page.extract_text() or "")
(ROOT / "eval" / "siu_probe.txt").write_text("\n".join(out), encoding="utf-8")
print("chars:", sum(map(len, out)))
