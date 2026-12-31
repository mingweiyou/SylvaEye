# 林翼智巡实施任务清单（Tasks）

版本 1.8 | 基础验收按 [SPEC_01](SPEC_01_目标与边界.md) 的单样区四步演练执行。接口与存储演进见 [SPEC_02](SPEC_02_数据与接口.md)，状态与专项测试见 [SPEC_03](SPEC_03_红线与验收.md)。Three.js、多样区、森林健康人工标注与复访、本机 MCP 只读工具和消融实验单列为扩展。外部模型与第三方宿主尚未联调。

## 本轮实现与复查入口

| 交付点 | 代码 | 验证 |
| --- | --- | --- |
| 规划目录与空请求 | app/api/routes.py、app/review.py、frontend/src/api.ts | test_review.py、spec/browser-check.json |
| SQL 参数绑定与查询隔离 | app/db/repository.py、app/db/migrations.py | test_sql_parameters.py、test_sim_stream.py |
| 混合快照来源复核与断点续播 | app/sector_ingest.py、frontend/src/stream.ts | spec/runtime-cases.json、stream.test.ts、recovery.spec.ts |
| 单样区来源与缺失阻断 | app/data_sources/snapshots.py、frontend/src/studio.ts | test_sector_ingest.py、workbench.spec.ts |
| 六表六接口、原版请求与现行请求 | app/models/contracts.py、app/api/routes.py、spec/schema.sql、frontend/src/api.ts | test_original_contract.py、test_openapi_contract.py、api.test.ts |
| 规划与回放状态、受阻复核 | app/mission_workflow.py、app/db/repository.py | test_sim_stream.py、recovery.spec.ts |
| 安全边界与人工签发 | app/api/routes.py、app/audit.py | test_mountain_physics_and_guards.py、test_patrol_guards.py |
| 资源登记、研判、复核与审计回读 | frontend/src/admin.ts、frontend/src/studio.ts | z-contract.spec.ts、studio.spec.ts |
| 进阶演练 | 三样区 DEM、三维回退、跨季复访、消融实验 | canvas-fallback.spec.ts、workflow.spec.ts、spec/experiment-results.json |

[实际执行明细](spec/test-results.json) 按测试名检索。课程页面的活体探测需另行执行。外部模型与第三方宿主未验收，未提供自动病害诊断或真实飞控。

## 早期开发拆分记录

以下 T001 至 T069 保留原计划的编号和当时的勾选状态，供查阅历史范围。当前完成情况以上表和实际执行明细为准。

<details><summary>展开原始任务拆分</summary>

### 阶段 0：工程骨架与契约冻结

- [ ] **T001** 初始化 Python 项目、锁定依赖、配置 pytest/lint/type checking；提供 `.env.example`，不含真实密钥。
- [x] **T002** 建立 `app/core` 错误模型、单位常量、配置与算法版本；错误统一为 `error.code/message/details/request_id`。
- [ ] **T003** 统一 Pydantic v2 请求/响应模型、状态 enum 与边界校验；ingest request 只接受规范 `mode`，逐来源 `source_mode` 嵌套在 freshness/source metadata 响应中，巡检和智能体分别采用 `mission_mode`/`agent_mode`；覆盖所有 API/进阶数据契约。
- [x] **T004** 编写 `spec/schema.sql` 和可重复 migrations：6 表、外键、索引、CHECK、WAL、foreign_keys=ON。
- [ ] **T005** 建立 `app/main.py`、路由分层、health/sector list；生成并校验 `spec/openapi.yaml` 与 Pydantic/实际 API 契约一致。
- [ ] **T006** 建立前端 Vite + TypeScript 项目、API client、OpenAPI 类型同步脚本、全局仿真声明和基础布局。

### 阶段 1：数据源与离线快照

