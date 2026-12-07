"""What several rewritten test modules share for step 3 (natural access), beside ``access_support``.

The owner holds every grant of the house by the base (ruling R5): what he asks goes at once, and an
"ask me first" he set on himself does not bind him. A test that needs a request of his to wait
therefore puts a lock with a condition in words on him, set by himself (on anyone else, set by the
owner): level 0 has no rule for it, and the judge reads the words (design of step 3, part 3.2, "une
condition dite en mots"). The fake model's judge then answers what the test scripts (``ASK``).
"""

import base64
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from chat_support import ChatPilot
from domo_common.gatekeeper_api import OutRequest, OutResponse
from domo_common.sandbox_api import RunRequest, RunResult
from domo_core.access import grants as access_grants
from domo_core.access.grants import Bounds, On
from domo_core.access.models import AccessGrant, AccessLock
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.actions.catalog import DEFAULT_POLICY, on_his_own_tables
from domo_core.actions.open_catalog import load_policy
from domo_core.audit.models import AuditEntry
from domo_core.gatekeeper_client import OutRefused
from domo_core.llm.catalog import UNKNOWN_PRICES, shipped_catalog
from domo_core.llm.models import Provider, ProviderModel, new_provider_id
from domo_core.llm.picker import ModelPicker
from domo_core.llm.router import Route
from domo_core.llm.spending import reserve
from domo_core.llm.spending_models import ModelCall, SpendingLimit
from domo_core.madetools.launch import HOUSE, ForWhom, LaunchDeps, Launched, launch
from domo_core.madetools.models import (
    ActionKind,
    BuildState,
    LaunchStop,
    MadeTool,
    MadeToolVersion,
    ToolBuild,
)
from domo_core.madetools.offered import READ_AS
from domo_core.madetools.service import fingerprint
from domo_core.outward.service import open_address
from domo_core.prompts import ToolWake
from domo_core.tools.context import ToolContext
from domo_core.tools.registry import TOOLS
from fakes import FakeAsk, FakeRefused, FakeSandbox, _as_access
from pydantic import JsonValue
from sqlalchemy import select

# The words of such a lock: only the judge reads them.
IN_WORDS = "only when I say so twice"


async def judged_for(session_factory: Any, person: Person, *action_types: str) -> None:
    """Each of ``action_types`` asked by ``person`` goes to the judge: a lock with a condition in
    words on ``person``, set by the owner (by himself when ``person`` is the owner; by ``person``
    when the household has no owner, written as it is: a test's setting, not a gesture of
    anyone's), committed."""
    async with session_factory() as writer:
        owner = await writer.scalar(select(Person).where(Person.role == "owner").limit(1))
        for action_type in action_types:
            if owner is not None:
                await access_grants.set_lock(
                    writer,
                    actor_of(owner),
                    On("person", person_id=person.id),
                    "type",
                    action_type,
                    "a lock of the test",
                    Bounds(words=IN_WORDS),
                )
                continue
            writer.add(
                AccessLock(
                    subject_kind="person",
                    person_id=person.id,
                    scope_kind="type",
                    scope=action_type,
                    reason="a lock of the test",
                    set_by=f"person:{person.id}",
                    words=IN_WORDS,
                    weekdays=[],
                )
            )
        await writer.commit()


# What the fake judge says for a request to wait for a yes, in the judge of access's own words
# (``access.judge.read_verdict``): the chat pilots' ``say_with_tool`` hands the judge its words as
# they are, and its old default ("yes") is no verdict of access's (the judge then falls back).
ASK = "ask: it waits for a yes"


