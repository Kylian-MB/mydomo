"""The models of a turn (``ModelPicker``): each call takes the route of its kind of task on the key
of the request, the protected calls never take a model under medium, the key is read again before
each call, and a model too small for the history is left out."""

import uuid
from collections.abc import Sequence

import pytest
from domo_core.accounts.actors import actor_of
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.actions.described import DescribedAction
from domo_core.chat.agent import TurnFailed, run_turn
from domo_core.confirmations.service import requester_context
from domo_core.conversation.access_step import judged_once
from domo_core.llm import picker as picker_module
from domo_core.llm.models import (
    ModelChoices,
    ModelLesson,
    Provider,
    ProviderModel,
    new_provider_id,
)
from domo_core.llm.picker import MAX_THINK_UPS, MID_TURN_RAISE, ModelPicker, Raised
from domo_core.llm.spending_models import CatalogSnapshot
from domo_core.llm.types import THINKING_ROOM, ChatMessage, ModelCallError, Thinking
from domo_core.tools.context import ToolContext
from domo_core.tools.registry import TOOLS
from fakes import FakeChatModel, fake_factory
from sqlalchemy import delete, select

PILOT_MODELS = ("example-haiku-1", "example-sonnet-1", "example-opus-1")


async def add_key(
    session_factory,
    giver: uuid.UUID,
    models: Sequence[str] = PILOT_MODELS,
    *,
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
        is_general=True,
    )
    async with session_factory() as writer:
        writer.add(row)
        await writer.flush()
        writer.add_all(ProviderModel(provider_id=provider_id, model_id=m) for m in models)
        await writer.commit()
    return row


def picker_on(key: Provider, session_factory, clock, factory, **options) -> ModelPicker:
    return ModelPicker(
        session_factory=session_factory,
        model_factory=factory,
        provider=key,
        person_id=key.given_by,
        clock=clock,
        **options,
    )


@pytest.fixture
async def owner(add_member):
    return await add_member("Owner", "owner")


async def test_the_judge_never_takes_a_model_below_medium(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id, ["x-haiku"])
    factory = fake_factory(FakeChatModel(["ok"], judge="do"))
    picker = picker_on(key, session_factory, clock, factory)

    assert await picker.model_for("judge") is None
    assert factory.requested == []

    ctx = ToolContext(
        session_factory=session_factory,
        actor=actor_of(owner),
        person=owner,
        conversation_id=uuid.uuid4(),
        origin="https://domo.example.com/",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=clock,
        registry=TOOLS,
        policy=DEFAULT_POLICY,
        # The turn answers a message of theirs: what is judged is a request they made.
        reply_message_id=uuid.uuid4(),
        models=picker,
    )
    rename = DescribedAction("core", "profile.rename", None, "self_profile", "household")
    judgement = await judged_once(ctx, ctx.actor, rename, says="rename themselves")
    # As when the judge does not answer: its rule decides (what is undone, free and their own
    # goes: design of step 3, part 3.4). The model was never called.
    assert not isinstance(judgement, str)
    assert (judgement.verdict, judgement.fallback) == ("do", True)
    assert factory.requested == []
    # The conversation is no protected task: it takes the small model.
    await picker.conversation()
    assert factory.requested == [(key.id, "x-haiku")]


async def test_someone_elses_request_never_runs_on_the_deciders_models(
    owner, add_member, session_factory, clock
):
    # The one who decides lends the judge their models; the request runs as the one who asked's,
    # reading its key from what it stores (``confirmations.service.requester_context``).
    key = await add_key(session_factory, owner.id)
    picker = picker_on(key, session_factory, clock, fake_factory(FakeChatModel(["ok"])))
    dana = await add_member("Dana", "adult")
    ctx = ToolContext(
        session_factory=session_factory,
        actor=actor_of(owner),
        person=owner,
        conversation_id=uuid.uuid4(),
        origin="https://domo.example.com/",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=clock,
        registry=TOOLS,
        policy=DEFAULT_POLICY,
        reply_message_id=uuid.uuid4(),
        models=picker,
        judge_models=picker,
    )
    build = requester_context(ctx)
    theirs = build(dana, uuid.uuid4())
    assert (theirs.models, theirs.judge_models) == (None, picker)
    assert build(owner, uuid.uuid4()).models is picker


