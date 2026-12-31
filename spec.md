# 林翼智巡产品与系统规格（Spec）

版本 1.8 | 立项契约融合版 | [宪章](constitution.md) · [计划](plan.md) · [任务](tasks.md)

## 1. 目标、范围与术语

### 1.1 产品目标

实现一个 100% 纯软件的山地林区巡检与火情应急协同教学系统。用户选择经核验的历史来源快照或明确标注的教学示例快照，查看地形/火险，规划仿地多机巡检，模拟双光热异常，评估火线及安全林道，人工审批后生成可验证的审计记录。

### 1.2 本轮交付范围与验收基线

基础验收按 [SPEC_01](SPEC_01_目标与边界.md) 的单样区四步演练执行。接口与存储演进见 [SPEC_02](SPEC_02_数据与接口.md)，状态与专项测试见 [SPEC_03](SPEC_03_红线与验收.md)。Three.js、多样区、森林健康人工标注与复访、本机 MCP 只读工具和消融实验单列为扩展。外部模型与第三方宿主尚未联调。

- 凉山保留的兼容性测试快照 `liangshan_teaching_v1` 的 manifest 标明 `teaching_example=true`、`verified_source=false`，只能作为离线合成教学示例。只有来源、许可/署名、采集时间、空间范围及 checksum 全部可核验时，才可声明为真实来源历史数据；其他样区或外部数据同一规则。外部网络、FIRMS token、LLM/MCP 凭据均为可选依赖，缺失时必须保留模板/快照降级路径，不能阻塞核心闭环。
- 后端四个领域模块：数据摄取、山地规划、火情与巡查分析/路径、指挥/HITL/审计。
- FastAPI REST 接口和 SSE 仿真流；SQLite 六张主要领域表及迁移/初始化，完整初始化表结构见 `spec/schema.sql`。
- 使用二维地形工作台完成核心流程。三维地形在 WebGL 不可用时回到 Canvas。
- 从样区页打开「资源与设备档案」可检查服务与算法版本，登记演练资源、参考城市和模拟设备。参考城市不覆盖快照气象。研判时将资源副本纳入工单证据。指挥员可核对研判时的数量、提交教学决定、回读并验证摘要链。没有真实身份认证或现场资源调度。

### 1.2.1 当前实现状态核对（2026-12-17）

- 主入口为 frontend/src/studio.ts。根路径默认使用 liangshan_4km。tianmushan_4km、daxinganling_4km 各有独立的历史来源清单。无后缀的旧占位 ID 仍供旧客户端识别，工作台隐藏它们。指定不可用的样区会阻断流程。
- 复评入口 scripts.review 在 127.0.0.1:8000 提供打包页面和 FastAPI。app/review.py 将外部网页访问限制在公开页面、静态资源、健康检查、公开规划目录、OpenAPI 和空对象校验，默认开发模式的来源白名单不变。
- 多机回放采用持久化航点，2D 标记与选中机的 3D 模型共用位置。独立高度试算不上任务表。人工标注用于跨季复核，无自动病害诊断。SQL 核心表与附属表见 spec/schema.sql。
- 复核依据见复评指南.md、spec/experiment-results.json、spec/live-check.json。纯软件仿真不代表现场飞行或消防能力。没有接入外部 MCP 宿主，未验证付费模型。

### 1.3 非目标

真实无人机控制、真实热像识别、已训练松材线虫识别模型、真实火灾预报、民航空域审批、119/消防内网对接、生产级多用户认证/授权、WRF-Fire/CFD、卫星实时下行。病害巡查只提供可验证的分析/疑似点人工标注、证据记录与模拟路线，不声称自动诊断；任何交付不得暗示具备上述能力。

### 1.4 术语和单位

- WGS84：坐标系；API 位置为 `[longitude, latitude]`。
- DEM：规则高程栅格，行列分辨率须与元数据一致；所有 Z 为米（海拔基准须由数据源 metadata 保留）。
- AGL：无人机位置与正下方 DEM 高程之差，单位 m。
- GSD：`AGL_m * pixel_pitch_um / (focal_length_mm * 1000)`，单位 m/px。
- LOS：简化地形视距判断；项目采用固定 `clearance_m=15` 的保守地形/冠层余量近似，不声称精确电磁 Fresnel 求解。
- FWI：本项目的教学级简化 1–5 级风险因子，不声称实现完整加拿大 FWI 组件体系。
- 所有时间戳 UTC ISO-8601；距离 m，速度 m/s，能量 Wh，温度 °C，角度 degree，概率/置信度 `[0,1]`。

## 2. 用户与主要场景

### 2.1 用户角色

- 林场值班指挥员：查看态势、核验事件、批准/拒绝模拟派遣、复盘审计。
- 巡检班组：选择样区/天气、运行巡检计划、查看航线和通信盲区。
- 森林保护技术员：负责松材线虫巡查异常的人工输入、证据核验、标注复核和安全巡查路线建议；系统不提供自动诊断或已训练模型。

### 2.2 端到端主场景

1. 用户选 `liangshan-teaching` 与 `snapshot_only` 模式，载入明确标注教学示例及来源时间的 DEM、FIRMS、气象和 OSM 数据。
2. 用户提交 2 架 `wildfire` 巡检机、AGL 100m、中继开启；后端生成风险路线、航点校验、能耗和 LOS 报告。所有航点需安全校验。
3. 用户选择预置事件或提交热异常；后端返回三类鉴别之一/待复核、15/30/60 分钟简化包络和道路路线结果。
4. 指挥员填写演示署名（未认证模拟身份），并人工批准或拒绝模拟派遣；系统在事务内写审计事件和 SHA-256 摘要；未批准时绝无 `APPROVED` 派遣状态。
5. 用户查看历史任务、审计详情并验证摘要。

