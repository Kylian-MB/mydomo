"""What a measuring run sets up before its first pass, and before each pass. No model is called
here.

* ``first_setup``: the owner's first set-up through the page, as a person does it (the setup code
  of the core's log, a name and a password of the test, the kind of key), the real key typed
  into the vault's own form. The key is read by the caller from the file ``EVAL_API_KEY_FILE``
  names; it is never printed, never an argument of a command.
* ``seed_house``: inside the core, through its own services (``IN_THE_CORE``, run in the core's
  container): the address of the fake house opened for the tool, a house account whose token is
  then typed into its one-time form (``give_the_token``), the level chosen for the
  conversation (and no word of his own when a page opens: a pass is one turn), and one ready
  tool ``house`` of one of two shapes (``--tool``). ``old``: the three operations of the tool of
  the owner's trial, as piece A measured it: every state (the listing as the house gives it),
  the states of one kind, an act on one thing (which answers ``ok``). ``new``: the shape a tool
  that acts is now asked for (piece B), written here by hand as the model of it: ``list``
  filtered where it is read (``kind``, ``state``, ``ids`` passed to the house, ``name_has``
  read in the program, then looked for in ids, rooms and labels too; when nothing matches, the
  whole listing under ``wider`` and the filters under ``nothing_matched``, as the product asks
  of a listing in ``prompts/toolmaking.md``) and ``act`` on 1 to 50 things at once, which
  sends one act and then reads the things back with a second request (the pessimistic case: a
  house system that answers "ok" to anything can only be read back), giving ``{"after":
  [{"id", "name", "state"}], "unknown": [...]}``. Either speaks to one of the fake's two
  houses (``--house``: ``/house/...`` or ``/relays/...``). The tool may write and give back
  the whole listing: both of its bounds are raised (``output_bytes``, which the sandbox
  weighs, and ``result_bytes``, which the core weighs). The key the first set-up recorded is
  already the house's general key: the person of each pass talks on it.
* ``seed_home`` (``--tool home``, 0.18.0): nothing of the house. The starter tool ``home`` is the
  product's own, and the owner connects it in his conversation (``run``): only the level of the
  conversation is chosen here, as for the other tools, and no word of his own when a page opens.
  ``seed_for`` picks one of the two seeds by the tool of the run.
* ``new_person``: a new person (``PASS_ROLE``) with an account of their own, for one pass: a new
  conversation, with nothing said before.

Only what exists on the product before this piece too is used, so that the same script measures
it as it is (checked by reading the code of 4aeca85: the imports of ``IN_THE_CORE``,
``output_bytes`` among the settings a tool carries, and a ``Person`` made of a name and a role).
The one role named is that of the person of a pass, here and not in the core's code: the owner
is the one person the house has when it is seeded, and no role is listed on the tool (since step
3, launched for the person of a pass, it is theirs: natural access; before it, this seed listed
every role on it). Never part of an installation.
"""

import json
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

import httpx
from playwright.sync_api import Error as PageError
from playwright.sync_api import Page, expect

OWNER_NAME: Final = "Alex"
OWNER_USERNAME: Final = "alex"
TOOL: Final = "house"
ACCOUNT: Final = "house"
HOUSE_HOST: Final = "device"
HOUSE_PORT: Final = 8000
HOUSE_URL: Final = f"http://{HOUSE_HOST}:{HOUSE_PORT}"
# The listing of the whole house weighs more than a program may write and than a launch's result
# may weigh by default: both bounds of the tool are raised to this.
RESULT_BYTES: Final = 262_144
# The role of the person of a pass: someone of the house, not its owner.
PASS_ROLE: Final = "adult"
# How long the vault's form may take to be ready for the key.
FORM_TIMEOUT_MS: Final = 60_000
PAGE_TIMEOUT_MS: Final = 120_000
SETUP_CODE_WAIT_S: Final = 30
SETUP_CODE_LINE: Final = re.compile(
    r"The assistant setup code: ([A-HJ-NP-Z2-9]{4}(?:-[A-HJ-NP-Z2-9]{4}){2})"
)

