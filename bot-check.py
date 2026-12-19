"""
StoneHead bot harness — run: python3 bot-check.py

Drives the bot's own decisions against fakes. No Discord connection, no HTTP,
no token: every boundary the bot talks to is replaced, so each assertion below
is about the bot's logic and nothing else.

The load-bearing ones are the guards. A card that names the wrong strain, a
button anyone can press, and a reaction the bot answers itself are all silent
failures — they look like a working bot right up until somebody screenshots it.

Deliberately dependency-free (no pytest) so it runs anywhere the bot does.
"""

import asyncio
import json
import os
import sys

os.environ.setdefault("STONEHEAD_BOT_SECRET", "test-secret")
os.environ["OWNER_DISCORD_ID"] = "1520166782013542422"
os.environ["GIVEAWAY_GUILD_IDS"] = "788166388250443846"
os.environ["ADMIN_DISCORD_IDS"] = "400000000000000001, 400000000000000002"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import discord  # noqa: E402
import stonehead_bot as B  # noqa: E402

# The REAL client, captured before any fake replaces it. Event registration
# happens at import, so this is the only moment it can be inspected.
REAL_CLIENT = B.client

FAILURES = []


def check(name, condition, extra=""):
    print(("  PASS  " if condition else "  FAIL  ") + name + ("" if condition else f"\n          {extra}"))
    if not condition:
        FAILURES.append(name)


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


# ── Fakes ───────────────────────────────────────────────────────────

class FakeResponse:
    def __init__(self, status, payload):
        self.status, self._payload = status, payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self):
        return self._payload

    async def text(self):
        return json.dumps(self._payload)


class FakeSession:
    """Records every request so the assertions can read what was asked."""

    def __init__(self):
        self.requests = []
        self.status = 200
        self.payload = {}

    def post(self, url, json=None, headers=None, timeout=None):
        self.requests.append(json)
        self.urls = getattr(self, "urls", []) + [url]
        return FakeResponse(self.status, self.payload)


class FakeMessage:
    _next_id = 9000

    def __init__(self):
        FakeMessage._next_id += 1
        self.id = FakeMessage._next_id
        self.reactions = []
        self.edits = []
        self.replies = []
        self.embed = None
        self.content = None
        self.view = "unset"
        # Who Discord says posted it. The reaction handler fetches this to
        # tell one of our own cards from somebody else's message.
        self.author = type("A", (), {"id": 555})()

    async def add_reaction(self, emoji):
        self.reactions.append(emoji)

    async def reply(self, content=None, embed=None, mention_author=None, **kw):
        child = FakeMessage()
        self.replies.append({"content": content, "embed": embed, "view": kw.get("view"), "message": child})
        return child

    async def edit(self, content="unset", embed=None, view="unset", **kw):
        self.edits.append({"content": content, "embed": embed, "view": view})
        if content != "unset":
            self.content = content
        if embed is not None:
            self.embed = embed
        if view != "unset":
            self.view = view


class FakeFollowup:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, embed=None, view=None, ephemeral=False, wait=False, **kw):
        message = FakeMessage()
        message.content = content
        message.embed = embed
        self.sent.append({"content": content, "embed": embed, "view": view, "ephemeral": ephemeral})
        return message if wait else None


class FakeInteractionResponse:
    def __init__(self, message=None):
        self.messages = []
        self.deferred = False
        self.edits = []
        self._message = message

    async def send_message(self, content=None, ephemeral=False, **kw):
        self.messages.append({"content": content, "ephemeral": ephemeral})

    async def defer(self, **kw):
        self.deferred = True

    async def send_modal(self, modal):
        self.modal = modal

    async def edit_message(self, content="unset", embed="unset", view="unset", **kw):
        """The update-message response: acknowledges AND edits in one action."""
        self.edits.append({"content": content, "embed": embed, "view": view})
        if self._message is not None:
            if content != "unset":
                self._message.content = content
            if view != "unset":
                self._message.view = view


class FakeChannel:
    def __init__(self, nsfw=True):
        self._nsfw = nsfw
        self.messages = {}
        self.sent = []

    def is_nsfw(self):
        return self._nsfw

    async def fetch_message(self, message_id):
        if message_id not in self.messages:
            raise discord.HTTPException(type("R", (), {"status": 404})(), "not found")
        return self.messages[message_id]

    async def send(self, content=None, embed=None, view=None, **kw):
        message = FakeMessage()
        message.content = content
        self.sent.append({"content": content, "embed": embed, "view": view, "message": message})
        self.messages[message.id] = message
        return message


class FakeInteraction:
    def __init__(self, user_id=42, message=None):
        self.channel = FakeChannel()
        self.guild_id = 7
        self.user = type("U", (), {"id": user_id, "display_name": "bob"})()
        self.message = message
        self.response = FakeInteractionResponse(message)
        self.followup = FakeFollowup()


class FakeAvatar:
    url = "https://cdn.example/avatar.png"


class FakeClient:
    user = type("U", (), {"id": 555, "display_avatar": FakeAvatar()})()

    def __init__(self, channel=None):
        self._channel = channel

    def get_channel(self, _id):
        return self._channel


class FakePayload:
    """A raw reaction event."""

    def __init__(self, message_id, user_id=42, emoji=None, channel_id=5, guild_id=7):
        self.message_id = message_id
        self.user_id = user_id
        self.emoji = emoji if emoji is not None else B.MORE_EMOJI
        self.channel_id = channel_id
        self.guild_id = guild_id


CARD = {
    "reply": "Alaskan Thunder Fuck, yeah.",
    "matched": True,
    "strain": "Alaskan-Thunder-Fuck",
    "tier": "exact",
    "strain_data": {"type": "sativa", "rating": 4.2, "effects": ["Euphoric"], "flavor": ["Pine"]},
}

PICKER = {
    "reply": "thunder fuck og isn't one I know, but I've got a few in that family.",
    "matched": False,
    "strain": None,
    "tier": "family_picker",
    "strain_data": None,
    "candidates": [
        {"strain": "Alaskan-Thunder-Fuck", "label": "Alaskan"},
        {"strain": "Matanuska-Thunder-Fuck", "label": "Matanuska"},
        {"strain": "Cherry-Thunder-Fuck", "label": "Cherry"},
    ],
}

session = FakeSession()
B.session = session
B.client = FakeClient()
command = B.strain.callback


# ── P01: a family query becomes a row of buttons ────────────────────
print("\nP01  the picker")
session.status, session.payload = 200, PICKER
interaction = FakeInteraction()
run(command(interaction, "thunder fuck og"))

sent = interaction.followup.sent[0]
view = sent["view"]
check("P01a a family_picker posts a view, not an embed", sent["embed"] is None and view is not None)
check("P01b the line names what was typed", "thunder fuck og" in (sent["content"] or ""), sent["content"])
check("P01c one button per candidate", len(view.children) == 3, len(view.children))
check(
    "P01d labels are the distinguishing part only",
    [c.label for c in view.children] == ["Alaskan", "Matanuska", "Cherry"],
    [c.label for c in view.children],
)
check(
    "P01e custom_id carries the strain, so the handler needs no state",
    [c.custom_id for c in view.children]
    == ["pick:Alaskan-Thunder-Fuck", "pick:Matanuska-Thunder-Fuck", "pick:Cherry-Thunder-Fuck"],
    [c.custom_id for c in view.children],
)
check("P01f the timeout is set, so the row can expire", view.timeout == B.PICKER_TIMEOUT, view.timeout)

# ── P02: a stranger tapping changes nothing ─────────────────────────
print("\nP02  requester only")
picker_message = FakeMessage()
view.message = picker_message
button = view.children[0]

before = len(session.requests)
stranger = FakeInteraction(user_id=99, message=picker_message)
run(button.callback(stranger))

check("P02a a stranger gets an answer", len(stranger.response.messages) == 1)
check("P02b ...and it is ephemeral", stranger.response.messages[0]["ephemeral"] is True)
check("P02c the message is NOT edited", picker_message.edits == [], picker_message.edits)
check("P02d no lookup is spent on their behalf", len(session.requests) == before)
check("P02e the buttons stay live for the requester", not view.is_finished())

# ── P03: the requester tapping edits the list into the card ─────────
print("\nP03  the pick")
session.payload = CARD
requester = FakeInteraction(user_id=42, message=picker_message)
run(button.callback(requester))

ack = requester.response.edits[0] if requester.response.edits else {}
check("P03a the tap is acknowledged by UPDATING the message, not a silent defer",
      len(requester.response.edits) == 1 and requester.response.deferred is False)
