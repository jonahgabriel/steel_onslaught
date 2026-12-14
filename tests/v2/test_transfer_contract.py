"""Portable experiment configuration, frozen inputs and batch preflight."""

from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from pydantic import ValidationError

from steel_onslaught.v2 import transfer_contract as lab

pytestmark = pytest.mark.unit


def config() -> dict[str, Any]:
    return {
        "version": "squad-lab.v1",
        "id": "relay-transfer",
        "evaluation": {"id": "east-heldout", "size": 40},
        "receiver": {"kind": "codex", "model": "gpt-6-luna"},
        "opponent": {"kind": "scripted"},
        "arms": [{"id": "control", "context_bytes": 0}],
    }


def write(path: Path, data: dict[str, Any]) -> Path:
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_portable_snapshot_hash_and_per_team_values(tmp_path: Path) -> None:
    manifests = tmp_path / "experiments"
    manifests.mkdir()
    corpus = tmp_path / "source.json"
    corpus.write_text("{}", encoding="utf-8")
    data = config()
    data["evaluation"]["guilds"] = {
        "red": {"version": "squad-guild.v1", "guild": "courier", "tier": 2}
    }
    data["arms"].append(
        {
            "id": "prior",
            "corpora": ["../source.json"],
            "context_bytes": 4096,
            "briefing": "questions",
        }
    )
    spec = write(manifests / "experiment.yaml", data)
    exp = lab.load_manifest(spec)
    assert exp.evaluation.guilds["red"].tier == 2
    assert exp.evaluation.roster["blue-2"] == "sniper"
    assert exp.evaluation.ruleset == "freight-exchange.squad.v1"
    assert exp.seat_swaps and exp.repeats == 1
    assert exp.arms[1].briefing == "questions"
    assert lab.corpus_paths(spec, exp.arms[1]) == (corpus,)
    wire = exp.model_dump(mode="json")
    assert str(tmp_path) not in exp.model_dump_json()
    assert lab.manifest_hash(exp) == lab.manifest_hash(
        lab.Experiment.model_validate_json(exp.model_dump_json())
    )
    reordered = lab.Experiment.model_validate(dict(reversed(list(wire.items()))))
    assert lab.manifest_hash(reordered) == lab.manifest_hash(exp)
    wire["evaluation"]["guilds"]["red"]["tier"] = 1
    assert lab.manifest_hash(exp) != lab.manifest_hash(lab.Experiment.model_validate(wire))
    assert exp.evaluation.guilds["red"].tier == 2


def test_directory_glob_and_duplicate_experiment_preflight(tmp_path: Path) -> None:
    first = write(tmp_path / "b.yml", config())
    second = write(tmp_path / "a.yaml", {**config(), "id": "another"})
    (tmp_path / "ignored.txt").write_text("other", encoding="utf-8")
    expected = (second, first)
    assert tuple(p for p, _ in lab.load_manifests([tmp_path])) == expected
    assert tuple(p for p, _ in lab.load_manifests([str(tmp_path / "*.y*ml"), first])) == expected
    write(tmp_path / "copy.yaml", config())
    with pytest.raises(ValueError, match="Duplicate experiment ID"):
        lab.load_manifests([tmp_path])
    for unmatched in ([], [tmp_path / "no-such-dir"], [tmp_path / "*.missing"]):
        with pytest.raises(ValueError):
            lab.load_manifests(unmatched)


def test_nested_yaml_duplicates_unknown_fields_and_secret_values(tmp_path: Path) -> None:
    path = write(tmp_path / "dup.yaml", config())
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("  kind: codex", "  kind: local\n  kind: codex"), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate YAML key"):
        lab.load_manifest(path)
    for suffix in (
        "token: sentinel-private-value\n",
        "---\nsecret: sentinel-private-value\n",
        "bad: [sentinel-private-value,\n",
    ):
        path.write_text(text + suffix, encoding="utf-8")
        with pytest.raises(ValueError) as caught:
            lab.load_manifest(path)
        assert "sentinel-private-value" not in str(caught.value)
    path.write_text("swapped: &loop [*loop]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Recursive YAML aliases"):
        lab.load_manifest(path)
    path.write_bytes(b"x" * (lab.MAX_MANIFEST_BYTES + 1))
    with pytest.raises(ValueError, match="exceeds"):
        lab.load_manifest(path)


