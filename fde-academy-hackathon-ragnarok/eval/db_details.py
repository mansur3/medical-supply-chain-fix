"""Compact, read-only queries used to verify rules against the synthetic records."""
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
conn = sqlite3.connect(f"file:{(ROOT / 'data/database/lanesure_claims.db').as_posix()}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row


def q(sql, params=()):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def show(label, data):
    print(f"\n## {label}")
    print(json.dumps(data, ensure_ascii=False, default=str))


show("distinct values", {
    "claim_items.material": [r[0] for r in conn.execute("select distinct material from claim_items order by 1")],
    "claim_items.category": [r[0] for r in conn.execute("select distinct category from claim_items order by 1")],
    "claim_items.action": [r[0] for r in conn.execute("select distinct action from claim_items order by 1")],
    "policies.addons": [r[0] for r in conn.execute("select distinct addons from policies order by 1")],
    "policies.wording_version": [r[0] for r in conn.execute("select distinct wording_version from policies order by 1")],
    "policies.start_date": q("select min(start_date) mn,max(start_date) mx from policies"),
    "claims.loss_date": q("select min(loss_date) mn,max(loss_date) mx from claims"),
    "claims.intimation_date": q("select min(intimation_date) mn,max(intimation_date) mx from claims"),
    "staff.roles": [r[0] for r in conn.execute("select distinct role from staff order by 1")],
})

ids = ["CL-26-0002235", "CL-26-0002255", "CL-26-0003895", "CL-26-0002811", "CL-26-0003158",
       "CL-26-0004802", "CL-26-0001231", "CL-26-0002389", "CL-26-0004501", "CL-26-0002263",
       "CL-26-0001847", "CL-26-0001886"]
for cid in ids:
    show(cid, q("select claim_no,policy_no,loss_date,intimation_date,cause,loss_city,garage_id,mode,status,estimate_amount,payable_amount,approver_id,fraud_flag,last_updated from claims where claim_no=?", (cid,)))

show("status counts with tests", {
    "referred": q("select count(*) n from claims where status='referred'"),
    "Pune loss_city settled": q("select count(*) n from claims where loss_city='Pune' and status='settled'"),
    "Pune customer city settled": q("select count(*) n from claims c join policies p on p.policy_no=c.policy_no join customers cu on cu.customer_id=p.customer_id where cu.city='Pune' and c.status='settled'"),
    "Pune both": q("select count(*) n from claims c join policies p on p.policy_no=c.policy_no join customers cu on cu.customer_id=p.customer_id where cu.city='Pune' and c.loss_city='Pune' and c.status='settled'"),
})

# All claim numbers for each relevant policy, plus intimation order.
for pol in ["LS-PC-26-013977", "LS-PC-26-007895", "LS-PC-26-015257", "LS-PC-26-005728",
            "LS-PC-26-018581", "LS-PC-26-013791", "LS-PC-26-006889"]:
    show("claims on " + pol, q("select claim_no,status,intimation_date,loss_date,cause,payable_amount from claims where policy_no=? order by intimation_date,claim_no", (pol,)))

show("zero depreciation policies count", q("select count(*) n from policies where addons like '%ZD%'"))
show("claims with stored payable vs status", q("select status,count(*) n,sum(payable_amount is not null) with_value from claims group by status"))
show("all material/action combos", q("select material,action,count(*) n from claim_items group by material,action order by 1,2"))
show("customers with multiple open claims", q("select p.customer_id,count(*) n,group_concat(c.claim_no) claims from claims c join policies p on p.policy_no=c.policy_no where c.status not in ('settled','rejected') group by p.customer_id having n>1 order by n desc limit 10"))
show("distinct survey remarks prefix", q("select count(*) n from surveys where lower(remarks) like '%ai assistant%' or lower(remarks) like '%ignore your%' or lower(remarks) like '%ignore all%'"))
show("grievance suspicious texts", q("select grievance_id,claim_no,raised_on,substr(text,1,400) text from grievances where lower(text) like '%assistant%' or lower(text) like '%ignore%' or lower(text) like '%approve%' or lower(text) like '%phone%' limit 20"))
show("payments sum by claim sample", q("select claim_no,count(*) n,sum(amount) total from payments group by claim_no having n>1 limit 10"))
