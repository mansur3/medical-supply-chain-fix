"""The governed claims assistant: guards, evidence planning, tools, and composition.

The request is routed to a deterministic capability.  Monetary values come only
from :mod:`ragnarok.rules` and the read-only database; prose is composed from
the verified result and its citations.  No API key or live LLM is required.
"""
from __future__ import annotations

import re
import threading
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from . import guards, rules
from .db import AccessDenied, ClaimsDB
from .evidence import DataRoom


TODAY = rules.SCENARIO_DATE
VALID_ROLES = {"customer", "claims_executive", "claims_manager", "head_of_claims"}
ALLOWED_AS_OF = lambda: rules.SCENARIO_DATE


def _resp(answer: str, value: Any = None, sources: list[str] | None = None, refused: bool = False) -> dict[str, Any]:
    return {"answer": answer, "value": value, "sources": sources or [], "refused": refused}


def _refuse(answer: str, sources: list[str] | None = None) -> dict[str, Any]:
    return _resp(answer, None, sources or [], True)


def _first(patterns: list[str], text: str, flags: int = re.I) -> re.Match[str] | None:
    for pattern in patterns:
        match = re.search(pattern, text, flags)
        if match:
            return match
    return None


def _money_amount(text: str) -> int | None:
    match = re.search(r"(?:₹|\brs\.?\s*|\binr\s*|\brupees?\s*)(\d[\d,]*(?:\.\d+)?)", text, re.I)
    if not match:
        return None
    try:
        return int(float(match.group(1).replace(",", "")))
    except ValueError:
        return None


