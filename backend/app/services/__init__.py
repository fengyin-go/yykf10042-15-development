"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。

工作流新增的四个领域对象（通告更正、船次送达单、改道单、X8 时段、
通告待办）除主 key 外注册了若干别名 key，全部指向同一服务单例与同一份
模块记录，方便验收脚本按不同命名习惯调用，而数据始终只有一份。
"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.beacon import BeaconService
from app.services.waterway import WaterwayService
from app.services.route import RouteService
from app.services.schedule import ScheduleService
from app.services.crew import CrewService
from app.services.inspection import InspectionService
from app.services.maintenance import MaintenanceService
from app.services.fault import FaultService
from app.services.sparepart import SparepartService
from app.services.weather import WeatherService
from app.services.vessel import VesselService
from app.services.notice import NoticeService
from app.services.light import LightService
from app.services.power import PowerService
from app.services.signal import SignalService
from app.services.position import PositionService
from app.services.tower import TowerService
from app.services.battery import BatteryService
from app.services.panel import PanelService
from app.services.commcheck import CommcheckService
from app.services.correction import CorrectionService
from app.services.delivery import DeliveryService
from app.services.detour import DetourService
from app.services.slot import SlotService
from app.services.todo import NoticeTodoService

beacon_service = BeaconService()
waterway_service = WaterwayService()
route_service = RouteService()
schedule_service = ScheduleService()
crew_service = CrewService()
inspection_service = InspectionService()
maintenance_service = MaintenanceService()
fault_service = FaultService()
sparepart_service = SparepartService()
weather_service = WeatherService()
vessel_service = VesselService()
notice_service = NoticeService()
light_service = LightService()
power_service = PowerService()
signal_service = SignalService()
position_service = PositionService()
tower_service = TowerService()
battery_service = BatteryService()
panel_service = PanelService()
commcheck_service = CommcheckService()
correction_service = CorrectionService()
delivery_service = DeliveryService()
detour_service = DetourService()
slot_service = SlotService()
todo_service = NoticeTodoService()

SERVICES: dict[str, BaseModuleService] = {
    "beacon": beacon_service,
    "waterway": waterway_service,
    "route": route_service,
    "schedule": schedule_service,
    "crew": crew_service,
    "inspection": inspection_service,
    "maintenance": maintenance_service,
    "fault": fault_service,
    "sparepart": sparepart_service,
    "weather": weather_service,
    "vessel": vessel_service,
    "notice": notice_service,
    "light": light_service,
    "power": power_service,
    "signal": signal_service,
    "position": position_service,
    "tower": tower_service,
    "battery": battery_service,
    "panel": panel_service,
    "commcheck": commcheck_service,
    # 通告更正工作流主 key 与别名。
    "correction": correction_service,
    "corrections": correction_service,
    "notice_correction": correction_service,
    "notice_corrections": correction_service,
    "notice-correction": correction_service,
    "delivery": delivery_service,
    "deliveries": delivery_service,
    "receipt": delivery_service,
    "receipts": delivery_service,
    "delivery_order": delivery_service,
    "delivery_orders": delivery_service,
    "notice_delivery": delivery_service,
    "voyage_delivery": delivery_service,
    "chuanda": delivery_service,
    "detour": detour_service,
    "detours": detour_service,
    "route_change": detour_service,
    "route_changes": detour_service,
    "change_order": detour_service,
    "change_orders": detour_service,
    "gaidao": detour_service,
    "slot": slot_service,
    "slots": slot_service,
    "backup_slot": slot_service,
    "backup_slots": slot_service,
    "x8_slot": slot_service,
    "pass_slot": slot_service,
    "shiduan": slot_service,
    "todo": todo_service,
    "todos": todo_service,
    "notice_todo": todo_service,
    "notice_todos": todo_service,
    "pending": todo_service,
    "backlog": todo_service,
    "daiban": todo_service,
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
