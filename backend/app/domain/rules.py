"""业务规则与宽松解析。

题面中的关键约束：
- ``H8 限制 X6``：通告/更正代码 H8 的适用航段是 X6；
- 补送范围只包括「有效期内通过适用航段」的船次；
- 有效期形如 ``08:00 到 10:00``，轨迹时间可能是 ``08:20`` 或带日期；
- 同一船名的不同航次必须按轨迹记录（船次）分别落送达单。

这里的解析全部做了别名与格式容错，便于不同调用方（通用资源接口、
专用工作流接口、并发场景脚本）传入的字段命名都能被识别。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

#: 通告/更正代码 -> 默认适用航段（题面：H8 限制 X6）。
NOTICE_SCOPE_RULES: dict[str, dict[str, str]] = {
    "H8": {"segment": "X6", "label": "H8 限制 X6",
           "desc": "H8 通告更正仅适用于有效期内通过 X6 航段的航次"},
}

#: 航段代码反查表（轨迹只给航段时，反推通告代码）。
SEGMENT_TO_NOTICE: dict[str, str] = {
    rule["segment"]: code for code, rule in NOTICE_SCOPE_RULES.items()
}

SEGMENT_FIELDS = [
    "适用航段", "限制航段", "受限航段", "适用范围航段", "目标航段", "关联航段",
    "途经航段", "航段", "segment", "applicable_segment", "restricted_segment",
]
START_FIELDS = [
    "有效期起", "有效期开始", "生效开始", "生效起始", "开始时间", "起始时间",
    "时段开始", "valid_from", "valid_start", "start_time", "start",
]
END_FIELDS = [
    "有效期止", "有效期结束", "生效结束", "生效截止", "结束时间", "截止时间",
    "时段结束", "valid_to", "valid_end", "end_time", "end",
]
WINDOW_FIELDS = ["有效期限", "有效期", "通行时段", "时段范围", "有效期范围", "validity", "window"]
CODE_FIELDS = [
    "通告编号", "通告代码", "通告类型", "更正编号", "通知编号", "公告编号",
    "notice_code", "notice_no", "code", "编号",
]
SHIP_FIELDS = ["船舶名称", "船名", "船舶", "船名号", "ship_name", "ship", "vessel_name"]
VOYAGE_NO_FIELDS = [
    "航次号", "航次", "航次名称", "船次号", "船次", "航次编号",
    "voyage_no", "voyage_number", "voyage", "trip_no",
]
SIGNER_FIELDS = ["签收人", "确认人", "办理人", "operator", "signer", "经办人"]

_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?")
_DATE_RE = re.compile(r"(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})")
# 航段/通告代码：字母（可两位）紧接 1~3 位数字，且两侧不是字母数字。
_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{1,2}\d{1,3})(?![0-9])")


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def field_value(record: dict[str, Any] | None, fields: list[str]) -> str:
    """按别名顺序取第一个非空字符串值。"""
    if not record:
        return ""
    for key in fields:
        value = record.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text and text.lower() not in ("none", "null"):
            return text
    return ""


def normalize_code(text: Any) -> str:
    """把 ``h8`` / ``通告 H8`` / ``H8航段`` 规范成 ``H8``。"""
    if text is None:
        return ""
    match = _CODE_RE.search(str(text).upper().replace(" ", ""))
    return match.group(1).upper() if match else str(text).strip().upper()


def normalize_segment(text: Any) -> str:
    """规范航段代码：``x6`` / ``航段X6`` / ``X6 航段`` -> ``X6``。"""
    if text is None:
        return ""
    raw = str(text).strip()
    if not raw:
        return ""
    match = _CODE_RE.search(raw.upper().replace(" ", ""))
    if match:
        return match.group(1).upper()
    return raw.upper()


def extract_code(text: Any) -> str:
    """从任意文本中抽取第一个代码（H8/X6/X8 等）。"""
    if text is None:
        return ""
    match = _CODE_RE.search(str(text).upper())
    return match.group(1).upper() if match else ""


@dataclass(frozen=True)
class ClockTime:
    minutes: int | None
    raw: str
    date: str | None = None  # YYYY-MM-DD，无法识别日期时为 None


def parse_clock(value: Any) -> ClockTime:
    """解析轨迹/时间字段中的时刻与可选日期。"""
    if value is None:
        return ClockTime(None, "")
    text = str(value).strip()
    if not text:
        return ClockTime(None, "")
    date_match = _DATE_RE.search(text)
    date = None
    if date_match:
        y, m, d = (int(date_match.group(i)) for i in range(1, 4))
        date = f"{y:04d}-{m:02d}-{d:02d}"
    time_match = _TIME_RE.search(text)
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return ClockTime(hour * 60 + minute, time_match.group(0), date)
    # 纯日期（没有时分）不参与时刻窗判断
    return ClockTime(None, text, date)


@dataclass(frozen=True)
class TimeWindow:
    start_min: int | None
    end_min: int | None
    date: str | None
    raw: str

    def contains(self, clock: ClockTime) -> tuple[bool, str]:
        """判断时刻是否落在窗内（闭区间）。返回(是否包含, 原因)。"""
        if self.start_min is None or self.end_min is None:
            return False, f"有效期窗口无法识别（{self.raw or '空'}）"
        if clock.minutes is None:
            return False, f"轨迹时间 {clock.raw or '空'} 无法识别时分"
        if self.date and clock.date and self.date != clock.date:
            return False, f"轨迹日期 {clock.date} 不在有效期日期 {self.date}"
        if not (self.start_min <= clock.minutes <= self.end_min):
            start = f"{self.start_min // 60:02d}:{self.start_min % 60:02d}"
            end = f"{self.end_min // 60:02d}:{self.end_min % 60:02d}"
            return False, f"轨迹时间 {clock.raw} 不在有效期 {start}~{end} 内"
        return True, ""


def parse_window(
    *,
    start: Any = None,
    end: Any = None,
    text: Any = None,
    date: Any = None,
) -> TimeWindow:
    """从显式起止字段或 ``08:00-10:00`` 之类的区间文本解析有效期。"""
    start_clock = parse_clock(start) if start not in (None, "") else None
    end_clock = parse_clock(end) if end not in (None, "") else None

    if (start_clock is None or start_clock.minutes is None or
            end_clock is None or end_clock.minutes is None) and text:
        times = _TIME_RE.findall(str(text))
        if len(times) >= 2:
            s_h, s_m = int(times[0][0]), int(times[0][1])
            e_h, e_m = int(times[1][0]), int(times[1][1])
            start_clock = ClockTime(s_h * 60 + s_m, f"{s_h:02d}:{s_m:02d}")
            end_clock = ClockTime(e_h * 60 + e_m, f"{e_h:02d}:{e_m:02d}")
        else:
            single = parse_clock(text)
            if single.minutes is not None:
                # 只有一个时刻时无法构成区间，保留为起点也无意义；交给上层判定。
                start_clock = start_clock or single

    date_value = None
    if date:
        dm = _DATE_RE.search(str(date))
        if dm:
            date_value = f"{int(dm.group(1)):04d}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}"
    if date_value is None:
        for candidate in (text, start, end):
            if candidate:
                dm = _DATE_RE.search(str(candidate))
                if dm:
                    date_value = f"{int(dm.group(1)):04d}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}"
                    break

    raw = ""
    if start_clock and end_clock and start_clock.minutes is not None and end_clock.minutes is not None:
        raw = f"{start_clock.raw}-{end_clock.raw}"
    elif text:
        raw = str(text).strip()
    return TimeWindow(
        start_min=start_clock.minutes if start_clock else None,
        end_min=end_clock.minutes if end_clock else None,
        date=date_value,
        raw=raw,
    )


def records_text(*records: dict[str, Any] | None) -> str:
    parts: list[str] = []
    for record in records:
        if record:
            parts.extend(str(v) for v in record.values() if v is not None)
    return " ".join(parts)


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def unique_code(prefix: str, rows: list[dict[str, Any]], field: str, *, seq: int | None = None) -> str:
    """生成形如 ``SD-H8-V3-0001`` 的业务编号，尽量不与已有编号冲突。"""
    base_seq = seq if seq is not None else next_id(rows)
    candidate = f"{prefix}-{base_seq:04d}"
    existing = {str(r.get(field, "")) for r in rows}
    while candidate in existing:
        base_seq += 1
        candidate = f"{prefix}-{base_seq:04d}"
    return candidate
