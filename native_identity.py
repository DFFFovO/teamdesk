"""P8 C2b native model-identity parser (single file).

Reads only WorkBuddy's own session traces under ~/.workbuddy/projects/<encoded-work>/.
A model is reported only when a top-level assistant response in the same cwd+sessionId
round carries both signals in one block. No prompts, credentials, or other projects.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

UNKNOWN = "UNKNOWN"
FREE_MODEL = "workbuddy/hy4flash-free"
FREE_QUOTA_MODEL = "hy4-flash"
SOURCE = "native_trace"
PROVIDER = "workbuddy"

# Canonical UUID: 8-4-4-4-12 hex digits, no other characters.
_UUID_CANONICAL = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _blank():
    return {
        "source": UNKNOWN,
        "verified": False,
        "observed": False,
        "model": UNKNOWN,
        "provider": UNKNOWN,
        "session_id": UNKNOWN,
    }


def _encode_work_dir(work):
    if work is None:
        return None
    text = str(work).strip()
    if not text:
        return None
    match = re.match(r"^([A-Za-z]):", text)
    parts = []
    if match:
        parts.append(match.group(1).lower())
        text = text[2:]
    parts.extend(p for p in re.split(r"[\\/]+", text.lstrip("\\/")) if p)
    return "-".join(parts) if parts else None


def _norm(path):
    return str(path).replace("\\", "/").rstrip("/").lower()


def _load(logs_dir):
    records = []
    for path in sorted(logs_dir.glob("*.jsonl")):
        try:
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(obj, dict):
                        records.append(obj)
        except OSError:
            continue
    return records


def _is_user(rec):
    return rec.get("type") == "message" and rec.get("role") == "user"


def _is_response(rec):
    return rec.get("type") == "function_call" or (
        rec.get("type") == "message" and rec.get("role") == "assistant"
    )


def _same_session(rec, cwd, sid):
    return (
        rec.get("sessionId") == sid
        and isinstance(rec.get("cwd"), str)
        and _norm(rec["cwd"]) == _norm(cwd)
    )


def _user_texts(rec):
    """Only the `text` fields of a top-level user message; never stringify other fields."""
    content = rec.get("content")
    if isinstance(content, str):
        return [content]
    texts = []
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict) or block.get("type") not in ("text", "input_text"):
                continue
            text = block.get("text")
            if isinstance(text, str):
                texts.append(text)
    return texts


def _uuid_token_re(rid):
    # Standalone token: neighbours may not be alphanumeric, hyphen or underscore.
    return re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(rid) + r"(?![A-Za-z0-9_-])")


def _has_uuid_token(texts, rid):
    if not texts:
        return False
    pattern = _uuid_token_re(rid)
    return any(pattern.search(text) for text in texts)


def _quota_model(pd):
    raw = pd.get("rawUsage")
    if not isinstance(raw, dict):
        return None
    quota = raw.get("quota")
    return quota.get("model") if isinstance(quota, dict) else None


def observe_native(agent, work, run_id):
    """Observe this run's native identity from WorkBuddy session traces."""
    result = _blank()
    if agent is None or str(agent).strip().lower() != "workbuddy":
        return result
    if run_id is None:
        return result
    rid = str(run_id).strip()
    if not rid or _UUID_CANONICAL.match(rid) is None:
        return result
    work_norm = _norm(work)
    if not work_norm.endswith("/runs/%s/workspace" % rid.lower()):
        return result
    encoded = _encode_work_dir(work)
    if not encoded:
        return result
    logs_dir = Path.home() / ".workbuddy" / "projects" / encoded
    if not logs_dir.is_dir():
        return result

    records = _load(logs_dir)
    for i, rec in enumerate(records):
        if not _is_user(rec):
            continue
        if not _has_uuid_token(_user_texts(rec), rid):
            continue
        cwd, sid = rec.get("cwd"), rec.get("sessionId")
        if not isinstance(cwd, str) or not isinstance(sid, str) or not sid.strip():
            continue
        if _norm(cwd) != work_norm:
            continue

        # Same round: stop at the next user message in this same session.
        end = i + 1
        while end < len(records) and not (
            _is_user(records[end]) and _same_session(records[end], cwd, sid)
        ):
            end += 1

        result["observed"] = True
        result["source"] = SOURCE
        result["provider"] = PROVIDER
        result["session_id"] = sid

        models = set()
        matched = False
        for row in records[i + 1 : end]:
            if not _same_session(row, cwd, sid) or not _is_response(row):
                continue
            pd = row.get("providerData")
            if not isinstance(pd, dict):
                continue
            model = pd.get("model")
            if isinstance(model, str):
                models.add(model)
            if model == FREE_MODEL and _quota_model(pd) == FREE_QUOTA_MODEL:
                matched = True

        if len(models) == 1 and FREE_MODEL in models and matched:
            result["verified"] = True
            result["model"] = FREE_MODEL
        return result
    return result
