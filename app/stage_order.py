"""V1 版阶段的固定顺序，用于判断「后退 / 重开」并给前端提示。"""

from __future__ import annotations

STAGE_ORDER = ("discovery", "proposal", "negotiation", "won", "lost")
CLOSED_STAGES = ("won", "lost")


def order_index(stage: str | None) -> int | None:
    try:
        return STAGE_ORDER.index(stage)  # type: ignore[arg-type]
    except ValueError:
        return None


def change_kind(old_stage: str | None, new_stage: str | None) -> str:
    """给变更动作起名：create/stage_change/back/reopen/close。

    - reopen：从 won/lost 回到在谈阶段（重开）；
    - back：在谈阶段之间往回走（如 negotiation → proposal）；
    - close：进入 won/lost。
    """

    if old_stage is None:
        return "create"
    old_idx, new_idx = order_index(old_stage), order_index(new_stage)
    if old_stage in CLOSED_STAGES and new_stage not in CLOSED_STAGES:
        return "reopen"
    if new_stage in CLOSED_STAGES:
        return "close"
    if old_idx is not None and new_idx is not None and new_idx < old_idx:
        return "back"
    return "stage_change"
