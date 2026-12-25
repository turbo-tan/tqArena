"""Shared helpers for secret redaction, child-process environment scrubbing, and IP/loopback canonicalization."""
import ipaddress
import os
import re
from urllib.parse import urlsplit

SECRET_ENV = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|COOKIE|AUTH", re.I)
ARENA_ENV = re.compile(r"^TQ_(?:ARENA|AGENTD)_", re.I)
GIT_AUTH_ENV = re.compile(r"^(?:GH_TOKEN|GITHUB_TOKEN|GIT_ASKPASS|SSH_AUTH_SOCK|GCM_.*)$", re.I)

_URL_RE = re.compile(r"\bhttps?://[^\s<>\"']+", re.I)
_URL_PARAM_RE = re.compile(r"([?&](?:[\w-]*(?:key|token|secret|auth|password|code))=)[^&#\s]+", re.I)
_URL_USERINFO_RE = re.compile(r"^(https?://)([^/@\s]+)@", re.I)
_AUTH_HDR_RE = re.compile(r"\b(Bearer|Basic)\s+[^\s,;\"']+", re.I)
_API_HDR_RE = re.compile(r"\b(x-api-key\s*:\s*)[^\s,;\"']+", re.I)
_JSON_SECRET_RE = re.compile(
    r"""(["'][\w-]*(?:access[_-]?token|api[_-]?key|authorization|credential|password|secret|token)["']\s*:\s*["'])[^"']*(["'])""",
    re.I,
)
_KV_SECRET_RE = re.compile(
    r"""((?<![\w-])[\w-]*(?:access[_-]?token|api[_-]?key|authorization|credential|password|secret|token)\b\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)""",
    re.I,
)
_TOKEN_PREFIX_RE = re.compile(r"\b(?:sk-[A-Za-z0-9][A-Za-z0-9_-]{7,}|gh[pou]_[A-Za-z0-9_]{8,}|tqa_[A-Za-z0-9_-]{12,}|tqan_[A-Za-z0-9_-]{12,})\b")


def _redact_url(match):
    url = match.group(0)
    url = _URL_USERINFO_RE.sub(r"\1[REDACTED]@", url)
    return _URL_PARAM_RE.sub(r"\1[REDACTED]", url)


def redact_secrets(text, extra=(), placeholder="[key]"):
    """Scrub explicit secrets, URL credentials/query secrets, bearer headers, compound secret fields, and known token prefixes."""
    value = str(text or "")
    for secret in extra:
        if secret and len(str(secret)) >= 6:
            value = value.replace(str(secret), placeholder)
    value = _URL_RE.sub(_redact_url, value)
    value = _AUTH_HDR_RE.sub(r"\1 [REDACTED]", value)
    value = _API_HDR_RE.sub(r"\1[REDACTED]", value)
    value = _JSON_SECRET_RE.sub(r"\1[REDACTED]\2", value)
    value = _KV_SECRET_RE.sub(r"\1[REDACTED]", value)
    value = _TOKEN_PREFIX_RE.sub("[REDACTED]", value)
    return value


def scrub_subprocess_env(env=None, *, keep_git_auth=False):
    """Copy an environment without tqArena/agentd secrets or credential variables; keep SSH_AUTH_SOCK (no secret, signatures only)."""
    src = os.environ if env is None else env
    out = {}
    for k, v in src.items():
        if ARENA_ENV.search(k):
            continue
        if k != "SSH_AUTH_SOCK" and SECRET_ENV.search(k) and not (keep_git_auth and GIT_AUTH_ENV.match(k)):
            continue
        out[k] = v
    return out


def parse_ip(host):
    """Parse a host or literal address (stripping brackets, port, %zone, and unwrapping ::ffff: IPv4-mapped IPv6)."""
    raw = (host or "").strip()
    if not raw:
        return None
    if raw.startswith("["):
        if "]" not in raw:
            return None
        raw = raw[1:].split("]", 1)[0]
    elif raw.count(":") == 1:
        raw = raw.split(":", 1)[0]
    raw = raw.split("%", 1)[0].rstrip(".")
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return None
    return ip.ipv4_mapped if ip.version == 6 and ip.ipv4_mapped else ip


def is_canonical_loopback(host):
    """True for localhost or any loopback IP (including IPv4-mapped ::ffff:127.x and uncompressed ::1)."""
    raw = (host or "").strip().lower()
    if raw.startswith("[") and "]" in raw:
        raw = raw[1:].split("]", 1)[0]
    elif raw.count(":") == 1:
        raw = raw.split(":", 1)[0]
    raw = raw.rstrip(".")
    if raw == "localhost":
        return True
    ip = parse_ip(raw)
    return bool(ip and ip.is_loopback)
