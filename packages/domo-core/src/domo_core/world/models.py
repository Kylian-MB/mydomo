"""The tables of the world (spec 3.5): places, things, the kinds of things and presence.

A source (a system of the house, through a tool) is not the truth: it tells what it sees, and Domo
or a person corrects it. A field somebody corrected is named in ``pinned`` and a later sync never
writes it again. A thing or a place a source stops listing is not deleted: it gets ``gone_at``. A
tool's own things are the rows with its ``tool_id``; a place of no tool (``tool_id`` null) is one
somebody named."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    REAL,
    CheckConstraint,
    ForeignKey,
    Index,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from domo_core.db import Base

# What a thing's state may weigh once written as JSON: a state is a short fact, not a record.
STATE_MAX_BYTES = 1024


class Place(Base):
    """A place: a room, a floor, the garden. ``name`` is what it is called; ``names`` the other
    names people gave it ("salon" for "Living room"). ``parent_id`` is the place that holds it.
    ``tool_id`` and ``source_id`` say where it comes from (both null for a place somebody
    named)."""

    __tablename__ = "places"
    __table_args__ = (
        CheckConstraint("jsonb_typeof(names) = 'array'", name="names_is_an_array"),
        CheckConstraint("jsonb_typeof(pinned) = 'array'", name="pinned_is_an_array"),
        Index(
            "uq_places_tool_id_source_id",
            "tool_id",
            "source_id",
            unique=True,
            postgresql_where=text("source_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    name: Mapped[str]
    names: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("places.id", ondelete="SET NULL")
    )
    tool_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("made_tools.id"))
    source_id: Mapped[str | None]
    # Whose room it is (null: a common room); a person or the assistant says it, never a tool.
    owner_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="SET NULL")
    )
    pinned: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # The last sync that listed it (a sync that does not list it again gives it ``gone_at``).
    seen_at: Mapped[datetime | None]
    gone_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
    changed_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())


class Thing(Base):
    """A thing of the house: a light, a plug, a door, a sensor. ``tool_id`` and ``source_id`` are
    the tool and the identifier that command it; ``source_name`` is the label the source gives
    it, ``name`` the one Domo or a person gave (null: none), ``names`` the others.
    ``owner_person_id`` null means the house's. ``can`` is what may be done to it; ``state``
    its last known state (``{"state": "on", ...}``, 1 KB at most) and ``state_at`` when the
    source said so."""

    __tablename__ = "things"
    __table_args__ = (
        CheckConstraint("jsonb_typeof(names) = 'array'", name="names_is_an_array"),
        CheckConstraint("jsonb_typeof(can) = 'array'", name="can_is_an_array"),
        CheckConstraint("harms_or_opens IN ('no', 'harms', 'opens')", name="harms_or_opens_values"),
        CheckConstraint("jsonb_typeof(pinned) = 'array'", name="pinned_is_an_array"),
        CheckConstraint(
            f"state IS NULL OR char_length(state::text) <= {STATE_MAX_BYTES}",
            name="state_length",
        ),
        Index("uq_things_tool_id_source_id", "tool_id", "source_id", unique=True),
        Index("ix_things_place_id", "place_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    tool_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("made_tools.id"))
    source_id: Mapped[str]
    name: Mapped[str | None]
    source_name: Mapped[str | None]
    names: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    place_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("places.id", ondelete="SET NULL"))
    kind: Mapped[str]
    owner_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="SET NULL")
    )
    can: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    state_at: Mapped[datetime | None]
    # The thing's own marks, over its kind's (``access.marks``): commanded by hand, and whether it
    # can harm or open the house. Null: the kind's. A person or the assistant sets them.
    by_hand: Mapped[bool | None]
    harms_or_opens: Mapped[str | None]
    # A few words of why it can harm or open ("holds the knives"), kept with the mark for the
    # judge, who reads them as data (``access.marks.WHY_MOST`` characters at most).
    danger_why: Mapped[str | None]
    pinned: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    seen_at: Mapped[datetime | None]
    gone_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
    changed_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())


class WorldKind(Base):
    """The names people give a kind of thing ("lumière" for ``light``): what makes a search for
    "the lights" find them whatever the source calls the kind. ``harms_or_opens``: the mark the
    household gave the whole kind (the assistant or a person: "every slicer can harm"), over the
    code's and under a thing's own (``access.marks``), with a few words of why."""

    __tablename__ = "world_kinds"
    __table_args__ = (
        CheckConstraint("jsonb_typeof(names) = 'array'", name="names_is_an_array"),
        CheckConstraint("harms_or_opens IN ('no', 'harms', 'opens')", name="harms_or_opens_values"),
    )

    kind: Mapped[str] = mapped_column(Text(), primary_key=True)
    names: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    harms_or_opens: Mapped[str | None]
    danger_why: Mapped[str | None]
    changed_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())


class Presence(Base):
    """Someone seen in a place: ``person_id`` (null: someone, nobody known), where, after what
    (``source``: ``house_system`` the house system, ``microphone``, ``told`` what a person
    said), how sure it is (``sure``, 0 to 1), since when and until when (null: still there).
    ``detail`` is what it comes from (a thing's id, for instance)."""

    __tablename__ = "presence"
    __table_args__ = (
        CheckConstraint("source IN ('house_system', 'microphone', 'told')", name="source_values"),
        CheckConstraint("sure BETWEEN 0 AND 1", name="sure_range"),
        Index(
            "ix_presence_place_id_open",
            "place_id",
            postgresql_where=text("until IS NULL"),
        ),
        Index("ix_presence_person_id", "person_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE")
    )
    place_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("places.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(Text())
    detail: Mapped[str | None]
    sure: Mapped[float] = mapped_column(REAL)
    since: Mapped[datetime]
    until: Mapped[datetime | None]


class MicrophoneGiven(Base):
    """A browser's microphone the core gave (``channels.voice.microphone``): the device's part of
    its id, the hash of the secret it gave. A secret the core never gave opens no socket, so a
    page cannot mint microphones of its own (review C2)."""

    __tablename__ = "microphones_given"

    device: Mapped[str] = mapped_column(Text(), primary_key=True)
    given_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())


class MicrophonePlace(Base):
    """The place of a microphone (a page's own id for the one it listens with, ``channels.voice``):
    what Domo learned ("this microphone is in the living room", ``world_set``). A voice heard there
    is in that place (``Moment.place``, presence ``microphone``)."""

    __tablename__ = "microphone_places"

    microphone: Mapped[str] = mapped_column(Text(), primary_key=True)
    place_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("places.id", ondelete="CASCADE"))
    set_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
