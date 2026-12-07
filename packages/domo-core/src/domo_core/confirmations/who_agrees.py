"""Who may say yes for a child: the single spot for this rule.

A child's request on a type that waits for an adult's agreement
(``catalog.ADULT_AGREES_FOR_A_CHILD``), and any request a right sends to an adult, is answered by
someone who may agree for the one who asked. The confirmations' check of who may answer such a
request (``store.approves``, ``store.awaiting_approval``), the yes of a launch
(``madetools.offered``) and the case of the yes-judge, which marks the lines said by such a person
(``case.gather``), all ask this module, so that they never disagree. Whether that person is still
in the household and can answer is checked by each caller, as for every approver.

It is a fact about the person, never the name of a role: the assistant makes roles, so no check
reads one. The right to agree for a child is the type ``catalog.CHILD_AGREE``, read like any right;
the built-in base of the person's role is read here, and in ``accounts.actors``, only.

A request about the whole house (the assistant's own, ``Confirmation.by_domo``) that waits for an
adult's yes is no child's: any adult of the house gives it, whatever was said of the children
(``agrees_for_the_house``), unless the owner wrote that they set nothing for the house (a deny on
``catalog.HOUSE_SET``); and the yes of someone he wrote may set things for the house (an allow
on it) counts, a guest's too. The assistant is told who gave it and weighs it himself.
"""

from uuid import UUID

from domo_core.access.actor import Actor
from domo_core.actions.catalog import CHILD_AGREE, HOUSE_SET, PolicyTables
from domo_core.policy.rights import RightsTable


def agrees_for_children(actor: Actor, *, rights: RightsTable, policy: PolicyTables) -> bool:
    """Whether ``actor`` may agree for a child at all, under the ``rights`` in force and the
    catalog ``policy``: what a list of the requests that wait for an adult's yes reads before any
    child is known (``store.awaiting_approval``). In order:

    1. never the assistant, nor a child-marked person, whatever their role or their rights (nor
       an actor the code is not sure of, ``Actor.trusted``, a guard only: every caller passes the
       record of who says yes, ``accounts.actors.actor_of``, sure; a doubt on who speaks is
       weighed before it, by the barrier and the judge, rule 6 of ``policy.barrier``);
    2. always the owner;
    3. the owner's own right for that person on ``CHILD_AGREE``, when there is one;
    4. else the access the role the assistant made for them gives or denies on it;
    5. else a person not child-marked whose role's base is an adult, whatever the role is called,
       whether they live here or only pass by: whether one passing by is the adult looking after
       the child then is the judge's to weigh, who is told where they stand (the owner's answer of
       2026-11-27, "Domo juge")."""
    if actor.subject == "domo" or not actor.trusted or actor.child:
        return False
    if actor.role == "owner":
        return True
    if CHILD_AGREE not in policy.known:
        return False
    said = rights.said_for(actor, CHILD_AGREE)
    if said is not None:
        return said == "allow"
    return actor.role == "adult"


def may_agree_for_a_child(
    actor: Actor, child_id: UUID, *, rights: RightsTable, policy: PolicyTables
) -> bool:
    """Whether ``actor`` may give an adult's agreement to a request of ``child_id``: never the
    one who asked, then the rule of ``agrees_for_children``. The single spot for this rule: the
    check of who may answer (``store.approves``) and the mark of the judge's case
    (``case.gather``) both call it."""
    return actor.person_id != child_id and agrees_for_children(actor, rights=rights, policy=policy)


def agrees_for_the_house(actor: Actor, *, rights: RightsTable, policy: PolicyTables) -> bool:
    """Whether ``actor`` gives an adult's yes to a request about the whole house: never the
    assistant nor a child-marked person (nor an actor the code is not sure of, a guard only, as
    in ``agrees_for_children``: who speaks is weighed by the barrier and the judge); always the
    owner; else the owner's explicit rule for them on setting things for the house
    (``HOUSE_SET``, their own right, else their role's, read in the engine's order,
    ``RightsTable.written_on_purpose``): his rule comes first both ways, a deny keeps their yes
    out, an allow makes it count, even for a guest or someone passing by; else a person whose
    role's base is an adult, whether they live here or only pass by, and whatever was said of
    agreeing for a child (``CHILD_AGREE`` is about the children, not the house). Any yes that is
    not the owner's is still weighed before it runs (``weighing``)."""
    if actor.subject == "domo" or not actor.trusted or actor.child:
        return False
    if actor.role == "owner":
        return True
    if HOUSE_SET in policy.known:
        written = rights.written_on_purpose(actor, HOUSE_SET)
        if written is not None:
            return written == "allow"
    return actor.role == "adult"
