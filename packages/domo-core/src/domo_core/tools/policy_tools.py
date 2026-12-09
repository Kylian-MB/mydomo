"""The tools with which the owner reads and changes the settings of the house (decision D8).

The settings are how long a request may wait, the household's time zone, how big the tools' own
database may grow (``tools.base_mb``) and how the voice listens. Whether an action is done now is
no setting: access decides it (``access``), and what the owner wants asked first or never done
are locks and grants (``tools.access_tools``).

* ``policy_show`` (the owner only, changes nothing): what is set now, each setting with where its
  value comes from (``default`` or ``owner``), and the household's time zone (``None`` until the
  owner sets it);
* ``policy_update`` (the owner only): change one setting, or clear it with a ``null`` value
  (back to the default). The judge decides whether it is asked first, like any action. The
  change and its audit entry (``policy.updated``: the key, the old and the new value) are one
  transaction.

Who may use them is the catalog's business (``actions.catalog``): the barrier refuses them to
anyone but the owner, and the model of anyone else is not shown them.
"""

from typing import Final

from domo_core.access.actor import Actor
from domo_core.actions.described import DescribedAction
from domo_core.audit.log import append_audit
from domo_core.confirmations.describe import describe_rule_change
from domo_core.household.settings import (
    ADULT_AGE_KEY,
    GUESTS_OWN_KEY,
    HEAR_OUTSIDE_KEY,
    KEYS_SETTINGS,
    LIFETIME_KEY,
    NAME_SETTINGS,
    TELL_ACCESS_KEY,
    TIME_ZONE_KEY,
    TOOLS_BASE_KEY,
    VOICE_GESTURE_KEY,
    InvalidSetting,
    SettingValue,
    load_policy_settings,
    update_policy_setting,
    validate_setting,
)
from domo_core.llm.types import JsonObject, ToolDefinition
from domo_core.texts.view import REFERENCE
from domo_core.tools.context import InvalidArguments, ToolContext, ToolOutcome

_UPDATE_ARGUMENTS: Final = frozenset({"key", "value"})


def _setting_from(arguments: JsonObject) -> tuple[str, SettingValue | None]:
    """The ``key`` and the ``value`` of a ``policy_update`` call. ``InvalidArguments`` unless
    they are the only two arguments and the settings accept them (``validate_setting``)."""
    if frozenset(arguments) != _UPDATE_ARGUMENTS:
        raise InvalidArguments("invalid", "the arguments are key and value")
    key: object = arguments["key"]
    value: object = arguments["value"]
    if not isinstance(key, str):
        raise InvalidArguments("invalid", "the key is a text")
    if key in KEYS_SETTINGS:
        # A right of its own, which the owner may give: one way to change them.
        raise InvalidArguments("invalid", "the rules of the keys are changed with keys_house")
    if key in NAME_SETTINGS:
        # The owner's alone, in a turn of their own: never through a policy update.
        raise InvalidArguments("invalid", "the house's name is not a rule to update")
    if value is not None and not isinstance(value, str | int):
        raise InvalidArguments("invalid", "the value is a text, a whole number or null")
    try:
        validate_setting(key, value)
    except InvalidSetting as refused:
        # The settings' own words: they never repeat the key or the value.
        raise InvalidArguments("invalid", str(refused)) from None
    return key, value


class PolicyShow:
    """Tell what the settings of the house are now."""

    definition = ToolDefinition(
        name="policy_show",
        description=(
            "See the settings of the house as they are now, each with its value and where it "
            'comes from ("default", or "owner" for their choice), and the household\'s time '
            "zone."
        ),
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
    )
    action_type = "policy.show"

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        if arguments:
            raise InvalidArguments("invalid", "this tool takes no arguments")
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=None,
            effect="read",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        if arguments:
            raise InvalidArguments("invalid", "this tool takes no arguments")
        async with ctx.session_factory() as session:
            settings = await load_policy_settings(session)
        time_zone = settings.time_zone
        return ToolOutcome(
            status="done",
            model_result={
                "settings": settings.rows(),
                "time_zone": None if time_zone is None else time_zone.key,
            },
            card={"key": "action.card.done.policy.show", "params": {}},
        )


