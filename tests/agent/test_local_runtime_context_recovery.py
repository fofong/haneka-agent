"""Regressions for the served context limit in llama-server-style HTTP 400 responses.

The wording ("the prompt does not fit: it is X tokens and the context is Y") is
shared by llama-server-class local runtimes; the served window must win over
the prompt token count and over the model's native window.
"""

import httpx
import openai

from agent.error_classifier import FailoverReason, classify_api_error
from agent.model_metadata import (
    get_context_length_from_provider_error,
    parse_context_limit_from_error,
)


OVERFLOW = (
    "the prompt does not fit: it is 122922 tokens and the context is 122880, "
    "42 tokens over. Shorten the prompt, or raise the context "
    "(LLAMA_CTX, and LLAMA_ROPE_YARN for more than the native 262144)."
)


def test_local_runtime_overflow_enters_compression_recovery():
    request = httpx.Request("POST", "http://local-runtime.invalid/v1/chat/completions")
    body = {"error": {"message": OVERFLOW}}
    error = openai.BadRequestError(
        OVERFLOW, response=httpx.Response(400, request=request, json=body), body=body,
    )
    result = classify_api_error(error, provider="local-runtime", model="flash-next")
    assert result.reason == FailoverReason.context_overflow
    assert result.should_compress


def test_local_runtime_uses_served_limit_not_prompt_count_or_native_limit():
    assert parse_context_limit_from_error(OVERFLOW) == 122880
    assert get_context_length_from_provider_error(OVERFLOW, 131072) == 122880
    assert get_context_length_from_provider_error(OVERFLOW, 122880) is None


def test_output_budget_does_not_replace_context_limit():
    assert parse_context_limit_from_error("model output limit of 16384 output tokens") is None
