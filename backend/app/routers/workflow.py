"""通告更正补送工作流专用接口。

通用资源接口（``/api/{module}`` 与 ``/api/{module}/{id}/actions``）同样
可用；本路由提供按业务动作命名的、报文更宽松的端点，返回完整工作流结果
（范围命中/排除、送达单、核查结论等），方便船务工作台与验收脚本驱动。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Query
from fastapi.responses import JSONResponse

from app.domain.workflow import workflow

router = APIRouter(tags=["通告更正补送工作流"])


def _not_found(message: str) -> JSONResponse:
    return JSONResponse(status_code=404, content={"ok": False, "message": message})


@router.get("/api/correction/state")
def correction_state() -> dict[str, Any]:
    """一次性返回工作流全部对象与汇总，供工作台渲染与场景核对。"""
    return workflow.state()


@router.post("/api/correction/scope-preview")
def scope_preview(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """只读预览补送范围：哪些船次命中、哪些因时间/航段/船名被排除。"""
    return workflow.scope_preview(body)


@router.post("/api/correction/send")
def send_correction(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """通告更正发送（批量补送或单笔）。

    报文字段全部可选且支持中文别名，例如：
    ``{"notice_code":"H8","适用航段":"X6","有效期限":"08:00-10:00"}``
    或 ``{"notice_id":3}`` / ``{"correction_id":1,"voyage_id":5}``。
    """
    return workflow.send(body)


@router.post("/api/correction/batch-send")
def batch_send(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.send({**body, "mode": "batch"})


@router.post("/api/correction/single-send")
def single_send(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.send({**body, "mode": "single"})


@router.get("/api/correction/deliveries")
def list_delivery_orders(
    status: str | None = Query(default=None),
    ship: str | None = Query(default=None),
    voyage_no: str | None = Query(default=None),
    notice_code: str | None = Query(default=None),
    correction_id: int | None = Query(default=None),
) -> dict[str, Any]:
    items = workflow.list_deliveries(
        status=status, ship=ship, voyage_no=voyage_no,
        notice_code=notice_code, correction_id=correction_id,
    )
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/api/correction/deliveries/{delivery_id}")
def get_delivery_order(delivery_id: int) -> dict[str, Any]:
    delivery = workflow.get_delivery(delivery_id)
    if delivery is None:
        return _not_found(f"船次通告送达单 {delivery_id} 不存在")
    return {"ok": True, "delivery": delivery, "entry": delivery}


@router.post("/api/correction/deliveries/{delivery_id}/sign")
def sign_delivery_order(delivery_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """船务人员办理确认签收；已签收时幂等返回原回执，不重开。"""
    return workflow.sign_delivery(delivery_id, body, via_detour=False)


@router.post("/api/correction/deliveries/{delivery_id}/confirm")
def confirm_delivery_order(delivery_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.sign_delivery(delivery_id, body, via_detour=False)


@router.post("/api/correction/deliveries/{delivery_id}/detour-confirm")
def detour_confirm_via_delivery(delivery_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """用船次通告送达单办理改道确认：签收 + 接受改道 + 回写待办。"""
    return workflow.sign_delivery(delivery_id, body, via_detour=True)


@router.post("/api/correction/deliveries/{delivery_id}/route-change-confirm")
def route_change_confirm_via_delivery(delivery_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.sign_delivery(delivery_id, body, via_detour=True)


@router.get("/api/correction/detours")
def list_detours() -> dict[str, Any]:
    return {"ok": True, "items": workflow.state()["detours"]}


@router.post("/api/correction/detours")
def create_detour(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.create_detour(body)


@router.post("/api/correction/detours/{detour_id}/confirm")
def confirm_detour(detour_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """旧改单确认：改道变为已接受，原 X6 待办仍可继续。"""
    return workflow.confirm_detour(detour_id, body)


@router.post("/api/correction/detours/{detour_id}/cancel")
def cancel_detour(detour_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """取消已合法办成（已接受）的原改道，并实际撤销原 X6 办理资格。"""
    return workflow.cancel_detour(detour_id, body)


@router.get("/api/correction/slots")
def list_slots() -> dict[str, Any]:
    state = workflow.state()
    return {"ok": True, "items": state["slots"]}


@router.post("/api/correction/slots/apply")
def apply_x8_slot(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """申请 X8 备用通行时段；更正未办结也可先占。"""
    return workflow.apply_slot(body)


@router.get("/api/correction/slots/{slot_id}/eligibility")
def slot_eligibility(slot_id: int) -> dict[str, Any]:
    result = workflow.check_slot(slot_id)
    if not result.get("ok"):
        return _not_found(result["message"])
    return result


@router.post("/api/correction/slots/{slot_id}/check")
def slot_check(slot_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """现场核查：已接受改道是否可使用该时段，还是仍需等 X6 资格撤销。"""
    return workflow.check_slot(slot_id, body)


@router.post("/api/correction/slots/{slot_id}/pass")
def slot_pass(slot_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """核查通过后放行；条件不满足返回 ok=false 与阻断原因。"""
    return workflow.pass_slot(slot_id, body)


@router.post("/api/correction/slots/{slot_id}/release")
def slot_release(slot_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.release_slot(slot_id, body)


@router.get("/api/correction/todos")
def list_todos() -> dict[str, Any]:
    return {"ok": True, "items": workflow.state()["todos"]}


@router.post("/api/correction/todos/{todo_id}/continue")
def todo_continue(todo_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.continue_todo(todo_id, body)


@router.post("/api/correction/todos/{todo_id}/complete")
def todo_complete(todo_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.complete_todo(todo_id, body)


@router.post("/api/correction/todos/{todo_id}/revoke-x6")
def todo_revoke_x6(todo_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """直接实际撤销原 X6 办理资格（现场通行闸门的最后条件）。"""
    return workflow.revoke_x6_todo(todo_id, body)


# 面向既有资源风格的便捷别名：对通告/船次直接发起更正发送。
@router.post("/api/notice/{notice_id}/correction-send")
def notice_correction_send(notice_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.send({**body, "notice_id": notice_id})


@router.post("/api/notice/{notice_id}/batch-resend")
def notice_batch_resend(notice_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.send({**body, "notice_id": notice_id, "mode": "batch"})


@router.post("/api/vessel/{vessel_id}/correction-send")
def vessel_correction_send(vessel_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return workflow.send({**body, "voyage_id": vessel_id, "mode": "single"})