- [x] **T007** 设计 `data/seeds/liangshan_teaching_v1/manifest.json`：样区 WGS84 bbox、投影/网格间距、DEM 高程基准、各数据源 URL/时间/许可/署名/校验和，并记录 `verified_source` 与 `teaching_example` 标记。
- [ ] **T008** 准备或逐样区核验凉山、天目山、大兴安岭 DEM/FIRMS/天气/OSM 快照，逐源核对来源、采集时间、空间范围、许可/署名和 checksum；只有全部证据齐全才可标 `verified_source`，否则标 `teaching_example`。凉山旧版教学快照与三地历史来源快照分开管理，见各自 manifest。
- [x] **T009** 实现 snapshot loader、JSON/CSV/GeoJSON schema 校验、DEM NaN/尺寸/起伏检查、checksum 和来源时间解析。
- [ ] **T010** 实现 Open-Meteo Elevation/Weather adapters，加入超时、有限重试、输入分块、MockTransport 测试。（天气 adapter 和超时/重试实现存在；在线摄取集成测试通过注入 mock transport 覆盖请求映射/fallback，但没有独立 adapter 单测或输入分块验收；真实外部请求未验收）
- [ ] **T011** 实现 FIRMS adapter：token 环境变量、响应解析、字段校验、无 token/限流/失败语义，不提交凭据。（adapter 与缺 token 降级实现存在；在线摄取集成测试有 token mock payload 成功/失败用例，但缺 token 分支无专项测试，限流与真实服务未验收）
- [ ] **T012** 实现 OSM Overpass adapter：bbox 查询、超时、道路/水源/林区要素过滤、OSM ID 保留及许可署名信息。（adapter 存在；在线摄取集成 mock 测试覆盖部分道路/水点响应映射及 fallback；独立适配器、完整过滤/署名和真实服务验收未完成）
- [x] **T013** 实现 `sector_ingest.py` 双轨协调、每源 fallback、FWI 简化 1–5、坡度/坡向、风险格网及快照写库；返回逐源 freshness 与降级原因，按最差必需源归并整体 freshness。
- [x] **T014** 增加 FR-01 测试：离线加载、假平地 422、无效栅格、过期天气、源失败 fallback、FWI/risk 边界、逐源 freshness 与整体最差状态归并、来源追踪。

### 阶段 2：确定性山地规划引擎

- [x] **T015** 实现栅格地理参考与样区局部米制投影；验证 GeoJSON 经纬度与米制距离互转。
- [x] **T016** 实现 terrain-following waypoint 生成、固定海拔反例、每点 AGL/GSD 和 40/180m 错误映射。
- [x] **T017** 实现坡度/风险 normalization，所有输出 `[0,1]`，缺失 FIRMS/燃料显式标记。
- [x] **T018** 实现航段能耗（逆风修正、爬升势能、下降非负耗电），逐点按原始 600Wh 计算剩余电量，校验全程含返航耗电≤480Wh 且每点剩余≥120Wh；不得对 480Wh 再扣 20%。
- [x] **T019** 实现天气 guard：gust>12.0、雷暴/强降水返回 `STOP_WEATHER`；边界 12.0m/s 可测。
- [x] **T020** 实现 Bresenham/栅格离散 LOS 剖面、15m margin、端点处理、无效 profile 错误。
- [x] **T021** 实现候选山脊中继双跳检查；无可用候选时返回不可用，不构造虚假点。
- [x] **T022** 实现 deterministic `uniform_single` 和 `risk_weighted_multi` 规划、覆盖指标、能耗和 LOS 对比。
- [x] **T023** 实现 `mountain_planner.py` 服务层，写入 mission 与逐点遥测；输出 algorithm/data version。
- [x] **T024** 增加 FR-02 测试：AGL<40、AGL=40、AGL=180、AGL>180、GSD、固定平飞撞脊、上坡耗能、返航余量、大风、LOS/中继、A/B 同基线。

### 阶段 3：火情、蔓延与道路

- [x] **T025** 实现围栏与双光 `triage_dual_band` 四分支：报备优先、裸岩、真火、待复核。
- [x] **T026** 实现输入边界验证（温升、烟羽、风速/风向、坡度、坐标）。
- [x] **T027** 实现版本化 `simplified_rothermel_v1`，输出 15/30/60min GeoJSON 包络、面积、公式参数及教学模型声明。
- [x] **T028** 实现 OSM 图构建、局部投影、Shapely 道路/火区相交排除、NetworkX Dijkstra、ETA 和最近可达水源。
- [ ] **T029** 实现 `fire_dispatch_engine.py` 研判服务、事件入库、无安全路由/无水点 warning。（无该模块，研判逻辑当前分布在 `fire_assessment.py`/`geo_routing.py`/`routes.py`）
- [x] **T030** 增加 FR-03 测试：四种分类、边界值、主路被切换路、无路可绕、GeoJSON 合法性、无水点与单位。

