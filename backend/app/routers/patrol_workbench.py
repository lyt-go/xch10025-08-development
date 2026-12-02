"""巡护工作台接口：把“接班接领装备 → 检修凭据 → 开巡确认”收在一个视图里。

工作台只负责组织读取与转调领域动作，状态判断仍在装备交接单/巡护记录服务中。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app.schemas import ActionPayload, ActionResult
from app.services import SERVICES, service_for
from app.services.base import CURRENT_ACTOR, CURRENT_EXTRA
from app.services.equipment_handover import EquipmentHandoverService
from app.store import store

router = APIRouter(prefix="/api/patrol-workbench", tags=["巡护工作台"])


@router.get("")
def workbench(request: Request) -> dict[str, Any]:
    """列出本班次可办理的装备交接、凭据与下一步动作。"""
    actor = _actor(request)
    if not actor:
        raise HTTPException(status_code=400, detail="请指定当前巡护班次人员（X-Actor）")

    handovers = EquipmentHandoverService()
    equipment_svc = service_for("equipment_mgmt")
    patrol_svc = service_for("patrol_record")

    items = []
    for raw in store.rows("equipment_handover"):
        entry = handovers._present(raw, actor)
        name = str(entry.get("当前装备", ""))
        equipment = equipment_svc.get_entry(_id_of("equipment_mgmt", name), actor)
        receipt = next(
            (
                row for row in store.rows("equipment_inspection")
                if str(row.get("检修单号", "")) == str(entry.get("检修凭据", ""))
                and row.get("status") == "已出证"
            ),
            None,
        )
        previous = next(
            (
                row for row in store.rows("equipment_return")
                if str(row.get("归还单号", "")) == str(entry.get("归还凭据", ""))
            ),
            None,
        )
        actions = list(entry.get("allowed_actions", []))
        next_hint = _next_hint(entry, actor, receipt)
        items.append({
            "交接单": entry,
            "当前装备状态": {
                "装备名称": name,
                "实际保管人": (equipment or {}).get("实际保管人", ""),
                "保管状态": (equipment or {}).get("保管状态", ""),
                "保管地点": (equipment or {}).get("保管地点", "") or entry.get("保管位置", ""),
                "status": (equipment or {}).get("status", ""),
            },
            "本次检修凭据": receipt,
            "原归还凭据": previous,
            "下一步": next_hint,
            "可执行动作": [a for a in actions if a in ("接领待验", "改领备用件", "确认领用", "开巡确认", "留柜待验", "送修交件")],
        })

    patrol_rows = [
        row for row in store.rows("patrol_record")
        if row.get("交接单号") or "开巡确认" in str(row.get("备注说明", ""))
    ]
    return {
        "actor": actor,
        "交接": items,
        "巡护记录": patrol_svc.list_entries(
            filters={}, keyword=None, status=None, page=1, size=50, actor=actor,
        )[0] if patrol_svc else [],
        "开巡相关记录": patrol_rows,
    }


@router.post("/{handover_id}/{action}", response_model=ActionResult)
def act(handover_id: int, action: str, payload: ActionPayload, request: Request) -> ActionResult:
    """在巡护工作台直接办理交接单动作。"""
    actor = (payload.actor or "").strip() or _actor(request)
    if not actor:
        return ActionResult(ok=False, message="请指定当前巡护班次人员（X-Actor）")
    if service_for("equipment_handover") is None:
        return ActionResult(ok=False, message="装备交接单模块未注册")
    token_a = CURRENT_ACTOR.set(actor)
    token_e = CURRENT_EXTRA.set(dict(payload.extra))
    try:
        entry, message = EquipmentHandoverService().run_action(handover_id, action)
    finally:
        CURRENT_EXTRA.reset(token_e)
        CURRENT_ACTOR.reset(token_a)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/{handover_id}/trace")
def trace(handover_id: int, request: Request) -> dict[str, Any]:
    """重新打开原交接单：核查当前装备由柜台还是本班保管、以及可回查的凭据。"""
    actor = _actor(request)
    entry = store.find("equipment_handover", handover_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"装备交接单 {handover_id} 不存在")
    presented = EquipmentHandoverService()._present(entry, actor)
    name = str(presented.get("当前装备", ""))
    equipment = next(
        (row for row in store.rows("equipment_mgmt") if str(row.get("装备名称", "")) == name),
        None,
    )
    holder = str((equipment or {}).get("实际保管人", "") or (equipment or {}).get("保管人", ""))
    if actor and holder == actor and (equipment or {}).get("保管状态") in ("接班待验", "留柜待验"):
        custody = "暂交本班待验"
    elif (equipment or {}).get("保管状态") == "留柜待验":
        custody = "柜台保管待验"
    elif (equipment or {}).get("保管状态") == "接班待验":
        custody = "暂交接班班次待验"
    else:
        custody = str((equipment or {}).get("保管状态", "在库"))
    original = str(presented.get("原装备", ""))
    returns = [
        row for row in store.rows("equipment_return")
        if str(row.get("装备名称", "")) == original
    ]
    inspections = [
        row for row in store.rows("equipment_inspection")
        if str(row.get("交接单号", "")) == str(entry.get("交接单号", ""))
    ]
    return {
        "交接单": presented,
        "装备": equipment,
        "保管核查": {
            "装备名称": name,
            "实际保管人": holder,
            "保管状态": (equipment or {}).get("保管状态", ""),
            "保管地点": (equipment or {}).get("保管地点", "") or presented.get("保管位置", ""),
            "结论": custody,
        },
        "原装备归还凭据": returns,
        "检修凭据": inspections,
        "下一步": _next_hint(presented, actor, _current_receipt(presented)),
    }


def _current_receipt(entry: dict[str, Any]) -> dict[str, Any] | None:
    number = str(entry.get("检修凭据", ""))
    return next(
        (
            row for row in store.rows("equipment_inspection")
            if str(row.get("检修单号", "")) == number and row.get("status") == "已出证"
        ),
        None,
    )


def _next_hint(entry: dict[str, Any], actor: str, receipt: dict[str, Any] | None) -> str:
    status = str(entry.get("status", ""))
    is_next = actor == str(entry.get("接班人", ""))
    holder = str(entry.get("当前保管人", ""))
    if status == "待接领":
        if is_next:
            return "请到装备柜台接领待验，接领后在巡护详情页查看交接单"
        if actor == holder:
            return f"{entry.get('当前装备', '')}已归还并在柜台，可在装备列表办理留柜待验，等待检修员接件"
        return "等待接班人到柜台接领或保管员留柜待验"
    if status == "待送检":
        if receipt is None:
            return f"等待检修员在{entry.get('保管位置', '柜台') or '柜台'}核实{holder}实际交件并出具本次检修凭据"
        return "检修通过，可在交接单确认领用，再到巡护工作台登记开巡确认"
    if status == "检修不通过":
        if actor == holder:
            return "检修不通过，实物已退回你处，请办理送修交件"
        if is_next:
            return f"原装备检修不通过，请从原交接单改领备用件{entry.get('备用装备', '')}"
    if status == "已送修":
        if is_next:
            return f"请从原交接单改领备用件{entry.get('备用装备', '')}并送检"
        return "等待接班人改领备用件"
    if status == "已改领备用件":
        return "备用件已在本班，须送检并取得本次检修通过凭据后才能开巡"
    if status == "已接领":
        return "已确认领用，到巡护工作台登记开巡确认"
    if status == "已开巡":
        return "本班已开巡"
    return "按交接单提示继续办理"


def _actor(request: Request) -> str:
    return (
        request.headers.get("X-Actor", "").strip()
        or request.query_params.get("actor", "").strip()
    )


def _id_of(module: str, name: str) -> int:
    for row in store.rows(module):
        if str(row.get("装备名称", "")) == name:
            return int(row["id"])
    return 0
