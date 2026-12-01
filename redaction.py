"""持久化和显示前去除常见凭据形态。"""
import re

_CREDENTIAL = re.compile(
    r"(?i)(\b(?:api[-_ ]?key|access[-_ ]?token|authorization|password|secret)\b"
    r"\s*['\"]?\s*[:=]\s*['\"]?\s*(?:bearer\s+)?)[^\s,'\";]+"
)
_TOKEN = re.compile(r"\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|"
                    r"github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})\b")
_URL = re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@")


def redact(text):
    text = _CREDENTIAL.sub(r"\1[已脱敏]", text)
    text = _TOKEN.sub("[已脱敏]", text)
    return _URL.sub(r"\1[已脱敏]@", text)


def redact_value(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value]
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    return value