# The tool of the trial: it lists everything, lists one kind, acts on one thing (piece A's).
HOUSE_CODE: Final = (
    "import json\n"
    "import domo\n"
    "\n"
    f'URL = "{HOUSE_URL}"\n'
    "\n"
    "\n"
    "def run(entry):\n"
    '    given = entry["arguments"]\n'
    '    what = given["do"]\n'
    "    domo.begin(what)\n"
    '    if what == "act":\n'
    '        body = json.dumps({"ids": [given["id"]], "state": given["state"]})\n'
    '        headers = {"content-type": "application/json"}\n'
    f'        domo.out("POST", URL + "/house/act", headers, body, "{ACCOUNT}")\n'
    '        return "ok"\n'
    '    path = "/house/states"\n'
    '    if what == "list_kind":\n'
    '        path += "?kind=" + given["kind"]\n'
    f'    answer = domo.out("GET", URL + path, None, None, "{ACCOUNT}")\n'
    "    if answer is None:\n"
    "        return []\n"
    '    return json.loads(answer["body"])\n'
)

# The tool of the new shape (piece B, Task 5), written by hand: a listing filtered where it is
# read, an act on several things that reads them back. ``{base}`` is the fake's house it speaks to.
NEW_CODE: Final = (
    "import json\n"
    "from urllib.parse import quote\n"
    "\n"
    "import domo\n"
    "\n"
    f'BASE = "{HOUSE_URL}" + "{{base}}"\n'
    f'ACCOUNT = "{ACCOUNT}"\n'
    "\n"
    "\n"
    "def _read(filters):\n"
    "    pairs = [(name, value) for name, value in filters if value]\n"
    '    path = BASE + "/states"\n'
    "    if pairs:\n"
    '        path += "?" + "&".join(n + "=" + quote(str(v), safe="") for n, v in pairs)\n'
    '    answer = domo.out("GET", path, None, None, ACCOUNT)\n'
    "    if answer is None:\n"
    "        return []\n"
    '    found = json.loads(answer["body"])\n'
    "    return found if isinstance(found, list) else []\n"
    "\n"
    "\n"
    "def _short(thing):\n"
    '    name = thing.get("name", "")\n'
    '    return {"id": thing.get("id"), "name": name, "state": thing.get("state")}\n'
    "\n"
    "\n"
    "def _plain(text):\n"
    '    return text.lower().replace("_", " ").replace(".", " ")\n'
    "\n"
    "\n"
    "def _said(thing):\n"
    '    keys = ("id", "name", "area", "room", "label")\n'
    '    return " ".join(str(thing.get(key) or "") for key in keys)\n'
    "\n"
    "\n"
    "def run(entry):\n"
    '    given = entry["arguments"]\n'
    '    what = given["do"]\n'
    "    domo.begin(what)\n"
    '    if what == "act":\n'
    '        ids = list(dict.fromkeys(given["ids"]))\n'
    '        body = json.dumps({"ids": ids, "state": given["state"]})\n'
    '        headers = {"content-type": "application/json"}\n'
    '        domo.out("POST", BASE + "/act", headers, body, ACCOUNT)\n'
    "        # What the house answers to an act is not trusted: each thing is read back.\n"
    '        after = [_short(thing) for thing in _read([("ids", ",".join(ids))])]\n'
    '        known = {thing["id"] for thing in after}\n'
    '        return {"after": after, "unknown": [name for name in ids if name not in known]}\n'
    '    wanted = [("kind", given.get("kind")), ("state", given.get("state"))]\n'
    '    wanted.append(("ids", ",".join(given.get("ids") or [])))\n'
    "    read = _read(wanted)\n"
    '    name_has = str(given.get("name_has") or "").lower()\n'
    "    things = read\n"
    "    if name_has:\n"
    '        things = [t for t in read if name_has in str(t.get("name") or "").lower()]\n'
    "    if not things and name_has:\n"
    "        # The words looked for in the ids, rooms and labels too.\n"
    "        words = _plain(name_has).split()\n"
    "        things = [t for t in read if all(w in _plain(_said(t)) for w in words)]\n"
    '    asked = {k: v for k, v in given.items() if k != "do" and v}\n'
    "    if things or not asked:\n"
    "        return [_short(thing) for thing in things]\n"
    "    # Nothing matched: never empty, the whole listing, said as such.\n"
    '    return {"nothing_matched": asked, "wider": [_short(t) for t in _read([])]}\n'
)
NEW_DESCRIPTION: Final = (
    "The house system. do: list (kind, state, name_has, ids) gives id, name, state, or "
    "nothing_matched and wider; act sets ids (1 to 50) to state, gives them as read after."
)
NEW_PARAMETERS: Final[dict[str, object]] = {
    "type": "object",
    "properties": {
        "do": {"type": "string", "enum": ["list", "act"]},
        "kind": {"type": "string", "minLength": 1, "maxLength": 40},
        "state": {"type": "string", "enum": ["on", "off"]},
        "name_has": {"type": "string", "minLength": 1, "maxLength": 60},
        "ids": {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": 80},
            "minItems": 1,
            "maxItems": 50,
        },
    },
    "required": ["do"],
    "additionalProperties": False,
}
# 200 characters at most (``made_tools.description``, on both products).
HOUSE_DESCRIPTION: Final = (
    "The house system. do: list_all lists every thing with its state; list_kind lists one kind "
    "(kind: switch, ...); act switches one thing on or off (id, state)."
)
# What the kind of action of the tool says (``action_kinds.description``), what the form of its
# token is for (the vault's request) and why the level was chosen (``model_choices.why``).
KIND_DESCRIPTION: Final = f"Launch {TOOL}."
TOKEN_PURPOSE: Final = "The token of the house system of the measure."
CHOICES_WHY: Final = "the measure"
HOUSE_PARAMETERS: Final[dict[str, object]] = {
    "type": "object",
    "properties": {
        "do": {"type": "string", "enum": ["list_all", "list_kind", "act"]},
        "kind": {"type": "string", "minLength": 1, "maxLength": 40},
        "id": {"type": "string", "minLength": 1, "maxLength": 80},
        "state": {"type": "string", "enum": ["on", "off"]},
    },
    "required": ["do"],
    "additionalProperties": False,
}
_ADDRESS: Final[dict[str, object]] = {"host": HOUSE_HOST, "port": HOUSE_PORT}
NEW_OPERATIONS: Final[dict[str, object]] = {
    "list": {
        "says": "Lists the things of the house with their name and state, filtered, or all of "
        "them when nothing matches.",
        "risks": [],
        "accounts": [ACCOUNT],
        "addresses": [_ADDRESS],
    },
    "act": {
        "says": "Switches things of the house on or off, then reads them back.",
        "risks": ["physical"],
        "harmless": True,
        "accounts": [ACCOUNT],
        "addresses": [_ADDRESS],
    },
}
HOUSE_OPERATIONS: Final[dict[str, object]] = {
    "list_all": {
        "says": "Lists every thing of the house and its state.",
        "risks": [],
        "accounts": [ACCOUNT],
        "addresses": [_ADDRESS],
    },
    "list_kind": {
        "says": "Lists the things of one kind and their state.",
        "risks": [],
        "accounts": [ACCOUNT],
        "addresses": [_ADDRESS],
    },
    "act": {
        "says": "Switches one thing of the house on or off.",
        "risks": ["physical"],
        "harmless": True,
        "accounts": [ACCOUNT],
        "addresses": [_ADDRESS],
    },
}

