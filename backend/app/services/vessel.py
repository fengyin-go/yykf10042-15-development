"""船舶轨迹领域服务：轨迹记录即「船次」。

轨迹已有 ``轨迹时间`` 与 ``途经航段``，是通告更正补送范围判定的数据源；
同船名的两次航行是两条独立轨迹记录，送达单按轨迹 id 分别保存。

除基础确认/撤回动作外，支持直接对某一船次发起通告更正发送
（动作「发送更正」等），默认按 H8→X6 规则解析更正范围。
"""
from __future__ import annotations

from typing import Any

from app.domain.workflow import SEND_ACTION_ALIASES, SINGLE_SEND_ACTION_ALIASES, workflow
from app.services.base import BaseModuleService


class VesselService(BaseModuleService):
    MODULE = "vessel"
    ENTITY = "船舶轨迹"
    OPERATION_TERM = "确认轨迹"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "船舶名称", "航次号", "轨迹时间", "途经航段", "航速节数",
        "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["船舶名称", "轨迹时间", "途经航段"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认轨迹": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    @staticmethod
    def _action_params(payload: Any) -> dict[str, Any]:
        values = dict(getattr(payload, "values", None) or {})
        remark = getattr(payload, "remark", None)
        if remark and not values.get("remark"):
            values["remark"] = remark
        return values

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        params = self._action_params(payload)
        if action in SEND_ACTION_ALIASES or action in SINGLE_SEND_ACTION_ALIASES:
            mode = "single" if action in SINGLE_SEND_ACTION_ALIASES else params.get("mode", "single")
            result = workflow.send({**params, "voyage_id": entry_id, "mode": mode})
            if not result.get("ok"):
                return None, result["message"]
            # 动作回执回带本次生成/去重的送达单，便于调用方直接核对。
            deliveries = result.get("deliveries") or []
            return (deliveries[0] if deliveries else self.get_entry(entry_id)), result["message"]
        return super().run_action(entry_id, action, payload)