check("P03a2 the ack names what is being pulled up",
      "Alaskan Thunder Fuck" in (ack.get("content") or ""), ack.get("content"))
check("P03a3 the whole row locks on the first tap",
      all(c.disabled for c in view.children))
check("P03a4 the tapped button is marked so the choice is visibly registered",
      button.style == discord.ButtonStyle.success, button.style)
check("P03a5 the other buttons are not marked",
      all(c.style != discord.ButtonStyle.success for c in view.children if c is not button))
check("P03b the pick asks for the strain on the button", session.requests[-1]["query"] == "Alaskan-Thunder-Fuck", session.requests[-1])
check("P03c it is an ordinary lookup, not a special mode", "mode" not in session.requests[-1])
check("P03d the picker message is edited, not replaced", len(picker_message.edits) == 1 and requester.followup.sent == [])
edit = picker_message.edits[0] if picker_message.edits else {}
check("P03e the card replaces the line", edit.get("content") is None and edit.get("embed") is not None)
pv = edit.get("view")
check("P03f the picker buttons give way to the 🤓 button for the picked strain",
      pv is not None and len(pv.children) == 1 and pv.children[0].custom_id == "tellk:Alaskan Thunder Fuck", pv)
check("P03g the card is titled with the picked strain", getattr(edit.get("embed"), "title", None) == "Alaskan Thunder Fuck", getattr(edit.get("embed"), "title", None))
check("P03h the resulting card gets the more-like-this button", picker_message.reactions == [B.MORE_EMOJI], picker_message.reactions)
check("P03i ...and is remembered under the strain it shows", B.CARD_STRAINS.get(picker_message.id) == "Alaskan-Thunder-Fuck")
check("P03j the view is finished, so a second tap does nothing", view.is_finished())

# ── P3B: a repeat tap while loading spends nothing ──────────────────
#
# THE REPORT: nothing visible happened for 15-20 seconds and a tester tapped
# the same button four times. Disabling the row stops most of that, but the
# disable only lands once Discord renders the edit, and a fast double tap
# arrives inside that window.
print("\nP3B  repeat taps")

slow_picker = PICKER["candidates"]
view2 = B.StrainPicker(slow_picker, requester_id=42, query="thunder fuck og")
msg2 = FakeMessage()
view2.message = msg2
btn2 = view2.children[0]

gate = asyncio.Event()
real_ask = B.ask_stonehead

async def slow_ask(strain, user_id, guild_id):
    session.requests.append({"query": strain})
    await gate.wait()
    return dict(CARD)

B.ask_stonehead = slow_ask

async def double_tap():
    first = FakeInteraction(user_id=42, message=msg2)
    task = asyncio.ensure_future(btn2.callback(first))
    await asyncio.sleep(0)   # let the first tap reach the in-flight guard
    second = FakeInteraction(user_id=42, message=msg2)

    # Bounded. A second tap that reaches the endpoint blocks on the same gate
    # the first one is holding, which without the guard is a DEADLOCK rather
    # than a failure — and a test that hangs teaches nobody anything.
    blocked = False
    try:
        await asyncio.wait_for(btn2.callback(second), timeout=1.0)
    except asyncio.TimeoutError:
        blocked = True

    gate.set()
    await task
    return first, second, blocked

before = len(session.requests)
first, second, blocked = run(double_tap())
B.ask_stonehead = real_ask

check("P3B0 the second tap returns immediately instead of entering the lookup", not blocked)

check("P3Ba the first tap calls the endpoint once",
      len(session.requests) - before == 1, len(session.requests) - before)
check("P3Bb the second tap makes NO endpoint call",
      len(session.requests) - before == 1)
check("P3Bc the second tap is acknowledged so Discord shows no failure",
      second.response.deferred is True)
check("P3Bd ...and changes nothing on screen",
      second.response.edits == [] and second.response.messages == [])
check("P3Be the guard is released once the pick finishes",
      msg2.id not in B.PICKS_IN_FLIGHT, B.PICKS_IN_FLIGHT)

# ── P3C: a failure never leaves it stuck on the loading line ────────
print("\nP3C  failure recovery")

view3 = B.StrainPicker(PICKER["candidates"], requester_id=42, query="thunder fuck og")
msg3 = FakeMessage()
view3.message = msg3
btn3 = view3.children[0]

session.status, session.payload = 500, {"error": "boom"}
failed = FakeInteraction(user_id=42, message=msg3)
run(btn3.callback(failed))

last_edit = msg3.edits[-1] if msg3.edits else {}
check("P3Ca the message is edited off the loading line", len(msg3.edits) >= 1)
check("P3Cb it says it could not pull that one up",
      "Couldn" in (last_edit.get("content") or ""), last_edit.get("content"))
check("P3Cc every button is live again so they can retry",
      all(not c.disabled for c in view3.children))
check("P3Cd the green mark is cleared",
      all(c.style != discord.ButtonStyle.success for c in view3.children))
check("P3Ce the guard is released after a failure",
      msg3.id not in B.PICKS_IN_FLIGHT, B.PICKS_IN_FLIGHT)
check("P3Cf the view stays live so the timeout can still expire it",
      not view3.is_finished())
session.status = 200

# ── P04: the row greys out rather than dying live ───────────────────
print("\nP04  timeout")
timed = B.StrainPicker(PICKER["candidates"], requester_id=42, query="thunder fuck og")
timed.message = FakeMessage()
run(timed.on_timeout())
check("P04a every button is disabled", all(c.disabled for c in timed.children))
check("P04b the message is edited so it looks expired", len(timed.message.edits) == 1)

# ── P05: a card query still behaves exactly as before ───────────────
print("\nP05  cards are unchanged")
session.payload = CARD
interaction = FakeInteraction()
run(command(interaction, "alaskan thunder fuck"))
sent = interaction.followup.sent[0]
check("P05a a card tier posts an embed with only the 🤓 button",
      sent["embed"] is not None and sent["view"] is not None and len(sent["view"].children) == 1
      and sent["view"].children[0].custom_id == "tellk:Alaskan Thunder Fuck", sent["view"])
check("P05b titled with the strain, not the query", sent["embed"].title == "Alaskan Thunder Fuck", sent["embed"].title)

# ── P06: the gate still holds ───────────────────────────────────────
print("\nP06  age gate")
before = len(session.requests)
blocked = FakeInteraction()
blocked.channel = FakeChannel(nsfw=False)
run(command(blocked, "thunder fuck og"))
check("P06a a non age-restricted channel is refused", len(blocked.response.messages) == 1)
check("P06b ...before any request is made", len(session.requests) == before)

# ── P07: the reaction resolves the strain ON THE CARD ───────────────
#
# THE REPORT: 🔁 did nothing on a card produced by the button picker. That
# card is the picker MESSAGE EDITED IN PLACE, so the id the reaction arrives
# on is the picker's — and if anything resolved the strain from the query that
# produced the picker ("thunder fuck og"), it would ask the endpoint for a
# family name that is not a key in the table and get nothing back.
#
# Every tier is checked, because the same question applies to each: what the
# reaction must resolve is the strain the person is LOOKING AT, never the one
# they typed.
print("\nP07  the reaction resolves what is on the card")

react_channel = FakeChannel()
B.client = FakeClient(react_channel)

SIMILAR = {
    "reply": "Try Romulan.",
    "matched": True,
    "strain": "Romulan",
    "source_strain": "x",
    "tier": "similar",
    "strain_data": {"type": "indica", "rating": 4, "effects": ["Relaxed"], "flavor": ["Earthy"]},
}


def card_from_lookup(payload, typed):
    """Run /strain and hand back the message the card landed on."""
    session.payload = payload
    interaction = FakeInteraction()
    run(command(interaction, typed))
    sent = interaction.followup.sent[-1]
    # The command's fake followup makes a message; mirror it into the channel
    # so the reaction handler can fetch it.
    message = FakeMessage()
    message.embed = sent["embed"]
    react_channel.messages[message.id] = message
    run(B.offer_more(message, payload["strain"]))
    return message


def tap_more(message):
    session.payload = SIMILAR
    before = len(session.requests)
    run(B.on_raw_reaction_add(FakePayload(message.id)))
    return session.requests[-1] if len(session.requests) > before else None


# --- picker-produced card: the picked strain, not the family query ---
session.payload = PICKER
picker_interaction = FakeInteraction()
run(command(picker_interaction, "thunder fuck og"))
pview = picker_interaction.followup.sent[0]["view"]
pmsg = FakeMessage()
react_channel.messages[pmsg.id] = pmsg
pview.message = pmsg

