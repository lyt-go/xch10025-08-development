"""装备检修凭据领域服务：检修员在柜台或接班集合点执行同一项检查。

办理前必须核实当前保管人实际交件；结论不论通过与否都必须回写当前交接单。
同一交接单只认最新一张有效凭据，旧凭据不能拿来开巡。
"""
from __future__ import annotations

from typing import Any

from app.services.base import CURRENT_ACTOR, CURRENT_EXTRA, BaseModuleService
from app.services.equipment_mgmt import active_handover, active_return_receipt, now_text
from app.store import store

INSPECTION_OK = "通过"
INSPECTION_FAIL = "不通过"


class EquipmentInspectionService(BaseModuleService):
    MODULE = "equipment_inspection"
    ENTITY = "检修凭据"
    LIST_FIELDS = [
        "检修单号", "交接单号", "装备名称", "检修地点", "检修员", "送检人",
        "检修时间", "检修结论", "凭据状态", "备注说明",
    ]
    REQUIRED_FIELDS = ["检修单号", "交接单号", "装备名称", "检修员", "检修结论"]
    STATUS_ORDER = ["待出证", "已出证", "已作废"]
    ACTION_RULES = {"出具凭据": "已出证", "作废凭据": "已作废"}
    NEGATIVE_ACTIONS = ["作废凭据"]
    ACTION_MODULES = ["equipment_handover", "equipment_mgmt", "patrol_record"]

    def _run_action(self, entry_id: int, action: str):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        actor = CURRENT_ACTOR.get()
        if not actor:
            return None, "请先选择操作人，再办理检修凭据"

        if action == "作废凭据":
            entry["status"] = "已作废"
            entry["pending"] = False
            entry["abnormal"] = True
            entry["凭据状态"] = "已作废"
            return entry, f"检修凭据{entry.get('检修单号', '')}已作废"

        handover = self._handover(str(entry.get("交接单号", "")))
        if handover is None:
            return None, f"未找到交接单{entry.get('交接单号', '')}"
        name = str(entry.get("装备名称", ""))
        handover_equipment = str(handover.get("当前装备", ""))
        if name != handover_equipment:
            return None, (
                f"交接单{handover.get('交接单号', '')}当前装备为{handover_equipment}，"
                f"不能出具{name}的检修凭据"
            )
        if not active_return_receipt(str(handover.get("原装备", ""))):
            return None, (
                f"{handover.get('原装备', '')}的实物归还凭据无效，"
                "归还没有依据，检修凭据不能出具"
            )

        equipment = next(
            (row for row in store.rows("equipment_mgmt") if str(row.get("装备名称", "")) == name),
            None,
        )
        if equipment is None:
            return None, f"装备「{name}」未在装备管理中登记"
        holder = str(equipment.get("实际保管人", "") or equipment.get("保管人", ""))
        if holder != str(entry.get("送检人", "")):
            return None, (
                f"{name}当前实际保管人为{holder}，与送检人{entry.get('送检人', '')}不一致，"
                "须由当前保管人实际交件后再办理检修"
            )
        custody = str(equipment.get("保管状态", ""))
        if custody not in ("留柜待验", "接班待验"):
            return None, f"{name}的保管状态为「{custody}」，未处于待验交件状态，检修员无权接件"

        conclusion = str(entry.get("检修结论", ""))
        if conclusion not in (INSPECTION_OK, INSPECTION_FAIL):
            return None, "检修结论必须为「通过」或「不通过」"

        entry["status"] = "已出证"
        entry["pending"] = False
        entry["abnormal"] = conclusion == INSPECTION_FAIL
        entry["凭据状态"] = "已出证"
        entry["检修员"] = actor
        entry["检修时间"] = entry.get("检修时间") or now_text()
        entry["检修地点"] = entry.get("检修地点") or CURRENT_EXTRA.get().get("location", "")

        # 结论回写当前交接单
        handover["检修结论"] = conclusion
        handover["检修凭据"] = str(entry.get("检修单号", ""))
        handover["检修时间"] = entry["检修时间"]
        handover["检修地点"] = entry["检修地点"]
        handover["送检人"] = str(entry.get("送检人", ""))

        if conclusion == INSPECTION_OK:
            handover["status"] = "待送检"
            handover["领用确认"] = "待领用"
            equipment["保管状态"] = "待领用"
            equipment["status"] = "待领用"
            equipment["pending"] = True
            handover["备注说明"] = (
                f"{now_text()} 检修通过（{entry.get('检修单号', '')}），"
                f"待接班人{handover.get('接班人', '')}确认领用"
            )
            self._write_patrol(handover, entry)
            return entry, f"{name}检修通过，凭据已回写交接单{handover.get('交接单号', '')}"

        # 不通过：实物退回当前保管人，下一步由保管人办理送修交件
        handover["status"] = "检修不通过"
        handover["领用确认"] = "检修不通过"
        handover["当前保管人"] = holder
        equipment["保管状态"] = "待维修"
        equipment["status"] = "待维修"
        equipment["pending"] = True
        equipment["abnormal"] = True
        equipment["备注说明"] = (
            f"{now_text()} 检修不通过（{entry.get('检修单号', '')}），实物退回{holder}，待办理送修交件"
        )
        handover["备注说明"] = (
            f"{now_text()} {name}检修不通过（{entry.get('检修单号', '')}），"
            f"由保管人{holder}办理送修交件，接班人可改领备用件{handover.get('备用装备', '')}"
        )
        return entry, f"{name}检修不通过，实物退回{holder}，待保管人办理送修交件"

    @staticmethod
    def _handover(number: str) -> dict[str, Any] | None:
        return next(
            (
                row for row in store.rows("equipment_handover")
                if str(row.get("交接单号", "")) == number
            ),
            None,
        )

    def _write_patrol(self, handover: dict[str, Any], entry: dict[str, Any]) -> None:
        """检修通过时先把凭据记到巡护记录上，供巡护工作台开巡确认时复用。"""
        rows = store.rows("patrol_record")
        number = str(entry.get("检修单号", ""))
        for row in rows:
            if number in str(row.get("备注说明", "")):
                return
        new_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        patrol_no = f"XL-{now_text()[:10].replace('-', '')}-{new_id:03d}"
        rows.append({
            "id": new_id,
            "status": "待填写",
            "pending": True,
            "abnormal": False,
            "巡护路线": f"接班巡护（交接单 {handover.get('交接单号', '')}）",
            "巡护人员": str(handover.get("接班人", "")),
            "发现情况": "",
            "威胁类型": "",
            "处置措施": "按交接单领用装备后开巡",
            "巡护日期": "",
            "环境条件": "",
            "备注说明": (
                f"检修凭据{number}已通过；交接单{handover.get('交接单号', '')}；"
                f"使用装备{handover.get('当前装备', '')}"
            ),
            "巡护记录号": patrol_no,
            "交接单号": str(handover.get("交接单号", "")),
            "使用装备": str(handover.get("当前装备", "")),
            "原装备归还凭据": str(handover.get("归还凭据", "")),
        })

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f, "")).strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        number = str(values.get("检修单号", "")).strip()
        if any(str(row.get("检修单号", "")) == number for row in rows):
            return None, [f"检修单号「{number}」已存在"]
        handover = active_handover(str(values.get("装备名称", "")))
        if handover is None:
            return None, [f"装备「{values.get('装备名称', '')}」没有待办理的交接单，无法登记检修"]
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry.setdefault("凭据状态", "待出证")
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []
