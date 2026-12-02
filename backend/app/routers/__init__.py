"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

带固定前缀的路由（巡护工作台、跨模块分析）必须排在资源路由之前，
否则会被 /api/{module} 和 /api/{module}/{entry_id} 抢先匹配。
"""
from __future__ import annotations

from app.routers import resource, cross_module, patrol_workbench

ROUTERS = [patrol_workbench, cross_module, resource]
