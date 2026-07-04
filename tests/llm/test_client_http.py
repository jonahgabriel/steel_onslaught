"""Tests for the OpenAI-compatible HTTP client + provider registry.

Covers the Rev-5 divergence remediations:
  D1 — fail-closed auth (declared key unset raises before any network call).
  D2 — provider endpoints live in ``providers.yaml``, not Python source.
  D4 — the client posts the COMPLETE endpoint URL verbatim (no base append).
  D5 — no paid-via-OpenRouter entries; GLM routes direct to z.ai.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
import yaml  # type: ignore[import-untyped]

from steel_onslaught.llm import client_http
from steel_onslaught.llm.client_http import (
    OpenAICompatibleClient,
    ProviderEndpoint,
    ProviderOverlayMissingError,
    ProviderRegistryError,
    client_for_provider,
    load_providers,
)


@pytest.fixture(autouse=True)
def _hermetic_provider_registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    """Isolate the provider registry from the real filesystem and the lru_cache.

    A dev machine may have a gitignored ``providers.local.yaml`` on disk (CI does
    not); pinning the loader at a guaranteed-absent path gives every test the
    clean CI baseline (no overlay) by default, so no-overlay assertions are
    deterministic. Tests opt into an overlay via ``with_local_overlay`` (which
    re-points the same module path). The cache is cleared before and after so
    overlay state never leaks between tests."""
    monkeypatch.setattr(client_http, "_LOCAL_OVERLAY_YAML", tmp_path / "absent-overlay.yaml")
    load_providers.cache_clear()
    yield
    load_providers.cache_clear()


@pytest.fixture
def with_local_overlay(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> Callable[[dict[str, str]], None]:
    """Install a temp ``providers.local.yaml`` overlay and point the loader at it.

    Returns a callable taking a ``provider_id -> endpoint_url`` map. Mirrors the
    gitignored real-file mechanism without writing into the source tree.
    """

    def _install(endpoints: dict[str, str]) -> None:
        overlay = tmp_path / "providers.local.yaml"
        overlay.write_text(yaml.safe_dump({"endpoints": endpoints}), encoding="utf-8")
        monkeypatch.setattr(client_http, "_LOCAL_OVERLAY_YAML", overlay)
        load_providers.cache_clear()

    return _install


# ---------------------------------------------------------------------------
# Fake httpx transport (records the POST url + headers; performs no network I/O)
# ---------------------------------------------------------------------------


class _FakeResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 5},
            "model": "served-model",
        }


class _FakeClient:
    last_url: str | None = None
    last_headers: dict[str, str] | None = None
    last_json: dict[str, Any] | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def post(
        self, url: str, *, headers: dict[str, str] | None = None, json: Any = None
    ) -> _FakeResponse:
        _FakeClient.last_url = url
        _FakeClient.last_headers = headers
        _FakeClient.last_json = json
        return _FakeResponse()


@pytest.fixture
def fake_httpx(monkeypatch: pytest.MonkeyPatch) -> type[_FakeClient]:
    _FakeClient.last_url = None
    _FakeClient.last_headers = None
    _FakeClient.last_json = None
    monkeypatch.setattr(httpx, "Client", _FakeClient)
    return _FakeClient


# ---------------------------------------------------------------------------
# D4 — verbatim complete URL (no rstrip, no /chat/completions append)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_posts_complete_url_verbatim(fake_httpx: type[_FakeClient]) -> None:
    url = "https://example.test/custom/v9/chat/completions"
    client = OpenAICompatibleClient(base_url=url, api_key_env=None)
    client.complete("sys", "usr")
    assert fake_httpx.last_url == url  # byte-for-byte, no append


@pytest.mark.unit
def test_trailing_slash_is_not_stripped(fake_httpx: type[_FakeClient]) -> None:
    """Proves the old ``rstrip('/') + '/chat/completions'`` seam is gone."""
    url = "http://host.local/v1/chat/completions/"
    client = OpenAICompatibleClient(base_url=url, api_key_env=None)
    client.complete("sys", "usr")
    assert fake_httpx.last_url == url


# ---------------------------------------------------------------------------
# D1 — fail-closed auth
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_declared_key_unset_raises_before_network(
    fake_httpx: type[_FakeClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SO_TEST_KEY", raising=False)
    client = OpenAICompatibleClient(
        base_url="https://api.test/v1/chat/completions", api_key_env="SO_TEST_KEY"
    )
    with pytest.raises(RuntimeError, match="missing_api_key"):
        client.complete("sys", "usr")
    assert fake_httpx.last_url is None  # never reached the network


@pytest.mark.unit
def test_declared_empty_key_raises(
    fake_httpx: type[_FakeClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SO_TEST_KEY", "")  # present-but-empty is still fail-closed
    client = OpenAICompatibleClient(
        base_url="https://api.test/v1/chat/completions", api_key_env="SO_TEST_KEY"
    )
    with pytest.raises(RuntimeError, match="missing_api_key"):
        client.complete("sys", "usr")
    assert fake_httpx.last_url is None


@pytest.mark.unit
def test_declared_key_present_sends_bearer(
    fake_httpx: type[_FakeClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SO_TEST_KEY", "sk-secret")
    client = OpenAICompatibleClient(
        base_url="https://api.test/v1/chat/completions", api_key_env="SO_TEST_KEY"
    )
    client.complete("sys", "usr")
    assert fake_httpx.last_headers is not None
    assert fake_httpx.last_headers["Authorization"] == "Bearer sk-secret"


@pytest.mark.unit
def test_keyless_by_declaration_sends_no_auth(
    fake_httpx: type[_FakeClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """api_key_env=None is keyless *by declaration*: no header, no raise."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = OpenAICompatibleClient(base_url="http://localhost:11434/v1/chat/completions")
    client.complete("sys", "usr")
    assert fake_httpx.last_headers is not None
    assert "Authorization" not in fake_httpx.last_headers


