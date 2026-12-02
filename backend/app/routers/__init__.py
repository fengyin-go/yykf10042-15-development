"""业务路由汇总：工作流专用接口在前，通用资源路由按模块 key 分派在后。"""
from __future__ import annotations

from app.routers import resource, workflow

ROUTERS = [workflow, resource]