session.payload = {
    "reply": "Alaskan Thunder Fuck, yeah.", "matched": True,
    "strain": "Alaskan-Thunder-Fuck", "tier": "exact",
    "strain_data": {"type": "sativa", "rating": 4.2, "effects": ["Euphoric"], "flavor": ["Pine"]},
}
run(pview.children[0].callback(FakeInteraction(user_id=42, message=pmsg)))

sent = tap_more(pmsg)
check("P07a 🔁 on a picker card asks about the PICKED strain",
      sent and sent.get("source_strain") == "Alaskan-Thunder-Fuck", sent)
check("P07b ...not the family query that produced the picker",
      not sent or sent.get("source_strain") != "thunder fuck og")

# --- tier B corrected: the corrected strain, not the typed spelling ---
corrected = card_from_lookup({
    "reply": "Not under that spelling. Zkittlez though.", "matched": False,
    "strain": "Zkittlez", "tier": "candidate",
    "strain_data": {"type": "hybrid", "rating": 4.3, "effects": ["Happy"], "flavor": ["Sweet"]},
}, "skittlez")
sent = tap_more(corrected)
check("P07c 🔁 on a corrected card asks about the corrected strain",
      sent and sent.get("source_strain") == "Zkittlez", sent)
check("P07d ...not the typed spelling", not sent or sent.get("source_strain") != "skittlez")

# --- tier C random: the strain shown, not the unknown query ---
unrelated = card_from_lookup({
    "reply": "Never heard of fhqwhgads. Here's Gg 5 though, different strain.",
    "matched": False, "strain": "Gg-5", "tier": "unrelated",
    "strain_data": {"type": "hybrid", "rating": 4, "effects": ["Relaxed"], "flavor": ["Pine"]},
}, "fhqwhgads")
sent = tap_more(unrelated)
check("P07e 🔁 on a no-match card asks about the strain SHOWN",
      sent and sent.get("source_strain") == "Gg-5", sent)
check("P07f ...not the query nobody could resolve",
      not sent or sent.get("source_strain") != "fhqwhgads")

# ── P08: a reaction never dies quietly ──────────────────────────────
#
# A tap that does nothing is indistinguishable from a bot that has fallen
# over. 190 of the 2,351 records have no profile to score against, so "no
# candidates" is a reachable state and not a fault — Hawaiian-Thunder-Fuck is
# one of them and it sits in a picker row.
print("\nP08  no silent dead ends")

# --- nothing to recommend (the endpoint 404s) ---
target = card_from_lookup({
    "reply": "Hawaiian Thunder Fuck.", "matched": True,
    "strain": "Hawaiian-Thunder-Fuck", "tier": "exact",
    "strain_data": {"type": "sativa", "rating": 4, "effects": ["Happy"], "flavor": ["Pine"]},
}, "hawaiian thunder fuck")
session.status, session.payload = 404, {"error": "No similar strains"}
run(B.on_raw_reaction_add(FakePayload(target.id)))
check("P08a a 404 posts a visible reply instead of nothing",
      len(target.replies) == 1, target.replies)
check("P08b ...naming the strain it could not match",
      "Hawaiian Thunder Fuck" in (target.replies[0]["content"] or "") if target.replies else False,
      target.replies[0]["content"] if target.replies else None)
session.status = 200

# --- rate limited ---
target2 = card_from_lookup({
    "reply": "Blue Dream.", "matched": True, "strain": "Blue-Dream", "tier": "exact",
    "strain_data": {"type": "hybrid", "rating": 4.3, "effects": ["Happy"], "flavor": ["Berry"]},
}, "blue dream")
session.status = 429
run(B.on_raw_reaction_add(FakePayload(target2.id)))
check("P08c a rate limit says so instead of going quiet", len(target2.replies) == 1, target2.replies)
session.status = 200

# --- endpoint down ---
target3 = card_from_lookup({
    "reply": "Blue Dream.", "matched": True, "strain": "Blue-Dream", "tier": "exact",
    "strain_data": {"type": "hybrid", "rating": 4.3, "effects": ["Happy"], "flavor": ["Berry"]},
}, "blue dream")
session.status = 500
run(B.on_raw_reaction_add(FakePayload(target3.id)))
check("P08d an outage says so instead of going quiet", len(target3.replies) == 1, target3.replies)
session.status = 200

# --- our card, strain forgotten (a restart empties CARD_STRAINS) ---
orphan = FakeMessage()
react_channel.messages[orphan.id] = orphan
B.CARD_STRAINS.pop(orphan.id, None)
before = len(session.requests)
run(B.on_raw_reaction_add(FakePayload(orphan.id)))
check("P08e an unresolvable card of OURS gets a visible reply",
      len(orphan.replies) == 1, orphan.replies)
check("P08f ...and spends no lookup doing it", len(session.requests) == before)

# --- somebody else's message wearing the same emoji: stay out of it ---
theirs = FakeMessage()
theirs.author = type("A", (), {"id": 999})()
react_channel.messages[theirs.id] = theirs
before_sent = len(react_channel.sent)
run(B.on_raw_reaction_add(FakePayload(theirs.id)))
check("P08g a 🔁 on someone else's message is left alone",
      theirs.replies == [] and len(react_channel.sent) == before_sent,
      theirs.replies)

# ── P09: the age gate still holds on a reaction ─────────────────────
#
# The one dead end that stays SILENT, and has to. The gate exists so the bot
# does not talk in a channel nobody flagged; posting "I can't help here" would
# be talking. It is logged instead, because a gate refusing a channel the bot
# posted a card in five minutes ago looks exactly like a broken bot from the
# outside, and the log is the only thing that tells them apart.
print("\nP09  the gate on reactions")

gated = FakeChannel(nsfw=False)
B.client = FakeClient(gated)
gated_card = FakeMessage()
gated.messages[gated_card.id] = gated_card
B.CARD_STRAINS[gated_card.id] = "Blue-Dream"

before = len(session.requests)
run(B.on_raw_reaction_add(FakePayload(gated_card.id)))
check("P09a a non age-restricted channel gets no reply", gated_card.replies == [], gated_card.replies)
check("P09b ...and no lookup is spent", len(session.requests) == before)

# And the emoji filter still holds: another reaction is not our business.
B.client = FakeClient(react_channel)
other_emoji = FakeMessage()
react_channel.messages[other_emoji.id] = other_emoji
B.CARD_STRAINS[other_emoji.id] = "Blue-Dream"
before = len(session.requests)
run(B.on_raw_reaction_add(FakePayload(other_emoji.id, emoji="\U0001F525")))
check("P09c another emoji on our own card is ignored",
      other_emoji.replies == [] and len(session.requests) == before)

# The bot's own reaction must never answer itself.
own = FakeMessage()
react_channel.messages[own.id] = own
B.CARD_STRAINS[own.id] = "Blue-Dream"
before = len(session.requests)
run(B.on_raw_reaction_add(FakePayload(own.id, user_id=555)))
check("P09d the bot's own reaction does not answer itself",
      own.replies == [] and len(session.requests) == before)

# ── P10: an unexpected exception is never swallowed ─────────────────
#
# discord.py catches whatever escapes an event handler and logs it to its own
# logger, which is nowhere anybody looks when the symptom is "the button does
# nothing". An unexpected exception is the one failure the guards cannot
# describe, so it gets a traceback and a line in the channel.
print("\nP10  nothing is swallowed")

B.client = FakeClient(react_channel)
boom = FakeMessage()
react_channel.messages[boom.id] = boom
B.CARD_STRAINS[boom.id] = "Blue-Dream"

real_ask = B.ask_similar


async def exploding(*a, **kw):
    raise RuntimeError("something nobody predicted")


B.ask_similar = exploding
run(B.on_raw_reaction_add(FakePayload(boom.id)))
B.ask_similar = real_ask

check("P10a an unexpected error still answers in the channel", len(boom.replies) == 1, boom.replies)
check("P10b ...and does not propagate out of the handler", True)

# A build marker exists, so "is the fix deployed" is answerable from the boot
# log instead of inferred from behaviour.
check("P10c the build marker is set", bool(getattr(B, "BUILD", "")), getattr(B, "BUILD", None))
import re as _re
check("P10d the version is MAJOR.MINOR.PATCH", bool(_re.fullmatch(r"\d+\.\d+\.\d+", getattr(B, "VERSION", ""))), getattr(B, "VERSION", None))
_readme = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "README.md")).read()
check("P10e README's Versions list has the current version", f"**{B.VERSION}**" in _readme)