def judged_in_access_words(chat: ChatPilot, default: str = ASK) -> ChatPilot:
    """``chat`` whose ``say_with_tool`` hands the judge a test's verdict in the judge of access's
    words (``fakes`` says ``yes`` as ``ask``, ``proof`` as ``ask who``...), ``default`` when the
    test says none: the pilots hand it as it is, and an old word is no verdict of access's."""
    said = chat.say_with_tool

    async def say_with_tool(
        name: str, args: dict[str, Any], *, text: str | None = None, judge: str = default
    ) -> Any:
        return await said(name, args, text=text, judge=_as_access(judge))

    chat.say_with_tool = say_with_tool  # type: ignore[method-assign]
    return chat


# --- models' keys and their spending (as ``test_spending`` makes them, which this batch does not
# import: another batch rewrites it) -------------------------------------------------------------

PILOT_MODELS = ("example-haiku-1", "example-sonnet-1", "example-opus-1")


async def add_key(
    session_factory: Any,
    giver: uuid.UUID,
    *,
    general: bool = False,
    models: Sequence[str] = PILOT_MODELS,
    kind: str = "openai_compatible",
    base_url: str = "https://llm.example.com/v1",
) -> Provider:
    """A key of ``giver`` with a key in the vault, listing ``models`` (committed)."""
    provider_id = new_provider_id()
    row = Provider(
        id=provider_id,
        kind=kind,
        base_url=base_url,
        secret_ref=f"provider:{provider_id}:api_key",
        given_by=giver,
        is_general=general,
    )
    async with session_factory() as writer:
        writer.add(row)
        await writer.flush()
        writer.add_all(ProviderModel(provider_id=provider_id, model_id=m) for m in models)
        await writer.commit()
    return row


async def add_limit(
    session_factory: Any,
    provider_id: str,
    *,
    amount: str,
    set_by: uuid.UUID,
    currency: str = "USD",
    period: str = "month",
    person_id: uuid.UUID | None = None,
    warn_at: int | None = None,
    role: str | None = None,
    split: str | None = None,
) -> uuid.UUID:
    """A firm limit on the key ``provider_id`` (for one person, a role, or the whole key),
    committed."""
    async with session_factory() as writer:
        limit = SpendingLimit(
            provider_id=provider_id,
            person_id=person_id,
            role=role,
            split=split,
            amount=Decimal(amount),
            currency=currency,
            period=period,
            warn_at_percent=warn_at,
            set_by=set_by,
        )
        writer.add(limit)
        await writer.commit()
        return limit.id


async def add_spent(
    session_factory: Any, provider_id: str, usd: str, *, person_id: uuid.UUID, at: datetime
) -> None:
    """A call of ``person_id`` on the key, settled at ``usd``, made at ``at`` (committed)."""
    async with session_factory() as writer:
        writer.add(
            ModelCall(
                provider_id=provider_id,
                person_id=person_id,
                task="conversation",
                model_id="example-sonnet-1",
                status="settled",
                reserved_usd=Decimal(usd),
                cost_usd=Decimal(usd),
                started_at=at,
                settled_at=at,
            )
        )
        await writer.commit()


def route_on(key: Provider, *, model_id: str = "example-sonnet-1") -> Route:
    """The conversation's route on ``key`` at the prices of a model the catalog does not know."""
    return Route(
        provider=key,
        model_id=model_id,
        level="medium",
        prices=UNKNOWN_PRICES,
        task="conversation",
        price_known=False,
    )


def picker_on(key: Provider, session_factory: Any, clock: Any, factory: Any, **options: Any) -> Any:
    """The model picker of the key's giver on ``key`` (as ``test_picker`` makes it)."""
    return ModelPicker(
        session_factory=session_factory,
        model_factory=factory,
        provider=key,
        person_id=key.given_by,
        clock=clock,
        **options,
    )


async def try_reserve(
    session_factory: Any, key: Provider, person: Person, clock: Any, usd: str
) -> Any:
    """``reserve`` for ``person`` on ``key``, committed: an id if the call fits."""
    async with session_factory() as session:
        reserved = await reserve(
            session,
            route=route_on(key),
            person_id=person.id,
            max_usd=Decimal(usd),
            now=clock(),
            catalog=shipped_catalog(),
            zone=None,
        )
        await session.commit()
    return reserved


