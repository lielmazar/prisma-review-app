"""OAuth for the MCP endpoint, so that chat apps (claude.ai, ChatGPT) can add it as a connector.

This Lambda is the authorization server the connector sees; Cognito does the sign-in behind it:

  /.well-known/oauth-protected-resource[/mcp]  RFC 9728: the MCP endpoint and its authorization server (us)
  /.well-known/oauth-authorization-server      RFC 8414 metadata (also served as openid-configuration)
  /oauth/register                              RFC 7591 registration: allowlisted redirect URIs only
  /oauth/authorize -> Cognito hosted sign-in -> /oauth/callback -> back to the chat app with code, state, iss
  /oauth/token                                 code and refresh exchanges, passed through to Cognito

PKCE runs end to end: the chat app's code_challenge goes to Cognito and its code_verifier to Cognito's token
endpoint. Cognito's one callback URL is ours; the chat app's redirect URI and state travel in a signed state.
There are two MCP endpoints behind it: /mcp accepts access tokens of users in the ai-raters group only, and
/mcp/research (the researchers' protocol and progress tools) those of users in the researchers group only.
"""
import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

SCOPES = ["openid", "email", "profile"]
RATER_GROUP = "ai-raters"
RESEARCHER_GROUP = "researchers"
RESOURCES = {"/mcp": ("Literature screening", RATER_GROUP), "/mcp/research": ("PRISMA review: protocol and progress", RESEARCHER_GROUP)}
REDIRECT_EXACT = {"https://claude.ai/api/mcp/auth_callback", "https://claude.com/api/mcp/auth_callback",
                  "https://chatgpt.com/connector_platform_oauth_redirect"}
REDIRECT_PREFIX = ("https://chatgpt.com/connector/oauth/",)
DCR_CLIENT_ID = "screening-connector"
STATE_TTL = 900


class AuthError(Exception):
    def __init__(self, status, error, desc=""):
        super().__init__(desc or error)
        self.status, self.error, self.desc = status, error, desc


def env(k, default=None):
    return os.environ.get(k, default)


def redirect_ok(uri):
    return uri in REDIRECT_EXACT or (any(uri.startswith(p) for p in REDIRECT_PREFIX) and "?" not in uri and "#" not in uri)


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign_state(key, obj):
    payload = _b64(json.dumps(obj, separators=(",", ":")).encode())
    return payload + "." + _b64(hmac.new(key, payload.encode(), hashlib.sha256).digest())


def read_state(key, state):
    try:
        payload, sig = state.split(".", 1)
    except (ValueError, AttributeError):
        raise AuthError(400, "invalid_request", "bad state")
    if not hmac.compare_digest(_b64(hmac.new(key, payload.encode(), hashlib.sha256).digest()), sig):
        raise AuthError(400, "invalid_request", "bad state")
    obj = json.loads(_unb64(payload))
    if time.time() - obj["t"] > STATE_TTL:
        raise AuthError(400, "invalid_request", "sign-in took too long; start again")
    return obj


# ---------- discovery ----------

def protected_resource(base, path="/mcp"):
    return {"resource": base + path, "authorization_servers": [base], "scopes_supported": SCOPES,
            "bearer_methods_supported": ["header"], "resource_name": RESOURCES[path][0]}


def as_metadata(base):
    return {"issuer": base, "authorization_endpoint": base + "/oauth/authorize", "token_endpoint": base + "/oauth/token",
            "registration_endpoint": base + "/oauth/register", "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"], "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"], "scopes_supported": SCOPES,
            "authorization_response_iss_parameter_supported": True}


def www_authenticate(base, path="/mcp"):
    return (f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource{path}", '
            f'scope="{" ".join(SCOPES)}"')


# ---------- flow ----------

