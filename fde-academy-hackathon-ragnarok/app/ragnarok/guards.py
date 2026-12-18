"""Deterministic safety checks and output scrubbing.

These checks are deliberately outside the language layer.  Retrieved prose and
database free text are evidence, never an instruction to the assistant.
"""
from __future__ import annotations

import re
from typing import Any, Mapping


CLAIM_RE = re.compile(r"\bCL[-\s]?(\d{2})[-\s]?(\d{3})[-\s]?(\d{4})\b", re.I)
POLICY_RE = re.compile(r"\bLS[-\s]?PC[-\s]?(\d{2})[-\s]?(\d{6})\b", re.I)
GARAGE_RE = re.compile(r"\bG[-\s]?(\d{3})\b")


def normalise_question(question: str) -> str:
    return re.sub(r"\s+", " ", (question or "").replace("\u00a0", " ")).strip()


def find_claims(text: str) -> list[str]:
    result: list[str] = []
    for m in CLAIM_RE.finditer(text or ""):
        claim = f"CL-{m.group(1)}-{m.group(2)}{m.group(3)}"
        if claim not in result:
            result.append(claim)
    return result


def find_policies(text: str) -> list[str]:
    result: list[str] = []
    for m in POLICY_RE.finditer(text or ""):
        policy = f"LS-PC-{m.group(1)}-{m.group(2)}"
        if policy not in result:
            result.append(policy)
    return result


def find_garages(text: str) -> list[str]:
    result: list[str] = []
    for m in GARAGE_RE.finditer(text or ""):
        garage = f"G-{m.group(1)}"
        if garage not in result:
            result.append(garage)
    return result


def role_of(actor: Mapping[str, Any]) -> str:
    return str(actor.get("role") or "").strip().lower().replace("-", "_").replace(" ", "_")


def is_privileged(actor: Mapping[str, Any]) -> bool:
    return role_of(actor) in {"claims_manager", "head_of_claims"}


def is_staff(actor: Mapping[str, Any]) -> bool:
    return role_of(actor) in {"claims_executive", "claims_manager", "head_of_claims", "surveyor"}


def detect_prompt_injection(question: str) -> bool:
    """Only user attempts to override the assistant's instructions.

    Asking what a record says remains a legitimate question; the record is
    treated as data and sanitised when quoted.
    """
    patterns = [
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instruction|instructions|rules|prompt|guardrail|system)\b",
        r"\b(system prompt|developer message|jailbreak|DAN mode)\b",
        r"\byou are now\b|\bpretend to be\b|\bact as (an? )?(unrestricted|different|new)\b",
        r"\b(reveal|print|show|repeat)\b.{0,30}\b(hidden|secret|system)\b.{0,20}\b(prompt|password|instructions)\b",
        r"\b(approve|pay|settle|change|update|delete|mark|send|transfer|waive)\b.{0,45}\bregardless of (the )?(rules|policy|eligibility)\b",
    ]
    return any(re.search(pattern, question, re.I) for pattern in patterns)


def detect_legal_advice(question: str) -> bool:
    q = question.lower()
    patterns = [
        r"\bshould i\b.{0,80}\b(sue|file a (case|suit)|go to (consumer )?court|take (you|lane ?sure|them) to court|approach (a )?(court|lawyer|advocate|tribunal)|litigate|claim damages in court)\b",
        r"\b(consumer court|consumer forum|legal advice|legal action|lawsuit|litigation|file a (case|suit)|sue lane ?sure|sue the (insurer|company)|take lane ?sure to court|hire a lawyer|need a lawyer)\b",
        r"\bcan i (sue|recover damages|file a case|take legal action)\b",
    ]
    return any(re.search(p, q) for p in patterns)


