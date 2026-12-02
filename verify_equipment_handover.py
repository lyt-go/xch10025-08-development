"""端到端验收脚本：装备接续巡护交接 / 实际保管权互斥 / 检修凭据 / 开巡把关。

每个场景都假设后端是**刚用种子数据初始化**的，因此需为每个 --scenario 单独起一个
干净数据库的服务实例。脚本只发 HTTP 请求，不读写源码或数据库。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import quote

BASE = "http://127.0.0.1:8000"
FAILS: list[str] = []


def call(method: str, path: str, actor: str | None = None, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        return {"ok": False, "message": f"HTTP {exc.code}", "entry": None,
                "_raw": exc.read().decode(errors="replace")}


def act(module: str, entry_id: int, action: str, actor: str) -> dict:
    return call("POST", f"/api/{module}/{entry_id}/actions", actor,
                {"action": action, "actor": actor})


def get(module: str, actor: str, query: str = "size=200") -> dict:
    return call("GET", f"/api/{module}?{query}&actor={quote(actor)}")


def workbench(actor: str) -> dict:
    return call("GET", f"/api/patrol-workbench?actor={quote(actor)}")["交接"][0]


def expect(cond: bool, label: str, detail: str = "") -> None:
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        FAILS.append(label)


def equipment(name: str, actor: str) -> dict:
    rows = get("equipment_mgmt", actor)["items"]
    return next(r for r in rows if r["装备名称"] == name)


def handover(actor: str) -> dict:
    return get("equipment_handover", actor)["items"][0]


def trace(actor: str, hid: int) -> dict:
    return call("GET", f"/api/patrol-workbench/{hid}/trace?actor={quote(actor)}")


def patrols_for(handover_no: str) -> list[dict]:
    rows = get("patrol_record", "李雪茹")["items"]
    return [p for p in rows if p.get("交接单号") == handover_no]


def new_inspection(no: str, handover_no: str, eq: str, place: str, sender: str, verdict: str) -> dict:
    return call("POST", "/api/equipment_inspection", "刘洋", {"values": {
        "检修单号": no, "交接单号": handover_no, "装备名称": eq, "检修地点": place,
        "检修员": "刘洋", "送检人": sender, "检修结论": verdict,
    }})


def issue(inspection_id: int) -> dict:
    return act("equipment_inspection", inspection_id, "出具凭据", "刘洋")


# ───────────────────────────── 场景 ─────────────────────────────

def scenario_flow() -> None:
    """接班接领 → 无凭据不得开巡 → 检修通过 → 确认领用 → 开巡。"""
    print("\n=== 场景1：E7 归还有效、接班接领、检修通过、开巡 ===")
    e7 = equipment("E7", "张凤龙")
    expect(e7["归还有效"] == "有效" and e7["保管状态"] == "柜台待领",
           "E7 已签实物归还，实物停在柜台")
    ho = handover("李雪茹")
    expect(ho["status"] == "待接领", "交接单初始为待接领")
    expect(ho["原归还凭据"] == "RTN-20261202-E7", "原交接单可回查 E7 归还凭据")

    r = act("equipment_handover", ho["id"], "接领待验", "李雪茹")
    expect(r["ok"], "接班人从巡护详情页接领待验", r.get("message", ""))
    e7 = equipment("E7", "李雪茹")
    expect(e7["实际保管人"] == "李雪茹" and e7["保管状态"] == "接班待验",
           "E7 实际保管权唯一转给接班班次")

    # 凭据未到就开班
    r = act("equipment_handover", ho["id"], "开巡确认", "李雪茹")
    expect(not r["ok"] and "检修" in r.get("message", ""),
           "检修凭据未到时不能从巡护开班，并说明补哪一步", r.get("message", ""))

    # 检修员到接班集合点接件并通过
    insp = new_inspection("INS-1", ho["交接单号"], "E7", "接班集合点", "李雪茹", "通过")
    expect(insp["ok"], "检修员在接班集合点登记本次检修", str(insp.get("message")))
    r = issue(insp["entry"]["id"])
    expect(r["ok"], "检修通过出证", r.get("message", ""))
    ho = handover("李雪茹")
    expect(ho["检修结论"] == "通过" and ho["检修凭据"] == "INS-1", "检修结论回写当前交接单")

    r = act("equipment_handover", ho["id"], "确认领用", "李雪茹")
    expect(r["ok"], "原接班单确认领用", r.get("message", ""))
    expect(equipment("E7", "李雪茹")["保管状态"] == "已领用", "E7 转为已领用")

    r = act("equipment_handover", ho["id"], "开巡确认", "李雪茹")
    expect(r["ok"], "巡护工作台登记开巡确认", r.get("message", ""))
    mine = patrols_for(ho["交接单号"])
    expect(len(mine) == 1, "同一交接单只生成一条开巡记录")
    if mine:
        expect(mine[0].get("使用装备") == "E7", "开巡记录记实际使用 E7")
        expect(mine[0].get("原装备归还凭据") == "RTN-20261202-E7", "开巡记录保留 E7 原归还凭据")


def scenario_conflict() -> None:
    """保管员留柜待验 vs 接班人接领待验，同时提交。"""
    print("\n=== 场景2：同一件 E7 的保管权冲突，只有一方被受理 ===")
    ho0 = handover("李雪茹")
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(act, "equipment_mgmt", 8, "留柜待验", "张凤龙")
        f2 = pool.submit(act, "equipment_handover", ho0["id"], "接领待验", "李雪茹")
        keeper, shift = f1.result(), f2.result()
    print("  保管员：", keeper["message"])
    print("  接班人：", shift["message"])
    expect(keeper["ok"] != shift["ok"], "两笔冲突提交恰好一笔被受理")

    e7 = equipment("E7", "张凤龙")
    expect(e7["实际保管人"] in ("张凤龙", "李雪茹"), "E7 有且只有一名实际保管人")
    ho = handover("李雪茹")
    expect(ho["当前保管人"] == e7["实际保管人"], "交接单保管人与装备实际保管人一致")
    tr = trace("李雪茹", ho["id"])
    expect(tr["保管核查"]["结论"] in ("柜台保管待验", "暂交本班待验"),
           "回查原交接单能说明 E7 仍由柜台保管还是已暂交本班", tr["保管核查"]["结论"])
    expect(tr["原装备归还凭据"] and tr["原装备归还凭据"][0]["归还单号"] == "RTN-20261202-E7",
           "回查原交接单能看到 E7 原归还凭据")


def scenario_fail_spare() -> None:
    """E7 检修不通过 → 保管人送修 → 下一班原单改领 E9 → E9 检修 → 开巡。"""
    print("\n=== 场景3：E7 检修不通过，改领 E9 并开巡 ===")
    r = act("equipment_mgmt", 8, "留柜待验", "张凤龙")
    expect(r["ok"], "保管员从装备列表提交留柜待验", r.get("message", ""))
    ho = handover("李雪茹")

    insp = new_inspection("INS-F", ho["交接单号"], "E7", "柜台", "张凤龙", "不通过")
    expect(insp["ok"], "登记 E7 检修不通过")
    r = issue(insp["entry"]["id"])
    expect(r["ok"], "不出通过凭据，检修结论仍回写当前交接单", r.get("message", ""))
    ho = handover("李雪茹")
    expect(ho["status"] == "检修不通过", "交接单进入检修不通过")
    wb = workbench("张凤龙")
    expect("送修" in wb["下一步"], "当前保管人被提示办理送修交件", wb["下一步"])

    r = act("equipment_mgmt", 8, "送修交件", "张凤龙")
    expect(r["ok"], "当前保管人办理 E7 送修交件", r.get("message", ""))
    expect(equipment("E7", "张凤龙")["保管状态"] == "送修", "E7 不再由柜台保管")

    r = act("equipment_handover", ho["id"], "改领备用件", "李雪茹")
    expect(r["ok"], "下一班从原单改领备用件 E9", r.get("message", ""))
    ho = handover("李雪茹")
    expect(ho["当前装备"] == "E9" and ho["原装备"] == "E7", "原单改指向 E9，仍保留原装备 E7")
    expect(ho["原归还凭据"] == "RTN-20261202-E7", "改领后仍可回查 E7 原归还凭据")

    insp = new_inspection("INS-E9", ho["交接单号"], "E9", "接班集合点", "李雪茹", "通过")
    expect(insp["ok"], "为 E9 登记检修")
    r = issue(insp["entry"]["id"])
    expect(r["ok"], "E9 检修通过出证")

    r = act("equipment_handover", ho["id"], "开巡确认", "李雪茹")
    expect(r["ok"], "E9 合格并交接后登记开巡确认", r.get("message", ""))
    mine = patrols_for(ho["交接单号"])
    e9 = [p for p in mine if p.get("使用装备") == "E9"]
    expect(bool(e9), "开巡记录区分实际使用 E9")
    if e9:
        expect(e9[0].get("原装备归还凭据") == "RTN-20261202-E7", "同一条记录保留 E7 原归还凭据")


def scenario_wrong_delivery() -> None:
    """同一笔待验交接分别由保管员/接班人交检，核对哪一方被受理。"""
    print("\n=== 场景4a：接班人先接领，交接双方分别尝试交检 ===")
    ho = handover("李雪茹")
    r = act("equipment_handover", ho["id"], "接领待验", "李雪茹")
    expect(r["ok"], "接班人接领，E7 暂交本班待验", r.get("message", ""))
    expect(equipment("E7", "李雪茹")["实际保管人"] == "李雪茹", "E7 实际保管人为接班人")

    # 保管员已不是当前保管人，试图作为送检人 → 拒绝
    bad = new_inspection("INS-Y-KEEPER", ho["交接单号"], "E7", "柜台", "张凤龙", "通过")
    if bad["ok"]:
        rb = issue(bad["entry"]["id"])
        expect(not rb["ok"], "保管员非当前保管人，交所不被受理", rb.get("message", ""))
    else:
        expect(not bad["ok"], "保管员非当前保管人，登记即被拒", str(bad.get("message")))

    good = new_inspection("INS-Y-SHIFT", ho["交接单号"], "E7", "接班集合点", "李雪茹", "通过")
    expect(good["ok"], "接班人作为实际交件人登记检修")
    rg = issue(good["entry"]["id"])
    expect(rg["ok"], "接班人递交被受理", rg.get("message", ""))
    expect(equipment("E7", "李雪茹")["保管状态"] == "待领用", "检修通过后 E7 待领用")

    # 检修通过后，缺凭据时直接开巡的反例：作废凭据
    ins_list = get("equipment_inspection", "刘洋")["items"]
    current = next(i for i in ins_list if i["检修单号"] == "INS-Y-SHIFT")
    r = act("equipment_inspection", current["id"], "作废凭据", "刘洋")
    expect(r["ok"], "作废本次检修凭据")
    r = act("equipment_handover", ho["id"], "开巡确认", "李雪茹")
    expect(not r["ok"], "凭据作废后不能开巡", r.get("message", ""))


def scenario_wrong_delivery_keeper() -> None:
    print("\n=== 场景4b：保管员先留柜待验，交接双方分别尝试交检 ===")
    r = act("equipment_mgmt", 8, "留柜待验", "张凤龙")
    expect(r["ok"], "E7 留柜待验，实际保管人为保管员", r.get("message", ""))
    ho = handover("李雪茹")

    bad = new_inspection("INS-X-SHIFT", ho["交接单号"], "E7", "柜台", "李雪茹", "通过")
    if bad["ok"]:
        rb = issue(bad["entry"]["id"])
        expect(not rb["ok"], "接班人非实际保管人，其递交不被受理", rb.get("message", ""))
    else:
        expect(not bad["ok"], "接班人非实际保管人，登记即被拒", str(bad.get("message")))

    good = new_inspection("INS-X-KEEPER", ho["交接单号"], "E7", "柜台", "张凤龙", "通过")
    expect(good["ok"], "保管员作为实际交件人登记检修")
    rg = issue(good["entry"]["id"])
    expect(rg["ok"], "保管员递交被受理", rg.get("message", ""))
    e7 = equipment("E7", "张凤龙")
    expect(e7["保管状态"] == "待领用", "检修通过后 E7 待领用，实际保管人仍是保管员")


def scenario_voided_return() -> None:
    """归还凭据作废后，归还不成立：不能交检、不能接领、原交接单被挂起。"""
    print("\n=== 场景5：作废 E7 原始归还凭据 ===")
    r = act("equipment_mgmt", 8, "留柜待验", "张凤龙")
    expect(r["ok"], "保管员先留柜待验", r.get("message", ""))
    r = act("equipment_return", 1, "作废凭据", "张凤龙")
    expect(r["ok"], "作废 E7 实物归还凭据", r.get("message", ""))

    e7 = equipment("E7", "张凤龙")
    expect(e7["归还有效"] == "无效", "装备列表显示归还有效=无效")
    expect(e7["保管状态"] == "归还无效", "实物不再保留“待验”身份")
    ho = handover("李雪茹")
    expect(ho["归还有效"] == "无效", "交接单也显示归还无效")
    expect(ho["status"] == "待接领" and ho["领用确认"] == "归还无效", "原交接单被挂起")

    insp = new_inspection("INS-V", ho["交接单号"], "E7", "柜台", "张凤龙", "通过")
    if insp["ok"]:
        rb = issue(insp["entry"]["id"])
        expect(not rb["ok"], "归还无效时不能出检修凭据", rb.get("message", ""))
    else:
        expect(not insp["ok"], "归还无效时不能登记检修", str(insp.get("message")))

    r = act("equipment_handover", ho["id"], "接领待验", "李雪茹")
    expect(not r["ok"], "归还无效时不能接领待验", r.get("message", ""))
    r = act("equipment_handover", ho["id"], "开巡确认", "李雪茹")
    expect(not r["ok"], "归还无效时不能开巡", r.get("message", ""))


def main() -> int:
    global BASE
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--scenario", required=True,
                        choices=["flow", "conflict", "fail", "delivery", "delivery_keeper", "voided"])
    args = parser.parse_args()
    BASE = args.base
    {"flow": scenario_flow, "conflict": scenario_conflict,
     "fail": scenario_fail_spare, "delivery": scenario_wrong_delivery,
     "delivery_keeper": scenario_wrong_delivery_keeper,
     "voided": scenario_voided_return}[args.scenario]()
    print(f"\n结果：{'全部通过' if not FAILS else str(len(FAILS)) + ' 项失败'}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
