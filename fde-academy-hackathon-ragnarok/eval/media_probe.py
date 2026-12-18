"""Probe the scanned/photographic media with OCR and dump what is actually readable."""
from __future__ import annotations

import sys
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "documents"
OUT = ROOT / "eval" / "media"
OUT.mkdir(parents=True, exist_ok=True)

TARGET_PDFS = [
    "10_Circulars/Circular_LS-CL-2026-33_scanned.pdf",
    "10_Circulars/Circular_LS-CL-2026-41_scanned.pdf",
    "10_Circulars/Circular_LS-CL-2026-44_scanned.pdf",
    "18_Customer_Letters/Authorisation_CL-26-0002846_scan.pdf",
    "20_Rate_Card_Addendum_RC-2027-01.pdf",
    "27_Fax_Inbox/fax_2026-12-11_0937.pdf",
]

TARGET_IMAGES = [
    "17_Surveyor_Field_Notes/SV-26-0002811_field_note.jpg",
    "28_Customer_Chats/chat_screenshot_CL-26-0001886.png",
]


def extract_pdf_images() -> list[Path]:
    saved: list[Path] = []
    for rel in TARGET_PDFS:
        path = DATA / rel
        reader = PdfReader(path)
        for pno, page in enumerate(reader.pages, 1):
            try:
                images = list(page.images)
            except Exception as exc:  # noqa: BLE001
                print(f"{rel} page {pno}: image list failed: {type(exc).__name__}: {exc}")
                continue
            for ino, image in enumerate(images, 1):
                target = OUT / f"{path.stem}__p{pno}__img{ino}{image.name[image.name.rfind('.'):] or '.bin'}"
                target.write_bytes(image.data)
                saved.append(target)
                print(f"saved {target.name} ({len(image.data)} bytes)")
            if not images:
                print(f"{rel} page {pno}: NO embedded images")
    return saved


def main() -> None:
    images = extract_pdf_images() if "--no-extract" not in sys.argv else sorted(OUT.iterdir())
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR()
    out: list[str] = []
    work = [p for p in images if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".bin"}]
    work += [DATA / rel for rel in TARGET_IMAGES]
    for path in work:
        out.append(f"\n{'=' * 100}\nIMAGE: {path.name}\n{'=' * 100}")
        try:
            result, _elapse = engine(str(path))
            if not result:
                out.append("[NO TEXT DETECTED]")
                continue
            for box, text, score in result:
                out.append(f"{score:.3f}  {text}")
        except Exception as exc:  # noqa: BLE001
            out.append(f"[OCR ERROR {type(exc).__name__}: {exc}]")
    target = ROOT / "eval" / "ocr_probe.txt"
    target.write_text("\n".join(out), encoding="utf-8")
    print(f"Wrote {target}")


if __name__ == "__main__":
    main()
