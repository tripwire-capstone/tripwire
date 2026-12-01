"""The embedder: summaries -> vectors in event_embeddings (prepare half, PR 3; Design Notes Q21).

Only `summary` is embedded (Q1), many summaries per call, one call per signal (cost display step 3:
each call's usage then belongs to one signal; embeddings have no per-call fee, so this costs the same). There is no failure bookkeeping: a summary
whose embedding call fails stays `done` without a vector and is simply picked again next pass. A
one-sentence input can't be too long and an embedding can't be refused, so the only expected failure
is a service problem (LLMServiceError); anything else raises as-is, like the summarizer's client.
"""

import hashlib
import math

from ..placeholder import vector_text
from ..llm import LLMServiceError, LLMUsage
from ..llm.prices import price
from .llm_client import REQUEST_TIMEOUT_SECONDS

EMBEDDING_MODEL = "text-embedding-3-small"
DIMENSIONS = 1536       # event_embeddings.embedding is vector(1536)


class OpenAIEmbedder:
    model = EMBEDDING_MODEL

    def __init__(self, api_key, http_client=None):
        import openai
        self._openai = openai
        self._client = openai.OpenAI(api_key=api_key, max_retries=0, timeout=REQUEST_TIMEOUT_SECONDS,
                                     http_client=http_client)

    def embed(self, texts):
        """One call for all `texts`; returns their vectors in the same order."""
        return self.embed_with_usage(texts)[0]

    def embed_with_usage(self, texts):
        """Like embed(), plus the call's LLMUsage (embeddings have input tokens only)."""
        openai = self._openai
        try:
            response = self._client.embeddings.create(model=self.model, input=list(texts))
        except (openai.APITimeoutError, openai.APIConnectionError, openai.RateLimitError,
                openai.InternalServerError) as error:
            raise LLMServiceError(f"{type(error).__name__}: {error}") from error
        vectors = [item.embedding for item in sorted(response.data, key=lambda item: item.index)]
        tokens = response.usage.prompt_tokens if response.usage else 0
        usage = LLMUsage(input_tokens=tokens, cost_usd=price(self.model, tokens, 0, 0, 0))
        return check_vectors(vectors, len(texts)), usage


def check_vectors(vectors, expected_count):
    """Fail loudly on a wrong count or size instead of saving something the table would reject."""
    if len(vectors) != expected_count:
        raise ValueError(f"asked for {expected_count} embeddings, got {len(vectors)}")
    for vector in vectors:
        if len(vector) != DIMENSIONS:
            raise ValueError(f"embedding has {len(vector)} numbers, the table needs {DIMENSIONS}")
    return vectors


class FakeEmbedder:
    """For tests: the same text always gets the same 1536 numbers; different texts differ.
    Records every call, so tests can check that a batch went out as one call."""
    model = "fake-embedding"

    def __init__(self, fail_with=None, model=None):
        self.calls = []
        self.fail_with = fail_with      # an exception (or {text: exception}) to raise instead of answering
        if model is not None:
            self.model = model          # e.g. "text-embedding-3-small" so its usage gets a real price

    def embed(self, texts):
        return self.embed_with_usage(texts)[0]

    def embed_with_usage(self, texts):
        """Usage: one token per word, priced like the real thing (the fake model isn't priced)."""
        self.calls.append(list(texts))
        failure = self.fail_with
        if isinstance(failure, dict):
            failure = next((failure[t] for t in texts if t in failure), None)
        if failure is not None:
            raise failure
        tokens = sum(len(text.split()) for text in texts)
        return ([_fake_vector(text) for text in texts],
                LLMUsage(input_tokens=tokens, cost_usd=price(self.model, tokens, 0, 0, 0)))


def _fake_vector(text):
    seed = hashlib.sha256(text.encode()).digest()
    raw = [((seed[i % 32] + i * 7) % 251) / 251 + 0.01 for i in range(DIMENSIONS)]
    norm = math.sqrt(sum(value * value for value in raw))
    return [value / norm for value in raw]


def save_embedding(conn, event_id, vector, model):
    conn.execute("INSERT INTO event_embeddings (event_id, model, embedding) VALUES (%s, %s, %s)",
                 (event_id, model, vector_text(vector)))