## 3. 功能需求与可验证验收

### FR-01 样区数据加载与溯源（P0）

- 数据摄取请求字段唯一规范为 `mode`，只允许 `snapshot_only|online_preferred`；`source_mode` 仅用于逐来源结果/数据库元数据，表示 `snapshot|online|none`。样区巡检分析模式另用字段 `mission_mode=wildfire|forest_health`（只用于巡检/分析请求，不得与数据源选择混淆）。不接受 `source_mode` 作为摄取请求字段。原始需求书中的旧示例 `source`/`mode` 混用需按本规范统一。
- Snapshot 路径读取固定版本种子；在线路径分别调用 Open-Meteo Elevation/Weather、FIRMS 和 Overpass 适配器。外部凭据按来源需要可选配置，缺失或外部服务不可用时按明示规则快照降级，绝不要求提交私人凭据。
- 每个来源记录 `source_name`, `source_url`, `fetched_at`, `source_mode`, `status`, `checksum`, `license_attribution`, `verified_source|teaching_example`；失败时可针对每源回退到同一区域快照，响应必须列出降级源和快照时间。缺 DEM 或地理范围非法则失败，不生成假高程。
- 请求和持久化中均不把来源模式作为请求级字段；摄取使用 `mode=snapshot_only|online_preferred`，逐来源 `source_mode=snapshot|online|none` 存在响应 freshness 条目及 `source_metadata_json`。旧 snapshot-level 列迁移已实现并有迁移测试。巡检请求必须提供 `mission_mode=wildfire|forest_health`，与算法字段 `planner` 分离；历史 SQLite `mode` 原值保留但不推断为 `mission_mode`，旧记录的新列保持未标记。agent 使用独立 `agent_mode`。
- DEM 至少 10×10，值有限，地形起伏须 ≥20m；不满足返回 422 `INVALID_DEM`。
- 气象当前快照新鲜度默认 30 分钟；过期数据仅允许以 `historical/replay` 使用。每个来源返回 `source_mode`, `fetched_at`, `status`, `freshness`, `fallback_reason`（适用时）。混合来源结果整体状态按本次计算所依赖来源中的最差状态归并：必需来源缺失/过期为 `stale` 或 `unavailable`，至少一个来源回退快照则 `degraded=true`；只有所有必需来源满足时效要求且未回退才可标 `fresh`。历史回放标 `historical`，不可显示为当前态势。
- FWI 简化函数输出整数 1..5，并返回参与计算的输入与 `algorithm_version`。
- 风险格网统一为 `[0,1]`：`R=0.40*normalize(FWI)+0.30*normalize(slope)+0.20*normalize(FIRMS_density)+0.10*fuel_factor`。各归一化方法和燃料默认值必须写入配置并返回版本；缺失 FIRMS/燃料不得伪造为高风险，使用中性值并标记缺失。

验收：快照完整且可离线载入；伪平地/NaN 被拒；在线超时产生明确降级元数据；FWI/risk 边界可测。

### FR-02 山地航线、能耗、LOS 与调度（P0）

#### 航点与 GSD

- 数据安全 guard（高度、天气、电量和 LOS）拒绝规划时，必须返回明确错误并写入拒绝审计事件；拒绝审计不能伪造为 incident 审批，可关联请求/任务上下文和模拟身份，且不记录 secrets。
- 规划模式 `terrain_following` 航点：`z_uav_m = dem_z_m + agl_m`。
- `40 <= agl_m <= 180` m；违反下限返回 422 `TERRAIN_COLLISION_RISK`，违反上限返回 422 `THERMAL_GSD_BLUR`。
- `GSD=AGL*12/(13*1000)` m/px。180m 对应约 0.1662m/px，因此 0.33m/px 不是当前高度窗的约束性指标；验收 `GSD <= 0.17` 于 AGL≤180m。文档中的 `0.33` 作为宽松理论阈值保留，不得和 180m 上限冲突。
- `fixed_altitude` 仅作反例模拟，产生每航点 AGL/碰撞/失焦标记；不得把违规路线作为可执行合规路线保存。

#### 能耗与返航

- `battery_capacity_wh=600 Wh`, `reserve_fraction=0.20`, `usable_energy_wh=480 Wh`, `mass_kg=6.5`, `cruise_speed_mps=12 m/s`, `climb_efficiency=0.65`.
- 航段能耗采用规格化公式：`E_cruise_wh = P_base_w*(1+0.04*headwind_mps)*distance_m/max(ground_speed_mps,min_ground_speed_mps)/3600`；`E_climb_wh = mass_kg*9.81*max(delta_z_m,0)/(climb_efficiency*3600)`。`P_base_w` 与最小地速须置于版本化配置；默认 P_base=240W、min_ground_speed=4m/s（课程仿真参数，不是实测机型保证）。下降不产生负能耗返还。
- 任务规划包含出航、任务航段和返回起点的累计能量。以原始容量 600Wh 计算每一航点剩余电量：`remaining_wh = 600 - cumulative_consumption_wh`；全程（含返航）累计耗电必须 ≤480Wh，且每一点 `remaining_wh >= 120Wh`。否则返回 `INSUFFICIENT_ENERGY`，不得生成合规/可运行航线。禁止把“剩余 20%”误解为耗电 20% 或按 480Wh 再留 20%。
- 阵风 `>12.0m/s` 或天气 `thunderstorm/heavy_precipitation=true` 返回 403 `STOP_WEATHER`；恰为 12.0m/s 可继续但标注边界值。