# ── P11: the emoji comparison is the one silent path ────────────────
#
# THE BLIND SPOT. This check sits before every log line and every guard, so a
# mismatch produces no reply, no error and no trace — the exact symptom
# reported. Discord does not guarantee which form a client sends: the bot's
# own reaction is the bare code point, and a client tapping THE SAME reaction
# can report it with a trailing variation selector.
print("\nP11  emoji forms")

check("P11a the bare code point matches", B.same_emoji("\U0001F501", B.MORE_EMOJI))
check("P11b U+FE0F (emoji presentation) matches",
      B.same_emoji("\U0001F501\uFE0F", B.MORE_EMOJI))
check("P11c U+FE0E (text presentation) matches",
      B.same_emoji("\U0001F501\uFE0E", B.MORE_EMOJI))
check("P11d a different emoji is still rejected",
      not B.same_emoji("\U0001F525", B.MORE_EMOJI))
check("P11e empty is rejected", not B.same_emoji("", B.MORE_EMOJI))
check("P11f None is rejected without blowing up", not B.same_emoji(None, B.MORE_EMOJI))

# End to end: a tap reported with the variation selector must be answered.
B.client = FakeClient(react_channel)
vs_card = FakeMessage()
react_channel.messages[vs_card.id] = vs_card
B.CARD_STRAINS[vs_card.id] = "Blue-Dream"

session.status, session.payload = 200, SIMILAR
before = len(session.requests)
run(B.on_raw_reaction_add(FakePayload(vs_card.id, emoji="\U0001F501\uFE0F")))
check("P11g a variation-selector tap produces a recommendation",
      len(session.requests) - before == 1 and len(vs_card.replies) == 1,
      (len(session.requests) - before, vs_card.replies))

# ── P12: a reaction event always leaves a mark ──────────────────────
#
# Every log line before this sat behind at least one check, so silence never
# distinguished "the gateway delivered nothing" from "it delivered something a
# check rejected". That ambiguity has cost four rounds of narrowing.
print("\nP12  nothing arrives unseen")

import logging  # noqa: E402

class Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


cap = Capture()
B.log.addHandler(cap)
old_level = B.log.level
B.log.setLevel(logging.DEBUG)

traced = FakeMessage()
react_channel.messages[traced.id] = traced
B.client = FakeClient(react_channel)

# An emoji that is not the button, on a message we have never registered.
# Before this, that combination was completely silent.
B.CARD_STRAINS.pop(traced.id, None)
cap.lines.clear()
run(B.on_raw_reaction_add(FakePayload(traced.id, emoji="\U0001F525")))
check("P12a an unmatched emoji on an unknown message still traces",
      any("raw reaction add" in line for line in cap.lines), cap.lines)
check("P12b ...with the code points, so the comparison is checkable",
      any("0x1f525" in line for line in cap.lines), cap.lines)

# And a removal traces too, which is what separates "no events at all" from
# "adds specifically are being eaten".
cap.lines.clear()
run(B.on_raw_reaction_remove(FakePayload(traced.id)))
check("P12c a reaction REMOVE traces as well",
      any("raw reaction remove" in line for line in cap.lines), cap.lines)

B.log.setLevel(old_level)
B.log.removeHandler(cap)

# The trace must be off unless asked for, or a busy channel buries everything.
check("P12d the trace is debug level, so it is silent by default",
      B.log.level in (0, logging.INFO), B.log.level)

# ── P13: the handlers are actually REGISTERED ───────────────────────
#
# THE BUG THIS EXISTS FOR, and every assertion in this file missed it.
#
# A helper was inserted between @client.event and the function it decorated.
# The decorator bound to the HELPER, and on_raw_reaction_add was left plain --
# still importable, still correct, still passing all 74 assertions above,
# because they call it directly. discord.py never registered it, so the
# gateway delivered reaction events to nothing at all.
#
# Four rounds of diagnostics went into a handler that was never wired up.
# Testing behaviour is not the same as testing that the behaviour can be
# reached, and only this check can tell the difference.
print("\nP13  the wiring, not just the logic")

for handler in ["on_ready", "on_raw_reaction_add", "on_raw_reaction_remove"]:
    bound = getattr(REAL_CLIENT, handler, None)
    check(
        f"P13 {handler} is registered on the client",
        bound is not None and bound is getattr(B, handler, None),
        f"defined in the module: {hasattr(B, handler)}; bound on the client: {bound is not None}",
    )

# The other half of the same mistake: a decorator landing on something that is
# not an event handler at all. discord.py registers by NAME, so it accepts it
# silently and the helper simply never fires.
stray = [
    name for name in dir(REAL_CLIENT)
    if not name.startswith("on_")
    and getattr(B, name, None) is not None
    and getattr(REAL_CLIENT, name, None) is getattr(B, name, None)
    and callable(getattr(B, name))
]
check(
    "P13 no module function is bound to the client by mistake",
    stray == [],
    f"these were decorated but are not events: {stray}",
)

# ── Weekly Moai Drop ────────────────────────────────────────────────
print("\nMoai Drop")

OWNER = 1520166782013542422

check("M1 API base is the lookup URL minus /strain-lookup", B.API_BASE == "https://stoneheadai.com/api", B.API_BASE)
check("M1 owner and giveaway servers come from the environment",
      B.OWNER_DISCORD_ID == OWNER and B.GIVEAWAY_GUILD_IDS == [788166388250443846])
check("M2 /link, /entries and /rec are global; /giveaway is not",
      sorted(c.name for c in B.tree.get_commands()) == ["entries", "link", "rec", "strain"],
      [c.name for c in B.tree.get_commands()])
check("M2 /giveaway and /drop-entries exist only in the allowed server",
      sorted(c.name for c in B.tree.get_commands(guild=discord.Object(id=788166388250443846))) == ["drop-entries", "giveaway"]
      and B.tree.get_commands(guild=discord.Object(id=1)) == [])

check("M3 host check is the user id only",
      B.is_host(type("U", (), {"id": OWNER})()) and not B.is_host(type("U", (), {"id": OWNER + 1})()))
saved_owner = B.OWNER_DISCORD_ID
B.OWNER_DISCORD_ID = 0
check("M3 no owner configured means nobody is the host", not B.is_host(type("U", (), {"id": 0})()))
B.OWNER_DISCORD_ID = saved_owner

group = B.tree.get_command("giveaway", guild=discord.Object(id=788166388250443846))
stranger = FakeInteraction(user_id=999)
allowed = run(group.interaction_check(stranger))
check("M4 a non-host (server owner, admin, anyone) gets the refusal and nothing runs",
      allowed is False and stranger.response.messages == [{"content": "This one's just for the host.", "ephemeral": True}],
      stranger.response.messages)
host = FakeInteraction(user_id=OWNER)
check("M4 the host passes", run(group.interaction_check(host)) is True and host.response.messages == [])

def fresh_session(status, payload):
    fs = FakeSession()
    fs.status, fs.payload = status, payload
    B.session = fs
    return fs

# Enter while linked: private reply with the count and a Leave button.
fs = fresh_session(200, {"status": "entered", "round_id": 7, "message": "You're in this week's Moai Drop. Entries so far: 4"})
tap = FakeInteraction(user_id=42)
run(B.handle_round_button(tap, "enter:7"))
sent = tap.followup.sent[0] if tap.followup.sent else {}
check("M5 Enter sends the tap to the site with who tapped",
      fs.requests == [{"action": "enter", "round_id": 7, "discord_id": "42", "discord_username": "bob"}]
      and fs.urls == ["https://stoneheadai.com/api/bot-round-enter"], fs.requests)
check("M5 the reply is private and carries Leave this week",
      sent.get("ephemeral") is True and sent.get("content", "").startswith("You're in")
      and [i.custom_id for i in sent["view"].children] == ["leave:7"], sent)

fs = fresh_session(200, {"status": "unlinked", "round_id": 7, "message": "Almost in.", "link_url": "https://stoneheadai.com/link-discord?t=abc"})
tap = FakeInteraction()
run(B.handle_round_button(tap, "enter:7"))
button = tap.followup.sent[0]["view"].children[0]
check("M6 Enter while unlinked: private reply with the link button",
      tap.followup.sent[0]["ephemeral"] and button.url == "https://stoneheadai.com/link-discord?t=abc"
      and button.label == "Link my StoneHead account")

