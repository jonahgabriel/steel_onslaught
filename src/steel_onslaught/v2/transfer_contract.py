"""Frozen configuration and preflight for held-out squad transfer experiments."""

from __future__ import annotations

import glob
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Final, Literal, Self

import yaml  # type: ignore[import-untyped]
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    model_validator,
)

from steel_onslaught.contracts.application import ModelSOChatTemplateKwargs
from steel_onslaught.immutable import FrozenMapping
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import STANDARD, SquadTuning

MAX_CONTEXT_BYTES: Final = 65_536
MAX_STRATEGY_BYTES: Final = 2048
MAX_MANIFEST_BYTES: Final = 65_536
MAX_ARMS: Final = 16
MAX_CORPORA: Final = 16
MAX_REPEATS: Final = 32

type Identifier = Annotated[
    str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
]
type ModelID = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/+:-]*$")
]
type EnvName = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Z_][A-Z0-9_]*$")]


def _array(value: object) -> object:
    if not isinstance(value, (list, tuple)):
        raise ValueError("Expected an ordered array.")
    return tuple(value)


class _Contract(BaseModel):
    model_config = ConfigDict(
        strict=True,
        frozen=True,
        extra="forbid",
        validate_default=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
    )


class Provider(_Contract):
    kind: Literal["scripted", "codex", "local"]
    model: ModelID | None = None
    endpoint_env: EnvName | None = None
    generation: ModelSOChatTemplateKwargs | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def _configured_kind(self) -> Self:
        if "generation" in self.model_fields_set and (
            self.kind != "local" or self.generation is None
        ):
            raise ValueError("Generation options require a local provider and a nonempty mapping.")
        if (self.kind != "scripted") != (self.model is not None):
            raise ValueError("A model ID is required for codex and local providers only.")
        if (self.kind == "local") != (self.endpoint_env is not None):
            raise ValueError(
                "An endpoint environment variable is required for local providers only."
            )
        return self


def _mixed() -> dict[str, rules.Loadout]:
    return {k: "brawler" if k.endswith("-1") else "sniper" for k in rules.TANK_IDS}


class Evaluation(_Contract):
    tuning: SquadTuning = Field(default=STANDARD, exclude_if=lambda x: x == STANDARD)
    id: Identifier
    ruleset: Literal["freight-exchange.squad.v1"] = "freight-exchange.squad.v1"
    map: Literal["freight-exchange"] = "freight-exchange"
    size: rules.GridSize = rules.SIZE
    round_limit: rules.RoundLimit = Field(
        default=rules.ROUND_LIMIT, exclude_if=lambda value: value == rules.ROUND_LIMIT
    )
    mirrored: StrictBool = False
    roster: FrozenMapping[rules.Loadout] = Field(default_factory=_mixed)
    guilds: FrozenMapping[rules.GuildOverlay] = Field(default_factory=dict)

    def initial_state(self) -> rules.State:
        return rules.initial_state(
            self.roster,
            self.mirrored,
            size=self.size,
            guilds=self.guilds,
            round_limit=self.round_limit,
            tuning=self.tuning,
        )

    @model_validator(mode="after")
    def _known_teams_and_tanks(self) -> Self:
        if set(self.roster) != set(rules.TANK_IDS):
            raise ValueError("The evaluation roster must name each of the four tanks.")
        if set(self.guilds) - set(rules.TEAMS):
            raise ValueError("Guilds must name red or blue.")
        return self


