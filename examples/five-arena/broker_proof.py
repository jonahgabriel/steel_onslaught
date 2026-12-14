"""Compare private captain delivery with direct admission on an isolated Kafka test broker.

Run `uv run --locked --extra live python examples/five-arena/broker_proof.py`.
The default broker is librdkafka's in-process protocol emulator. Pass --kafka-home
with a local distribution to start a disposable KRaft broker. This checks real client
round trips and application-level seat checks, not broker ACLs, replication,
consumer-group recovery or production delivery guarantees. No provider calls.
"""

import argparse
import hmac
import json
from contextlib import ExitStack, contextmanager
from pathlib import Path
from secrets import token_bytes
from socket import socket
from tempfile import TemporaryDirectory
from uuid import uuid4

import draft
import human
from omnibase_core.models.common.model_envelope import ModelEnvelope
from session import FiveSession

from steel_onslaught.nodes.node_steel_team_admission_orchestrator.models import (
    model_steel_team_command as commands,
)
from steel_onslaught.nodes.node_steel_team_admission_orchestrator.models import (
    model_steel_team_receipt as receipts,
)
from steel_onslaught.v2.squad_tuning import Contract

COMMANDS = "onex.cmd.steel-onslaught.team-lock.v1"
RECEIPTS = "onex.evt.steel-onslaught.team-locked.v1"


class Packet(Contract):
    envelope: ModelEnvelope
    payload: commands.ModelSteelTeamCommand | receipts.ModelSteelTeamReceipt

    def signed(self, key):
        body = self.model_dump_json().encode()
        return hmac.digest(key, body, "sha256") + body


def receive(wire, keys, root, *, parent=None):
    packet = Packet.model_validate_json(wire[32:])
    body, envelope = packet.payload, packet.envelope
    if not hmac.compare_digest(wire[:32], hmac.digest(keys[body.side], wire[32:], "sha256")):
        raise ValueError("Wrong captain signature")
    if (
        envelope.entity_id != root.entity_id
        or body.match_id != root.entity_id
        or envelope.correlation_id != root.correlation_id
        or envelope.causation_id != (parent or root).message_id
        or isinstance(body, receipts.ModelSteelTeamReceipt) != (parent is not None)
    ):
        raise ValueError("Unexpected message in captain exchange")
    return packet


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


@contextmanager
def loopback(kafka_home=None):
    """Run only on a new ephemeral cluster. Never load a configured broker address."""
    from confluent_kafka import Producer

    if kafka_home:
        from isolated_kafka import isolated_broker

        with (
            isolated_broker(kafka_home, (COMMANDS, RECEIPTS)) as endpoint,
            _transport(endpoint) as transfer,
        ):
            yield transfer
        return

    # Some librdkafka versions abort the process if socket creation is blocked.
    with socket() as probe:
        probe.bind(("127.0.0.1", 0))
    broker = Producer({"test.mock.num.brokers": 1, "log_level": 0})
    (node,) = broker.list_topics(timeout=5).brokers.values()
    require(node.host == "127.0.0.1", "Expected a local test broker")
    with _transport(f"{node.host}:{node.port}") as transfer:
        yield transfer


@contextmanager
def _transport(endpoint):
    from confluent_kafka import OFFSET_BEGINNING, Consumer, Producer, TopicPartition

    local = {"bootstrap.servers": endpoint, "log_level": 0}
    writer = Producer({**local, "linger.ms": 0})
    reader = Consumer(
        {
            **local,
            "group.id": "isolated-proof",
            "enable.auto.commit": False,
            "fetch.wait.max.ms": 20,
        }
    )
    try:
        reader.assign([TopicPartition(name, 0, OFFSET_BEGINNING) for name in (COMMANDS, RECEIPTS)])

        def transfer(topic, key, wire):
            if wire is None:
                require(reader.poll(0.1) is None, "Unexpected receipt after simulated loss")
                raise TimeoutError
            writer.produce(topic, key=key, value=wire, partition=0)
            require(not writer.flush(5), "Timed out publishing captain message")
            msg = reader.poll(5)
            require(
                msg is not None and not msg.error(), f"Kafka delivery failed: {msg and msg.error()}"
            )
            require(msg.topic() == topic and msg.key() == key.encode(), "Wrong routing key")
            return msg.value()

        yield transfer
    finally:
        reader.close()


def prove(transfer):
    draw = draft.spec(283463311, True)
    kits = {"red": "Plating", "blue": "Capacitor"}
    key = draw["id"]
    root = ModelEnvelope(entity_id=key, correlation_id=uuid4())
    # Ephemeral per-seat keys live in this trusted harness, never in the messages.
    captains = {side: token_bytes(32) for side in draft.SIDES}
    replies = {side: token_bytes(32) for side in draft.SIDES}
    with TemporaryDirectory() as directory, ExitStack() as stack:
        path = Path(directory) / "proof.sqlite3"
        direct = FiveSession.create(draw, kits, match_id=key)
        stack.callback(direct.close)
        target = FiveSession.create(draw, kits, match_id=key, path=path)
        stack.callback(lambda: target.close())
        _, views, menus = direct.prepared
        outgoing, expected = {}, {}
        for side in draft.SIDES:
            labels = human.scripted(direct.state, draw, side, views[side], menus[side])
            cmd = commands.ModelSteelTeamCommand(
                match_id=key,
                turn=1,
                command_id=f"{side}-1",
                side=side,
                observation_id=direct.observation_id,
                labels=labels,
            )
            outgoing[side] = Packet(envelope=root.create_child(), payload=cmd)
            expected[side] = direct.submit(side, labels, turn=1, command_id=cmd.command_id)

        forged = transfer(COMMANDS, key, outgoing["blue"].signed(captains["red"]))
        try:
            receive(forged, captains, root)
        except ValueError as error:
            require(str(error) == "Wrong captain signature", "Unexpected authorization error")
        else:
            raise RuntimeError("A seat submitted its opponent's command")

        def deliver(side, *, lose_reply=False):
            wire = transfer(COMMANDS, key, outgoing[side].signed(captains[side]))
            request = receive(wire, captains, root)
            order = request.payload
            receipt = target.submit(
                order.side,
                dict(order.labels),
                turn=order.turn,
                command_id=order.command_id,
                observation_id=order.observation_id,
            )
            result = Packet(envelope=request.envelope.create_child(), payload=receipt)
            raw = transfer(RECEIPTS, key, None if lose_reply else result.signed(replies[side]))
            reply = receive(raw, replies, root, parent=outgoing[side].envelope)
            require(reply.payload == expected[side], "A retry changed the private receipt")

        deliver("blue")
        deliver("blue")
        require(not target.rounds and set(target.locked) == {"blue"}, "Duplicate advanced play")
        try:
            deliver("red", lose_reply=True)
        except TimeoutError:
            require(len(target.rounds) == 1, "Timeout happened before the turn committed")
            target.close()
            target = FiveSession.resume(key, path=path)
        else:
            raise RuntimeError("Expected a receipt timeout")
        deliver("red")
        require(len(target.rounds) == 1 and target.rounds == direct.rounds, "Turn mismatch")
        require(target.prepared == direct.prepared, "Next team observations differ")
        require(target.journal() == direct.journal(), "Committed squad journals differ")
        return {"turns": 1, "receipts": 2, "duplicates": 2, "restarts": 1, "rejected": 1}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kafka-home", type=Path, help="Trusted local Apache Kafka distribution")
    with loopback(parser.parse_args().kafka_home) as transfer:
        print(json.dumps(prove(transfer)))
