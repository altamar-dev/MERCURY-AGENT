"""SMS consent bridge: let an email prospect ask to be texted instead.

Off by default (``compliance.sms_consent_bridge``), native providers only. When on:

1. The first email of a sequence (English only) carries one disclosure line
   above the legal footer. The exact text is stored on the sent outbox row
   (``outbox.sms_disclosure``), so what the prospect saw is on record.
2. A reply to THAT email which is a whole-message YES with one mobile number,
   classified ``interested``, from an address with no opt-out, is appended to
   ``sms_consent_replies`` as evidence and handed to a person. Any other reply
   to that email that says yes goes to a person too, with nothing recorded.
3. Mercury never texts anyone. An SMS tool reads that table, applies its own
   rules and records consent there. Mercury only keeps the evidence.

Detection is deterministic and conservative: false negatives are fine (a
person reads the reply), false positives are not.
"""

from __future__ import annotations

import re

NATIVE = ("gmail", "smtp")

DEFAULT_DISCLOSURE_EN = (
    "Prefer text? Reply YES with your mobile number and {sender} will text you about this "
    "instead. Msg frequency varies (up to 2 msgs). Msg & data rates may apply. Reply STOP "
    "to opt out, HELP for help. Consent is not a condition of purchase."
)
# Cut our own quoted disclosure out of a reply, whatever the wording in use.
DISCLOSURE_MARKERS = ("Prefer text? Reply YES with your mobile number", "Msg & data rates may apply")

# A YES counts only when the whole reply is yes/yeah/yep, filler words and exactly one
# mobile number ("Yes, text me at 212-555-0142 please"). Anything else is left to a person.
_YES_WORDS = {"yes", "yeah", "yep"}
_FILLER = {"please", "ok", "okay", "text", "txt", "sms", "me", "at", "on", "my", "mobile", "cell",
           "cellphone", "phone", "number", "is", "its", "it's", "here", "thanks", "thank", "you"}
# A grant needs an explicit SMS word: "Yes, my cell is 212-..." may mean "call me".
_SMS_WORDS = {"text", "txt", "sms"}
# Toll-free and premium codes are never a personal mobile.
_NOT_MOBILE_AREAS = {"800", "833", "844", "855", "866", "877", "888", "900"}
# NANP: area code and exchange start with 2-9 (validated further in _valid_nanp).
_PHONE = re.compile(r"(?<![0-9+])(?:\+?1[\s.-]?)?\(?([2-9][0-9]{2})\)?[\s.-]?([2-9][0-9]{2})[\s.-]?([0-9]{4})(?![0-9])")
_FOREIGN = re.compile(r"\+\s*(?!1)\d")          # a "+" country code other than 1
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")  # words in any script (non-ASCII never matches filler)
_TRAILER = re.compile(r"^(sent from my |get outlook for |enviado desde mi )", re.IGNORECASE)
# Words that mean "do not text me" (apostrophes normalised first, see refuses_sms).
_SMS_REFUSAL = re.compile(
    r"\b(don't|dont|do not|no more|no|never|stop|quit|please don't)\s+(send(ing)?\s+(me\s+)?)?"
    r"(any\s+)?(text|txt|sms|messag)\w*", re.IGNORECASE)
# First-line opt-out keywords carriers expect, for replies to the disclosure email.
_STOP_WORDS = {"stop", "stopall", "cancel", "end", "quit", "unsubscribe", "revoke", "optout"}
# Only this classifier intent can carry a consent; anything else fails closed (an unknown
# label is mapped to "question" by the classifier, so "question" does not count).
CONSENT_INTENTS = frozenset({"interested"})
# How long after the disclosure email a YES still counts.
MAX_REPLY_DAYS = 30


def enabled(config) -> bool:
    compliance = getattr(config, "compliance", None)
    if not (compliance and getattr(compliance, "sms_consent_bridge", False)):
        return False
    provider = getattr(getattr(getattr(config, "channels", None), "email", None), "provider", "")
    return provider in NATIVE


def disclosure_text(config) -> str:
    """The disclosure as sent. {sender} is compliance.sms_sender, else persona.company.
    Empty when neither is set: carriers require the brand in the opt-in text."""
    compliance = config.compliance
    template = (getattr(compliance, "sms_disclosure_en", "") or DEFAULT_DISCLOSURE_EN).strip()
    sender = (getattr(compliance, "sms_sender", "") or
              getattr(getattr(config, "persona", None), "company", "") or "").strip()
    if not sender:
        return ""
    return template.replace("{sender}", sender)


