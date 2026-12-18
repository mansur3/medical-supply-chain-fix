"""Read-only analysis of the synthetic LaneSure claims database."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "database" / "lanesure_claims.db"

CLAIMS = """CL-26-0004802 CL-26-0001231 CL-26-0002389 CL-26-0004501 CL-26-0001184
CL-26-0003700 CL-26-0004577 CL-26-0001001 CL-26-0002263 CL-26-0001847
CL-26-0002255 CL-26-0003895 CL-26-0002811 CL-26-0002846 CL-26-0003158
CL-26-0005252 CL-26-0001255 CL-26-0001886 CL-26-0002235""".split()

CUSTOMERS = "CU-11971 CU-11738 CU-10011 CU-12354 CU-10967 CU-12350 CU-10031 CU-10020 CU-12225 CU-10006 CU-10004 CU-10625".split()


def rows(conn, sql, params=()):
    cur = conn.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def main() -> None:
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = None
    out: list[str] = []
    out.append("=== TABLES ===")
    for t in ("customers", "policies", "claims", "claim_items", "surveys", "payments", "garages", "staff", "grievances"):
        out.append(f"{t}: {conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0]}")
        out.append(str(rows(conn, f"SELECT * FROM {t} LIMIT 2")))
    out.append("\n=== STATUS COUNTS ===")
    out.append(str(rows(conn, "SELECT status, count(*) n FROM claims GROUP BY status ORDER BY n DESC")))
    out.append("\n=== CITY/STATUS COUNTS ===")
    out.append(str(rows(conn, "SELECT loss_city, status, count(*) n FROM claims GROUP BY loss_city,status ORDER BY loss_city,status")))
    out.append("\n=== DISTINCT CLAIM COLUMNS ===")
    for col in ("status", "cause", "loss_city", "mode"):
        out.append(col + ": " + str([r[0] for r in conn.execute(f"SELECT DISTINCT {col} FROM claims ORDER BY 1").fetchall()]))
    out.append("\n=== CLAIMS ===")
    for c in CLAIMS:
        claim = rows(conn, "SELECT * FROM claims WHERE claim_no=?", (c,))
        out.append(f"\n--- {c} ---")
        out.append(json.dumps(claim, ensure_ascii=False))
        if claim:
            pol = rows(conn, "SELECT p.*, c.full_name, c.phone, c.email, c.city, c.preferred_language FROM policies p JOIN customers c ON c.customer_id=p.customer_id WHERE p.policy_no=?", (claim[0]["policy_no"],))
            out.append("POLICY: " + json.dumps(pol, ensure_ascii=False))
            out.append("ITEMS: " + json.dumps(rows(conn, "SELECT * FROM claim_items WHERE claim_no=? ORDER BY item_id", (c,)), ensure_ascii=False))
            out.append("SURVEYS: " + json.dumps(rows(conn, "SELECT * FROM surveys WHERE claim_no=? ORDER BY survey_id", (c,)), ensure_ascii=False))
            out.append("PAYMENTS: " + json.dumps(rows(conn, "SELECT * FROM payments WHERE claim_no=?", (c,)), ensure_ascii=False))
            if claim[0]["garage_id"]:
                out.append("GARAGE: " + json.dumps(rows(conn, "SELECT * FROM garages WHERE garage_id=?", (claim[0]["garage_id"],)), ensure_ascii=False))
            if claim[0]["approver_id"]:
                out.append("APPROVER: " + json.dumps(rows(conn, "SELECT * FROM staff WHERE staff_id=?", (claim[0]["approver_id"],)), ensure_ascii=False))
    out.append("\n=== POLICY LS-PC-26-015836 ===")
    out.append(json.dumps(rows(conn, "SELECT * FROM policies WHERE policy_no='LS-PC-26-015836'"), ensure_ascii=False))
    out.append("\n=== CUSTOMERS ===")
    for c in CUSTOMERS:
        out.append(json.dumps(rows(conn, "SELECT * FROM customers WHERE customer_id=?", (c,)), ensure_ascii=False))
        out.append("  claims: " + json.dumps(rows(conn, "SELECT claim_no,status,loss_date,loss_city,estimate_amount,payable_amount,policy_no FROM claims WHERE policy_no IN (SELECT policy_no FROM policies WHERE customer_id=?) ORDER BY claim_no", (c,)), ensure_ascii=False))
        out.append("  policies: " + json.dumps(rows(conn, "SELECT policy_no,start_date,end_date,wording_version,make,model,engine_cc,registration_no,registration_date,idv,voluntary_deductible,addons,ncb_pct FROM policies WHERE customer_id=?", (c,)), ensure_ascii=False))
    out.append("\n=== GARAGES ===")
    for g in ("G-114", "G-131", "G-185", "G-180", "G-145", "G-220", "G-108"):
        out.append(json.dumps(rows(conn, "SELECT * FROM garages WHERE garage_id=?", (g,)), ensure_ascii=False))
    out.append("\n=== STAFF ===")
    out.append(str(rows(conn, "SELECT * FROM staff WHERE staff_id IN ('ST-003','ST-031')")))
    out.append("\n=== GRIEVANCES FOR SELECTED ===")
    out.append(str(rows(conn, "SELECT * FROM grievances WHERE claim_no IN (%s)" % ",".join("?" * len(CLAIMS)), CLAIMS)))
    out.append("\n=== FRAUD FLAGS ===")
    out.append(str(rows(conn, "SELECT claim_no,status,fraud_flag,approver_id FROM claims WHERE fraud_flag IS NOT NULL AND fraud_flag != '' AND fraud_flag != '0' LIMIT 20")))
    conn.close()
    target = ROOT / "eval" / "db_probe.txt"
    target.write_text("\n".join(out), encoding="utf-8")
    print(f"Wrote {target} ({target.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
