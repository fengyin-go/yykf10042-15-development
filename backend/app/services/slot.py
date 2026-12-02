"""X8 备用通行时段服务：申请即先占；现场核查改道接受与 X6 资格撤销双条件。"""
from __future__ import annotations

from typing import Any

from app.domain.workflow import (
    SLOT_APPLY_ALIASES,
    SLOT_CHECK_ALIASES,
    SLOT_PASS_ALIASES,
    SLOT_RELEASE_ALIASES,
    SLOT_RESERVED,
    workflow,
)
from app.services.base import BaseModuleService


class SlotService(BaseModuleService):
    MODULE = "slot"
    ENTITY = "X8备用通行时段"
    LIST_FIELDS = [
        "时段编号", "航段", "开始时间", "结束时间", "日期", "船舶名称", "航次号",
        "关联改道单", "关联送达单", "申请人", "负责人", "附注",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["待申请", SLOT_RESERVED, "已通行", "已释放"]
    ACTION_RULES = {
        "申请时段": SLOT_RESERVED,
        "放行通行": "已通行",
        "释放时段": "已释放",
    }

    @staticmethod
    def _params(payload: Any) -> dict[str, Any]:
        values = dict(getattr(payload, "values", None) or {})
        remark = getattr(payload, "remark", None)
        if remark and not values.get("remark"):
            values["remark"] = remark
        return values

    def create_entry(self, values: dict[str, Any]):
        # 登记时段等同申请：工作流会直接置为「已占用」并做同船次幂等。
        # 直接覆盖 create_entry 以使用工作流自身的事务边界。
        result = workflow.apply_slot(values)
        if not result.get("ok"):
            return None, [str(result.get("message", "时段申请失败"))]
        return result["slot"], []

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        params = self._params(payload)
        if action in SLOT_APPLY_ALIASES:
            result = workflow.apply_slot({**params, "slot_id": entry_id})
            return (result.get("slot") if result.get("ok") else None), result["message"]
        if action in SLOT_CHECK_ALIASES:
            result = workflow.check_slot(entry_id, params)
            # 核查动作本身始终成功，回执里带 eligibility 判定。
            return (result.get("slot") if result.get("ok") else None), result["message"]
        if action in SLOT_PASS_ALIASES:
            result = workflow.pass_slot(entry_id, params)
            # 闸门不通过时按通用约定返回 entry=None -> ActionResult.ok=False。
            return (result.get("slot") if result.get("ok") else None), result["message"]
        if action in SLOT_RELEASE_ALIASES:
            result = workflow.release_slot(entry_id, params)
            return (result.get("slot") if result.get("ok") else None), result["message"]
        return super().run_action(entry_id, action, payload)
