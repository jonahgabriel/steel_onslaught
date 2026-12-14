"""Exercise the local seat through the normal OpenAI-compatible wire adapter."""

import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Barrier

import httpx
import pytest

from steel_onslaught.contracts.application import ModelSOChatTemplateKwargs
from steel_onslaught.llm.client_http import HttpxJsonTransport
from steel_onslaught.v2 import transfer_match
from steel_onslaught.v2.pilots import PilotError
from steel_onslaught.v2.transfer_contract import Provider
from steel_onslaught.v2.transfer_local import local_requester

pytestmark = pytest.mark.unit


def completion(model: str, content: str, reason: str = "stop") -> dict[str, object]:
    return {
        "model": model,
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": content,
                    "reasoning_content": "private",
                },
                "finish_reason": reason,
            }
        ],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
    }


@pytest.mark.parametrize("enabled", [None, False, True], ids=["omitted", "disabled", "enabled"])
def test_local_provider_generation_reaches_only_the_chat_template_kwargs(
    enabled: bool | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "http://game.test/v1/chat/completions"
    provider = Provider(kind="local", model="qwen", endpoint_env="GAME_LLM_URL")
    if enabled is not None:
        provider = Provider(
            kind="local",
            model="qwen",
            endpoint_env="GAME_LLM_URL",
            generation=ModelSOChatTemplateKwargs(enable_thinking=enabled),
        )

    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == url and "Authorization" not in request.headers
        expected: dict[str, object] = {
            "model": "qwen",
            "messages": [
                {
                    "role": "system",
                    "content": (
                        'Return only a JSON object conforming to this schema.\n{"type":"object"}'
                    ),
                },
                {"role": "user", "content": "Public board."},
            ],
            "temperature": 0.0,
            "max_tokens": 4096,
            "response_format": {"type": "json_object"},
        }
        if enabled is not None:
            expected["chat_template_kwargs"] = {"enable_thinking": enabled}
        body = json.loads(request.content)
        assert body == expected
        if enabled is not None:
            assert body["chat_template_kwargs"]["enable_thinking"] is enabled
        return httpx.Response(200, json=completion("qwen", '{"order":"hold"}'))

    with httpx.Client(transport=httpx.MockTransport(respond), trust_env=False) as client:
        monkeypatch.setattr(
            transfer_match,
            "local_requester",
            partial(local_requester, transport=HttpxJsonTransport(client)),
        )
        requester = transfer_match.make_requester(provider, endpoint_values={"GAME_LLM_URL": url})
        assert requester is not None
        assert requester("Public board.", {"type": "object"}) == '{"order":"hold"}'


def test_two_concurrent_local_seats_keep_their_endpoint_model_and_schema() -> None:
    barrier = Barrier(2)

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model = body["model"]
        assert str(request.url) == f"http://{model}.test/v1/chat/completions"
        assert "Authorization" not in request.headers
        assert body["response_format"] == {"type": "json_object"}
        assert body["messages"][1] == {"role": "user", "content": f"Public observation for {model}"}
        _, schema = body["messages"][0]["content"].split("\n", 1)
        assert json.loads(schema) == {"properties": {"order": {"enum": [model]}}}
        barrier.wait(5)
        return httpx.Response(200, json=completion(model, json.dumps({"order": model})))

    def plan(model: str) -> str:
        with httpx.Client(transport=httpx.MockTransport(respond), trust_env=False) as client:
            request = local_requester(
                model,
                endpoint=f"http://{model}.test/v1/chat/completions",
                transport=HttpxJsonTransport(client),
            )
            return request(
                f"Public observation for {model}", {"properties": {"order": {"enum": [model]}}}
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(plan, ("alpha", "beta"))) == [
            '{"order": "alpha"}',
            '{"order": "beta"}',
        ]


@pytest.mark.parametrize(
    ("wire", "error"),
    [
        (completion("unrequested", "{}"), "did not confirm"),
        (completion("selected", "a private malformed reply"), "malformed JSON"),
        (completion("selected", "[]"), "JSON object"),
        (completion("selected", "{}", "length"), "incomplete completion"),
        ({"choices": []}, "invalid response contract"),
    ],
)
def test_local_rejects_bad_completions_without_exposing_other_fields(
    wire: dict[str, object], error: str
) -> None:
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=wire))
    ) as client:
        request = local_requester(
            "selected",
            endpoint="http://fake.test/chat/completions",
            transport=HttpxJsonTransport(client),
        )
        with pytest.raises(PilotError, match=error) as raised:
            request("public state", {})
    assert "private" not in str(raised.value)


def test_local_validates_endpoint_configuration_before_first_order() -> None:
    with pytest.raises(ValueError, match="complete http"):
        local_requester("test", endpoint="bad")
    with pytest.raises(ValueError, match="user information") as error:
        local_requester("test", endpoint="http://x:sample-token@example.test/v1/chat/completions")
    assert "sample-token" not in str(error.value)
    with pytest.raises(ValueError, match="query or fragment") as error:
        local_requester("test", endpoint="http://example.test/v1/chat/completions?key=sample-token")
    assert "sample-token" not in str(error.value)