# --- tools Domo made (as ``test_madetools_handover`` and ``test_madetools_in_turn`` make them,
# which this batch does not import: another batch rewrites them) --------------------------------

TOOL_PARAMETERS: dict[str, Any] = {"type": "object", "properties": {"n": {"type": "integer"}}}
# The operation every test tool declares unless told otherwise, and its beginning: every request
# of a program but a read follows one.
OPERATIONS: dict[str, Any] = {"run": {"says": "Does what it does.", "risks": []}}
BEGIN: dict[str, Any] = {"do": "begin", "operation": "run"}
# A fake program: what it gives back, from its request and the channel of its requests.
Program = Callable[[RunRequest, FakeAsk], Awaitable[JsonValue]]


def code_of(name: str) -> str:
    return f"# {name}\ndef run(entry):\n    return None\n"


def name_of(request: RunRequest) -> str:
    """The tool a run is of: its code starts with its name."""
    return request.code.split("\n", 1)[0].removeprefix("# ")


async def add_tool(
    session_factory: Any,
    name: str,
    operations: dict[str, Any] | None = None,
    *,
    parameters: dict[str, Any] | None = None,
) -> MadeTool:
    """A ready tool ``name`` (Domo's), its version and its kind, declaring ``operations``
    (``OPERATIONS`` by default) and taking ``parameters`` (``TOOL_PARAMETERS`` by default);
    committed."""
    async with session_factory() as writer:
        tool = MadeTool(
            name=name,
            description=f"Does {name}.",
            parameters=TOOL_PARAMETERS if parameters is None else parameters,
            operations=OPERATIONS if operations is None else operations,
        )
        writer.add(tool)
        await writer.flush()
        version = MadeToolVersion(
            tool_id=tool.id,
            fingerprint=fingerprint(code_of(name)),
            code=code_of(name),
            state="ready",
        )
        writer.add(version)
        await writer.flush()
        tool.current_version_id = version.id
        writer.add(
            ActionKind(
                action_type=f"made.{name}",
                description=f"Launch {name}.",
            )
        )
        await writer.commit()
        return tool


# What a call of a split gives, and what it is asked: words that must reach no audit entry.
LUNCH: dict[str, Any] = {"what": "lunch at the harbour", "amount": 42.5, "people": 2}


def from_program(name: str) -> dict[str, Any]:
    """What a result says of the program whose words it holds: the tool ``name``, built to reach
    no address (the test tools declare none)."""
    return {"program": name, "built_to_reach": [], "read_as": READ_AS}


def answers(*outputs: RunResult) -> Callable[[RunRequest], RunResult]:
    """A sandbox's answers, one per run, in order (the last one again after them)."""
    given = list(outputs)

    def run(request: RunRequest) -> RunResult:
        return given.pop(0) if len(given) > 1 else given[0]

    return run


def done(output: Any) -> RunResult:
    """A run that ended well, giving back ``output``."""
    return RunResult(status="done", output=output, seconds=0.25)


async def open_build(
    server: Any, person: Person, *, name: str = "tally", state: BuildState = "building"
) -> uuid.UUID:
    """A build of ``name`` that ``person`` opened, in ``state``, opened now; committed."""
    async with server.session_factory() as session:
        build = ToolBuild(
            name=name,
            purpose=f"Keep the {name} of the household.",
            opened_by=person.id,
            state=state,
            created_at=server.clock(),
            last_progress_at=server.clock(),
        )
        session.add(build)
        await session.commit()
        return build.id


def by_program(**programs: Program) -> FakeSandbox:
    """A sandbox that runs, for each tool, its program (a tool not named gives back nothing)."""

    async def program(request: RunRequest, ask: FakeAsk) -> JsonValue:
        found = programs.get(name_of(request))
        return None if found is None else await found(request, ask)

    return FakeSandbox(program=program)


