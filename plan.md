# 林翼智巡实施计划（Plan）

版本 1.8 | 基础验收按 [SPEC_01](SPEC_01_目标与边界.md) 的单样区四步演练执行。接口与存储演进见 [SPEC_02](SPEC_02_数据与接口.md)，状态与专项测试见 [SPEC_03](SPEC_03_红线与验收.md)。Three.js、多样区、森林健康人工标注与复访、本机 MCP 只读工具和消融实验单列为扩展。外部模型与第三方宿主尚未联调。

## 1. 技术决策

| 领域 | 决策 | 理由/约束 |
|------|------|----------|
| 后端 | Python 3.11+、FastAPI、Pydantic v2、httpx | 课程技术栈；业务核心保持纯函数 |
| 存储 | SQLite 3 + WAL + SQL migration | 单机可离线、部署简单；审计事务原子化 |
| 空间 | NumPy；Shapely；NetworkX Dijkstra | DEM/几何/路网功能；限制重型 GIS 依赖 |
| 前端 | Vite、TypeScript、Canvas、Three.js | 基础任务在二维地图完成，三维提供地形观察与航线对照 |
| API 类型 | FastAPI OpenAPI 生成；前端类型从 OpenAPI 生成或校验 | 防止前后端 schema 漂移 |
| 测试 | pytest、httpx TestClient；前端 Vitest；Playwright 关键 E2E | 覆盖领域逻辑、API 与完整 UI 闭环 |
| 配置 | Pydantic Settings 与本机环境变量 | 离线默认快照，无需提交密钥 |
| 三维显示 | 读取 DEM 栅格 | WebGL 不可用时回到 Canvas，见 canvas-fallback.spec.ts |
| 运行 | 本地一条命令启动 API/UI；优先开发期 Vite proxy | 适合课程展示与答辩 |

### 当前实现与验收

从样区页打开「资源与设备档案」可检查服务与算法版本，登记演练资源、参考城市和模拟设备。参考城市不覆盖快照气象。研判时将资源副本纳入工单证据。指挥员可核对研判时的数量、提交教学决定、回读并验证摘要链。没有真实身份认证或现场资源调度。

## 2. 仓库目标结构

```text
.
├── constitution.md
├── spec.md
├── plan.md
├── tasks.md
├── pyproject.toml
├── .env.example
├── README.md
├── app/
│   ├── main.py
│   ├── api/{routes,errors,dependencies}.py
│   ├── core/{config,errors,units}.py
│   ├── models/contracts.py
│   ├── data_sources/{open_meteo,firms,overpass,snapshots}.py
│   ├── sector_ingest.py
│   ├── mountain_planner.py
│   ├── fire_dispatch_engine.py
│   ├── sylva_agent.py
│   ├── forest_health.py
│   ├── llm_mcp_adapters.py
│   ├── audit.py
│   └── db/{connection,migrations,repository}.py
├── spec/{openapi.yaml,schema.sql}
├── data/seeds/{liangshan, tianmushan, daxinganling}_*/{manifest.json,dem.json,...}
├── frontend/{package.json,vite.config.ts,index.html,src/}
└── tests/{unit,integration,fixtures}/
```

此结构是目标而非要求一次性建完。快照体积大时可压缩，但须保留可读 metadata 与 checksum。

## 3. 分层与依赖方向

`Frontend → HTTP API → application services → domain functions / repositories → SQLite`

- Domain：DEM 校验、坡度、航线/能耗/LOS、双光、蔓延、Dijkstra、哈希；不导入 FastAPI。
- Data adapters：封装在线数据源及快照；所有网络调用可替换为 fake transport。
- API：解析请求、调用服务、映射错误码；无算法细节。
- Frontend：只提交意图并呈现 API 结果；审批操作显式二次确认。

## 4. 交付阶段与质量门

### 阶段 0：契约与可运行骨架

冻结唯一 API/schema 契约：数据摄取请求用 `mode=snapshot_only|online_preferred`，逐来源元数据用 `source_mode=snapshot|online|none`，巡检业务模式用 `mission_mode=wildfire|forest_health`，智能体接口运行模式用 `agent_mode=template|llm`。OpenAPI、Pydantic、SQLite、TypeScript 生成/校验目标一致。同步错误、source freshness、数据状态、病害标注、人工身份未认证与纯软件边界。质量门：契约校验和安全红线测试通过；未同步实现不可描述为完成。

### 阶段 1：数据双轨与来源核验

实现一个凉山教学快照及三个目标样区（凉山、天目山、大兴安岭）的可扩展 manifest/装载机制；每个样区需要 CRS/边界/网格间距/单位/逐源来源/时间/许可署名/checksum。当前 `liangshan_teaching_v1` 明确为合成教学示例。外部实际数据只有来源、许可、采集时间、空间范围和 checksum 均核验后才能标真实；否则保留教学标记。在线适配器按源分离，凭据可选、超时/失败有逐源 freshness 和明确 fallback。质量门：离线无网络测试通过，真实来源声明有证据，adapter 使用 mock 测试。

### 阶段 2：地图与数据闭环

