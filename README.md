# 野生动物追踪与研究系统

生态学家、野外考察队员和数据分析师共同追踪野生动物活动轨迹，记录行为观测数据，分析种群迁徙规律后按研究周期汇总报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/PatrolWorkbench.vue    巡护工作台（接领/检修/开巡）
│   ├── src/data/modules.ts              22个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/patrol_workbench.py  巡护工作台接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          持久化数据仓库（跨模块事务）
├── verify_equipment_handover.py  装备交接链路验收脚本
├── run_verification.sh           每个场景起干净后端跑验收
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 物种登记 | `species_register` | 物种档案 | 物种名称、保护等级、分布区域 |
| 追踪设备 | `tracking_device` | 设备档案 | 设备编号、设备类型、佩戴对象 |
| 位置记录 | `location_record` | 位置数据 | 设备编号、经纬度、海拔高度 |
| 行为观测 | `behavior_observe` | 观测记录 | 观测对象、行为类型、起止时间 |
| 栖息地调查 | `habitat_survey` | 调查数据 | 调查区域、植被类型、水源距离 |
| 种群普查 | `population_census` | 普查记录 | 普查区域、目标物种、调查方法 |
| 迁徙路线 | `migration_track` | 迁徙路径 | 追踪个体、起点区域、途经区域 |
| 救护记录 | `rescue_record` | 救护档案 | 救护对象、发现地点、伤病情況 |
| 遗传样本 | `genetic_sample` | 样本档案 | 样本编号、来源个体、样本类型 |
| 巡护记录 | `patrol_record` | 巡护日志 | 巡护路线、巡护人员、发现情况 |
| 影像档案 | `photo_archive` | 影像记录 | 拍摄对象、拍摄地点、影像类型 |
| 研究成果 | `research_output` | 研究产出 | 成果标题、研究主题、作者团队 |
| 威胁评估 | `threat_assessment` | 评估报告 | 评估对象、威胁类别、威胁程度 |
| 装备管理 | `equipment_mgmt` | 装备档案 | 装备名称、装备类型、购入日期、实际保管人、保管状态 |
| 归还凭据 | `equipment_return` | 归还凭据 | 归还单号、装备名称、归还班次、接收保管人 |
| 装备交接单 | `equipment_handover` | 装备交接单 | 交接单号、接班人、当前装备、检修结论、领用确认 |
| 检修凭据 | `equipment_inspection` | 检修凭据 | 检修单号、交接单号、检修结论、检修地点 |
| 公众宣教 | `public_education` | 宣教资料 | 资料名称、宣教主题、目标受众 |
| 合作项目 | `cooperation_project` | 项目档案 | 项目名称、合作机构、项目周期 |
| 数据分析 | `data_analysis` | 分析记录 | 分析主题、数据来源、分析方法 |
| 年度总结 | `annual_summary` | 总结报告 | 报告年份、覆盖物种、主要发现 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
- 动作请求可带 `actor`（操作人）和 `extra`（如检修地点）；涉及谁保管、谁能办的判断都在服务层。
- 固定前缀路由（`/api/patrol-workbench`、`/api/cross/*`）必须排在 `/api/{module}` 之前注册。

## 装备接续巡护交接（E7 / E9 场景）

一条完整链路：上一班归还 → 下一班接领待验 → 检修凭据 → 确认领用 → 开巡确认。

- **唯一实际保管人**：装备档案记 `实际保管人` / `保管状态`。留柜待验（保管员，装备列表）
  与接领待验（接班人，巡护详情）都改变保管权，服务层在同一事务里先核保管人再写入，
  并发时只有一方被受理，另一方收到冲突说明。
- **归还是否有效**：以 `equipment_return` 里状态为「已签收」的实物归还凭据为准；凭据作废后
  归还无效，装备不能再进入待验或出检修凭据。
- **检修凭据回写**：`equipment_inspection` 出具时核实当前保管人实际交件，结论不论通过与否都
  回写当前交接单（`检修结论` / `检修凭据`）。旧凭据（如 `INS-20261128-E7`）不能用于本次开巡。
- **开巡把关**：`POST /api/equipment_handover/{id}/actions {action:"开巡确认"}` 只有当前交接单
  持有当次检修通过凭据时才放行；拒绝信息会指出还缺哪一步。开巡生成的巡护记录同时记
  `使用装备` 和 `原装备归还凭据`，区分实际使用 E9 与 E7 原归还。
- **回查原交接单**：`GET /api/patrol-workbench/{id}/trace?actor=李雪茹` 返回保管核查结论
  （柜台保管待验 / 暂交本班待验）、原归还凭据和检修凭据，以及当前身份可办的下一步。

## 验收

```bash
./run_verification.sh          # 每个场景起独立后端和数据库，逐项断言
```

覆盖：检修通过开巡、保管权冲突、检修不通过改领 E9、交接双方分别尝试交检（谁被受理）、
凭据作废后不能开巡。