# Run in the core's container, with one JSON argument (``{"phase": ...}``); prints one JSON line.
IN_THE_CORE: Final = """
import asyncio, json, sys
from datetime import UTC, datetime
from sqlalchemy import select
from domo_common.gatekeeper_api import SecretRequestCreate, location_fields
from domo_core.accounts.models import Account, Person
from domo_core.accounts.passwords import hash_password
from domo_core.config import CoreSettings
from domo_core.db import create_engine, load_models, make_session_factory
from domo_core.gatekeeper_client import GatekeeperClient, load_core_token
from domo_core.gatekeeper_client import new_http_client as gatekeeper_http
from domo_core.llm.choices import Choices, TaskChoice, save_choices
from domo_core.madetools.models import ActionKind, MadeTool, MadeToolVersion
from domo_core.madetools.risks import kept_operations, read_operations
from domo_core.madetools.service import fingerprint
from domo_core.outward.service import PLACE, ask_account, bindings_of, open_address
from domo_core.proofs.service import agree

GIVEN = json.loads(sys.argv[1])


def now():
    return datetime.now(UTC)


async def main():
    load_models()
    settings = CoreSettings()
    factory = make_session_factory(create_engine(settings))
    http = gatekeeper_http()
    gatekeeper = GatekeeperClient(
        settings.gatekeeper_url, load_core_token(settings.core_token_file), http
    )
    try:
        if GIVEN["phase"] == "house":
            found = await house(factory, gatekeeper)
        elif GIVEN["phase"] == "choices":
            found = await choices_only(factory)
        else:
            found = await person(factory)
    finally:
        await http.aclose()
    print(json.dumps(found))


async def house(factory, gatekeeper):
    async with factory() as session:
        # The house has one person when it is seeded: the one who set it up.
        owner = (await session.scalars(select(Person).order_by(Person.created_at))).first()
        if owner is None:
            raise SystemExit("the house has no owner yet")
        place = PLACE.validate_python(
            {"kind": "header", "name": "authorization", "template": "Bearer {value}"}
        )
        asked = await ask_account(
            session,
            gatekeeper,
            name=GIVEN["account"],
            person_id=None,
            giver=owner,
            hosts=[(GIVEN["host"], GIVEN["port"])],
            place=place,
            by=str(owner.id),
            form=None,
        )
        view = await gatekeeper.create_secret_request(
            SecretRequestCreate(
                ref=asked.account.ref,
                purpose=GIVEN["purpose"],
                bindings=bindings_of(asked.account),
                fields=location_fields(place),
            )
        )
        operations = kept_operations(read_operations(GIVEN["operations"]))
        tool = MadeTool(
            name=GIVEN["tool"],
            description=GIVEN["description"],
            parameters=GIVEN["parameters"],
            operations=operations,
            settings=GIVEN["settings"],
        )
        session.add(tool)
        await session.flush()
        version = MadeToolVersion(
            tool_id=tool.id,
            fingerprint=fingerprint(GIVEN["code"]),
            code=GIVEN["code"],
            state="ready",
        )
        session.add(version)
        await session.flush()
        tool.current_version_id = version.id
        session.add(
            ActionKind(
                action_type="made." + GIVEN["tool"],
                physical=True,
                description=GIVEN["kind_description"],
            )
        )
        await open_address(
            session,
            tool_name=GIVEN["tool"],
            host=GIVEN["host"],
            port=GIVEN["port"],
            on_host=False,
            by=str(owner.id),
            now=now(),
        )
        await chosen(session, owner)
        await session.commit()
    if view.form_path is None:
        raise SystemExit("the vault gave no form for the token of the house system")
    return {"owner": str(owner.id), "form": view.form_path}


async def chosen(session, owner):
    # No word of his own when a page opens: a pass is the turn that answers the phrase,
    # and nothing else is asked of the model for its person.
    choices = Choices(
        tasks={"conversation": TaskChoice(level=GIVEN["level"])}, arrival="never"
    )
    await save_choices(
        session, "household", choices, by=owner.id, why=GIVEN["why"], now=now()
    )


async def choices_only(factory):
    async with factory() as session:
        owner = (await session.scalars(select(Person).order_by(Person.created_at))).first()
        if owner is None:
            raise SystemExit("the house has no owner yet")
        await chosen(session, owner)
        await session.commit()
    return {"owner": str(owner.id)}


async def person(factory):
    async with factory() as session:
        one = Person(display_name=GIVEN["name"], role=GIVEN["role"])
        session.add(one)
        await session.flush()
        session.add(
            Account(
                person_id=one.id,
                username=GIVEN["username"],
                password_hash=hash_password(GIVEN["password"]),
            )
        )
        await session.flush()
        await agree(session, one.id, "password", proposed_by="code", now=now())
        await session.commit()
    return {"person": str(one.id)}


asyncio.run(main())
"""