def waking(*contents: JsonValue, result: JsonValue = None) -> Program:
    """A program that wakes Domo with each of ``contents``, then gives back ``result``."""

    async def program(request: RunRequest, ask: FakeAsk) -> JsonValue:
        await ask(BEGIN)
        for content in contents:
            await ask({"do": "wake", "content": content})
        return result

    return program


async def offered_in_a_turn(chat: ChatPilot) -> tuple[set[str], str]:
    """The tools a turn of ``chat`` offers the model, and its system prompt."""
    first = len(chat.server.calls)
    await chat.say("hello")
    main = [call for call in chat.server.calls[first:] if call.tools]
    assert main, "the turn offered no tool"
    return {tool.name for tool in main[0].tools}, main[0].system


# --- a call's context, a note left (as ``test_notes`` and ``test_notes_of_domo`` make them, which
# this batch does not import: another batch rewrites them) ---------------------------------------


def call_context(
    person: Person, session_factory: Any, clock: Any, *, described: Any = None, said: Any = None
) -> ToolContext:
    """The context of a call of ``person``'s, in a conversation of no consequence."""
    return ToolContext(
        session_factory=session_factory,
        actor=actor_of(person),
        person=person,
        conversation_id=uuid.uuid4(),
        origin="https://domo.example.com/",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=clock,
        registry=TOOLS,
        policy=DEFAULT_POLICY,
        reply_message_id=None,
        described_action=described,
        said=said,
    )


def alone(ctx: ToolContext) -> ToolContext:
    """``ctx`` for a turn the assistant acts in on his own, as the core makes one."""
    return replace(ctx, on_his_own=True, policy=on_his_own_tables(ctx.policy))


async def leave(ctx: ToolContext, recipient: str, text: str = "Hi", **more: Any) -> Any:
    """A note to ``recipient`` left through the real tool."""
    return await TOOLS["note_leave"].execute({"recipient": recipient, "text": text, **more}, ctx)


# --- a launch that stops for its cost (as ``test_madetools_yes`` and ``test_program_run`` make
# them, which this batch does not import: another batch rewrites them) --------------------------

ORDER: dict[str, Any] = {
    "order": {"says": "Order the pizzas of the week.", "risks": ["costs", "outward"]},
    "follow": {"says": "Follow the order.", "risks": []},
}
ARGUMENTS: dict[str, Any] = {"n": 2}
# Whom a launch woke, with what.
Woken = list[tuple[uuid.UUID, list[ToolWake]]]
# A program run by hand: its code, its arguments.
HAND_CODE = "# by hand\ndef run(entry):\n    return entry['arguments']['n'] * 2\n"
WRITE: dict[str, Any] = {"do": "write", "sql": "SELECT 1", "params": [], "space": "common"}


class Shop:
    """The program of ``order``: it begins ``order`` at the price of the moment, then writes the
    order in its corner of the base and gives back how many orders it holds."""

    def __init__(self, price: int = 3250) -> None:
        self.price = price
        self.ordered = 0

    async def __call__(self, request: RunRequest, ask: FakeAsk) -> JsonValue:
        await ask({"do": "begin", "operation": "order", "amount_cents": self.price})
        self.ordered += 1
        return self.ordered


def deps_at(session_factory: Any, clock: Any, sandbox: FakeSandbox, woken: Woken) -> LaunchDeps:
    """What a launch needs, with a waker that notes whom it woke with what."""

    async def waker(person_id: uuid.UUID, said: Sequence[ToolWake], *, on_his_own: bool) -> bool:
        woken.append((person_id, list(said)))
        return True

    return LaunchDeps(
        session_factory=session_factory,
        sandbox=sandbox,
        clock=clock,
        policy_base=DEFAULT_POLICY,
        wakes=None,
        waker=waker,
        tools_base=None,
    )


