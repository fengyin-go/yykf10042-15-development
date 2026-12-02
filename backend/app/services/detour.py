"""改道单服务：旧改单确认（改道被接受）与合法办成后的取消（联动撤销 X6 资格）。"""
from __future__ import annotations

from typing import Any

from app.domain.workflow import (
    DETOUR_CANCEL_ALIASES,
    DETOUR_CONFIRM_ALIASES,
    workflow,
)
from app.services.base import BaseModuleService


class DetourService(BaseModuleService):
    MODULE = "detour"
    ENTITY = "改道单"
    LIST_FIELDS = [
        "改道单号", "船舶名称", "航次号", "原航段", "改道航段",
        "关联通告编号", "关联送达单", "改道原因", "办理人", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["船舶名称", "原航段"]
    STATUS_ORDER = ["待确认", "已接受", "已取消"]
    ACTION_RULES = {
        "确认改道": "已接受",
        "确认": "已接受",
        "取消改道": "已取消",
    }
    NEGATIVE_ACTIONS = ["取消改道"]

    @staticmethod
    def _params(payload: Any) -> dict[str, Any]:
        values = dict(getattr(payload, "values", None) or {})
        remark = getattr(payload, "remark", None)
        if remark and not values.get("remark"):
            values["remark"] = remark
        return values

    def create_entry(self, values: dict[str, Any]):
        # 通用登记直接走工作流（工作流自带跨模块事务），避免在外层
        # store.edit 事务内再开写事务造成 SQLite 锁等待。
        result = workflow.create_detour(values)
        if not result.get("ok"):
            return None, [str(result.get("message", "改道单登记失败"))]
        return result["detour"], []

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        params = self._params(payload)
        if action in DETOUR_CONFIRM_ALIASES:
            result = workflow.confirm_detour(entry_id, params)
            return (result.get("detour") if result.get("ok") else None), result["message"]
        if action in DETOUR_CANCEL_ALIASES:
            result = workflow.cancel_detour(entry_id, params)
            return (result.get("detour") if result.get("ok") else None), result["message"]
        return super().run_action(entry_id, action, payload)