@dataclass(frozen=True)
class Done:
    """What a command gave: its exit code and what it wrote."""

    returncode: int
    stdout: str
    stderr: str


class Stack(Protocol):
    """The running product, as the seed needs it (``run.Stack``)."""

    @property
    def base_url(self) -> str: ...

    def exec(self, service: str, command: Sequence[str], *, timeout: float = 120.0) -> Done: ...

    def logs(self, service: str) -> str: ...


def setup_code(stack: Stack) -> str:
    """The one-time setup code the core logged when it started."""
    deadline = time.monotonic() + SETUP_CODE_WAIT_S
    while True:
        codes = SETUP_CODE_LINE.findall(stack.logs("core"))
        if codes:
            return str(codes[-1])
        if time.monotonic() > deadline:
            raise RuntimeError("the core's log has no setup code")
        time.sleep(0.5)


class Fillable(Protocol):
    """A field of a page, as ``type_the_key`` needs it."""

    def fill(self, value: str) -> object: ...


def type_the_key(field: Fillable, key: str) -> None:
    """Type ``key`` into ``field``. The browser's driver writes the value it types in the error
    of a ``fill`` that fails (its call log): that error never goes up. What is raised instead
    says only that the form could not be filled, and carries nothing of it."""
    failed = False
    try:
        field.fill(key)
    except Exception:
        failed = True
    if failed:
        # Raised outside the handler: the driver's error is not even kept as its context.
        raise RuntimeError("the vault's form could not be filled (the key was not typed)")


