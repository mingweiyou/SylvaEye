# SPEC_02 数据与接口契约：林翼智巡 · SylvaEye

## 1. 核心数据表（保留立项六表及原字段）
- `forest_sectors(id, name, bbox_json, dem_source, osm_roads_json, water_points_json, captured_at)`
- `dem_weather_snapshots(id, sector_id, dem_grid_json, firms_hotspots_json, weather_json, fwi_level, source_metadata_json, fetched_at, checksum)`
- `patrol_missions(id, sector_id, snapshot_id, mode, uav_count, relay_json, routes_3d_json, metrics_json, status, created_at)`
- `telemetry_events(id, mission_id, uav_id, sequence, xyz_json, agl_m, gsd_m_px, los_margin_m, battery_wh, event_type, ts)`
- `fire_incidents(id, sector_id, snapshot_id, delta_t_c, smoke_conf, verdict, evidence_json, spread_geojson, route_json, state, created_at)`
- `dispatch_audit_logs(id, incident_id, actor, action, guard_events_json, payload_json, previous_digest, sha256_digest, signed_at)`

## 2. 核心 REST / SSE 接口契约
- `POST /api/v1/sectors/ingest：请求 {sector_id, mode, snapshot_id?}；响应含 DEM/边界、天气、FIRMS 火点、道路、水源、简化 FWI 级别、risk_grid、数据来源与新鲜度。`
- `POST /api/v1/patrol/plan：原版请求使用 ?contract=r1，字段 {sector_id, snapshot_id, agl_m, uav_count, enable_relay, planner, flight_mode}；响应含多机 3D 航线、LOS/中继建议、能耗与覆盖指标、未覆盖高风险网格。`
- `POST /api/v1/incidents/assess：请求 {sector_id, snapshot_id, delta_t_c, smoke_conf, location, wind_ms, wind_dir_deg, slope_deg}；响应含双指标分诊、15/30/60 分钟教学近似蔓延范围、道路路线、水源点与风险提示。`
- `POST /api/v1/hitl/dispatch：请求 {incident_id, action, route_id, confirmation_token, commander_name, reason, manual_confirmed}；响应含教学审批状态、审计事件 ID 与摘要；该接口不代表真实出动或飞控指令。`
- `GET /api/v1/audit/dispatch/{incident_id}：响应该火情的审批事件、操作者、时间、摘要及校验结果；审计记录只追加，不允许修改或删除。`
- `GET /api/v1/sim/stream/{mission_id}：SSE 基础回放依次推送 event: telemetry 和 event: complete；消息明确标记 simulated=true，仅用于任务仿真回放。`
## 3. 1.4 版字段与兼容策略

数据库初始化见 [schema.sql](spec/schema.sql)，接口模型见 [contracts.py](app/models/contracts.py)，前端见 [api.ts](frontend/src/api.ts)。字段名沿用 snake_case。SQL 中的 JSON 列经仓储层解码后供接口返回。测试 `tests/integration/test_original_contract.py` 会从本文读取六表字段和六条路径，与实际 SQLite 和运行时 OpenAPI 逐项比对。

- 摄取的 `mode` 选择 `snapshot_only` 或 `online_preferred`。实际来源方式在 `source_metadata_json` 内逐源记录。缺失 DEM 拒绝规划，其他源独立标明缺失或回退。
- 地区气象对照使用独立只读接口 `GET /api/v1/sectors/{sector_id}/weather?snapshot_id=...`。后端核对样区与快照归属，按样区中心查询 Open-Meteo 模型数据。返回模型时刻、获取时刻、到期时刻及六项气象指标。风速和阵风使用 m/s，阵风缺失返回 null。超时、过期或格式错误时单独提示，不使用快照冒充在线数据。查询不写快照或数据库，不参与基站定位、航线、风险或火情计算。
- 规划表保留历史 `mode` 列，新记录该列为空。新增 `mission_mode` 表示防火或森林健康，`planner` 表示分配策略。`flight_mode` 区分仿地与定高预览。`metrics_json.workflow` 保存各阶段，`replan_of` 关联受阻原任务。
- 研判保留原请求的风速、风向和坡度字段供旧客户端传递，服务端按快照天气与 DEM 计算。`location` 使用经度、纬度顺序。审批需要绑定已校验的同样区同快照 `mission_id`。`routing.resource_review` 冻结模拟资源和未核验提示。
- 批准需 `action=approve`、`manual_confirmed=true`、有效路线和令牌，操作者与理由非空。拒绝同样需要操作者和理由。旧请求不能免除批准条件。`dispatch_audit_logs.canonical_version` 用于区分摘要版本。
- 遥测 `sequence` 是单机序号，跨机断点用 SSE `id` 和 `Last-Event-ID` 或 `after`。定时回放可带 `ping`，选中演练可增加 `incident`。订阅收到 `complete` 后关闭，已消费结束事件的游标返回 204。消息均为教学仿真。

