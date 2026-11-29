"""SMS consent bridge: the disclosure on email 1 and YES replies kept as evidence.

Mercury never texts anyone; these tests check what it shows and what it records.
Phone numbers are fictional (555-01xx).
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

from mercury import sms_bridge
from mercury.config import OfferConfig
from mercury.agents.handler import Handler
from mercury.agents.sender import Sender, is_spanish

from tests.test_outbox_native import (  # noqa: F401  (state is a fixture)
    Cfg,
    Env,
    FakeProvider,
    StubBrain,
    seed_campaign,
    seed_prospect,
    state,
)


def bridge_cfg(on=True):
    class Bridge(Cfg):
        class compliance(Cfg.compliance):
            sms_consent_bridge = on
            sms_disclosure_en = ""

        class channels(Cfg.channels):
            class email(Cfg.channels.email):
                require_approval = False

        class product(Cfg.product):
            offer = OfferConfig()

        class persona(Cfg.persona):
            name = "Sam Rivera"
            company = "Acme Studio"

    return Bridge()


def make_sender(state, cfg):
    sender = Sender(brain=None, state=state, config=cfg, env=Env())
    sender.provider = FakeProvider()
    sender.send_pacing = False
    return sender


def make_handler(state, cfg, intent="question"):
    handler = Handler(brain=StubBrain(intent=intent), state=state, config=cfg, env=Env())
    handler.provider = FakeProvider()
    return handler


async def replies(state):
    return await state.list_sms_consent_replies()


async def granted(state):
    return [r for r in await state.list_sms_consent_replies() if r["action"] == "granted"]


# ── parsing and rendering ──

@pytest.mark.parametrize("text,said_yes,phone", [
    ("Yes, (212) 555-0142", False, ""),
    ("Yes, text (212) 555-0142", True, "+12125550142"),
    ("yes please text 212.555.0142", True, "+12125550142"),
    ("Yes, text me at 212-555-0142 please", True, "+12125550142"),
    ("Yes sms +1 212 555 0142", True, "+12125550142"),
    ("Yes text 800-555-0142", True, ""),                 # toll-free is not a mobile
    ("YES", False, ""),                                   # no SMS word, no number
    ("YES text me", True, ""),
    ("Yep, my cell is 212 555 0142. Thanks!", False, ""),  # may mean "call me"
    ("Yep, text my cell 212 555 0142. Thanks!", True, "+12125550142"),
    ("Yes, text me at 212-555-0142 \u2014 it\u2019s my cell", True, "+12125550142"),
    # Not an unambiguous yes: a person decides.
    ("Yes, but please don't text me. Email only.", False, ""),
    ("Sure, not interested though.", False, ""),
    ("Yeah no", False, ""),
    ("Yes? who is this", False, ""),
    ("Yes, I'm the right person. What's the price?", False, ""),
    ("yes-ish", False, ""),
    ("yes stop", False, ""),
    ("Not now, maybe yes later", False, ""),
    ("yesterday works", False, ""),
    ("Sí, 212-555-0142", False, ""),
    ("Sure! 212 555 0142", False, ""),
    # Numbers that are not one clean US mobile the person gave.
    ("Yes.\n\nJane Doe\nOffice: (212) 555-0100", False, ""),
    ("Yes, wrong person - talk to Bob, 212-555-0199", False, ""),
    ("Yes not 212-555-0101 use 212-555-0102", False, ""),
    ("Yes 212 555 0142 or 646 555 0111", False, ""),
    ("Yes, invoice 2125550142 is paid", False, ""),
    ("Yes. Order #2125550142", False, ""),
    ("Yes 1234567890", False, ""),
    ("Yes +44 207 946 0958", False, ""),
    ("Yes 212-555-0142, ext 12", False, ""),
    ("Yes. Не пишите мне 212-555-0142", False, ""),
    ("yes 2", False, ""),
    ("yes text me at 212-555-0142 2", False, ""),
    ("yes text 2\u0661\u0662-555-0142", False, ""),
    ("yes text 911 555 0142", True, ""),
    ("yes text 212 911 0142", True, ""),
    ("yes text 292 555 0142", True, ""),
    ("yes is this you", False, ""),
    ("yes to the text", False, ""),
    ("Yes, text 212-555-0142\n\nSent from my iPhone", True, "+12125550142"),
    ("Yes text 212-555-0142\n-- \nJane Doe | Office 646-555-0111", True, "+12125550142"),
])
def test_parse_yes_reply(text, said_yes, phone):
    assert sms_bridge.parse_yes_reply(text) == (said_yes, phone)


def test_disclosure_renders_sender_and_only_on_english_step_one():
    cfg = bridge_cfg()
    text = sms_bridge.disclosure_text(cfg)
    assert text.startswith("Prefer text? Reply YES with your mobile number and Acme Studio will text you")
    assert "Reply STOP to opt out" in text and "not a condition of purchase" in text
    body = "Hi Jane, quick question about the site."
    assert sms_bridge.with_disclosure(cfg, body, step=1, spanish=False) == (f"{body}\n\n{text}", text)
    for step in (2, 0, None):
        assert sms_bridge.with_disclosure(cfg, body, step=step, spanish=False) == (body, "")
    assert sms_bridge.with_disclosure(cfg, body, step=1, spanish=True) == (body, "")
    assert sms_bridge.with_disclosure(bridge_cfg(on=False), body, step=1, spanish=False) == (body, "")
    assert sms_bridge.with_disclosure(Cfg(), body, step=1, spanish=False) == (body, "")   # no setting at all
    assert is_spanish("Hola, ¿cómo está el equipo de la tienda para los clientes?")


def test_sender_setting_company_requirement_and_native_providers_only():
    cfg = bridge_cfg()

    class Named(type(cfg)):
        class compliance(type(cfg).compliance):
            sms_sender = "Sam at Acme Studio"

    assert "and Sam at Acme Studio will text you" in sms_bridge.disclosure_text(Named())

    class NoCompany(type(cfg)):
        class persona(type(cfg).persona):
            company = ""

    assert sms_bridge.disclosure_text(NoCompany()) == ""
    assert sms_bridge.with_disclosure(NoCompany(), "b", step=1, spanish=False) == ("b", "")

    class Instantly(type(cfg)):
        class channels(type(cfg).channels):
            class email(type(cfg).channels.email):
                provider = "instantly"

    assert not sms_bridge.enabled(Instantly())


def test_custom_disclosure_must_keep_sender_stop_and_help():
    from pydantic import ValidationError
    from mercury.config import ComplianceConfig
    with pytest.raises(ValidationError):
        ComplianceConfig(sms_disclosure_en="Text us instead! Msg & data rates may apply.")
    ok = ComplianceConfig(sms_disclosure_en="Rather text? {sender} can text you. Reply STOP to opt out, HELP for help.")
    assert ok.sms_disclosure_en.startswith("Rather text?")


def test_help_detection():
    assert sms_bridge.is_help("HELP") and sms_bridge.is_help(" help. ")
    assert not sms_bridge.is_help("Can you help me with the site")
    assert sms_bridge.is_stop("stop") and sms_bridge.is_stop("please stop")
    for line in ("stop by our booth thursday", "please don t stop", "can t stop thinking about this"):
        assert not sms_bridge.is_stop(line)


# ── sender ──

@pytest.mark.asyncio
async def test_email_one_carries_the_disclosure_above_the_legal_footer(state):
    cfg = bridge_cfg()
    pid = await seed_prospect(state)
    await seed_campaign(state, [pid])
    sender = make_sender(state, cfg)
    await sender._run_native()

    body = sender.provider.sent[0]["body"]
    disclosure = sms_bridge.disclosure_text(cfg)
    assert disclosure in body
    assert body.index(disclosure) < body.index("1 Main St, Springfield")
    sent = (await state.get_outbox(status="sent"))[0]
    assert disclosure in sent["body"] and sent["sms_disclosure"] == disclosure   # on record
    queued = await state.get_outbox(status="approved")
    assert queued and all(not q.get("sms_disclosure") for q in queued)          # step 2 never


@pytest.mark.asyncio
async def test_bridge_off_sends_no_disclosure(state):
    cfg = bridge_cfg(on=False)
    pid = await seed_prospect(state)
    await seed_campaign(state, [pid])
    sender = make_sender(state, cfg)
    await sender._run_native()
    assert "Prefer text?" not in sender.provider.sent[0]["body"]
    assert (await state.get_outbox(status="sent"))[0]["sms_disclosure"] == ""


# ── handler ──

def now_header(days_ago: float = 0) -> str:
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return format_datetime(when)


async def sent_with_disclosure(state, cfg):
    pid = await seed_prospect(state)
    await seed_campaign(state, [pid])
    await make_sender(state, cfg)._run_native()
    sent = (await state.get_outbox(status="sent"))[0]
    return pid, sent


def meta(inbound_id, answering, **extra):
    return {"inbound_id": inbound_id, "in_reply_to": answering, "date": now_header(),
            "message_id": f"<{inbound_id}@acme.com>", "mailbox": "mercury@x.co", **extra}


async def reply(handler, text, m):
    await handler._process_reply("jane@acme.com", text, "u-" + m["inbound_id"], reply_meta=m)


@pytest.mark.asyncio
async def test_yes_to_the_disclosure_email_is_kept_and_left_for_a_person(state):
    cfg = bridge_cfg()
    pid, sent = await sent_with_disclosure(state, cfg)
    handler = make_handler(state, cfg, intent="interested")
    await reply(handler, "Yes, text me at (212) 555-0142", meta("in-1", sent["message_id"]))

    rows = await replies(state)
    assert len(rows) == 1
    row = rows[0]
    assert row["action"] == "granted" and row["prospect_id"] == pid and row["email"] == "jane@acme.com"
    assert row["phone"] == "+12125550142"
    assert row["disclosure"] == sent["sms_disclosure"] == sms_bridge.disclosure_text(cfg)
    assert row["disclosure_outbox_id"] == sent["id"] and row["disclosure_message_id"] == sent["message_id"]
    assert row["rfc_message_id"] == "<in-1@acme.com>" and row["reply_date"]
    convo = (await state.get_conversations_by_status("needs_human"))
    assert len(convo) == 1                                         # a person answers, no auto-reply
    assert await state.get_outbox(status="pending_review") == [] or all(
        o["kind"] != "reply" for o in await state.get_outbox(status="pending_review"))

    # A retry of the same stored message records nothing new, and still counts as on record.
    again = await handler._record_sms_consent(await state.get_prospect(pid), "Yes text 212 555 0142",
                                              "interested", "in-1", meta("in-1", sent["message_id"]), sent)
    assert again is True and len(await replies(state)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["no_disclosure", "other_email", "no_thread", "too_late", "no_inbound_id"])
async def test_a_yes_that_does_not_answer_the_disclosure_email_is_not_recorded(state, case):
    cfg = bridge_cfg()
    if case == "no_disclosure":
        _, sent = await sent_with_disclosure(state, bridge_cfg(on=False))
        m = meta("in-2", sent["message_id"])
    else:
        _, sent = await sent_with_disclosure(state, cfg)
        m = {"other_email": meta("in-2", "<step2-or-our-reply@x>"),
             "no_thread": meta("in-2", ""),
             "too_late": meta("in-2", sent["message_id"], date=now_header(days_ago=-45)),
             "no_inbound_id": meta("", sent["message_id"])}[case]
    handler = make_handler(state, bridge_cfg(), intent="interested")
    if case == "too_late":
        # The disclosure email is 45 days older than the reply.
        old = (datetime.now(timezone.utc) - timedelta(days=45)).replace(tzinfo=None).isoformat()
        async with state._connect() as db:
            await db.execute("UPDATE outbox SET sent_at = ? WHERE id = ?", (old, sent["id"]))
            await db.commit()
        m["date"] = now_header()
    await reply(handler, "Yes, text me at 212-555-0142", m)
    assert await granted(state) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("intent", ["not_interested", "wrong_person", "objection", "question", "other"])
async def test_only_positive_intents_count(state, intent):
    cfg = bridge_cfg()
    _, sent = await sent_with_disclosure(state, cfg)
    handler = make_handler(state, cfg, intent=intent)
    await reply(handler, "Yes, text me at 212-555-0142", meta("in-3", sent["message_id"]))
    assert await granted(state) == []


@pytest.mark.asyncio
async def test_an_opt_out_never_counts_even_if_it_starts_with_yes(state):
    cfg = bridge_cfg()
    _, sent = await sent_with_disclosure(state, cfg)
    handler = make_handler(state, cfg, intent="question")
    await reply(handler, "yes, unsubscribe me please", meta("in-4", sent["message_id"]))
    await reply(handler, "Yes STOP", meta("in-5", sent["message_id"]))
    assert await granted(state) == []


@pytest.mark.asyncio
async def test_stop_opts_out_when_the_bridge_is_on(state):
    cfg = bridge_cfg()
    pid, sent = await sent_with_disclosure(state, cfg)
    handler = make_handler(state, cfg, intent="question")
    await reply(handler, "Please stop", meta("in-6", sent["message_id"]))
    assert (await state.get_prospect(pid)).status == "opted_out"


@pytest.mark.asyncio
async def test_a_yes_after_an_earlier_opt_out_or_exclusion_is_not_recorded(state):
    cfg = bridge_cfg()
    pid, sent = await sent_with_disclosure(state, cfg)
    handler = make_handler(state, cfg, intent="interested")
    await state.add_suppression("email", "jane@acme.com", source="manual", reason="legal hold")
    await reply(handler, "Yes, text me at 212-555-0142", meta("in-7", sent["message_id"]))
    assert await granted(state) == []


@pytest.mark.asyncio
async def test_an_email_opt_out_after_a_yes_appends_a_revocation(state):
    cfg = bridge_cfg()
    pid, sent = await sent_with_disclosure(state, cfg)
    await reply(make_handler(state, cfg, intent="interested"), "Yes, text me at 212-555-0142",
                meta("in-8", sent["message_id"]))
    await reply(make_handler(state, bridge_cfg(on=False), intent="question"), "unsubscribe",
                meta("in-9", ""))
    rows = sorted(await replies(state), key=lambda r: r["action"])
    assert [r["action"] for r in rows] == ["granted", "revoked"]
    assert rows[1]["inbound_id"] == "in-9"


@pytest.mark.asyncio
async def test_a_bare_yes_or_a_failed_check_goes_to_a_person_with_nothing_recorded(state):
    cfg = bridge_cfg()
    _, sent = await sent_with_disclosure(state, cfg)
    await reply(make_handler(state, cfg, intent="interested"), "Yes please", meta("in-20", sent["message_id"]))
    assert await granted(state) == []
    assert len(await state.get_conversations_by_status("needs_human")) == 1
    drafts = [o for o in await state.get_outbox() if o.get("kind") == "reply"]
    assert drafts == []                                              # no auto-reply to a YES


@pytest.mark.asyncio
@pytest.mark.parametrize("text,intent", [
    ("Actually not interested anymore", "not_interested"),
    ("Please don't text me, email is fine", "question"),
])
async def test_a_later_no_or_dont_text_revokes(state, text, intent):
    cfg = bridge_cfg()
    _, sent = await sent_with_disclosure(state, cfg)
    await reply(make_handler(state, cfg, intent="interested"), "Yes, text me at 212-555-0142",
                meta("in-21", sent["message_id"]))
    await reply(make_handler(state, cfg, intent=intent), text, meta("in-22", "<other@x>"))
    assert sorted(r["action"] for r in await replies(state)) == ["granted", "revoked"]


@pytest.mark.asyncio
async def test_stop_is_honoured_after_the_bridge_is_turned_off_but_not_on_other_mail(state):
    pid, sent = await sent_with_disclosure(state, bridge_cfg())
    off = bridge_cfg(on=False)
    await reply(make_handler(state, off, intent="question"), "Stop by our booth Thursday",
                meta("in-23", sent["message_id"]))
    assert (await state.get_prospect(pid)).status != "opted_out"
    await reply(make_handler(state, off, intent="question"), "stop please", meta("in-24", "<step2@x>"))
    assert (await state.get_prospect(pid)).status != "opted_out"     # not a reply to the disclosure email
    await reply(make_handler(state, off, intent="question"), "Stop please", meta("in-25", sent["message_id"]))
    assert (await state.get_prospect(pid)).status == "opted_out"


@pytest.mark.asyncio
async def test_help_goes_to_a_person(state):
    cfg = bridge_cfg()
    _, sent = await sent_with_disclosure(state, cfg)
    await reply(make_handler(state, cfg, intent="question"), "HELP", meta("in-10", sent["message_id"]))
    assert await granted(state) == []
    assert len(await state.get_conversations_by_status("needs_human")) == 1


@pytest.mark.asyncio
async def test_a_quoted_disclosure_is_not_their_answer(state):
    cfg = bridge_cfg()
    _, sent = await sent_with_disclosure(state, cfg)
    handler = make_handler(state, cfg, intent="not_interested")
    text = "Not for us, thanks.\n\n" + sms_bridge.disclosure_text(cfg) + "\nYES"
    await reply(handler, text, meta("in-11", sent["message_id"]))
    assert await granted(state) == []
    # Not an opt-out either: the quoted "Reply STOP to opt out" is cut away.
    assert (await state.get_prospect((await state.get_prospect_by_email("jane@acme.com")).id)).status != "opted_out"


@pytest.mark.asyncio
async def test_bridge_off_records_nothing(state):
    cfg = bridge_cfg(on=False)
    _, sent = await sent_with_disclosure(state, cfg)
    await reply(make_handler(state, cfg, intent="interested"), "Yes, text me at 212-555-0142",
                meta("in-12", sent["message_id"]))
    assert await granted(state) == []


# ── storage ──

@pytest.mark.asyncio
async def test_evidence_is_append_only_and_needs_an_inbound_id(state):
    assert await state.record_sms_consent_reply(prospect_id="p1", email="a@b.co", inbound_id="") == ("", False)
    row_id, created = await state.record_sms_consent_reply(
        prospect_id="p1", email="Jane@Acme.com", inbound_id="in-x", phone="+12125550142",
        reply_excerpt="Yes", disclosure="d", disclosure_outbox_id="o1")
    assert created
    assert (await state.record_sms_consent_reply(prospect_id="p1", email="jane@acme.com",
                                                 inbound_id="in-x"))[1] is False
    conn = sqlite3.connect(state.db_path)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE sms_consent_replies SET phone = '' WHERE id = ?", (row_id,))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM sms_consent_replies WHERE id = ?", (row_id,))
    assert conn.execute("SELECT email FROM sms_consent_replies").fetchone()[0] == "jane@acme.com"
    conn.close()


@pytest.mark.asyncio
async def test_a_refusal_handled_before_an_older_yes_still_wins(state):
    # Gmail lists newest first: "don't text me" can be processed before the YES it follows.
    cfg = bridge_cfg()
    _, sent = await sent_with_disclosure(state, cfg)
    await reply(make_handler(state, cfg, intent="question"), "Please don’t text me, email is fine",
                meta("in-30", sent["message_id"]))
    await reply(make_handler(state, cfg, intent="interested"), "Yes, text me at 212-555-0142",
                meta("in-31", sent["message_id"]))
    assert await granted(state) == []
    assert [r["action"] for r in await replies(state)] == ["revoked"]


@pytest.mark.asyncio
async def test_a_texting_reply_further_down_the_thread_goes_to_a_person(state):
    cfg = bridge_cfg()
    _, sent = await sent_with_disclosure(state, cfg)
    m = meta("in-32", "<step2@x>", references=f"{sent['message_id']} <step2@x>")
    await reply(make_handler(state, cfg, intent="interested"), "Hi Sam, sure, text me at 212-555-0142", m)
    assert await granted(state) == []                                # not a reply to the disclosure email
    assert len(await state.get_conversations_by_status("needs_human")) == 1
    assert [o for o in await state.get_outbox() if o.get("kind") == "reply"] == []


@pytest.mark.asyncio
async def test_a_no_to_the_disclosure_email_is_still_closed_as_lost(state):
    cfg = bridge_cfg()
    pid, sent = await sent_with_disclosure(state, cfg)
    await reply(make_handler(state, cfg, intent="not_interested"), "Yeah, we're all set, thanks",
                meta("in-33", sent["message_id"]))
    assert (await state.get_prospect(pid)).status == "lost"
    assert await state.get_conversations_by_status("needs_human") == []