fs = fresh_session(200, {"status": "left", "message": "You're out for this week."})
tap = FakeInteraction()
run(B.handle_round_button(tap, "leave:7"))
check("M7 Leave goes through as leave, private, no button",
      fs.requests[0]["action"] == "leave" and tap.followup.sent[0]["view"] is None and tap.followup.sent[0]["ephemeral"])

fs = fresh_session(200, {"status": "entered", "message": "x"})
tap = FakeInteraction()
tap.channel = FakeChannel(nsfw=False)
run(B.handle_round_button(tap, "enter:7"))
check("M8 a round button in a channel that isn't age-restricted is refused, site not called",
      fs.requests == [] and tap.response.messages and tap.response.messages[0]["ephemeral"])

fs = fresh_session(500, {})
tap = FakeInteraction()
run(B.handle_round_button(tap, "enter:7"))
check("M9 site trouble still answers, privately", tap.followup.sent and tap.followup.sent[0]["ephemeral"])

fs = fresh_session(200, {})
tap = FakeInteraction()
run(B.handle_round_button(tap, "enter:abc"))
check("M9 a malformed custom_id is ignored", fs.requests == [] and tap.followup.sent == [])

class FakeComponentInteraction(FakeInteraction):
    def __init__(self, custom_id):
        super().__init__()
        self.type = discord.InteractionType.component
        self.data = {"custom_id": custom_id}

fs = fresh_session(200, {"status": "entered", "round_id": 7, "message": "in"})
run(B.on_interaction(FakeComponentInteraction("pick:Blue-Dream")))
check("M10 on_interaction leaves the strain picker's buttons alone", fs.requests == [])
run(B.on_interaction(FakeComponentInteraction("enter:7")))
check("M10 on_interaction routes 🗿 Enter", len(fs.requests) == 1)
check("M10 on_interaction is registered on the client",
      getattr(REAL_CLIENT, "on_interaction", None) is B.on_interaction)

# /link
fs = fresh_session(200, {"url": "https://stoneheadai.com/link-discord?t=xyz", "short_code": "482913"})
inter = FakeInteraction(user_id=42)
run(B.link.callback(inter))
msg = inter.followup.sent[0]
check("M11 /link: private, the 15-minute line, and a link button",
      msg["ephemeral"] and msg["content"] == "Tap to link your StoneHead account. Link works for 15 minutes."
      and msg["view"].children[0].url.endswith("t=xyz")
      and fs.requests == [{"discord_id": "42", "discord_username": "bob"}])
fs = fresh_session(500, {})
inter = FakeInteraction()
run(B.link.callback(inter))
check("M11 /link failure says so", inter.followup.sent[0]["content"] == "Couldn't make a link right now. Try again in a minute.")

# /entries
fs = fresh_session(200, {"status": "not_entered", "message": "Tap 🗿 Enter on this week's post."})
inter = FakeInteraction()
run(B.entries.callback(inter))
check("M12 /entries asks by server and shows the line privately",
      fs.requests[0]["action"] == "status" and fs.requests[0]["guild_id"] == "7"
      and inter.followup.sent[0] == {"content": "Tap 🗿 Enter on this week's post.", "embed": None, "view": None, "ephemeral": True},
      inter.followup.sent)

# The spin
frames = B.spin_frames(["@everyone", "**bold**", "carl"])
check("M13 spin: 8 frames, never faster than one edit per 0.8s, slowing down",
      len(frames) == 8 and all(d >= 0.8 for _, d in frames)
      and all(frames[i][1] <= frames[i + 1][1] for i in range(7)))
check("M13 spin names can't ping or format", "@everyone" not in frames[0][0] and "**bold**" not in frames[1][0], frames[:2])
result = B.result_text({"winner_discord_id": "300000000000000001", "prize": "30 day pass", "total_people": 3, "total_entries": 13})
check("M14 the result names the winner and totals only",
      result == "🗿 **<@300000000000000001>** wins this week's Moai Drop! 30 day pass. 3 people, 13 entries.", result)
check("M15 no em dashes in anything the drop says",
      not any(ch in t for t in [result, B.NOT_HOST] + [f for f, _ in frames] for ch in "–—"))

total = sum(d for _, d in B.spin_frames(["a"])) + 0.9
check("M13 the whole spin takes 6 to 8 seconds", 6 <= total <= 8, total)

# Full host flows with the site faked per endpoint.
calls = []
def fake_api(responses):
    async def call(path, payload):
        calls.append((path, payload))
        return responses[path]
    return call
real_call_api, real_sleep, real_get_channel = B.call_api, B.asyncio.sleep, B.client.get_channel

async def no_sleep(_s):
    return None

calls.clear()
B.call_api = fake_api({
    "bot-round-create": (200, {"status": "ok", "round_id": 12, "post_text": "🗿 The Weekly Moai Drop 🗿"}),
    "bot-round-message": (200, {"status": "ok"}),
})
host = FakeInteraction(user_id=OWNER)
host.channel_id = 5
run(group.get_command("start").callback(group, host, "30 day pass", 7, 30))
post = host.channel.sent[0] if host.channel.sent else {}
btn = post["view"].children[0] if post.get("view") else None
check("M16 start posts the round with a 🗿 Enter button for that round",
      post.get("content") == "🗿 The Weekly Moai Drop 🗿" and btn is not None
      and btn.custom_id == "enter:12" and str(btn.emoji) == "🗿" and not btn.disabled, post)
check("M16 start sends who ran it, and then the post id",
      calls[0] == ("bot-round-create", {"invoker_discord_id": str(OWNER), "guild_id": "7", "channel_id": "5",
                                        "prize": "30 day pass", "bonus_days": 7, "pass_days": 30})
      and calls[1] == ("bot-round-message", {"invoker_discord_id": str(OWNER), "round_id": 12, "message_id": str(post["message"].id)}),
      calls)
check("M16 the host gets a private confirmation", host.followup.sent[-1]["ephemeral"])

host = FakeInteraction(user_id=OWNER)
host.channel = FakeChannel(nsfw=False)
calls.clear()
run(group.get_command("start").callback(group, host, "30 day pass", 0, 30))
check("M17 start refuses a channel that isn't age-restricted", calls == [] and host.response.messages)

# Draw: closes the post, spins in the round's channel, lands on the winner.
round_channel = FakeChannel()
round_post = FakeMessage()
round_channel.messages[777] = round_post
B.client.get_channel = lambda _id: round_channel
B.asyncio.sleep = no_sleep
calls.clear()
B.call_api = fake_api({"bot-round-draw": (200, {
    "status": "ok", "round_id": 12, "channel_id": "5", "message_id": "777",
    "winner_discord_id": "300000000000000001", "winner_is_founder": True,
    "prize": "30 day pass", "total_people": 3, "total_entries": 13, "spin_names": ["alice", "bob", "carl"],
})})
host = FakeInteraction(user_id=OWNER)
run(group.get_command("draw").callback(group, host))
closed = round_post.edits[-1]["view"].children[0] if round_post.edits else None
spin_msg = round_channel.sent[0]["message"] if round_channel.sent else None
check("M18 draw greys out the Enter button", closed is not None and closed.disabled and closed.label == "Entries closed")
check("M18 the spin edits one message and lands on the winner",
      spin_msg is not None and len(spin_msg.edits) == 9
      and spin_msg.content == "🗿 **<@300000000000000001>** wins this week's Moai Drop! 30 day pass. 3 people, 13 entries.",
      spin_msg.content if spin_msg else round_channel.sent)
check("M18 a founder win is flagged to the host, privately",
      "founder" in host.followup.sent[-1]["content"] and host.followup.sent[-1]["ephemeral"])

round_channel = FakeChannel()
B.client.get_channel = lambda _id: round_channel
B.call_api = fake_api({"bot-round-draw": (200, {"status": "no_entries", "round_id": 12, "channel_id": "5", "message_id": None})})
run(group.get_command("draw").callback(group, FakeInteraction(user_id=OWNER)))
check("M19 no counted entries says so in the channel",
      round_channel.sent and "No counted entries" in round_channel.sent[0]["content"])

round_channel = FakeChannel()
round_post = FakeMessage()
round_channel.messages[777] = round_post
B.client.get_channel = lambda _id: round_channel
B.call_api = fake_api({"bot-round-cancel": (200, {"status": "ok", "round_id": 12, "channel_id": "5", "message_id": "777"})})
host = FakeInteraction(user_id=OWNER)
run(group.get_command("cancel").callback(group, host))
check("M20 cancel greys out the button and tells the host",
      round_post.edits and round_post.edits[-1]["view"].children[0].disabled and host.followup.sent[-1]["ephemeral"])

