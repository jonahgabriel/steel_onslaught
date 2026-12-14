"""Resolve packaged local nodes and check the exact ports before accepting orders."""

from collections.abc import Callable
from importlib.resources import as_file, files
from typing import Any

from omnibase_core.contracts.contract_loader import load_contract
from omnibase_core.resolution.resolver_handler import resolve_handler
from omnibase_core.validation.validator_contracts import load_and_validate_yaml_model


def bind[T](
    handler: type[T],
    request: type[Any],
    output: type[Any],
    kind: str,
    *,
    factory: Callable[[], T] | None = None,
) -> T:
    package = handler.__module__.split(".handlers.")[0]
    with as_file(files(package).joinpath("contract.yaml")) as path:
        load_and_validate_yaml_model(path.read_text(encoding="utf-8"))
        contract = load_contract(path)
    target = f"{handler.__module__}:{handler.__name__}"
    input_name = f"{request.__module__}.{request.__name__}"
    route = contract.get("handler_routing")
    if (
        contract.get("name") != package.rsplit(".", 1)[-1]
        or contract.get("node_type") != kind
        or contract.get("input_model") != input_name
        or contract.get("output_model") != f"{output.__module__}.{output.__name__}"
        or contract.get("handler")
        != {"module": handler.__module__, "class": handler.__name__, "input_model": input_name}
        or not isinstance(route, dict)
        or route.get("default_handler") != target
    ):
        raise ValueError(f"Invalid Steel binding for {target}")
    resolved: object = resolve_handler(route["default_handler"])
    if resolved is not handler:
        raise ValueError(f"Unexpected handler for {target}")
    instance = factory() if factory else handler()
    if type(instance) is not handler:
        raise ValueError(f"Invalid factory for {target}")
    return instance