# ---------------------------------------------------------------------------
# D2 / D5 — providers.yaml registry
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_registry_loads_expected_providers() -> None:
    registry = load_providers()
    for pid in ("openai-compat", "qwen35", "qwen27", "deepseek", "glm-5.2", "glm-5.1", "glm-5"):
        assert pid in registry


@pytest.mark.unit
def test_no_paid_openrouter_entries() -> None:
    """D5 + frontier-provider-matrix §3: OpenRouter is reserved for genuinely
    FREE models. The old paid-via-OpenRouter rows stay dropped, and any
    committed openrouter.ai entry must pin a ``:free`` model id."""
    registry = load_providers()
    assert "openrouter-glm" not in registry
    assert "openrouter-claude" not in registry
    for entry in registry.values():
        # Private providers commit no endpoint_url (supplied by the local
        # overlay); only committed URLs can carry an OpenRouter host.
        if entry.endpoint_url is not None and "openrouter.ai" in entry.endpoint_url:
            assert entry.model.endswith(":free"), (
                f"{entry.provider_id}: OpenRouter entries must be free-tier "
                f"(model id pinned with ':free'), got {entry.model!r}"
            )


@pytest.mark.unit
def test_openrouter_row_is_free_tier_with_declared_key() -> None:
    """frontier-provider-matrix §3: the free-tier breadth row — public URL,
    fail-closed key env, free model pinned at dispatch time."""
    entry = load_providers()["openrouter-qwen3-next-80b"]
    assert entry.endpoint_url == "https://openrouter.ai/api/v1/chat/completions"
    assert entry.api_key_env == "OPENROUTER_API_KEY"
    assert entry.model == "qwen/qwen3-next-80b-a3b-instruct:free"


@pytest.mark.unit
def test_glm_routes_direct_zai_with_declared_key() -> None:
    entry = load_providers()["glm-5.2"]
    assert entry.endpoint_url == "https://api.z.ai/api/coding/paas/v4/chat/completions"
    assert entry.api_key_env == "LLM_GLM_API_KEY"


@pytest.mark.unit
def test_committed_local_provider_is_keyless_and_complete_url() -> None:
    """openai-compat carries a committed localhost URL (no overlay needed)."""
    entry = load_providers()["openai-compat"]
    assert entry.api_key_env is None
    assert entry.endpoint_url is not None
    assert entry.endpoint_url.endswith("/chat/completions")


@pytest.mark.unit
def test_private_providers_have_no_committed_endpoint() -> None:
    """No private LAN/Tailscale address is committed: these providers declare no
    endpoint_url and depend on the gitignored local overlay (D2 / no-leak)."""
    for pid in ("qwen35", "qwen27", "deepseek"):
        entry = load_providers()[pid]
        assert entry.api_key_env is None
        assert entry.endpoint_url is None


# ---------------------------------------------------------------------------
# client_for_provider — public seam preserved
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_client_for_provider_returns_configured_client() -> None:
    client = client_for_provider("glm-5.2")
    assert isinstance(client, OpenAICompatibleClient)
    assert client._endpoint_url == "https://api.z.ai/api/coding/paas/v4/chat/completions"
    assert client._api_key_env == "LLM_GLM_API_KEY"
    assert client._model == "glm-5.2"


@pytest.mark.unit
def test_client_for_provider_unknown_fails_fast() -> None:
    with pytest.raises(ProviderRegistryError, match="unknown_provider"):
        client_for_provider("does-not-exist")


