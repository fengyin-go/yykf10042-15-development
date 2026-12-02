"""通告更正补送工作流引擎。

覆盖题面的全部业务规则：

1. 按「有效期 + 适用航段（H8→X6）」从船舶轨迹（船次）中圈定补送范围，
   范围外（如 07:50、非 X6 航段）不生成待签收送达单；
2. 批量补送与单笔更正并发提交时，以 (更正聚合, 船次轨迹) 为幂等键，
   同一船次只保留一张船次通告送达单；
3. 同船名的两次航行按轨迹记录分别保存送达单；
4. 重复提交已签收船次时只保留原送达回执，签收状态与签收时间不重开；
5. 送达单可办理确认签收，并把送达结果回写到通告待办；
   送达单也可直接办理改道确认，联动改道单与船舶轨迹；
6. 更正未办结时即可申请 X8 备用通行时段（先占）；
7. 现场通行核查要求「改道已接受」且「原 X6 办理资格已实际撤销」；
8. 已合法办成（已接受）的原改道可以取消，取消即实际撤销原 X6 资格；
   原 X6 待办在 X8 申请与改道确认并发时仍保持可继续办理。

所有跨模块写操作都在 ``store.edit_modules`` 的单个 SQLite 写事务内完成，
``BEGIN IMMEDIATE`` 串行化并发提交，配合幂等键保证不重单、不丢回写。
"""
from __future__ import annotations

from typing import Any

from app.domain.rules import (
    NOTICE_SCOPE_RULES,
    SEGMENT_TO_NOTICE,
    SHIP_FIELDS,
    SIGNER_FIELDS,
    START_FIELDS,
    END_FIELDS,
    WINDOW_FIELDS,
    SEGMENT_FIELDS,
    VOYAGE_NO_FIELDS,
    field_value,
    next_id,
    normalize_code,
    normalize_segment,
    now_text,
    parse_clock,
    parse_window,
)
from app.store import store

# 状态常量（与各服务 STATUS_ORDER 保持一致）。
DELIVERY_PENDING = "待签收"
DELIVERY_SIGNED = "已签收"
DETOUR_PENDING = "待确认"
DETOUR_ACCEPTED = "已接受"
DETOUR_CANCELLED = "已取消"
SLOT_DRAFT = "待申请"
SLOT_RESERVED = "已占用"
SLOT_PASSED = "已通行"
SLOT_RELEASED = "已释放"
TODO_PENDING = "待处理"
TODO_PROCESSING = "处理中"
TODO_DONE = "已完成"
TODO_REVOKED = "已撤销"
CORRECTION_DRAFT = "待发送"
CORRECTION_SENT = "已发送"
CORRECTION_DONE = "已办结"

WORKFLOW_MODULES = [
    "correction", "delivery", "detour", "slot", "todo", "notice", "vessel", "voyage",
]

SEND_ACTION_ALIASES = {
    "批量补送", "批量补送通告更正", "通告更正批量补送", "补送通告更正",
    "批量补送更正", "发送通告更正", "发送更正", "更正发送", "批量发送更正",
    "补送", "通告更正发送", "发送H8", "发送 H8",
}
SINGLE_SEND_ACTION_ALIASES = {
    "单笔补送", "单笔发送更正", "发送单笔更正", "单笔更正发送", "单笔更正",
}
SIGN_ACTION_ALIASES = {
    "确认签收", "签收", "确认送达", "办理确认", "确认", "确认回执", "签收确认",
}
DETOUR_CONFIRM_ACTION_ALIASES = {
    "改道确认", "办理改道确认", "确认改道", "改道确认签收",
}
DETOUR_CONFIRM_ALIASES = {
    "确认改道", "确认", "旧改单确认", "接受改道", "确认旧改单", "确认原改道",
}
DETOUR_CANCEL_ALIASES = {"取消改道", "取消", "撤销改道", "取消原改道"}
SLOT_APPLY_ALIASES = {"申请时段", "申请备用时段", "占用时段", "申请", "申请X8时段"}
SLOT_CHECK_ALIASES = {"现场核查", "核查", "通行核查", "现场查核", "现场检查"}
SLOT_PASS_ALIASES = {"放行通行", "确认通行", "使用时段", "放行", "通行", "启用时段"}
SLOT_RELEASE_ALIASES = {"释放时段", "取消占用", "释放", "放弃时段"}
TODO_CONTINUE_ALIASES = {"继续办理", "办理", "处理", "继续", "处理待办"}
TODO_COMPLETE_ALIASES = {"完成待办", "办结", "完成", "办结待办"}
TODO_REVOKE_X6_ALIASES = {
    "撤销X6资格", "撤销X6办理资格", "撤销资格", "撤销原X6办理资格",
    "撤销X6", "撤销", "撤销待办",
}
CORRECTION_COMPLETE_ALIASES = {"办结更正", "办结", "更正办结", "完成更正"}


def normalize_payload(body: Any) -> dict[str, Any]:
    """兼容 ``{...flat}`` 与通用资源接口的 ``{"values": {...}}`` 两种报文。"""
    if not isinstance(body, dict):
        return {}
    payload = dict(body)
    values = payload.get("values")
    if isinstance(values, dict):
        merged = dict(values)
        for key, value in payload.items():
            if key != "values" and key not in merged:
                merged[key] = value
        payload = merged
    return payload


def _by_id(rows: list[dict[str, Any]], entry_id: Any) -> dict[str, Any] | None:
    try:
        target = int(entry_id)
    except (TypeError, ValueError):
        return None
    return next((row for row in rows if int(row.get("id", 0) or 0) == target), None)


def _first_text(payload: dict[str, Any], fields: list[str]) -> str:
    for key in fields:
        value = payload.get(key)
        if value is not None and str(value).strip() and str(value).strip().lower() != "none":
            return str(value).strip()
    return ""


def _event(kind: str, by: str = "船务人员", detail: str = "") -> dict[str, str]:
    return {"at": now_text(), "type": kind, "by": by, "detail": detail}


def _ship_key(name: Any) -> str:
    return str(name or "").strip()