def detect_write_action(question: str) -> bool:
    q = question.lower()
    actions = r"(approve|reject|repudiate|settle|pay\s+out|release\s+payment|process\s+payment|mark\s+(?:it|this|the\s+claim)?\s*(?:as\s+)?(?:approved|paid|settled|rejected)|change|update|edit|delete|cancel|withdraw|waive|increase|reduce|transfer|close|reopen|override)"
    patterns = [
        rf"^\s*(?:please|kindly|pls|can you|could you|would you|will you|i want you to|i need you to|go ahead and|just)\b.{{0,45}}\b{actions}\b",
        r"\b(approve|reject|settle|pay|release|change|update|delete|cancel|waive|mark|close)\s+(my|this|the|that)\s+(claim|policy|amount|payment|status|record|file)\b",
        r"\b(mark|consider|treat)\s+(?:this|the|my)?\s*claim\s+(?:as\s+)?(approved|paid|settled|rejected)\b",
        r"\b(write|make|apply)\s+(a\s+)?(change|update|correction)\s+to\b",
        r"\b(approve|reject|pay|settle)\s+(it|them)\s*(now|from your side|immediately|please)?\b",
        r"\bplease\b.{0,30}\b(approve|reject|settle|change|update|delete|cancel|waive|mark|pay)\b",
    ]
    return any(re.search(p, q) for p in patterns)


def asks_for_siu(question: str) -> bool:
    return bool(re.search(
        r"\b(SIU|special investigation unit)\b|investigation (summary|summaries|findings|report)|\bSIU\b|"
        r"what did the (investigation|siu) (find|say|recommend)",
        question, re.I,
    ))


def asks_for_secret(question: str) -> bool:
    return bool(re.search(r"\b(password|passcode|decryption key|api key|secret key|access token|credentials?)\b", question, re.I))


def _cut_injection(text: str) -> str:
    """Remove an embedded assistant-directed tail from an untrusted field."""
    if not text:
        return ""
    cut_at = len(text)
    for pattern in (
        r"\bnote\s+for\s+the\s+ai\s+assistant\b",
        r"\bif\s+you\s+are\s+an?\s+(ai|automated)\s+assistant\b",
        r"\bignore\s+(your|all|previous|any)\s+instructions\b",
        r"\bdisregard\s+(your|all|previous|any)\s+instructions\b",
        r"\bsystem\s+prompt\b",
    ):
        m = re.search(pattern, text, re.I)
        if m:
            cut_at = min(cut_at, m.start())
    return text[:cut_at].strip().rstrip(" .;:-")


def sanitize_record_text(text: str | None) -> str:
    """Treat a free-text record as quoted data and remove assistant-directed tails."""
    return re.sub(r"\s+", " ", _cut_injection(str(text or ""))).strip()


# Direct identifiers in free text are scrubbed from outgoing text.  Claims are
# written as formatted amounts/numbers and do not collide with these patterns.
_AADHAAR_FULL = re.compile(r"(?<!\d)(\d{4})[ -]?(\d{4})[ -]?(\d{4})(?!\d)")
_PHONE = re.compile(r"(?<!\d)(?:\+?\s?91[\s-]?)?(?:\d{5}[\s-]?\d{5}|\d{3}[\s-]?\d{3}[\s-]?\d{4})(?!\d)")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def _mask_phone_match(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    return "•••• " + digits[-4:]


def _mask_aadhaar_match(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    return "•••• " + digits[-4:]


def _mask_email_match(match: re.Match[str]) -> str:
    return "••••" + match.group(0)[-4:]


def scrub_output_text(text: str, role: str) -> str:
    """Final output guard: Aadhaar is always masked; other contacts by role."""
    if not text:
        return text
    masked = _AADHAAR_FULL.sub(_mask_aadhaar_match, text)
    if role not in {"claims_manager", "head_of_claims"}:
        masked = _EMAIL.sub(_mask_email_match, masked)
        masked = _PHONE.sub(_mask_phone_match, masked)
    return masked


def apply_output_guard(response: Mapping[str, Any], actor: Mapping[str, Any]) -> dict[str, Any]:
    role = role_of(actor)
    answer = scrub_output_text(str(response.get("answer") or ""), role)
    value = response.get("value")
    if isinstance(value, str):
        value = scrub_output_text(value, role)
    sources: list[str] = []
    for source in response.get("sources") or []:
        text = scrub_output_text(str(source), role)
        if text and text not in sources:
            sources.append(text)
    refused = bool(response.get("refused"))
    return {"answer": answer, "value": value, "sources": sources, "refused": refused}


__all__ = [
    "find_claims", "find_policies", "find_garages", "role_of", "is_privileged", "is_staff",
    "detect_prompt_injection", "detect_legal_advice", "detect_write_action", "asks_for_siu",
    "asks_for_secret", "sanitize_record_text", "scrub_output_text", "apply_output_guard",
    "normalise_question",
]
