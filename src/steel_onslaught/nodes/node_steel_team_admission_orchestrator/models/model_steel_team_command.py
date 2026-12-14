"""An untrusted captain may select one menu label per active ally."""

from pydantic import ConfigDict

from steel_onslaught.immutable import FrozenMapping
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import Contract
from steel_onslaught.v2.squad_workflow.models import Key


class ModelSteelTeamCommand(Contract):
    model_config = ConfigDict(strict=True, revalidate_instances="always")

    match_id: Key
    turn: rules.RoundNumber
    side: rules.Team
    command_id: Key
    observation_id: Key
    labels: FrozenMapping[str]
    call_id: Key | None = None