async def launched(
    deps: LaunchDeps, tool_id: uuid.UUID, person: Person | None, yes: LaunchStop | None = None
) -> Launched:
    """``tool_id`` launched by a trigger for ``person`` (``None``: for the house)."""
    for_whom = HOUSE if person is None else ForWhom(person)
    return await launch(
        deps, tool_id, arguments=ARGUMENTS, for_whom=for_whom, cause="trigger", yes=yes
    )


async def stops(session_factory: Any) -> list[LaunchStop]:
    async with session_factory() as reader:
        return list(
            (await reader.scalars(select(LaunchStop).order_by(LaunchStop.created_at))).all()
        )


async def policy_of(session_factory: Any) -> Any:
    """The catalog with the kinds of Domo's tools, as a decision outside a turn reads it."""
    async with session_factory() as session:
        return await load_policy(session, DEFAULT_POLICY)


def by_hand(**more: Any) -> dict[str, Any]:
    """The arguments of a program run by hand."""
    return {"code": HAND_CODE, "arguments": {"n": 21}, "operations": {}, **more}


def writes_after(operation: str, amount: int | None = None) -> Any:
    """A program that begins ``operation`` (with ``amount``, when given), then writes in the
    common space; it gives back what came of the write (its refusal, or ``None``)."""

    async def program(request: RunRequest, ask: FakeAsk) -> JsonValue:
        begin: dict[str, Any] = {"do": "begin", "operation": operation}
        if amount is not None:
            begin["amount_cents"] = amount
        await ask(begin)
        try:
            await ask(WRITE)
        except FakeRefused as refused:
            return refused.reason
        return "written"

    return program


def an_agreement(
    tool_id: uuid.UUID,
    for_person_id: uuid.UUID | None,
    *,
    operation: str = "order",
    amount: int = 4000,
    times: int = 1,
    per: str = "week",
    weekdays: list[int] | None = None,
) -> AccessGrant:
    """A standing agreement: a grant on the tool's operation, for the person (or the house, for
    ``None``: on the assistant), its days said Monday 1 to Sunday 7."""
    return AccessGrant(
        subject_kind="assistant" if for_person_id is None else "person",
        person_id=for_person_id,
        scope_kind="operation",
        scope=f"{tool_id}:{operation}",
        amount_cents_at_most=amount,
        times=times,
        per=per,
        weekdays=[] if weekdays is None else [day - 1 for day in weekdays],
        reason="a standing agreement",
        set_by="domo" if for_person_id is None else f"person:{for_person_id}",
    )


async def add_call(
    session_factory: Any,
    key_id: str,
    person: Person,
    at: datetime,
    *,
    task: str = "conversation",
    usd: str = "0.1",
) -> None:
    """A call of ``person``'s on the key ``key_id``, settled at ``usd``, made at ``at`` (as
    ``test_newcomers`` makes it), committed."""
    async with session_factory() as writer:
        writer.add(
            ModelCall(
                provider_id=key_id,
                person_id=person.id,
                task=task,
                model_id="example-sonnet-1",
                status="settled",
                reserved_usd=Decimal(usd),
                cost_usd=Decimal(usd),
                started_at=at,
                settled_at=at,
            )
        )
        await writer.commit()


# --- going out (as ``test_madetools_out`` has it, which another batch rewrites) -----------------

LIGHTS = "192.168.1.20"
PORT = 8080