async def test_each_task_gets_its_route(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id)
    factory = fake_factory(FakeChatModel(["ok"]))
    picker = picker_on(key, session_factory, clock, factory)

    await picker.conversation()
    assert await picker.model_for("judge") is not None
    assert factory.requested == [(key.id, "example-sonnet-1")] * 2
    route = picker.conversation_route
    assert route is not None
    assert (route.provider.id, route.model_id, route.level, route.task) == (
        key.id,
        "example-sonnet-1",
        "medium",
        "conversation",
    )
    assert picker.provider.id == key.id


async def test_a_conversation_without_a_route_fails_with_no_model(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id, [])
    picker = picker_on(key, session_factory, clock, fake_factory(FakeChatModel(["ok"])))

    assert await picker.model_for("conversation") is None
    with pytest.raises(ModelCallError) as raised:
        await picker.conversation()
    assert raised.value.kind == "no_model"
    assert picker.conversation_route is None
    # A turn asks the picker before its first round: it fails at once, with nothing said.
    events = [
        event
        async for event in run_turn(
            models=picker,
            system_prompt="S",
            history=[ChatMessage("user", "hi")],
            max_output_tokens=32,
        )
    ]
    assert events == [TurnFailed("no_model", "")]


async def test_the_picker_reads_the_key_again_at_each_call(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id)
    factory = fake_factory(FakeChatModel(["ok"]))
    picker = picker_on(key, session_factory, clock, factory)
    await picker.conversation()

    # The key is removed while the turn goes on.
    async with session_factory() as writer:
        await writer.execute(delete(Provider).where(Provider.id == key.id))
        await writer.commit()

    assert await picker.model_for("judge") is None
    with pytest.raises(ModelCallError) as raised:
        await picker.conversation()
    assert raised.value.kind == "no_model"
    assert factory.requested == [(key.id, "example-sonnet-1")]


def entry(context: int, price: int) -> dict[str, object]:
    return {
        "input": str(price),
        "output": str(price),
        "cache_read": str(price),
        "cache_write": str(price),
        "context": context,
        "output_tokens": 1000,
        "tools": True,
        "vision": False,
    }


async def test_a_model_too_small_for_the_history_is_dropped(owner, session_factory, clock):
    # The catalog of now is the latest snapshot: two models of the same level, the cheaper one
    # with a small context.
    async with session_factory() as writer:
        writer.add(
            CatalogSnapshot(
                data={
                    "source": "models.dev",
                    "fetched": "2026-11-08",
                    "usd_per_eur": "1.1",
                    "providers": {
                        "anthropic": {
                            "claude-sonnet-short": entry(context=2_000, price=1),
                            "claude-sonnet-long": entry(context=200_000, price=3),
                        },
                        "openai": {},
                        "google": {},
                    },
                }
            )
        )
        await writer.commit()
    key = await add_key(
        session_factory,
        owner.id,
        ["claude-sonnet-short", "claude-sonnet-long"],
        kind="anthropic",
        base_url="https://api.anthropic.com",
    )

    short = fake_factory(FakeChatModel(["ok"]))
    await picker_on(key, session_factory, clock, short).conversation()
    assert short.requested == [(key.id, "claude-sonnet-short")]

    long = fake_factory(FakeChatModel(["ok"]))
    picker = picker_on(key, session_factory, clock, long, min_context=5_000)
    await picker.conversation()
    # The judge is not sent the history: its call is small, it takes the cheaper one.
    await picker.model_for("judge")
    assert long.requested == [(key.id, "claude-sonnet-long"), (key.id, "claude-sonnet-short")]


