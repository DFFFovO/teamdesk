"""从派工原因和执行记录决定会话沿用方式。"""
from dataclasses import dataclass
from uuid import UUID

REASONS = frozenset({"initial", "continue", "answer", "quota_reset", "rework", "retry", "reassigned"})


@dataclass(frozen=True)
class SessionDecision:
    mode: str
    session: str
    reason: str


def decide(reason, *, session="", agent="", model="", previous_agent="", previous_model="",
           can_resume=False, resume_count=0, max_resumes=2):
    if reason not in REASONS:
        raise ValueError("未知派工原因")
    if reason == "initial":
        return SessionDecision("new", "", reason)
    if reason in {"continue", "quota_reset"} and can_resume and agent == previous_agent and model == previous_model:
        if type(resume_count) is int and type(max_resumes) is int and 0 <= resume_count < max_resumes:
            try:
                native_session = UUID(session)
            except (AttributeError, ValueError, TypeError):
                pass
            else:
                if native_session.int:
                    return SessionDecision("resume", str(native_session), reason)
    return SessionDecision("rebuild", "", reason)
