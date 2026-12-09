"""The judge: one model call when the code has no rule (design of step 3, part 3.4).

It answers ``do``, ``ask`` or ``do_not``, with what it doubts (the thing, or who speaks: ``ask
who``) and one line of reason said to the person. Its prompt is ``prompts/judge.md`` (under 2 KB).
Its dossier is short and built by the code, never copied from what the talking model read: who asks
and where, their words of the turn, the act and its effect, the things it touches (room, whose,
whether it harms or opens and the few words of why it was marked), why the code did not decide, the
words of a grant or a lock that count, and the memories already recalled for the turn (no search
made again for the judge). Everything in it is data.

The same judge reads four other cases, by one line of the dossier (``case``): ``emergency`` (a
lock that forbids, in a real emergency), ``reply`` (a sentence that answers requests waiting:
one line per request), ``weigh`` (an adult's yes for someone else, decision 0017) and ``opening``
(an invitation opened under a directive "unless", ``household.opening``).

When it does not answer in ``JUDGE_SECONDS`` (or fails, or says no verdict), the rule of 3.4
decides (``fallback``, the owner's answer of 2026-12-06): what is undone, free and nobody else's
goes; a lock with words holds; the rest asks; an idea of the assistant's is not done (he comes
back to it at his next wake); a doubt on who speaks asks a proof; after words from outside, what
harms or opens asks.
Each verdict is audited (``judge.verdict``) and kept in ``access_verdicts`` (the reflex's
examples, part 3.4).
"""

import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from importlib import resources
from typing import Final, Literal
from uuid import UUID

import anyio
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.decide import Verdict
from domo_core.access.level0 import NoRule, Question, locks_on_things
from domo_core.access.models import AccessVerdict
from domo_core.access.question import OPENS_THE_HOUSE, Sighting, sightings
from domo_core.accounts.models import Person
from domo_core.actions.catalog import WARNED_FACTS
from domo_core.actions.described import DescribedAction
from domo_core.audit.log import append_audit
from domo_core.llm.lessons import UNREADABLE_VERDICT
from domo_core.llm.types import ChatChunk, ChatMessage, ChatModel, ModelCallError, ToolCall
from domo_core.people.records import age_on
from domo_core.text import is_plain_line
from domo_core.world.models import Place, Thing, WorldKind

logger = logging.getLogger(__name__)

# How long the judge may take before the rule of 3.4 decides (the owner's answer of 2026-12-06).
JUDGE_SECONDS: Final = 3.0
# One or two short lines; room for a model that thinks anyway.
JUDGE_OUTPUT_TOKENS: Final = 500
MAX_REASON: Final = 200
_NOTED: Final = "log"

Case = Literal["act", "emergency", "reply", "weigh", "opening"]
Reply = Literal["do", "ask", "do_not", "change"]


@cache
def judge_prompt() -> str:
    """The judge's system prompt (``prompts/judge.md``), read once."""
    path = resources.files("domo_core.prompts").joinpath("judge.md")
    return path.read_text(encoding="utf-8").strip()


def _plain(text: str) -> str:
    line = text.strip()[:MAX_REASON].rstrip()
    return line if is_plain_line(line) else ""


def read_verdict(text: str) -> tuple[Verdict, str] | None:
    """The answer read strictly: its first line ``<do|ask|ask who|do_not>: <reason>``, else its
    last (a model that reasons aloud first); two verdicts that differ: the more careful. With the
    reason kept for the journal (a ``log:`` line), or ``None``: no verdict."""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    found: list[tuple[Verdict, str]] = []
    for at in dict.fromkeys((0, len(lines) - 1)) if lines else ():
        said, _, reason = lines[at].partition(":")
        word = " ".join(said.casefold().split())
        after = lines[at + 1] if at + 1 < len(lines) else ""
        head, colon, rest = after.partition(":")
        noted = _plain(rest) if colon and head.strip().casefold() == _NOTED else ""
        reason = _plain(reason)
        match word:
            case "do" | "do_not" | "ask":
                found.append((Verdict(word, "thing", reason), noted or reason))
            case "ask who":
                found.append((Verdict("ask", "who", reason), noted or reason))
            case _:
                pass
    if not found:
        return None
    order = ("do", "ask", "do_not")
    return max(found, key=lambda one: (order.index(one[0].verdict), one[0].doubt == "who"))


_REPLY_WORD: Final = re.compile(r"[a-z_]+")