#### LOS 与中继

- 沿离散 DEM 剖面线性插值得到射线高程；采用 `clearance_m = 15 m` 安全余量，净空 `margin_i = z_ray_i - (terrain_i + 15 m)`，中间采样最小值 ≥0 为 LOS 通；否则 `COMM_OCCLUDED`。
- 端点不得作为遮挡点。所有采样必须覆盖两端之间；剖面长度不足 2 返回 422 `INVALID_PROFILE`。
- 启用中继时，候选点来自路径覆盖区 DEM 高点，逐段检查 base→relay 与 relay→UAV 均通视；无候选则报告 `relay_available=false`，不得虚构坐标。
- 这是几何近似，不模拟无线带宽/多径/真实 Fresnel 半径。

#### 风险加权规划

版本 1.8 保留基础风险格网 `base_risk_grid`。同一样区、快照的 `risk_layer` 由人工维护，`risk_grid` 为本次有效巡检权重。初始高危阈值取基础风险降序前 20% 的末位，含并列。提高置 1、降低置 0、还原取基础值，始终沿用原阈值。人工降低不代表确认安全。原始 FIRMS、天气、DEM 与安全护栏不受人工权重影响。

对照组与加权组按同一版本计算高危覆盖。均匀组的选点顺序保持原算法。加权组优先访问人工高危区域，仍遵守森林复访优先级、多机分区、通视、能量和返航约束。若覆盖范围或排序未变，允许航点相同并提示。旧任务与历史审计保留原结果。

- MVP 使用可解释启发式：把风险格网排序，按多机数量和能量预算逐个选择可达网格并构建确定性路线；平分按网格 row/col 排序。
- 同一快照下 `risk_weighted` 高危覆盖率须高于 baseline，且两者都报告覆盖率、电量、LOS 比例；不能硬编码 38% 或 85%。如样区种子达不到目标，记录实际结果并调整数据/算法，指标不可伪造。
- Baseline `uniform_single` 与 proposed `risk_weighted_multi` 共用 DEM、天气、电池与覆盖判据。

**单次飞行与全部航线**

- 单次飞行展示首轮任务。每架巡检机从同一基地出发，使用一块 600 Wh 电池，往返总长最多 32 km，返航后保留至少 120 Wh。分段、剖面、3D 漫游、SSE 回放和审批均指向这张任务。
- 全部航线通过 `POST /api/v1/patrol/coverage` 只读试算。传入 `sector_id`、`snapshot_id`、`mission_id`。后端按任务保存的高度、中继开关、森林复访目标、规划方法和机数重新计算，核对首轮航点和风险区版本。缺少参数的旧任务须重新规划。
- 后续轮次在换电后从基地出发，各机保留原分区和机号，已完成的分区待命。优先复访剩余目标。均匀扫描按行往返，风险加权每轮按调整后的风险分值排序，先选本分区剩余最高优先级目标，再在同优先级层内按距离除以（风险值 + 0.01）选择下一点。首轮候选窗口为 24，续巡扩大至 160，优先人工调高格、高危格，其后为一般格和降权格。
- 每轮独立校验通视、地形、天气、含返程能量和中继悬停预算。风险加权续巡启用中继时，如整轮通视不通过，再将含返航上限由 32 km 依次缩短到 16、8、4 km 重新规划，只有通过校验的架次可计入。每架巡检机的一次往返计为一架次，同一轮可有多架次。
- 返回首轮策略 `planner` 和 `high_risk_count`，逐轮返回含返程航程上限 `sortie_limit_m` 和累计高危到点格数 `high_risk_visited`。后者为高危格与累计到点格的交集，与首轮扫描足迹覆盖率分开显示。总览可突出高危点间航段，默认隐藏各架次离开与返回基站的两条边，不隐藏巡检点之间的跨格段。
- 逐格到点数 `visited_count` 是历轮明确航点与基地的去重总数。扫描范围 `covered_count` 为历轮剖面采样覆盖足迹并集。回程途经的网格可能在扫描范围内，只有明确到点才记为逐格到达。仅所有网格到点才返回 `complete=true`。通视、航程、电量等条件阻止续巡或达到 64 轮上限时，返回可用轮次、`stop_reason` 和未到点格 `remaining_cells`，不承诺全覆盖。
- `rounds` 逐轮列出巡检机往返路线、里程、耗电、余量和中继。总览可按轮次、机号过滤，转场虚线可隐藏。试算始终为 `preview_only=true`、`simulated=true`，不会新增任务、回放帧或审批凭据。

验收：固定高度反例碰山可检测；AGL边界 40/180 可测；13.5m/s 拒绝；上坡能耗大于平飞；返航余量≥20%；背坡遮挡可检，中继双跳仅在真实候选通过时报告成功。

### FR-03 双光事件鉴别、蔓延与林道（P0）

