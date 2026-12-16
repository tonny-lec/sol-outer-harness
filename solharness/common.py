"""Small, bounded primitives shared across the CLI and the execution boundary."""
import hashlib
import json
import math
import re
import time


class Problem(Exception):
    """Safe, user-facing error. Do not construct from a child process's output."""


def require(ok, message):
    if not ok:
        raise Problem(message)


def now():
    return round(time.time(), 3)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def as_bytes(obj):
    return encode(obj).encode("utf-8")


def digest(obj):
    return hashlib.sha256(as_bytes(obj)).hexdigest()


def decode(raw):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "duplicate JSON field")
        return result

    def invalid(_):
        raise Problem("invalid JSON number")

    def finite(value):
        result = float(value)
        require(math.isfinite(result), "invalid JSON number")
        return result

    try:
        return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid, parse_float=finite)
    except (ValueError, RecursionError, UnicodeError, TypeError) as exc:
        raise Problem("invalid JSON") from exc


def fields(obj, *, required=(), optional=()):
    require(isinstance(obj, dict), "expected an object")
    require(set(required) <= obj.keys(), "missing field: " + ", ".join(sorted(set(required) - obj.keys())))
    require(not obj.keys() - set(required) - set(optional), "unknown field in object")


def array(obj, maximum=64, *, minimum=0):
    require(isinstance(obj, list) and minimum <= len(obj) <= maximum, "invalid array length or type")
    return obj


def number(n, lo, hi, label):
    require(type(n) is int and lo <= n <= hi, f"{label} must be an integer between {lo} and {hi}")
    return n


def ident(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value),
            "invalid identifier")
    return text(value, 64)


# A last line of defence, not a general secret or personal-data classifier.
SENSITIVE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{16,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}|(?:authorization\s*:\s*)?bearer\s+[A-Za-z0-9._=-]{12,}"
    r"""|(?:api[_-]?key|secret|token|password)\s*[=:]\s*['"]?[^\s'"<>]{8,}"""
    r"|://[^/\s:@]+:[^/\s@]+@", re.I)


def text(value, limit=4096):
    require(isinstance(value, str) and value.strip(), "expected non-empty text")
    require(not re.search(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]", value.replace("\r", "")),
            "invalid control character in text")
    require(len(value.encode()) <= limit, f"text exceeds {limit} bytes")
    require(not SENSITIVE.search(value), "possible credential in input or output")
    return value


def relative(value):
    text(value, 1024)
    require(not any(p.casefold() in ("", ".", "..", ".git") for p in value.split("/"))
            and not any(ch in value for ch in ("\\", "\r", "\n", "\t")), "unsafe relative path")
    return value
