"""Check the exact command and receipt path without requiring the Kafka extra."""

from uuid import uuid4

import pytest
from broker_proof import Packet, loopback, prove, receive
from omnibase_core.models.common.model_envelope import ModelEnvelope

from steel_onslaught.nodes.node_steel_team_admission_orchestrator.models import (
    model_steel_team_command as commands,
)


@pytest.mark.integration
def test_delivery_order_retries_and_receipt_loss():
    def echo(topic, key, wire):
        if wire is None:
            raise TimeoutError
        return wire

    assert prove(echo) == {"turns": 1, "receipts": 2, "duplicates": 2, "restarts": 1, "rejected": 1}


@pytest.mark.unit
def test_wrong_match_correlation_parent_or_message_type_is_rejected():
    root = ModelEnvelope(entity_id="game", correlation_id=uuid4())
    keys = {"blue": b"blue"}
    cmd = commands.ModelSteelTeamCommand(
        match_id="game",
        turn=1,
        command_id="blue-1",
        side="blue",
        observation_id="observation",
        labels={"blue-1": "Wait"},
    )
    request = Packet(envelope=root.create_child(), payload=cmd)
    wire = request.signed(keys["blue"])
    assert receive(wire, keys, root) == request
    for other in (
        root.create_child(),
        root.model_copy(update={"entity_id": "other"}),
        root.model_copy(update={"correlation_id": uuid4()}),
    ):
        with pytest.raises(ValueError, match="Unexpected message"):
            receive(wire, keys, other)
    with pytest.raises(ValueError, match="Unexpected message"):
        receive(wire, keys, root, parent=root)


@pytest.mark.live
def test_ephemeral_kafka_protocol():
    pytest.importorskip("confluent_kafka")
    with loopback() as transfer:
        assert prove(transfer)["turns"] == 1