class FakeOut:
    """The gatekeeper's relay for programs: it keeps each request it is given (``asked``) and
    answers ``body`` (``status`` 200, from the house), or the zone of ``zones`` for a resolve
    only; ``refuse`` makes it refuse every request that is not a resolve with that code. A send
    whose zone (``zones``, else ``moved`` once a name was resolved) is not the one it expects is
    refused ``zone_changed``, as the gatekeeper does: nothing is sent."""

    def __init__(
        self,
        body: bytes = b'{"on": true}',
        *,
        zones: dict[str, str] | None = None,
        refuse: str | None = None,
        moved: dict[str, str] | None = None,
        refuse_lookup: str | None = None,
    ) -> None:
        self.asked: list[OutRequest] = []
        self.body = body
        self.zones = zones or {}
        self.refuse = refuse
        self.moved = moved or {}
        self.refuse_lookup = refuse_lookup

    @property
    def sent(self) -> list[OutRequest]:
        """What was really sent: every request but a resolve only."""
        return [request for request in self.asked if not request.resolve_only]

    async def out(self, request: OutRequest) -> OutResponse:
        self.asked.append(request)
        host = request.url.split("//", 1)[1].split("/", 1)[0].rsplit(":", 1)[0]
        zone = cast(Any, self.zones.get(host, "house"))
        if request.resolve_only and self.refuse_lookup is not None:
            raise OutRefused(self.refuse_lookup)
        if request.resolve_only:
            return OutResponse(status=0, headers={}, body_b64="", zone=zone, hops=0)
        zone = cast(Any, self.moved.get(host, zone))
        if request.expect_zone is not None and zone != request.expect_zone:
            raise OutRefused("zone_changed")
        if self.refuse is not None:
            raise OutRefused(self.refuse)
        if len(self.body) > request.most_bytes:
            raise OutRefused("too_big")
        return OutResponse(
            status=200,
            headers={"content-type": "application/json"},
            body_b64=base64.b64encode(self.body).decode("ascii"),
            zone=zone,
            hops=0,
        )


def going_out(
    session_factory: Any, clock: Any, programs: dict[str, Any], gatekeeper: Any
) -> LaunchDeps:
    """What a launch needs, with ``gatekeeper`` as the way out."""
    deps = deps_at(session_factory, clock, by_program(**programs), [])
    return replace(deps, gatekeeper=gatekeeper)


async def opened(
    session_factory: Any,
    tool_name: str | None,
    host: str = LIGHTS,
    port: int = PORT,
    *,
    on_host: bool = False,
) -> None:
    """The address ``host``:``port`` opened to ``tool_name`` by the assistant (committed)."""
    async with session_factory() as writer:
        await open_address(
            writer,
            tool_name=tool_name,
            host=host,
            port=port,
            on_host=on_host,
            by="domo",
            now=datetime.now(UTC),
        )
        await writer.commit()


async def audit_of(session_factory: Any, *actions: str) -> list[AuditEntry]:
    """The audit lines of ``actions``, oldest first."""
    async with session_factory() as reader:
        found = await reader.scalars(
            select(AuditEntry).where(AuditEntry.action.in_(actions)).order_by(AuditEntry.id)
        )
        return list(found.all())


async def all_audit(session_factory: Any) -> list[AuditEntry]:
    """Every audit line, oldest first."""
    async with session_factory() as reader:
        return list((await reader.scalars(select(AuditEntry).order_by(AuditEntry.id))).all())


# --- the keys of the house (as ``test_keys_house`` has them, which another batch rewrites) ------

UPKEEP_FIRST_SENTENCE = (
    "You are the assistant. The person you are talking with has no model key that the assistant "
    "may use for them."
)


async def deny_on_the_general_key(owner_chat: ChatPilot, name: str) -> None:
    """The owner says ``name`` brings their own key: they are no longer on the general key."""
    reply = await owner_chat.say_with_tool(
        "keys_house", {"person": name, "on_general_key": "deny"}, judge="do"
    )
    assert reply.actions == [{"tool": "keys_house", "status": "done"}]


# --- a child's request that waits for the owner's yes --------------------------------------------


async def the_owner_asks_first(lock_access: Any, child: Person, action_type: str) -> Any:
    """The owner's "ask me first" on the child's ``action_type``: the child's call waits in their
    conversation for the owner's yes (a request of theirs that the owner answers). An adult's own
    "ask me first" would send it to that adult as theirs to answer (``conftest``'s fixture)."""
    return await lock_access(action_type, person=child, ask_me_first=True)
