"""装备交接单领域服务：接续巡护班次的装备接领、送检、改领备用件与开巡前把关。

一张交接单串起上一班归还(E7)、下一班接领、检修凭据回写、改领备用件(E9)
以及巡护工作台的开巡确认。每次受理都先核对装备的实际保管人，
保证一件装备在同一时点只有一名实际保管人。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import CURRENT_ACTOR, CURRENT_EXTRA, BaseModuleService
from app.services.equipment_mgmt import active_return_receipt, now_text
from app.store import store

INSPECTION_OK = "通过"
INSPECTION_FAIL = "不通过"


class EquipmentHandoverService(BaseModuleService):
    MODULE = "equipment_handover"
    ENTITY = "装备交接单"
    LIST_FIELDS = [
        "交接单号", "巡护班次", "接班人", "原装备", "备用装备", "当前装备",
        "当前保管人", "保管位置", "检修结论", "检修凭据", "领用确认", "交件人", "备注说明",
    ]
    REQUIRED_FIELDS = ["交接单号", "巡护班次", "接班人", "原装备"]
    STATUS_ORDER = ["待接领", "待送检", "检修不通过", "已送修", "已改领备用件", "已接领", "已开巡"]
    ACTION_RULES = {
        "接领待验": "待送检",
        "改领备用件": "已改领备用件",
        "确认领用": "已接领",
        "开巡确认": "已开巡",
    }
    NEGATIVE_ACTIONS = ["改领备用件"]
    ACTION_MODULES = [
        "equipment_mgmt", "equipment_return", "equipment_inspection", "patrol_record",
    ]

    # ── 读取时派生“下一步能办什么” ──
    def list_entries(self, *, actor: str | None = None, **kwargs):
        items, total = super().list_entries(**kwargs)
        return [self._present(item, actor or CURRENT_ACTOR.get()) for item in items], total

    def get_entry(self, entry_id: int, actor: str | None = None):
        entry = super().get_entry(entry_id)
        return self._present(entry, actor or CURRENT_ACTOR.get()) if entry else None

    def _present(self, entry: dict[str, Any], actor: str) -> dict[str, Any]:
        row = dict(entry)
        name = str(row.get("当前装备", "") or row.get("原装备", ""))
        equipment = _equipment(name)
        if equipment:
            row["当前保管人"] = equipment.get("实际保管人") or equipment.get("保管人", "")
            row["保管位置"] = equipment.get("保管地点") or equipment.get("存放位置", "")
        receipt = active_return_receipt(str(row.get("原装备", "")))
        row["原归还凭据"] = (
            receipt.get("归还单号", "") if receipt else row.get("归还凭据", "")
        ) or row.get("归还凭据", "")
        row["归还有效"] = "有效" if receipt else "无效"
        row["检修通过"] = str(row.get("检修结论", "")) == INSPECTION_OK
        row["allowed_actions"] = self._allowed_actions(row, actor or CURRENT_ACTOR.get())
        return row

    def _allowed_actions(self, entry: dict[str, Any], actor: str) -> list[str]:
        """交接单上只暴露本单动作；留柜待验/送修交件在装备列表页按当前保管人办理。"""
        status = str(entry.get("status", ""))
        next_actor = str(entry.get("接班人", ""))
        received = str(entry.get("领用确认", "")) in ("已领取", "已确认")
        inspected = str(entry.get("检修结论", "")) == INSPECTION_OK
        actions: list[str] = []
        if actor == next_actor:
            if status == "待接领":
                actions.append("接领待验")
            if status == "已送修":
                actions.append("改领备用件")
            if status == "待送检" and inspected:
                actions.append("确认领用")
            if inspected and (status in ("待送检", "已接领") or received):
                actions.append("开巡确认")
        return actions

    # ── 动作 ──
    def _run_action(self, entry_id: int, action: str):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        actor = CURRENT_ACTOR.get()
        if not actor:
            return None, "请先选择操作人，再办理装备交接"
        if action == "接领待验":
            return self._claim_pending_inspection(entry, actor)
        if action == "改领备用件":
            return self._switch_to_spare(entry, actor)
        if action == "确认领用":
            return self._confirm_receive(entry, actor)
        if action == "开巡确认":
            return self._confirm_patrol_start(entry, actor)
        return None, f"动作「{action}」未实现"

    # 接班人从巡护详情页提交接领待验
    def _claim_pending_inspection(self, entry: dict[str, Any], actor: str):
        if actor != str(entry.get("接班人", "")):
            return None, f"只有接班人{entry.get('接班人', '')}可办理接领待验"

        name = str(entry.get("当前装备") or entry.get("原装备", ""))
        equipment = _equipment(name)
        if equipment is None:
            return None, f"装备「{name}」未在装备管理中登记"
        if not active_return_receipt(name):
            return None, f"{name}没有有效的实物归还凭据，归还无效，不能接领待验"

        # 先核实际保管权，再核交接单状态：保管权冲突时给出可执行的冲突说明，
        # 而不是笼统的状态不符。
        holder = str(equipment.get("实际保管人", "") or equipment.get("保管人", ""))
        custody = str(equipment.get("保管状态", ""))
        # 柜台待领表示实物停在双方共用的交接柜台，接班人在柜台接领是合法的保管权转移；
        # 谁先提交谁取得待验保管权，另一方随后提交即视为冲突。
        if custody not in ("柜台待领", "在库", "待检修"):
            return None, (
                f"{name}当前实际保管人为{holder}（{custody or '保管中'}）。"
                "一件装备同一时点只能有一名实际保管人，接领待验未受理；"
                "请与当前保管人当面交接或改领备用件。"
            )
        if entry.get("status") != "待接领":
            return None, f"交接单当前状态为「{entry.get('status', '')}」，不能接领待验"

        equipment["实际保管人"] = actor
        equipment["保管状态"] = "接班待验"
        equipment["保管地点"] = str(entry.get("保管位置") or equipment.get("存放位置", ""))
        equipment["持有依据"] = str(entry.get("交接单号", ""))
        equipment["status"] = "待检修"
        equipment["pending"] = True
        equipment["备注说明"] = f"{now_text()} 由接班人{actor}接领待验，待交检修员"

        entry["当前保管人"] = actor
        entry["status"] = "待送检"
        entry["保管位置"] = equipment["保管地点"]
        entry["备注说明"] = (
            f"{now_text()} {actor}从巡护详情页接领{name}待验，"
            f"检修员应在{equipment['保管地点']}接件"
        )
        return entry, f"{name}已由{actor}接领待验，当前实际保管人：{actor}"

    # 检修不通过后，接班人从原单改领备用件
    def _switch_to_spare(self, entry: dict[str, Any], actor: str):
        if actor != str(entry.get("接班人", "")):
            return None, f"只有接班人{entry.get('接班人', '')}可从原交接单改领备用件"
        status = str(entry.get("status", ""))
        if status not in ("已送修", "检修不通过", "待接领"):
            return None, f"交接单当前状态为「{status}」，不能改领备用件"
        if status != "已送修" and str(entry.get("检修结论", "")) != INSPECTION_FAIL:
            return None, "原装备检修尚未判定不通过，不能改领备用件"

        original = str(entry.get("原装备", ""))
        spare = str(entry.get("备用装备", ""))
        if not spare:
            return None, "该交接单没有登记备用装备"
        spare_equipment = _equipment(spare)
        if spare_equipment is None:
            return None, f"备用装备「{spare}」未在装备管理中登记"
        if spare_equipment.get("status") in ("待维修", "送修中"):
            return None, f"备用装备{spare}当前状态为「{spare_equipment.get('status')}」，不可领用"

        holder = str(spare_equipment.get("实际保管人", "") or spare_equipment.get("保管人", ""))
        spare_custody = str(spare_equipment.get("保管状态", ""))
        # 备用件停在双方共用的装备柜台时，改领即在柜台完成一次当面交接；
        # 已被别的班次领走（非“在库”）则必须先由当前保管人交回。
        if holder != actor and spare_custody != "在库":
            return None, (
                f"备用装备{spare}当前实际保管人为{holder}（{spare_custody or '保管中'}），"
                "应先由当前保管人当面交给接班人再改领"
            )

        spare_equipment["实际保管人"] = actor
        spare_equipment["保管状态"] = "接班待验"
        spare_equipment["保管地点"] = str(entry.get("保管位置") or spare_equipment.get("存放位置", ""))
        spare_equipment["持有依据"] = str(entry.get("交接单号", ""))
        spare_equipment["使用状态"] = f"已改领给{entry.get('巡护班次', '')}"
        spare_equipment["备注说明"] = f"{now_text()} 因{original}检修不通过，改领备用件"

        entry["当前装备"] = spare
        entry["当前保管人"] = actor
        entry["status"] = "已改领备用件"
        entry["检修结论"] = ""
        entry["检修凭据"] = ""
        entry["领用确认"] = "待检修"
        entry["原归还凭据"] = str(entry.get("归还凭据", ""))
        entry["备注说明"] = (
            f"{now_text()} {original}检修不通过，{actor}从原单改领备用件{spare}，"
            f"须重新送检并取得本次检修凭据"
        )
        return entry, f"已改领备用件{spare}，{original}的原归还凭据保留可回查"

    # 接班人在原单确认领用（检修通过后）
    def _confirm_receive(self, entry: dict[str, Any], actor: str):
        if actor != str(entry.get("接班人", "")):
            return None, f"只有接班人{entry.get('接班人', '')}可确认领用"
        if entry.get("status") not in ("待送检", "已接领"):
            return None, f"交接单当前状态为「{entry.get('status', '')}」，不能确认领用"
        name = str(entry.get("当前装备", ""))
        if str(entry.get("检修结论", "")) != INSPECTION_OK:
            return None, f"{name}尚无本次检修通过凭据，不能确认领用"
        equipment = _equipment(name)
        if equipment is None:
            return None, f"装备「{name}」未登记"
        custody = str(equipment.get("保管状态", ""))
        holder = str(equipment.get("实际保管人", ""))
        # 检修通过后，原接班单可接着确认领用：无论是柜台保管还是本班待验，
        # 都由这一步把实际保管权原子地转给接班班次。
        if holder != actor and custody != "待领用":
            return None, f"{name}当前实际保管人为{holder}，不能确认领用"
        if custody not in ("待领用", "已领用"):
            return None, f"{name}的保管状态为「{custody}」，须先完成本次检修再确认领用"

        equipment["实际保管人"] = actor
        equipment["保管地点"] = str(entry.get("保管位置") or equipment.get("保管地点", ""))
        equipment["持有依据"] = f"{entry.get('交接单号', '')}/{entry.get('检修凭据', '')}"
        equipment["保管状态"] = "已领用"
        equipment["status"] = "已领用"
        equipment["pending"] = False
        equipment["使用状态"] = str(entry.get("巡护班次", ""))
        entry["status"] = "已接领"
        entry["领用确认"] = "已确认"
        entry["备注说明"] = f"{now_text()} {actor}凭本次检修凭据确认领用{name}"
        return entry, f"{name}已确认领用，可继续开巡确认"

    # 巡护工作台据此登记开巡确认
    def _confirm_patrol_start(self, entry: dict[str, Any], actor: str):
        status = str(entry.get("status", ""))
        if status not in ("已接领", "待送检"):
            return None, f"交接单当前状态为「{status}」，须先完成接领与检修再开巡确认"
        if actor != str(entry.get("接班人", "")):
            return None, f"只有接班巡护班次{entry.get('接班人', '')}可登记开巡确认"
        name = str(entry.get("当前装备", ""))
        equipment = _equipment(name)
        if equipment is None:
            return None, f"装备「{name}」未登记"
        if not self._has_current_inspection(entry):
            return None, (
                f"{name}没有当次检修通过凭据，不能用于开巡确认。"
                f"请先在交接单{entry.get('交接单号', '')}补办检修并回写检修凭据"
            )
        if str(equipment.get("实际保管人", "")) != str(entry.get("接班人", "")):
            return None, f"{name}当前实际保管人不是接班巡护班次，不能开巡"

        patrol_no, patrol = self._ensure_patrol_entry(entry)
        equipment["status"] = "使用中"
        equipment["保管状态"] = "巡护使用中"
        equipment["pending"] = False
        entry["status"] = "已开巡"
        entry["领用确认"] = "已开巡"
        entry["开巡记录"] = patrol_no
        remark = CURRENT_EXTRA.get().get("remark")
        extra = f"；{remark}" if remark else ""
        entry["备注说明"] = f"{now_text()} 已登记开巡确认，使用{name}{extra}"
        return entry, f"开巡确认已登记：{patrol_no}（使用{name}）"

    def _has_current_inspection(self, entry: dict[str, Any]) -> bool:
        number = str(entry.get("检修凭据", ""))
        if not number:
            return False
        for row in store.rows("equipment_inspection"):
            if (
                str(row.get("检修单号", "")) == number
                and row.get("status") == "已出证"
                and str(row.get("交接单号", "")) == str(entry.get("交接单号", ""))
                and str(row.get("装备名称", "")) == str(entry.get("当前装备", ""))
                and str(row.get("检修结论", "")) == INSPECTION_OK
            ):
                return True
        return False

    def _ensure_patrol_entry(self, entry: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """复用检修通过时已写好的巡护记录，没有则按交接信息补建一条。"""
        number = str(entry.get("检修凭据", ""))
        handover_no = str(entry.get("交接单号", ""))
        return_receipt = str(entry.get("归还凭据") or entry.get("原归还凭据", ""))
        for row in store.rows("patrol_record"):
            if number and number in str(row.get("备注说明", "")):
                patrol_no = str(row.get("巡护记录号") or f"patrol#{row['id']}")
                row["status"] = "已填写"
                row["pending"] = False
                row["巡护日期"] = row.get("巡护日期") or datetime.now().strftime("%Y-%m-%d")
                row["交接单号"] = handover_no
                row["使用装备"] = str(entry.get("当前装备", ""))
                row["原装备归还凭据"] = return_receipt
                return patrol_no, row
        rows = store.rows("patrol_record")
        new_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        patrol_no = f"XL-{datetime.now().strftime('%Y%m%d')}-{new_id:03d}"
        patrol = {
            "id": new_id,
            "status": "已填写",
            "pending": False,
            "abnormal": False,
            "巡护路线": f"接班巡护（交接单 {handover_no}）",
            "巡护人员": str(entry.get("接班人", "")),
            "发现情况": "按计划开巡，待填写发现情况",
            "威胁类型": "",
            "处置措施": "按交接单领用装备后开巡",
            "巡护日期": datetime.now().strftime("%Y-%m-%d"),
            "环境条件": "",
            "备注说明": (
                f"开巡确认 {patrol_no}；使用装备{entry.get('当前装备', '')}；"
                f"交接单{handover_no}；检修凭据{number}；"
                f"原装备{entry.get('原装备', '')}归还凭据{entry.get('原归还凭据', '')}"
            ),
            "巡护记录号": patrol_no,
            "交接单号": handover_no,
            "使用装备": str(entry.get("当前装备", "")),
            "原装备归还凭据": return_receipt,
        }
        rows.append(patrol)
        return patrol_no, patrol

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f, "")).strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        number = str(values.get("交接单号", "")).strip()
        if any(str(row.get("交接单号", "")) == number for row in rows):
            return None, [f"交接单号「{number}」已存在"]
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry.setdefault("当前装备", entry.get("原装备"))
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        entry["领用确认"] = entry.get("领用确认") or "未领取"
        rows.append(entry)
        return entry, []


def _equipment(name: str) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows("equipment_mgmt") if str(row.get("装备名称", "")) == name),
        None,
    )
