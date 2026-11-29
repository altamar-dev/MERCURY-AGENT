"""SMS consent bridge: the disclosure on email 1 and YES replies kept as evidence.

Mercury never texts anyone; these tests check what it shows and what it records.
Phone numbers are fictional (555-01xx).
"""

import sqlite3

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


# ── parsing and rendering ──

@pytest.mark.parametrize("text,said_yes,phone", [
    ("Yes, (212) 555-0142", True, "+12125550142"),
    ("yes please 212.555.0142 after 5pm", True, "+12125550142"),
    ("Sure! +1 212 555 0142", True, "+12125550142"),
    ("YES", True, ""),
    ("Sí, 212-555-0142", True, "+12125550142"),
    ("Not now, maybe yes later", False, ""),
    ("No thanks", False, ""),
    ("yesterday works", False, ""),
])
def test_parse_yes_reply(text, said_yes, phone):
    assert sms_bridge.parse_yes_reply(text) == (said_yes, phone)


def test_disclosure_renders_sender_and_only_on_english_step_one():
    cfg = bridge_cfg()
    text = sms_bridge.disclosure_text(cfg)
    assert text.startswith("Prefer text? Reply YES with your mobile number and Sam at Acme Studio")
    assert "Reply STOP to opt out" in text and "not a condition of purchase" in text
    body = "Hi Jane, quick question about the site."
    assert sms_bridge.with_disclosure(cfg, body, step=1, spanish=False).endswith(text)
    assert sms_bridge.with_disclosure(cfg, body, step=2, spanish=False) == body
    assert sms_bridge.with_disclosure(cfg, body, step=1, spanish=True) == body
    assert sms_bridge.with_disclosure(bridge_cfg(on=False), body, step=1, spanish=False) == body
    assert sms_bridge.with_disclosure(Cfg(), body, step=1, spanish=False) == body   # no setting at all
    assert is_spanish("Hola, ¿cómo está el equipo de la tienda para los clientes?")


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
    stored = (await state.get_outbox(status="sent"))[0]["body"]
    assert disclosure in stored                                   # what they saw is on record


@pytest.mark.asyncio
async def test_bridge_off_sends_no_disclosure(state):
    cfg = bridge_cfg(on=False)
    pid = await seed_prospect(state)
    await seed_campaign(state, [pid])
    sender = make_sender(state, cfg)
    await sender._run_native()
    assert "Prefer text?" not in sender.provider.sent[0]["body"]


# ── handler ──

async def sent_with_disclosure(state, cfg):
    pid = await seed_prospect(state)
    await seed_campaign(state, [pid])
    await make_sender(state, cfg)._run_native()
    return pid


@pytest.mark.asyncio
async def test_yes_reply_is_kept_with_the_disclosure_and_the_email_that_carried_it(state):
    cfg = bridge_cfg()
    pid = await sent_with_disclosure(state, cfg)
    sent = (await state.get_outbox(status="sent"))[0]
    handler = make_handler(state, cfg)
    meta = {"inbound_id": "in-1"}
    await handler._process_reply("jane@acme.com", "Yes, text me at (212) 555-0142", "u1",
                                 reply_meta=meta)

    rows = await replies(state)
    assert len(rows) == 1
    row = rows[0]
    assert row["prospect_id"] == pid and row["email"] == "jane@acme.com"
    assert row["phone"] == "+12125550142"
    assert row["disclosure"] == sms_bridge.disclosure_text(cfg)
    assert row["disclosure_outbox_id"] == sent["id"]
    assert row["reply_excerpt"].startswith("Yes, text me")

    # A retry of the same stored message records nothing new.
    await handler._record_sms_consent(await state.get_prospect(pid), "Yes 212 555 0142", "in-1")
    assert len(await replies(state)) == 1


@pytest.mark.asyncio
async def test_yes_without_a_sent_disclosure_is_not_recorded(state):
    cfg = bridge_cfg()
    pid = await sent_with_disclosure(state, bridge_cfg(on=False))   # sent before the bridge was on
    handler = make_handler(state, cfg)
    await handler._process_reply("jane@acme.com", "Yes 212-555-0142", "u1",
                                 reply_meta={"inbound_id": "in-2"})
    assert await replies(state) == []
    assert pid


@pytest.mark.asyncio
async def test_an_opt_out_never_counts_even_if_it_starts_with_yes(state):
    cfg = bridge_cfg()
    await sent_with_disclosure(state, cfg)
    handler = make_handler(state, cfg)
    await handler._process_reply("jane@acme.com", "yes, unsubscribe me please", "u1",
                                 reply_meta={"inbound_id": "in-3"})
    assert await replies(state) == []


@pytest.mark.asyncio
async def test_a_quoted_disclosure_is_not_their_answer(state):
    cfg = bridge_cfg()
    await sent_with_disclosure(state, cfg)
    handler = make_handler(state, cfg, intent="not_interested")
    reply = "Not for us, thanks.\n\n" + sms_bridge.disclosure_text(cfg) + "\nYES"
    await handler._process_reply("jane@acme.com", reply, "u1", reply_meta={"inbound_id": "in-4"})
    assert await replies(state) == []


@pytest.mark.asyncio
async def test_bridge_off_records_nothing(state):
    cfg = bridge_cfg(on=False)
    await sent_with_disclosure(state, cfg)
    handler = make_handler(state, cfg)
    await handler._process_reply("jane@acme.com", "Yes 212-555-0142", "u1",
                                 reply_meta={"inbound_id": "in-5"})
    assert await replies(state) == []


# ── storage ──

@pytest.mark.asyncio
async def test_evidence_is_append_only(state):
    row_id, created = await state.record_sms_consent_reply(
        prospect_id="p1", email="Jane@Acme.com", inbound_id="", phone="+12125550142",
        reply_excerpt="Yes", disclosure="d", disclosure_outbox_id="o1", disclosure_sent_at=None)
    assert created
    conn = sqlite3.connect(state.db_path)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE sms_consent_replies SET phone = '' WHERE id = ?", (row_id,))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM sms_consent_replies WHERE id = ?", (row_id,))
    assert conn.execute("SELECT email FROM sms_consent_replies").fetchone()[0] == "jane@acme.com"
    conn.close()