def first_setup(page: Page, stack: Stack, *, kind: str, key: str, password: str) -> None:
    """The owner's first set-up, through the page: the setup code, a name and ``password``, then
    a key of ``kind`` whose value ``key`` is typed into the vault's own form (the core's page
    never sees it), once the field can be typed in (waited for with a call that carries no
    value). Ends on the chat page."""
    page.goto(stack.base_url + "/")
    page.wait_for_url("**/setup/owner", timeout=PAGE_TIMEOUT_MS)
    page.fill("[name=code]", setup_code(stack))
    page.fill("[name=display_name]", OWNER_NAME)
    page.fill("[name=username]", OWNER_USERNAME)
    page.fill("[name=password]", password)
    page.click("form[action='/setup/owner'] button[type=submit]")
    page.wait_for_url("**/setup/model", timeout=PAGE_TIMEOUT_MS)
    page.select_option("[name=kind]", kind)
    page.click("form.model-form button[type=submit]")
    vault = page.frame_locator("iframe[src^='/vault/r/']")
    field = vault.locator("[name=value]")
    expect(field).to_be_editable(timeout=FORM_TIMEOUT_MS)
    type_the_key(field, key)
    vault.locator("button[type=submit]").click()
    landed(page, "**/chat")


def landed(page: Page, url: str, tries: int = 3) -> None:
    """``page`` waited for until it is at ``url``: a navigation the page replaces by another on
    the way (the vault's form, then the chat) is aborted, and waited past, ``tries`` times."""
    for _ in range(tries - 1):
        try:
            page.wait_for_url(url, timeout=PAGE_TIMEOUT_MS)
            return
        except PageError as error:
            if "ERR_ABORTED" not in str(error):
                raise
    page.wait_for_url(url, timeout=PAGE_TIMEOUT_MS)


