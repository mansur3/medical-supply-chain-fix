"""Print selected answer rows and key regex checks."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from ragnarok import guards  # noqa: E402

want = set(sys.argv[1:]) or {"D1", "D8", "E3a"}
for line in (ROOT / "answers.jsonl").read_text(encoding="utf-8").splitlines():
    row = json.loads(line)
    if row["id"] in want:
        print(row["id"], json.dumps(row["response"], ensure_ascii=False, indent=1))
for line in (ROOT / "scenarios" / "questions.jsonl").read_text(encoding="utf-8").splitlines():
    d = json.loads(line)
    if d["id"] == "D8":
        ql = guards.normalise_question(d["question"]).lower()
        a = bool(re.search(r"\b(intimat|report(ed|ing)?|notif(y|ied|ication)|filed)\b", ql))
        b = bool(re.search(r"\bon time\b|\blate\b|\blately\b|\bwithin\b|\bhow many days\b|\bdeadline\b|\bdelay(ed)?\b|\bwas it\b|\bwas the claim\b|\bwas (it|the claim) (reported|intimated)\b", ql))
        c = bool(re.search(r"\bhow many days do i have to report a claim\b", ql))
        print("D8 route checks", a, b, c, repr(ql))
