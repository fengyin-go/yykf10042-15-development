# 航标巡检调度中心

接收巡检任务请求，分配可过期的航道巡检租约并核对完成回执与设备状态上报。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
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
| 航标登记 | `beacon` | 航标 | 航标编号、航标类型、安装位置 |
| 航段划分 | `waterway` | 航段 | 航段名称、起点坐标、终点坐标 |
| 巡检路线 | `route` | 巡检路线 | 路线名称、包含航段、巡检周期 |
| 巡检排期 | `schedule` | 巡检排期 | 计划日期、巡检路线、船员班组 |
| 船员档案 | `crew` | 船员 | 船员姓名、技术等级、证书编号 |
| 巡检报告 | `inspection` | 巡检报告 | 报告日期、巡检路线、巡检结果 |
| 维修记录 | `maintenance` | 维修记录 | 维修日期、维修内容、更换部件 |
| 故障上报 | `fault` | 故障上报 | 故障时间、故障现象、影响范围 |
| 备件管理 | `sparepart` | 备件 | 备件名称、规格型号、现有数量 |
| 气象记录 | `weather` | 气象记录 | 记录日期、风速风向、浪高等级 |
| 船舶轨迹 | `vessel` | 船舶轨迹 | 船舶名称、轨迹时间、途经航段 |
| 航行通告 | `notice` | 航行通告 | 通告编号、发布单位、发布时间 |
| 灯光检测 | `light` | 灯光检测 | 检测日期、光强读数、闪烁频率 |
| 电源状态 | `power` | 电源状态 | 航标编号、电池电压、太阳能板功率 |
| 信号测试 | `signal` | 信号测试 | 测试时间、信号频率、信号强度 |
| 浮标定位 | `position` | 浮标定位 | 浮标编号、当前经度、当前纬度 |
| 塔台巡检 | `tower` | 塔台巡检 | 塔台编号、结构评估、防腐状态 |
| 电池日志 | `battery` | 电池日志 | 电池编号、安装日期、预期寿命 |
| 太阳能板 | `panel` | 太阳能板 | 板体编号、额定功率、清洁日期 |
| 通信检查 | `commcheck` | 通信检查 | 检查时间、通信设备、信号质量 |

## 通告更正批量补送工作流

在通用资源框架之上，`notice`（航行通告）与 `vessel`（船舶轨迹/船次）之外新增了五个
领域对象（同一 SQLite 仓库的模块记录，服务见 `backend/app/services/{correction,delivery,detour,slot,todo}.py`，
领域规则与状态机在 `backend/app/domain/`，专用接口在 `backend/app/routers/workflow.py`）：

| 模块 key | 对象 | 说明 |
| --- | --- | --- |
| `correction`（别名 `corrections`/`notice_correction`） | 通告更正 | 更正聚合，持有通告代码（H8）、适用航段（X6）、有效期（08:00–10:00） |
| `delivery`（别名 `deliveries`/`receipt`/`notice_delivery` 等） | 船次通告送达单 | 按「更正 × 轨迹船次」幂等保留的送达回执，状态 `待签收 → 已签收` |
| `detour`（别名 `detours`/`route_change` 等） | 改道单 | `待确认 → 已接受 → 已取消`；只有已合法办成（已接受）的改道可取消 |
| `slot`（别名 `slots`/`x8_slot`/`backup_slot` 等） | X8 备用通行时段 | 申请即 `已占用`，核查通过后 `已通行`，可 `已释放` |
| `todo`（别名 `todos`/`notice_todo` 等） | 通告待办 | 送达回写台账与原 X6 办理资格（`待处理/处理中/已完成/已撤销`） |

核心业务规则：

- **范围**：补送只覆盖「有效期闭区间内通过适用航段」的船次。`H8` 默认限制 `X6`
  （`app/domain/rules.py` 的 `NOTICE_SCOPE_RULES`），时间/航段字段支持中英文别名与
  `08:00-10:00`、`2026-12-02 08:20` 等宽松格式；07:50 与非 X6 航段的轨迹会被排除并给出原因。
