"""显式状态机转换表与校验（8 状态 Session / Conversation / Run / Artifact / Finalization）。"""

from __future__ import annotations

from reqradar.cognitive_rt.domain.enums import (
    AnalysisSessionStatus as SS,
    ArtifactStatus,
    ConversationStatus as CS,
    FinalizationStatus as FS,
    RunStatus as RS,
)


class StateTransitionError(ValueError):
    code = "STATE_CONFLICT"


SESSION_TRANSITIONS: dict[tuple[str, str], str] = {
    (SS.CREATED, SS.ACTIVE): "初始化完成",
    (SS.CREATED, SS.CANCELLED): "用户取消",
    (SS.ACTIVE, SS.REVIEWABLE): "产物通过质量门禁",
    (SS.REVIEWABLE, SS.ACTIVE): "用户继续分析",
    (SS.ACTIVE, SS.NEEDS_ATTENTION): "分析需要用户处理",
    (SS.NEEDS_ATTENTION, SS.ACTIVE): "用户处理后继续",
    (SS.REVIEWABLE, SS.NEEDS_ATTENTION): "修复预算耗尽",
    (SS.ACTIVE, SS.FINALIZING): "用户触发完成",
    (SS.REVIEWABLE, SS.FINALIZING): "用户触发完成",
    (SS.NEEDS_ATTENTION, SS.FINALIZING): "用户触发完成",
    (SS.FINALIZING, SS.COMPLETED): "固化完成",
    (SS.FINALIZING, SS.FINALIZATION_FAILED): "核心固化阶段失败",
    (SS.FINALIZATION_FAILED, SS.FINALIZING): "重试固化",
    (SS.CREATED, SS.CANCELLED): "用户取消",
    (SS.ACTIVE, SS.CANCELLED): "用户取消",
    (SS.REVIEWABLE, SS.CANCELLED): "用户取消",
    (SS.NEEDS_ATTENTION, SS.CANCELLED): "用户取消",
}

READ_ONLY_SESSION_STATUSES = frozenset({SS.FINALIZING.value, SS.COMPLETED.value})
TERMINAL_SESSION_STATUSES = frozenset({SS.COMPLETED.value, SS.CANCELLED.value})

CONVERSATION_TRANSITIONS = {
    (CS.OPEN, CS.CLOSING): "Session 进入 Finalizing",
    (CS.OPEN, CS.CLOSED): "Session 取消/关闭",
    (CS.CLOSING, CS.CLOSED): "Session 完成",
}

RUN_TRANSITIONS = {
    (RS.PENDING, RS.RUNNING): "执行器领取",
    (RS.PENDING, RS.CANCELLED): "取消",
    (RS.RUNNING, RS.SUCCESS): "成功",
    (RS.RUNNING, RS.PARTIAL): "预算耗尽/部分完成",
    (RS.RUNNING, RS.FAILED): "失败",
    (RS.RUNNING, RS.CANCELLED): "取消",
    (RS.RUNNING, RS.WAITING_USER): "需要用户输入",
    (RS.WAITING_USER, RS.RUNNING): "收到 SessionInput",
    (RS.WAITING_USER, RS.PENDING): "收到 SessionInput 重新排队",
    (RS.WAITING_USER, RS.CANCELLED): "取消",
}

ARTIFACT_TRANSITIONS = {
    (ArtifactStatus.ACTIVE, ArtifactStatus.FROZEN): "Finalization 冻结",
}
FINALIZATION_TRANSITIONS = {
    (FS.PENDING, FS.RUNNING): "执行器领取",
    (FS.RUNNING, FS.SUCCEEDED): "全部核心阶段成功",
    (FS.RUNNING, FS.FAILED): "核心阶段失败",
    (FS.FAILED, FS.RUNNING): "重试",
}


def _val(v) -> str:
    return v.value if hasattr(v, "value") else str(v)


def can_transition(current, target, table: dict) -> bool:
    cur, tgt = _val(current), _val(target)
    return cur == tgt or (cur, tgt) in table


def assert_transition(current, target, table: dict, *, entity: str) -> None:
    cur, tgt = _val(current), _val(target)
    if cur == tgt:
        return
    if (cur, tgt) not in table:
        raise StateTransitionError(f"{entity} 非法状态转换: {cur} -> {tgt}")


def is_session_read_only(status) -> bool:
    return _val(status) in READ_ONLY_SESSION_STATUSES


def assert_session_writable(status, *, action: str = "写入") -> None:
    if _val(status) in READ_ONLY_SESSION_STATUSES:
        err = StateTransitionError(f"Session 处于 {_val(status)}，拒绝{action}")
        err.code = "SESSION_READ_ONLY"  # type: ignore[attr-defined]
        raise err