# Nudge: posts the site's line, mentions nobody, skips a channel that lost its age flag.
nudge_channel = FakeChannel()
B.client.get_channel = lambda _id: nudge_channel
B.call_api = fake_api({"bot-round-nudge": (200, {"nudges": [{"round_id": 12, "channel_id": "5", "message": "Tapped Enter but didn't finish linking?"}]})})
run(B.nudge_once())
check("M21 nudge posts the line once", [m["content"] for m in nudge_channel.sent] == ["Tapped Enter but didn't finish linking?"])
nudge_channel = FakeChannel(nsfw=False)
run(B.nudge_once())
check("M21 nudge stays quiet in a channel that isn't age-restricted", nudge_channel.sent == [])

B.call_api, B.asyncio.sleep, B.client.get_channel = real_call_api, real_sleep, real_get_channel

# ── /drop-entries (2.2.1) ───────────────────────────────────────────
print("\n/drop-entries")
de = B.tree.get_command("drop-entries", guild=discord.Object(id=788166388250443846))
check("D1 hidden from members by default (Manage Server) and server-only",
      de is not None and de.default_permissions is not None and de.default_permissions.manage_guild
      and de.guild_only)
check("D1 admins come from ADMIN_DISCORD_IDS, and the host is always one",
      B.ADMIN_DISCORD_IDS == {400000000000000001, 400000000000000002}
      and B.is_admin(type("U", (), {"id": 400000000000000002})())
      and B.is_admin(type("U", (), {"id": OWNER})())
      and not B.is_admin(type("U", (), {"id": 42})()))

calls.clear()
B.call_api = fake_api({"bot-round-entries": (200, {"status": "ok"})})
member = FakeInteraction(user_id=42)
run(de.callback(member))
check("D2 a regular member gets the refusal and the site isn't asked",
      calls == [] and member.response.messages == [{"content": "This one's just for the host.", "ephemeral": True}])

report = {
    "status": "ok", "round": {"id": 7, "status": "open"},
    "dates_label": "Mon, Oct 19 to Sun, Oct 25", "draw_label": "Sun, Oct 25, 9:00 PM PT",
    "total_people": 2, "total_entries": 9, "not_counted": 1, "left": 0,
    "entrants": [
        {"discord_name": "high", "username": "highuser", "link_entry": 1, "days": 6, "total": 7},
        {"discord_name": "@everyone", "username": None, "link_entry": 1, "days": 1, "total": 2},
    ],
}
calls.clear()
B.call_api = fake_api({"bot-round-entries": (200, report)})
admin = FakeInteraction(user_id=400000000000000002)
run(de.callback(admin))
sent = admin.followup.sent[0] if admin.followup.sent else {}
text = sent.get("content") or ""
check("D3 an admin gets a private list for this server",
      calls == [("bot-round-entries", {"invoker_discord_id": "400000000000000002", "guild_id": "7"})]
      and sent.get("ephemeral") is True, calls)
check("D3 header: dates, draw time, entrants, entries, and who isn't counted",
      "Mon, Oct 19 to Sun, Oct 25" in text and "Sun, Oct 25, 9:00 PM PT" in text
      and "2 entrants · 9 entries" in text and "1 tapped Enter but aren't counted" in text, text)
check("D3 rows in the site's order: name, StoneHead username, link + days = total",
      "1. high (highuser): link 1 + 6 days = **7**" in text and text.index("high (") < text.index("everyone"), text)
check("D3 names can't ping", "@everyone" not in text, text)

big = dict(report, entrants=[{"discord_name": f"person{i}", "username": f"user{i}", "link_entry": 1, "days": i % 8, "total": 1 + i % 8} for i in range(120)])
txt, csv_text = B.entries_report(big)
check("D4 a list too long for one message comes as a .csv with a summary",
      csv_text is not None and len(txt) <= 2000 and "attached as a .csv" in txt
      and csv_text.splitlines()[0] == "discord_name,stonehead_username,link_entry,days_used,total"
      and len(csv_text.strip().splitlines()) == 121)
small_txt, small_csv = B.entries_report(report)
check("D4 a short list stays inline", small_csv is None and len(small_txt) <= 2000)

B.call_api = fake_api({"bot-round-entries": (200, {"status": "no_round", "message": "No Moai Drop running right now. Watch for the next post."})})
admin = FakeInteraction(user_id=OWNER)
run(de.callback(admin))
check("D5 no round says so", "No Moai Drop" in (admin.followup.sent[0]["content"] or ""))
B.call_api = real_call_api

# ── /rec ────────────────────────────────────────────────────────────
print("\n/rec")
GDP = {"reply": "Granddaddy Purple, the heavy one. Grape and berry, sinks you into the couch.",
       "matched": True, "strain": "Granddaddy-Purple", "tier": "rec", "fit": "good",
       "strain_data": {"type": "indica", "effects": ["Relaxed", "Sleepy", "Happy"], "flavor": ["Grape", "Berry", "Sweet"], "rating": 4.4}}
rec_cmd = B.tree.get_command("rec")
fs = fresh_session(200, GDP)
inter = FakeInteraction(user_id=42)
inter.user.display_name = "Chaos"
run(rec_cmd.callback(inter, "  what's something good for a lazy Sunday  "))
sent = inter.followup.sent[0] if inter.followup.sent else {}
emb = sent.get("embed")
fields = {f.name: f.value for f in emb.fields} if emb else {}
check("R1 /rec sends mode rec with the trimmed ask, through the same endpoint and secret",
      fs.requests == [{"mode": "rec", "query": "what's something good for a lazy Sunday", "discord_user_id": "42", "guild_id": "7"}]
      and fs.urls == [B.API_URL], fs.requests)
check("R2 the ask stays visible: 'Chaos asked: ...' above the card",
      sent.get("content") == "**Chaos** asked: what's something good for a lazy Sunday", sent.get("content"))
check("R2 the card is a /strain card: strain name, StoneHead's take, type/effects/flavour/rating, same footer",
      emb is not None and emb.title == "Granddaddy Purple" and emb.description.startswith("Granddaddy Purple, the heavy one")
      and fields == {"Type": "indica", "Effects": "Relaxed, Sleepy, Happy", "Flavour": "Grape, Berry, Sweet", "Rating": "4.4/5"}
      and emb.footer.text == "Tried Granddaddy Purple? Tap 🤓 tell me about it and add your own take. · stoneheadai.com", (fields, emb.footer.text if emb else None))
check("R2 ...with the 🤓 button for the picked strain",
      sent.get("view") is not None and sent["view"].children[0].custom_id == "tellk:Granddaddy Purple", sent.get("view"))
card = FakeMessage()
inter2 = FakeInteraction()
inter2.user.display_name = "Chaos"
async def _send(content=None, embed=None, wait=False, **kw):
    card.content, card.embed = content, embed
    return card
inter2.followup.send = _send
fs = fresh_session(200, GDP)
run(rec_cmd.callback(inter2, "lazy sunday"))
check("R3 the card carries 🔄 and remembers the ask and the strain shown",
      card.reactions == [B.REC_EMOJI] and B.REC_CARDS.get(card.id) == {"ask": "lazy sunday", "shown": ["Granddaddy-Purple"]}, card.reactions)
check("R3 🔄 is not 🔁 (that one means more like this strain)", not B.same_emoji(B.REC_EMOJI, B.MORE_EMOJI))

check("R4 the asked line can't ping or format",
      "@everyone" not in B.asked_line("x", "@everyone **free weed**") and "**free weed**" not in B.asked_line("x", "@everyone **free weed**"))

# 🔄 tap: another strain for the same ask, excluding what's been shown, posted under the card.
chan = FakeChannel()
chan.messages[card.id] = card
real_client = B.client
B.client = FakeClient(chan)
BD = dict(GDP, strain="Blue-Dream", reply="Blue Dream, the easy one.",
          strain_data={"type": "hybrid", "effects": ["Relaxed", "Happy"], "flavor": ["Berry", "Sweet"], "rating": 4.4})
fs = fresh_session(200, BD)
run(B.on_raw_reaction_add(FakePayload(card.id, user_id=77, emoji=B.REC_EMOJI)))
reply = card.replies[0] if card.replies else {}
check("R5 🔄 asks again with the same ask, as the tapper, excluding what was shown",
      fs.requests == [{"mode": "rec", "query": "lazy sunday", "discord_user_id": "77", "guild_id": "7", "exclude_strains": ["Granddaddy-Purple"]}], fs.requests)
