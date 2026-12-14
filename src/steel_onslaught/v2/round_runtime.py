"""Bind the synchronous 1v1 compute handler declared by the packaged ONEX contract."""

from importlib.resources import as_file, files

from omnibase_core.contracts.contract_loader import load_contract
from omnibase_core.resolution.resolver_handler import resolve_handler
from pydantic import TypeAdapter

from steel_onslaught.v2 import rules


def bind_round_compute() -> rules.RelayRoundCompute:
    """Resolve once at startup. Each call to handle uses only its frozen round request."""
    with as_file(files(rules.__package__).joinpath("contract.yaml")) as path:
        contract = load_contract(path)
    spec = TypeAdapter(dict[str, str]).validate_python(contract["handler"])
    if spec["input_model"] != f"{rules.RoundRequest.__module__}.{rules.RoundRequest.__name__}":
        raise ValueError("The 1v1 round handler requires a RoundRequest input contract")
    constructor = resolve_handler(f"{spec['module']}:{spec['class']}")
    if not isinstance(constructor, type) or not issubclass(constructor, rules.RelayRoundCompute):
        raise TypeError("The 1v1 round contract must declare a RelayRoundCompute handler")
    return constructor()