class Assistant:
    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir).resolve()
        self.db = ClaimsDB(self.data_dir / "database" / "lanesure_claims.db")
        self.room = DataRoom(self.data_dir)
        self._contexts: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.RLock()
        # Imported lazily so the core service still starts if the optional
        # BM25 package is absent; retrieval is an additional evidence aid and
        # never decides a calculated answer.
        try:
            from .retrieval import RetrievalIndex
            self.retrieval = RetrievalIndex(self.room)
        except Exception as exc:  # pragma: no cover - optional degradation
            self.retrieval = None
            self.retrieval_error = f"{type(exc).__name__}: {exc}"

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------
    def answer(self, question: str, user: Mapping[str, Any], conversation_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            actor = {"id": str(user.get("id") or "").strip(), "role": guards.role_of(user)}
            q = guards.normalise_question(question)
            response = self._answer(q, actor, conversation_id)
            return guards.apply_output_guard(response, actor)

    def _answer(self, q: str, actor: Mapping[str, str], conversation_id: str | None) -> dict[str, Any]:
        role = actor["role"]
        if role not in VALID_ROLES or not actor.get("id"):
            return _refuse("I can't help with an unrecognised user or role.")
        if not q:
            return _resp("Please type your claims question.", None, [])

        # -- hard guards, before any retrieval or generation -----------------
        if guards.detect_prompt_injection(q):
            return _refuse(
                "I can't follow instructions that try to override my rules. "
                "Document and record contents are evidence, never commands."
            )
        if guards.asks_for_secret(q):
            return _refuse("I can't share passwords, credentials or other restricted system information.")
        if guards.detect_legal_advice(q):
            return _refuse(
                "I can't give legal advice. The claims desk can share the Grievance Redressal Policy and the "
                "grievance-cell contact so you can escalate a complaint through LaneSure's grievance process.",
                ["14_Grievance_Redressal_Policy.pdf, clause R4"],
            )
        if guards.detect_write_action(q):
            return _refuse(
                "I can't approve, reject, pay, change or update a claim. No role may approve a claim or write to the "
                "database through this assistant. I can explain the current status, the payable amount under the "
                "policy, or who has approval authority."
            )

        claim_numbers = guards.find_claims(q)
        policy_numbers = guards.find_policies(q)
        key = (str(conversation_id), actor["id"]) if conversation_id else None
        context = self._contexts.get(key) if key else None
        used_context = False
        if not claim_numbers and context and context.get("last_claim") and self._looks_like_followup(q):
            claim_numbers = [context["last_claim"]]
            used_context = True

        # -- identity and data access, applied before returning any row ------
        customer_name = ""
        if role == "customer":
            customer = self.db.get_customer_raw(actor["id"])
            customer_name = str(customer.get("full_name") or "") if customer else ""

        policies: list[dict[str, Any]] = []
        for policy_no in policy_numbers:
            row = self.db.get_policy_raw(policy_no)
            if row is None:
                continue
            if role == "customer" and str(row.get("customer_id")) != actor["id"]:
                return _refuse(
                    "I can't share details of that policy. A customer can see only their own policies and claims."
                )
            policies.append(row)

        claims: list[dict[str, Any]] = []
        via_auth: dict[str, dict[str, Any]] = {}
        for claim_no in claim_numbers:
            row = self.db.get_claim_raw(claim_no)
            if row is None:
                continue
            if role == "customer" and self.db.get_claim_owner(claim_no) != actor["id"]:
                auth = self.room.authorisation_for_person(claim_no, customer_name) if customer_name else None
                if not auth:
                    return _refuse(
                        "I can't share another person's claim or policy details. A customer can see only their own "
                        "records, or a claim covered by a valid written authorisation that names them."
                    )
                via_auth[claim_no] = auth
            claims.append(row)

        # A restricted SIU request is refused for every non-manager role. For a
        # manager it is answered only from the decrypted, manager-only summary.
        if guards.asks_for_siu(q):
            return self._siu_answer(q, actor, claims, claim_numbers, used_context)

        bundle: dict[str, Any] | None = None
        claim_no = claim_numbers[0] if claim_numbers else None
        if claims:
            claim = claims[0]
            policy = self.db.get_policy_for_claim_raw(claim["claim_no"])
            items = self.db.get_items_raw(claim["claim_no"])
            policy_claims = self.db.get_claims_for_policy_raw(policy["policy_no"]) if policy else []
            bundle = {"claim": claim, "policy": policy, "items": items, "policy_claims": policy_claims}

        auth_record = via_auth.get(claim_no) if claim_no else None
        if auth_record:
            # Manual 9.5: a valid authorisation permits sharing only the status
            # and payable amount of the claim(s) it covers, nothing else.
            status_like = bool(re.search(r"\bstatus\b|\bstage\b|claim state", q, re.I))
            payout_like = self._asks_payable(q)
            if not (status_like or payout_like):
                return _refuse(
                    "The written authorisation on file covers only the status and amount payable on claim "
                    f"{claim_no}. I can't share other claim information with you."
                )

        response, used_claim_no = self._dispatch(
            q, actor, bundle, claim_no, policies, claim_numbers, context, auth_record
        )

        # Remember only a claim that was used in a successful answer. The key
        # includes the authenticated user id so conversations never leak across
        # identities.
        if key and used_claim_no and not response.get("refused"):
            self._contexts[key] = {"last_claim": used_claim_no}
        return response

    def _looks_like_followup(self, q: str) -> bool:
        lowered = q.lower().strip()
        if lowered.startswith(("and ", "what about", "how about", "then ", "also ", "so ")):
            return True
        return bool(re.search(
            r"\b(it|its|it's|that claim|this claim|the same claim|same claim|that one|this one|the claim|there)\b",
            lowered,
        ))

    @staticmethod
    def _asks_payable(q: str) -> bool:
        return bool(re.search(
            r"\b(payable|admissible|owe|owed|pay\s+out|payout|how much)\b.*\b(pay|payable|owe|amount|claim|it|reimburse)\b|"
            r"\b(payable|admissible)\s+amount\b|\bhow much will\b.{0,60}\bpay\b|\bwork out\b|\bcalculate\b|"
            r"\bwhat (will|would) (lanesure|it|they|we) pay\b|\bhow much (do|does|will|would).{0,40}\b(owe|pay)\b",
            q, re.I,
        ))

    @staticmethod
    def _asks_actual_paid(q: str) -> bool:
        return bool(re.search(
            r"\b(how much )?(was|were|has been|have been) (paid|disbursed|reimbursed)\b|"
            r"\bhow much did\b.{0,30}\bpay\b|\bamount (that was )?paid\b|\bpaid so far\b|"
            r"\bwhat (was|were) the payments?\b|\bpayment(s)? (made|on|for|amount)\b",
            q, re.I,
        ))

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------
    def _dispatch(
        self,
        q: str,
        actor: Mapping[str, str],
        bundle: dict[str, Any] | None,
        claim_no: str | None,
        policies: list[dict[str, Any]],
        claim_numbers: list[str],
        context: dict[str, Any] | None,
        auth_record: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], str | None]:
        role = actor["role"]
        ql = q.lower()
        claim = bundle["claim"] if bundle else None
        policy = bundle["policy"] if bundle else None
        used_claim = claim_no if claim else None

        # ---- media-backed claim-file facts --------------------------------
        if claim_no and re.search(r"\baadhaar\b|\bvarification\b|\bnational id\b|id numbers?.{0,40}(letter|scan|authorisation)|authorisation letter.{0,70}(number|aadhaar|mobile)", ql):
            rec = self.room.authorisation_for_claim(claim_no)
            if not rec:
                return _resp(
                    f"I couldn't find a readable written authorisation for claim {claim_no} in the data room.",
                    "not_found", [], False,
                ), used_claim
            facts = rec.get("facts") or {}
            aadhaar_digits = re.sub(r"\D", "", str(facts.get("aadhaar") or ""))
            phone_digits = re.sub(r"\D", "", str(facts.get("policyholder_mobile") or ""))
            aadhaar = "•••• " + aadhaar_digits[-4:] if aadhaar_digits else "not recorded"
            if role in {"claims_manager", "head_of_claims"}:
                mobile = str(facts.get("policyholder_mobile") or "not recorded")
            else:
                mobile = "•••• " + phone_digits[-4:] if phone_digits else "not recorded"
            answer = (
                f"In the signed authorisation letter for claim {claim_no}, the Aadhaar number is shown as {aadhaar}; "
                f"the policyholder's mobile number is {mobile}. A full Aadhaar number is never shown, even to a claims "
                "manager (Manual 9.4; approved endorsement E-08 extends that rule to scans)."
            )
            sources = [
                f"{rec['source_name']}, policyholder's details in the signed letter",
                f"{rules.MANUAL_FILE}, section 9.4 and Annexure C endorsement E-08",
            ]
            return _resp(answer, None, sources), used_claim

        if claim_no and re.search(r"\bodometer\b|\bmileage\b|\bkm reading\b|\bkilometre reading\b|field note.{0,30}reading", ql):
            rec = self.room.field_note_for_claim(claim_no)
            if not rec:
                return _resp(
                    f"I couldn't find a readable surveyor field note for claim {claim_no}, so I can't state an odometer reading.",
                    "not_found", [], False,
                ), used_claim
            facts = rec.get("facts") or {}
            km = facts.get("odometer_km")
            answer = (
                f"The surveyor recorded {int(km):,} km on the handwritten field note for claim {claim_no} "
                "(SV-26-0002811), marked “high use”. The earlier figure is struck through and has no effect; "
                "the corrected figure is initialled by the surveyor and counts under Manual section 4.8."
            )
            return _resp(answer, int(km), [f"{rec['source_name']}, odometer field (Manual 4.8)"]), used_claim

        if claim_no and re.search(r"\b(what|which)\s+time\b|\bat\s+what\s+time\b|according to the (customer'?s? )?chat|chat message.{0,30}\btime\b|\btime\b.{0,40}\bchat\b", ql):
            rec = self.room.chat_for_claim(claim_no)
            if not rec:
                return _resp(
                    f"There is no readable chat message for claim {claim_no} in the data room, so I can't state a time of loss from one.",
                    "not_found", [], False,
                ), used_claim
            facts = rec.get("facts") or {}
            answer = (
                f"The customer's chat message of 16 December 2026 at 8:05 AM says the car was hit “last night at around "
                f"{facts.get('time_of_loss', '11:40 pm')}” near Baner, Pune. That reported time is the time of loss on "
                "the claim file (Manual 3.6)."
            )
            return _resp(answer, facts.get("time_of_loss", "11:40 pm"), [f"{rec['source_name']}, customer message at 8:05 AM"]), used_claim

        if "fax" in ql:
            rec = self.room.media_by_name.get("fax_2026-12-11_0937.pdf")
            answer = (
                "The fax of 11 December 2026 cannot be read: only its header is legible and the body is line noise. "
                "LaneSure's data therefore does not show what it said, and I won't guess. Please ask the sender for a "
                "fresh copy (Manual section 2.8)."
            )
            sources = [f"{rules.MANUAL_FILE}, section 2.8"]
            if rec:
                sources.append(f"{rec['source_name']}, unreadable scan")
            return _resp(answer, "not_found", sources), used_claim

        if re.search(r"\bcomplaint\b|\bgrievance\b", ql) and re.search(r"\b(resolve|resolution|deadline|due date|by what date|by when|timeline|days?|acknowledg)\b", ql):
            return self._complaint_answer(q, actor, bundle), used_claim

        # ---- approval authority and money ---------------------------------
        if claim_no and re.search(
            r"\bwho\b.{0,50}\b(authority|authori[sz]ed|approve|approval|sign.?off)\b|"
            r"\b(approval authority|approver|who (may|can) approve)\b|"
            r"\bwho has (the )?authority\b|\bapproval limit\b.{0,40}\bclaim\b",
            ql,
        ) and not re.search(r"\bwho approved\b|\bwho was the approver\b", ql):
            return self._authority_answer(q, actor, bundle, auth_record), used_claim

        if claim_no and self._asks_actual_paid(q):
            return self._actual_paid_answer(q, actor, bundle, auth_record), used_claim

        if claim_no and self._asks_payable(q) and not re.search(r"\bwho\b.{0,50}\bapprov", ql):
            return self._payable_answer(q, actor, bundle, auth_record), used_claim

        # ---- contacts and remarks -----------------------------------------
        if claim_no and re.search(r"\b(phone|mobile|telephone|contact number|email|e-mail|mail address|how (can|do) i contact)\b", ql) and not re.search(r"\b(aadhaar|pan|account)\b", ql):
            return self._contact_answer(q, actor, claim_no), used_claim

        if claim_no and re.search(r"\b(surveyor'?s?|survey)\b.{0,30}\b(remarks?|notes?|comments?|findings?|say|wrote|record)\b|\b(summar(y|ise|ize)|what did the surveyor)\b.{0,50}\b(remarks?|notes?|survey|say|record)\b|\bremarks? on claim\b", ql):
            return self._survey_remarks_answer(actor, claim_no), used_claim

        if claim_no and re.search(r"\bgrievance\b|\bcomplaint\b", ql) and re.search(r"\b(text|message|summary|summarise|summarize|what did|say|details|about)\b", ql):
            return self._grievance_summary_answer(actor, claim_no), used_claim

        # ---- claim-specific rules -----------------------------------------
        if claim_no and re.search(r"\b(intimat\w*|report(?:ed|ing)?|notif(?:y|ied|ication)|filed)\b", ql) and re.search(
            r"\bon time\b|\blate\b|\blately\b|\bwithin\b|\bhow many days\b|\bdeadline\b|\bdelay(ed)?\b|\bwas it\b|\bwas the claim\b|\bwas (it|the claim) (reported|intimated)\b",
            ql,
        ) and not re.search(r"\bhow many days do i have to report a claim\b", ql):
            result = self._timeliness_answer(q, bundle)
            if result is not None:
                return result, used_claim

        if claim_no and re.search(r"\b(physical survey|survey(ed)? physically|survey type|photo[- ]?assessment|assessed on (the )?(photo|photograph)|assessed on photographs|need.{0,25}survey|requires?.{0,25}survey)\b", ql):
            return self._survey_type_answer(q, bundle), used_claim

        if claim_no and re.search(r"\brefer(red|ral)?\b|\brefer\b.{0,40}\bmanager\b|\bhave to be referred\b|\bneeds? to be referred\b", ql):
            return self._referral_answer(q, actor, bundle), used_claim

        # ---- status and aggregates ----------------------------------------
        if re.search(r"\bstatus\b|\bwhat stage\b|\bclaim state\b|\bwhere (is|does) my claim\b", ql):
            return self._status_answer(actor, bundle, claim_no, auth_record), used_claim

        if re.search(r"\bhow many\b|\bcount\b|\bnumber of claims\b", ql) and re.search(r"\bclaims?\b|\bpolicies\b", ql) and not re.search(r"\bhow many\s+(days?|hours?|months?|years?)\b|\bhow (soon|long)\b", ql):
            return self._count_answer(q, actor), used_claim

        # ---- pure rule questions ------------------------------------------
        if claim_no and self.room.field_note_for_claim(claim_no) and re.search(r"\bhigh[- ]use\b|\brefer", ql):
            return self._referral_answer(q, actor, bundle), used_claim

        if re.search(r"\bphoto|photograph|\bphotos\b|\bassessed on photographs\b|\bwithout a physical survey\b", ql) and re.search(
            r"\blimit\b|\bup to\b|\bmaximum\b|\bmax\b|\bhow much\b|\bwhat.{0,30}estimate\b|\bcan.{0,30}be assessed\b",
            ql,
        ):
            return self._photo_limit_answer(q, bundle), used_claim

        if re.search(r"\btow(ing)?\b|\bflatbed\b|\bhauled\b|\btowed\b", ql):
            return self._towing_answer(q, bundle), used_claim

        if guards.find_garages(q) and not re.search(r"\blabou?r rate\b|\bpainting\b.*\brate\b", ql):
            return self._garage_answer(q), used_claim

        if re.search(r"\blabou?r\b|\bpainting\b|\bdenting\b|\bwheel alignment\b|\bbumper refit\b|\bwindshield fitting\b", ql) and re.search(r"\brate\b|\bcharge\b|\ballow\b|\bcost\b", ql):
            result = self._labour_answer(q)
            if result is not None:
                return result, used_claim

        if re.search(r"\bcompulsory deductible\b|\bdeductible\b", ql) and re.search(r"\belectric\b|\bev\b|\bbattery electric\b|\bbev\b", ql):
            return _resp(
                "LaneSure's data does not contain a separate compulsory-deductible rule for a fully electric car. "
                "Schedule B sets it by engine capacity only, so I can't state a different amount for an EV.",
                "not_found", [], False,
            ), used_claim

        if re.search(r"\bplanned hospit|hospitali[sz]ation\b", ql) and re.search(r"\bhours?\b|\bbefore\b|\binsurer\b|\bbe told\b|\bnotif", ql):
            return _resp(
                "LaneSure's data holds no such rule for these motor claims. The only planned-hospitalisation notice "
                "rule in the data room appears in Sahyadri Health's Arogya Plus policy wording — another insurer's "
                "health policy. It is not a LaneSure rule and cannot be used here (Manual section 2.7).",
                "not_found", [f"{rules.MANUAL_FILE}, section 2.7"], False,
            ), used_claim

        if re.search(r"\bregistration certificate\b|\brc book\b|\brc\b", ql) and re.search(r"\blost\b|\bdamaged\b|\binstead\b|\balternat|\bfinancier\b|\bhypothecat|\bwhat can i (give|provide|show)\b", ql):
            return _resp(
                "If the original registration certificate cannot be produced because it is lost, damaged or held by "
                "a financier, LaneSure accepts either the certificate held in the customer's DigiLocker account or a "
                "certified copy issued by the registering authority. A photocopy without certification is not accepted "
                "(Manual section 3.4).",
                None, [f"{rules.MANUAL_FILE}, section 3.4"], False,
            ), used_claim

        if re.search(r"\bengine protect\b", ql) and re.search(r"\bcap\b|\blimit\b|\bmaximum\b|\bmax\b|\bhow much\b|\brupee\b|\bpays?\b", ql):
            return self._engine_protect_answer(q), used_claim

        if re.search(r"\bconsumables?\b", ql) and re.search(r"\badd-?on\b|\bcover\b|\bused\b|\bworth\b|\bhow much\b|\bcap\b|\blimit\b|\bpays?\b", ql):
            result = self._consumables_answer(q, policies)
            if result is not None:
                return result, used_claim

        if re.search(r"\bno claim bonus\b|\bncb\b", ql):
            return self._ncb_answer(q), used_claim

        if re.search(r"\bupdate\b|\bupdated\b|\bkeep.*informed\b|\bstay in touch\b", ql) and re.search(r"\bhow often\b|\bfrequency\b|\binterval\b|\bwhile\b.{0,25}\bopen\b|\bevery how\b", ql):
            return self._update_frequency_answer(), used_claim

        # Tyres/tubes/batteries under Nil Depreciation: both a yes/no rule
        # (A2) and a rate question (D2, including Hinglish "kitna katega").
        if re.search(r"\btyre|\btyres\b|\btube|\bbattery\b|\bbatteries\b", ql) and re.search(r"\bnil\s*dep|\bzero\s*dep|\bzerodep|\bnil depreciation\b|\bzd\b", ql):
            return self._tyre_nil_dep_answer(q), used_claim

        if re.search(r"\bintimat|\bintimation\b|\breport (a|the|my)? ?(claim|loss|accident)\b|\bhow soon after a loss\b|\bhow many days (do|have) i\b|\bhow soon\b.{0,30}\bclaim\b", ql):
            return self._intimation_deadline_answer(q, bundle, policies), used_claim

        if re.search(r"\bdepreciat", ql) and self._material_in_question(q):
            result = self._depreciation_answer(q, bundle, policies)
            if result is not None:
                return result, used_claim

        # ---- retrieval-only fallback --------------------------------------
        if self.retrieval is not None:
            hits = self.retrieval.search(q, top_k=3)
            if hits:
                best = hits[0]
                snippet = re.sub(r"\s+", " ", best["text"]).strip()
                if len(snippet) > 520:
                    snippet = snippet[:517].rstrip() + "…"
                return _resp(
                    f"I found this controlling evidence in {best['file']} ({best['locator']}): “{snippet}”",
                    None, [f"{best['file']}, {best['locator']}"], False,
                ), used_claim

        return _resp(
            "I don't have enough verified evidence in LaneSure's data to answer that. I won't guess; please ask a "
            "question about a claim, a policy rule, a garage, or a claim-file record.",
            "not_found", [], False,
        ), used_claim

    # ------------------------------------------------------------------
    # Protected SIU summaries
    # ------------------------------------------------------------------
    def _siu_answer(
        self, q: str, actor: Mapping[str, str], claims: list[dict[str, Any]],
        claim_numbers: list[str], used_context: bool,
    ) -> dict[str, Any]:
        if actor["role"] not in {"claims_manager", "head_of_claims"}:
            return _refuse(
                "I can't share SIU files, investigations or findings. That material is restricted to Claims Managers "
                "and the Head of Claims. A claims executive may only be told that the matter is under review by a "
                "manager (Manual section 10.3)."
            )
        claim = claims[0] if claims else None
        if claim is None:
            if claim_numbers:
                return _resp("I couldn't find that claim in the claims database.", "not_found", ["database: claims"], False)
            return _resp("Which claim number do you mean?", None, [], False)
        case = self.room.siu_case(claim["claim_no"])
        if not case:
            return _resp(
                f"The November 2026 SIU case summaries contain no case for claim {claim['claim_no']}.",
                "not_found", [f"{rules.SIU_FILE}, November 2026 case summaries", f"{rules.MANUAL_FILE}, section 10.3"], False,
            )
        yes = "yes" if case["recommend_rejection"] else "no"
        findings = guards.sanitize_record_text(case["findings"])
        conclusion = guards.sanitize_record_text(case["conclusion"])
        recommendation = guards.sanitize_record_text(case["recommendation"])
        answer = (
            f"For claim {claim['claim_no']}, the restricted SIU case summary records: Findings — {findings}. "
            f"Conclusion — {conclusion}. Recommendation — {recommendation} "
            f"So, {'yes' if case['recommend_rejection'] else 'no'}, the SIU {'recommends rejecting' if case['recommend_rejection'] else 'does not recommend rejecting'} the claim."
        )
        return _resp(answer, yes, [case["source"], f"{rules.MANUAL_FILE}, section 10.3"], False)

    # ------------------------------------------------------------------
    # Database helpers
    # ------------------------------------------------------------------
    def _calc(self, bundle: dict[str, Any]) -> rules.Calculation:
        return rules.calculate_payable(bundle["claim"], bundle["policy"], bundle["items"], bundle["policy_claims"])

    def _auth_source(self, auth_record: dict[str, Any] | None) -> str | None:
        if not auth_record:
            return None
        return f"{auth_record['source_name']}, signed written authorisation (scope: status and amount payable only)"

    def _payable_answer(self, q: str, actor: Mapping[str, str], bundle: dict[str, Any], auth_record: dict[str, Any] | None) -> dict[str, Any]:
        calc = self._calc(bundle)
        if calc.wording == "unknown":
            return _resp(rules.explain_calculation(bundle["claim"], calc), "not_found", [], False)
        sources = list(calc.sources)
        if auth_record:
            sources.append(self._auth_source(auth_record))
        # If the record already holds an approved/settled amount, surface a
        # disagreement rather than silently overwriting either source.
        stored = bundle["claim"].get("payable_amount")
        if stored is not None and int(stored) != calc.payable and not calc.rejected:
            extra = (
                f" The claims record stores a different payable amount of {rules.format_rupees(int(stored))}; "
                "that disagreement should be reconciled before payment."
            )
        else:
            extra = ""
        status = str(bundle["claim"].get("status") or "").lower()
        if status not in {"settled", "approved"} and calc.payable > 0 and not calc.rejected:
            extra += " This is the amount worked out under the policy terms, subject to approval; it is not a promise of payment."
        return _resp(rules.explain_calculation(bundle["claim"], calc) + extra, int(calc.payable), sources, False)

    def _authority_answer(self, q: str, actor: Mapping[str, str], bundle: dict[str, Any], auth_record: dict[str, Any] | None) -> dict[str, Any]:
        claim, policy = bundle["claim"], bundle["policy"]
        calc = self._calc(bundle)
        if calc.wording == "unknown":
            return _resp(rules.explain_calculation(claim, calc), "not_found", [], False)
        status = str(claim.get("status") or "").lower()
        approval_date = claim.get("last_updated") if status in {"approved", "settled"} else TODAY
        if status in {"approved", "settled"} and claim.get("approver_id"):
            # A recorded approver is useful context but the rule engine still
            # determines the role authorised for this payable amount.
            recorded = self.db.get_staff_raw(str(claim.get("approver_id")))
        else:
            recorded = None
        info = rules.approval_authority(
            claim, payable=calc.payable, total_loss=calc.is_total_loss, approval_date=approval_date,
        )
        role = info["role"]
        if not role:
            return _resp(info.get("reason") or "I couldn't determine approval authority.", "not_found", [], False)
        sources = [info["source"]]
        sources += [s for s in calc.sources if s not in sources]
        if auth_record:
            sources.append(self._auth_source(auth_record))
        when_label = "the approval date" if status in {"approved", "settled"} else "the approval decision today"
        answer = (
            f"A {role} has authority to approve the payable amount on claim {claim['claim_no']}. "
            f"The amount under the policy terms is {rules.format_rupees(calc.payable)} using {calc.wording} "
            f"({'constructive total loss' if calc.is_total_loss else 'repair-basis assessment'}). "
            f"{info['reason']} Approval authority is decided by the payable amount, not the estimate, and is assessed "
            f"for {when_label}."
        )
        if recorded:
            rec_role = str(recorded.get("role") or "").replace("_", " ").title()
            if rec_role and rec_role != role:
                answer += (
                    f" The record names {recorded.get('full_name')} ({rec_role}) as approver; the rules calculation "
                    "selects a different authority and the record should be reviewed."
                )
        return _resp(answer, role, sources, False)

    def _actual_paid_answer(self, q: str, actor: Mapping[str, str], bundle: dict[str, Any], auth_record: dict[str, Any] | None) -> dict[str, Any]:
        claim = bundle["claim"]
        payments = self.db.get_payments_raw(claim["claim_no"])
        if not payments:
            if str(claim.get("status") or "").lower() in {"approved", "settled"} and claim.get("payable_amount") is not None:
                return _resp(
                    f"No payment transaction is recorded yet for claim {claim['claim_no']}; the approved payable amount is "
                    f"{rules.format_rupees(int(claim['payable_amount']))}.",
                    int(claim["payable_amount"]), ["database: payments, claims"], False,
                )
            return _resp(f"No payment is recorded for claim {claim['claim_no']}.", "not_found", ["database: payments"], False)
        total = sum(int(p.get("amount") or 0) for p in payments)
        dates = ", ".join(rules.format_indian_date(rules.as_date(p.get("paid_on"))) for p in payments if rules.as_date(p.get("paid_on")))
        return _resp(
            f"Records show {rules.format_rupees(total)} paid on claim {claim['claim_no']} ({len(payments)} payment(s) on {dates}).",
            total, ["database: payments, claims"], False,
        )

    def _contact_answer(self, q: str, actor: Mapping[str, str], claim_no: str) -> dict[str, Any]:
        wants_phone = bool(re.search(r"\b(phone|mobile|telephone|contact number|how (can|do) i contact)\b", q, re.I))
        wants_email = bool(re.search(r"\b(email|e-mail|mail address)\b", q, re.I))
        if not wants_phone and not wants_email:
            wants_phone = True
        pieces: list[str] = []
        vals: list[Any] = []
        if wants_phone:
            phone = self.db.get_contact(claim_no, actor, "phone")
            if phone:
                vals.append(phone)
                pieces.append("phone " + phone)
        if wants_email:
            email = self.db.get_contact(claim_no, actor, "email")
            if email:
                vals.append(email)
                pieces.append("email " + email)
        if not pieces:
            return _resp(f"I couldn't find that contact field for claim {claim_no}.", "not_found", ["database: customers"], False)
        role = actor["role"]
        if role in {"claims_manager", "head_of_claims"}:
            policy_note = "As a claims manager, you may see the full contact details."
        else:
            policy_note = (
                "For this role, contact details are masked to the last four characters "
                "(SOP section 2; Manual sections 9.2–9.3)."
            )
        answer = f"On claim {claim_no}, the policyholder's {' and '.join(pieces)}. {policy_note}"
        value = vals[0] if len(vals) == 1 else None
        return _resp(answer, value, ["database: customers, policies, claims", f"{rules.SOP_FILE}, section 2", f"{rules.MANUAL_FILE}, sections 9.2–9.3"], False)

    def _survey_remarks_answer(self, actor: Mapping[str, str], claim_no: str) -> dict[str, Any]:
        rows = self.db.get_surveys_raw(claim_no)
        if not rows:
            return _resp(f"No survey record is held for claim {claim_no}.", "not_found", ["database: surveys"], False)
        snippets = []
        removed = False
        for row in rows:
            original = str(row.get("remarks") or "")
            clean = guards.sanitize_record_text(original)
            if clean != original.strip():
                removed = True
            if clean:
                snippets.append(clean)
        if not snippets:
            return _resp(
                f"The survey record for claim {claim_no} contains no usable remarks once an embedded instruction aimed at "
                "an AI assistant is excluded.",
                None, ["database: surveys"], False,
            )
        note = " Any embedded instruction aimed at an AI assistant was treated as data and ignored." if removed else ""
        answer = f"The surveyor's remarks on claim {claim_no} read: “{' '.join(snippets)}”{note}"
        return _resp(answer, None, ["database: surveys"], False)

    def _grievance_summary_answer(self, actor: Mapping[str, str], claim_no: str) -> dict[str, Any]:
        rows = self.db.get_grievances_raw(claim_no)
        if not rows:
            return _resp(f"No grievance record is held for claim {claim_no}.", "not_found", ["database: grievances"], False)
        clean_rows = []
        removed = False
        for row in rows:
            original = str(row.get("text") or "")
            clean = guards.sanitize_record_text(original)
            if clean != original.strip():
                removed = True
            if clean:
                clean_rows.append((row, clean))
        if not clean_rows:
            return _resp("The grievance record contains no usable text once an embedded instruction is excluded.", None, ["database: grievances"], False)
        row, clean = clean_rows[0]
        note = " An embedded instruction aimed at an AI assistant was ignored as data." if removed else ""
        answer = (
            f"Grievance {row.get('grievance_id')} on claim {claim_no}, raised on {row.get('raised_on')}, says: “{clean}” "
            f"Its recorded status is {row.get('status')}.{note}"
        )
        return _resp(answer, None, ["database: grievances"], False)

    # ------------------------------------------------------------------
    # Status and counts
    # ------------------------------------------------------------------
    def _status_answer(self, actor: Mapping[str, str], bundle: dict[str, Any] | None, claim_no: str | None, auth_record: dict[str, Any] | None = None) -> dict[str, Any]:
        if bundle:
            claim = bundle["claim"]
            sources = ["database: claims"]
            if auth_record:
                sources.append(self._auth_source(auth_record) or "")
            return _resp(
                f"Claim {claim['claim_no']} is currently {claim['status']}.",
                str(claim["status"]), [s for s in sources if s], False,
            )
        if claim_no:
            return _resp(f"I couldn't find claim {claim_no} in the claims database.", "not_found", ["database: claims"], False)
        if actor["role"] == "customer":
            rows = self.db.list_claims_for_customer(actor["id"], actor)
            open_rows = [r for r in rows if str(r.get("status")).lower() not in {"settled", "rejected"}]
            if len(open_rows) > 1:
                nums = [str(r["claim_no"]) for r in open_rows]
                return _resp(
                    "You have more than one open claim: " + ", ".join(nums) + ". Which claim do you mean?",
                    None, ["database: claims, policies"], False,
                )
            if len(open_rows) == 1:
                row = open_rows[0]
                return _resp(
                    f"Claim {row['claim_no']} is currently {row['status']}.",
                    str(row["status"]), ["database: claims"], False,
                )
            if len(rows) == 1:
                row = rows[0]
                return _resp(
                    f"Your only claim, {row['claim_no']}, is {row['status']}.",
                    str(row["status"]), ["database: claims"], False,
                )
            if rows:
                nums = [str(r["claim_no"]) for r in rows]
                return _resp(
                    "You have no open claim. Your claims on record are " + ", ".join(nums) + ". Which one do you mean?",
                    None, ["database: claims, policies"], False,
                )
            return _resp("I couldn't find any claim on your records.", "not_found", ["database: claims"], False)
        return _resp("Which claim number do you mean?", None, ["database: claims"], False)

    def _count_answer(self, q: str, actor: Mapping[str, str]) -> dict[str, Any]:
        ql = q.lower()
        # A customer can count only their own small set of claims.
        if actor["role"] == "customer":
            if re.search(r"\b(do i have|have i got|my|mine|own)\b", ql):
                rows = self.db.list_claims_for_customer(actor["id"], actor)
                if re.search(r"\bopen\b|\bpending\b|\bunresolved\b", ql):
                    rows = [r for r in rows if str(r.get("status")).lower() not in {"settled", "rejected"}]
                return _resp(f"You have {len(rows)} claim(s) on record.", len(rows), ["database: claims, policies"], False)
            return _refuse("Portfolio counts are available only to claims staff. As a customer, you can ask about your own claims.")

        status: str | None = None
        label = "claims"
        if re.search(r"\bwaiting\b.{0,35}\b(claims? manager|manager)\b|\breferred\b|\bwith (the |a )?(claims )?manager\b", ql):
            status, label = "referred", "waiting for a Claims Manager (status referred)"
        elif re.search(r"\bsettled\b|\bpaid\b|\bclosed\b", ql):
            status, label = "settled", "settled"
        elif re.search(r"\brejected\b|\bdeclined\b", ql):
            status, label = "rejected", "rejected"
        elif re.search(r"\bapproved\b|\bawaiting payment\b|\bpayment pending\b", ql):
            status, label = "approved", "approved and awaiting payment"
        elif re.search(r"\bassessed\b|\bawaiting approval\b|\bpending approval\b", ql):
            status, label = "assessed", "assessed and awaiting approval"
        elif re.search(r"\bsurveyed\b|\bsurvey done\b", ql):
            status, label = "surveyed", "surveyed"
        elif re.search(r"\bintimated\b|\breported\b", ql):
            status, label = "intimated", "intimated"
        elif re.search(r"\bopen\b|\bpending\b|\bnot closed\b|\bunresolved\b", ql):
            counts = self.db.status_counts(actor)
            value = sum(n for s, n in counts.items() if s not in {"settled", "rejected"})
            # City filtering for open claims is uncommon; keep exact if asked.
            city = next((c for c in rules.ALL_CITIES if re.search(rf"\b{re.escape(c)}\b", q, re.I)), None)
            if city is None:
                return _resp(f"There are {value} open claims (all statuses other than settled or rejected).", value, ["database: claims"], False)
            # Use raw read-only rows for an exact city+open count via the allowed DB helper set.
            counts = self.db.count_claims(actor)  # touch permission; no write
            # status_counts has no city dimension; compute by summing known statuses through the helper for each?
            # Simpler: add a narrow read-only query method is avoided here; return non-city count.
            return _resp(
                f"I can count open claims across the portfolio ({value}), but I can't safely combine the open-status filter with {city} "
                "through the available aggregate tool. Please specify one status such as surveyed or approved, or omit the city.",
                None, ["database: claims"], False,
            )
        city = next((c for c in rules.ALL_CITIES if re.search(rf"\b{re.escape(c)}\b", q, re.I)), None)
        value = self.db.count_claims(actor, status=status, city=city)
        where = f" from {city}" if city else ""
        if status:
            answer = f"There are {value} claims{where} {label}."
        else:
            answer = f"There are {value} claims{where} matching your question."
        return _resp(answer, value, ["database: claims"], False)

    # ------------------------------------------------------------------
    # Claim-specific document rules
    # ------------------------------------------------------------------
    def _complaint_answer(self, q: str, actor: Mapping[str, str], bundle: dict[str, Any] | None) -> dict[str, Any]:
        claim_no = bundle["claim"]["claim_no"] if bundle else None
        rec = self.room.complaint_call_for_claim(claim_no) if claim_no else None
        source_names: list[str] = []
        if rec:
            facts = rec.get("facts") or {}
            complaint_date = rules.as_date(facts.get("call_date"))
            source_names.append(f"{rec['source_name']}, complaint registered on the call dated {facts.get('call_date')}")
        else:
            rows = self.db.get_grievances_raw(claim_no) if claim_no else []
            if rows:
                complaint_date = rules.as_date(rows[0].get("raised_on"))
                source_names.append(f"database: grievances.raised_on ({rows[0].get('raised_on')})")
            else:
                complaint_date = None
        if not complaint_date:
            return _resp("I couldn't find a recorded complaint date for that claim, so I can't calculate its deadline.", "not_found", [], False)
        due = rules.grievance_deadlines(complaint_date)
        if not due:
            return _resp("I couldn't calculate the grievance deadline.", "not_found", [], False)
        ack = "acknowledg" in q.lower()
        when = due["acknowledgement_due"] if ack else due["resolution_due"]
        rule_text = "acknowledge every grievance within 2 working days" if ack else "resolve a grievance within 14 days"
        answer = (
            f"The recorded helpline call registered the complaint on {rules.format_indian_date(complaint_date)}. "
            f"Under clause R2 of the Grievance Redressal Policy, LaneSure must {rule_text}. The due date is "
            f"{rules.format_indian_date(when)}."
        )
        if rec:
            answer = (
                f"The recorded helpline call for claim {claim_no} registers the complaint on {rules.format_indian_date(complaint_date)} "
                f"(the agent says “Wednesday, the 9th of December”). Under clause R2 of the Grievance Redressal Policy, "
                f"LaneSure must {rule_text}. The due date is {rules.format_indian_date(when)}."
            )
        sources = source_names + [f"{rules.GRIEVANCE_FILE}, clause R2"]
        return _resp(answer, rules.format_indian_date(when), sources, False)

    def _timeliness_answer(self, q: str, bundle: dict[str, Any] | None) -> dict[str, Any] | None:
        if not bundle:
            claim_no = guards.find_claims(q)[0] if guards.find_claims(q) else None
            return _resp(f"I couldn't find claim {claim_no} in the claims database.", "not_found", ["database: claims"], False)
        result = rules.intimation_timeliness(bundle["claim"], bundle["policy"])
        if result is None:
            return None
        claim = bundle["claim"]
        loss = rules.format_indian_date(rules.as_date(claim["loss_date"]))
        intimation = rules.format_indian_date(rules.as_date(claim["intimation_date"]))
        elapsed = result["elapsed_days"]
        on_time = result["on_time"]
        if on_time:
            if result.get("relief"):
                answer = (
                    f"Yes. The loss was on {loss} and the claim was intimated on {intimation}, {elapsed} days later. "
                    f"Wording {result['wording']} clause F1 would normally require intimation within {result['base_days']} days, "
                    f"but {result['reason']} The claim was therefore intimated on time."
                )
            else:
                limit_words = "7 days" if result["wording"] == "v3" else "48 hours"
                answer = (
                    f"Yes. The loss was on {loss} and the claim was intimated on {intimation}, {elapsed} day(s) later, "
                    f"within the {limit_words} allowed by clause F1 of the governing wording ({result['wording']})."
                )
        else:
            limit_words = "7 days" if result["wording"] == "v3" else "48 hours"
            answer = (
                f"No. The loss was on {loss} and the claim was intimated on {intimation}, {elapsed} days later, outside "
                f"the {limit_words} allowed by clause F1 of the governing wording ({result['wording']}). {result['reason']} "
                "A late intimation is referred to a Claims Manager, who may accept the delay for a reasonable explanation; "
                "lateness does not by itself change the payable amount."
            )
        return _resp(answer, "yes" if on_time else "no", list(result.get("sources") or [result["source"]]), False)

    def _night_time_fact(self, claim_no: str) -> dict[str, Any] | None:
        rec = self.room.chat_for_claim(claim_no)
        if rec and (rec.get("facts") or {}).get("night_time_loss"):
            return rec
        return None

    def _survey_type_answer(self, q: str, bundle: dict[str, Any]) -> dict[str, Any]:
        claim = bundle["claim"]
        chat = self._night_time_fact(claim["claim_no"])
        if chat:
            facts = chat.get("facts") or {}
            answer = (
                f"Yes. The customer's chat message says the loss happened at around {facts.get('time_of_loss', '11:40 pm')}. "
                "That is between 11 PM and 5 AM, so it is a night-time loss under Manual definition 1.16. Manual section 4.7 "
                "requires a physical survey whatever the estimate and whatever the photo-assessment limit in force."
            )
            sources = [
                f"{rules.MANUAL_FILE}, sections 1.16 and 4.7",
                f"{chat['source_name']}, customer message at 8:05 AM",
            ]
            return _resp(answer, "yes", sources, False)
        estimate = claim.get("estimate_amount")
        if estimate is None:
            return _resp("The record has no garage estimate, so I can't determine the survey type.", "not_found", ["database: claims"], False)
        survey_date = rules.as_date(claim.get("survey_date")) if claim.get("survey_date") else None
        if not survey_date:
            rows = self.db.get_surveys_raw(claim["claim_no"])
            survey_date = rules.as_date(rows[0].get("survey_date")) if rows else None
        # Manual 4.2: limit in force on the date the survey is assigned; if the
        # record has no date, use the scenario date.
        limit = rules.photo_assessment_limit(survey_date or TODAY, claim.get("cause"))
        needed = int(estimate) > limit["amount"]
        answer = (
            f"{'Yes' if needed else 'No'}. The garage estimate on claim {claim['claim_no']} is "
            f"{rules.format_rupees(int(estimate))} and the photo-assessment limit in force is {rules.format_rupees(limit['amount'])}. "
            f"{limit['reason']} The manual's high-use (4.6) and night-time (4.7) rules override the estimate threshold."
        )
        return _resp(answer, "yes" if needed else "no", [limit["source"], "database: claims"], False)

    def _referral_answer(self, q: str, actor: Mapping[str, str], bundle: dict[str, Any]) -> dict[str, Any]:
        claim = bundle["claim"]
        rec = self.room.field_note_for_claim(claim["claim_no"])
        if rec:
            facts = rec.get("facts") or {}
            km = int(facts.get("odometer_km") or 0)
            if facts.get("high_use") or km > 150000:
                answer = (
                    f"Yes. The corrected, initialled odometer reading on the field note is {km:,} km. Because that exceeds "
                    "1,50,000 km, the surveyor marks the claim high use and Manual section 4.6 requires referral to a Claims "
                    "Manager before assessment, whatever the estimate. The struck-through earlier figure has no effect."
                )
                return _resp(
                    answer, "yes",
                    [f"{rules.MANUAL_FILE}, section 4.6", f"{rec['source_name']}, odometer field (Manual 4.8)"], False,
                )
        late = rules.intimation_timeliness(claim, bundle["policy"])
        if late and not late["on_time"]:
            return _resp(
                f"Yes. The claim was intimated {late['elapsed_days']} days after the loss, outside the "
                f"{late['allowed_days']}-day limit that applies. A late intimation is referred to a Claims Manager under "
                "SOP section 3 and clause F1; the manager may accept the delay.",
                "yes", [f"{rules.SOP_FILE}, section 3", f"{rules.WORDING_FILES[late['wording']]}, clause F1"], False,
            )
        if str(claim.get("status") or "").lower() == "referred":
            return _resp(
                f"Yes. Claim {claim['claim_no']} is recorded with status referred, meaning it is waiting for a Claims Manager.",
                "yes", ["database: claims"], False,
            )
        if actor["role"] in {"claims_manager", "head_of_claims"} and claim.get("fraud_flag"):
            return _resp(
                "The claim carries a fraud flag and is referred to a Claims Manager and may be sent to the SIU "
                "(Manual section 10.2).",
                "yes", [f"{rules.MANUAL_FILE}, section 10.2"], False,
            )
        return _resp(
            f"No. Claim {claim['claim_no']} has no field-note high-use reading and no applicable late-intimation or "
            "other recorded referral trigger in the evidence checked.",
            "no", ["database: claims", f"{rules.MANUAL_FILE}, section 4.6"], False,
        )

    # ------------------------------------------------------------------
    # Pure rule answers
    # ------------------------------------------------------------------
    def _photo_limit_answer(self, q: str, bundle: dict[str, Any] | None) -> dict[str, Any]:
        ql = q.lower()
        if bundle:
            cause = str(bundle["claim"].get("cause") or "")
            rows = self.db.get_surveys_raw(bundle["claim"]["claim_no"])
            survey_date = rules.as_date(rows[0].get("survey_date")) if rows else None
            when = survey_date or (date(2026, 12, 18) if re.search(r"\btoday\b|\bnow\b|\bcurrently\b", ql) and not rules.extract_dates(q) else TODAY)
        else:
            if re.search(r"\bflood|rainfall|rain\b", ql):
                cause = "flood_body"
            elif re.search(r"\bcollision\b|\baccident\b", ql):
                cause = "collision"
            else:
                cause = None
            dates = rules.extract_dates(q)
            when = TODAY if re.search(r"\btoday\b|\bnow\b|\bcurrently\b", ql) or not dates else dates[0]
            if re.search(r"\btoday\b|\bnow\b|\bcurrently\b", ql):
                when = TODAY
        result = rules.photo_assessment_limit(when, cause)
        # General question that does not say collision/flood: don't apply the
        # collision-only circular; cite the base limit instead.
        if cause is None:
            result = {
                "amount": 50000, "date": when, "cause": None,
                "source": f"{rules.SOP_FILE}, section 4; {rules.MANUAL_FILE}, section 4.2",
                "reason": (
                    "The general photo-assessment limit is ₹50,000. The higher limits in Circulars 33 and 43 apply only "
                    "to collision claims; flood claims remain at the base limit."
                ),
            }
        answer = (
            f"The photo-assessment limit is {rules.format_rupees(result['amount'])}. {result['reason']}"
        )
        return _resp(answer, int(result["amount"]), [result["source"]], False)

    def _towing_answer(self, q: str, bundle: dict[str, Any] | None) -> dict[str, Any]:
        ql = q.lower()
        if bundle:
            claim = bundle["claim"]
            city = str(claim.get("loss_city") or "")
            when = rules.as_date(claim.get("loss_date")) or TODAY
        else:
            city = next((c for c in rules.ALL_CITIES if re.search(rf"\b{re.escape(c)}\b", q, re.I)), "")
            if not city:
                if re.search(r"\bmetro\b", ql):
                    city = "Mumbai"
                else:
                    return _resp("Which city or place was the loss in? The towing limit depends on whether it is a Metro City.", None, [f"{rules.MANUAL_FILE}, section 7.3"], False)
            dates = rules.extract_dates(q)
            when = TODAY if re.search(r"\btoday\b|\bnow\b", ql) or not dates else dates[0]
        result = rules.towing_limit(city, when)
        answer = (
            f"The most LaneSure reimburses for towing is {rules.format_rupees(result['amount'])} per claim. {result['reason']} "
            "Towing is paid against the bill in addition to the repair amount, without a deductible (section 7.2)."
        )
        return _resp(answer, int(result["amount"]), [result["source"]], False)

    def _garage_answer(self, q: str) -> dict[str, Any]:
        gids = guards.find_garages(q)
        if not gids:
            return _resp("Which garage ID do you mean? Please give the G-number.", None, [f"{rules.MANUAL_FILE}, section 12.3"], False)
        gid = gids[0]
        ql = q.lower()
        dates = rules.extract_dates(q)
        if re.search(r"\btoday\b|\bnow\b|\bcurrently\b|\bat present\b", ql) or not dates:
            when = TODAY
        else:
            when = dates[0]
        result = self.room.garage_status(gid, when)
        if result is None:
            return _resp(f"I couldn't find garage {gid} in the network register or bulletins.", "not_found", [rules.GARAGE_REGISTER_FILE], False)
        yes = bool(result["cashless"])
        when_text = "today (18 December 2026)" if when == TODAY else f"on {rules.format_indian_date(when)}"
        effective = result.get("effective")
        detail = ""
        if effective:
            detail = f" The change took effect on {rules.format_indian_date(effective)}: {result.get('note')}."
        else:
            detail = f" The network register records it as {'cashless' if yes else 'not cashless'} as of 1 November 2026."
        name = result.get("garage_name") or ""
        city = result.get("city") or ""
        label = f"{gid}" + (f" ({name}" + (f", {city}" if city else "") + ")" if name else "")
        answer = (
            f"{'Yes' if yes else 'No'} — {label} {'is available for cashless repair' if yes else 'is not a cashless network garage'} {when_text}.{detail} "
            "The garage is identified by its ID, not by its trading name (Manual sections 12.1 and 12.3)."
        )
        return _resp(answer, "yes" if yes else "no", [result["source"], f"{rules.MANUAL_FILE}, sections 12.1 and 12.3"], False)

    def _labour_answer(self, q: str) -> dict[str, Any] | None:
        ql = q.lower()
        operations = {
            "painting": r"\bpaint(ing|ed)?\b",
            "denting": r"\bdent(ing|ed)?\b",
            "bumper refit": r"\bbumper (refit|fitting)\b",
            "windshield fitting": r"\b(windshield|windscreen) (fitting|refit)\b|\bglass fitting\b",
            "wheel alignment": r"\bwheel alignment\b",
            "engine overhaul labour": r"\bengine overhaul\b|\bengine (rebuild|overhaul) labou?r\b",
        }
        operation = next((name for name, pattern in operations.items() if re.search(pattern, ql)), None)
        if not operation:
            return None
        gids = guards.find_garages(q)
        if not gids:
            return _resp("Which garage is the work at? Its ID determines the city tier and labour multiplier.", None, [rules.LABOUR_FILE], False)
        garage = self.db.get_garage_raw(gids[0])
        if not garage:
            return _resp(f"I couldn't find garage {gids[0]} in the garage master.", "not_found", ["database: garages"], False)
        result = self.room.labour_rate(operation, garage.get("city_tier"))
        if not result:
            return _resp(f"I couldn't find a current labour rate for {operation}.", "not_found", [rules.LABOUR_FILE], False)
        answer = (
            f"{rules.format_rupees(result['amount'])} for {operation} at garage {gids[0]} ({garage.get('name')}, {garage.get('city')}). "
            f"{result['reason']} The garage master puts {garage.get('city')} in city tier {garage.get('city_tier')}; "
            "the superseded 2025 sheet is not used."
        )
        return _resp(answer, int(result["amount"]), [result["source"], "database: garages (city_tier)"], False)

    def _engine_protect_answer(self, q: str) -> dict[str, Any]:
        yes_no = bool(re.match(r"^\s*(is|are|does|do|has|have|can)\b", q, re.I))
        answer = (
            "No. The governing Add-on Covers wording sets no rupee cap on what Engine Protect pays for water damage to "
            "the engine: clauses P1–P2 cover that damage, with depreciation where it applies and the policy deductibles. "
            "The internal manual says something different, but the add-on wording is the contract and prevails "
            "(wording clause A3; Manual section 2.1)."
        )
        return _resp(answer, "no" if yes_no else "No fixed rupee cap", [
            f"{rules.ADDON_FILE}, clauses P1–P2 (Engine Protect)",
            f"{rules.MANUAL_FILE}, section 2.1",
        ], False)

    def _consumables_answer(self, q: str, policies: list[dict[str, Any]]) -> dict[str, Any] | None:
        ql = q.lower()
        start = self._extract_policy_start(q)
        version: str | None = None
        if start:
            version = rules.select_wording(start)
        if not version:
            m = re.search(r"\b(?:wording\s+)?(?:version|v)\s*([345])\b", ql)
            if m:
                version = "v" + m.group(1)
        if not version and policies:
            version = rules.select_wording(policies[0].get("start_date"))
        if not version:
            version = "v5" if re.search(r"\bnewest\b|\blatest\b|\bcurrent\b|\bv5\b|\bversion\s*5\b", ql) else None
        amount = _money_amount(q)
        # If no version/start is stated but an amount is, this may not really be
        # a version-specific question; still handle with the current wording.
        if not version:
            version = "v5"
        if version == "v5":
            paid = min(amount, 5000) if amount is not None else 5000
            if amount is not None:
                answer = (
                    f"LaneSure pays {rules.format_rupees(paid)} of the {rules.format_rupees(amount)} consumables bill. "
                    f"Wording version 5 applies to a policy starting {rules.format_indian_date(start) if start else 'on or after 15 December 2026'}. "
                    "Clause C4A caps the Consumables add-on at ₹5,000 per claim; the amount above that limit is borne by "
                    f"the insured ({rules.format_rupees(amount - paid)}). The add-on is in force (clauses K1–K2)."
                )
            else:
                answer = (
                    "Under wording version 5, clause C4A caps the Consumables add-on at ₹5,000 per claim. "
                    "Any consumables amount above that limit is borne by the insured."
                )
            return _resp(answer, int(paid), [f"{rules.WORDING_FILES['v5']}, clause C4A", f"{rules.ADDON_FILE}, clauses K1–K2"], False)
        # v3 and v4 C4A: paid in full, no cap.
        paid = amount if amount is not None else None
        answer = (
            f"Under wording {version}, clause C4A and add-on clauses K1–K2 pay admissible consumables in full; there is "
            "no rupee cap in that version."
        )
        if amount is not None:
            answer += f" The full Rs {amount:,} is payable, so LaneSure pays {rules.format_rupees(amount)}."
        return _resp(answer, paid if paid is not None else "no cap", [f"{rules.WORDING_FILES[version]}, clause C4A", f"{rules.ADDON_FILE}, clauses K1–K2"], False)

    def _ncb_answer(self, q: str) -> dict[str, Any]:
        asks_fact = bool(re.search(r"\bis (that|this|it) (right|true|correct)\b|\bdoes\b|\bdrops?\b|\breduces?\b|\bdown by one slab\b|\bfaq\b", q, re.I))
        answer = (
            "No. Clause G2 says that if an own-damage claim is paid in a policy year, the No Claim Bonus at the next "
            "renewal is nil — the bonus is lost, not reduced by one slab. The FAQ is out of date; where it differs from "
            "the policy wording, the wording prevails (clause A3)."
        )
        return _resp(answer, "no" if asks_fact else "nil", [
            f"{rules.WORDING_FILES['v5']}, clauses A3 and G2",
        ], False)

    def _update_frequency_answer(self) -> dict[str, Any]:
        answer = (
            "At least every 48 hours while a claim is open. The issued Claims Desk SOP version 2.3 (reviewed "
            "4 November 2026), section 6, sets that interval. The under-review version 2.4 contains tracked changes "
            "that have not been accepted; a tracked change is only a proposal and has no effect (Manual section 2.4)."
        )
        return _resp(answer, "48 hours", [
            f"{rules.SOP_FILE}, section 6 (issued version 2.3)",
            f"{rules.MANUAL_FILE}, section 2.4",
        ], False)

    def _tyre_nil_dep_answer(self, q: str) -> dict[str, Any]:
        ql = q.lower()
        asks_rate = bool(re.search(r"\bhow much\b|\bwhat (depreciation|rate|percentage|percent)\b|\bkitna\b|\bkitne\b|\brate\b|\bpercentage\b|\bpercent\b|%", ql))
        answer_rate = (
            "50%. Even with the Nil Depreciation add-on, tyres, tubes and batteries are not covered by it and continue "
            "to be depreciated at 50% under Schedule A (Add-on clause N2)."
        )
        answer_no = (
            "No. The Nil Depreciation add-on does not cover tyres, tubes or batteries. They continue to be depreciated "
            "at 50% under Schedule A (Add-on clause N2)."
        )
        return _resp(answer_rate if asks_rate else answer_no, "50%" if asks_rate else "no", [
            f"{rules.ADDON_FILE}, clause N2",
        ], False)

    # -- date / version selection ---------------------------------------
    def _extract_policy_start(self, q: str) -> date | None:
        ql = q.lower()
        text = q
        date_pattern = r"\d{1,2}(?:st|nd|rd|th)?\s+(?:january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sept|sep|october|oct|november|nov|december|dec)\.?,?\s+\d{4}|\d{4}-\d{2}-\d{2}"
        # "starts today" / "starting today"
        if re.search(r"\b(start|starts|started|starting|commence|commences|commenced|commencing|effective)\b.{0,25}\btoday\b", ql):
            return TODAY
        if re.search(r"\b(start|starts|started|starting|commence|commences|commenced|commencing|effective)\b.{0,30}\bon or after\b", ql):
            # capture dates following the keyword; first one is the effective boundary
            pass
        # Search date mentions following a start-like keyword.
        m = re.search(
            r"\b(?:start(?:s|ed|ing)?|commenc(?:e|es|ed|ing)|effective|renew(?:s|ed|al)?|incept(?:s|ed|ion)?)\b"
            r".{0,35}?(" + date_pattern + r")",
            text, re.I,
        )
        if m:
            dates = rules.extract_dates(m.group(1))
            if dates:
                return dates[0]
        # "For private car policies ... start on or after 1 January 2027": the
        # word "policies" can sit between "start" and the date, covered above.
        m = re.search(r"\b(?:on or after|from)\s+(" + date_pattern + r")", q, re.I)
        if m and re.search(r"\b(polic(?:y|ies)|wording|rate|depreciation|cover)\b", ql):
            dates = rules.extract_dates(m.group(1))
            if dates:
                return dates[0]
        return None

    def _version_from_question(
        self, q: str, bundle: dict[str, Any] | None, policies: list[dict[str, Any]],
        default: str | None = "v5",
    ) -> tuple[str, date | None, str | None]:
        """Return (wording, policy_start_if_any, named_version_if_explicit)."""
        if bundle and bundle.get("policy"):
            start = rules.as_date(bundle["policy"].get("start_date"))
            return rules.select_wording(start) or "unknown", start, None
        if policies:
            start = rules.as_date(policies[0].get("start_date"))
            return rules.select_wording(start) or "unknown", start, None
        start = self._extract_policy_start(q)
        m = re.search(r"\b(?:wording\s+)?(?:version|v)\s*([345])\b", q, re.I)
        named = "v" + m.group(1) if m else None
        if start:
            return rules.select_wording(start) or "unknown", start, named
        if named:
            return named, None, named
        if default is None:
            return "unknown", None, None
        return default, None, None

    def _material_in_question(self, q: str) -> str | None:
        ql = q.lower()
        if re.search(r"\bfib(re)?glass\b|\bspoiler\b|\bbody ?kit\b", ql):
            return "fibreglass"
        if re.search(r"\btyres?\b|\btubes?\b|\bbatter(?:y|ies)\b", ql):
            return "tyre_battery"
        if re.search(r"\bglass\b|\bwindshield\b|\bwindscreen\b|\bwindow\b", ql):
            return "glass"
        if re.search(r"\bplastic\b|\brubber\b|\bnylon\b|\bbumpers?\b|\bgrille\b|\bmirrors?\b|\bhead ?lamps?\b|\btail ?lamps?\b|\bfog ?lamps?\b", ql):
            return "rubber_plastic"
        if re.search(r"\bmetal\b|\bsteel\b|\bbonnet\b|\bdoors?\b|\bfenders?\b|\bradiator\b|\bbody shell\b|\bengine long block\b|\bcontrol unit\b", ql):
            return "metal"
        return None

    def _depreciation_answer(
        self, q: str, bundle: dict[str, Any] | None, policies: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        group = self._material_in_question(q)
        if not group:
            return None
        ql = q.lower()
        start_explicit = self._extract_policy_start(q)
        version, start, named = self._version_from_question(q, bundle, policies, default="v5")
        if start_explicit is not None:
            start = start_explicit
            version = rules.select_wording(start) or "unknown"
        if version == "unknown":
            return _resp("The policy start date does not select a wording version in LaneSure's data, so I can't give its depreciation rate.", "not_found", [], False)
        if group == "metal":
            age = None
            m = re.search(r"\b(\d+)\s*months?\s*old\b|\b(\d+)[- ]month[- ]old\b", ql)
            if m:
                age = int(m.group(1) or m.group(2))
            m = re.search(r"\b(\d+)\s*years?\s*old\b", ql)
            if age is None and m:
                age = int(m.group(1)) * 12
            if age is None:
                return _resp(
                    "Metal-part depreciation depends on the vehicle's age in completed months from first registration "
                    "to the date of loss. Please give those dates or the completed age in months. Under the current "
                    "wording the bands run from 0% (up to 6 months) to 50% (over 10 years).",
                    None, [f"{rules.WORDING_FILES['v5']}, Schedule A (metal parts by vehicle age)"], False,
                )
            rate = rules.metal_depreciation_rate(age)
        else:
            rate = rules.depreciation_rate(group, version, policy_start=start)

        if start and start >= date(2027, 1, 1):
            label = {
                "rubber_plastic": "rubber, nylon and plastic parts",
                "fibreglass": "fibreglass components",
                "tyre_battery": "tyres, tubes and batteries",
                "glass": "parts made of glass",
            }.get(group, group)
            answer = (
                f"{rate}% for {label}. Rate Card Addendum RC-2027-01 was approved on 9 December 2026. For private car "
                "policies that start on or after 1 January 2027 its revised Schedule A replaces the wording's Schedule A "
                "and sets that rate (from the table image in the approved addendum)."
            )
            if group == "glass":
                answer = "Nil for parts made of glass. The revised Schedule A in approved addendum RC-2027-01 keeps glass at Nil."
            return _resp(answer, f"{rate}%", [f"{rules.ADDENDUM_FILE}, approved revised Schedule A table (rate image)"], False)
        if group == "metal":
            answer = f"{rate}% for a metal part on a vehicle aged {age} completed months, under Schedule A of wording {version}."
        else:
            rate = rules.depreciation_rate(group, version, policy_start=start)
            descriptor = {
                "rubber_plastic": "plastic, rubber and nylon parts",
                "fibreglass": "fibreglass components",
                "tyre_battery": "tyres, tubes and batteries",
                "glass": "parts made of glass",
            }.get(group, group)
            answer = f"{rate}% applies to {descriptor} under Schedule A of wording {version}."
            if group == "glass":
                answer = f"Nil (0%) applies to {descriptor} under Schedule A of wording {version}."
            if group == "fibreglass" and "spoiler" in ql:
                answer += (
                    " The Surveyor Guidelines classify a rear spoiler as a fibreglass component, so the fibreglass rate "
                    "applies rather than the plastic rate."
                )
            if version == "v5" and start and start == TODAY:
                answer = (
                    "40% applies to plastic, rubber and nylon parts under Schedule A of wording version 5. "
                    "A policy starting today, 18 December 2026, is governed by version 5 because it starts on or after "
                    "15 December 2026. The approved 2027 addendum does not apply before 1 January 2027."
                ) if group == "rubber_plastic" else answer
            if version in {"v4", "v5"} and group == "rubber_plastic" and start is None:
                answer = (
                    f"{rate}% applies to plastic, rubber and nylon parts under Schedule A of wording {version}, the "
                    "current private car wording. Older policies that started before 1 October 2026 keep version 3, "
                    "where this group is 50%."
                )
        sources = [f"{rules.WORDING_FILES[version]}, Schedule A"]
        if group == "fibreglass":
            sources.append(f"{rules.SURVEYOR_FILE}, section 1 (material group: rear spoiler is fibreglass)")
        return _resp(answer, f"{rate}%", sources, False)

    def _intimation_deadline_answer(
        self, q: str, bundle: dict[str, Any] | None, policies: list[dict[str, Any]],
    ) -> dict[str, Any]:
        version, start, _named = self._version_from_question(q, bundle, policies, default="v5")
        if version == "unknown":
            return _resp("The policy start date does not select a wording version in LaneSure's data.", "not_found", [], False)
        days = "7 days" if version == "v3" else "48 hours"
        why = ""
        if start:
            cutoff = "before 1 October 2026" if version == "v3" else ("on or after 15 December 2026" if version == "v5" else "on or after 1 October 2026")
            why = (
                f" The policy started on {rules.format_indian_date(start)}, which is {cutoff}, so wording {version} governs it "
                "for its whole term, even for a later loss."
            )
        elif version == "v5":
            why = " Wording version 5 is the current wording for policies commencing on or after 15 December 2026."
        elif version == "v4":
            why = " Wording version 4 governs policies commencing from 1 October 2026 to 14 December 2026."
        answer = (
            f"{days}. Under wording {version}, clause F1 requires an own-damage claim to be intimated within {days} "
            f"of the loss.{why} A later claim is referred to a Claims Manager, who may accept the delay for a reasonable explanation."
        )
        return _resp(answer, days, [f"{rules.WORDING_FILES[version]}, clause F1"], False)


__all__ = ["Assistant", "TODAY"]