先完成 Canvas 2.5D 多层态势与数据来源/状态/快照时间显示。质量门：多样区数据均经 manifest 校验；地图切换、教学/已核验标识、空/错误状态有组件测试和浏览器验收。

### 阶段 3：确定性功能闭环

实现风险归一、terrain following、GSD、fixed-altitude 反例、能耗与返航预算、LOS/中继、baseline/proposed、火情研判/道路、巡检 SSE、模板智能体、HITL 和审计；所有领域测试和 UI 连通沿用既有阶段要求。质量门：主业务从离线装载到审计可演示，拒绝路径有审计事件。

### 阶段 4 · 扩展能力

在单样区流程以外对照三组来源快照，测试三维回退、人工异常标注、跨季复访、消融实验与本机只读工具。保持人工审批边界。

### 阶段 5：集成、验收与交付

运行完整测试、性能基准、UI E2E、数据/算法边界复核、演示脚本与限制声明；验收需覆盖核心与进阶功能。质量门：新环境离线闭环、真实/教学数据辨识、Three.js 地形/多样区、病害标注、LLM/MCP 降级、契约一致性及安全红线均有验收证据；任何外部来源或真实服务无法核验/联调时，文档清楚列为未决依赖，而非通过项。

## 5. 关键算法决策与已知约束

1. GSD：使用 `AGL*12/(13*1000)` m/px；在 180m 上限约 0.166m/px，故执行 `<=0.17`；0.33m/px 仅为较宽理论目标。
2. 风险加权路由 MVP 用可解释确定性启发式，不承诺优化全局最优，也不硬编码覆盖 38%/85%。覆盖率由固定网格判据实算并在 A/B 同口径比较。
3. 能耗公式为教学估算；P_base=240W、η=0.65 等均标为仿真参数。基于原始 600Wh 容量，任意航点剩余不少于 120Wh，含返航总耗电不超过 480Wh；不得把 20% reserve 再从 480Wh 扣一次，也不得描述为真实机型续航认证。
4. LOS 采用离散 DEM +15m margin，不计算无线传播的实际 Fresnel 半径、树冠衰减或链路预算。
5. Rothermel 简式为教学近似。实现前验证公式数值维度/单位与输入范围；前端显著标注不是火场预测。
6. NASA FIRMS API 对部分在线数据可能需要注册令牌/有延迟；不把密钥写入仓库，在线失败走快照；不要要求学生把私密 token 交给代码库。
7. 数据地理基准：统一 WGS84 输入/GeoJSON；计算距离与坡度先投影到样区局部米制坐标（建议以样区中心建立局部等距/UTM 投影），不能直接把经纬度差当米。

## 6. 测试策略

- Unit：每个领域纯函数有正常/边界/非法用例；测试固定算法版本与输入。
- Property：电量不增加于上坡段之外、任意航点剩余电量≥原始 600Wh 的 20%（120Wh）、含返航总耗电≤480Wh、风险值在 `[0,1]`、无有效LOS时不能标记通。
- Integration：测试数据库迁移、API 错误模型、状态迁移、SSE 事件顺序、在线源超时 fallback。
- Frontend：组件状态与格式；E2E 至少一条完整主流程、一条护栏拒绝流程、一条离线状态流程。
- 不依赖真实外网，不在测试中要求真实 LLM；在线源契约通过 MockTransport 覆盖。

## 7. 发布/本地演示方式

开发态：后端 `uvicorn app.main:app --reload`；前端 `npm run dev`，Vite proxy `/api` 到后端。最终演示可使用单命令启动脚本，使用本地 snapshot 和本地模板智能体。启动屏显示仿真声明、当前快照时间与在线/离线状态。

## 8. 风险与缓解

| 风险 | 缓解 |
|------|------|
| 开放 API 不稳定/限流/需凭据 | Snapshot-first、源适配器隔离、超时、MockTransport 测试、manifest 标记数据时效 |
| 规范公式单位/数值不一致 | 统一单位模块；参数集中；公式逐项单元测试；不把教学参数当实机参数 |
| GIS 距离计算错误 | 地理输入转换到局部米制坐标；GeoJSON 输出 WGS84；加入已知距离测试 |
| LLM 幻觉或越权 | 模板作为默认；LLM/MCP 只输出 schema 命令/使用白名单工具；确定性工具端校验；HITL 不可由 agent 调用 |
| 扩展依赖不可用 | 保留二维视图、离线快照和模板路径，外部联调独立登记 |
| 假性能/覆盖率承诺 | 固定输入基准测量；公开算法/样区版本；不硬编码目标结果 |

## 9. 完成定义

- 核心与已批准进阶功能均有契约、实现与测试，且任务清单所要求的验收均有证据；外部数据/LLM/MCP 凭据缺失时需明确注明真实联调尚未完成，不构成虚假的通过声明。
- 可离线演示业务闭环，并可查看来源、数据时间、教学示例/已核验状态与仿真声明。
- OpenAPI、Pydantic、SQL 和 TypeScript 目标契约一致；SQLite 6 表初始化和审计验证成功。
- README 能让新环境按步骤安装、启动、测试和演示；无明文密钥；所有限制如实标注。

本机执行记录见 [测试报告](spec/test-results.json)。线上评分、课程网页访问本机的授权与外部模型连通性需分别核验。