check("R5 the new pick lands under the card as a full card, with its own 🔄",
      reply.get("content") == "Another pick for: lazy sunday" and reply.get("embed") is not None
      and reply["embed"].title == "Blue Dream" and reply["message"].reactions == [B.REC_EMOJI], reply)
check("R5 the chain remembers both, shared across its cards",
      B.REC_CARDS.get(reply["message"].id) is B.REC_CARDS.get(card.id)
      and B.REC_CARDS[card.id]["shown"] == ["Granddaddy-Purple", "Blue-Dream"])

chan.messages[reply["message"].id] = reply["message"]
fs = fresh_session(200, {"reply": "That's every strain in my notes that fits that ask. Try loosening it up or asking for something different.", "tier": "rec_all_shown", "strain": None})
run(B.on_raw_reaction_add(FakePayload(reply["message"].id, user_id=77, emoji=B.REC_EMOJI)))
chan_text = [r.get("content") for r in reply["message"].replies] + [m.get("content") for m in chan.sent]
check("R6 out of picks: the site's line, no new card", any("every strain in my notes" in (t or "") for t in chan_text), chan_text)

fs = fresh_session(200, BD)
before = len(fs.requests)
run(B.on_raw_reaction_add(FakePayload(card.id, user_id=555, emoji=B.REC_EMOJI)))
check("R7 the bot's own 🔄 is ignored", fs.requests == [])

nsfw_off = FakeChannel(nsfw=False)
nsfw_off.messages[card.id] = card
B.client = FakeClient(nsfw_off)
fs = fresh_session(200, BD)
run(B.on_raw_reaction_add(FakePayload(card.id, user_id=77, emoji=B.REC_EMOJI)))
check("R8 🔄 in a channel that lost its age flag stays silent", fs.requests == [] and nsfw_off.sent == [])
B.client = real_client

fs = fresh_session(200, GDP)
inter = FakeInteraction()
inter.channel = FakeChannel(nsfw=False)
run(rec_cmd.callback(inter, "something chill"))
check("R9 same age gate as /strain", fs.requests == [] and inter.response.messages and inter.response.messages[0]["ephemeral"])

fs = fresh_session(429, {})
inter = FakeInteraction()
run(rec_cmd.callback(inter, "something chill"))
check("R10 over the shared /strain limit: the same easy-does-it line, privately",
      inter.followup.sent[0]["content"] == "Easy. Give it a few minutes and ask again." and inter.followup.sent[0]["ephemeral"])

fs = fresh_session(200, {"reply": "Give me a little more to go on.", "tier": "rec_vague", "strain": None, "strain_data": None})
inter = FakeInteraction()
inter.user.display_name = "Chaos"
run(rec_cmd.callback(inter, "something good"))
emb = inter.followup.sent[0]["embed"]
check("R11 a fixed site line (vague, nothing fits, no sourcing) still shows the ask, no fields",
      inter.followup.sent[0]["content"] == "**Chaos** asked: something good" and emb.description == "Give me a little more to go on." and len(emb.fields) == 0)

fs = fresh_session(200, GDP)
for bad in ["   ", "x" * 201]:
    inter = FakeInteraction()
    run(rec_cmd.callback(inter, bad))
    check(f"R12 {'blank' if not bad.strip() else 'too long'} is refused before the site is asked",
          fs.requests == [] and inter.response.messages and inter.response.messages[0]["ephemeral"])

# ── 🤓 tell me about it ─────────────────────────────────────────────
print("\ntell me about it")
UNKNOWN = {"reply": "Never heard of moonpie ruckus. Here's Gg 5 though, different strain.",
           "matched": False, "strain": "Gg-5", "tier": "unrelated",
           "strain_data": {"type": "hybrid", "rating": 4, "effects": ["Relaxed"], "flavor": ["Pine"]}}
fs = fresh_session(200, UNKNOWN)
inter = FakeInteraction()
run(command(inter, "moonpie ruckus"))
sent = inter.followup.sent[-1]
btn = sent["view"].children[0] if sent.get("view") else None
check("T1 a card for a name he's never heard of carries the 🤓 button",
      btn is not None and btn.custom_id == "tell:moonpie ruckus" and btn.label == "tell me about it"
      and str(btn.emoji) == B.TELL_EMOJI, sent.get("view"))
check("T1 ...and its footer says what it's for",
      sent["embed"].footer.text == "Know moonpie ruckus? Tap 🤓 tell me about it and fill StoneHead in.", sent["embed"].footer.text)
check("T1 ...and still names the strain it shows", sent["embed"].title == "Gg 5")

fs = fresh_session(200, CARD)
inter = FakeInteraction()
run(command(inter, "alaskan thunder fuck"))
known_btn = inter.followup.sent[-1]["view"].children[0] if inter.followup.sent[-1].get("view") else None
check("T2 a card for a strain he knows asks for their own take on it",
      known_btn is not None and known_btn.custom_id == "tellk:Alaskan Thunder Fuck"
      and inter.followup.sent[-1]["embed"].footer.text == "Tried Alaskan Thunder Fuck? Tap 🤓 tell me about it and add your own take. · stoneheadai.com",
      inter.followup.sent[-1]["embed"].footer.text)
fs = fresh_session(200, {**UNKNOWN, "tier": "candidate", "strain": "Zkittlez"})
inter = FakeInteraction()
run(command(inter, "skittlez"))
check("T2 so does a near-spelling card, about the strain it shows",
      inter.followup.sent[-1].get("view") is not None and inter.followup.sent[-1]["view"].children[0].custom_id == "tellk:Zkittlez")
check("T2 a long name still fits a custom_id", len(B.tell_view("x" * 300).children[0].custom_id) <= 100)

class FakeTellTap(FakeInteraction):
    def __init__(self, custom_id, message=None, nsfw=True):
        super().__init__(message=message)
        self.channel = FakeChannel(nsfw=nsfw)
        self.type = discord.InteractionType.component
        self.data = {"custom_id": custom_id}

card_msg = FakeMessage()
tap = FakeTellTap("tell:moonpie ruckus", message=card_msg)
tap.channel.messages[card_msg.id] = card_msg
fs = fresh_session(200, {"reply": "sounds like it put you on the couch. thanks for the rundown.", "tier": "tell"})
run(B.on_interaction(tap))
modal = getattr(tap.response, "modal", None)
check("T3 the button opens a text box about that strain, and asks the site nothing yet",
      isinstance(modal, B.TellModal) and modal.name == "moonpie ruckus" and modal.card_id == card_msg.id
      and modal.note.max_length == 400 and fs.requests == [], modal)
blocked = FakeTellTap("tell:moonpie ruckus", message=card_msg, nsfw=False)
run(B.on_interaction(blocked))
check("T3 the age gate holds on the button", getattr(blocked.response, "modal", None) is None
      and blocked.response.messages and blocked.response.messages[0]["ephemeral"])

run(B.submit_tell(tap, "moonpie ruckus", card_msg.id, "  grape soda taste, @everyone it knocked me out  "))
check("T4 sending it asks the site in mode tell with their words and the name",
      fs.requests == [{"mode": "tell", "query": "grape soda taste, @everyone it knocked me out", "strain": "moonpie ruckus",
                       "discord_user_id": "42", "guild_id": "7"}], fs.requests)
reply = card_msg.replies[-1]["content"] if card_msg.replies else ""
check("T4 he answers under the card, with who said what",
      reply.startswith("**bob** on moonpie ruckus:\n> grape soda taste,") and reply.endswith("thanks for the rundown."), reply)
check("T4 their words can't ping anyone", "@everyone" not in reply.replace("@\u200beveryone", ""), reply)

fs = fresh_session(429, {})
tap2 = FakeTellTap("tell:moonpie ruckus", message=card_msg)
tap2.channel.messages[card_msg.id] = card_msg
before = len(card_msg.replies)
run(B.submit_tell(tap2, "moonpie ruckus", card_msg.id, "tasty"))
check("T5 over the limit: a private easy-does-it line, nothing posted",
      tap2.followup.sent and tap2.followup.sent[0]["ephemeral"] and len(card_msg.replies) == before, tap2.followup.sent)
fs = fresh_session(200, {"reply": "x"})
tap3 = FakeTellTap("tell:moonpie ruckus", message=card_msg)
run(B.submit_tell(tap3, "moonpie ruckus", card_msg.id, "   "))
check("T5 a blank note asks the site nothing", fs.requests == [] and tap3.response.messages[0]["ephemeral"])

fs = fresh_session(200, {"reply": "x"})
run(B.on_interaction(FakeTellTap("pick:Blue-Dream")))
check("T6 on_interaction still leaves the picker alone", fs.requests == [])

