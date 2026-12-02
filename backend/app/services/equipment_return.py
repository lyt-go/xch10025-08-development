"""装备归还凭据领域服务：巡护班次归还装备的唯一有效凭证。

装备管理据此判断“归还是否有效”，并回查原归还凭据。
柜台保管员签收后，装备保管权随实物转回柜台；作废的凭据不再产生归还效力。
"""
from __future__ import annotations

from typing import Any

from app.services.base import CURRENT_ACTOR, BaseModuleService
from app.services.equipment_mgmt import now_text
from app.store import store


class EquipmentReturnService(BaseModuleService):
    MODULE = "equipment_return"
    ENTITY = "归还凭据"
    LIST_FIELDS = [
        "归还单号", "装备名称", "归还班次", "交回人", "接收保管人",
        "归还地点", "归还时间", "实物状态", "备注说明",
    ]
    REQUIRED_FIELDS = ["归还单号", "装备名称", "归还班次"]
    STATUS_ORDER = ["待签收", "已签收", "已作废"]
    ACTION_RULES = {"签收归还": "已签收", "作废凭据": "已作废"}
    NEGATIVE_ACTIONS = ["作废凭据"]
    # 签收/作废会改变装备的实际保管权，并可能挂起当前交接单，必须同事务写入。
    ACTION_MODULES = ["equipment_mgmt", "equipment_handover"]

    def _run_action(self, entry_id: int, action: str):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        actor = CURRENT_ACTOR.get()
        if not actor:
            return None, "请先选择操作人，再办理归还凭据"
        name = str(entry.get("装备名称", ""))

        if action == "签收归还":
            if actor != str(entry.get("接收保管人", "")):
                return None, f"只有接收保管人{entry.get('接收保管人', '')}可以签收该归还凭据"
            equipment = self._equipment(name)
            if equipment is None:
                return None, f"装备「{name}」未在装备管理中登记，无法签收"
            if entry.get("status") == "已签收":
                return None, "该归还凭据已签收，无需重复操作"
            entry["status"] = "已签收"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["归还时间"] = entry.get("归还时间") or now_text()
            equipment["实际保管人"] = actor
            equipment["保管状态"] = "在库"
            equipment["保管地点"] = entry.get("归还地点", "") or equipment.get("存放位置", "")
            equipment["持有依据"] = str(entry.get("归还单号", ""))
            equipment["备注说明"] = f"{now_text()} 归还凭据{entry.get('归还单号', '')}已签收，保管权在{actor}"
            return entry, f"{name}归还凭据已签收，归还有效，当前实际保管人：{actor}"

        if action == "作废凭据":
            if entry.get("status") == "已作废":
                return None, "该归还凭据已作废"
            entry["status"] = "已作废"
            entry["pending"] = False
            entry["abnormal"] = True
            equipment = self._equipment(name)
            if equipment is not None:
                # 归还凭据是这条保管链的起点。作废后，无论实物此刻在柜台还是已
                # 暂交接班人待验，都不能再声称“归还有效、可继续待验”，必须清零重办。
                equipment["归还有效"] = "无效"
                if str(equipment.get("持有依据", "")) in (
                    str(entry.get("归还单号", "")),
                    str(self._handover_no(equipment)),
                ):
                    equipment["实际保管人"] = ""
                    equipment["保管状态"] = "归还无效"
                    equipment["持有依据"] = ""
            self._reset_handover(name)
            return entry, f"{name}归还凭据已作废，归还无效，当前交接单已挂起"

        return None, f"动作「{action}」未实现"

    @staticmethod
    def _handover_no(equipment: dict[str, Any]) -> str:
        return str(equipment.get("持有依据", "")).split("/")[0]

    def _reset_handover(self, equipment_name: str) -> None:
        for row in store.rows("equipment_handover"):
            if str(row.get("当前装备", "")) == equipment_name and row.get("status") != "已开巡":
                row["status"] = "待接领"
                row["检修结论"] = ""
                row["检修凭据"] = ""
                row["领用确认"] = "归还无效"
                row["备注说明"] = (
                    f"{row.get('备注说明', '')}（归还凭据已作废，需重新归还后再交接）"
                )
                return

    @staticmethod
    def _equipment(name: str) -> dict[str, Any] | None:
        return next(
            (row for row in store.rows("equipment_mgmt") if str(row.get("装备名称", "")) == name),
            None,
        )

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f, "")).strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        number = str(values.get("归还单号", "")).strip()
        if any(str(row.get("归还单号", "")) == number for row in rows):
            return None, [f"归还单号「{number}」已存在"]
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []
