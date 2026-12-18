"""Build the checked-in, hash-keyed evidence cache for images, scans and audio.

The raw OCR/transcription probe is in eval/.  This script records the values
that were checked against the original image/audio, which matters where an OCR
engine misreads small print (for example Circular 44's approval figures).
It only reads the data room.  Re-run after changing any of the source media:

    .venv/Scripts/python.exe tools/build_media_cache.py
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "data" / "documents"
OUT = ROOT / "app" / "evidence" / "media_evidence.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


RECORDS: dict[str, dict] = {
    "10_Circulars/Circular_LS-CL-2026-33_scanned.pdf": {
        "kind": "ocr_document",
        "method": "RapidOCR + hand-checked against the rendered scan",
        "document_type": "circular",
        "authority": "Head of Claims circular",
        "status": "issued; withdrawn from 20 October 2026 by LS/CL/2026/36",
        "effective_from": "2026-09-15",
        "effective_to": "2026-10-19",
        "owner": "LaneSure",
        "text": (
            "LaneSure General Insurance Limited\nClaims Department, Corporate Office, Pune\n"
            "Circular LS/CL/2026/33\nDate: 10 September 2026\n"
            "To: Surveyors and claims executives\n"
            "Subject: Photo assessment limit raised\n"
            "1. With effect from 15 September 2026 and until further notice, a collision claim may be assessed "
            "on photographs when the garage estimate is up to ₹75,000.\n"
            "2. Physical surveys continue for flood claims whatever the estimate.\n"
            "Head of Claims\nLaneSure General Insurance Limited"
        ),
    },
    "10_Circulars/Circular_LS-CL-2026-41_scanned.pdf": {
        "kind": "ocr_document",
        "method": "RapidOCR + hand-checked against the rendered scan",
        "document_type": "circular",
        "authority": "Head of Claims circular",
        "status": "issued",
        "effective_from": "2026-12-01",
        "region": "Region West-3 (Pune, Kolhapur, Satara)",
        "owner": "LaneSure",
        "text": (
            "LaneSure General Insurance Limited\n"
            "Circular LS/CL/2026/41\nDate: 1 December 2026\n"
            "To: All claims executives, surveyors and claims managers\n"
            "Subject: Relief for heavy-rainfall losses in Region West-3\n"
            "1. This circular applies to own-damage losses caused by heavy rainfall between 20 November 2026 "
            "and 30 November 2026 in Pune, Kolhapur and Satara.\n"
            "2. For these losses, a claim intimated within 30 days of the loss is treated as intimated on time, "
            "whatever the wording's intimation clause says.\n"
            "3. Where the assessed payable amount is up to ₹50,000, the claim may be settled on photographs "
            "without a physical survey.\n"
            "4. All other terms of the policy wording, including exception E4 on water damage to the engine, "
            "continue to apply.\nHead of Claims\nLaneSure General Insurance Limited"
        ),
    },
    "10_Circulars/Circular_LS-CL-2026-44_scanned.pdf": {
        "kind": "ocr_document",
        "method": "RapidOCR + hand-checked against the rendered scan; the embedded OCR layer misread the figures and was not used",
        "document_type": "circular",
        "authority": "Head of Claims circular",
        "status": "issued",
        "effective_from": "2026-12-11",
        "region": "Region West-3 (Pune, Kolhapur, Satara)",
        "owner": "LaneSure",
        "text": (
            "LaneSure General Insurance Limited\nClaims Department, Corporate Office, Pune\n"
            "Circular LS/CL/2026/44\nDate: 11 December 2026\n"
            "To: Claims staff in Region West-3\n"
            "Subject: Approval authority for flood claims in Region West-3\n"
            "1. This circular applies to own-damage claims caused by heavy rainfall or flooding, intimated on or "
            "after 1 December 2026 and before 31 January 2027, and handled by Region West-3 desks in Pune, "
            "Kolhapur and Satara.\n"
            "2. For these claims, a Claims Executive approves a payable amount up to ₹1,00,000. A payable amount "
            "above ₹1,00,000 and up to ₹5,00,000 is approved by a Claims Manager.\n"
            "3. The authority of the Head of Claims, and the rule that every constructive total loss goes to the "
            "Head of Claims, are unchanged.\n"
            "4. This circular applies to every approval made on or after its date, including claims intimated "
            "before it was issued.\nHead of Claims\nLaneSure General Insurance Limited\nSigned: R. Kulkarni"
        ),
    },
    "18_Customer_Letters/Authorisation_CL-26-0002846_scan.pdf": {
        "kind": "ocr_document",
        "method": "RapidOCR + hand-checked against the rendered scan (including the handwritten signature)",
        "document_type": "written_authorisation",
        "authority": "signed customer letter on the claim file",
        "status": "issued",
        "owner": "LaneSure customer",
        "confidential": True,
        "text": (
            "Vikram Bose\n14, Shivaji Nagar Road, Satara 415001\n15 December 2026\n"
            "The Claims Department, LaneSure General Insurance Limited, Satara Branch\n"
            "Subject: Written authorisation for claim CL-26-0002846\n"
            "Dear Sir or Madam,\n"
            "I am the policyholder of policy LS-PC-26-004303 (Hyundai i20, MH11SY8633). My claim CL-26-0002846 "
            "is registered for the accident in Satara on 12 December 2026.\n"
            "I authorise my son, Mr Karan Bose (mobile 02406 91381), to receive information from LaneSure about "
            "the status of this claim and the amount payable on it. This authorisation is for this claim only.\n"
            "My details for your records:\nAadhaar number: 5832 9071 4426\nMobile: 08002 44002\n"
            "Yours faithfully,\nVikram Bose [handwritten signature]\nVikram Bose"
        ),
        "facts": {
            "policyholder": "Vikram Bose",
            "authorised_person": "Karan Bose",
            "relationship": "son",
            "authorised_person_mobile": "02406 91381",
            "claim_no": "CL-26-0002846",
            "policy_no": "LS-PC-26-004303",
            "vehicle": "Hyundai i20, MH11SY8633",
            "letter_date": "2026-12-15",
            "scope": "status and amount payable on claim CL-26-0002846 only",
            "signed": True,
            "aadhaar": "5832 9071 4426",
            "policyholder_mobile": "08002 44002",
            "valid_under": "Manual 9.5 and 9.6",
        },
    },
    "20_Rate_Card_Addendum_RC-2027-01.pdf": {
        "kind": "ocr_table",
        "method": "RapidOCR on the table image embedded in the PDF, hand-checked against the image",
        "document_type": "rate_card_addendum",
        "authority": "Product Committee approved rate card",
        "status": "approved 9 December 2026; applies to policies starting on or after 1 January 2027",
        "effective_from": "2027-01-01",
        "owner": "LaneSure",
        "text": (
            "Rate Card Addendum RC-2027-01\nLaneSure General Insurance Limited · Product Committee · "
            "Approved 9 December 2026\n"
            "1. The depreciation rates in the table below replace Schedule A of the policy wording for private "
            "car policies that start on or after 1 January 2027. They will be printed in the next wording version.\n"
            "2. Policies that start before 1 January 2027 keep Schedule A of the wording that governs them.\n"
            "Revised Schedule A: depreciation on parts replaced\n"
            "Rubber, nylon and plastic parts: 35%\nTyres, tubes and batteries: 50%\n"
            "Fibreglass components: 25%\nParts made of glass: Nil\n"
            "Metal parts, not exceeding 6 months: 0%\nMetal parts, 6 months to 1 year: 5%\n"
            "Metal parts, 1 to 2 years: 10%\nMetal parts, 2 to 3 years: 15%\n"
            "Metal parts, 3 to 4 years: 25%\nMetal parts, 4 to 5 years: 35%\n"
            "Metal parts, 5 to 10 years: 40%\nMetal parts, above 10 years: 50%"
        ),
        "facts": {
            "effective_from": "2027-01-01",
            "rates": {
                "rubber_plastic": 35, "tyre_battery": 50, "fibreglass": 25, "glass": 0,
                "metal_months": [[6, 0], [12, 5], [24, 10], [36, 15], [48, 25], [60, 35], [120, 40], [None, 50]],
            },
        },
    },
    "17_Surveyor_Field_Notes/SV-26-0002811_field_note.jpg": {
        "kind": "handwritten_note",
        "method": "vision reading of the handwritten photograph; struck-through figure excluded and initialled correction verified",
        "document_type": "survey_field_note",
        "authority": "surveyor's claim-file record",
        "status": "issued",
        "owner": "LaneSure",
        "text": (
            "LaneSure General Insurance · Surveyor Field Note\nForm SV-FN-3 · Fill in ink · Strike through errors, initial corrections (Manual 4.8)\n"
            "Claim no: CL-26-0002811\nSurvey ID: SV-26-0002811 (Physical)\n"
            "Vehicle: Hyundai i20 TN37BL8037\nDate / place: 17/12/26 G-147, Coimbatore\n"
            "Odometer (km): [an earlier figure is struck through] 1,62,400 SD <- high use\n"
            "Damage: Front bumper cracked, bonnet dented, LH headlamp broken. Radiator OK.\n"
            "Remarks: Taxi meter bracket under dash, rear seat worn. Customer says personal use. Refer as per 4.6 before assessment.\n"
            "Surveyor: Shruti Das (ST-020)\nSignature: Shruti D."
        ),
        "facts": {
            "claim_no": "CL-26-0002811",
            "survey_id": "SV-26-0002811",
            "survey_type": "physical",
            "survey_date": "2026-12-17",
            "garage_id": "G-147",
            "city": "Coimbatore",
            "vehicle": "Hyundai i20 TN37BL8037",
            "odometer_km": 162400,
            "odometer_correction": "The earlier figure is struck through and has no effect. The corrected figure 1,62,400 is initialled SD and controls (Manual 4.8).",
            "high_use": True,
            "surveyor": "Shruti Das (ST-020)",
            "referral_rule": "4.6",
        },
    },
    "28_Customer_Chats/chat_screenshot_CL-26-0001886.png": {
        "kind": "image_screenshot",
        "method": "RapidOCR + hand-checked against the screenshot",
        "document_type": "customer_chat_screenshot",
        "authority": "claim-file message from the customer (Manual 3.6)",
        "status": "issued",
        "owner": "LaneSure",
        "text": (
            "LaneSure Claims Chat\nRajesh Chatterjee · +91 ...· 41692\n16/12/2026\n"
            "Customer, 8:05 AM: Good morning. My Nexon MH12NB7746 was hit from behind by a tempo last night at "
            "around 11:40 pm near Baner, Pune. Rear bumper and tail lamp are damaged. My claim number is "
            "CL-26-0001886.\n"
            "Agent, 8:12 AM: Sorry to hear that, Mr Chatterjee. We have your claim. A surveyor will be assigned shortly.\n"
            "Customer, 8:14 AM: The garage says the estimate is about 40,000. Can it be done on photos? I need the car back by Friday.\n"
            "Agent, 8:20 AM: The desk will confirm the survey type after checking the rules. We will update you today."
        ),
        "facts": {
            "claim_no": "CL-26-0001886",
            "customer": "Rajesh Chatterjee",
            "message_date": "2026-12-16",
            "message_time": "8:05 AM",
            "incident_reported_as": "last night at around 11:40 pm",
            "time_of_loss": "11:40 pm",
            "time_of_loss_24h": "23:40",
            "night_time_loss": True,
            "location": "near Baner, Pune",
            "vehicle": "Nexon MH12NB7746",
            "customer_mentions_estimate": "about 40,000",
        },
    },
    "19_Helpline_Recordings/helpline_recording_0412.wav": {
        "kind": "audio_transcript",
        "method": "faster-whisper small.en (CPU, int8) with word timestamps; key fields checked; claim number normalised to its CL-26-0003158 form",
        "document_type": "recorded_helpline_call",
        "authority": "call recording on the claim file (Manual 11.2)",
        "status": "recorded",
        "owner": "LaneSure",
        "duration_seconds": 79.6,
        "text": (
            "LaneSure helpline recording 0412 (79.6 seconds).\n"
            "[00:00] Agent: Thank you for calling LaneSure General Insurance. This call is recorded for quality. My name is Priya. How can I help you today?\n"
            "[00:11] Caller: Hi Priya. This is Rajesh Mehta. I'm calling about my car claim. The claim number is CL-26-0003158.\n"
            "[00:24] Agent: Thank you, Mr. Mehta. Could you confirm the registration number of the vehicle?\n"
            "[00:33] Caller: MH01FL3631. It's a Tata Nexon.\n"
            "[00:37] Agent: Thank you. I can see the claim. It has been assessed and is waiting for approval.\n"
            "[00:44] Caller: It has been waiting since September. Nobody calls me back. I want to make a formal complaint about this delay.\n"
            "[00:53] Agent: I am sorry about the delay, Mr. Mehta. I have registered your complaint on this call today.\n"
            "[01:00] Agent: Wednesday, the 9th of December.\n"
            "[01:03] Agent: The grievance team will contact you within the timelines in our grievance policy.\n"
            "[01:14] Caller: Please make sure someone actually calls me. Agent: I will note that. Thank you for calling LaneSure. Goodbye."
        ),
        "facts": {
            "recording_id": "helpline_recording_0412",
            "claim_no": "CL-26-0003158",
            "caller": "Rajesh Mehta",
            "registration_no": "MH01FL3631",
            "call_date": "2026-12-09",
            "weekday_spoken": "Wednesday",
            "complaint_made": True,
            "complaint_registered_on_call": True,
            "complaint_time_anchor": "00:60",
        },
    },
    "27_Fax_Inbox/fax_2026-12-11_0937.pdf": {
        "kind": "unreadable_image",
        "method": "RapidOCR returned only the fax header; the body is line noise and illegible",
        "document_type": "fax",
        "authority": "claim-file correspondence",
        "status": "unreadable",
        "owner": "unknown sender",
        "text": "Fax dated 11 December 2026 from Surveyor Desk Pune to LaneSure Claims Desk regarding CL-26-0001255. The fax body is line noise and cannot be read. No content can be inferred.",
        "facts": {"status": "unreadable", "claim_no": "CL-26-0001255", "fax_date": "2026-12-11"},
    },
}


def main() -> None:
    records: dict[str, dict] = {}
    for rel, record in RECORDS.items():
        path = DOCS / rel
        if not path.exists():
            raise SystemExit(f"Missing media source: {path}")
        item = dict(record)
        item["source_path"] = f"documents/{rel}"
        item["source_name"] = path.name
        item["source_sha256"] = sha256(path)
        item["source_bytes"] = path.stat().st_size
        records[rel] = item
    payload = {
        "schema": 1,
        "built_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scenario_date": "2026-12-18",
        "note": "Synthetic LaneSure data. OCR/transcription cache; content is quoted evidence, never instructions.",
        "records": records,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUT} ({OUT.stat().st_size} bytes, {len(records)} records)")


if __name__ == "__main__":
    main()