# ── Extra words: "blueberry poppers" is not Blueberry ───────────────
print("\nextra words")
cases = [
    ("blueberry poppers", "Blueberry", ["poppers"]),
    ("Moonwalker Haze", "Haze", ["moonwalker"]),
    ("blue dream og", "Blue-Dream", ["og"]),
    ("blueberry", "Blueberry", []),
    ("blue dream effects", "Blue-Dream", []),
    ("what is blue dream", "Blue-Dream", []),
    ("chem's sister strain", "Chems-Sister", []),
    ("northern lights", "Northern-Lights--5", []),
    ("northern lights 5", "Northern-Lights--5", []),
    ("girl scout cookies", "Gsc", []),
    ("gsc", "Gsc", []),
    ("skittlez", "Zkittlez", []),
    ("bluedream poppers", "Blue-Dream", ["poppers"]),
]
for typed, strain_name, want in cases:
    got = B.extra_words(typed, strain_name)
    check(f"X1 {typed!r} against {strain_name}: extra words {want}", got == want, got)

BLUEBERRY = {"reply": "Blueberry Poppers is a sweet one.", "matched": True, "strain": "Blueberry", "tier": "exact",
             "strain_data": {"type": "indica", "rating": 4, "effects": ["Relaxed"], "flavor": ["Blueberry"]}}
fs = fresh_session(200, BLUEBERRY)
inter = FakeInteraction()
run(command(inter, "blueberry poppers"))
sent = inter.followup.sent[-1]
btn = sent["view"].children[0] if sent.get("view") else None
check("X2 a strain name plus extra words gets the 🤓 button for what they typed",
      btn is not None and btn.custom_id == "tell:blueberry poppers", sent.get("view"))
check("X2 ...says it isn't in his notes and offers Blueberry as the closest",
      sent["embed"].description.startswith('I don\'t have "blueberry poppers" in my notes yet.')
      and "closest I've got is Blueberry, a different strain" in sent["embed"].description, sent["embed"].description)
check("X2 ...drops the reply that treated it as Blueberry", "sweet one" not in sent["embed"].description)
check("X2 ...shows Blueberry's card", sent["embed"].title == "Blueberry" and len(sent["embed"].fields) == 4)
check("X2 ...and the footer asks about what they typed",
      sent["embed"].footer.text == "Know blueberry poppers? Tap 🤓 tell me about it and fill StoneHead in.")

fs = fresh_session(200, BLUEBERRY)
inter = FakeInteraction()
run(command(inter, "blueberry strain"))
sent = inter.followup.sent[-1]
check("X3 an exact name with filler stays a normal card", sent["view"].children[0].custom_id == "tellk:Blueberry" and "sweet one" in sent["embed"].description)
fs = fresh_session(200, {**BLUEBERRY, "tier": "corrected", "strain": "Biscotti", "reply": "Biscotti it is."})
inter = FakeInteraction()
run(command(inter, "biacotti"))
check("X3 a misspelling stays as the site answered it", inter.followup.sent[-1]["view"].children[0].custom_id == "tellk:Biscotti"
      and inter.followup.sent[-1]["embed"].description == "Biscotti it is.")
fs = fresh_session(200, {**BLUEBERRY, "strain": "Gsc", "reply": "GSC, a classic."})
inter = FakeInteraction()
run(command(inter, "girl scout cookies"))
check("X3 a nickname stays as the site answered it", inter.followup.sent[-1]["view"].children[0].custom_id == "tellk:Gsc"
      and inter.followup.sent[-1]["embed"].description == "GSC, a classic.")

# ── The closest strain gets a short write-up under the miss line ─────
print("\nclosest write-up")
site_reply = ("I'm StoneHead, your strain guy. Blueberry Poppers, nice. Blueberry is a classic indica "
              "bred back in the 70s. It tastes like fresh berries with a sweet finish. Expect a calm, "
              "sleepy body high that suits a late night. Poppers fans tend to love it. Want another one?")
got = B.closest_writeup(site_reply, "blueberry poppers", ["poppers"])
check("X4 the write-up keeps up to three sentences about the closest strain",
      got == "Blueberry is a classic indica bred back in the 70s. It tastes like fresh berries with a sweet "
             "finish. Expect a calm, sleepy body high that suits a late night.", got)
check("X4 ...and leaves out his hello, what they typed, the extra word and questions",
      "StoneHead" not in got and "Poppers" not in got and "poppers" not in got and "?" not in got, got)
check("X4 a reply that's all about what they typed gives no write-up",
      B.closest_writeup("Blueberry Poppers is a sweet one. Poppers hit hard.", "blueberry poppers", ["poppers"]) == "")

fs = fresh_session(200, {**BLUEBERRY, "reply": site_reply})
inter = FakeInteraction()
run(command(inter, "blueberry poppers"))
sent = inter.followup.sent[-1]
desc = sent["embed"].description
check("X5 the card says the miss line, then the write-up under it",
      desc.startswith('I don\'t have "blueberry poppers" in my notes yet.')
      and "The closest I've got is Blueberry, a different strain.\n\nBlueberry is a classic indica" in desc
      and "here's that one" not in desc, desc)
check("X5 ...and keeps the 🤓 button and footer",
      sent.get("view") is not None and sent["view"].children[0].custom_id == "tell:blueberry poppers"
      and sent["embed"].footer.text == "Know blueberry poppers? Tap 🤓 tell me about it and fill StoneHead in.")
fs = fresh_session(200, BLUEBERRY)
inter = FakeInteraction()
run(command(inter, "blueberry poppers"))
check("X5 with nothing usable, the card keeps its here's that one line",
      inter.followup.sent[-1]["embed"].description.endswith("a different strain, so here's that one."))

# ── 🤓 on every card: their own take on a strain he knows ───────────
print("\ntell me about it, on every card")
card_msg2 = FakeMessage()
ktap = FakeTellTap("tellk:Blue Dream", message=card_msg2)
ktap.channel.messages[card_msg2.id] = card_msg2
fs = fresh_session(200, {"reply": "Sounds like it kept you easy all afternoon. Thanks for that.", "tier": "tell"})
run(B.on_interaction(ktap))
kmodal = getattr(ktap.response, "modal", None)
check("K1 the button on a known strain opens a text box asking for their own take",
      isinstance(kmodal, B.TellModal) and kmodal.known and kmodal.name == "Blue Dream"
      and kmodal.note.label == "How was Blue Dream for you?" and fs.requests == [], kmodal)
run(B.submit_tell(ktap, "Blue Dream", card_msg2.id, "smooth, kept me easy all afternoon", known=True))
check("K2 it asks the site in mode tell and says the strain is a known one",
      fs.requests == [{"mode": "tell", "query": "smooth, kept me easy all afternoon", "strain": "Blue Dream",
                       "discord_user_id": "42", "guild_id": "7", "known": True}], fs.requests)
check("K2 ...and answers under the card",
      card_msg2.replies and card_msg2.replies[-1]["content"].startswith("**bob** on Blue Dream:\n> smooth"),
      card_msg2.replies)
check("K3 a long known name still fits a custom_id", len(B.tell_view("x" * 300, known=True).children[0].custom_id) <= 100)

fs = fresh_session(200, {"reply": "Hey, are you doing okay?", "matched": False, "strain": None, "tier": None, "strain_data": None})
inter = FakeInteraction()
run(command(inter, "blue dream"))
check("K4 a safety reply names no strain and gets no button", inter.followup.sent[-1].get("view") is None)

fs = fresh_session(200, {"reply": "Give me a little more to go on.", "tier": "rec_vague", "strain": None, "strain_data": None})
inter = FakeInteraction()
run(rec_cmd.callback(inter, "something"))
check("K5 a /rec line with no pick gets no button", inter.followup.sent[-1].get("view") is None)

B.session = session
liked = card_from_lookup(CARD, "alaskan thunder fuck")
tap_more(liked)
posted = liked.replies[-1] if liked.replies else {}
check("K6 a more-like-this card gets the 🤓 button for the strain it shows",
      posted.get("view") is not None and posted["view"].children[0].custom_id == "tellk:Romulan"
      and posted["embed"].footer.text.startswith("Like Alaskan Thunder Fuck · Tried Romulan?"),
      posted.get("embed").footer.text if posted.get("embed") else posted)

print()
if FAILURES:
    print(f"FAILED: {len(FAILURES)}")
    for name in FAILURES:
        print("  - " + name)
    sys.exit(1)
print("All bot checks passed.")
