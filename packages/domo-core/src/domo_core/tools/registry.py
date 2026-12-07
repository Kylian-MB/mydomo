"""The registry of the core's tools, and the tools a person is shown.

``TOOLS`` maps the name the model uses to the tool. The model is only shown the tools whose type
of action the person may do (``tools_for``): under the catalog, their role's rights and their own
(spec 5.9), whatever limit or rule comes with it. A call to any other name still reaches the
barrier (and is refused) or is reported as unknown: what the model is shown is a courtesy, the
barrier is the rule.

``InternalTool``, ``InvalidArguments`` and ``tools_for`` live in ``tools.context`` (the tools use
them: a chain of actions holds only the tools the person is shown) and are re-exported here.
"""

from collections.abc import Mapping
from types import MappingProxyType

from domo_core.tools.access_tools import (
    AccessGive,
    AccessLook,
    AccessWithdraw,
    LockLift,
    LockSet,
)
from domo_core.tools.agreements import AgreementDrop, AgreementKeep
from domo_core.tools.chain import ChainContinue, DoInOrder
from domo_core.tools.confirmation_tools import (
    ActOnMyOwn,
    AskBeforeActing,
    AskingAgreed,
    ConfirmationAmend,
    ConfirmationExpire,
    ConfirmationRemind,
    ConfirmationRequireExplicit,
    Emergency,
)
from domo_core.tools.context import InternalTool, InvalidArguments, tools_for
from domo_core.tools.delivery_tools import DeliveryLook
from domo_core.tools.devices import DeviceEntrust, DeviceList, DeviceRemove
from domo_core.tools.directive_tools import DirectiveLift, DirectiveSet, DirectivesLook
from domo_core.tools.families import ToolsOpen
from domo_core.tools.house_name import HouseName
from domo_core.tools.household_admin import (
    HouseholdCancelInvitation,
    HouseholdChangeRole,
    HouseholdInvite,
    HouseholdLeave,
    HouseholdRemove,
    HouseholdTransferOwnership,
    InvitationLinkAgain,
    InvitationLinkShow,
)
from domo_core.tools.household_read import HouseholdList
from domo_core.tools.household_return import HouseholdBringBack
from domo_core.tools.invitation_send import InvitationSend
from domo_core.tools.key_tools import KeyAdd, KeyLimit, KeyRemove, KeyShare
from domo_core.tools.keys_house import KeysHouse
from domo_core.tools.learning_tools import WentWrongAsked, WentWrongNote
from domo_core.tools.library import LibraryLook
from domo_core.tools.link_tools import LinkDrop, LinkNote
from domo_core.tools.made_tools import (
    MadeToolBack,
    MadeToolBuild,
    MadeToolChange,
    MadeToolCheck,
    MadeToolFind,
    MadeToolLaunchWhen,
    MadeToolLook,
    MadeToolRemove,
    MadeToolTakeStarter,
    ToolSet,
    ToolsSettings,
)
from domo_core.tools.memory_tools import MemoryChange, MemoryForget, MemoryKeep, MemorySearch
from domo_core.tools.merge_tools import RecordsMerge, RecordsSplit
from domo_core.tools.model_key import ModelRekey
from domo_core.tools.model_tools import (
    ModelsChoose,
    ModelsRefresh,
    ModelsSetLevel,
    ModelsStepUp,
    ThinkMore,
)
from domo_core.tools.nickname_tools import NicknameForget, NicknameKeep
from domo_core.tools.notes import (
    NoteKeep,
    NoteLeave,
    NoteListSent,
    NoteShow,
    NoteTold,
    NoteWithdraw,
)
from domo_core.tools.outward_tools import (
    AccountAsk,
    AccountRemove,
    AccountShare,
    AccountsLook,
    AddressClose,
    AddressesLook,
    AddressOpen,
)
from domo_core.tools.owner_rule_tools import OwnerRuleKeep, OwnerRuleRemove, OwnerRulesLook
from domo_core.tools.people_tools import (
    AccessMistake,
    ForgetMe,
    RecordComplete,
    RecordErase,
    RecordForget,
    RecordLook,
    RecordOpen,
)
from domo_core.tools.plan_tools import PlanCancel, PlanChange, PlanSet
from domo_core.tools.policy_tools import PolicyShow, PolicyUpdate
from domo_core.tools.profile import DomoName, ProfileRename
from domo_core.tools.program_run import ProgramRun
from domo_core.tools.promise_tools import (
    AccessPromiseTool,
    PromiseDrop,
    PromiseKeep,
    PromisesLook,
)
from domo_core.tools.rights_tools import RightsApply, RightsPropose
from domo_core.tools.role_tools import RoleChange, RoleCreate, RoleDelete, RolesLook
from domo_core.tools.shelf_tools import ShelfLook
from domo_core.tools.spending_tools import KeyAdmin, SpendingShow
from domo_core.tools.successors import (
    SuccessorsNoteDeath,
    SuccessorsSet,
    SuccessorsShow,
    SuccessorsUndoDeath,
)
from domo_core.tools.text_tools import (
    TextsFind,
    TextsForSomeone,
    TextsLanguage,
    TextsNote,
    TextsRestore,
    TextsRewrite,
    TextsRewriteLanguage,
    WritingChoose,
)
from domo_core.tools.trust_tools import TrustCorrect, TrustLook, TrustNote
from domo_core.tools.voice_tools import (
    SpeakerMannerNote,
    SpokenPhraseAgree,
    SpokenPhraseChange,
    SpokenPhraseRemove,
    VoiceStopListening,
    VoiceUnlearn,
)
from domo_core.tools.world_tools import WorldLook, WorldSet