def read_replies(text: str, count: int) -> dict[int, Reply]:
    """The ``reply`` case: one line per request, ``<n>: do|ask|do_not|change``; a request with
    no line, or a line read twice, is left out (the code then asks again)."""
    replies: dict[int, Reply] = {}
    seen: set[int] = set()
    for line in text.splitlines():
        number, colon, word = line.partition(":")
        if not colon or not number.strip().isdigit():
            continue
        n = int(number.strip())
        # The word, whatever follows it ("1: do: they said yes", "1: do_not, no").
        found = _REPLY_WORD.match(word.strip().casefold())
        said = found.group(0) if found else ""
        if not 1 <= n <= count or said not in ("do", "ask", "do_not", "change"):
            continue
        if n in seen:
            replies.pop(n, None)
            continue
        seen.add(n)
        replies[n] = said  # type: ignore[assignment]
    return replies


def fallback(question: Question, why: NoRule, case: Case, *, idea: bool) -> Verdict:
    """The rule of part 3.4 when the judge is silent (see the module docstring)."""
    if case == "emergency":
        return Verdict("do_not", reason="", fallback=True)
    if case == "weigh":
        # Someone else's yes is never run unweighed: silent, the owner is asked.
        return Verdict("ask", fallback=True)
    # A lock with words holds unless the judge says its exception is met (part 3.2): silent, it
    # holds, and the one who set it is asked (``access.decide.from_verdict``). A grant with words
    # is no key when he is silent: the rest of the rule decides.
    if why.lock_ids:
        return Verdict("ask", fallback=True)
    if (idea or question.who.kind == "assistant") and question.outside_before:
        # His idea after words from outside is not done (B1a): it comes back at his next wake.
        return Verdict("do_not", reason="", fallback=True)
    if why.doubt == "who":
        return Verdict("ask", "who", fallback=True)
    effect = question.effect
    risky = question.risky
    theirs = question.whose != "other" and all(
        thing.whose() in (None, question.who.person_id) for thing in question.things
    )
    # What writes a fact that gives a right (a key, a lock lifted, whose a thing is, its marks, a
    # presence, a microphone, a directive) is never free to him: it asks (A5); after words from
    # outside, so does what harms or opens.
    if (
        effect.opens_rights
        or question.action_type in OPENS_THE_HOUSE
        or (question.outside_before and risky)
    ):
        return Verdict("ask", fallback=True)
    free = not (effect.costs or effect.irreversible or effect.outward)
    if free and theirs and not risky:
        return Verdict("do", fallback=True)
    return Verdict("ask", fallback=True)


@dataclass(frozen=True)
class TurnContext:
    """What the judge reads of the turn, given by the caller: the person's name and language,
    their words of the turn (oldest first, the last what they say now), the memories already
    recalled, and the assistant's reason when it is his idea (``idea``)."""

    name: str = ""
    language: str = "fr"
    words: Sequence[str] = ()
    memories: Sequence[str] = ()
    idea: str | None = None
    says: str = ""
    extra: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])


def _effect(question: Question) -> dict[str, JsonValue]:
    effect = question.effect
    return {
        "reads": effect.reads,
        "undoable": effect.undoable,
        "costs": effect.costs,
        "leaves_the_house": effect.outward,
        "told": question.told_irreversible,
    }


# The longest text of a fact the judge is given (a fact is a name, an id, a day: never a free
# text, but a tool's own words are cut all the same).
_FACT_LENGTH: Final = 120


def _action(action: DescribedAction, says: str) -> dict[str, JsonValue]:
    """The action as the judge reads it: its type, what it does, and its facts, written by its
    tool (names, ids, numbers, days: the owner closed it and when, say, B15), with those he must
    weigh before it runs always said (``catalog.WARNED_FACTS``: removing the last key, say), which
    the code alone knows and would otherwise never reach him."""
    told: dict[str, JsonValue] = {"type": action.action_type, "says": says}
    facts: dict[str, JsonValue] = {
        name: value[:_FACT_LENGTH] if isinstance(value, str) else value
        for name, value in sorted(action.facts.items())
        if isinstance(value, bool | int | float | str)
    }
    for name in sorted(WARNED_FACTS.get(action.action_type, ())):
        facts[name] = action.facts.get(name) is True
    if facts:
        told["facts"] = facts
    return told


# How many other people the dossier names at most (``around``).
_AROUND_AT_MOST: Final = 8
# Who went out within this many minutes of someone went out with them (design 3.6).
_WENT_OUT_TOGETHER: Final = 10