## 4. 可复现的原版规划请求

先摄取 `liangshan_4km` 并确认快照编号。以下请求使用原版七字段，适配器仅将任务类型确定为 `wildfire`，其余护栏与新版共用。

```http
POST /api/v1/patrol/plan?contract=r1
Content-Type: application/json

{"sector_id":"liangshan_4km","snapshot_id":"liangshan_4km_20261216","agl_m":100,"uav_count":1,"enable_relay":false,"planner":"uniform_single","flight_mode":"terrain_following"}
```

工作台使用同一路径，省略查询参数并明确传入 `mission_mode`。默认请求漏掉该字段、原版请求混入新版字段均返回 422。可选 `thermal_case`、`replan_of` 只供新版使用。完整接口及响应见 [OpenAPI](spec/openapi.yaml)。

## 5. 1.5 增量契约

`GET /api/v1/patrol/plan` 无需参数，返回 `SectorSummary[]` 公开目录。工作台的「验收诊断」通过 `fetchPlanningCatalog` 读取目录，`POST /api/v1/patrol/plan` 仍执行真实规划校验。外部网页不能读取保存的航线和执行实际业务写入。

`source_freshness` 新增可空的 `origin_snapshot_id`。在线调用失败时保留同区离线版本、原采集时间与降级原因。重新读取混合快照时使用清单内的 `fallback_sources` 回溯。无有效 DEM 时不能生成航线。

`complete` 包含 `mission_id`、`simulated=true`、`event_id` 和 `total`。终止编号为 `total+1`。重复消费结束游标返回 204，非法游标返回 422。断线重连沿用全局游标，旧连接的重复事件不更新进度。

## 6. 1.6 校验与诊断

核心六表和已有业务接口字段沿用上一版。快照声明缺失优先于文件内容。缺 DEM 或天气时拒绝接入，缺 FIRMS 时拒绝风险加权规划，缺道路时地面绕行不可用。SSE 发送前按原航线核对持久化帧，数据损坏返回 409 `REPLAY_INCOMPLETE`，不推进任务。

本机评审进程的 `GET /review/status` 提供最近 100 条诊断记录。记录按 `seq` 排序，`rows` 为规划目录条数，`empty_object` 和 `code` 标识空对象校验。`group` 是当前进程内的临时来源分组。诊断仅用于排障，不能认证访问者身份。

## 7. 1.7 来源与教学分类

样区按 `source_freshness` 的 `source_mode`、`status`、`source_time`、`snapshot_time` 和 `fallback_reason` 展示来源与回退。缺失与有效空结果分开显示。缺失地形或天气阻止加载，热异常缺失时拒绝加权规划，道路缺失时提示通行不可判定。

新研判的 `triage` 包含 `method`、`input_origin` 和 `sensor_fusion`，分别取 `dual_indicator_rules`、`scenario_input` 和 false。分类依据是演练输入的温升与烟羽置信度。历史工单保留原有证据，不重写审计记录。`spread.teaching_approximation` 表示蔓延只作教学演示。

外部规划探测在本机诊断里仅记录 GET 无请求体和通过白名单检查的空对象 POST。跨域写入业务数据仍被拒绝。

## 8. 1.8 高风险区管理

- 获取样区时返回 `base_risk_grid`、`risk_grid`、`high_risk_count`、`high_risk_threshold`、`risk_layer`。人工层包含 `revision`、`cells`、`operator`、`reason` 和 `updated_at`。初始版本为 0。
- `PUT /api/v1/settings/risk-layer` 接收 `sector_id`、`snapshot_id`、当前 `revision`、全部人工 `cells`、`operator`、`reason`。格子使用从左上角起算的零基 `row`、`col` 和 `level`（high 或 low）。删除一格恢复原始权重，空数组全部还原。接口返回后端重算的权重与版本。编辑不写入原始快照。
- SQLite 附表 `risk_layer_versions` 按样区、快照、版本保存记录。写入使用固定 SQL，事务内检查版本。并发冲突或未载入快照返回 409，坐标重复、越界、无可用 FIRMS 数据或输入错误返回 422。评审网页只读，不能跨站编辑。
- 当前规划请求可带 `risk_revision`，后端读取数据库，不接受客户端注入风险矩阵。版本冲突时不签发任务。规划指标返回 `risk_revision`、`manual_high_cells` 和 `manual_low_cells`。兼容旧请求。

### 智能体只读对话

`POST /api/v1/agent/command` 的 `agent_mode=chat` 仅用于本机在线问答。请求含 `text`（最多 1500 字符）、可选 `provider`、`chat_history`（最多 4 对 question 和 answer，每条分别最多 1500、4000 字符）与 `chat_mission_id`。后端按样区和快照核对任务归属，只提供选定的仿真指标。响应 `message` 为纯文本，`command` 和工具字段为空。对话不创建任务、工单或审批，模型失败不回退执行。原模板和在线工具模式保持独立。