@pytest.mark.unit
def test_glm_client_from_registry_is_fail_closed(
    fake_httpx: type[_FakeClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end: a registry GLM client refuses to send with no key set."""
    monkeypatch.delenv("LLM_GLM_API_KEY", raising=False)
    client = client_for_provider("glm-5.1")
    with pytest.raises(RuntimeError, match="missing_api_key"):
        client.complete("sys", "usr")
    assert fake_httpx.last_url is None


# ---------------------------------------------------------------------------
# max_tokens — contract-declared completion ceiling (per-provider, optional)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_max_tokens_in_payload_when_declared(fake_httpx: type[_FakeClient]) -> None:
    """A declared cap is sent as ``max_tokens`` on the request payload."""
    client = OpenAICompatibleClient(
        base_url="https://api.test/v1/chat/completions", api_key_env=None, max_tokens=2048
    )
    client.complete("sys", "usr")
    assert fake_httpx.last_json is not None
    assert fake_httpx.last_json["max_tokens"] == 2048


@pytest.mark.unit
def test_max_tokens_absent_when_not_declared(fake_httpx: type[_FakeClient]) -> None:
    """No cap declared → the payload omits ``max_tokens`` entirely (uncapped)."""
    client = OpenAICompatibleClient(
        base_url="https://api.test/v1/chat/completions", api_key_env=None
    )
    client.complete("sys", "usr")
    assert fake_httpx.last_json is not None
    assert "max_tokens" not in fake_httpx.last_json


@pytest.mark.unit
def test_max_tokens_per_call_opt_overrides_default(fake_httpx: type[_FakeClient]) -> None:
    """``opts['max_tokens']`` overrides the instance default (mirrors model/temperature)."""
    client = OpenAICompatibleClient(
        base_url="https://api.test/v1/chat/completions", api_key_env=None, max_tokens=2048
    )
    client.complete("sys", "usr", max_tokens=512)
    assert fake_httpx.last_json is not None
    assert fake_httpx.last_json["max_tokens"] == 512


@pytest.mark.unit
def test_provider_endpoint_max_tokens_round_trips() -> None:
    """The frozen config row parses + defaults ``max_tokens`` to None (absent)."""
    capped = ProviderEndpoint.model_validate(
        {
            "provider_id": "p",
            "endpoint_url": "http://h/v1/chat/completions",
            "model": "m",
            "max_tokens": 1234,
        }
    )
    assert capped.max_tokens == 1234
    uncapped = ProviderEndpoint.model_validate(
        {"provider_id": "p", "endpoint_url": "http://h/v1/chat/completions", "model": "m"}
    )
    assert uncapped.max_tokens is None


@pytest.mark.unit
def test_deepseek_provider_declares_max_tokens_cap() -> None:
    """The sniper-seat reasoning model carries the contract-declared 2048 cap."""
    entry = load_providers()["deepseek"]
    assert entry.max_tokens == 2048


@pytest.mark.unit
def test_uncapped_providers_have_no_max_tokens() -> None:
    """Providers with no rescue need stay uncapped (qwen35 resolves 16/16)."""
    registry = load_providers()
    for pid in ("openai-compat", "qwen35", "qwen27", "glm-5.2"):
        assert registry[pid].max_tokens is None


@pytest.mark.unit
def test_client_for_provider_plumbs_max_tokens(
    fake_httpx: type[_FakeClient],
    with_local_overlay: Callable[[dict[str, str]], None],
) -> None:
    """The registry cap reaches the request payload through client_for_provider
    (deepseek's endpoint is supplied by the local overlay)."""
    with_local_overlay({"deepseek": "http://overlay.test:8101/v1/chat/completions"})
    client = client_for_provider("deepseek")
    assert client._max_tokens == 2048
    client.complete("sys", "usr")
    assert fake_httpx.last_json is not None
    assert fake_httpx.last_json["max_tokens"] == 2048


# ---------------------------------------------------------------------------
# Local endpoint overlay — private providers resolve from providers.local.yaml
# (no committed LAN/Tailscale address; fail closed when the overlay is absent)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_private_provider_without_overlay_fails_fast() -> None:
    """No overlay present → requesting a private provider raises a clear error
    that names the missing overlay file (never a silent default fallback)."""
    with pytest.raises(ProviderOverlayMissingError, match="missing_local_endpoint"):
        client_for_provider("qwen35")


@pytest.mark.unit
def test_private_provider_resolves_from_overlay(
    with_local_overlay: Callable[[dict[str, str]], None],
) -> None:
    """An overlay entry supplies the endpoint for a provider that committed none."""
    with_local_overlay({"qwen35": "http://overlay.test:8000/v1/chat/completions"})
    entry = load_providers()["qwen35"]
    assert entry.endpoint_url == "http://overlay.test:8000/v1/chat/completions"
    client = client_for_provider("qwen35")
    assert client._endpoint_url == "http://overlay.test:8000/v1/chat/completions"


@pytest.mark.unit
def test_overlay_conflict_on_committed_endpoint_fails_fast(
    with_local_overlay: Callable[[dict[str, str]], None],
) -> None:
    """An overlay must not shadow a provider that already committed an endpoint."""
    with_local_overlay({"glm-5.2": "http://overlay.test/v1/chat/completions"})
    with pytest.raises(ProviderRegistryError, match="overlay_conflict"):
        load_providers()


@pytest.mark.unit
def test_overlay_unknown_provider_fails_fast(
    with_local_overlay: Callable[[dict[str, str]], None],
) -> None:
    """An overlay key matching no committed provider is a typo → fail fast."""
    with_local_overlay({"nope": "http://overlay.test/v1/chat/completions"})
    with pytest.raises(ProviderRegistryError, match="overlay_unknown_provider"):
        load_providers()


# ---------------------------------------------------------------------------
# reasoning_effort — contract-declared reasoning suppression (per-provider,
# optional). Plumbed exactly like timeout_s/max_tokens: omitted from the
# request payload when None so uncapped providers + old ledgers stay
# byte-identical (the 5fdbced precedent).
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_reasoning_effort_in_payload_when_declared(fake_httpx: type[_FakeClient]) -> None:
    """A declared value is sent as ``reasoning_effort`` on the request payload."""
    client = OpenAICompatibleClient(
        base_url="https://api.test/v1/chat/completions", api_key_env=None, reasoning_effort="none"
    )
    client.complete("sys", "usr")
    assert fake_httpx.last_json is not None
    assert fake_httpx.last_json["reasoning_effort"] == "none"


@pytest.mark.unit
def test_reasoning_effort_absent_when_not_declared(fake_httpx: type[_FakeClient]) -> None:
    """Not declared → the payload omits ``reasoning_effort`` entirely."""
    client = OpenAICompatibleClient(
        base_url="https://api.test/v1/chat/completions", api_key_env=None
    )
    client.complete("sys", "usr")
    assert fake_httpx.last_json is not None
    assert "reasoning_effort" not in fake_httpx.last_json


@pytest.mark.unit
def test_reasoning_effort_per_call_opt_overrides_default(fake_httpx: type[_FakeClient]) -> None:
    """``opts['reasoning_effort']`` overrides the instance default."""
    client = OpenAICompatibleClient(
        base_url="https://api.test/v1/chat/completions", api_key_env=None, reasoning_effort="none"
    )
    client.complete("sys", "usr", reasoning_effort="low")
    assert fake_httpx.last_json is not None
    assert fake_httpx.last_json["reasoning_effort"] == "low"


@pytest.mark.unit
def test_provider_endpoint_reasoning_effort_round_trips() -> None:
    """The frozen config row parses + defaults ``reasoning_effort`` to None."""
    declared = ProviderEndpoint.model_validate(
        {
            "provider_id": "p",
            "endpoint_url": "https://api.test/v1/chat/completions",
            "model": "m",
            "reasoning_effort": "none",
        }
    )
    assert declared.reasoning_effort == "none"
    undeclared = ProviderEndpoint.model_validate(
        {"provider_id": "p", "endpoint_url": "https://api.test/v1/chat/completions", "model": "m"}
    )
    assert undeclared.reasoning_effort is None


@pytest.mark.unit
def test_deepseek_provider_declares_reasoning_effort_none() -> None:
    """Live-proven on the :8101 serving stack: reasoning_effort:"none" (unlike
    the silently-ignored "low") collapses reasoning to ~1 token."""
    entry = load_providers()["deepseek"]
    assert entry.reasoning_effort == "none"


@pytest.mark.unit
def test_other_providers_declare_no_reasoning_effort() -> None:
    """Only the deepseek reasoning row opts in; everyone else stays untouched."""
    registry = load_providers()
    for pid in ("stub", "openai-compat", "qwen35", "qwen27", "glm-5.2", "glm-5.1", "glm-5"):
        assert registry[pid].reasoning_effort is None


@pytest.mark.unit
def test_client_for_provider_plumbs_reasoning_effort(
    fake_httpx: type[_FakeClient],
    with_local_overlay: Callable[[dict[str, str]], None],
) -> None:
    """The registry value reaches the request payload through client_for_provider."""
    with_local_overlay({"deepseek": "http://overlay.test:8101/v1/chat/completions"})
    client = client_for_provider("deepseek")
    client.complete("sys", "usr")
    assert fake_httpx.last_json is not None
    assert fake_httpx.last_json["reasoning_effort"] == "none"