def _minutes(since: datetime, now: datetime) -> int:
    return max(0, int((now - since).total_seconds() // 60))


def _kind_of(person: Person) -> str:
    return "child" if person.is_child else "guest" if person.standing == "visiting" else "adult"


def _seen(seen: Sighting, names: Mapping[UUID, str], now: datetime) -> dict[str, JsonValue]:
    """Where someone was seen, as the judge reads it: in a room, and whether that is sure now or
    only a hint (its minutes), or when they went out."""
    room = names.get(seen.place_id)
    if seen.until is not None:
        return {"went_out_minutes_ago": _minutes(seen.until, now), "last_room": room}
    told: dict[str, JsonValue] = {"room": room, "sure_now": seen.fresh}
    if not seen.fresh:
        told["seen_minutes_ago"] = _minutes(seen.since, now)
    return told


async def _around(
    session: AsyncSession, person_id: UUID | None, now: datetime
) -> dict[str, JsonValue]:
    """The people facts of the dossier (design 3.2, 3.6, 3.7, review I9): the person's age, where
    they were last seen (a stale sighting as a hint, or since when they went out and who went out
    with them), and who else is at home, where, and how sure that is."""
    seen = await sightings(session, now)
    ids: set[UUID] = {one.person_id for one in seen}
    if person_id is not None:
        ids.add(person_id)
    people = {
        row.id: row
        for row in await session.scalars(
            select(Person).where(Person.id.in_(ids), Person.forgotten_at.is_(None))
        )
    } if ids else {}  # fmt: skip
    places = {
        row.id: row.name
        for row in await session.scalars(
            select(Place).where(Place.id.in_({one.place_id for one in seen}))
        )
    } if seen else {}  # fmt: skip
    told: dict[str, JsonValue] = {}
    me = people.get(person_id) if person_id is not None else None
    if me is not None and me.born_on is not None:
        told["age"] = age_on(me.born_on, now)
    mine = next((one for one in seen if one.person_id == person_id), None)
    if mine is not None:
        sighting = _seen(mine, places, now)
        if mine.until is not None:
            sighting["went_out_with"] = [
                people[one.person_id].display_name
                for one in seen
                if one.person_id != person_id
                and one.person_id in people
                and one.until is not None
                and abs((one.until - mine.until).total_seconds()) <= _WENT_OUT_TOGETHER * 60
            ]
        told["last_seen"] = sighting
    others: list[JsonValue] = []
    for one in seen:
        person = people.get(one.person_id)
        if one.person_id == person_id or person is None or one.until is not None:
            continue
        other: dict[str, JsonValue] = {"name": person.display_name, "kind": _kind_of(person)}
        if person.born_on is not None:
            other["age"] = age_on(person.born_on, now)
        other.update(_seen(one, places, now))
        others.append(other)
    told["others_at_home"] = others[:_AROUND_AT_MOST]
    return told


# How many names a line of things alike shows (``_alike``).
ALIKE_NAMES: Final = 3


def _alike(things: list[dict[str, JsonValue]]) -> list[JsonValue]:
    """``things`` with the things alike in all but their name told once: their count and a few
    of their names (third check V2: « éteins tout » touches hundreds of switches, and a dossier
    of hundreds of lines kept the judge past his time). Only plain things: what harms or opens is
    told one by one. What he weighs (kind, room, whose, what
    harms or opens and why, whether the code had a rule) is kept for each one; only names go."""
    groups: dict[str, list[dict[str, JsonValue]]] = {}
    told: list[JsonValue] = []
    for thing in things:
        if thing.get("harms_or_opens") not in (None, "no"):
            # What harms or opens is told one by one, its name whole: a name tells a cellar
            # door from a knife cabinet of the same kind in the same room (wave-4 G7).
            told.append(thing)
            continue
        key = json.dumps({k: v for k, v in thing.items() if k != "name"}, sort_keys=True)
        groups.setdefault(key, []).append(thing)
    for alike in groups.values():
        if len(alike) == 1:
            told.append(alike[0])
            continue
        first = {k: v for k, v in alike[0].items() if k != "name"}
        names: list[JsonValue] = [thing["name"] for thing in alike[:ALIKE_NAMES]]
        told.append({"count": len(alike), "names": names, **first})
    return told


async def dossier(
    session: AsyncSession,
    question: Question,
    why: NoRule,
    action: DescribedAction,
    case: Case,
    context: TurnContext,
    now: datetime,
) -> dict[str, JsonValue]:
    """The judge's dossier (see the module docstring), as JSON."""
    who = question.who
    places: set[UUID] = {t.place_id for t in question.things if t.place_id is not None}
    if question.where.place_id is not None:
        places.add(question.where.place_id)
    names = {
        row.id: row.name
        for row in await session.scalars(select(Place).where(Place.id.in_(places)))
    } if places else {}  # fmt: skip
    people: set[UUID] = {
        p for t in question.things if (p := t.whose()) is not None and p != who.person_id
    }
    if question.belongs_to is not None and question.belongs_to != who.person_id:
        people.add(question.belongs_to)
    person_names = {
        row.id: row.display_name
        for row in await session.scalars(select(Person).where(Person.id.in_(people)))
    } if people else {}  # fmt: skip
    rows = {
        row.id: row
        for row in await session.scalars(
            select(Thing).where(Thing.id.in_([t.id for t in question.things]))
        )
    } if question.things else {}  # fmt: skip
    kinds = {
        row.kind: row.danger_why
        for row in await session.scalars(
            select(WorldKind).where(WorldKind.kind.in_({t.kind for t in question.things}))
        )
    } if question.things else {}  # fmt: skip
    things: list[dict[str, JsonValue]] = []
    for thing in question.things:
        row = rows.get(thing.id)
        whose = thing.whose()
        # The few words of why it was marked (its own mark's, else its kind's): data (3.7).
        why_marked = (
            row.danger_why if row is not None and row.harms_or_opens is not None
            else kinds.get(thing.kind)
        )  # fmt: skip
        things.append({
            "name": (row.name or row.source_name or row.source_id) if row else str(thing.id),
            "kind": thing.kind,
            "room": names.get(thing.place_id) if thing.place_id else None,
            "whose": "house" if whose is None else (
                "theirs" if whose == who.person_id else person_names.get(whose, "someone else")
            ),
            "harms_or_opens": thing.danger,
            "why_marked": why_marked if thing.danger != "no" else None,
            "no_rule": thing.id in why.things or not why.things,
        })  # fmt: skip
    told_things = _alike(things)
    kind = "owner" if who.owner else "adult" if who.adult else "child" if who.child else "guest"
    case_json: dict[str, JsonValue] = {
        "case": case,
        "person": {
            "name": context.name,
            "kind": {"someone": "unknown voice", "assistant": "assistant"}.get(who.kind, kind),
            "unsure": who.unsure,
        },
        "around": await _around(session, who.person_id, now),
        "language": context.language,
        "where": {
            "room": names.get(question.where.place_id) if question.where.place_id else None,
            "at_home": question.where.at_home,
            "heard_there": question.where.sure,
        },
        "words": list(context.words),
        "action": _action(action, context.says),
        "effect": _effect(question),
        "whose": (
            person_names.get(question.belongs_to, "someone else")
            if question.whose == "other" and question.belongs_to is not None
            else question.whose
        ),
        "things": told_things,
        "why": list(why.why),
        "rule_words": list(why.words),
        "outside": question.outside_before,
        "memories": list(context.memories),
        "now": now.strftime("%A %Y-%m-%d %H:%M"),
    }
    if question.things_unread:
        # What the code could not read: the gesture may be on anything (wave-4 G2).
        case_json["things_not_said"] = NOT_SAID
    if question.things_unread or question.unknown_things:
        locked = await _locks_told(session, question)
        if locked:
            case_json["locks_on"] = locked
    if context.idea is not None:
        case_json["idea"] = context.idea
    case_json.update(context.extra)
    return case_json


# What the dossier says of a gesture that does not say on what it acts (wave-4 G2).
NOT_SAID: Final = "it does not say on what it acts: it may be on anything of the house"


async def _locks_told(session: AsyncSession, question: Question) -> list[JsonValue]:
    """The locks on a thing, a room or a kind that hold the one asking back, each by what it is
    on (a thing's or a room's name, a kind): a gesture not read may be on one of them."""
    told: list[JsonValue] = []
    for rule in locks_on_things(question):
        on: str = rule.scope
        try:
            key = UUID(rule.scope)
        except ValueError:
            key = None
        if rule.scope_kind == "thing" and key is not None:
            row = await session.get(Thing, key)
            on = (row.name or row.source_name or row.source_id) if row is not None else on
        elif rule.scope_kind == "place" and key is not None:
            place = await session.get(Place, key)
            on = place.name if place is not None else on
        told.append(
            {
                "locked": {"thing": "thing", "place": "room", "kind": "kind"}[rule.scope_kind],
                "on": on,
            }
        )
    return told


async def ask_model(
    model: ChatModel | None,
    case_json: Mapping[str, JsonValue],
    seconds: float = JUDGE_SECONDS,
) -> str | None:
    """One call: the dossier under the judge's prompt, no tool, ``seconds`` at most
    (``JUDGE_SECONDS`` unless less is left); the text it said, or ``None`` (no model, an error,
    too long, a tool called)."""
    if model is None or seconds <= 0:
        return None
    pieces: list[str] = []
    with anyio.move_on_after(seconds):
        try:
            stream = model.stream(
                system=judge_prompt(),
                messages=[ChatMessage("user", json.dumps(case_json, ensure_ascii=False))],
                max_output_tokens=JUDGE_OUTPUT_TOKENS,
                think=False,
            )
            async with aclosing(stream) as items:
                async for item in items:
                    if isinstance(item, ToolCall):
                        return None
                    if isinstance(item, ChatChunk):
                        pieces.append(item.text)
        except ModelCallError:
            return None
        except Exception as error:
            # Whatever else fails in the call is his silence too: his fallback decides (B1e).
            logger.error("The judge's call failed (%s)", type(error).__name__)
            return None
        return "".join(pieces)
    return None


async def keep_verdict(
    session: AsyncSession,
    *,
    person_id: UUID | None,
    action: DescribedAction,
    case: Case,
    verdict: Verdict,
    noted: str,
) -> AccessVerdict:
    """Audit the verdict (``judge.verdict``) and keep it in ``access_verdicts``. Flushed."""
    row = AccessVerdict(
        person_id=person_id,
        action_type=action.action_type[:100],
        case_kind=case,
        verdict=verdict.verdict,
        doubt=verdict.doubt,
        reason=noted[:300],
        fallback=verdict.fallback,
    )
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor="domo" if person_id is None else f"person:{person_id}",
        action="judge.verdict",
        details={
            "action_type": action.action_type,
            "target": action.target,
            "case": case,
            "verdict": verdict.verdict,
            "doubt": verdict.doubt,
            "reason": noted,
            "source": "fallback" if verdict.fallback else "model",
            "verdict_id": str(row.id),
        },
    )
    return row


@dataclass
class AccessJudge:
    """The judge of a turn (``access.decide.Judge``): its model, the turn's context. ``pick``:
    how to find the model when it is first needed (``model`` then ``None``), so that a call the
    code decides alone asks no model of the picker."""

    session: AsyncSession
    model: ChatModel | None
    context: TurnContext
    now: datetime
    calls: int = 0
    kept: list[UUID] = field(default_factory=list[UUID])
    pick: Callable[[], Awaitable[ChatModel | None]] | None = None
    # A lesson about the judge's model (``llm.lessons``) when it answered and its verdict could
    # not be read: it may be too weak for the task, and the picker learns it.
    lesson: Callable[[str], Awaitable[None]] | None = None
    # When the decision he is part of must be over (``anyio.current_time``), his fallback's
    # time kept: finding his model and his call stop by then, and he is silent (review B1e).
    deadline: float | None = None

    def _left(self) -> float:
        """How long finding the model or the call may take now: ``JUDGE_SECONDS``, or less."""
        if self.deadline is None:
            return JUDGE_SECONDS
        return min(JUDGE_SECONDS, self.deadline - anyio.current_time())

    async def __call__(
        self, question: Question, why: NoRule, action: DescribedAction, case: Case
    ) -> Verdict:
        self.calls += 1
        if self.model is None and self.pick is not None:
            pick, self.pick = self.pick, None
            try:
                with anyio.fail_after(max(self._left(), 0.0)):
                    self.model = await pick()
            except Exception as error:
                # No model found in time: he is silent, and his fallback decides (B1e).
                logger.error("The judge's model could not be found (%s)", type(error).__name__)
        case_json = await dossier(self.session, question, why, action, case, self.context, self.now)
        said = await ask_model(self.model, case_json, self._left())
        read = None if said is None else read_verdict(said)
        if read is None:
            if said is not None and self.lesson is not None:
                await self.lesson(UNREADABLE_VERDICT)
            verdict = fallback(question, why, case, idea=self.context.idea is not None)
            noted = ""
        else:
            verdict, noted = read
        row = await keep_verdict(
            self.session, person_id=question.who.person_id, action=action, case=case,
            verdict=verdict, noted=noted,
        )  # fmt: skip
        self.kept.append(row.id)
        return verdict


# The first line of the dossier a fake model recognises (``domo_testing.fakes``).
FIRST_KEY: Final = '{"case": '
