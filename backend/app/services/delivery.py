"""船次通告送达单服务：按航次保留送达回执，办理签收或凭单改道确认。"""
from __future__ import annotations

from typing import Any

from app.domain.workflow import (
    DETOUR_CONFIRM_ACTION_ALIASES,
    SIGN_ACTION_ALIASES,
    workflow,
)
from app.services.base import BaseModuleService


class DeliveryService(BaseModuleService):
    MODULE = "delivery"
    ENTITY = "船次通告送达单"
    LIST_FIELDS = [
        "送达单号", "通告编号", "更正编号", "船舶名称", "航次号", "轨迹编号",
        "途经航段", "通过时间", "有效期范围", "适用航段", "送达方式",
        "签收人", "签收时间", "签收回执号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["待签收", "已签收"]
    ACTION_RULES = {
        "确认签收": "已签收",
        "签收": "已签收",
        "改道确认": "已签收",
    }

    @staticmethod
    def _params(payload: Any) -> dict[str, Any]:
        values = dict(getattr(payload, "values", None) or {})
        remark = getattr(payload, "remark", None)
        if remark and not values.get("remark"):
            values["remark"] = remark
        return values

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        params = self._params(payload)
        if action in DETOUR_CONFIRM_ACTION_ALIASES:
            result = workflow.sign_delivery(entry_id, params, via_detour=True)
            return (result.get("delivery") if result.get("ok") else None), result["message"]
        if action in SIGN_ACTION_ALIASES:
            result = workflow.sign_delivery(entry_id, params, via_detour=False)
            return (result.get("delivery") if result.get("ok") else None), result["message"]
        return super().run_action(entry_id, action, payload)