- 输入 `delta_t_c`、`smoke_conf`、经纬度、报备围栏命中/编号、风速/方向、坡度、样区道路图。
- 判定顺序：命中合法报备围栏→`REGISTERED_BURN_MATCH`；否则 `delta_t<40 AND smoke_conf<0.20`→`FALSE_ALARM_SOLAR_ROCK`；否则 `delta_t>=80 AND smoke_conf>=0.55`→`CONFIRMED_WILDFIRE`；其余→`RECHECK_NEEDED`。只有 `CONFIRMED_WILDFIRE` 可生成待审批 dispatch；报备事件仅需人工核验，不得自动派遣。
- 输入范围：温升有限数值；`smoke_conf∈[0,1]`；风速非负且不超过合理上限 60；风向 0..359；坡度 0..60。无效返回 422。
- 教学级蔓延模型：严格采用版本配置的简化公式 `v = v0*(1 + 0.22*wind^1.35 + 5.275*tan(theta)^1.8)`，`v0=3.2m/min`。将主风方向作为椭圆长轴；输出 15/30/60 分钟 GeoJSON Polygon、面积 m²/ha、参数及模型标签 `simplified_rothermel_v1`。该经验近似的数值尺度须在实现阶段用单元测试审查，不能宣称正式 Rothermel/FARSITE 预测。
- OSM 快照中的林道按共享节点建图，排除受限道路。用 Shapely 排除与 30 分钟包络相交的路段，再用 NetworkX Dijkstra 求巡护基站到林道交接点的最短路线。按教学速度 3 m/s 估时，若超过 30 分钟，使用 60 分钟包络重新筛选起终点与道路。无路可绕或超过 60 分钟时返回 `NO_SAFE_ROUTE`。地图超出筛路时段后隐藏该路径。
- 只对达到模拟告警阈值的事件计算路径与编组。其他事件在气象条件齐全时可查看假想起火包络，`spread.hypothetical=true`。气象缺失时不生成包络。
- 对每处水系取最近的可达路网节点。排除间隙超过 150 m 或连接段与包络相交的候选点，按终点至该节点的路程加间隙排序。水库按 OSM 标签单独统计。水系要素不代表可取水，缺候选点时不填造坐标。

验收：四种 verdict 分支；裸岩样例；火区截断主路后重路由；无路可绕；有效 GeoJSON 和面积单位。

### FR-04 HITL 智能体与审计（P0）

- 命令解析器可以是确定性模板；外部 LLM adapter 和 MCP server/tool 集成均为可选实现能力。无凭据、网络不可用、超时或工具失败时转模板/本地确定性工具，不影响其他功能；凭据只从环境变量或本地安全配置读取，不进入仓库、日志或审计 payload。
- 允许工具：查询样区、规划巡检、研判火情/病害巡查、生成简报；不允许任何 agent 直接调用派遣批准或绕过天气/高度校验。MCP tool 描述和权限同样执行此限制。
- 状态机：`DETECTED -> ASSESSED -> PENDING_APPROVAL -> APPROVED | REJECTED`；拒绝事件不能再批准，批准必须有非空 `commander_name`、incident verdict 为真火、有效路线和完整安全检查。MVP 不提供账号、认证或实名核验；姓名仅作为可编辑的演示署名，UI/API/导出均须注明“未认证模拟身份”，不得称为已核验指挥员。每次迁移记一条 append-only 审计事件。
- 非授权“免审派警/关闭停飞锁”命令返回 403 `GUARD_BLOCKED`，保存拒绝原因和命令摘要（不保存 secrets）。
- SHA-256：审计 payload 使用 UTF-8 canonical JSON（键排序、无多余空格、非 ASCII 保留），时间戳固定 UTC；对规定字段 `event_id, incident_id, actor, action, payload, occurred_at, previous_digest` 计算 digest。存储算法名、canonicalization 版本和 digest；提供独立 verify 函数。MVP SQLite 不保证外部不可篡改，只能检测记录内容变化；不可宣称防管理员恶意重写。

验收：未审批不产生 APPROVED；缺少演示署名拒绝；界面及导出明确身份未认证；拒绝后不可批准；提示注入阻断；篡改 payload 验签失败；模板离线完成简报。

### FR-05 前端控制台（P0）

- 单页工作台至少包含：顶部样区/来源模式/任务模式选择；地形风险地图；仿地与 LOS 剖面；巡检规划和 A/B 比较；事件列表与详情；审批面板；审计查询/验证。
- 地图以 Canvas 绘制真实栅格数据和 GeoJSON 叠层：风险、航线、火点、道路、包络；必须有图例、比例/方向说明和数据快照时间。前端仅呈现后端返回的数据，不生成伪地形/伪事件。
- SSE `EventSource` 支持连接、断线重连提示、事件序号去重、结束状态；失败可查看最后一次响应，不无限加载。
- 必有状态：loading、empty、offline/snapshot、stale、validation error、server error、pending approval、approved/rejected。表格/图表需键盘可操作、标签可读、响应式，按钮禁用状态明确。
- 风险色阶需同时使用颜色与图例/文字，满足色觉可辨识；地图/图表须提供文本摘要。
- UI 全局固定显示“教学仿真，非实时火情/飞行控制”。

验收：浏览器从快照加载到审计全流程可用；API 错误可见；窄屏无关键控件遮挡；SSE 中断后显示连接状态。

### FR-06 数据库、导出与运行（P0）

SQLite 3 WAL，外键开启，迁移可重复执行。以下六张为主要领域表；完整初始化表（含应用设置、路线预设与影像文件）以 `spec/schema.sql` 为准，运行时实现以 `app/db/migrations.py` 为准。主要领域表契约：