async def test_a_picker_takes_its_main_task(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id)
    factory = fake_factory(FakeChatModel(["ok"]))
    picker = picker_on(key, session_factory, clock, factory, main_task="upkeep")

    await picker.conversation()
    # The upkeep starts small.
    assert factory.requested == [(key.id, "example-haiku-1")]
    route = picker.conversation_route
    assert route is not None and (route.task, route.level) == ("upkeep", "small")


async def test_at_least_raises_the_floor_of_a_task_that_is_not_the_main_one(
    owner, session_factory, clock
):
    key = await add_key(session_factory, owner.id)
    factory = fake_factory(FakeChatModel(["ok"]))
    picker = picker_on(key, session_factory, clock, factory)

    # The writing of texts starts small; asked for at least a level, it takes that one.
    await picker.model_for("writing")
    await picker.model_for("writing", at_least="medium")
    await picker.model_for("writing", at_least="strong")
    # A level under the task's own changes nothing: the checking starts at medium.
    await picker.model_for("checking", at_least="small")
    assert factory.requested == [
        (key.id, "example-haiku-1"),
        (key.id, "example-sonnet-1"),
        (key.id, "example-opus-1"),
        (key.id, "example-sonnet-1"),
    ]
    # The main calls are not raised by it.
    await picker.conversation()
    assert factory.requested[-1] == (key.id, "example-sonnet-1")


async def test_at_least_and_a_step_up_of_the_main_task_take_the_higher(
    owner, session_factory, clock
):
    key = await add_key(session_factory, owner.id)
    factory = fake_factory(FakeChatModel(["ok"]))
    picker = picker_on(key, session_factory, clock, factory, main_task="upkeep")

    # The upkeep starts small; a step up makes its floor medium.
    assert picker.step_up() == "medium"
    await picker.model_for("upkeep", at_least="small")
    await picker.model_for("upkeep", at_least="strong")
    await picker.model_for("upkeep")
    assert factory.requested == [
        (key.id, "example-sonnet-1"),
        (key.id, "example-opus-1"),
        (key.id, "example-sonnet-1"),
    ]


# --- how much he thinks (« Il décide lui-même », « Sans réflexion ») ---------------------------


async def set_thinking(session_factory, level: str, scope: str = "household") -> None:
    async with session_factory() as writer:
        row = await writer.get(ModelChoices, scope)
        if row is None:
            writer.add(ModelChoices(scope=scope, choices={"thinking": level}))
        else:
            row.choices = {**row.choices, "thinking": level}
        await writer.commit()


def a_picker(key: Provider, session_factory, clock, **options) -> ModelPicker:
    return picker_on(key, session_factory, clock, fake_factory(FakeChatModel(["ok"])), **options)


def test_what_was_tried_on_a_real_model_is_in_the_table():
    """Tried on a real model of that provider on 2026-11-28: a raise within a turn works. A
    kind that was not tried is not named (``always``, as its documentation reads)."""
    assert dict(MID_TURN_RAISE) == {"anthropic": "always"}
    assert MAX_THINK_UPS == 2


async def test_a_turn_does_not_think_by_default(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id)
    picker = a_picker(key, session_factory, clock)

    assert picker.thinking_now() == Thinking("none", 1024)
    await picker.conversation()
    assert picker.thinking_now() == Thinking("none", 1024)


async def test_the_first_call_takes_his_setting_with_a_bounded_room(owner, session_factory, clock):
    """The code caps nothing he chose: the first call of a turn is asked the level he set, like
    the ones after it; its floor is only that the room is bounded."""
    key = await add_key(session_factory, owner.id)
    await set_thinking(session_factory, "high")
    picker = a_picker(key, session_factory, clock)

    await picker.conversation()
    assert picker.thinking_now() == Thinking("high", 16384)
    await picker.conversation()
    assert picker.thinking_now() == Thinking("high", 16384)
    for level, room in THINKING_ROOM.items():
        await set_thinking(session_factory, level)
        await picker.conversation()
        assert picker.thinking_now() == Thinking(level, room)