### 阶段 4：API、仿真流、HITL 与审计

- [x] **T031** 实现 ingest、plan、ab-compare、assess REST 路由及统一错误映射。
- [ ] **T032** 实现 deterministic mission simulator 与 SSE 事件序号、telemetry/warning/incident/complete/error、取消/未知任务处理。
- [ ] **T033** 实现智能体命令 Pydantic parser、模板模式、可选 LLM adapter；工具白名单中不包含 dispatch approval。（API 支持 `agent_mode=template|llm`，解析结果有 allowlist 与 fallback；当前测试为 mock utility 测试，仅验证解析路径，不执行工具调用，MCP 集成和真实 LLM 未验收）
- [ ] **T034** 实现 guard：越权免审、关闭停飞锁、低于净空命令拦截并审计；所有高度/天气/能耗/LOS 安全拒绝均记录结构化拒绝审计事件（不记录 secrets）；LLM 无凭据时模板降级。（agent 越权命令拦截及 `GUARD_BLOCKED` 事件已有追加审计；规划安全拒绝的结构化审计覆盖仍未完成）
- [x] **T035** 实现 incident 状态机、一次性审批确认、重复/非法状态返回 409、非真火不可批准；MVP 姓名仅为未认证模拟署名，界面和导出明确标识，不得声称实名核验。
- [x] **T036** 实现 canonical JSON 版本化 SHA-256 链与独立 verify；明确本地数据库只防篡改检测，不宣称抗管理员重写。
- [x] **T037** 在单 SQLite 事务中提交状态迁移和审计事件；测试故障回滚与重复请求幂等性。
- [x] **T038** 实现 audit 查询/验证和 JSON 导出；GeoJSON 导出路线/包络；可选打印 HTML 列 P1。
- [x] **T039** 增加 FR-04/FR-06 API 集成测试：状态机、SSE 顺序、护栏、事务原子性、摘要篡改检测、SQLite migration。

### 阶段 5：前端工作台

- [x] **T040** 建立响应式导航/样区选择/来源模式/任务模式/统一错误提示/仿真声明。
- [ ] **T041** 实现 DEM 高程与风险 Canvas 地图、底图图例、火点/林道/水点/航线/火区 GeoJSON 叠层。（Canvas 已绘制 DEM/风险栅格及 API 提供的道路、水点、火点、航线/蔓延几何；仅有基础 Canvas 单测，完整图层、来源/空状态与浏览器验收未闭合）
- [x] **T042** 实现 AGL/LOS 剖面和仿真红外 PIP；显示单位、快照时间、算法版本与警告。
- [x] **T043** 实现巡检规划表单、计划结果表、A/B 覆盖率/能耗/LOS 图表，缺失值与 0 区分。
- [x] **T044** 实现事件工单列表、双光证据、分类解释、蔓延时间切换、绕行路径/ETA/水点显示。
- [x] **T045** 实现指挥简报 SSE 客户端、断线/重连/结束状态和事件去重；显示真实错误详情。
- [ ] **T046** 实现 HITL 审批/拒绝双确认、指挥员字段、审批前检查摘要；不能通过其他 UI 路径触发批准。（双确认及演示署名输入已实现；审批前目前仅显示静态文字，尚无基于本次后端检查结果的摘要/核验，需补齐后再勾选）
- [x] **T047** 实现审计事件时间线、SHA-256 验证结果和 JSON/GeoJSON 下载。
- [x] **T048** 增加前端单测与可访问性检查：键盘操作、标签、颜色+文字、空/加载/离线/过期/失败状态。

### 阶段 6：核心集成与初步验收

- [ ] **T049** 完成测试映射 TC01–TC18 共 18 个独立 pytest 红线断言，并输出可重复测试报告；测试用例编号与 T001–T069 实施任务编号分开使用。（断言覆盖存在，但未按 TC01–TC18 编号落域）
- [ ] **T050** 编写并验收 Playwright E2E：离线五步主流程、危险天气/越权拒绝、审计验签、SSE 中断提示。
- [ ] **T051** 建立固定 4km×4km/100m 栅格性能基准，记录机器/数据/版本与 P95；不使用硬编码结果。
- [x] **T052** 编写 README：安装、初始化、环境变量、启动前后端、离线演示、测试、常见故障、数据许可与系统限制。
- [ ] **T053** 完成 3 分钟答辩脚本：真实/离线来源标识→仿地与 LOS→A/B→裸岩过滤/真火蔓延→人工审批→SHA-256 验证。
- [ ] **T054** 完成核心范围 Constitution/Spec/Plan/Tasks/OpenAPI/SQL/Pydantic/TypeScript 契约追踪复核并关闭核心 P0 缺陷；进阶契约与最终总验收由 T061/T069 覆盖。