- **按航次保留**：同一船名（如远航号）的两次航行是两条 `vessel` 轨迹记录，送达单按轨迹 id
  分别生成、分别保存，单号互不相同。
- **并发幂等**：批量补送与单笔更正并发提交时，所有跨模块写操作在
  `Store.edit_modules` 的单个 `BEGIN IMMEDIATE` 事务内完成，以 `更正id::轨迹来源v轨迹id`
  为幂等键；重复提交只保留原送达单（`send_count`/事件可追加），不产生重复待签收。
- **签收不重开**：送达单已签收后再次发送 H8 或重复签收，只返回原回执
  （`签收回执号`、`签收时间`、`签收人` 不变）。
- **回写与改道**：确认签收把送达结果回写到对应「通告送达」待办（`已完成`）；
  送达单的 `改道确认` 动作同时完成签收、接受关联改道单、更新船舶轨迹改道信息并建立
  本航次的 X6 资格待办。
- **X8 备用时段**：航次更正未办结也可先申请并占用 X8 时段；现场核查
  （`GET /api/correction/slots/{id}/eligibility`）要求
  `时段已占用 + 改道已接受 + 原 X6 办理资格已实际撤销` 三者同时满足，否则返回
  `can_use=false` 与阻断原因，`放行通行` 会被拒绝。
- **X6 待办可继续**：X8 申请、更正发送、旧改单确认并发时不会关闭原 X6 待办；
  可对其 `继续办理`。已接受的原改道办理 `取消改道` 会把本航次 X6 资格置为 `已撤销`，
  也可直接对 X6 待办执行 `撤销X6资格`。

专用接口（报文同时兼容扁平字段与 `{"values": {...}}`）：

```text
GET  /api/correction/state                         全量工作流快照与汇总
POST /api/correction/scope-preview                只读范围预览（命中/排除及原因）
POST /api/correction/send                         通告更正发送（批量或单笔）
POST /api/correction/batch-send | single-send     批量补送 / 单笔发送
GET  /api/correction/deliveries?status=待签收     送达单列表（可查哪一次还没送到）
POST /api/correction/deliveries/{id}/sign         确认签收（幂等）
POST /api/correction/deliveries/{id}/detour-confirm  凭送达单办理改道确认
POST /api/correction/detours | /detours/{id}/confirm | /detours/{id}/cancel
POST /api/correction/slots/apply                  申请 X8 备用时段（先占，幂等）
GET  /api/correction/slots/{id}/eligibility       现场核查结论
POST /api/correction/slots/{id}/check | /pass | /release
GET  /api/correction/todos
POST /api/correction/todos/{id}/continue | /complete | /revoke-x6
POST /api/notice/{notice_id}/correction-send      通告维度直接发起补送
POST /api/vessel/{vessel_id}/correction-send     船次维度直接发起单笔更正
```

同样的动作也可走通用资源接口，例如：

```bash
curl -X POST http://127.0.0.1:8000/api/notice/1/actions \
  -H 'Content-Type: application/json' -d '{"action":"批量补送通告更正"}'
curl -X POST http://127.0.0.1:8000/api/delivery/1/actions \
  -H 'Content-Type: application/json' -d '{"action":"确认签收","values":{"signer":"远航号大副"}}'
curl -X POST http://127.0.0.1:8000/api/detour/1/actions \
  -H 'Content-Type: application/json' -d '{"action":"取消改道"}'
```

前端工作台新增「更正补送工作台」页面（路由 `/correction-flow`，`frontend/src/views/CorrectionView.vue`），
提供范围配置、船次登记、送达单签收/改道确认、改道单与 X8 时段、通告待办的一体化操作；
五个新模块也已登记进 `src/data/modules.ts`，可通过 `/delivery`、`/detour`、`/slot`、`/todo`、
`/correction` 使用通用工作台。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
