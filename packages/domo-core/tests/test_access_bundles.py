"""The starting bundles: the migration writes what ``access.bundles`` says, and they open nothing
the judge weighed in 0.18.0 (design of step 3, part 3.5; ledger R12)."""

import importlib

from domo_core.access.bundles import STARTING_GRANTS
from domo_core.access.grants import NEVER_IN_A_ROLE
from domo_core.actions.catalog import needs_the_judge


def test_the_migration_writes_the_bundles_of_the_code():
    migration = importlib.import_module("domo_core.migrations.versions.0088_starting_bundles")
    assert dict(STARTING_GRANTS) == migration.STARTING_GRANTS


def test_no_bundle_opens_what_the_judge_weighs_or_the_base():
    for types in STARTING_GRANTS.values():
        assert not any(needs_the_judge(kind) for kind in types)
        assert not set(types) & NEVER_IN_A_ROLE


def test_a_child_and_a_guest_do_not_correct_the_world_alone():
    assert "world.set" in STARTING_GRANTS["adult"]
    assert "world.set" not in STARTING_GRANTS["child"]
    assert "world.set" not in STARTING_GRANTS["guest"]