def _corpus_ref(value: object) -> object:
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValueError(
            "A corpus reference must be a nonempty relative file name of at most 512 characters."
        )
    if (
        value != value.strip()
        or Path(value).is_absolute()
        or PureWindowsPath(value).anchor
        or "://" in value
        or "\\" in value
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError("Corpus files must use relative paths.")
    return value


type CorpusRef = Annotated[str, BeforeValidator(_corpus_ref)]


class Arm(_Contract):
    id: Identifier
    corpora: Annotated[
        tuple[CorpusRef, ...], BeforeValidator(_array), Field(max_length=MAX_CORPORA)
    ] = ()
    context_bytes: Annotated[int, Field(ge=0, le=MAX_CONTEXT_BYTES)] = 0
    briefing: Literal["none", "questions"] = "none"
    strategy_prompt: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _context(self) -> Self:
        if "strategy_prompt" in self.model_fields_set and (
            self.strategy_prompt is None
            or not self.strategy_prompt.strip()
            or len(self.strategy_prompt.encode("utf-8")) > MAX_STRATEGY_BYTES
        ):
            raise ValueError(
                f"A strategy prompt must be nonblank and at most {MAX_STRATEGY_BYTES} UTF-8 bytes."
            )
        if len(self.corpora) != len(set(self.corpora)):
            raise ValueError("An arm cannot reference the same corpus twice.")
        if self.context_bytes and not self.corpora:
            raise ValueError("A nonzero context budget requires at least one corpus.")
        if self.context_bytes == 0 and self.briefing != "none":
            raise ValueError("A zero-byte arm cannot request a briefing.")
        return self


class Experiment(_Contract):
    version: Literal["squad-lab.v1"]
    id: Identifier
    evaluation: Evaluation
    receiver: Provider
    opponent: Provider
    seat_swaps: StrictBool = True
    repeats: Annotated[int, Field(ge=1, le=MAX_REPEATS)] = 1
    arms: Annotated[
        tuple[Arm, ...], BeforeValidator(_array), Field(min_length=1, max_length=MAX_ARMS)
    ]

    @model_validator(mode="after")
    def _unique_arms(self) -> Self:
        if len({a.id for a in self.arms}) != len(self.arms):
            raise ValueError("Arm IDs must be unique within an experiment.")
        if self.receiver.kind == "scripted" and any(a.strategy_prompt for a in self.arms):
            raise ValueError("A strategy prompt requires a model receiver.")
        return self


def manifest_hash(manifest: Experiment) -> str:
    """Stable resolved configuration identity, independent of paths to the host checkout."""
    data = json.dumps(
        manifest.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def corpus_paths(manifest_path: Path, arm: Arm) -> tuple[Path, ...]:
    """Return existing files in their declared order, resolving relative to this manifest."""
    paths = []
    for ref in arm.corpora:
        path = (manifest_path.parent / ref).resolve()
        if not path.is_file():
            raise ValueError(
                f"{manifest_path.name}: missing corpus file {ref!r} for arm {arm.id!r}."
            )
        if path in paths:
            raise ValueError(f"{manifest_path.name}: duplicate corpus file in arm {arm.id!r}.")
        paths.append(path)
    return tuple(paths)


def _check_keys(node: Any, checked: set[int], visiting: set[int]) -> None:
    if id(node) in visiting:
        raise ValueError("Recursive YAML aliases are unsupported.")
    if id(node) in checked:
        return
    visiting.add(id(node))
    if isinstance(node, yaml.MappingNode):
        keys = set()
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.tag != "tag:yaml.org,2002:str":
                raise ValueError("Manifest mapping keys must be strings.")
            if key.value in keys:
                raise ValueError(f"Duplicate YAML key at line {key.start_mark.line + 1}.")
            keys.add(key.value)
            _check_keys(value, checked, visiting)
    elif isinstance(node, yaml.SequenceNode):
        for child in node.value:
            _check_keys(child, checked, visiting)
    visiting.remove(id(node))
    checked.add(id(node))


def load_manifest(path: Path) -> Experiment:
    """Preflight the complete YAML document and corpus references before any dispatch."""
    if not path.is_file():
        raise ValueError(f"Manifest {path.name!r} is not a regular file.")
    with path.open("rb") as stream:
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError(f"{path.name}: manifest exceeds {MAX_MANIFEST_BYTES} bytes.")
    try:
        data = raw.decode("utf-8")
        # SafeLoader normally keeps the last duplicate. Inspect the same document tree
        # before construction so nested maps and shared YAML anchors obey the same rule.
        loader = yaml.SafeLoader(data)
        try:
            node = loader.get_single_node()
            if not isinstance(node, yaml.MappingNode):
                raise ValueError("Expected a single experiment mapping.")
            _check_keys(node, set(), set())
            manifest = Experiment.model_validate(loader.construct_document(node))
        finally:
            loader.dispose()
    except ValidationError as exc:
        # User configs may accidentally contain a credential. Show field paths/types and
        # messages without interpolating their supplied values or the entire document.
        issues = exc.errors(include_input=False, include_context=False, include_url=False)
        details = "; ".join(
            f"{'.'.join(map(str, item['loc'])) or 'manifest'}: {item['msg']}" for item in issues
        )
        raise ValueError(f"{path.name}: {details}") from None
    except (yaml.YAMLError, UnicodeError, RecursionError):
        raise ValueError(f"{path.name}: invalid UTF-8 YAML experiment document.") from None
    for arm in manifest.arms:
        corpus_paths(path, arm)
    return manifest


def load_manifests(inputs: Sequence[str | Path]) -> tuple[tuple[Path, Experiment], ...]:
    """Sort and validate a batch from files, directories or shell-style glob patterns."""
    paths: set[Path] = set()
    for spec in inputs:
        pattern = str(spec)
        if not pattern.strip():
            raise ValueError("Manifest paths may not be blank.")
        matches = (
            [Path(p) for p in glob.glob(pattern, recursive=True)]
            if glob.has_magic(pattern) and not Path(spec).exists()
            else [Path(spec)]
        )
        found: list[Path] = []
        for path in matches:
            if path.is_dir():
                found.extend(
                    p
                    for p in path.iterdir()
                    if p.is_file() and p.suffix.lower() in (".yaml", ".yml")
                )
            elif path.is_file():
                found.append(path)
        if not found:
            raise ValueError(f"No experiment manifests matched {pattern!r}.")
        paths.update(p.resolve() for p in found)
    if not paths:
        raise ValueError("Supply at least one experiment manifest.")
    result = []
    seen: set[str] = set()
    for path in sorted(paths):
        manifest = load_manifest(path)
        if manifest.id in seen:
            raise ValueError(f"Duplicate experiment ID {manifest.id!r} in manifest batch.")
        seen.add(manifest.id)
        result.append((path, manifest))
    return tuple(result)