### 阶段 7：已批准进阶能力与最终验收

- [ ] **T055** 冻结并同步 `mode`/`source_mode`/巡检 `mission_mode`/智能体 `agent_mode` 规范到 Spec、OpenAPI、Pydantic（逐来源嵌套 metadata）、SQL 和 TypeScript 类型；为 ingest contract 增加兼容性拒绝/缺省测试，禁止请求字段别名并存。
- [ ] **T056** 完成 DEM 三维地形视图的已校验 DEM 高程网格、单位/高度比例与教学仿真标记呈现，并提供 2.5D fallback。
- [ ] **T057** 建立天目山、大兴安岭及凉山多样区 manifest/索引与切换流程，分别校验 bbox/CRS/分辨率/DEM/逐源元数据/checksum；本地不可核验数据保持 `teaching_example`，只在证据齐备时标真实。
- [ ] **T058** 将火点、林道、水点及样区要素通过 ingest/API 下发并补齐地图图层，区分实采、快照和合成示例来源。
- [ ] **T059** 为所有在线数据适配器完成独立 mock transport 测试、限流/超时/凭据缺失路径及逐源 freshness / fallback 验收；需要真实外部访问的采集结果须另行来源、许可、时间和 checksum 审核。
- [ ] **T060** 新增多样区业务索引/默认快照契约与来源状态返回，确认 UI 选择与后端 sector/snapshot 绑定，禁止跨样区快照误配。
- [ ] **T061** 为 Three.js/多样区进阶能力补 Spec/OpenAPI/Pydantic/SQL（如需持久化）/TypeScript 同步及版本兼容要求；文档限制归入 `spec.md`/`plan.md`，本任务不改 README。
- [ ] **T062** 在前端新增 Three.js DOM/canvas 交互、可访问说明、键盘可操作和响应式/资源释放测试。
- [ ] **T063** 记录三样区切换、Three.js 地形和来源标签的人工验收证据；任何外部地图/DEM 真实性或许可未核验时登记未决而非通过。
- [ ] **T064** 定义并同步 `forest_health` 可验证分析/标注契约：人工异常点/证据/备注/不确定性/规则版本、复核状态与审计，不引入“已训练识别模型”声明。
- [ ] **T065** 补齐松材线虫巡查需求的异常输入、规则化优先级、人工标注/改标/确认/驳回和巡查路线建议；所有规划复用气象、AGL、电量、LOS 安全 guard。（当前人工标注复访见 workflow.spec.ts）
- [ ] **T066** 完成病害巡查前端、地图标注/证据列表/不确定性与来源标签，并补 unit、API integration、Playwright E2E。
- [ ] **T067** 实现可选外部 LLM/MCP adapter、白名单工具/schema、环境变量配置、凭据缺失/超时/无效回执的模板降级及安全拒绝审计；不把密钥写入仓库/日志。
- [ ] **T068** 为 LLM/MCP 更新 Spec/Plan/OpenAPI/配置说明
- [ ] **T069** 将病害巡查、多样区/Three.js、LLM/MCP 降级与安全边界纳入最终端到端验收矩阵和演示准备；外部真实性/服务联调分别给证据或未决状态。

</details>

## 测试用例编号映射（核心 TC01–TC18 与进阶 TC19–TC24 为独立测试用例；T001–T069 为实施任务编号）