class PolicyUpdate:
    """Change one of the settings of the house, or clear it."""

    definition = ToolDefinition(
        name="policy_update",
        description=(
            "Record their choice: how long a request may wait, the household's time zone, how "
            "big your tools' own base may grow, how the voice listens. Their choice is theirs: "
            "never refuse it yourself; as you do it, say once what it brings (means) unless "
            "they know it. A null value clears it. What they want asked first or never done "
            "is a lock, not a setting (lock_set). Keys: "
            f"{LIFETIME_KEY} (how long a request may wait for a yes before it expires, a whole "
            f"number of hours from 1 to 720); "
            f"{TIME_ZONE_KEY} (the household's time zone, its name such as Europe/Paris: a limit "
            "that speaks of the hour or the day needs it, and it is never guessed); "
            f"{TOOLS_BASE_KEY} (how big the base your tools keep their data in may grow, a whole "
            "number of MB from 16 to 1048576, 1024 unless they choose: beyond it a write of a "
            "tool is refused); "
            f"{ADULT_AGE_KEY} (the age from which you may lift a record's child mark on a date "
            "of birth you know, the whole number of years they give, 18 unless they choose); "
            f"{TELL_ACCESS_KEY} (true: they are told each time you give access, on your own, to "
            "someone new; false: they are not; null: you judge); "
            f"{GUESTS_OWN_KEY} (true: whoever joins as a visitor, invited by anyone or by you, "
            "comes with their own key and is off the general key; someone who lives here never "
            "is; false or null: someone you invite yourself uses the general key, within its "
            "limits); "
            f"{HEAR_OUTSIDE_KEY} (yes or no, no unless they choose: whether what "
            "the microphones hear may go to a model outside the house: the voice then listens "
            "freely, and the sound, who speaks and the words said near it leave the house); "
            f"{VOICE_GESTURE_KEY} (yes or no, no unless they choose: when no model at home can "
            "tell whether a sentence is said to you, the voice hears only what is said while the "
            "gesture is made, such as a held key: they talk while holding it, and what is heard "
            "stays at home unless it may go outside the house)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "The setting to change."},
                "value": {
                    "type": ["string", "integer", "boolean", "null"],
                    "description": (
                        "A number of hours for the lifetime, the name of a time zone, a number "
                        "of MB for the tools' base, a number of years for the age of a "
                        "grown-up, true or false for being told of each access given or for "
                        "guests bringing their own key, yes or no for the voice, or null to "
                        "clear their choice."
                    ),
                },
            },
            "required": ["key", "value"],
            "additionalProperties": False,
        },
    )
    action_type = "policy.update"

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        key, _ = _setting_from(arguments)
        # The key is one the settings accept (a name the code defines): it may be audited. The
        # value is not in the action.
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=key,
            effect="permissions",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        key, value = _setting_from(arguments)
        async with ctx.session_factory() as session:
            try:
                old, new = await update_policy_setting(
                    session, key=key, value=value, by=ctx.person.id, now=ctx.clock()
                )
            except InvalidSetting as refused:
                raise InvalidArguments("invalid", str(refused)) from None
            # Last, just before the commit.
            await append_audit(
                session,
                actor=f"person:{ctx.person.id}",
                action="policy.updated",
                details={"key": key, "old": old, "new": new},
            )
            await session.commit()
        result: JsonObject = {"key": key, "value": new}
        means = change_means(arguments)
        if means is not None:
            result["means"] = means
        return ToolOutcome(
            status="done",
            model_result=result,
            card={"key": "action.card.done.policy.update", "params": {}},
        )


def change_means(arguments: JsonObject) -> str | None:
    """What a ``policy_update`` call brings, in one plain English sentence (the one its card and
    the judge read, ``describe_rule_change``), for Domo to say once as he does it; ``None`` for a
    setting that has no sentence of its own."""
    try:
        return describe_rule_change(arguments, REFERENCE)
    except (KeyError, ValueError, InvalidSetting):
        return None