1. `forest_sectors(id TEXT PK, name TEXT NOT NULL, bbox_json TEXT NOT NULL, dem_source TEXT NOT NULL, osm_roads_json TEXT, water_points_json TEXT, captured_at TEXT NOT NULL)`
2. `dem_weather_snapshots(id TEXT PK, sector_id TEXT FK, dem_grid_json TEXT NOT NULL, firms_hotspots_json TEXT, weather_json TEXT NOT NULL, fwi_level INTEGER CHECK 1..5, source_metadata_json TEXT NOT NULL, fetched_at TEXT NOT NULL, checksum TEXT NOT NULL)`。每来源的 `source_mode`（`snapshot|online|none`）存放在 `source_metadata_json` 条目中；本表不得另设含义不清的摄取请求同名 `source_mode` 字段。
3. `patrol_missions(id TEXT PK, sector_id TEXT FK, snapshot_id TEXT FK, mode TEXT NULL [legacy compatibility; do not infer historical mission type], mission_mode TEXT NULL, planner TEXT NULL, uav_count INTEGER CHECK >0, relay_json TEXT, routes_3d_json TEXT, metrics_json TEXT, status TEXT, created_at TEXT)`. 新任务分别写入 `mission_mode` 与 `planner`；迁移仅新增列，历史 `mode` 不被改写。
4. `telemetry_events(id TEXT PK, mission_id TEXT FK, uav_id TEXT, sequence INTEGER, xyz_json TEXT, agl_m REAL, gsd_m_px REAL, los_margin_m REAL, battery_wh REAL, event_type TEXT, ts TEXT, UNIQUE(mission_id,uav_id,sequence))`
5. `fire_incidents(id TEXT PK, sector_id TEXT FK, snapshot_id TEXT FK, delta_t_c REAL, smoke_conf REAL, verdict TEXT, evidence_json TEXT, spread_geojson TEXT, route_json TEXT, state TEXT, created_at TEXT)`
6. `dispatch_audit_logs(id TEXT PK, incident_id TEXT FK, actor TEXT NOT NULL, action TEXT NOT NULL, guard_events_json TEXT, payload_json TEXT NOT NULL, canonical_version TEXT NOT NULL, previous_digest TEXT, sha256_digest TEXT NOT NULL, signed_at TEXT NOT NULL)`

所有 JSON 列按 schema 校验后序列化；UTC ISO 时间；外键删除策略 RESTRICT 或显式事务归档；审计表禁止 UPDATE/DELETE 的应用层操作。

支持审计 JSON 和 HTML 导出。人工标注支持 GeoJSON 与 CSV。

### FR-07 进阶：Three.js 多样区真实 DEM 展示（P1，独立扩展验收）

- Three.js 仅用于显示有来源/状态标识的 DEM 栅格真实地形网格及航线/风险/火点叠层；不生成随机地貌冒充真实地形。当前合成样区仍标注“教学示例”。
- 支持切换至少凉山、天目山、大兴安岭三个样区；每个可用样区有独立 manifest、边界/CRS/网格分辨率、来源/许可/采集时间/checksum 与 `verified_source`/`teaching_example` 状态。未经完整核验的一律为教学示例。不同数据质量/网格间距须可表达，不可伪称 30m 实测。
- 2.5D 主流程保留；3D 视图有加载、无数据、离线、来源状态和错误状态。3D 表示高度比例/单位与图例；仿真地形不等同实地测绘。

验收：三样区切换可加载各自经校验的 DEM，地图状态与 manifest 一致；单测 manifest/DEM 校验和 API 集成测试；浏览器 E2E 3D 切换、空/加载/错误及教学标记。

### FR-08 进阶：松材线虫巡查与可选外部 LLM/MCP（P1，独立扩展验收）

- `forest_health` 为可选巡查模式，可接受人工输入或教学示例的可见光/树冠异常点、位置、证据/备注、严重程度与不确定性，输出可复核异常清单、优先级、地图标注和巡查路线建议；所有分析须可追溯到输入数据、规则/版本及人工修改记录。不得声称自动识别松材线虫，不得宣称模型已训练、准确率或经过实地验证。
- UI 明确区分输入影像/标注的真实来源与合成示例；支持人工确认、驳回/改标并留审计记录。可将疑似点作为风险加权巡查目标，但仍受 AGL、电量、天气、LOS 约束。
- 提供可选真实 LLM/MCP 连接器的配置、能力声明、工具 schema、超时/错误降级与无密钥模板路径；接通凭据后才允许对真实服务做外部集成验收。默认离线测试用 fake/mock server，绝不伪报真实连接成功。LLM/MCP 只能解析意图/调用白名单分析工具并解释工具结果，不能识别事实、改规则或审批派遣。

本机验收覆盖人工标注、复访规划、模板边界与本机只读工具。外部服务的测试替身仅验证协议，实际联调需另行记录。

## 4. API 契约

公共响应错误格式：`{"error":{"code":"...","message":"...","details":{}},"request_id":"..."}`。成功响应字段按各接口的响应模型定义，不假设所有接口都返回 `request_id`、`algorithm_version`、快照 ID 或 freshness 字段；逐来源 `source_freshness` 与归并后的 `data_freshness` 适用于摄取数据响应，字段以接口模型为准。FastAPI runtime OpenAPI 快照为 `spec/openapi.yaml`，并由契约测试比较路径、操作和 component schemas。

样区摄取、航线规划、A/B 对比和高度试算在样区或指定版本未就绪时返回 HTTP 400 SECTOR_NOT_READY。空请求、格式错误、跨区引用分别走 422 校验。字段校验先于业务逻辑。

### 4.1 `POST /api/v1/sectors/ingest`

