"""Model connections: one interface for the Anthropic API, Amazon Bedrock and OpenAI-compatible endpoints.

A model is a record of the app's Models registry. Its `api` field picks the connection:
  anthropic  Anthropic Messages API; key from `secret` (default ANTHROPIC_API_KEY or prisma-review/anthropic);
             batch=True sends work through the Message Batches API (half price).
  bedrock    Amazon Bedrock Converse API with your AWS credentials (IAM): no key. Embeddings via invoke_model.
  openai     Any OpenAI-compatible endpoint (`endpoint`, e.g. https://api.openai.com/v1); key from `secret`.
  fake       Deterministic answers with no network, for dry runs and tests.
Costs are worked out from the token counts the provider returns and the prices in the record.
"""
import hashlib
import json
import os
import random

from . import http, secrets


class ModelError(Exception):
    pass


def cost(model, usage):
    pin, pout = float(model.get("price_in") or 0), float(model.get("price_out") or 0)
    pc = float(model.get("price_cache") if model.get("price_cache") is not None else pin)
    return round((usage.get("in", 0) * pin + usage.get("out", 0) * pout + usage.get("cache_read", 0) * pc
                  + usage.get("cache_write", 0) * pin * 1.25) / 1e6, 6)


def _usage(**kw):
    return {k: int(kw.get(k) or 0) for k in ("in", "out", "cache_read", "cache_write")}


def chat(model, system, user, max_tokens=800, temperature=0.0, document=None):
    """One request. Returns {"text", "usage"}. document: optional PDF bytes sent with the user message."""
    api = model.get("api")
    if api == "anthropic":
        return _anthropic(model, system, user, max_tokens, temperature, document)
    if api == "bedrock":
        return _bedrock(model, system, user, max_tokens, temperature, document)
    if api == "openai":
        if document:
            raise ModelError("OpenAI-compatible endpoints get the extracted text, not the PDF")
        return _openai(model, system, user, max_tokens, temperature)
    if api == "fake":
        return _fake(model, system, user)
    raise ModelError(f"model {model.get('id')} has no usable connection (api={api!r})")


# ---------------------------------------------------------------- Anthropic
ANTHROPIC = "https://api.anthropic.com/v1"


def _anthropic_headers(model):
    key = secrets.get(model.get("secret") or "ANTHROPIC_API_KEY", required=False) or secrets.get("prisma-review/anthropic")
    return {"x-api-key": key, "anthropic-version": "2023-06-01"}


def _anthropic_params(model, system, user, max_tokens, temperature, document=None):
    content = [{"type": "text", "text": user}]
    if document:
        import base64
        content.insert(0, {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                           "data": base64.b64encode(document).decode()}})
    return {"model": model["version_id"], "max_tokens": max_tokens, "temperature": temperature,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": content}]}


def _anthropic_result(msg):
    u = msg.get("usage") or {}
    text = "".join(b.get("text", "") for b in msg.get("content", []) if b.get("type") == "text")
    return {"text": text, "usage": _usage(**{"in": u.get("input_tokens"), "out": u.get("output_tokens"),
                                              "cache_read": u.get("cache_read_input_tokens"),
                                              "cache_write": u.get("cache_creation_input_tokens")})}


def _anthropic(model, system, user, max_tokens, temperature, document):
    msg = http.fetch(f"{ANTHROPIC}/messages", method="POST", headers=_anthropic_headers(model),
                     body=_anthropic_params(model, system, user, max_tokens, temperature, document))
    return _anthropic_result(msg)


def batch_submit(model, requests, max_tokens=800, temperature=0.0):
    """requests: [(custom_id, system, user)]. Anthropic only. Returns the batch id."""
    if model.get("api") == "fake":
        return "fakebatch-" + hashlib.sha1(json.dumps([r[0] for r in requests]).encode()).hexdigest()[:10]
    if model.get("api") != "anthropic":
        raise ModelError("batch work needs the Anthropic API; other connections run request by request")
    body = {"requests": [{"custom_id": cid, "params": _anthropic_params(model, s, u, max_tokens, temperature)}
                         for cid, s, u in requests]}
    return http.fetch(f"{ANTHROPIC}/messages/batches", method="POST", headers=_anthropic_headers(model), body=body)["id"]


def batch_status(model, batch_id):
    if model.get("api") == "fake":
        return {"processing_status": "ended"}
    return http.fetch(f"{ANTHROPIC}/messages/batches/{batch_id}", headers=_anthropic_headers(model))


def batch_results(model, batch_id, requests=None):
    """Yield (custom_id, result or None, error text or None) for an ended batch."""
    if model.get("api") == "fake":
        for cid, s, u in requests or []:
            yield cid, _fake(model, s, u), None
        return
    st = batch_status(model, batch_id)
    raw = http.fetch(st["results_url"], headers=_anthropic_headers(model), raw=True)
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        res = r.get("result") or {}
        if res.get("type") == "succeeded":
            yield r["custom_id"], _anthropic_result(res["message"]), None
        else:
            yield r["custom_id"], None, json.dumps(res.get("error") or res)[:300]


# ---------------------------------------------------------------- Amazon Bedrock
_bedrock_client = None


def _brt():
    global _bedrock_client
    if _bedrock_client is None:
        import boto3
        from botocore.config import Config
        _bedrock_client = boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION", "us-east-1"),
                                       config=Config(retries={"max_attempts": 10, "mode": "adaptive"}, read_timeout=300))
    return _bedrock_client


