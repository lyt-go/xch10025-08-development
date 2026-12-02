"""装备管理领域服务：L4链起点(装备→追踪设备+巡护)。

除基础领用/归还/报修外，本服务还承担“实物在谁手里”的唯一记账：
一件装备在同一时点只能有一名实际保管人，归还凭据决定归还是否有效，
保管状态决定谁能在哪个交接点把待验装备交给检修员。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import CURRENT_ACTOR, BaseModuleService
from app.store import store


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def active_return_receipt(equipment_name: str) -> dict[str, Any] | None:
    """该装备当前有效的实物归还凭据；已作废的凭据不算归还。"""
    for row in store.rows("equipment_return"):
        if (
            str(row.get("装备名称", "")) == equipment_name
            and row.get("status") == "已签收"
        ):
            return row
    return None


def latest_return_receipt(equipment_name: str) -> dict[str, Any] | None:
    """该装备最近一张归还凭据，含已作废的，用于给出“无效/未登记”的区分。"""
    matches = [
        row for row in store.rows("equipment_return")
        if str(row.get("装备名称", "")) == equipment_name
    ]
    return max(matches, key=lambda row: int(row.get("id", 0)), default=None)


def active_handover(equipment_name: str) -> dict[str, Any] | None:
    """引用该装备、且尚未走完的交接单。

    当前装备优先；改领备用件后，原装备仍能通过原装备字段找回同一张单，
    这样检修结论和归还凭据始终回写原交接单。
    """
    rows = [
        row for row in store.rows("equipment_handover")
        if row.get("status") not in ("已开巡", "已取消")
    ]
    for row in rows:
        if str(row.get("当前装备", "")) == equipment_name:
            return row
    for row in rows:
        if str(row.get("原装备", "")) == equipment_name or str(row.get("备用装备", "")) == equipment_name:
            return row
    return None


class EquipmentMgmtService(BaseModuleService):
    MODULE = "equipment_mgmt"
    ENTITY = "装备档案"
    LIST_FIELDS = [
        "装备名称", "装备类型", "购入日期", "使用状态", "保管人", "存放位置",
        "实际保管人", "保管状态", "归还有效", "上次维护", "备注说明",
    ]
    REQUIRED_FIELDS = ["装备名称", "装备类型", "购入日期"]
    STATUS_ORDER = ["在库", "待检修", "待领用", "已领用", "使用中", "待维修", "送修中"]
    ACTION_RULES = {
        "确认领用": "已领用",
        "归还登记": "使用中",
        "报修处理": "待维修",
        "留柜待验": "待检修",
        "送修交件": "送修中",
    }
    NEGATIVE_ACTIONS = ["报修处理"]
    ACTION_MODULES = ["equipment_return", "equipment_handover"]

    # ── 读取时的派生字段 ──
    def _present(self, entry: dict[str, Any], actor: str | None = None) -> dict[str, Any]:
        row = dict(entry)
        name = str(row.get("装备名称", ""))
        receipt = active_return_receipt(name)
        if receipt:
            row["归还有效"] = "有效"
            row["归还凭据"] = receipt.get("归还单号", "")
        else:
            stale = latest_return_receipt(name)
            row["归还有效"] = "无效" if stale else "未登记"
            row["归还凭据"] = row.get("归还凭据", "")
        row["实际保管人"] = row.get("实际保管人") or row.get("保管人", "")
        row["保管状态"] = row.get("保管状态") or self._default_custody(row)
        row["allowed_actions"] = self._allowed_actions(row, actor or CURRENT_ACTOR.get())
        return row

    @staticmethod
    def _default_custody(row: dict[str, Any]) -> str:
        status = str(row.get("status", ""))
        if status in ("已领用", "使用中"):
            return "已领用"
        if status == "待维修":
            return "待维修"
        if status == "送修中":
            return "送修"
        return "在库"

    def _allowed_actions(self, entry: dict[str, Any], actor: str) -> list[str]:
        status = str(entry.get("status", ""))
        custody = str(entry.get("保管状态", ""))
        holder = str(entry.get("实际保管人", "") or entry.get("保管人", ""))
        keeper = str(entry.get("保管人", ""))
        actions: list[str] = []
        if status == "在库":
            actions.append("确认领用")
        if status in ("已领用", "使用中"):
            actions.append("归还登记")
        if (
            status == "待检修"
            and actor == keeper
            and custody in ("柜台待领", "在库", "待检修", "留柜待验")
        ):
            actions.append("留柜待验")
        if status == "待维修" and actor and actor == holder:
            actions.append("送修交件")
        if status not in ("待维修", "送修中") and actor != holder:
            actions.append("报修处理")
        return actions

    def list_entries(self, *, actor: str | None = None, **kwargs):
        items, total = super().list_entries(**kwargs)
        return [self._present(item, actor) for item in items], total

    def get_entry(self, entry_id: int, actor: str | None = None):
        entry = super().get_entry(entry_id)
        return self._present(entry, actor) if entry else None

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f, "")).strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        entry["实际保管人"] = entry.get("实际保管人") or entry.get("保管人", "")
        entry["保管状态"] = entry.get("保管状态") or "在库"
        entry["保管地点"] = entry.get("保管地点") or entry.get("存放位置", "")
        rows.append(entry)
        return entry, []

    # ── 动作 ──
    def _run_action(self, entry_id: int, action: str):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        actor = CURRENT_ACTOR.get()
        if not actor:
            return None, "请先选择操作人，再办理装备动作"

        if action == "留柜待验":
            return self._leave_at_counter(entry, actor)
        if action == "送修交件":
            return self._send_to_repair(entry, actor)

        # 领用/归还/报修会改变实际保管人，必须在持有依据来源支持的状态下办理。
        if action == "确认领用":
            if not str(entry.get("保管人", "")).strip():
                return None, "请先指定保管人"
            if entry.get("status") != "在库":
                return None, f"{entry.get('装备名称', '')}当前状态为「{entry.get('status', '')}」，只有在库装备可确认领用"
            entry["实际保管人"] = actor
            entry["保管状态"] = "已领用"
            entry["保管地点"] = entry.get("存放位置", "")
            entry["持有依据"] = "领用登记"

        # 一个班次可同时登记多件装备，交接单由各装备领用记录证明已领用即可。
        if action in ("确认领用", "报修处理"):
            holder = str(entry.get("实际保管人", "") or entry.get("保管人", ""))
            handover = next(
                (
                    row for row in store.rows("equipment_handover")
                    if str(row.get("接班人", "")) == holder
                    and row.get("status") == "已接领"
                    and str(row.get("当前装备", "")) in (str(entry.get("装备名称", "")),)
                ),
                None,
            )
            if handover is not None and action == "确认领用":
                handover["领用确认"] = "已领取"
                handover["备注说明"] = f"{now_text()} 接班人{holder}已直接领取{entry.get('装备名称', '')}"

        if action == "归还登记":
            if not entry.get("上次维护"):
                return None, "请先填写上次维护日期"
            if entry.get("status") == "使用中":
                return None, "装备已是使用中状态，无需重复归还"
            if actor != str(entry.get("实际保管人", "") or entry.get("保管人", "")):
                return None, f"{entry.get('装备名称', '')}当前实际保管人为{entry.get('实际保管人', entry.get('保管人', ''))}，只有当前保管人可归还"
            entry["保管状态"] = "在库"
            entry["保管地点"] = entry.get("存放位置", "")

        if action == "报修处理":
            if str(entry.get("存放位置", "")) == "":
                return None, "请填写存放位置后再报修"
            entry["保管状态"] = "待维修"
            entry["实际保管人"] = entry.get("实际保管人") or actor

        target = self.ACTION_RULES[action]
        entry["status"] = target
        entry["pending"] = target in ("待检修", "待领用", "待维修", "送修中")
        entry["abnormal"] = target in ("待维修", "送修中")
        return entry, f"{self.ENTITY}已{action}"

    def _leave_at_counter(self, entry: dict[str, Any], actor: str):
        name = str(entry.get("装备名称", ""))
        if actor != str(entry.get("保管人", "")):
            return None, f"只有柜台保管员{entry.get('保管人', '')}可在装备列表办理{name}留柜待验"
        if entry.get("status") != "待检修":
            return None, f"{name}当前状态为「{entry.get('status', '')}」，只有归还待验的装备可留柜待验"
        if not active_return_receipt(name):
            return None, f"{name}没有有效的实物归还凭据，归还无效，不能进入待验"
        if not active_handover(name):
            return None, f"{name}没有待办理的装备交接单，请先在巡护工作台建立交接"

        holder = str(entry.get("实际保管人", "") or entry.get("保管人", ""))
        custody = str(entry.get("保管状态", ""))
        if holder == actor and custody == "留柜待验":
            return entry, f"{name}已留柜待验，当前实际保管人：{actor}（柜台）"
        if holder != actor or custody not in ("柜台待领", "在库", "待检修"):
            return None, (
                f"{name}当前实际保管人为{holder}（{custody or '保管中'}）。"
                "一件装备同一时点只能有一名实际保管人，留柜待验未受理；"
                "请与当前保管人当面交接后再办理。"
            )

        handover = active_handover(name)
        entry["实际保管人"] = actor
        entry["保管状态"] = "留柜待验"
        entry["保管地点"] = entry.get("存放位置", "") or "装备柜台"
        entry["持有依据"] = str(handover.get("交接单号", ""))
        entry["status"] = "待检修"
        entry["pending"] = True
        entry["abnormal"] = False
        entry["备注说明"] = (
            f"{now_text()} 留柜待验，待交检修员；交接单 {handover.get('交接单号', '')}"
        )
        handover["当前保管人"] = actor
        handover["保管位置"] = entry["保管地点"]
        handover["status"] = "待送检"
        handover["备注说明"] = f"{name}已留柜待验，由{actor}在柜台交检"
        return entry, f"{name}已留柜待验，当前实际保管人：{actor}（柜台）"

    def _send_to_repair(self, entry: dict[str, Any], actor: str):
        name = str(entry.get("装备名称", ""))
        holder = str(entry.get("实际保管人", "") or entry.get("保管人", ""))
        if holder != actor:
            return None, f"{name}当前实际保管人为{holder}，只有当前保管人可办理送修交件"
        if entry.get("status") != "待维修":
            return None, f"{name}当前状态为「{entry.get('status', '')}」，只有检修不通过的装备需送修"
        handover = active_handover(name)
        if not handover:
            return None, f"{name}没有可回写的交接单，无法登记送修交件"
        if str(handover.get("检修结论", "")) != "不通过":
            return None, f"{name}尚无「不通过」的检修结论，不能办理送修交件"

        entry["status"] = "送修中"
        entry["保管状态"] = "送修"
        entry["实际保管人"] = "外送维修点"
        entry["保管地点"] = "外送维修点"
        entry["持有依据"] = f"送修交件 {handover.get('交接单号', '')}"
        entry["pending"] = True
        entry["abnormal"] = True
        entry["备注说明"] = f"{now_text()} 由{actor}办理送修交件"
        handover["status"] = "已送修"
        handover["备注说明"] = f"{name}检修不通过，{actor}已办理送修交件，可改领备用装备"
        return entry, f"{name}已办理送修交件，当前保管人为外送维修点"