async def test_the_setting_of_a_key_sits_on_the_household_s(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id)
    await set_thinking(session_factory, "low")
    await set_thinking(session_factory, "medium", scope=f"provider:{key.id}")
    picker = a_picker(key, session_factory, clock)

    await picker.conversation()
    assert picker.thinking_now() == Thinking("medium", 8192)


@pytest.mark.parametrize(
    ("kind", "base_url"),
    [
        ("anthropic", "https://api.anthropic.com"),
        ("openai_compatible", "https://llm.example.com/v1"),
    ],
)
async def test_a_raise_within_a_turn_holds_from_his_next_step(
    owner, session_factory, clock, kind, base_url
):
    """What the live trial showed (2026-11-28): a raise works within a turn, from none and from
    a level. Where it was tried, the raise says what it reads again: the whole conversation once
    when the last call did not think; a kind that was not tried says nothing of it."""
    key = await add_key(session_factory, owner.id, kind=kind, base_url=base_url)
    picker = a_picker(key, session_factory, clock)
    await picker.conversation()
    assert picker.thinking_now() == Thinking("none", 1024)
    tried = kind == "anthropic"

    assert picker.think_more() == Raised("low", "your next step", True if tried else None)
    assert picker.thinking_now() == Thinking("low", 2048)
    # A second raise before the next call: still one re-read, of a conversation not yet thought.
    assert picker.think_more() == Raised("medium", "your next step", True if tried else None)
    assert picker.thinking_now() == Thinking("medium", 8192)
    assert picker.think_ups == 2


async def test_a_raise_from_a_level_reads_nothing_again(owner, session_factory, clock):
    key = await add_key(
        session_factory, owner.id, kind="anthropic", base_url="https://api.anthropic.com"
    )
    await set_thinking(session_factory, "low")
    picker = a_picker(key, session_factory, clock)
    await picker.conversation()

    assert picker.think_more() == Raised("medium", "your next step", False)
    # Once a call was made at the level raised from none, the next raise reads nothing again.
    await set_thinking(session_factory, "none")
    other = a_picker(key, session_factory, clock)
    await other.conversation()
    assert other.think_more() == Raised("low", "your next step", True)
    await other.conversation()
    assert other.think_more() == Raised("medium", "your next step", False)


async def test_think_more_holds_from_the_next_step_when_the_turn_already_thinks(
    owner, session_factory, clock, monkeypatch
):
    key = await add_key(session_factory, owner.id)
    monkeypatch.setattr(picker_module, "MID_TURN_RAISE", {key.kind: "when_thinking"})
    await set_thinking(session_factory, "low")
    picker = a_picker(key, session_factory, clock)
    await picker.conversation()

    assert picker.think_more() == Raised("medium", "your next step", False)
    assert picker.thinking_now() == Thinking("medium", 8192)


async def test_think_more_on_a_turn_begun_without_thinking_is_for_the_next_request(
    owner, session_factory, clock, monkeypatch
):
    """On a key whose level cannot be switched on mid-turn, the raise never claims to hold now:
    the turn keeps the level of its first call, and nothing new is sent."""
    key = await add_key(session_factory, owner.id)
    monkeypatch.setattr(picker_module, "MID_TURN_RAISE", {key.kind: "when_thinking"})
    picker = a_picker(key, session_factory, clock)
    await picker.conversation()

    assert picker.think_more() == Raised("low", "your next request")
    assert picker.thinking_now() == Thinking("none", 1024)
    await picker.conversation()
    assert picker.thinking_now() == Thinking("none", 1024)


