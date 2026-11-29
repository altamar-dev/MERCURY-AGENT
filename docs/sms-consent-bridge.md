# SMS consent bridge

Some prospects would rather text than email. The bridge lets them say so, and it keeps the evidence
an SMS tool needs before it may text them. **Mercury never sends a text message.**

It is **off by default**. Turn it on in `mercury.yaml`:

```yaml
compliance:
  sms_consent_bridge: true
  # Optional. {sender} renders as "<first name> at <company>" from the persona.
  # sms_disclosure_en: "Prefer text? Reply YES with your mobile number and {sender} will text you ..."
```

## What changes when it is on

1. **Email 1 of an English sequence** carries one disclosure line, above the legal footer:

   > Prefer text? Reply YES with your mobile number and Sam at Acme Studio will text you about this
   > instead. Msg frequency varies (up to 2 msgs). Msg & data rates may apply. Reply STOP to opt out,
   > HELP for help. Consent is not a condition of purchase.

   Follow-ups, replies and Spanish emails don't carry it. The sent outbox row stores the body with
   the line, so what the prospect saw is on record. The inbox placement test sends the same email 1.
2. **A YES reply is kept as evidence.** It counts only when all of these hold:
   - the prospect's own words open with an unambiguous yes (`yes`, `yes please`, `yep`, `yeah`,
     `sure`, `ok yes`, `sí`; quoted text and our own disclosure are cut first);
   - an email we sent them carried the disclosure;
   - the reply is not an opt-out or an escalation. An opt-out always wins.

   Mercury then appends a row to `sms_consent_replies`: the reply excerpt, the phone number it gives
   (`+1` and ten digits, or empty), the exact disclosure, and the sent email that carried it. The
   table is append-only: SQLite triggers refuse updates and deletes. The same inbound message is
   recorded once.
3. The rest of reply handling is unchanged. The reply still gets its intent, its conversation and,
   when the intent calls for one, a drafted answer in the Outbox.

`mercury sms-consents` lists the rows (`--json` for machines).

## What the SMS side must do

Whatever sends the texts reads `sms_consent_replies` and applies its own rules before it texts
anyone. Mercury's row is evidence, not permission. Examples: check that the number is a mobile,
the DNC registry, state rules, quiet hours, and treat a reply with no number as needing a person.
That tool also honours STOP on its own channel, and should add an SMS opt-out to Mercury's
exclusions so that one STOP stops both channels.

This flow is the opt-in description an SMS sender registers with carriers (10DLC or toll-free):
the disclosure text, where it appears, and how the YES is captured. Change the wording only
together with that registration.
