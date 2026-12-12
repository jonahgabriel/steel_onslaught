"""A keyless, explicitly selected OpenAI-compatible model for a transfer-lab seat."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import closing

from pydantic import ValidationError

from steel_onslaught.contracts.application import (
    ModelSOChatTemplateKwargs,
    ModelSOLlmRetryBinding,
    ModelSOOpenAICompatibleProviderBinding,
)
from steel_onslaught.llm.schemas import (
    LlmTransportError,
    ModelSOLlmCompletionRequest,
    ProtocolHttpTransport,
)
from steel_onslaught.match.composition import build_http_llm_client, build_llm_http_transport
from steel_onslaught.v2.pilots import PilotError


def local_requester(
    model: str,
    *,
    endpoint: str,
    generation: ModelSOChatTemplateKwargs | None = None,
    transport: ProtocolHttpTransport | None = None,
) -> Callable[[str, dict[str, object]], str]:
    """Bind one model to its complete chat-completions URL and verify each response."""
    try:
        config = ModelSOOpenAICompatibleProviderBinding(
            kind="openai_compatible",
            provider_id="transfer-local",
            model=model,
            endpoint_url=endpoint,
            secret_ref=None,
            timeout_seconds=120.0,
            max_tokens=4096,
            retry=ModelSOLlmRetryBinding(
                max_attempts=1, initial_backoff_seconds=0.0, backoff_multiplier=1.0
            ),
        )
    except ValidationError as exc:
        issues = exc.errors(include_input=False, include_context=False, include_url=False)
        raise ValueError("Invalid local provider: " + "; ".join(e["msg"] for e in issues)) from None

    def request(prompt: str, schema: dict[str, object]) -> str:
        # The shared OpenAI-compatible transport uses json_object mode. Provide
        # the same closed menu the signed-in client receives as an output schema.
        payload = ModelSOLlmCompletionRequest(
            system_prompt="Return only a JSON object conforming to this schema.\n"
            + json.dumps(schema, separators=(",", ":")),
            user_prompt=prompt,
            persona="transfer-seat",
            temperature=0.0,
            json_mode=True,
            evidence_context=None,
            chat_template_kwargs=generation,
        )
        port, closer = build_llm_http_transport(transport)
        with closing(closer):
            client = build_http_llm_client(config, port)
            try:
                response = client.complete(payload)
            except LlmTransportError as exc:
                raise PilotError(f"Local model request failed: {exc}") from None
        if response.model != config.model:
            raise PilotError("The local provider did not confirm the selected model ID.")
        if response.finish_reason != "stop":
            raise PilotError("The local model returned an incomplete completion.")
        try:
            value = json.loads(response.text)
        except ValueError:
            raise PilotError("The local model returned malformed JSON.") from None
        if not isinstance(value, dict):
            raise PilotError("The local model must return a JSON object.")
        return response.text

    return request