async def test_a_key_that_never_changes_mid_turn_keeps_the_level_of_its_first_call(
    owner, session_factory, clock, monkeypatch
):
    key = await add_key(session_factory, owner.id)
    monkeypatch.setattr(picker_module, "MID_TURN_RAISE", {key.kind: "never"})
    await set_thinking(session_factory, "low")
    picker = a_picker(key, session_factory, clock)
    await picker.conversation()

    assert picker.think_more() == Raised("medium", "your next request")
    assert picker.thinking_now() == Thinking("low", 2048)
    # Nor does a change of his setting made during the turn: it is the next request's.
    await set_thinking(session_factory, "high")
    await picker.conversation()
    assert picker.thinking_now() == Thinking("low", 2048)


async def test_another_kind_of_key_raises_at_once(owner, session_factory, clock, monkeypatch):
    """A kind the table does not name changes its level between two calls."""
    key = await add_key(session_factory, owner.id)
    monkeypatch.setattr(picker_module, "MID_TURN_RAISE", {"anthropic": "never"})
    picker = a_picker(key, session_factory, clock)
    await picker.conversation()

    assert picker.think_more() == Raised("low", "your next step")
    assert picker.thinking_now() == Thinking("low", 2048)


async def test_twice_at_most_and_nothing_above_high(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id)
    picker = a_picker(key, session_factory, clock)
    await picker.conversation()

    assert picker.think_more() == Raised("low", "your next step")
    assert picker.think_more() == Raised("medium", "your next step")
    assert picker.think_more() is None
    assert (picker.think_ups, picker.thinking_now()) == (2, Thinking("medium", 8192))

    # At the highest level there is nothing above: nothing changes, and no raise is counted.
    await set_thinking(session_factory, "high")
    top = a_picker(key, session_factory, clock)
    await top.conversation()
    assert top.think_more() is None
    assert (top.think_ups, top.thinking_now()) == (0, Thinking("high", 16384))
    # One step under it, one raise reaches it and the next finds nothing.
    await set_thinking(session_factory, "medium")
    near = a_picker(key, session_factory, clock)
    await near.conversation()
    assert near.think_more() == Raised("high", "your next step")
    assert near.think_more() is None
    assert near.think_ups == 1


async def test_what_was_carried_starts_the_turn_higher(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id)
    picker = a_picker(key, session_factory, clock, thinking_carried="medium")

    await picker.conversation()
    assert picker.thinking_now() == Thinking("medium", 8192)
    # The higher of what was carried and his setting; a raise starts from there.
    await set_thinking(session_factory, "low")
    await picker.conversation()
    assert picker.thinking_now() == Thinking("medium", 8192)
    assert picker.think_more() == Raised("high", "your next step")
    await set_thinking(session_factory, "high")
    lower = a_picker(key, session_factory, clock, thinking_carried="low")
    await lower.conversation()
    assert lower.thinking_now() == Thinking("high", 16384)


async def test_a_change_of_his_setting_during_the_turn_holds_from_his_next_call(
    owner, session_factory, clock
):
    key = await add_key(session_factory, owner.id)
    picker = a_picker(key, session_factory, clock)
    await picker.conversation()
    assert picker.thinking_now() == Thinking("none", 1024)

    await set_thinking(session_factory, "medium")
    await picker.conversation()
    assert picker.thinking_now() == Thinking("medium", 8192)


async def test_all_thinking_is_a_lesson_about_the_model(owner, session_factory, clock):
    key = await add_key(session_factory, owner.id)
    picker = a_picker(key, session_factory, clock)

    # Before any call there is no model to learn about.
    picker.note_all_thinking()
    await picker.conversation()
    picker.note_all_thinking()
    async with session_factory() as reader:
        assert (await reader.execute(select(ModelLesson))).scalars().all() == []
    # Written at the next call, like the lesson of a new try.
    await picker.conversation()
    async with session_factory() as reader:
        [lesson] = (await reader.execute(select(ModelLesson))).scalars().all()
    assert (lesson.model_id, lesson.task, lesson.failures, lesson.last_reason) == (
        "example-sonnet-1",
        "conversation",
        1,
        "thought until its room was full and said nothing",
    )
