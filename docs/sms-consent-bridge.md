# SMS consent bridge

Some prospects would rather text than email. The bridge lets them say so, and keeps the evidence that an SMS tool needs before it may text them. **Mercury never sends a text message.**

It is **off by default**, and it works with the native providers (`gmail`, `smtp`) only. Instantly sequences never carry the disclosure. To turn it on, in `mercury.yaml`:

```yaml
compliance:
  sms_consent_bridge: true
  # Who will text, exactly as registered with the carriers. Empty -> persona.company.
  sms_sender: "Sam at Acme Studio"
  # Optional custom wording. It must contain {sender}, STOP and HELP (checked at load).
  # sms_disclosure_en: "Prefer text? Reply YES with your mobile number and {sender} will text you ..."
```

Either `sms_sender` or `persona.company` must be set. Without one, no disclosure is added, because carriers expect the brand in the opt-in text. Use one fixed sender, not a per-mailbox name, so the disclosure always matches the registration.

## The disclosure

**Email 1 of an English sequence** carries one disclosure line above the legal footer:

> Prefer text? Reply YES with your mobile number and Sam at Acme Studio will text you about this instead. Msg frequency varies (up to 2 msgs). Msg & data rates may apply. Reply STOP to opt out, HELP for help. Consent is not a condition of purchase.

- Follow-ups, replies and Spanish emails never carry it.
- The exact text sent is stored on that outbox row (`outbox.sms_disclosure`).
- The inbox placement test sends the same email 1.
- The Outbox review shows the draft without the disclosure and the footer, which are added at send time.

## When a YES counts

A reply is kept as evidence only when **all** of these hold. The 30-day window uses the reply's Date header, which the sender controls; the SMS side should treat old rows with care.

1. It **answers the email that carried the disclosure**: its `In-Reply-To` (or the last `References` id) is that email's Message-ID. A yes to a follow-up, to one of our replies, or to another campaign doesn't count.
2. It arrives **within 30 days** of that email.
3. The prospect's own words are **a whole-message yes that names texting, with exactly one mobile number**. Quoted text, our disclosure, mail-client trailers and a `-- ` signature are cut away first.
   - The reply is `yes`, `yeah` or `yep`, then only filler words ("please", "my cell is", "thanks"), including **"text", "txt" or "sms"**, and one valid NANP number.
   - These codes don't count as a mobile number: N11, reserved, toll-free (8XX) and 900.
   - There is no question mark and no other digit.
   - Example that counts: "Yes, text me at 212-555-0142".
   - Not consent: a bare "Yes", or "Yes, my cell is 212-555-0142" (that may mean "call me"). Email 1 usually ends with its own yes/no question.
   - Also nothing recorded: "Yes, but…", "Yeah no", "Yes? who is this", "yes stop", other languages, an order number, a foreign number, or two numbers.
4. The classifier says **`interested`**. Any other label, including the `question` the classifier falls back to, doesn't count.
5. The address has **no opt-out, exclusion or earlier refusal**: the prospect is not `opted_out` or `lost`, no suppression rule covers the address, and there is no `revoked` row for it. Once someone has said no, any later yes goes to a person.
6. The reply is a **stored inbound message** (it has an inbound id). Each message is recorded once.

Some replies move the conversation to **needs_human**, with no auto-reply drafted, whether or not a row was recorded. A person takes it from there:
- a reply to the disclosure email that says yes, mentions texting or gives a number;
- a reply further down that thread (by `References`) that mentions texting or gives a number;
- a HELP.

A "no" (`not_interested`) is still closed as lost, as before. Other replies go through normal reply handling.

## STOP, HELP and revocation

These follow whether the reply answers an email that carried the disclosure, not the current setting. Turning the bridge off doesn't break what earlier emails promised.

- **STOP**: a reply in that thread whose first line is a carrier opt-out keyword is an opt-out, as the disclosure promises: STOP, STOPALL, CANCEL, END, QUIT, UNSUBSCRIBE, REVOKE, OPTOUT, or "stop please" / "stop texting". "Stop by our booth" is not.
- **HELP**: a reply to that email that is just HELP goes to a person, never to an auto-reply.
- **Revocation**: Mercury appends a **`revoked`** row in either case:
  - someone who got the disclosure, or has a recorded YES (matched by prospect or address), sends a reply classified `unsubscribe`, `not_interested` or `escalate`;
  - that person says "don't text me", "no more texts" or "stop messaging me" (curly apostrophes included).

  The revocation is written even before any YES, because a newer refusal can be handled before an older YES in the same poll. A `revoked` row blocks every later grant.

## The evidence table

`sms_consent_replies` is append-only: SQLite triggers refuse updates and deletes. Each row has these columns:

| Column | Holds |
|---|---|
| `action` | `granted` or `revoked` |
| `email`, `prospect_id` | who replied |
| `phone` | the number they gave, or empty |
| `reply_excerpt` | their own words |
| `rfc_message_id`, `reply_date`, `mailbox` | the reply's Message-ID, Date header and receiving mailbox |
| `disclosure` | the exact text they saw |
| `disclosure_outbox_id`, `disclosure_message_id`, `disclosure_sent_at` | the email that carried it |

Rows are ordered by SQLite `rowid` (`seq` in `mercury sms-consents --json`). For one address, any `revoked` row means no texts until a person decides; don't rely on the latest `created_at`, which has one-second resolution.

`mercury sms-consents` lists the rows (`--json` for machines).

Matching relies on the provider keeping the Message-ID that Mercury recorded at send time. A relay that rewrites Message-IDs means replies never match the disclosure email: nothing is recorded, and STOP/HELP fall back to normal handling.

## What the SMS side must do

Whatever sends the texts reads `sms_consent_replies` and applies its own rules before it texts anyone. Mercury's row is evidence, not permission. Before **every** send, that tool must:

- treat any `revoked` row for the address as no consent, and **check Mercury's suppressions** (`suppressions` table: email and domain rules). An opt-out or exclusion added after the YES, by any route, means no text;
- treat a row with no phone as needing a person to confirm the number;
- check line type (mobile only), the DNC registry, state rules and quiet hours;
- honour STOP on its own channel, and add an SMS opt-out to Mercury's exclusions so one STOP stops both channels.

This flow is the opt-in description an SMS sender registers with carriers (10DLC or toll-free): the disclosure text, where it appears, and how the YES is captured. Change the wording only together with that registration, and have the registration owner or counsel review it.

Erasure: the table can't be edited. A data-deletion request needs a documented, audited process (for example, a redacted copy and a hash), decided by the operator.
