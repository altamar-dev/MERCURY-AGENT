"""SMS consent bridge: let an email prospect ask to be texted instead.

Off by default (``compliance.sms_consent_bridge``). When it is on:

1. The first email of a sequence (English only) carries one disclosure line
   above the legal footer, rendered from ``compliance.sms_disclosure_en``.
   The sent outbox row stores the body with that line, so what the prospect
   saw is on record.
2. When a reply says YES in the prospect's own words (quoted text excluded),
   and an email we sent them carried the disclosure, Mercury appends a row to
   ``sms_consent_replies``: the reply excerpt, any phone number it gives, the
   exact disclosure that was sent, and which sent email carried it.
3. Mercury never texts anyone. An SMS tool (for example a Hermes-style agent)
   reads that table, applies its own rules and records consent there. Mercury
   only keeps the evidence.

Detection is deterministic and conservative: a short, unambiguous YES counts;
anything else is left to a person. An opt-out always wins.
"""

from __future__ import annotations

import re

DEFAULT_DISCLOSURE_EN = (
    "Prefer text? Reply YES with your mobile number and {sender} will text you about this "
    "instead. Msg frequency varies (up to 2 msgs). Msg & data rates may apply. Reply STOP "
    "to opt out, HELP for help. Consent is not a condition of purchase."
)

# Must open the reply. "yes, but not now" still matches "yes" and is kept as
# evidence for a person to read; the SMS side decides with its own rules.
_YES = re.compile(r"^\s*(yes|yes please|yep|yeah|sure|ok yes|si|sí)\b[\s.!,]*", re.IGNORECASE)
_PHONE = re.compile(r"(?<!\d)(\+?1[\s.-]?)?\(?(\d{3})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})(?!\d)")


def enabled(config) -> bool:
    compliance = getattr(config, "compliance", None)
    return bool(compliance and getattr(compliance, "sms_consent_bridge", False))


def disclosure_text(config) -> str:
    """The disclosure as sent, with {sender} rendered as '<name> at <company>'."""
    compliance = config.compliance
    template = (getattr(compliance, "sms_disclosure_en", "") or DEFAULT_DISCLOSURE_EN).strip()
    persona = getattr(config, "persona", None)
    name = (getattr(persona, "name", "") or "").split(" ")[0]
    company = getattr(persona, "company", "") or ""
    sender = f"{name} at {company}" if name and company else (company or name or "we")
    return template.replace("{sender}", sender)


def with_disclosure(config, body: str, *, step: int, spanish: bool) -> str:
    """Add the disclosure to step 1 of an English sequence email when the bridge is on."""
    if not enabled(config) or step != 1 or spanish:
        return body
    return f"{body.rstrip()}\n\n{disclosure_text(config)}"


def parse_yes_reply(own_words: str) -> tuple[bool, str]:
    """(said_yes, phone) from the prospect's own words. phone is +1 and ten
    digits for a US/NANP number, else ''."""
    head = (own_words or "").strip()
    said_yes = bool(_YES.match(head))
    m = _PHONE.search(head)
    phone = f"+1{m.group(2)}{m.group(3)}{m.group(4)}" if m else ""
    return said_yes, phone
