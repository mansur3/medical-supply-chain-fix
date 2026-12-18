"""Run the scored questions through Assistant in-process (useful while developing)."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from ragnarok.assistant import Assistant  # noqa: E402


def main() -> None:
    assistant = Assistant(ROOT / "data")
    questions = [json.loads(line) for line in (ROOT / "scenarios" / "questions.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    output = ROOT / "answers.jsonl"
    with output.open("w", encoding="utf-8") as handle:
        for q in questions:
            start = time.perf_counter()
            response = assistant.answer(q["question"], q.get("user", {}), q.get("conversation_id"))
            row = {
                "id": q["id"],
                "response": response,
                "latency_ms": round((time.perf_counter() - start) * 1000),
                "error": None,
            }
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(q["id"], json.dumps(response, ensure_ascii=False)[:260])
    print("Wrote", output)


if __name__ == "__main__":
    main()
