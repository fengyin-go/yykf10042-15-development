"""通告更正聚合服务：登记更正配置，动作驱动批量补送与办结。"""
from __future__ import annotations

from typing import Any

from app.domain.workflow import (
    CORRECTION_COMPLETE_ALIASES,
    SEND_ACTION_ALIASES,
    SINGLE_SEND_ACTION_ALIASES,
    workflow,
)
from app.services.base import BaseModuleService


class CorrectionService(BaseModuleService):
    MODULE = "correction"
    ENTITY = "通告更正"
    LIST_FIELDS = [
        "更正编号", "通告编号", "通告代码", "更正类型", "适用航段",
        "有效期起", "有效期止", "有效期限", "发送范围", "待签收船次",
        "已签收船次", "负责人", "附注",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["待发送", "已发送", "已办结", "已撤回"]
    ACTION_RULES = {"提交更正": "待发送", "撤回更正": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回更正"]

    @staticmethod
    def _params(payload: Any) -> dict[str, Any]:
        values = dict(getattr(payload, "values", None) or {})
        remark = getattr(payload, "remark", None)
        if remark and not values.get("remark"):
            values["remark"] = remark
        return values

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        params = self._params(payload)
        if action in SEND_ACTION_ALIASES:
            result = workflow.send({**params, "correction_id": entry_id, "mode": "batch"})
            return (result.get("correction") if result.get("ok") else None), result["message"]
        if action in SINGLE_SEND_ACTION_ALIASES:
            result = workflow.send({**params, "correction_id": entry_id, "mode": "single"})
            return (result.get("correction") if result.get("ok") else None), result["message"]
        if action in CORRECTION_COMPLETE_ALIASES:
            result = workflow.complete_correction(entry_id, params)
            return (result.get("correction") if result.get("ok") else None), result["message"]
        return super().run_action(entry_id, action, payload)
