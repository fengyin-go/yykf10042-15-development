"""航行通告领域服务：基础登记/状态流转复用基类，通告更正补送委派工作流。

通用资源接口 ``POST /api/notice/{id}/actions`` 支持题面动作
「批量补送通告更正」「发送更正」等：以该通告（如 H8，适用航段 X6、
有效期 08:00-10:00）为更正聚合，按范围扫描船舶轨迹并生成船次送达单。
"""
from __future__ import annotations

from typing import Any

from app.domain.workflow import (
    CORRECTION_COMPLETE_ALIASES,
    SEND_ACTION_ALIASES,
    SINGLE_SEND_ACTION_ALIASES,
    workflow,
)
from app.services.base import BaseModuleService


class NoticeService(BaseModuleService):
    MODULE = "notice"
    ENTITY = "航行通告"
    OPERATION_TERM = "确认通告"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "通告编号", "发布单位", "发布时间", "有效期限", "适用航段",
        "有效期起", "有效期止", "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["通告编号", "发布单位", "发布时间"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认通告": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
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
        if action in SEND_ACTION_ALIASES:
            result = workflow.send({**params, "notice_id": entry_id, "mode": params.get("mode", "batch")})
            if not result.get("ok"):
                return None, result["message"]
            return result.get("correction"), result["message"]
        if action in SINGLE_SEND_ACTION_ALIASES:
            result = workflow.send({**params, "notice_id": entry_id, "mode": "single"})
            if not result.get("ok"):
                return None, result["message"]
            return result.get("correction"), result["message"]
        if action in CORRECTION_COMPLETE_ALIASES:
            # 通告本身不一定是 correction 聚合；优先按 notice 找到更正再办结。
            state = workflow.state()
            corr = next((c for c in state["corrections"]
                         if str(c.get("notice_id")) == str(entry_id)
                         or c.get("通告编号") == self.get_entry(entry_id).get("通告编号")), None)
            if corr is None:
                return None, "该通告尚未生成通告更正聚合，无法办结"
            result = workflow.complete_correction(int(corr["id"]), params)
            return (result.get("correction") if result.get("ok") else None), result["message"]
        return super().run_action(entry_id, action, payload)