def in_the_core(
    stack: Stack, given: Mapping[str, object], code: str = IN_THE_CORE
) -> dict[str, str]:
    """Run ``code`` (``IN_THE_CORE`` unless another is given) in the core's container with
    ``given``; what it printed last, as JSON."""
    done = stack.exec("core", ["python", "-c", code, json.dumps(given)], timeout=300.0)
    if done.returncode != 0:
        raise RuntimeError(f"the seed failed in the core: {done.stderr[-3000:]}")
    loaded = json.loads(done.stdout.strip().splitlines()[-1])
    if not isinstance(loaded, dict):
        raise RuntimeError("the seed gave no answer")
    return {str(key): str(value) for key, value in loaded.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


# The paths of the fake's two houses (``--house``).
HOUSES: Final = ("house", "relays")
# The tools a run measures: the two seeded shapes of 0.17.0, and the starter tool of 0.18.0.
HOME: Final = "home"
TOOLS: Final = ("new", "old", HOME)


def tool_code(tool: str, house: str) -> str:
    """The program of the seeded tool of shape ``tool`` for the fake's house ``house``: the old
    one is piece A's byte for byte on ``house``."""
    if house not in HOUSES or tool not in TOOLS or tool == HOME:
        raise ValueError(f"no tool {tool!r} for the house {house!r}")
    if tool == "new":
        return NEW_CODE.replace("{base}", "/" + house)
    return HOUSE_CODE.replace("/house/", f"/{house}/")


def house_given(*, level: str, tool: str = "new", house: str = "house") -> dict[str, Any]:
    """Everything ``IN_THE_CORE`` writes for the house, as it is given to it: with ``tool``
    ``old`` and ``house`` ``house``, the same on the product before piece A's measure and on the
    branch (the same house, the same tool). Each value is held against what the database checks
    by a test, since a run finds a row that does not fit only after its build."""
    new = tool == "new"
    return {
        "phase": "house",
        "tool": TOOL,
        "account": ACCOUNT,
        "host": HOUSE_HOST,
        "port": HOUSE_PORT,
        "level": level,
        "code": tool_code(tool, house),
        "description": NEW_DESCRIPTION if new else HOUSE_DESCRIPTION,
        "kind_description": KIND_DESCRIPTION,
        "purpose": TOKEN_PURPOSE,
        "why": CHOICES_WHY,
        "parameters": NEW_PARAMETERS if new else HOUSE_PARAMETERS,
        "operations": NEW_OPERATIONS if new else HOUSE_OPERATIONS,
        # Both bounds: the sandbox weighs what the program writes, the core its result.
        "settings": {"result_bytes": RESULT_BYTES, "output_bytes": RESULT_BYTES},
    }


def seed_house(
    stack: Stack, *, level: str, tool: str = "new", house: str = "house"
) -> dict[str, str]:
    """The house of the measure, written through the core's own services: the address, the
    account (its one-time form is ``form``), the ready tool and the level of the conversation."""
    return in_the_core(stack, house_given(level=level, tool=tool, house=house))


def home_given(*, level: str) -> dict[str, Any]:
    """What ``IN_THE_CORE`` writes for ``--tool home``: the level of the conversation and no
    arrival, nothing of the house."""
    return {"phase": "choices", "level": level, "why": CHOICES_WHY}


def seed_home(stack: Stack, *, level: str) -> dict[str, str]:
    """The seed of ``--tool home``: the level of the conversation alone (``home_given``)."""
    return in_the_core(stack, home_given(level=level))


def seed_for(stack: Stack, *, level: str, tool: str, house: str) -> dict[str, str]:
    """The seed of a run by its tool: nothing of the house for ``home`` (the owner connects it
    in his conversation), else the house, its account and the seeded tool (``seed_house``,
    whose answer holds the path of the token's ``form``)."""
    if tool == HOME:
        return seed_home(stack, level=level)
    return seed_house(stack, level=level, tool=tool, house=house)


def give_the_token(stack: Stack, form_path: str, token: str) -> None:
    """Type the token of the house system into its one-time form, through the edge, as its
    giver would: from a browser to the vault, never through the conversation."""
    answer = httpx.post(stack.base_url + form_path, data={"value": token}, verify=False, timeout=30)
    if answer.status_code != 200:
        raise RuntimeError(f"the vault's form answered {answer.status_code}")


def new_person(stack: Stack, index: int, password: str) -> tuple[str, str]:
    """A new person for the pass ``index`` (``PASS_ROLE``): their id, and the name they sign
    in with."""
    username = f"pass{index:03d}"
    found = in_the_core(
        stack,
        {
            "phase": "person",
            "name": f"Dana {index}",
            "username": username,
            "password": password,
            "role": PASS_ROLE,
        },
    )
    return found["person"], username
