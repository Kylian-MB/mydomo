"""Level 0: whether the assistant does it now, by code alone (design of step 3, part 3.2).

``decide`` is pure: it reads the facts of a request (``Question``), gathered beforehand
(``access.question``), and answers ``Yes``, ``No``, ``AskFirst`` (an "ask me first" lock: the
code knows whom to ask) or ``NoRule`` (the judge answers, ``access.decide``). No I/O, no clock of
its own: a scene reads as a sentence and is tested alone.

In this order:

1. the base, which never yields: a voice nobody knows ("someone") may only make a gesture of the
   house, and never one that opens it; what is the owner's alone; what the assistant never does
   of himself; what is a person's own, outside their turn; the owner's directives on people;
2. the locks: on the person, a role they hold, everyone, "someone" or the assistant, for a type,
   a thing, a place or a kind. A lock wins: ``No``. One with words (a condition the code cannot
   check) is ``NoRule`` with its words: only the judge says the exception holds. "Ask me first"
   is ``AskFirst``, unless the one who set it asks;
3. natural access: reading, or a gesture that is undone, on a thing commanded by hand in the
   person's room, or in a common room while they are at home; or what is the person's own,
   wherever they are. Never what costs, what cannot be undone or what is someone else's; for a
   child, never what harms or opens; for what harms or opens, only with a sure presence;
4. the grants: on a type, a thing, a place or a kind, with an end, hours, an amount, a number of
   times; one given "on site" only while the person is surely at home. Words on a grant are
   ``NoRule``: the judge reads them;
5. otherwise ``NoRule``.

Two refinements of 3 and 4. Words from outside before the act in the turn (``outside_before``):
natural access holds, but a grant alone no longer passes what harms or opens, costs, cannot be
undone or is someone else's (``NoRule``: the judge compares the act with the person's own words).
A voice the house is unsure of: what is natural for anyone in the room goes; what holds to the
person it seems to be (their grant, their thing, the owner's power) is ``NoRule`` with the doubt
on who speaks.

An act on several things is decided thing by thing (``decide``): a ``No`` refuses it, an
``AskFirst`` asks, a ``NoRule`` goes to the judge with every such thing, and only when every thing
is ``Yes`` does it go.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from domo_core.access.marks import Danger
from domo_core.actions.catalog import PROGRAM_TYPES, rights_type

# The type of the corrections of the world (``tools.world_tools``).
WORLD_SET: Final = "world.set"

Whose = Literal["person", "house", "other", "assistant"]
WhoKind = Literal["person", "someone", "assistant"]
ScopeKind = Literal["type", "thing", "place", "kind", "operation", "all"]
SubjectKind = Literal["person", "role", "everyone", "someone", "assistant"]


@dataclass(frozen=True)
class Effect:
    """What an act does: it only reads (``reads``), or it changes something, which is undone or
    not (``undoable``); whether it costs, and whether it leaves the house (``outward``)."""

    reads: bool = False
    undoable: bool = True
    costs: bool = False
    outward: bool = False
    # It writes a fact that opens rights (part 3.7): a thing's marks, whose a thing or a room is,
    # where a thing, a microphone or someone is, a name.
    opens_rights: bool = False
    # It writes words that are not the person's own, after words from outside (a mark's why, wave-4
    # G4): nothing natural lets it go, the judge reads them; undone, so a silent judge lets it go.
    words_from_outside: bool = False

    @property
    def irreversible(self) -> bool:
        return not self.reads and not self.undoable


READS: Final = Effect(reads=True)


@dataclass(frozen=True)
class Who:
    """Who asks. ``kind``: a person of the house, "someone" (a voice nobody knows) or the
    assistant of himself. ``unsure``: the house doubts which person it is (a voice not surely
    recognised, or heard at someone else's page). ``roles``: the ids of the roles they hold."""

    kind: WhoKind
    person_id: UUID | None = None
    owner: bool = False
    adult: bool = False
    child: bool = False
    unsure: bool = False
    roles: frozenset[UUID] = frozenset()


@dataclass(frozen=True)
class ThingFacts:
    """A thing the act touches, as the world holds it. ``owner`` and ``place_owner``: whose the
    thing and its room are (``None``: the house's; a room of nobody's is common)."""

    id: UUID
    kind: str
    place_id: UUID | None
    by_hand: bool
    danger: Danger
    owner: UUID | None = None
    place_owner: UUID | None = None

    def whose(self) -> UUID | None:
        return self.owner if self.owner is not None else self.place_owner


@dataclass(frozen=True)
class Where:
    """Where the request comes from. ``place_id``: the room (the microphone's that heard the
    sentence, or a fresh presence's); ``at_home``: somewhere in the house, freshly; ``sure``: a
    presence the code trusts for what harms or opens (a voice heard at a placed microphone), not
    one a thing perceived."""

    place_id: UUID | None = None
    at_home: bool = False
    sure: bool = False


NOWHERE: Final = Where()


@dataclass(frozen=True)
class Rule:
    """A grant or a lock as level 0 reads it (``access.models``). ``scope`` names a type, a thing
    (its id), a place (its id) or a kind, by ``scope_kind``. ``until``, ``hours`` (minutes of the
    day, from and to, wrapping past midnight) and ``weekdays`` (0 Monday to 6 Sunday) bound when it
    holds; ``amount_cents_at_most`` and ``times`` (with ``used``, counted beforehand) how much.
    ``present_person`` with ``present_where`` (``room`` or ``house``): a grant holds only when
    that person is there; a lock holds unless they are. ``words``: what the code cannot check,
    read by the judge alone. ``ask_first_of``: an "ask me first" lock, opened by that person's yes.
    ``on_site``: a grant that holds only while the person is surely at home."""

    id: UUID
    kind: Literal["grant", "lock"]
    scope_kind: ScopeKind
    scope: str = ""
    until: datetime | None = None
    hours: tuple[int, int] | None = None
    weekdays: frozenset[int] | None = None
    amount_cents_at_most: int | None = None
    times: int | None = None
    used: int = 0
    present_person: UUID | None = None
    present_where: Literal["room", "house"] | None = None
    words: str | None = None
    ask_first_of: UUID | None = None
    on_site: bool = False
    set_by: UUID | None = None
    # A lock's caps (review W8): it holds only past them (``_lock_holds``).
    stay_days_at_most: int | None = None
    # When it was set: what a chain's step reads of the locks set since it was asked (review A2).
    set_at: datetime | None = None
    # A grant a trigger keeps, decided when it was set (design of step 3, part 3.8).
    kept_by_trigger: bool = False


@dataclass(frozen=True)
class Question:
    """The facts of one request (``access.question`` gathers them). ``rules``: the grants and the
    locks that apply to who asks (theirs, their roles', everyone's, "someone"'s, the assistant's,
    a trigger's), already chosen by subject. ``present``: where the people of the house are
    (fresh presences: a person to a room), for a rule's condition. ``now`` is the household's
    local time. ``told_irreversible``: the person already knows this cannot be undone
    (``memory.told``)."""

    who: Who
    action_type: str
    effect: Effect = READS
    whose: Whose = "person"
    belongs_to: UUID | None = None
    quiet: bool = False
    owner_only: bool = False
    closed_to_assistant: bool = False
    person_proper: bool = False
    in_their_turn: bool = True
    house_gesture: bool = False
    things: tuple[ThingFacts, ...] = ()
    where: Where = NOWHERE
    rules: tuple[Rule, ...] = ()
    present: tuple[tuple[UUID, UUID | None], ...] = ()
    outside_before: bool = False
    directive_refused: bool = False
    told_irreversible: bool = False
    amount_cents: int | None = None
    # The stay an act gives (an invitation, a role given): ``stay_days`` days, ``None`` with no
    # end; nothing when ``gives_a_stay`` is false.
    gives_a_stay: bool = False
    stay_days: int | None = None
    now: datetime | None = None
    unknown_things: bool = False
    # A gesture in the house whose things are not known (an operation that declares none, a
    # launch that names no operation): never natural access (part 3.7, review C1).
    things_unread: bool = False
    # The operation of a tool of the assistant's a program begins (``<tool id>:<operation>``),
    # which a grant on that operation covers (a standing agreement: ``covering_grant``).
    operation: str | None = None
    # A person's act that is the assistant's own word too (a note in his name).
    in_his_name: bool = False

    @property
    def risky(self) -> bool:
        """Whether the act may be on what harms or opens: a thing of it is marked, it does not
        say on what it acts, or it names one the world does not know (review N6, review-3 T1,
        review-4 F6). One meaning, read by level 0, the judge's fallback and whom the code asks."""
        return (
            self.things_unread
            or self.unknown_things
            or any(thing.danger != "no" for thing in self.things)
        )


@dataclass(frozen=True)
class Yes:
    by: Literal["owner", "natural", "grant", "assistant"]
    rule_id: UUID | None = None


@dataclass(frozen=True)
class No:
    reason: Literal["base", "lock", "directive"]
    rule_id: UUID | None = None
    said: str = ""


@dataclass(frozen=True)
class AskFirst:
    """An "ask me first" lock: ``of`` is whom to ask (the one who set it)."""

    of: UUID
    rule_id: UUID


@dataclass(frozen=True)
class NoRule:
    """The code has no rule: the judge answers. ``why`` says why the code did not decide, in
    short words for the judge's case; ``words`` are those of a grant or a lock that count;
    ``doubt``: what the judge doubts, the thing or who speaks; ``things``: the things it is about
    (an act on several things)."""

    why: tuple[str, ...] = ()
    words: tuple[str, ...] = ()
    doubt: Literal["thing", "who"] = "thing"
    things: tuple[UUID, ...] = ()
    lock_ids: tuple[UUID, ...] = field(default=())


Answer = Yes | No | AskFirst | NoRule


# --- the rules' conditions ----------------------------------------------------------------------


def _timed(rule: Rule) -> bool:
    return rule.until is not None or rule.weekdays is not None or rule.hours is not None


def _in_time(rule: Rule, now: datetime | None) -> bool:
    """Whether ``now`` (the household's local time) is within the rule's end, hours and days. A
    window that wraps past midnight belongs to the day it began: "Friday 22:00 to 06:00" holds at
    02:00 on Saturday (B8)."""
    if rule.until is not None and (now is None or now >= rule.until):
        return False
    if now is None:
        return rule.weekdays is None and rule.hours is None
    day = now.weekday()
    if rule.hours is not None:
        minute = now.hour * 60 + now.minute
        start, end = rule.hours
        inside = start <= minute < end if start <= end else minute >= start or minute < end
        if not inside:
            return False
        if start > end and minute < end:
            # The part after midnight of a window that began the day before.
            day = (day - 1) % 7
    return rule.weekdays is None or day in rule.weekdays


def _present(rule: Rule, question: Question) -> bool:
    """Whether the person a rule's condition names is where it says (``present_where``)."""
    for person, place in question.present:
        if person != rule.present_person:
            continue
        if rule.present_where == "house":
            return True
        return place is not None and place == question.where.place_id
    return False


def _covers(rule: Rule, question: Question, thing: ThingFacts | None) -> bool:
    match rule.scope_kind:
        case "all":
            return True
        case "type":
            if (
                rule.kind == "grant"
                and rule.kept_by_trigger
                and (thing is not None or question.things_unread)
            ):
                # A trigger keeps a key on the whole tool only for a call that touches no thing:
                # it never covers a later or a launch of that tool on things (wave-4 G3).
                return False
            if (
                rule.kind == "grant"
                and (thing is not None or question.things_unread)
                and rule.scope in PROGRAM_TYPES
            ):
                # A grant on a gesture of programs (every bundle holds ``program.begin``) says
                # that programs may make it, never on what: the things are read as any call's
                # (review N1). A lock there still holds, whatever the gesture names (X1).
                return False
            # A type that follows another's rules (``actions.catalog.RIGHTS_OF``: giving an
            # invitation's link again follows inviting) is covered by a rule on that other type.
            return rule.scope in (question.action_type, rights_type(question.action_type))
        case "thing":
            return thing is not None and rule.scope == str(thing.id)
        case "place":
            return thing is not None and rule.scope == str(thing.place_id)
        case "kind":
            return thing is not None and rule.scope == thing.kind
        case "operation":
            return question.operation is not None and rule.scope == question.operation


def _lock_holds(rule: Rule, question: Question) -> bool:
    """A lock holds unless the code knows it does not: a time it cannot read holds it, and only
    the named person's presence lifts it (a person since removed lifts nothing)."""
    if question.now is None and _timed(rule):
        return True
    if not _in_time(rule, question.now):
        return False
    if rule.present_person is not None and _present(rule, question):
        return False
    return _past_a_cap(rule, question)


def _capped(rule: Rule) -> bool:
    return (
        rule.times is not None
        or rule.amount_cents_at_most is not None
        or rule.stay_days_at_most is not None
    )


def _past_a_cap(rule: Rule, question: Question) -> bool:
    """Whether a lock with caps holds, in code (review W8): one cap passed is enough. A number of
    times holds once that many were done (``used``, counted beforehand); an amount for a cost
    over it or not known; a stay for one longer or with no end. A lock with none always holds."""
    if not _capped(rule):
        return True
    if rule.times is not None and rule.used >= rule.times:
        return True
    cap = rule.amount_cents_at_most
    costs = question.effect.costs or question.amount_cents is not None
    if cap is not None and costs and (question.amount_cents is None or question.amount_cents > cap):
        return True
    stay = rule.stay_days_at_most
    return (
        stay is not None
        and question.gives_a_stay
        and (question.stay_days is None or question.stay_days > stay)
    )


def counted_locks(question: Question) -> tuple[UUID, ...]:
    """The locks with a number of times that cover the act, on it or on one of its things, and
    let it go: each counts one more act (``access.caps.count_done``)."""
    found: list[UUID] = []
    for rule in question.rules:
        if rule.kind != "lock" or rule.times is None or rule.id in found:
            continue
        covered = _covers(rule, question, None) or any(
            _covers(rule, question, thing) for thing in question.things
        )
        if covered and not _lock_holds(rule, question):
            found.append(rule.id)
    return tuple(found)


def _grant_holds(rule: Rule, question: Question) -> bool:
    if not _in_time(rule, question.now):
        return False
    if rule.present_where is not None and (
        rule.present_person is None or not _present(rule, question)
    ):
        return False
    if rule.on_site and not (question.where.at_home and question.where.sure):
        return False
    if rule.times is not None and rule.used >= rule.times:
        return False
    if rule.amount_cents_at_most is None:
        return True
    # An amount nobody knows is never under a cap (B3a).
    return question.amount_cents is not None and question.amount_cents <= rule.amount_cents_at_most


# --- one decision -----------------------------------------------------------------------------


def _base(question: Question) -> No | None:
    who = question.who
    if question.directive_refused:
        return No("directive")
    if who.kind == "someone":
        if not question.house_gesture:
            return No("base", said="a voice the house does not know may only use the house")
        if (
            question.things_unread
            or question.unknown_things
            or any(thing.danger == "opens" for thing in question.things)
        ):
            # What may open the house, its things not read (review-4 F6), as what does.
            return No("base", said="a voice the house does not know does not open the house")
    if question.owner_only and not who.owner:
        return No("base", said="it is the owner's alone")
    if who.kind == "assistant" and question.closed_to_assistant:
        return No("base", said="the assistant never does it of himself")
    if question.person_proper and (who.kind != "person" or not question.in_their_turn):
        return No("base", said="it is the person's own, in their turn only")
    return None


def _locked(
    question: Question,
    thing: ThingFacts | None,
    answered: frozenset[UUID] = frozenset(),
    *,
    his_act: bool = False,
) -> Answer | None:
    """The locks on the act (``thing`` ``None``) or on one of its things: a lock without a
    condition wins; then an "ask me first" of someone who has not said yes yet (``answered``);
    then the locks with words, for the judge, but for one whose setter said yes (``answered``).
    An "ask me first" never hides a lock with words: once its setter said yes, the words are read
    (``holds_back``). A person's own "ask me first"
    asks nobody when they ask, but asks them before an act of the assistant's in their turn
    (``his_act``)."""
    words: list[str] = []
    ids: list[UUID] = []
    asked: AskFirst | None = None
    for rule in question.rules:
        if rule.kind != "lock" or not _covers(rule, question, thing):
            continue
        if not _lock_holds(rule, question):
            continue
        if rule.ask_first_of is not None:
            theirs = rule.ask_first_of == question.who.person_id and not his_act
            if not theirs and rule.ask_first_of not in answered:
                asked = asked or AskFirst(rule.ask_first_of, rule.id)
            continue
        if rule.words:
            if rule.set_by is not None and rule.set_by in answered:
                # Its setter said yes: the one whose words they are found them met (I1).
                continue
            words.append(rule.words)
            ids.append(rule.id)
            continue
        # A lock without a condition wins over any other: an "ask me first" never hides it.
        return No("lock", rule.id)
    if asked is not None:
        return asked
    if words:
        return NoRule(("a lock with a condition in words",), tuple(words), lock_ids=tuple(ids))
    return None


def _natural_thing(question: Question, thing: ThingFacts) -> bool:
    who, where, effect = question.who, question.where, question.effect
    if effect.costs or effect.irreversible or effect.outward:
        return False
    mine = who.person_id is not None and thing.whose() == who.person_id
    if thing.whose() is not None and not mine:
        return False
    if thing.danger == "opens":
        # What opens the house is held by a key ("on site"), never by being there (part 3.2).
        return False
    if thing.danger == "harms" and (
        who.kind != "person"
        or who.child
        or who.unsure
        or not where.sure
        or thing.place_id is None
        or thing.place_id != where.place_id
        or question.outside_before
    ):
        # What harms: a sure person, in its room, with no words from outside before (3.2, 3.4).
        return False
    if mine and not who.unsure:
        return True
    if not thing.by_hand and not effect.reads:
        return False
    if thing.place_id is not None and thing.place_id == where.place_id:
        return True
    # A common room is a room that exists and is nobody's: a thing with no room is not in one.
    common = thing.place_id is not None and thing.place_owner is None
    if (
        common
        and effect.reads
        and who.kind == "person"
        and (who.adult or who.child)
        and not who.unsure
    ):
        # Reading the state of a common room is anyone's of the house, wherever they are
        # (review S1): only acting there asks that they be at home.
        return True
    return common and where.at_home and who.kind != "someone"


def _natural(question: Question) -> bool:
    """Natural access for an act that touches no thing of the world: what is the person's own,
    read or undone, or quiet (never weighed: the assistant's bookkeeping of what is theirs)."""
    who, effect = question.who, question.effect
    if (
        who.kind == "assistant"
        and question.action_type == WORLD_SET
        and not (effect.opens_rights or effect.words_from_outside)
    ):
        # What he adds to what can harm, his own turn too, after words from outside too: the list
        # is his to extend (2026-12-08; wave-5 H2).
        return True
    if who.kind != "person" or who.unsure:
        return False
    if question.things_unread:
        # A gesture in the house that does not say on what is never natural (3.7, C1).
        return False
    if question.action_type == WORLD_SET and not (effect.opens_rights or effect.words_from_outside):
        # A name, the house's words for a kind, a mark made more careful: no right is given
        # (review S2), whoever of the house writes it, a guest too.
        return True
    if question.whose != "person":
        # What is the assistant's (his tools, memory, models) he judges (3.3).
        return False
    return not (effect.costs or effect.irreversible or effect.outward)


def _sensitive(question: Question, thing: ThingFacts | None) -> bool:
    """What a grant alone no longer passes after words from outside (part 3.2)."""
    effect = question.effect
    if effect.costs or effect.irreversible or effect.opens_rights or question.whose == "other":
        return True
    if effect.words_from_outside:
        return True
    if question.things_unread or question.unknown_things:
        # What it acts on is not read: it may harm or open (wave-4 G1).
        return True
    if thing is not None:
        theirs = thing.whose()
        return thing.danger != "no" or (theirs is not None and theirs != question.who.person_id)
    return False


def _granted(question: Question, thing: ThingFacts | None) -> Answer | None:
    if question.things_unread:
        # A gesture that does not say on what may be on a thing locked for them, which no lock
        # can be read on: no key passes it (review W1), but the key a trigger keeps on that very
        # operation, judged when it was set (review-3 X3), and never under a lock in force on a
        # thing, a room or a kind (review-4 F3).
        if unread_under_a_lock(question):
            return None
        for rule in question.rules:
            if (
                rule.kind == "grant"
                and rule.kept_by_trigger
                and rule.scope_kind == "operation"
                and not rule.words
                and _covers(rule, question, None)
                and _grant_holds(rule, question)
            ):
                return Yes("grant", rule.id)
        return None
    words: list[str] = []
    for rule in question.rules:
        if rule.kind != "grant" or not _covers(rule, question, thing):
            continue
        if not _grant_holds(rule, question):
            continue
        if rule.words:
            words.append(rule.words)
            continue
        return Yes("grant", rule.id)
    if words:
        return NoRule(("a grant with a condition in words",), tuple(words))
    return None


def covered_by_a_key(question: Question) -> bool:
    """Whether a key of theirs covers the act, on each of its things, the doubt on who speaks set
    aside: once they prove who they are, the one who gave it answered for the house (review W2).
    Where the voice was heard is then where they are (a key on site holds)."""
    if question.where.place_id is not None:
        question = replace(question, where=replace(question.where, sure=True))
    if not question.things:
        return isinstance(_granted(question, None), Yes)
    return all(isinstance(_granted(question, thing), Yes) for thing in question.things)


def _one(question: Question, thing: ThingFacts | None) -> Answer:
    """The decision for one thing the act touches, or for the act itself (``thing`` ``None``)."""
    locked = _locked(question, thing)
    if locked is not None:
        return locked
    who = question.who
    if question.in_his_name and who.kind == "person" and not (who.owner or who.adult or who.child):
        # His word, asked in a guest's turn: no natural access of theirs gives it (review W8).
        return NoRule(("in the assistant's name, asked by a guest",))
    if thing is not None and _natural_thing(question, thing):
        return Yes("natural")
    if thing is None and _natural(question):
        return Yes("natural")
    if who.kind == "someone":
        return NoRule(("a voice the house does not know",), doubt="who")
    if who.kind == "assistant" and question.whose == "assistant":
        return Yes("assistant")
    if question.effect.irreversible and not question.told_irreversible and not question.quiet:
        return NoRule(("it cannot be undone and they were not told",))
    sensitive = _sensitive(question, thing)
    if question.outside_before and sensitive:
        return NoRule(("words from outside came before it in the turn",))
    if who.unsure:
        return NoRule(("the house is not sure who speaks",), doubt="who")
    theirs = None if thing is None else thing.whose()
    someone_elses = question.whose == "other" or (theirs is not None and theirs != who.person_id)
    if (
        who.owner
        and not someone_elses
        and (not question.risky or question.where.sure)
        and not unread_under_a_lock(question)
    ):
        # Away, or without a sure presence, what harms or opens goes to the judge (3.6, 3.7).
        return Yes("owner")
    if question.effect.opens_rights:
        # The facts that open rights are the owner's to write, or the assistant's judgement's
        # (part 3.7): no grant writes them.
        return NoRule(("it changes what opens rights",))
    granted = _granted(question, thing)
    if granted is not None:
        return granted
    why = "someone else's" if someone_elses else "no grant covers it"
    if thing is not None and question.where == NOWHERE:
        why = "where they are is not known"
    return NoRule((why,))


def lock_set_since(question: Question, since: datetime, *, his_act: bool = False) -> UUID | None:
    """The first lock that asks ("ask me first", but the person's own when they ask) or has words
    set after ``since`` that holds on the act or on one of its things, or ``None``: every one of
    them, not only the one ``holds_back`` finds first (review-3 X8)."""
    for rule in question.rules:
        if rule.kind != "lock" or rule.set_at is None or rule.set_at <= since:
            continue
        if rule.ask_first_of is None and not rule.words:
            continue
        if rule.ask_first_of == question.who.person_id and rule.ask_first_of and not his_act:
            continue
        if not _lock_holds(rule, question):
            continue
        if any(_covers(rule, question, thing) for thing in (None, *question.things)):
            return rule.id
    return None


def unread_under_a_lock(question: Question) -> bool:
    """Whether a gesture that does not say on what it acts may be on a thing a lock in force holds
    back for them (a lock on a thing, a room or a kind): no such lock can be read on it, so
    nothing lets it go by itself, the owner surely present or his own tools neither (review-3
    X7)."""
    return question.things_unread and bool(locks_on_things(question))


def locks_on_things(question: Question) -> tuple[Rule, ...]:
    """The locks in force on a thing, a room or a kind that hold the one asking back: what a
    gesture that does not say on what it acts may be on (the judge is told them, wave-4 G2)."""
    return tuple(
        rule
        for rule in question.rules
        if rule.kind == "lock"
        and rule.scope_kind in ("thing", "place", "kind")
        and _lock_holds(rule, question)
    )


def _together(answers: Iterable[tuple[ThingFacts | None, Answer]]) -> Answer:
    """One answer for an act on several things: the strictest."""
    asked: AskFirst | None = None
    no_rule: list[tuple[ThingFacts | None, NoRule]] = []
    last: Answer = Yes("natural")
    for thing, answer in answers:
        match answer:
            case No():
                return answer
            case AskFirst():
                asked = asked or answer
            case NoRule():
                no_rule.append((thing, answer))
            case Yes():
                last = answer
    if asked is not None:
        return asked
    if no_rule:
        why = tuple(dict.fromkeys(w for _, rule in no_rule for w in rule.why))
        words = tuple(dict.fromkeys(w for _, rule in no_rule for w in rule.words))
        doubt: Literal["thing", "who"] = (
            "who" if any(rule.doubt == "who" for _, rule in no_rule) else "thing"
        )
        things = tuple(thing.id for thing, _ in no_rule if thing is not None)
        locks = tuple(dict.fromkeys(i for _, rule in no_rule for i in rule.lock_ids))
        return NoRule(why, words, doubt, things, locks)
    return last


def holds_back(
    question: Question, answered: frozenset[UUID] = frozenset(), *, his_act: bool = False
) -> No | AskFirst | NoRule | None:
    """What still holds an act back once someone said yes to it (part 3.4, the yes path), on it or
    on one of its things: the base, or a lock without a condition (``No``); an "ask me first" of
    someone who has not said yes (``answered``: those who did, the one who answers now
    included), whom it waits for next; a lock with words, set before or since, which the judge
    reads (``NoRule``). Nothing else is read again (the yes answered the rest). ``his_act``: for
    an act of the assistant's in the turn of the one who asks (``_locked``)."""
    refused = _base(question)
    if refused is not None:
        return refused
    found: list[tuple[ThingFacts | None, Answer]] = []
    for thing in (None, *question.things):
        locked = _locked(question, thing, answered, his_act=his_act)
        if locked is not None:
            found.append((thing, locked))
    if not found:
        return None
    held = _together(found)
    assert isinstance(held, No | AskFirst | NoRule)
    return held


def setter_of(question: Question, why: NoRule) -> UUID | None:
    """Who set the first of the locks with words ``why`` is about, when it is someone else than
    the one who asks: the judge's ``ask`` on it, or his silence, asks them (``access.decide``)."""
    for lock_id in why.lock_ids:
        for rule in question.rules:
            if rule.id == lock_id and rule.set_by not in (None, question.who.person_id):
                return rule.set_by
    return None


def asked_first_by(question: Question) -> UUID | None:
    """Who must say yes first by an "ask me first" lock on the act, once the base and the locks
    without a condition let it go; ``None`` when no such lock holds (``access.gate``)."""
    if _base(question) is not None:
        return None
    asked = _locked(question, None)
    return asked.of if isinstance(asked, AskFirst) else None


def covering_grant(question: Question) -> UUID | None:
    """The grant on the operation a program begins that lets its cost pass without a yes (what was
    a standing agreement, design of step 3, part 3.8), or ``None``: the base and the locks first,
    then a grant on that very operation (``scope_kind`` ``operation``) that holds now, within its
    amount, its days and its times (counted beforehand: ``Rule.used``). No other grant counts: a
    grant on the tool lets it run, never spend without asking."""
    if _base(question) is not None or _locked(question, None) is not None:
        return None
    for rule in question.rules:
        if (
            rule.kind == "grant"
            and rule.scope_kind == "operation"
            and not rule.words
            and _covers(rule, question, None)
            and _grant_holds(rule, question)
        ):
            return rule.id
    return None


def type_grant(question: Question) -> UUID | None:
    """A grant without words on the type itself, or on everything, that holds now for who asks,
    once the base and the locks let the act go; ``None`` otherwise. What a gate reads when the
    base keeps a type from someone unless it was given them (``access.gate``)."""
    if _base(question) is not None or _locked(question, None) is not None:
        return None
    for rule in question.rules:
        if (
            rule.kind == "grant"
            and rule.scope_kind in ("type", "all")
            and not rule.words
            and _covers(rule, question, None)
            and _grant_holds(rule, question)
        ):
            return rule.id
    return None


def decide(question: Question) -> Answer:
    """Whether the assistant does it now, by code alone (see the module docstring)."""
    refused = _base(question)
    if refused is not None:
        return refused
    if not question.things:
        answer = _one(question, None)
    else:
        answer = _together((thing, _one(question, thing)) for thing in question.things)
    if question.unknown_things and isinstance(answer, Yes):
        # A thing the world does not know has no natural access (part 3.7).
        return NoRule(("a thing the world does not know",))
    return answer