@pytest.mark.parametrize(
    "data",
    [
        {"kind": "scripted", "model": "model"},
        {"kind": "codex"},
        {"kind": "other"},
        {"kind": "codex", "model": "gpt-6-luna", "endpoint_env": "ONEX_URL"},
        {"kind": "local", "model": "llm"},
        {"kind": "local", "model": "llm", "endpoint_env": "http://host:1234"},
        {"kind": "local", "model": "llm", "endpoint_env": "example-url"},
        {"kind": "codex", "model": "unused\nsecret"},
    ],
)
def test_provider_boundaries(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        lab.Provider.model_validate(data)
    provider = lab.Provider(kind="local", model="qwen/demo:4b", endpoint_env="GAME_LLM_URL")
    assert provider.endpoint_env == "GAME_LLM_URL"


def test_optional_local_thinking_preserves_existing_manifest_identity(tmp_path: Path) -> None:
    data = config()
    provider = {"kind": "local", "model": "qwen/demo:4b", "endpoint_env": "GAME_LLM_URL"}
    data["receiver"] = provider
    manifest = write(tmp_path / "local.yaml", data)
    default = lab.load_manifest(manifest)
    # The fully resolved canonical JSON at 691591a, before local generation settings.
    baseline = "6cdee691da7a16e3eb84658c19fae6803339d3b92d875ed8fe061cb78780c0d6"
    assert lab.manifest_hash(default) == baseline
    assert "generation" not in default.model_dump(mode="json")["receiver"]
    assert "generation" not in default.model_dump(mode="json")["opponent"]
    identities = {baseline}
    for enabled in (False, True):
        data["receiver"] = {**provider, "generation": {"enable_thinking": enabled}}
        configured = lab.load_manifest(write(manifest, data))
        assert configured.receiver.generation is not None
        assert configured.receiver.generation.enable_thinking is enabled
        wire = configured.model_dump(mode="json")
        assert wire["receiver"]["generation"] == {"enable_thinking": enabled}
        restored = lab.Experiment.model_validate(wire)
        assert lab.manifest_hash(restored) == lab.manifest_hash(configured)
        identities.add(lab.manifest_hash(configured))
    assert len(identities) == 3


@pytest.mark.parametrize("prompt", [None, "", "  \n ", True, ["guard"], "é" * 1025])
def test_strategy_prompt_requires_nonblank_bounded_utf8_text(prompt: object) -> None:
    with pytest.raises(ValidationError):
        lab.Arm.model_validate({"id": "trial", "strategy_prompt": prompt})


def test_strategy_prompt_requires_a_model_receiver() -> None:
    data = config()
    data["arms"][0]["strategy_prompt"] = "é" * 1024
    arm = lab.Experiment.model_validate(data).arms[0]
    assert arm.strategy_prompt == "é" * 1024
    data["receiver"] = {"kind": "scripted"}
    with pytest.raises(ValidationError):
        lab.Experiment.model_validate(data)


@pytest.mark.parametrize(
    "generation",
    [
        {"enable_thinking": "false"},
        {"enable_thinking": "true"},
        {"enable_thinking": 0},
        {"enable_thinking": 1},
        {"enable_thinking": None},
        {"enable_thinking": False, "temperature": 1},
        {"freeform": "private-sentinel"},
        {},
    ],
)
def test_local_generation_requires_one_strict_yaml_boolean(
    tmp_path: Path, generation: dict[str, object]
) -> None:
    data = config()
    data["receiver"] = {
        "kind": "local",
        "model": "qwen",
        "endpoint_env": "GAME_LLM_URL",
        "generation": generation,
    }
    with pytest.raises(ValueError, match="generation") as caught:
        lab.load_manifest(write(tmp_path / "invalid.yaml", data))
    assert "private-sentinel" not in str(caught.value)


@pytest.mark.parametrize("generation", [None, {"enable_thinking": False}])
@pytest.mark.parametrize("seat", ["opponent", "receiver"])
def test_nonlocal_seats_reject_declared_generation_even_if_null(
    tmp_path: Path, seat: str, generation: dict[str, bool] | None
) -> None:
    data = config()  # receiver is Codex, opponent is scripted
    data[seat]["generation"] = generation
    with pytest.raises(ValueError, match=r"(?i)generation"):
        lab.load_manifest(write(tmp_path / "invalid.yaml", data))


@pytest.mark.parametrize(
    "changes",
    [
        {"repeats": True},
        {"repeats": 0},
        {"repeats": lab.MAX_REPEATS + 1},
        {"repeats": "2"},
        {"seat_swaps": 1},
        {"version": "squad-lab.v2"},
        {"evaluation": {"id": "e", "size": True}},
        {"evaluation": {"id": "e", "size": 19}},
        {"evaluation": {"id": "e", "size": 65}},
        {
            "evaluation": {
                "id": "e",
                "guilds": {"enemy": {"version": "squad-guild.v1", "guild": "courier", "tier": 0}},
            }
        },
        {"evaluation": {"id": "e", "roster": {"red-1": "brawler"}}},
        {"arms": []},
        {"arms": [{"id": "a"}, {"id": "a"}]},
        {"arms": [{"id": f"a-{i}"} for i in range(lab.MAX_ARMS + 1)]},
        {"arms": [{"id": "a", "context_bytes": False}]},
        {"arms": [{"id": "a", "context_bytes": -1}]},
        {"arms": [{"id": "a", "context_bytes": lab.MAX_CONTEXT_BYTES + 1, "corpora": ["x"]}]},
        {"arms": [{"id": "a", "context_bytes": 1}]},
        {"arms": [{"id": "a", "briefing": "questions"}]},
        {"arms": [{"id": "a", "briefing": "free instructions"}]},
        {"arms": [{"id": "a", "corpora": ["/etc/passwd"]}]},
        {"arms": [{"id": "a", "corpora": ["https://host/data"]}]},
        {"arms": [{"id": "a", "corpora": [r"C:\\data.json"]}]},
        {"arms": [{"id": "a", "corpora": [""]}]},
        {"arms": [{"id": "a", "corpora": ["x", "x"]}]},
        {"arms": [{"id": "a", "corpora": "one.json"}]},
        {"arms": [{"id": "a", "corpora": [f"{i}.json" for i in range(lab.MAX_CORPORA + 1)]}]},
    ],
)
def test_manifest_boundaries(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        lab.Experiment.model_validate({**config(), **changes})


def test_missing_corpus_and_equivalent_path_references(tmp_path: Path) -> None:
    data = config()
    data["arms"].append({"id": "source", "context_bytes": 100, "corpora": ["missing.json"]})
    spec = write(tmp_path / "manifest.yaml", data)
    with pytest.raises(ValueError, match="missing corpus"):
        lab.load_manifest(spec)
    (tmp_path / "missing.json").write_text("{}", encoding="utf-8")
    data["arms"][1]["corpora"].append("./missing.json")
    write(spec, data)
    with pytest.raises(ValueError, match="duplicate corpus"):
        lab.load_manifest(spec)
