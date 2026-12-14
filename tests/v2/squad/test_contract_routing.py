"""Check contract declarations alongside the real in-memory squad chain tests."""

from importlib.resources import files

import pytest
import yaml  # type: ignore[import-untyped]
from omnibase_core.resolution.resolver_handler import resolve_handler
from omnibase_core.validation.validator_contracts import load_and_validate_yaml_model
from omnibase_core.validation.validator_topic_suffix import validate_topic_suffix


@pytest.mark.unit
def test_squad_contract_routes_resolve() -> None:
    source = files("steel_onslaught.v2.squad_workflow").joinpath("contract.yaml").read_text()
    load_and_validate_yaml_model(source)
    # The generic schema ignores routing details. Check the declarations used by RuntimeLocal.
    contract = yaml.safe_load(source)
    bus = contract["event_bus"]
    subscriptions = bus["subscribe_topics"]
    publications = bus["publish_topics"]
    assert subscriptions and contract["terminal_event"] in publications
    for topic in [*subscriptions, *publications]:
        check = validate_topic_suffix(topic)
        assert check.is_valid, (topic, check.error)

    routing = contract["handler_routing"]
    routes = routing["handlers"]
    assert {route["subscribe_topic"] for route in routes} == set(subscriptions)
    targets = set()
    for route in routes:
        spec = route["handler"]
        target = f"{spec['module']}:{spec['name']}"
        assert callable(getattr(resolve_handler(target), "handle", None)), target
        targets.add(target)
    assert routing["default_handler"] in targets