请求：当前实现接受 `sector_id`、可选 `snapshot_id`、`mode=snapshot_only|online_preferred`（缺省 `snapshot_only`）；拒绝摄取请求中的 `source_mode`。逐来源 `source_mode` 在响应和 `source_metadata_json` 中。
响应 200：样区元数据、DEM bounds/stats/网格、火点集合、天气、FWI、risk_grid、来源元数据、快照 ID。在线失败可 200 降级并列明错误，除 DEM 不可用外；参数/数据非法 422。

逐源读取 source_freshness 中的 source_mode、status、source_time、snapshot_time、fallback_reason、source_name 和 license_attribution。在线 DEM 无效时只回退到校验通过的同区网格。指定快照缺少基础地形文件返回 422 DEM_UNAVAILABLE，摘要不符仍报 INVALID_MANIFEST。

### 4.2 `GET /api/v1/patrol/plan` 和 `POST /api/v1/patrol/plan`

GET 无需参数，按随包清单返回通过文件校验的 `SectorSummary[]`，不列出私人航线、动态生成的在线快照、教学合成样本或缺失数据。目录为空时返回空数组。POST 接收下述规划请求。外部来源只可发送空对象校验，缺必填字段返回 422，业务规划在本地工作台完成。

原版七字段通过 `?contract=r1` 显式兼容。已受阻任务可由同快照、同类型的 `replan_of` 引用，原任务和复核后的新任务分别保留。

默认请求：必填 `sector_id`、`snapshot_id`、`agl_m`、`uav_count`、`mission_mode=wildfire|forest_health`；`planner=uniform_single|risk_weighted_multi` 与 `flight_mode=terrain_following|fixed_altitude` 为独立字段（默认值以 Pydantic 契约为准）。固定高度模式逐点校验，越界时返回 422，未越界也只返回预览，不得描述为可保存的合规计划。
定高对照以起点地面海拔 origin_dem_m 加设定离地高度作为固定海拔 flight_altitude_m。航段越界时，error.details 返回 saved=false、局部米制坐标 x/y、地面海拔 dem_m、离地高度 agl_m 和 gsd_m_px（离地非正时为空）。leg_agl_m 按等水平间距记录该段起点至首个越界采样点的离地高度，leg_distance_m 为这段水平距离。仅作教学诊断，不产生任务或遥测。
响应：mission ID、每机航点 GeoJSON/3D 高度、AGL/GSD、能耗/返航余量、LOS 盲区/中继候选、覆盖指标和 warnings。红线错误 422/403；任务能量不足 422 `INSUFFICIENT_ENERGY`。

thermal_case 缺省 none。smoke、rock 和 recheck 仅用于防火仿地回放，选择预设的教学温升与烟羽值。exercise_position 缺省 random，新建任务在保存时从各机的模拟巡检航点中随机取点，排除返航、基站、超出快照及坡度模型范围的点。优先避开同快照最近三次演练的位置，候选不足时优先选最久未使用的位置。preset 复现固定教学航点。没有符合条件的航点时返回 422 NO_EXERCISE_WAYPOINT。可用任务把所属航点、经纬度和模拟参数写入 metrics_json.exercise，回放和续播均使用保存值。森林健康模式读取同快照未排除的标注，按网格合并，metrics.forest_revisits 列出 row、col、anomaly_ids 和 planned。仅实际入选可用航线的停靠网格计入计划，不能据此宣称完成现场巡检。

### 4.3 `POST /api/v1/patrol/ab-compare`

请求：`{"sector_id":"...","snapshot_id":"...","agl_m":100,"uav_count":2}`。固定相同快照与单机预算分别运行两个 planner，返回两组指标和差值；不得依赖先后调用状态。

### 4.3.1 POST /api/v1/patrol/altitude-study

AltitudeStudyRequest 接收 sector_id、snapshot_id、uav_count（1–3）。AltitudeStudyResponse 给出同一份快照上 100、130、150、180 m 四组风险加权仿地试算。trials 内包含 agl_m、usable、status、high_risk_coverage、los_occluded_links、fleet_energy_wh、min_remaining_wh、gsd_m_px。preview_only 固定为 true，不发令牌。失败档保留拒绝原因，不以零替代缺失指标。UI 只允许从可用档位填入参数，必须另行规划。

### 4.3.2 POST /api/v1/patrol/ablation

请求包含 sector_id、snapshot_id 和 agl_m。固定高度和快照，按均扫单机、均扫双机、加权单机、加权双机、加权双机加中继共五组复算。返回 trials，包含高危与几何覆盖、通视率、全队耗能、最低余电、中继悬停耗能和可用性。不可用组保留状态。preview_only 为 true，不创建可执行任务。

### 4.4 GET /api/v1/sim/stream/{mission_id}

响应 text/event-stream。after 和 Last-Event-ID 取较大游标，按 sequence、uav_id、记录主键稳定排序。事件 id 在任务内递增，sequence 是单机序号。pace_ms 范围 0–2000，默认为立即读取，工作台以 55 ms 间隔教学回放。开始读取和结束前分别落库 SIMULATING、COMPLETED。禁止跳过尚未启动的任务直取结束状态。定时回放发无编号 ping，telemetry 包含 event_id、total 和模拟航点信息。complete 使用末帧序号加一，消费后再请求返回 204。客户端 2.4 秒静默检测，200 ms 起指数退避，上限 1.6 秒，连续 8 次未恢复则显示中断。切换任务或样区时注销旧连接。