def _bedrock(model, system, user, max_tokens, temperature, document):
    content = [{"text": user}]
    if document:
        content.insert(0, {"document": {"format": "pdf", "name": "paper", "source": {"bytes": document}}})
    sysblocks = [{"text": system}]
    if "anthropic" in model["version_id"]:
        sysblocks.append({"cachePoint": {"type": "default"}})
    r = _brt().converse(modelId=model["version_id"], system=sysblocks, messages=[{"role": "user", "content": content}],
                        inferenceConfig={"maxTokens": max_tokens, "temperature": temperature})
    u = r.get("usage") or {}
    text = "".join(c.get("text", "") for c in r["output"]["message"]["content"])
    return {"text": text, "usage": _usage(**{"in": u.get("inputTokens"), "out": u.get("outputTokens"),
                                              "cache_read": u.get("cacheReadInputTokens"), "cache_write": u.get("cacheWriteInputTokens")})}


# ---------------------------------------------------------------- OpenAI-compatible
def _openai(model, system, user, max_tokens, temperature):
    base = (model.get("endpoint") or "https://api.openai.com/v1").rstrip("/")
    key = secrets.get(model.get("secret") or "OPENAI_API_KEY")
    r = http.fetch(f"{base}/chat/completions", method="POST", headers={"Authorization": f"Bearer {key}"},
                   body={"model": model["version_id"], "max_tokens": max_tokens, "temperature": temperature,
                         "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    u = r.get("usage") or {}
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return {"text": r["choices"][0]["message"]["content"] or "",
            "usage": _usage(**{"in": (u.get("prompt_tokens") or 0) - cached, "out": u.get("completion_tokens"), "cache_read": cached})}


# ---------------------------------------------------------------- embeddings
def embed(model, texts, kind="document"):
    """Vectors for texts. Bedrock Cohere Embed (96 per call) or Titan (one per call), or OpenAI-compatible."""
    api, mid = model.get("api"), model.get("version_id", "")
    if api == "fake":
        return [_fake_vec(t) for t in texts]
    if api == "bedrock" and mid.startswith("cohere.embed"):
        out = []
        for i in range(0, len(texts), 96):
            body = {"texts": [t[:2048] for t in texts[i:i + 96]], "input_type": "search_document" if kind == "document" else "search_query",
                    "truncate": "END"}
            r = _brt().invoke_model(modelId=mid, body=json.dumps(body))
            out += json.loads(r["body"].read())["embeddings"]
        return out
    if api == "bedrock":
        out = []
        for t in texts:
            r = _brt().invoke_model(modelId=mid, body=json.dumps({"inputText": t[:8000]}))
            out.append(json.loads(r["body"].read())["embedding"])
        return out
    if api == "openai":
        base = (model.get("endpoint") or "https://api.openai.com/v1").rstrip("/")
        key = secrets.get(model.get("secret") or "OPENAI_API_KEY")
        r = http.fetch(f"{base}/embeddings", method="POST", headers={"Authorization": f"Bearer {key}"},
                       body={"model": mid, "input": texts})
        return [d["embedding"] for d in sorted(r["data"], key=lambda d: d["index"])]
    raise ModelError(f"model {model.get('id')} cannot embed (api={api!r})")


def tokens_estimate(text):
    return max(1, len(text) // 4)


# ---------------------------------------------------------------- fake (dry runs, tests)
def _fake(model, system, user):
    """Answers every yes/no question the prompt lists, deterministically from the record text."""
    rng = random.Random(hashlib.sha256((model.get("id", "") + user).encode()).hexdigest())
    if "FAKE_JSON" in system or '"answers"' in system:
        ids = sorted(set(__import__("re").findall(r"\b(Q\d+[a-z]?|S\d+)\b", system)))
        text = json.dumps({"answers": {i: rng.choice(["yes", "yes", "no"]) if i.startswith("Q") else rng.choice(["yes", "no"]) for i in ids},
                           "include": rng.choice(["yes", "no"]),
                           "fields": {"fuel": "fake fuel", "stage": "PROP", "task": "regression", "method": "random forest",
                                      "data": "fake data", "validation": "5-fold CV"}})
    elif "filter=" in system:
        text = "filter=title_and_abstract.search:(machine learning AND fuel)"
    else:
        text = "Synthesis. Studies predict fuel properties [10.1000/fake1] and engine emissions [10.1000/fake2]."
    return {"text": text, "usage": _usage(**{"in": tokens_estimate(user), "out": tokens_estimate(text), "cache_read": tokens_estimate(system)})}


def _fake_vec(t):
    h = hashlib.sha256(t.encode()).digest()
    return [b / 255 for b in h[:16]]