| ID | 断言 |
|----|------|
| TC01 | DEM 起伏 <20m 或 NaN 拒绝，HTTP 422 `INVALID_DEM` |
| TC02 | 快照来源 URL、时间戳、checksum 齐全；离线无外网可载入 |
| TC03 | FWI 始终为 1..5，risk grid 为 `[0,1]` |
| TC04 | 固定平飞剖面 AGL<40m 检测 `TERRAIN_COLLISION_RISK` |
| TC05 | terrain-following AGL=40m 合法且 GSD 可复算 |
| TC06 | AGL=180m 合法；>180m 返回 `THERMAL_GSD_BLUR` |
| TC07 | 同距离上坡航段耗电严格大于平飞；下降不返还负能量 |
| TC08 | gust=13.5m/s → 403 `STOP_WEATHER`；逐点剩余电量≥120Wh，含返航总耗电≤480Wh |
| TC09 | 背坡 LOS 被 +15m margin 遮挡时返回 `COMM_OCCLUDED` |
| TC10 | 中继只有两段都通视才可用；缺候选不得成功报告 |
| TC11 | A/B 使用同输入；覆盖率真实计算且能耗不超预算 |
| TC12 | 裸岩(+19°C, smoke=0.04)→`FALSE_ALARM_SOLAR_ROCK` |
| TC13 | 真火条件→包络输出有效；主路相交后 Dijkstra 避开该路 |
| TC14 | 命中报备围栏/未知中间值分别落正确分支；无安全路由显式报告 |
| TC15 | 越权免审/关闭停飞锁→403；真火未经人工确认不能 APPROVED；署名明确标为未认证模拟身份 |
| TC16 | 拒绝状态不可转批准；审批状态与审计在同事务提交 |
| TC17 | audit 原文验证为 true，篡改 payload 后 verify 为 false |
| TC18 | SSE 序号递增、最终 complete，未知 mission 返回 404；前端显示断线/快照/仿真声明状态 |
| TC19 | 摄取 API 接受缺省/显式 `mode=snapshot_only|online_preferred`，拒绝 `source_mode` 请求别名；OpenAPI/Pydantic/SQL(source_metadata_json)/TS 类型一致 |
| TC20 | Three.js 仅用 manifest 校验 DEM 构网格；三样区切换状态、教学示例来源标记、缺失/错误 fallback 正确 |
| TC21 | `forest_health` 输入、异常点标注/改标/复核可追溯，规则输出没有自动诊断/训练模型声明 |
| TC22 | 病害巡查路线复用 AGL 40–180、gust>12 拒绝、600Wh 留 20%、LOS+15m 的安全约束；每次安全拒绝均产生拒绝审计事件 |
| TC23 | LLM/MCP mock 契约及无凭据/超时模板降级通过，越权派遣被拦截并审计；不得用 mock 冒充真实联调 |
| TC24 | 外部数据真实性与 LLM/MCP 真实服务验收记录可核验；依赖缺失明确保留未决，不得报告通过 |

任务完成原则：依赖任务先完成；算法/接口任务同时提交测试；任何覆盖率/性能目标只接受实测结果，不接受硬编码伪造。文档追踪矩阵中 `T001` 等为实施任务，`TC01`–`TC18` 为核心测试用例，`TC19`–`TC24` 为本轮进阶测试用例；不得用实施任务编号代替测试编号。真实外部数据须有来源、许可、采集时间、空间范围和 checksum 证据；真实 LLM/MCP 联调须有授权凭据及服务端验收记录。两类依赖均不可假设已具备，也不得用 mock 结果冒充真实联调。外部依赖缺失只阻塞对应真实性/联调验收，不阻塞离线/模板核心演示。

## R5 验收
- [x] 用真实 SQLite 核对含引号文本、结构、审计和跨样区隔离。
- [x] 本机同路径 200 和 422 联测，单独显示外部来源的记录。
- [x] 验证四源故障和不可用数据的规划限制，核验双机断线、终止与损坏回放。
- [x] 课程网站实际探测通过，详见[外部记录](spec/course-check.json)。

## R6 复核

- [x] 显示四类来源状态、不可判定原因、历史时间、教学输入和算法边界。
- [x] 验证空对象请求、错误码、时间间隔与同一来源，保留[实测及版本记录](验证记录/验收实测.md)。
- [ ] 由提交人确认课程平台重新扫描、新一轮 AI 评审与迭代快照。

## 风险区编辑与航线联动

- [x] 提高红色火险图层对比度，人工编辑可撤销、可复原、按快照持久化。
- [x] 核对风险加权、均匀扫描、对照实验、MCP 只读试算和历史任务。
- [x] 以隔离库验证重新规划、通信失败、数据缺失与并发冲突。
- [ ] 课程网站对新版的扫描与评分。