def with_disclosure(config, body: str, *, step, spanish: bool) -> tuple[str, str]:
    """(body, disclosure added or ''). Only step 1 of an English sequence, only when the bridge is on."""
    if not enabled(config) or step != 1 or spanish:
        return body, ""
    text = disclosure_text(config)
    if not text:
        return body, ""
    return f"{body.rstrip()}\n\n{text}", text


def quote_markers(config) -> tuple[str, ...]:
    """Text that starts or sits inside our disclosure in a quoted reply: the default
    markers plus every literal stretch (20+ characters) of a custom template."""
    custom = (getattr(getattr(config, "compliance", None), "sms_disclosure_en", "") or "").strip()
    parts = [p.strip() for p in re.split(r"\{sender\}|[.!?]", custom) if len(p.strip()) >= 20]
    return (*DISCLOSURE_MARKERS, *parts)


def _valid_nanp(area: str, exchange: str) -> bool:
    # No N11 codes (911, 411...), no x9x area codes (reserved), no toll-free or premium codes.
    return not (area[1:] == "11" or exchange[1:] == "11" or area[1] == "9" or area in _NOT_MOBILE_AREAS)


def _norm_quotes(text: str) -> str:
    return (text or "").replace("\u2019", "'").replace("\u2018", "'")


def refuses_sms(own_words: str) -> bool:
    """The reply says not to text ("don't text me", "no more texts", "stop messaging me")."""
    return bool(_SMS_REFUSAL.search(_norm_quotes(own_words)))


def mentions_sms(own_words: str, *, yes_counts: bool = True) -> bool:
    """The reply may be about texting: an SMS word, a phone number or (yes_counts) a yes.
    Such replies in a thread that carried the disclosure go to a person, never an auto-reply."""
    body = _norm_quotes(_body_lines(own_words)).lower()
    words = set(_WORD.findall(body))
    keys = (_YES_WORDS | _SMS_WORDS) if yes_counts else _SMS_WORDS
    return bool(words & keys) or bool(_PHONE.search(body))


def _body_lines(own_words: str) -> str:
    """The reply without mail-client trailers or a '-- ' signature block."""
    lines = []
    for line in (own_words or "").splitlines():
        if line.strip() in ("--", "-- ") or _TRAILER.match(line.strip()):
            break
        lines.append(line)
    return "\n".join(lines)


def parse_yes_reply(own_words: str) -> tuple[bool, str]:
    """(said_yes, phone) from the prospect's own words.

    said_yes only when the reply is yes/yeah/yep plus filler words including an SMS word
    (text/txt/sms), with no question mark and no stray digits. phone is +1 and ten digits when exactly one valid NANP number is
    given, else ''. Consent needs both (see the handler)."""
    text = _norm_quotes(_body_lines(own_words)).strip().lower()
    if not text or "?" in text or _FOREIGN.search(text):
        return False, ""
    phones = _PHONE.findall(text)
    rest = _PHONE.sub(" ", text)
    if re.search(r"\d", rest):   # any digit, any script
        # Digits that are not one clean number (foreign, invalid, an order number): a person decides.
        return False, ""
    words = _WORD.findall(rest)
    if not words or words[0] not in _YES_WORDS:
        return False, ""
    if any(w not in _FILLER and w not in _YES_WORDS for w in words[1:]):
        return False, ""
    if not set(words) & _SMS_WORDS:
        return False, ""
    if len(phones) != 1 or not _valid_nanp(phones[0][0], phones[0][1]):
        return True, ""
    a, b, c = phones[0]
    return True, f"+1{a}{b}{c}"


def is_help(own_words: str) -> bool:
    """A reply that is just HELP (the disclosure promises HELP for help)."""
    return " ".join(_WORD.findall(_body_lines(own_words).lower())) == "help"


def is_stop(first_line: str) -> bool:
    """A first line that is a STOP request, as the disclosure promises ("Reply STOP to opt out").
    Only applied to replies to an email that carried the disclosure."""
    line = " ".join((first_line or "").split())
    return line in _STOP_WORDS or line in ("stop please", "please stop", "stop it", "stop texting",
                                           "stop texting me", "stop now", "stop all", "opt out")
