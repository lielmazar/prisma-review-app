"""API keys come from the environment or AWS Secrets Manager, never from files in the repository or from chat.

A model's `secret` field names either an environment variable (ANTHROPIC_API_KEY) or a Secrets Manager secret
(prisma-review/anthropic). A secret's value may be the bare key or JSON with a "key" field. Values are never
printed or written anywhere.
"""
import json
import os

_cache = {}


class MissingSecret(Exception):
    pass


def get(name, required=True):
    if not name:
        if required:
            raise MissingSecret("no key named for this connection")
        return None
    if name in _cache:
        return _cache[name]
    val = os.environ.get(name)
    if val is None and "/" in name:
        try:
            import boto3
            r = boto3.client("secretsmanager", region_name=os.environ.get("AWS_REGION", "us-east-1")).get_secret_value(SecretId=name)
            val = r.get("SecretString")
        except Exception as e:  # noqa: BLE001 - say which secret, never its value
            if required:
                raise MissingSecret(f"cannot read secret '{name}' from Secrets Manager ({type(e).__name__})") from None
            return None
    if val and val.strip().startswith("{"):
        try:
            val = json.loads(val).get("key") or val
        except ValueError:
            pass
    if not val:
        if required:
            raise MissingSecret(f"'{name}' is not set (environment variable or Secrets Manager secret)")
        return None
    _cache[name] = val.strip()
    return _cache[name]
