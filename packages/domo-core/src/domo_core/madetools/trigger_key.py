"""The key a trigger keeps, decided when it is set, whoever sets it (design of step 3, part 3.8;
review C2, N2, N7, N9): a person's ``tool_launch_when`` in their turn, a program's ``later``,
``when`` or ``tool.launch_when``, the trigger of a listen.

The launch the trigger stands for is decided now, as if it were asked now
(``access_of.program_decision``): the things its arguments name (``touched.touched_by``), for whom
it will launch, with the words from outside that came before it, and the judge of the turn when
there is one. What it may do is kept as a key on those things alone; a key on the whole tool only
for a call that acts on no thing it names nor on things it does not say (``Touched.whole``). At
each firing, level 0 reads that key with the locks of then, and nothing else
(``launch._judged``): what the key does not cover does not go.

What comes of the decision:
- it goes: the key is kept;
- it is refused: nothing is set (``InvalidArguments`` ``not_possible``, said to whoever set it);
- it needs a yes: a person's call waits for it as any act does (``yes_it_waits_for``, review W5),
  and once given the key is kept; a program's is not set (``not_possible``): it asks in words;
- nobody can judge it now (no turn: a program run by a trigger or for later) and the code has no
  rule: it is set with no key, and each firing is decided by level 0 alone;
- it acts in the house without saying on what (``Touched.unread``): it is decided now as any
  such gesture, and its key is kept on its operation (``Touched.operation``), which covers that
  operation's gesture at each firing (review-3 X3); one that names no operation of a tool of
  several that acts in the house is not set (``not_possible``): no key could stand for it.

A launch for the house is the assistant's own: the base and the locks let it, his tools go,
as long as no words from outside came before it. After them, or when it is his idea
in a turn (``idea``), the judge reads it, his fallback included. Inside a trigger's run his tools
never go by themselves: what that trigger's key does not cover is set with no key, and level 0
alone decides each firing (review-3 T3). Set in a person's turn (``asked_by``), the launch is
first decided for that person, as if they asked it now: their locks, their natural access, the
turn's judge (review-3 X2); then for the house."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Final
from uuid import UUID

from domo_common.sandbox_api import JsonObject
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.grants import keep_for_trigger, trigger_grant_ids
from domo_core.actions.catalog import MADE_PREFIX
from domo_core.actions.open_catalog import load_policy
from domo_core.confirmations.asks import Asked
from domo_core.confirmations.decisions import Allow, Decision, NeedsApproval, Refuse
from domo_core.madetools.access_of import ProgramJudge, audit_program_decision, program_decision
from domo_core.madetools.models import MadeTool
from domo_core.madetools.risks import operations_of
from domo_core.madetools.touched import Touched, called_of, touched_by
from domo_core.tools.context import InvalidArguments, WaitsForAYes

if TYPE_CHECKING:
    from domo_core.actions.catalog import PolicyTables
    from domo_core.actions.described import DescribedAction
    from domo_core.madetools.means import LaunchScope

# Why a trigger is not set: the launch it stands for is not theirs, or it needs a yes first
# (review C2). Data for the model, never shown as is.
NOT_THEIRS: Final = "the launch this trigger stands for is not theirs to make"
NEEDS_A_YES: Final = (
    "the launch this trigger stands for needs a yes first; ask it in words, then set it"
)
NOT_SAID: Final = (
    "the launch this trigger stands for does not say which operation of the tool it calls, and "
    "one of them acts in the house: name the operation in its `do` argument"
)
# The two other launches whose things are not read (review-5): naming `do` again changes nothing.
NOT_TARGETED: Final = (
    "the operation this trigger calls does not say which things it acts on, and the tool acts on "
    "things of the house: it cannot be set for later as it is; it needs an operation that names "
    "its things, or someone to ask for it when the time comes"
)
NOTHING_KNOWN: Final = (
    "the launch this trigger stands for acts on the whole house, and nothing the house knows "
    "takes it: name the things or a room it is for"
)


# The fact the judge reads of when a trigger's launch will run (review-3 X13).
FIRES_FACT: Final = "fires"


# What the judge of a trigger reads of the launch it stands for (wave-5 H4): « lock at 22:00 » and
# « unlock at 03:00 » are not the same door at another hour. Data, cut short; never ids.
_TOLD_ARGUMENTS: Final = {
    "do": "operation", "service": "service", "state": "state", "kind": "kind", "place": "place"
}  # fmt: skip
_TOLD_LENGTH: Final = 60


def told_of(arguments: JsonObject) -> dict[str, str]:
    """The launch's operation and what its gesture says (service, state, kind, place), as the
    judge of a trigger reads them."""
    return {
        fact: value[:_TOLD_LENGTH]
        for argument, fact in _TOLD_ARGUMENTS.items()
        if isinstance(value := arguments.get(argument), str) and value.strip()
    }


def _fires(action: "DescribedAction", fires: dict[str, str]) -> "DescribedAction":
    return action if not fires else replace(action, facts={**action.facts, **fires})


@dataclass(frozen=True)
class Setter:
    """Who sets a trigger and how it is judged: the launch's ``actor`` (the person, or the
    assistant for the house), the turn's ``judge`` (``None`` outside a person's turn), whether
    words from outside came before (``outside_before``), the grants that count (``grant_ids``:
    within a trigger's launch, its own key) and the catalog's base (``policy_base``)."""

    actor: Actor
    judge: ProgramJudge | None
    outside_before: bool
    policy_base: "PolicyTables"
    grant_ids: frozenset[UUID] | None = None
    idea: bool = False
    # The person whose turn sets a trigger for the house (review-3 X2).
    asked_by: Actor | None = None
    # When it fires (a time, a repetition, an event), told to the judge with the launch: he
    # judges a launch then, not now (review-3 X13).
    fires: str | None = None


async def setter_of(
    session: AsyncSession, scope: "LaunchScope", policy_base: "PolicyTables"
) -> Setter:
    """How a trigger a program sets is judged (review N2): for whom its launch is, with the
    turn's judge when it runs in a turn (for the house, his idea's in a turn of his own: what
    harms or opens reads it, review-3 T4), the words from outside its chain read, and within a
    trigger's launch that trigger's key alone."""
    return Setter(
        actor=scope.actor,
        judge=scope.chain.judge,
        outside_before=scope.chain.sets_marked(),
        policy_base=policy_base,
        grant_ids=(
            None if scope.trigger_id is None else await trigger_grant_ids(session, scope.trigger_id)
        ),
    )


async def _decided(
    session: AsyncSession, tool: MadeTool, arguments: JsonObject, setter: Setter, now: datetime
) -> tuple[Touched, Decision]:
    """What the launch touches, and its decision now."""
    # Imported here: the launch reads the triggers this module keeps keys for.
    from domo_core.madetools.launch import described

    touched = await touched_by(session, tool.id, operations_of(tool.operations), arguments)
    for_house = setter.actor.subject == "domo"
    policy = await load_policy(session, setter.policy_base)
    fires = {**told_of(arguments), **({} if setter.fires is None else {FIRES_FACT: setter.fires})}
    if for_house and setter.asked_by is not None:
        theirs = await program_decision(
            session,
            setter.asked_by,
            _fires(described(tool.name), fires),
            policy,
            now,
            judge=setter.judge,
            things=touched.ids,
            unknown_things=touched.unknown,
            things_unread=touched.unread,
            operation=touched.operation,
            outside_before=setter.outside_before,
        )
        if not (isinstance(theirs, Allow) and theirs.rule is None):
            return touched, theirs
        # Theirs, judged with the words from outside: the house's base and locks then, no judge
        # again (one judgement for one setting).
        setter = replace(setter, judge=None, outside_before=False)
    decision = await program_decision(
        session,
        setter.actor,
        _fires(described(tool.name, for_house=for_house), fires),
        policy,
        now,
        judge=setter.judge,
        things=touched.ids,
        unknown_things=touched.unknown,
        things_unread=touched.unread,
        operation=touched.operation,
        grant_ids=setter.grant_ids,
        # Never inside a trigger's run (``grant_ids``): there, its key alone (review-3 T3).
        his_tools=(
            for_house and not setter.outside_before and not setter.idea and setter.grant_ids is None
        ),
        outside_before=setter.outside_before,
    )
    return touched, decision


async def judged_key(
    session: AsyncSession,
    tool: MadeTool,
    arguments: JsonObject,
    setter: Setter,
    now: datetime,
    *,
    approved: bool = False,
) -> Touched | None:
    """The launch of ``tool`` with ``arguments`` that a trigger stands for, decided now (see the
    module docstring): what it touches when a key is to be kept, ``None`` when it is set with no
    key; ``InvalidArguments`` when it may not be set. ``approved``: the call ran after the yes it
    waited for (``yes_it_waits_for``), which answers all but a refusal. Reads only, but for the
    judge's verdict."""
    touched, decision = await _decided(session, tool, arguments, setter, now)
    # One entry for the key's decision when it is set (ruling 2 of the third check): kept with the
    # trigger, gone with a refusal nothing commits.
    from domo_core.madetools.launch import described

    who = setter.actor if setter.asked_by is None else setter.asked_by
    await audit_program_decision(
        session, who, described(tool.name), decision, tool=tool.name, when="trigger"
    )
    if touched.unread and touched.operation is None and not isinstance(decision, Refuse):
        # Its true reason, or he would name `do` again and again (review-5).
        if touched.targeted:
            raise InvalidArguments("not_possible", NOTHING_KNOWN)
        named = called_of(operations_of(tool.operations), arguments) is not None
        raise InvalidArguments("not_possible", NOT_TARGETED if named else NOT_SAID)
    match decision:
        case Allow(rule=None):
            return touched
        case Refuse():
            raise InvalidArguments("not_possible", NOT_THEIRS)
        case _ if approved:
            return touched
        case _ if setter.judge is None:
            return None
        case _:
            raise InvalidArguments("not_possible", NEEDS_A_YES)