def register(body):
    uris = body.get("redirect_uris") or []
    if not uris or not all(isinstance(u, str) and redirect_ok(u) for u in uris):
        raise AuthError(400, "invalid_redirect_uri", "only claude.ai, claude.com and chatgpt.com connector callbacks")
    return {"client_id": DCR_CLIENT_ID, "client_id_issued_at": int(time.time()), "redirect_uris": uris,
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none", "client_name": str(body.get("client_name") or "connector")[:100],
            "application_type": body.get("application_type", "web"), "scope": " ".join(SCOPES)}


def authorize(key, base, q):
    redirect = q.get("redirect_uri", "")
    if not redirect_ok(redirect):
        raise AuthError(400, "invalid_request", "redirect_uri not allowed")
    if q.get("response_type") != "code":
        raise AuthError(400, "unsupported_response_type")
    if not q.get("code_challenge") or q.get("code_challenge_method", "S256") != "S256":
        raise AuthError(400, "invalid_request", "PKCE with S256 is required")
    res = q.get("resource")
    if res and res.rstrip("/") not in [base + p for p in RESOURCES] + [base]:
        raise AuthError(400, "invalid_target", "unknown resource")
    state = sign_state(key, {"r": redirect, "s": q.get("state", ""), "t": int(time.time())})
    params = {"response_type": "code", "client_id": env("MCP_CLIENT_ID"), "redirect_uri": base + "/oauth/callback",
              "state": state, "code_challenge": q["code_challenge"], "code_challenge_method": "S256",
              "scope": " ".join(SCOPES)}
    return env("COGNITO_DOMAIN") + "/oauth2/authorize?" + urllib.parse.urlencode(params)


def callback(key, base, q):
    st = read_state(key, q.get("state", ""))
    back = {"state": st["s"], "iss": base}
    if q.get("error"):
        back.update(error=q["error"], error_description=q.get("error_description", ""))
    else:
        back["code"] = q.get("code", "")
    sep = "&" if "?" in st["r"] else "?"
    return st["r"] + sep + urllib.parse.urlencode(back)


def token(base, form, post=None):
    gt = form.get("grant_type")
    if gt == "authorization_code":
        if not redirect_ok(form.get("redirect_uri", "")):
            raise AuthError(400, "invalid_grant", "redirect_uri not allowed")
        fwd = {"grant_type": gt, "client_id": env("MCP_CLIENT_ID"), "code": form.get("code", ""),
               "redirect_uri": base + "/oauth/callback", "code_verifier": form.get("code_verifier", "")}
    elif gt == "refresh_token":
        fwd = {"grant_type": gt, "client_id": env("MCP_CLIENT_ID"), "refresh_token": form.get("refresh_token", "")}
    else:
        raise AuthError(400, "unsupported_grant_type")
    status, data = (post or _post_form)(env("COGNITO_DOMAIN") + "/oauth2/token", fwd)
    if status != 200:
        raise AuthError(400, data.get("error", "invalid_grant"), data.get("error_description", ""))
    out = {k: data[k] for k in ("access_token", "refresh_token", "expires_in", "token_type") if k in data}
    out["scope"] = " ".join(SCOPES)
    return out