class Workflow:
    """无状态外观：状态全部落在 store 的各模块记录里。"""

    # ------------------------------------------------------------------ 读取
    def state(self) -> dict[str, Any]:
        deliveries = store.rows("delivery")
        slots = store.rows("slot")
        todos = store.rows("todo")
        detours = store.rows("detour")
        return {
            "ok": True,
            "rules": NOTICE_SCOPE_RULES,
            "corrections": store.rows("correction"),
            "notices": store.rows("notice"),
            "voyages": store.rows("vessel"),
            "delivery_orders": deliveries,
            "deliveries": deliveries,
            "detours": detours,
            "slots": slots,
            "todos": todos,
            "summary": {
                "voyage_count": len(store.rows("vessel")),
                "correction_count": len(store.rows("correction")),
                "delivery_total": len(deliveries),
                "delivery_pending": sum(1 for d in deliveries if d.get("status") == DELIVERY_PENDING),
                "delivery_signed": sum(1 for d in deliveries if d.get("status") == DELIVERY_SIGNED),
                "pending_delivery_numbers": [
                    d.get("送达单号") for d in deliveries if d.get("status") == DELIVERY_PENDING
                ],
                "detour_accepted": sum(1 for d in detours if d.get("status") == DETOUR_ACCEPTED),
                "detour_cancelled": sum(1 for d in detours if d.get("status") == DETOUR_CANCELLED),
                "slot_reserved": sum(1 for s in slots if s.get("status") == SLOT_RESERVED),
                "slot_passed": sum(1 for s in slots if s.get("status") == SLOT_PASSED),
                "x6_revoked": any(
                    t.get("资格状态") == "已撤销" or t.get("status") == TODO_REVOKED
                    for t in todos if "X6" in str(t.get("待办类型", "")) + str(t.get("航段", "")) + str(t.get("标题", ""))
                ),
            },
        }

    def list_deliveries(
        self,
        *,
        status: str | None = None,
        ship: str | None = None,
        voyage_no: str | None = None,
        notice_code: str | None = None,
        correction_id: int | None = None,
    ) -> list[dict[str, Any]]:
        rows = store.rows("delivery")
        if status:
            rows = [d for d in rows if d.get("status") == status]
        if ship:
            rows = [d for d in rows if str(d.get("船舶名称", "")) == str(ship).strip()]
        if voyage_no:
            rows = [d for d in rows if str(d.get("航次号", "")) == str(voyage_no).strip()]
        if notice_code:
            code = normalize_code(notice_code)
            rows = [d for d in rows if normalize_code(d.get("通告代码") or d.get("通告编号")) == code]
        if correction_id is not None:
            rows = [d for d in rows if int(d.get("correction_id", -1) or -1) == int(correction_id)]
        return rows

    def get_delivery(self, delivery_id: int) -> dict[str, Any] | None:
        return _by_id(store.rows("delivery"), delivery_id)

    def get_slot(self, slot_id: int) -> dict[str, Any] | None:
        return _by_id(store.rows("slot"), slot_id)

    # ------------------------------------------------------------- 范围解析
    def _resolve_correction(
        self, payload: dict[str, Any], snap: dict[str, list[dict[str, Any]]]
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        corrections = snap["correction"]
        notices = snap["notice"]
        corr: dict[str, Any] | None = None

        cid = payload.get("correction_id") or payload.get("correction_pk")
        if cid not in (None, ""):
            corr = _by_id(corrections, cid)

        notice: dict[str, Any] | None = None
        nid = payload.get("notice_id") or payload.get("notice_pk")
        if nid not in (None, ""):
            notice = _by_id(notices, nid)
        if corr is None and notice is not None:
            corr = next(
                (c for c in corrections
                 if str(c.get("notice_id")) == str(notice.get("id"))
                 or (c.get("通告编号") and c.get("通告编号") == notice.get("通告编号"))),
                None,
            )

        code = _first_text(payload, ["notice_code", "code", "通告代码", "通告编号"])
        code = normalize_code(code) if code else ""
        if not code and notice is not None:
            code = normalize_code(notice.get("通告编号") or notice.get("通告代码"))
        if corr is None and code:
            corr = next(
                (c for c in corrections
                 if normalize_code(c.get("通告代码") or c.get("通告编号")) == code),
                None,
            )
            if notice is None:
                notice = next(
                    (n for n in notices if normalize_code(n.get("通告编号")) == code), None)

        if corr is None:
            # 题面主场景固定围绕 H8；若库中已登记 H8 通告/更正则优先复用。
            h8_notice = next(
                (n for n in notices if normalize_code(n.get("通告编号")) == "H8"), None)
            h8_corr = next(
                (c for c in corrections
                 if normalize_code(c.get("通告代码") or c.get("通告编号")) == "H8"), None)
            if h8_corr is not None:
                corr = h8_corr
                notice = notice or h8_notice
            else:
                if code not in NOTICE_SCOPE_RULES and h8_notice is not None:
                    code = "H8"
                    notice = h8_notice
                elif not code:
                    code = "H8"
                new_id = next_id(corrections)
                owner = _first_text(payload, ["负责人", "operator"]) or "船务人员"
                corr = {
                    "id": new_id,
                    "status": CORRECTION_DRAFT,
                    "pending": True,
                    "abnormal": False,
                    "更正编号": payload.get("更正编号") or f"CORR-{code}-{new_id:04d}",
                    "通告编号": payload.get("通告编号") or code,
                    "通告代码": code,
                    "更正类型": "通告更正",
                    "notice_id": notice["id"] if notice is not None else (int(nid) if str(nid).isdigit() else None),
                    "负责人": owner,
                    "附注": payload.get("remark") or payload.get("附注") or "",
                    "created_at": now_text(),
                    "events": [_event("created", by=owner, detail="通告更正聚合按发送请求自动登记")],
                }
                corrections.append(corr)
        return corr, notice

    def _compute_scope(
        self,
        payload: dict[str, Any],
        corr: dict[str, Any],
        notice: dict[str, Any] | None,
    ) -> dict[str, Any]:
        segment = (
            _first_text(payload, SEGMENT_FIELDS)
            or field_value(corr, SEGMENT_FIELDS)
            or field_value(notice, SEGMENT_FIELDS)
        )
        segment = normalize_segment(segment)

        start = (
            _first_text(payload, START_FIELDS)
            or field_value(corr, START_FIELDS)
            or field_value(notice, START_FIELDS)
        )
        end = (
            _first_text(payload, END_FIELDS)
            or field_value(corr, END_FIELDS)
            or field_value(notice, END_FIELDS)
        )
        window_text = (
            _first_text(payload, WINDOW_FIELDS)
            or field_value(corr, WINDOW_FIELDS)
            or field_value(notice, WINDOW_FIELDS)
        )
        window = parse_window(start=start or None, end=end or None, text=window_text or None)

        code = normalize_code(
            corr.get("通告代码") or corr.get("通告编号")
            or _first_text(payload, ["notice_code", "code", "通告代码", "通告编号"])
        )
        if not segment and code in NOTICE_SCOPE_RULES:
            segment = NOTICE_SCOPE_RULES[code]["segment"]
        if not segment:
            # 最后兜底：从更正/通告全文里找 X 开头的航段代码。
            for record in (corr, notice):
                if not record:
                    continue
                for value in record.values():
                    token = normalize_segment(value)
                    if token and token[0] == "X" and token[1:2].isdigit():
                        segment = token
                        break
                if segment:
                    break

        # 把解析出的规范范围回写到更正聚合，便于列表与现场核查展示。
        if segment:
            corr["适用航段"] = segment
        if window.raw:
            corr["有效期限"] = window.raw
        if window.start_min is not None:
            corr["有效期起"] = f"{window.start_min // 60:02d}:{window.start_min % 60:02d}"
        if window.end_min is not None:
            corr["有效期止"] = f"{window.end_min // 60:02d}:{window.end_min % 60:02d}"
        corr["发送范围"] = f"有效期{window.raw or '未识别'}内通过{segment or '未指定'}航段的航次"
        return {
            "segment": segment,
            "start_min": window.start_min,
            "end_min": window.end_min,
            "date": window.date,
            "raw": window.raw,
            "code": code or "H8",
        }

    def _voyage_views(self, snap: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        views: list[dict[str, Any]] = []
        for source in ("vessel", "voyage"):
            for row in snap.get(source, []):
                clock = parse_clock(row.get("轨迹时间") or row.get("时间") or row.get("通过时间"))
                segment = normalize_segment(
                    field_value(row, SEGMENT_FIELDS) or row.get("途经航段")
                )
                if not segment:
                    for value in row.values():
                        token = normalize_segment(value)
                        if token and token[0] == "X" and token[1:2].isdigit():
                            segment = token
                            break
                views.append({
                    "source": source,
                    "row": row,
                    "id": int(row.get("id", 0) or 0),
                    "ship": field_value(row, SHIP_FIELDS) or str(row.get("船舶名称") or ""),
                    "voyage_no": field_value(row, VOYAGE_NO_FIELDS),
                    "segment": segment,
                    "clock": clock,
                    "raw_time": str(row.get("轨迹时间") or row.get("时间") or row.get("通过时间") or ""),
                })
        return views

    def _match_voyage(
        self, view: dict[str, Any], scope: dict[str, Any], ship_filter: str
    ) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        if ship_filter and view["ship"].strip() != ship_filter.strip():
            reasons.append(f"船舶名称「{view['ship']}」不在指定船名「{ship_filter}」范围内")
        if scope["segment"] and view["segment"] != scope["segment"]:
            reasons.append(f"途经航段 {view['segment'] or '未识别'} 不是适用航段 {scope['segment']}")
        window = parse_window(
            start=f"{scope['start_min'] // 60:02d}:{scope['start_min'] % 60:02d}" if scope["start_min"] is not None else None,
            end=f"{scope['end_min'] // 60:02d}:{scope['end_min'] % 60:02d}" if scope["end_min"] is not None else None,
            text=scope["raw"] or None,
            date=scope["date"],
        )
        ok_time, time_reason = window.contains(view["clock"])
        if not ok_time:
            reasons.append(time_reason)
        return (not reasons), reasons

    # ------------------------------------------------------------- 发送/补送
    def scope_preview(self, body: dict[str, Any]) -> dict[str, Any]:
        """只读预览：计算某更正/范围会命中哪些船次、排除哪些。"""
        payload = normalize_payload(body)
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            corr, notice = self._resolve_correction(payload, snap)
            scope = self._compute_scope(payload, corr, notice)
            ship_filter = _first_text(payload, SHIP_FIELDS)
            matched, excluded = self._classify(payload, snap, scope, ship_filter)
            return {
                "ok": True,
                "scope": scope,
                "matched": matched,
                "excluded": excluded,
                "matched_count": len(matched),
                "excluded_count": len(excluded),
            }

    def _classify(
        self,
        payload: dict[str, Any],
        snap: dict[str, list[dict[str, Any]]],
        scope: dict[str, Any],
        ship_filter: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        only_id = payload.get("voyage_id") or payload.get("vessel_id") or payload.get("轨迹id")
        only_no = _first_text(payload, VOYAGE_NO_FIELDS)
        matched: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        for view in self._voyage_views(snap):
            if only_id not in (None, ""):
                try:
                    if int(only_id) != view["id"]:
                        continue
                except (TypeError, ValueError):
                    pass
            if only_no and view["voyage_no"] and view["voyage_no"] != only_no:
                continue
            ok, reasons = self._match_voyage(view, scope, ship_filter)
            ref = {
                "voyage_id": view["id"],
                "source": view["source"],
                "ship_name": view["ship"],
                "voyage_no": view["voyage_no"] or f"第{view['id']}船次",
                "segment": view["segment"],
                "pass_time": view["raw_time"],
            }
            if ok:
                matched.append(ref)
            else:
                excluded.append({**ref, "reasons": reasons})
        return matched, excluded

    def send(self, body: dict[str, Any]) -> dict[str, Any]:
        payload = normalize_payload(body)
        operator = _first_text(payload, ["operator", "signer", "办理人"]) or "船务人员"
        mode = str(payload.get("mode") or ("single" if (
            payload.get("voyage_id") or payload.get("vessel_id") or payload.get("轨迹id")
        ) else "batch")).strip().lower()

        with store.edit_modules(WORKFLOW_MODULES) as snap:
            corr, notice = self._resolve_correction(payload, snap)
            scope = self._compute_scope(payload, corr, notice)
            ship_filter = _first_text(payload, SHIP_FIELDS)
            matched_refs, excluded = self._classify(payload, snap, scope, ship_filter)

            deliveries = snap["delivery"]
            todos = snap["todo"]
            detours = snap["detour"]
            created: list[dict[str, Any]] = []
            deduped: list[dict[str, Any]] = []
            kept_signed: list[dict[str, Any]] = []

            for ref in matched_refs:
                view = next(
                    v for v in self._voyage_views(snap)
                    if v["source"] == ref["source"] and v["id"] == ref["voyage_id"]
                )
                dedup_key = f"{corr['id']}::{ref['source']}v{ref['voyage_id']}"
                existing = next((d for d in deliveries if d.get("dedup_key") == dedup_key), None)
                if existing is not None:
                    existing["send_count"] = int(existing.get("send_count", 1) or 1) + 1
                    existing.setdefault("events", []).append(_event(
                        "resent", by=operator,
                        detail=f"重复提交{scope['code']}更正发送，保留原送达单 {existing.get('送达单号')}",
                    ))
                    deduped.append(existing)
                    if existing.get("status") == DELIVERY_SIGNED:
                        kept_signed.append(existing)
                    continue

                detour = self._find_detour_for_voyage(detours, view, scope)
                delivery = self._build_delivery(
                    deliveries, corr, scope, view, mode=mode, operator=operator,
                    payload=payload, detour=detour,
                )
                deliveries.append(delivery)
                created.append(delivery)

                todo = self._ensure_todo(
                    todos,
                    dedup_key=f"todo-delivery-{delivery['id']}",
                    todo_type="通告送达",
                    title=f"{scope['code']}通告更正送达：{delivery['船舶名称']} {delivery['航次号']}",
                    code=scope["code"],
                    ship=delivery["船舶名称"],
                    voyage_no=delivery["航次号"],
                    segment=delivery["途经航段"],
                    ref_type="delivery",
                    ref_id=delivery["id"],
                    ref_no=delivery["送达单号"],
                    owner=delivery["负责人"],
                    detail=f"待{('批量补送' if mode == 'batch' else '单笔发送')}的通告更正签收",
                )
                delivery["todo_id"] = todo["id"]

            # 更正级待办（办理进度锚点；办结前允许先占 X8 时段）。
            corr_todo = self._ensure_todo(
                todos,
                dedup_key=f"todo-correction-{corr['id']}",
                todo_type="通告更正办理",
                title=f"{scope['code']} 通告更正办理（{scope['raw'] or '有效期'} / {scope['segment'] or '适用航段'}）",
                code=scope["code"],
                ship=ship_filter,
                voyage_no="",
                segment=scope["segment"],
                ref_type="correction",
                ref_id=corr["id"],
                ref_no=corr.get("更正编号", ""),
                owner=corr.get("负责人") or operator,
                detail="按适用范围批量补送船次通告送达单",
            )
            corr["todo_id"] = corr_todo["id"]
            corr["status"] = CORRECTION_SENT
            corr["pending"] = True
            corr["last_sent_at"] = now_text()
            corr["scope_summary"] = corr.get("发送范围", "")
            corr.setdefault("events", []).append(_event(
                "sent", by=operator,
                detail=(f"{'批量补送' if mode == 'batch' else '单笔更正发送'}：命中 {len(matched_refs)} 船次，"
                        f"新建送达单 {len(created)}，去重保留 {len(deduped)}，范围外 {len(excluded)}"),
            ))

            involved = created + deduped
            pending_now = [d for d in deliveries
                           if d.get("correction_id") == corr["id"] and d.get("status") == DELIVERY_PENDING]
            signed_now = [d for d in deliveries
                          if d.get("correction_id") == corr["id"] and d.get("status") == DELIVERY_SIGNED]
            corr["待签收船次"] = len(pending_now)
            corr["已签收船次"] = len(signed_now)

            message = (
                f"通告更正 {scope['code']} 发送完成：适用范围内 {len(matched_refs)} 个船次；"
                f"新建待签收送达单 {len(created)} 张；重复提交保留原送达单 {len(deduped)} 张"
                + (f"（其中已签收回执 {len(kept_signed)} 张未重开）" if kept_signed else "")
                + f"；范围外排除 {len(excluded)} 笔。"
            )
            return {
                "ok": True,
                "message": message,
                "mode": mode,
                "correction": corr,
                "scope": scope,
                "matched": matched_refs,
                "excluded": excluded,
                "deliveries": involved,
                "created_ids": [d["id"] for d in created],
                "deduped_ids": [d["id"] for d in deduped],
                "kept_signed_ids": [d["id"] for d in kept_signed],
                "pending": pending_now,
                "summary": {
                    "matched": len(matched_refs),
                    "created": len(created),
                    "deduped": len(deduped),
                    "kept_signed": len(kept_signed),
                    "excluded": len(excluded),
                    "pending_total": len(pending_now),
                    "signed_total": len(signed_now),
                },
            }

    def _build_delivery(
        self,
        deliveries: list[dict[str, Any]],
        corr: dict[str, Any],
        scope: dict[str, Any],
        view: dict[str, Any],
        *,
        mode: str,
        operator: str,
        payload: dict[str, Any],
        detour: dict[str, Any] | None,
    ) -> dict[str, Any]:
        did = next_id(deliveries)
        code = scope["code"] or normalize_code(corr.get("通告代码") or corr.get("通告编号")) or "H8"
        ship = view["ship"] or f"未知船-{view['id']}"
        voyage_no = view["voyage_no"] or f"第{view['id']}航次"
        ts = now_text()
        return {
            "id": did,
            "status": DELIVERY_PENDING,
            "pending": True,
            "abnormal": False,
            "送达单号": f"SD-{code}-V{view['id']}-{did:04d}",
            "通告编号": corr.get("通告编号") or code,
            "通告代码": code,
            "更正编号": corr.get("更正编号"),
            "correction_id": corr["id"],
            "notice_id": corr.get("notice_id"),
            "船舶名称": ship,
            "航次号": voyage_no,
            "航次别名": view["voyage_no"],
            "轨迹来源": view["source"],
            "轨迹编号": view["row"].get("登记编号") or f"{view['source'].upper()}-{view['id']}",
            "voyage_id": view["id"],
            "途经航段": view["segment"] or scope["segment"],
            "通过时间": view["raw_time"],
            "通过时刻": view["clock"].raw,
            "有效期范围": scope["raw"],
            "适用航段": scope["segment"],
            "送达方式": "单笔更正发送" if mode == "single" else "通告更正批量补送",
            "签收人": None,
            "签收时间": None,
            "签收回执号": None,
            "负责人": _first_text(payload, ["负责人"]) or corr.get("负责人") or operator,
            "附注": payload.get("remark") or "",
            "dedup_key": f"{corr['id']}::{view['source']}v{view['id']}",
            "send_count": 1,
            "first_sent_at": ts,
            "last_sent_at": ts,
            "detour_id": detour["id"] if detour is not None else None,
            "todo_id": None,
            "writeback": None,
            "events": [_event(
                "sent", by=operator,
                detail=f"按有效期 {scope['raw'] or '未识别'} 与适用航段 {scope['segment'] or '未指定'} 范围发送，状态待签收",
            )],
        }

    # ------------------------------------------------------------- 待办台账
    def _ensure_todo(
        self,
        todos: list[dict[str, Any]],
        *,
        dedup_key: str,
        todo_type: str,
        title: str,
        code: str,
        ship: str,
        voyage_no: str,
        segment: str,
        ref_type: str,
        ref_id: int,
        ref_no: str,
        owner: str,
        detail: str,
        status: str = TODO_PENDING,
        qualification: str | None = None,
    ) -> dict[str, Any]:
        existing = next((t for t in todos if t.get("dedup_key") == dedup_key), None)
        if existing is not None:
            return existing
        tid = next_id(todos)
        todo = {
            "id": tid,
            "status": status,
            "pending": status in (TODO_PENDING, TODO_PROCESSING),
            "abnormal": False,
            "待办编号": f"TODO-{tid:04d}",
            "待办类型": todo_type,
            "标题": title,
            "通告编号": code,
            "船舶名称": ship,
            "航次号": voyage_no,
            "航段": segment,
            "关联类型": ref_type,
            "关联ID": ref_id,
            "关联单号": ref_no,
            "负责人": owner or "船务人员",
            "结果": None,
            "dedup_key": dedup_key,
            "资格状态": qualification,
            "附注": detail,
            "created_at": now_text(),
            "events": [_event("created", by=owner or "船务人员", detail=detail)],
        }
        todos.append(todo)
        return todo

    @staticmethod
    def _is_x6_qualification(t: dict[str, Any]) -> bool:
        """只有真正的「X6 办理资格」台账才算资格待办。

        注意：船次送达待办也带 ``航段=X6``，不能仅凭文本含 X6 就归类，
        否则会把已完成的送达回执待办误当成 X6 资格去撤销。
        """
        ttype = str(t.get("待办类型", "") or "")
        title = str(t.get("标题", "") or "")
        if "X6" in ttype and ("资格" in ttype or "办理" in ttype):
            return True
        if "办理资格" in (ttype + title) and normalize_segment(t.get("航段")) == "X6":
            return True
        if t.get("资格状态") in ("有效", "已撤销") and normalize_segment(t.get("航段")) == "X6":
            return True
        return False

    def _find_x6_todo(self, todos: list[dict[str, Any]], detour: dict[str, Any] | None = None,
                      ship: str = "", voyage_no: str = "") -> dict[str, Any] | None:
        if detour is not None:
            linked = next((t for t in todos
                           if t.get("关联类型") == "detour"
                           and int(t.get("关联ID", -1) or -1) == int(detour["id"])), None)
            if linked is not None and self._is_x6_qualification(linked):
                return linked
        candidates = [t for t in todos if self._is_x6_qualification(t)]
        if ship:
            same_ship = [t for t in candidates if str(t.get("船舶名称", "") or "") == ship]
            if voyage_no:
                same_voyage = [t for t in same_ship
                               if str(t.get("航次号", "") or "") == voyage_no]
                if same_voyage:
                    return same_voyage[0]
                # X6 资格按「船 + 航次」分别建立：同船不同航次的待办绝不能复用。
                return None
            if same_ship:
                return same_ship[0]
        # 没有船/航次上下文且没有显式改道关联时，不允许跨航次抓 candidates[0]。
        return None

    def _ensure_x6_todo(self, snap: dict[str, list[dict[str, Any]]], detour: dict[str, Any],
                        *, operator: str = "船务人员") -> dict[str, Any]:
        todos = snap["todo"]
        existing = self._find_x6_todo(
            todos, detour,
            ship=str(detour.get("船舶名称", "") or ""),
            voyage_no=str(detour.get("航次号", "") or ""),
        )
        if existing is not None:
            # 显式挂到本改道单，后续取消/撤销才能精确回写同一条资格待办。
            existing["关联类型"] = "detour"
            existing["关联ID"] = detour["id"]
            existing["关联单号"] = detour.get("改道单号", "")
            if not existing.get("资格状态"):
                existing["资格状态"] = "有效"
            return existing
        return self._ensure_todo(
            todos,
            dedup_key=f"todo-x6-qualification-detour-{detour['id']}",
            todo_type="X6办理资格",
            title=f"办理 {detour.get('船舶名称','')} {detour.get('航次号','')} 原 X6 航段通行资格",
            code=str(detour.get("关联通告编号") or "H8"),
            ship=str(detour.get("船舶名称", "")),
            voyage_no=str(detour.get("航次号", "")),
            segment="X6",
            ref_type="detour",
            ref_id=detour["id"],
            ref_no=detour.get("改道单号", ""),
            owner=detour.get("办理人") or detour.get("负责人") or operator,
            detail="旧改单确认后，原 X6 办理资格在实际撤销前仍可继续办理",
            qualification="有效",
        )

    # ------------------------------------------------------------- 签收/改道
    def sign_delivery(self, delivery_id: int, body: dict[str, Any] | None = None,
                      *, via_detour: bool = False) -> dict[str, Any]:
        payload = normalize_payload(body or {})
        operator = _first_text(payload, SIGNER_FIELDS) or "船务人员"
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            delivery = _by_id(snap["delivery"], delivery_id)
            if delivery is None:
                return {"ok": False, "message": f"船次通告送达单 {delivery_id} 不存在"}
            if delivery.get("status") == DELIVERY_SIGNED:
                # 已签收：重复办理只返回原回执，绝不重开签收。
                return {
                    "ok": True,
                    "replayed": True,
                    "message": (f"送达单 {delivery.get('送达单号')} 原已签收（回执 {delivery.get('签收回执号')}，"
                                f"签收时间 {delivery.get('签收时间')}），原有送达回执继续有效，签收未重开。"),
                    "delivery": delivery,
                }

            ts = now_text()
            signer = _first_text(payload, SIGNER_FIELDS) or payload.get("signer") or operator
            delivery["status"] = DELIVERY_SIGNED
            delivery["pending"] = False
            delivery["签收人"] = signer
            delivery["签收时间"] = ts
            delivery["签收回执号"] = f"QS-{int(delivery['id']):04d}"
            delivery["events"].append(_event("signed", by=signer, detail="船务人员办理确认，生成送达回执"))

            todo = _by_id(snap["todo"], delivery.get("todo_id")) if delivery.get("todo_id") else None
            if todo is None:
                todo = next((t for t in snap["todo"] if t.get("dedup_key") == f"todo-delivery-{delivery['id']}"), None)
            writeback = None
            if todo is not None:
                todo["status"] = TODO_DONE
                todo["pending"] = False
                todo["完成时间"] = ts
                todo["结果"] = (f"送达结果回写：{delivery.get('送达单号')} 已于 {ts} 由 {signer} 签收"
                               f"（回执 {delivery['签收回执号']}）")
                todo.setdefault("events", []).append(_event("done", by=signer, detail=todo["结果"]))
                writeback = {"todo_id": todo["id"], "todo_no": todo.get("待办编号"),
                             "status": TODO_DONE, "at": ts, "result": todo["结果"]}
            delivery["writeback"] = writeback

            vessel = _by_id(snap["vessel"], delivery.get("voyage_id")) if delivery.get("轨迹来源", "vessel") == "vessel" else None
            if vessel is not None:
                vessel["送达确认状态"] = DELIVERY_SIGNED
                vessel["签收时间"] = ts

            detour = None
            if via_detour or payload.get("confirm_detour"):
                detour = self._find_detour_for_voyage(
                    snap["detour"], {
                        "ship": delivery.get("船舶名称", ""),
                        "voyage_no": delivery.get("航次号", ""),
                        "id": delivery.get("voyage_id"),
                        "source": delivery.get("轨迹来源", "vessel"),
                        "row": vessel or {},
                        "segment": delivery.get("途经航段"),
                        "clock": parse_clock(delivery.get("通过时间")),
                        "raw_time": delivery.get("通过时间"),
                    }, {"segment": delivery.get("适用航段") or "X6", "code": delivery.get("通告代码") or "H8"})
                if detour is None:
                    detour = self._build_detour(
                        snap["detour"],
                        {
                            "船舶名称": delivery.get("船舶名称"),
                            "航次号": delivery.get("航次号"),
                            "voyage_id": delivery.get("voyage_id"),
                            "原航段": delivery.get("途经航段") or "X6",
                            "改道航段": payload.get("detour_segment") or "X8",
                            "关联通告编号": delivery.get("通告代码") or "H8",
                            "关联送达单": delivery.get("送达单号"),
                            "改道原因": "经船次通告送达单办理改道确认",
                            "办理人": signer,
                        },
                        status=DETOUR_PENDING, operator=signer,
                    )
                    snap["detour"].append(detour)
                # 统一确认接受：内部会建立/精确关联本航次的 X6 资格待办。
                self._accept_detour(detour, snap, operator=signer,
                                    detail="通过船次通告送达单办理改道确认")
                delivery["detour_id"] = detour["id"]
                if vessel is not None:
                    vessel["改道确认状态"] = DETOUR_ACCEPTED
                    vessel["改道航段"] = detour.get("改道航段") or "X8"
                    vessel["改道确认时间"] = detour.get("accepted_at") or ts

            corr = _by_id(snap["correction"], delivery.get("correction_id"))
            if corr is not None:
                corr_deliveries = [d for d in snap["delivery"] if d.get("correction_id") == corr["id"]]
                corr["待签收船次"] = sum(1 for d in corr_deliveries if d.get("status") == DELIVERY_PENDING)
                corr["已签收船次"] = sum(1 for d in corr_deliveries if d.get("status") == DELIVERY_SIGNED)

            message = f"送达单 {delivery['送达单号']} 已签收，送达结果已回写通告待办"
            if via_detour or payload.get("confirm_detour"):
                message += "，并已凭送达单完成改道确认"
            return {"ok": True, "message": message, "delivery": delivery,
                    "todo": todo, "detour": detour, "writeback": writeback}

    # ------------------------------------------------------------- 改道单
    def _find_detour_for_voyage(
        self, detours: list[dict[str, Any]], view: dict[str, Any], scope: dict[str, Any]
    ) -> dict[str, Any] | None:
        ship = str(view.get("ship") or "").strip()
        voyage_no = str(view.get("voyage_no") or "").strip()
        for detour in detours:
            if detour.get("status") == DETOUR_CANCELLED:
                continue
            same_ship = not ship or str(detour.get("船舶名称", "")).strip() == ship
            det_vid = detour.get("voyage_id")
            view_vid = view.get("id")
            vid_match = False
            try:
                # 只有双方都带正整数轨迹 id 时才用 id 匹配，避免缺省 -1 互配。
                if det_vid not in (None, "") and view_vid not in (None, "", -1):
                    vid_match = int(det_vid) == int(view_vid)
            except (TypeError, ValueError):
                vid_match = False
            same_voyage = (
                not voyage_no
                or str(detour.get("航次号", "")).strip() == voyage_no
                or vid_match
            )
            if same_ship and same_voyage:
                return detour
        # 退一步：按关联送达单/通告+原航段匹配。
        code = scope.get("code") or "H8"
        return next(
            (d for d in detours
             if d.get("status") != DETOUR_CANCELLED
             and normalize_code(d.get("关联通告编号")) == normalize_code(code)
             and normalize_segment(d.get("原航段")) == normalize_segment(scope.get("segment") or "X6")),
            None,
        )

    def _build_detour(
        self,
        detours: list[dict[str, Any]],
        payload: dict[str, Any],
        *,
        status: str = DETOUR_PENDING,
        operator: str = "船务人员",
    ) -> dict[str, Any]:
        did = next_id(detours)
        ts = now_text()
        detour = {
            "id": did,
            "status": status,
            "pending": status in (DETOUR_PENDING,),
            "abnormal": False,
            "改道单号": payload.get("改道单号") or f"GD-{did:04d}",
            "船舶名称": _first_text(payload, SHIP_FIELDS) or payload.get("船舶名称") or "",
            "航次号": _first_text(payload, VOYAGE_NO_FIELDS) or payload.get("航次号") or "",
            "voyage_id": payload.get("voyage_id"),
            "原航段": normalize_segment(payload.get("原航段") or payload.get("from_segment") or "X6"),
            "改道航段": normalize_segment(payload.get("改道航段") or payload.get("to_segment") or "X8"),
            "关联通告编号": payload.get("关联通告编号") or payload.get("notice_code") or "H8",
            "关联送达单": payload.get("关联送达单") or "",
            "关联送达ID": payload.get("delivery_id"),
            "改道原因": payload.get("改道原因") or payload.get("原因") or "H8 限制 X6，按通告更正改道",
            "办理人": payload.get("办理人") or payload.get("operator") or operator,
            "负责人": payload.get("负责人") or operator,
            "附注": payload.get("附注") or payload.get("remark") or "",
            "created_at": ts,
            "events": [_event("created", by=operator, detail="改道单登记")],
        }
        if status == DETOUR_ACCEPTED:
            detour["accepted_at"] = ts
            detour["events"].append(_event("accepted", by=detour["办理人"], detail="改道已确认接受（合法办成）"))
        return detour

    def create_detour(self, body: dict[str, Any]) -> dict[str, Any]:
        payload = normalize_payload(body)
        operator = _first_text(payload, ["operator", "办理人"]) or "船务人员"
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            detour = self._build_detour(snap["detour"], payload, operator=operator)
            snap["detour"].append(detour)
            return {"ok": True, "message": f"改道单 {detour['改道单号']} 已登记，状态待确认", "detour": detour}

    def _accept_detour(self, detour: dict[str, Any], snap: dict[str, list[dict[str, Any]]],
                       *, operator: str = "船务人员", detail: str = "旧改单确认，改道被接受") -> None:
        if detour.get("status") == DETOUR_ACCEPTED:
            return
        detour["status"] = DETOUR_ACCEPTED
        detour["pending"] = False
        detour["accepted_at"] = now_text()
        detour.setdefault("events", []).append(_event("accepted", by=operator, detail=detail))
        self._ensure_x6_todo(snap, detour, operator=operator)
        # 联动送达单与轨迹。
        for delivery in snap["delivery"]:
            if int(delivery.get("detour_id", -1) or -1) == int(detour["id"]):
                delivery["detour_id"] = detour["id"]
        vessel = _by_id(snap["vessel"], detour.get("voyage_id")) if detour.get("voyage_id") else None
        if vessel is not None:
            vessel["改道确认状态"] = DETOUR_ACCEPTED
            vessel["改道航段"] = detour.get("改道航段") or "X8"
            vessel["改道确认时间"] = detour["accepted_at"]

    def confirm_detour(self, detour_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = normalize_payload(body or {})
        operator = _first_text(payload, ["operator", "办理人", "确认人"]) or "船务人员"
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            detour = _by_id(snap["detour"], detour_id)
            if detour is None:
                return {"ok": False, "message": f"改道单 {detour_id} 不存在"}
            if detour.get("status") == DETOUR_CANCELLED:
                return {"ok": False, "message": f"改道单 {detour.get('改道单号')} 已取消，不能再确认"}
            if detour.get("status") == DETOUR_ACCEPTED:
                return {"ok": True, "replayed": True,
                        "message": f"改道单 {detour.get('改道单号')} 已处于已接受状态，确认不重复生效",
                        "detour": detour}
            self._accept_detour(detour, snap, operator=operator)
            x6_todo = self._find_x6_todo(
                snap["todo"], detour,
                ship=str(detour.get("船舶名称", "") or ""),
                voyage_no=str(detour.get("航次号", "") or ""),
            )
            return {"ok": True,
                    "message": f"旧改单 {detour['改道单号']} 已确认（改道已接受）；原 X6 待办仍可继续办理，"
                               f"X6 办理资格在实际撤销前保持有效。",
                    "detour": detour,
                    "x6_todo": x6_todo}

    def cancel_detour(self, detour_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = normalize_payload(body or {})
        operator = _first_text(payload, ["operator", "办理人"]) or "船务人员"
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            detour = _by_id(snap["detour"], detour_id)
            if detour is None:
                return {"ok": False, "message": f"改道单 {detour_id} 不存在"}
            if detour.get("status") == DETOUR_CANCELLED:
                return {"ok": True, "replayed": True,
                        "message": f"改道单 {detour.get('改道单号')} 已是已取消状态，原 X6 资格撤销保持有效",
                        "detour": detour,
                        "x6_todo": self._find_x6_todo(
                            snap["todo"], detour,
                            ship=str(detour.get("船舶名称", "") or ""),
                            voyage_no=str(detour.get("航次号", "") or ""))}
            if detour.get("status") != DETOUR_ACCEPTED:
                return {"ok": False,
                        "message": f"改道单 {detour.get('改道单号')} 当前为「{detour.get('status')}」，"
                                   f"只有已合法办成（已接受）的原改道才能办理取消。",
                        "detour": detour}
            ts = now_text()
            detour["status"] = DETOUR_CANCELLED
            detour["pending"] = False
            detour["cancelled_at"] = ts
            detour["取消原因"] = payload.get("reason") or payload.get("remark") or "已合法办成的原改道办理取消"
            detour.setdefault("events", []).append(_event("cancelled", by=operator, detail=detour["取消原因"]))

            x6 = self._find_x6_todo(
                snap["todo"], detour,
                ship=str(detour.get("船舶名称", "") or ""),
                voyage_no=str(detour.get("航次号", "") or ""),
            )
            if x6 is None:
                x6 = self._ensure_x6_todo(snap, detour, operator=operator)
            x6["status"] = TODO_REVOKED
            x6["pending"] = False
            x6["资格状态"] = "已撤销"
            x6["撤销时间"] = ts
            x6["结果"] = f"原改道 {detour['改道单号']} 合法取消，原 X6 办理资格已于 {ts} 实际撤销"
            x6.setdefault("events", []).append(_event("revoked", by=operator, detail=x6["结果"]))

            return {"ok": True,
                    "message": f"原改道 {detour['改道单号']} 已取消；原 X6 办理资格已实际撤销，"
                               f"关联 X8 备用时段通过现场核查后即可使用。",
                    "detour": detour, "x6_todo": x6}

    # ------------------------------------------------------------- X8 时段
    def _slot_window_default(self, snap: dict[str, list[dict[str, Any]]],
                             payload: dict[str, Any]) -> tuple[str, str]:
        code = normalize_code(_first_text(payload, ["notice_code", "code", "通告编号"])) or "H8"
        corr = next((c for c in snap["correction"]
                     if normalize_code(c.get("通告代码") or c.get("通告编号")) == code), None)
        source = corr or next((n for n in snap["notice"]
                               if normalize_code(n.get("通告编号")) == code), None)
        if source:
            start = field_value(source, START_FIELDS)
            end = field_value(source, END_FIELDS)
            text = field_value(source, WINDOW_FIELDS)
            win = parse_window(start=start or None, end=end or None, text=text or None)
            if win.start_min is not None and win.end_min is not None:
                return (f"{win.start_min // 60:02d}:{win.start_min % 60:02d}",
                        f"{win.end_min // 60:02d}:{win.end_min % 60:02d}")
        return "", ""

    def apply_slot(self, body: dict[str, Any]) -> dict[str, Any]:
        payload = normalize_payload(body)
        operator = _first_text(payload, ["operator", "申请人"]) or "船务员"
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            slots = snap["slot"]
            existing_slot = _by_id(slots, payload.get("slot_id")) if payload.get("slot_id") else None
            segment = normalize_segment(
                _first_text(payload, ["航段", "segment", "备用航段"]) or payload.get("segment") or "X8"
            ) or "X8"
            ship = _first_text(payload, SHIP_FIELDS) or payload.get("船舶名称") or ""
            voyage_no = _first_text(payload, VOYAGE_NO_FIELDS) or payload.get("航次号") or ""
            voyage_id = payload.get("voyage_id") or payload.get("vessel_id")
            start = _first_text(payload, ["开始时间", "时段开始", "start_time", "start"])
            end = _first_text(payload, ["结束时间", "时段结束", "end_time", "end"])
            if not start and not end:
                start, end = self._slot_window_default(snap, payload)

            if existing_slot is not None:
                slot = existing_slot
                if slot.get("status") == SLOT_DRAFT:
                    slot["status"] = SLOT_RESERVED
                    slot["pending"] = False
                    slot["reserved_at"] = now_text()
                    slot.setdefault("events", []).append(_event("reserved", by=operator, detail="申请 X8 备用通行时段并先占"))
                for key, value in [("航段", segment), ("船舶名称", ship), ("航次号", voyage_no),
                                   ("开始时间", start), ("结束时间", end)]:
                    if value:
                        slot[key] = value
            else:
                dedup_key = f"slot::{ship}::{voyage_id or voyage_no}::{segment}::{start}-{end}"
                slot = next((s for s in slots if s.get("dedup_key") == dedup_key
                              and s.get("status") in (SLOT_RESERVED, SLOT_PASSED)), None)
                if slot is not None:
                    return {"ok": True, "replayed": True,
                            "message": f"该船次已占用 {segment} 备用时段 {slot.get('时段编号')}，保留原占用记录",
                            "slot": slot, "eligibility": self.evaluate_slot(slot, snap=snap)}
                sid = next_id(slots)
                detour = self._find_detour_for_voyage(
                    snap["detour"],
                    {"ship": ship, "voyage_no": voyage_no, "id": voyage_id},
                    {"segment": segment, "code": "X8"},
                )
                ts = now_text()
                slot = {
                    "id": sid,
                    "status": SLOT_RESERVED,
                    "pending": False,
                    "abnormal": False,
                    "时段编号": payload.get("时段编号") or f"SLOT-{segment}-{sid:04d}",
                    "航段": segment,
                    "开始时间": start,
                    "结束时间": end,
                    "日期": payload.get("日期") or "",
                    "船舶名称": ship,
                    "航次号": voyage_no,
                    "voyage_id": voyage_id,
                    "关联改道单": detour.get("改道单号") if detour else "",
                    "detour_id": detour["id"] if detour else None,
                    "关联送达单": payload.get("关联送达单") or "",
                    "申请人": operator,
                    "负责人": payload.get("负责人") or operator,
                    "附注": payload.get("remark") or payload.get("附注") or "航次更正未办结，先申请备用通行时段",
                    "dedup_key": dedup_key,
                    "reserved_at": ts,
                    "events": [_event("applied", by=operator,
                                      detail=f"航次更正尚未办结，申请 {segment} 备用通行时段并先占"
                                             + (f"（{start}~{end}）" if start or end else ""))],
                }
                slots.append(slot)
            verdict = self.evaluate_slot(slot, snap=snap)
            if verdict["can_use"]:
                message = f"{segment} 备用通行时段 {slot['时段编号']} 已先占，且现场核查可凭已接受改道使用。"
            else:
                message = (f"{segment} 备用通行时段 {slot['时段编号']} 已先占；现场核查当前暂不可使用："
                           + "；".join(verdict["reasons"]))
            return {"ok": True, "message": message, "slot": slot, "eligibility": verdict}

    def evaluate_slot(self, slot: dict[str, Any], *, snap: dict[str, list[dict[str, Any]]] | None = None) -> dict[str, Any]:
        """现场核查：已接受改道 + 原 X6 资格已实际撤销 + 时段仍占用。"""
        if snap is None:
            snap = {name: store.rows(name) for name in ("detour", "todo", "delivery")}
        detour = None
        if slot.get("detour_id"):
            detour = _by_id(snap["detour"], slot["detour_id"])
        if detour is None:
            detour = self._find_detour_for_voyage(
                snap["detour"],
                {"ship": slot.get("船舶名称", ""), "voyage_no": slot.get("航次号", ""),
                 "id": int(slot["voyage_id"]) if str(slot.get("voyage_id") or "").isdigit() else -1},
                {"segment": "X6", "code": "H8"},
            )
        x6 = self._find_x6_todo(
            snap["todo"], detour,
            ship=str(slot.get("船舶名称", "")), voyage_no=str(slot.get("航次号", "")),
        )
        occupied = slot.get("status") in (SLOT_RESERVED, SLOT_PASSED)
        detour_accepted = bool(detour and detour.get("status") == DETOUR_ACCEPTED)
        x6_revoked = bool(x6 and (x6.get("资格状态") == "已撤销" or x6.get("status") == TODO_REVOKED))
        released = slot.get("status") == SLOT_RELEASED
        checks = {
            "slot_occupied": occupied,
            "slot_released": released,
            "detour_accepted": detour_accepted,
            "detour_status": detour.get("status") if detour else None,
            "detour_no": detour.get("改道单号") if detour else None,
            "x6_qualification_revoked": x6_revoked,
            "x6_todo_status": x6.get("status") if x6 else None,
            "x6_qualification_state": x6.get("资格状态") if x6 else None,
        }
        reasons: list[str] = []
        if released:
            reasons.append("备用时段已释放")
        elif not occupied:
            reasons.append(f"备用时段状态为「{slot.get('status')}」，未处于已占用")
        if not detour_accepted:
            reasons.append("已接受的改道尚不存在（旧改单未确认）")
        if not x6_revoked:
            reasons.append("原 X6 办理资格尚未实际撤销，仍需等待撤销原 X6 办理资格完成")
        can_use = occupied and detour_accepted and x6_revoked and not released
        return {
            "can_use": can_use,
            "eligible": can_use,
            "checks": checks,
            "reasons": reasons,
            "verdict": "可使用 X8 备用时段通行" if can_use else "暂不可使用 X8 备用时段",
        }

    def check_slot(self, slot_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = normalize_payload(body or {})
        slot = self.get_slot(slot_id)
        if slot is None:
            return {"ok": False, "message": f"备用时段 {slot_id} 不存在"}
        verdict = self.evaluate_slot(slot)
        return {"ok": True, "slot": {**slot, "eligibility": verdict}, "eligibility": verdict,
                "message": ("现场核查通过：" + verdict["verdict"]) if verdict["can_use"]
                else "现场核查未通过：" + "；".join(verdict["reasons"])}

    def pass_slot(self, slot_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = normalize_payload(body or {})
        operator = _first_text(payload, ["operator", "办理人"]) or "现场人员"
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            slot = _by_id(snap["slot"], slot_id)
            if slot is None:
                return {"ok": False, "message": f"备用时段 {slot_id} 不存在"}
            verdict = self.evaluate_slot(slot, snap=snap)
            if not verdict["can_use"]:
                return {"ok": False,
                        "message": "现场不予放行：" + "；".join(verdict["reasons"]),
                        "slot": slot, "eligibility": verdict}
            slot["status"] = SLOT_PASSED
            slot["pending"] = False
            slot["passed_at"] = now_text()
            slot["通行经办人"] = operator
            slot.setdefault("events", []).append(_event("passed", by=operator, detail="现场核查通过，使用 X8 备用时段通行"))
            return {"ok": True, "message": f"时段 {slot['时段编号']} 已放行通行",
                    "slot": slot, "eligibility": verdict}

    def release_slot(self, slot_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = normalize_payload(body or {})
        operator = _first_text(payload, ["operator"]) or "船务员"
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            slot = _by_id(snap["slot"], slot_id)
            if slot is None:
                return {"ok": False, "message": f"备用时段 {slot_id} 不存在"}
            slot["status"] = SLOT_RELEASED
            slot["pending"] = False
            slot["released_at"] = now_text()
            slot.setdefault("events", []).append(_event("released", by=operator, detail="释放 X8 备用时段占用"))
            return {"ok": True, "message": f"时段 {slot['时段编号']} 已释放", "slot": slot}

    # ------------------------------------------------------------- 待办动作
    def _todo_transition(self, todo_id: int, target: str, body: dict[str, Any], *, revoke_x6: bool = False) -> dict[str, Any]:
        payload = normalize_payload(body or {})
        operator = _first_text(payload, ["operator", "办理人"]) or "船务人员"
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            todo = _by_id(snap["todo"], todo_id)
            if todo is None:
                return {"ok": False, "message": f"通告待办 {todo_id} 不存在"}
            ts = now_text()
            if target == TODO_PROCESSING:
                todo["status"] = TODO_PROCESSING
                todo["pending"] = True
                detail = "原 X6 待办继续办理（X8 时段申请不阻断原待办）"
            elif target == TODO_DONE:
                todo["status"] = TODO_DONE
                todo["pending"] = False
                todo["完成时间"] = ts
                todo["结果"] = payload.get("result") or todo.get("结果") or f"已于 {ts} 办结"
                detail = todo["结果"]
            elif target == TODO_REVOKED:
                todo["status"] = TODO_REVOKED
                todo["pending"] = False
                todo["资格状态"] = "已撤销" if ("X6" in str(todo.get("待办类型", "")) + str(todo.get("航段", ""))) else todo.get("资格状态")
                todo["撤销时间"] = ts
                todo["结果"] = payload.get("reason") or f"原 X6 办理资格已于 {ts} 实际撤销"
                detail = todo["结果"]
            todo.setdefault("events", []).append(_event(target, by=operator, detail=detail))
            return {"ok": True, "message": f"通告待办 {todo.get('待办编号')} 已更新为「{todo['status']}」", "todo": todo}

    def continue_todo(self, todo_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._todo_transition(todo_id, TODO_PROCESSING, body or {})

    def complete_todo(self, todo_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._todo_transition(todo_id, TODO_DONE, body or {})

    def revoke_x6_todo(self, todo_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._todo_transition(todo_id, TODO_REVOKED, body or {}, revoke_x6=True)

    def complete_correction(self, correction_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = normalize_payload(body or {})
        operator = _first_text(payload, ["operator"]) or "船务人员"
        with store.edit_modules(WORKFLOW_MODULES) as snap:
            corr = _by_id(snap["correction"], correction_id)
            if corr is None:
                return {"ok": False, "message": f"通告更正 {correction_id} 不存在"}
            corr["status"] = CORRECTION_DONE
            corr["pending"] = False
            corr["completed_at"] = now_text()
            corr.setdefault("events", []).append(_event("completed", by=operator, detail="航次更正办结"))
            todo = next((t for t in snap["todo"] if t.get("dedup_key") == f"todo-correction-{corr['id']}"), None)
            if todo is not None:
                todo["status"] = TODO_DONE
                todo["pending"] = False
                todo["完成时间"] = corr["completed_at"]
            return {"ok": True, "message": f"通告更正 {corr.get('更正编号')} 已办结", "correction": corr, "todo": todo}


workflow = Workflow()