telemetry 中 z_uav_m 为航点模拟海拔，dem_z_m 为 z_uav_m 减去 agl_m。启用演练时在指定航点后发出一个 incident，包含 mission_id、uav_id、sequence、location、delta_t_c、smoke_conf。incident 共用任务游标并计入 total，ping 和 complete 不占总帧数。服务端仿真事件均含 simulated=true。客户端连接中断提示属于本机诊断。人工点击研判才会请求火情接口。

### 4.5 POST /api/v1/incidents/assess

按 sector_id 和 snapshot_id 载入来源。routing.resource_review 保留研判时的模拟资源快照。双指标规则标识为 triage.method=dual_indicator_rules、triage.sensor_fusion=false。手动输入（含地图随机选点）标为 triage.input_origin=scenario_input，随机选点保留当前温升与烟羽参数，不携带 telemetry_ref。随航输入携带 mission_id 和 telemetry_ref（uav_id、sequence），后端核对同样区、同快照、任务演练配置和原航点位置及双指标，匹配后写入 triage.telemetry，标为 simulated_telemetry。关联不一致时拒绝，客户端不得改写来源。delta_t_c、smoke_conf、location 为演练输入，气象和坡度以快照计算为准。提供 mission_id 才能核验同快照航线，缺测、越界或不通过均不能批准。返回 triage、spread、routing、incident_id 和状态。独立风坡实验仅用于对照。

routing.response_plan 使用 30 分钟包络面积，每 20 ha 向上取整为一个模拟组，每组 1 辆车、4 人、2 件装备。该规则仅为课堂假设。按车辆、人员、装备中可编组数量的最小值封顶，输出 required、proposed、shortfall。未登记资源时库存和缺口不可判定，无路或任务受阻时拟配 0 组。资源有缺口时仅可复核符合条件的模拟路线。资源发生变化须重新研判。审计批准事件的 approval_scope 区分 SIMULATED_ROUTE_ONLY 和 SIMULATED_ROUTE_AND_PLAN，不派遣或扣减库存。

### 4.5.1 基站与影像复核

`station` 由快照统一计算，`xyz` 为原航点平面米制坐标和地面海拔，`location` 为 WGS84 经纬度。核验历史样区用原 DEM 最高点，其他样区沿用原栅格原点。`routing.station` 与航线、样区地图同源。模拟接入段连接基站和最近的林道节点，记作 `station_gap_m`。超过 150 m、基站或接入段受阻时返回 `NO_SAFE_ROUTE`。只在该节点连通分量内筛路。`perimeter_gap_m` 表示林道终点与包络的间隔，超过 2 km 时拒绝。两项限制是课堂试算规则，不推断未测道路。

`POST /api/v1/incidents/{incident_id}/visual-review` 以 `sector_id`、`snapshot_id`、`evidence_digest` 绑定同一事件的当前版本。只受理待复拍或疑似裸岩的未决工单。必填 `reviewer`、`reason`、`manual_confirmed=true`、`decision`、`media_type` 和 `frame_sha256`。网页先解码图片或截取视频帧，再计算当前画面的 SHA-256。摘要由客户端提供，不作为身份或影像真实性证明。`frontend/src/visualReview.ts` 定义 `FrameSource`，只启用本地文件源。

`fire` 重新执行包络、道路、气象、同快照任务安全与资源校验。`false_alarm` 排除明火。`recheck` 需要新画面，可继续复核。提交写入 `triage.visual_review` 与追加式 `VISUAL_REVIEW` 审计，保留初筛及原始指标，工单仍为 `ASSESSED`。陈旧或重复的结果返回 409。人工影像确认和指挥审批独立，模型无权代办。

### 4.5.2 基站至火源点的完整教学路径

林道交接点在基站连通分量内、火势包络外，以火源坐标为目标选择。`routing.route` 保持原有林道校验、计时和审批范围。`routing.fire_path` 是单独的 GeoJSON LineString 要素，其起点与基站一致，终点严格使用 `triage.inputs.location`。`properties.road_end_index` 为交接点下标。交接点至火源按 DEM 八邻域 A* 计算，代价为平面距离加海拔变化绝对值，避开已标注的水系。`terrain_m` 和 `total_m` 分别为末段与全程的平面米数。末段进入包络，`simulated=true` 且 `approvable=false`，仅展示地形关系，不能推断可通行性。没有连续路径时不生成全程要素。

### 4.6 POST /api/v1/agent/command

agent_mode 为 template 或 llm 时解析工具指令，解析后仅调用允许的规划、研判等工具。缺参要求澄清，禁止跳过安全校验。chat 模式仅提供在线文字问答。GET /api/v1/agent/explain/{incident_id} 以 SSE 输出只读解释。scripts/mcp_server.py 提供独立的 stdio 工具入口，网页使用应用内工具。

#### 智能体调用与工单关联（1.9）