__all__ = ["TOOLS", "InternalTool", "InvalidArguments", "tools_for"]

_TOOLS: tuple[InternalTool, ...] = (
    HouseholdList(),
    ProfileRename(),
    HouseholdLeave(),
    NoteLeave(),
    NoteListSent(),
    NoteWithdraw(),
    NoteKeep(),
    NoteTold(),
    NoteShow(),
    ConfirmationRemind(),
    ConfirmationExpire(),
    ConfirmationRequireExplicit(),
    ConfirmationAmend(),
    AskBeforeActing(),
    ActOnMyOwn(),
    Emergency(),
    AccessLook(),
    AccessGive,
    AccessWithdraw,
    LockSet,
    LockLift,
    AskingAgreed(),
    PolicyShow(),
    PolicyUpdate(),
    HouseName(),
    RightsPropose(),
    RightsApply(),
    HouseholdInvite(),
    HouseholdChangeRole(),
    HouseholdRemove(),
    HouseholdCancelInvitation(),
    InvitationLinkAgain(),
    InvitationLinkShow(),
    InvitationSend(),
    HouseholdBringBack(),
    RecordOpen(),
    RecordComplete(),
    RecordLook(),
    RecordErase(),
    RecordForget(),
    ForgetMe(),
    RecordsMerge(),
    RecordsSplit(),
    AccessMistake(),
    LinkNote(),
    LinkDrop(),
    RoleCreate(),
    RoleChange(),
    RoleDelete(),
    RolesLook(),
    AccessPromiseTool(),
    PromiseKeep(),
    PromiseDrop(),
    PromisesLook(),
    DirectiveSet(),
    DirectiveLift(),
    DirectivesLook(),
    OwnerRulesLook(),
    OwnerRuleKeep(),
    OwnerRuleRemove(),
    HouseholdTransferOwnership(),
    ModelRekey(),
    KeyAdd(),
    KeyRemove(),
    KeyShare(),
    KeyLimit(),
    KeyAdmin(),
    SpendingShow(),
    KeysHouse(),
    ModelsChoose(),
    ModelsStepUp(),
    ThinkMore(),
    ModelsSetLevel(),
    ModelsRefresh(),
    TextsFind(),
    TextsRewrite(),
    TextsRestore(),
    TextsLanguage(),
    TextsNote(),
    TextsForSomeone(),
    TextsRewriteLanguage(),
    WritingChoose(),
    SuccessorsShow(),
    SuccessorsSet(),
    SuccessorsNoteDeath(),
    SuccessorsUndoDeath(),
    DeviceEntrust(),
    DeviceList(),
    DeviceRemove(),
    MemoryKeep(),
    MemoryChange(),
    MemoryForget(),
    MemorySearch(),
    PlanSet(),
    PlanChange(),
    PlanCancel(),
    DomoName(),
    NicknameKeep(),
    NicknameForget(),
    DeliveryLook(),
    TrustNote(),
    TrustLook(),
    TrustCorrect(),
    WentWrongNote(),
    WentWrongAsked(),
    MadeToolBuild(),
    MadeToolChange(),
    MadeToolRemove(),
    MadeToolLook(),
    MadeToolFind(),
    MadeToolLaunchWhen(),
    ToolsSettings(),
    ToolSet(),
    MadeToolBack(),
    MadeToolCheck(),
    MadeToolTakeStarter(),
    ProgramRun(),
    # What a tool of his or a program gave back that was too big to read whole.
    ShelfLook(),
    # The families of tools a turn is not declared from its start, opened by need.
    ToolsOpen(),
    AgreementKeep(),
    AgreementDrop(),
    AddressOpen(),
    AddressClose(),
    AddressesLook(),
    AccountAsk(),
    AccountRemove(),
    AccountShare(),
    AccountsLook(),
    DoInOrder(),
    ChainContinue(),
    # The voice (spec 6.2, 6.5, 6.9): the spoken phrase, stopping the listening, "that was not me".
    SpokenPhraseAgree(),
    SpokenPhraseChange(),
    SpokenPhraseRemove(),
    VoiceStopListening(),
    VoiceUnlearn(),
    # The assistant's own reading of how someone speaks (Task 23): a weak clue of his, never shown.
    SpeakerMannerNote(),
    # The world of the house (step 2, spec 3.5): what he looks for in it and corrects.
    WorldLook(),
    WorldSet(),
    # The library (step 2, spec 3.1): one tool's sheet, read when he needs it.
    LibraryLook(),
)

TOOLS: Mapping[str, InternalTool] = MappingProxyType(
    {tool.definition.name: tool for tool in _TOOLS}
)