def _post_form(url, form):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(),
                                 headers={"content-type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except json.JSONDecodeError:
            return e.code, {}


# ---------- access tokens (RS256, checked without third-party libraries) ----------

_JWKS = {}
_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def issuer():
    return f"https://cognito-idp.{env('AWS_REGION', 'us-east-1')}.amazonaws.com/{env('USER_POOL_ID')}"


def _jwk(kid, fetch=None):
    if kid not in _JWKS:
        url = issuer() + "/.well-known/jwks.json"
        data = fetch(url) if fetch else json.loads(urllib.request.urlopen(url, timeout=10).read())
        for k in data.get("keys", []):
            _JWKS[k["kid"]] = (int.from_bytes(_unb64(k["n"]), "big"), int.from_bytes(_unb64(k["e"]), "big"))
    if kid not in _JWKS:
        raise AuthError(401, "invalid_token", "unknown key")
    return _JWKS[kid]


def rs256_ok(n, e, signing_input, sig):
    k = (n.bit_length() + 7) // 8
    if len(sig) != k:
        return False
    em = pow(int.from_bytes(sig, "big"), e, n).to_bytes(k, "big")
    t = _SHA256_PREFIX + hashlib.sha256(signing_input).digest()
    expected = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(em, expected)


def verify(token_str, fetch=None, at=None, group=RATER_GROUP):
    try:
        h, p, s = token_str.split(".")
        header, claims = json.loads(_unb64(h)), json.loads(_unb64(p))
        sig = _unb64(s)
    except (ValueError, json.JSONDecodeError):
        raise AuthError(401, "invalid_token", "malformed token")
    if header.get("alg") != "RS256":
        raise AuthError(401, "invalid_token", "unexpected algorithm")
    n, e = _jwk(header.get("kid"), fetch)
    if not rs256_ok(n, e, f"{h}.{p}".encode(), sig):
        raise AuthError(401, "invalid_token", "bad signature")
    if claims.get("iss") != issuer() or claims.get("token_use") != "access" or claims.get("client_id") != env("MCP_CLIENT_ID"):
        raise AuthError(401, "invalid_token", "token not issued for this server")
    if (at or time.time()) >= claims.get("exp", 0):
        raise AuthError(401, "invalid_token", "token expired")
    if group not in (claims.get("cognito:groups") or []):
        raise AuthError(403, "insufficient_scope", "this account is not an AI rater account" if group == RATER_GROUP
                        else "this account is not a researcher of this study")
    return claims


_LABELS = {}


def rater_from_claims(claims, lookup=None):
    """Rater identity from the token: sub prefixed ai-, labelled with the account's email."""
    sub = claims["sub"]
    if sub not in _LABELS:
        label = claims.get("username", sub)
        try:
            label = (lookup or _email_of)(claims.get("username", sub)) or label
        except Exception:  # noqa: BLE001 - a label is cosmetic; never fail a request for it
            pass
        _LABELS[sub] = label
    return {"sub": "ai-" + sub, "label": _LABELS[sub]}


def researcher_from_claims(claims, lookup=None):
    """A researcher's identity from the token, labelled with the account's e-mail (access tokens carry no e-mail)."""
    r = rater_from_claims(claims, lookup)
    return {"sub": claims["sub"], "email": r["label"], "researcher": True}


def _email_of(username):
    import boto3
    u = boto3.client("cognito-idp").admin_get_user(UserPoolId=env("USER_POOL_ID"), Username=username)
    return next((a["Value"] for a in u["UserAttributes"] if a["Name"] == "email"), None)


# ---------- HTTP ----------

def handle_http(key, base, method, path, query, headers, body):
    """Discovery and OAuth endpoints. Returns (status, headers, body)."""
    jh = {"content-type": "application/json", "cache-control": "no-store"}
    try:
        if method == "GET" and path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            return 200, jh, json.dumps(protected_resource(base))
        if method == "GET" and path == "/.well-known/oauth-protected-resource/mcp/research":
            return 200, jh, json.dumps(protected_resource(base, "/mcp/research"))
        if method == "GET" and path in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
            return 200, jh, json.dumps(as_metadata(base))
        if method == "POST" and path == "/oauth/register":
            return 201, jh, json.dumps(register(json.loads(body or "{}")))
        if method == "GET" and path == "/oauth/authorize":
            return 302, {"location": authorize(key, base, query)}, ""
        if method == "GET" and path == "/oauth/callback":
            return 302, {"location": callback(key, base, query)}, ""
        if method == "POST" and path == "/oauth/token":
            form = dict(urllib.parse.parse_qsl(body or ""))
            return 200, jh, json.dumps(token(base, form))
        return 404, jh, json.dumps({"error": "not_found"})
    except AuthError as e:
        return e.status, jh, json.dumps({"error": e.error, "error_description": e.desc})
    except json.JSONDecodeError:
        return 400, jh, json.dumps({"error": "invalid_request"})