async def yes_it_waits_for(
    session: AsyncSession, tool: MadeTool, arguments: JsonObject, setter: Setter, now: datetime
) -> WaitsForAYes | None:
    """The yes a person's call setting a trigger waits for, as any act would (review W5): an
    adult's or the owner's, or their own (a yes, a proof); ``None`` when it goes at once or is
    refused (``judged_key`` says so when it runs)."""
    touched, decision = await _decided(session, tool, arguments, setter, now)
    if touched.unread and touched.operation is None:
        # Never set, whatever yes it would get (``judged_key`` says so when it runs).
        return None
    match decision:
        case NeedsApproval(approver=approver):
            return WaitsForAYes(approver=approver, asked=Asked("yes", "judge"))
        case Allow(rule="yes" | "proof" as ask):
            return WaitsForAYes(approver="self", asked=Asked(ask, "judge"))
        case _:
            return None


async def keep_key(
    session: AsyncSession,
    setter: Setter,
    trigger_id: UUID,
    person_id: UUID | None,
    tool: MadeTool,
    touched: Touched | None,
) -> None:
    """Keep the key ``judged_key`` decided for the trigger ``trigger_id``: none when it said
    none. Flushed."""
    if touched is None:
        return
    await keep_for_trigger(
        session,
        setter.actor,
        trigger_id,
        person_id,
        f"{MADE_PREFIX}{tool.name}",
        things=touched.ids,
        whole=touched.whole,
        operation=touched.operation,
    )