- POST /api/v1/agent/model-test 仅在本机接收 endpoint、model 和 api_key。按 Chat Completions 的 JSON 对象格式请求解析固定的「查询样区」，只有返回 query_sector 且结构有效才显示测试通过。不会执行任务。页面配置的服务使用公网 HTTPS 443，校验解析出的地址和 TLS 证书，不跟随重定向。
- POST /api/v1/agent/command 增加可选 provider、risk_revision、enable_relay 与 planner。离线模板无需配置。在线工具模式只负责意图解析，关键数值必须可从命令原文中提取。规划调用与正常规划共用仿地算法、风险区版本和能耗通信校验。响应 call_id 关联本次调用，tool_result 包含任务、航线、指标与遥测，可直接回放合规任务。火情工具只作预览，不给审批令牌。
- chat 仅允许本机请求。前端传 text 和至多 4 轮 chat_history（question、answer），可选 chat_mission_id 必须属于当前样区和快照。后端向配置的公网 HTTPS 模型发送对话及筛选后的教学指标，返回纯文本 message，工具字段为空。失败不执行模板。页面切换快照、换任务、重新应用配置或刷新会清空对话。审计仅记录调用元数据。
- GET /api/v1/agent/history 按 sector_id 和 snapshot_id 查验独立的 SHA-256 摘要链，offset 从 0 起每页最多 20 条，按新到旧列出。agent_call_logs 使用追加写入和禁止更新、删除的触发器。仅记录进入业务处理的指令、参数摘要、模式、时间、任务或错误码，不保存指令原文、密钥或模型原始输出。连接测试、请求体结构校验失败、MCP 独立核验和只读解释不计入此表。
- 用户可从研判预览主动发起 POST /api/v1/incidents/assess 并携带 agent_call_id。校验样区、快照、输入和摘要后重算，绑定当前任务并记录 ASSESS。原审批仍执行人工确认、令牌与安全复核。事件验签展示关联的调用、任务编号。摘要仅用于本地一致性检查，不能验证个人身份。

### 4.6.1 POST /api/v1/agent/mcp-study

传入 sector_id、snapshot_id、agl_m、uav_count。服务端通过本机 stdio 固定调用 query_sector、plan_patrol、compare_triage，返回原始分组结果、protocol、read_only 和 simulated。最多并行两个进程，20 秒超时。参数或工具拒绝返回 422，服务不可用返回 503。无任意命令、审批、持久化任务或出动权限。

### 4.6.2 GET /api/v1/forest-health/anomalies

按 sector_id 和 snapshot_id 读取记录。comparison 比较最近两个有 YYYY-MM 标签的月份。同一网格按有效记录最高复核优先级比较，排除项不计。previous 或 current 为空只说明缺少有效标注。通过 PATCH /api/v1/forest-health/anomalies/{anomaly_id}/review 提交核验状态和模拟操作者，保留审计。复访排序不会放宽安全条件。

### 4.7 POST /api/v1/hitl/dispatch

incident_id、action、commander_name、reason 必填。approve 还要求严格布尔值 manual_confirmed 为 true，提供匹配的 route_id 与 confirmation_token，通过路线、任务、天气、事件状态校验后追加审计。reject 同样记录操作者和原因。身份仅为模拟署名。

### 4.8 `GET /api/v1/audit/dispatch/{incident_id}` 与 `POST /api/v1/audit/verify`

查询返回由已记录事件投影的 workflow、按时间有序的审计事件、摘要链和验证状态；verify 请求为 `{"incident_id":"...","event_id":"..."}`，其中 `incident_id` 必填、`event_id` 可选。服务器重新 canonicalize 并校验该 incident 的审计事件摘要；无记录时 valid 为 false，校验失败返回 `valid=false`（HTTP 200），不是隐藏失败。

### 4.9 `GET /api/v1/sectors` 与 `GET /api/v1/health`

列出可用样区/快照及健康状态，支持 UI 首屏。health 不检查外网是否可用，只区分服务、数据库和在线源状态。

## 5. 非功能需求

- 性能基线：4km×4km、100m 网格的离线规划 P95 < 2s；火情+路线 P95 < 1s；仅作为开发机基准，需记录测试环境，不以伪数据保证 400ms/150ms。
- 可用性：核心主场景完全离线运行；所有外部 HTTP 请求 connect/read timeout ≤ 5/10s，有限重试且幂等。
- 一致性：审批状态与审计记录在同一 SQLite 事务提交；中途失败不得出现已批准但无审计记录。
- 安全：无默认秘密；在线数据源密钥从环境变量读取，模型密钥可通过本机页面暂存或后端环境变量提供；服务端日志遮蔽凭据；输入验证与响应大小限制。
- 可维护性：核心领域函数无 FastAPI/数据库耦合；配置集中、算法带版本；异常转为稳定错误 code。

## 6. 追踪矩阵

| 需求 | 主要实现 | 测试用例 | 主要实施任务 |
|------|----------|----------|----------------|
| FR-01 数据双轨 | `app/sector_ingest.py`, `app/data_sources/*` | TC01–TC03、TC14、TC19 | T007–T014、T055 |
| FR-02 规划与安全 | `app/mountain_planner.py` | TC04–TC11 | T015–T024 |
| FR-03 研判与道路 | `app/fire_dispatch_engine.py` | TC12–TC14 | T025–T030 |
| FR-04 HITL/审计 | `app/sylva_agent.py`, `app/audit.py` | TC15–TC17 | T033–T039、T046–T047 |
| FR-05 前端与 Three.js 真实 DEM | `frontend/src/*` | API/UI 单测与 E2E、TC20 | T040–T050、T056–T063 |
| FR-06 存储/运行 | `app/db/*`, `spec/schema.sql` | 集成测试 | T004–T005、T031–T039、T049–T054 |
| FR-07 多样区/3D 地形 | `app/data_sources/*`, `frontend/src/*` | TC20 | T055–T063 |
| FR-08 病害标注/LLM-MCP | `app/*`, `frontend/src/*` | TC21–TC24 | T064–T069 |

详细测试 ID 在 `tasks.md`。
