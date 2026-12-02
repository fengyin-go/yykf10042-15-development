"""通告待办服务：送达结果回写台账，原 X6 待办可继续办理或实际撤销资格。"""
from __future__ import annotations

from typing import Any

from app.domain.workflow import (
    TODO_COMPLETE_ALIASES,
    TODO_CONTINUE_ALIASES,
    TODO_REVOKE_X6_ALIASES,
    workflow,
)
from app.services.base import BaseModuleService


class NoticeTodoService(BaseModuleService):
    MODULE = "todo"
    ENTITY = "通告待办"
    LIST_FIELDS = [
        "待办编号", "待办类型", "标题", "通告编号", "船舶名称", "航次号", "航段",
        "关联类型", "关联单号", "负责人", "资格状态", "结果", "附注",
    ]
    REQUIRED_FIELDS = ["标题"]
    STATUS_ORDER = ["待处理", "处理中", "已完成", "已撤销"]
    ACTION_RULES = {
        "继续办理": "处理中",
        "完成待办": "已完成",
        "撤销X6资格": "已撤销",
    }
    NEGATIVE_ACTIONS = ["撤销X6资格"]

    @staticmethod
    def _params(payload: Any) -> dict[str, Any]:
        values = dict(getattr(payload, "values", None) or {})
        remark = getattr(payload, "remark", None)
        if remark and not values.get("remark"):
            values["remark"] = remark
        return values

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        params = self._params(payload)
        if action in TODO_CONTINUE_ALIASES:
            result = workflow.continue_todo(entry_id, params)
            return (result.get("todo") if result.get("ok") else None), result["message"]
        if action in TODO_COMPLETE_ALIASES:
            result = workflow.complete_todo(entry_id, params)
            return (result.get("todo") if result.get("ok") else None), result["message"]
        if action in TODO_REVOKE_X6_ALIASES:
            result = workflow.revoke_x6_todo(entry_id, params)
            return (result.get("todo") if result.get("ok") else None), result["message"]
        return super().run_action(entry_id, action, payload)
