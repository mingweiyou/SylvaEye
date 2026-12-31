# 真实地形、火点、OSM 与气象接入实施计划

## Summary

在现有 `POST /api/v1/sectors/ingest` 数据流上完成真实数据接入和可追溯离线快照。在线模式并发抓取 DEM、FIRMS、OSM、Open-Meteo；逐源校验，失败只回退到明确标记的已验证快照，不将教学 fixture 伪装成实采数据。提供凉山、天目山、大兴安岭独立 4 km × 4 km 快照。经用户确认，高程采用 Open-Meteo Elevation 的 Copernicus GLO-90，真实标记与前端均如实标注约 90 m，不声称 30 m。

## Current State Analysis

- `app/sector_ingest.py` 已负责快照载入、坡度/坡向、简化 FWI、风险栅格、逐源 fallback；在线 DEM 尚未实现，OSM 查询逻辑内联，火点 risk 使用平均置信度，未生成历史高频权重。
- `app/data_sources/online.py` 有同步重试传输、Open-Meteo 当前天气、FIRMS 和未充分使用的 Overpass adapter。天气缺风向和连续无雨天数；FIRMS CSV 解析未保留/验证 `bright_ti4`。
- `app/data_sources/snapshots.py` 校验 manifest/checksum、10×10 DEM、FIRMS 核心列及 GeoJSON；快照结构适合扩展来源与网格元数据。
- 目前仅 `data/seeds/liangshan_teaching_v1/` 一个合成包，bbox 约 0.2°，并非 4 km；天目山/大兴安岭没有可用快照。不能改标为真实数据。
- `app/models/contracts.py` 有 UTC Pydantic 验证与 freshness 状态；`app/api/routes.py` 负责响应组装。
- `app/geo_routing.py` 从 OSM LineString 生成最短路图；当前 ingest 响应没有林区面、瞭望塔或独立道路图字段。
- 前端 `frontend/src/flightSandbox.ts` 缺 DEM 时生成教学地形；`frontend/src/main.ts` 离线时可能把 `fixtures.ts` 教学火点/地形传给地图和沙盘。必须保留教学模式标识但不作为真实数据呈现。

## Proposed Changes

### 1. 在线数据源与并发抓取

- `app/core/config.py`：添加 Elevation URL、FIRMS 数据集/近期与历史窗口配置及天气历史天数等必要参数；保留现有 timeout/retry/token 环境变量，不存储 token。
- `app/data_sources/online.py`：实现 Open-Meteo Elevation、Open-Meteo Weather、NASA FIRMS、OSM Overpass 适配器，统一 `SourceResult`。将每个来源的网络请求并发发起；Elevation 坐标分块（每请求不超过服务上限），限制并发并遵循已有超时/重试语义。FIRMS 近期取可用 VIIRS（375 m）与 MODIS 产品，历史通过 NASA FIRMS Archive 获取同一产品的历史记录；记录不同传感器自身空间分辨率，不将 MODIS 标作 375 m。解析保留经纬度、采集时间、`bright_ti4`（存在该字段的 VIIRS 产品）、`frp`、置信度、卫星和仪器；产品缺少的变量保留 null，不合成。
- Open-Meteo Weather 拉取当前温度、相对湿度、10 m 风速/风向和当日降水，并拉取最近日降水序列，计算连续无雨天数；保留 UTC 观测和抓取时间。
- Overpass 查询 `landuse=forest`、`highway=track/path`、`natural=water`/适宜水源要素、`man_made=tower`，保留 OSM type/id/tags 和 GeoJSON geometry。输出道路 FeatureCollection 与由道路折线建立的拓扑图，拓扑节点/边含坐标、长度、OSM 关联标识；复用拓扑支持寻路。

### 2. 数据标准化、验证及算法

- `app/sector_ingest.py`：DEM 以样区中心构造本地米制 4 km × 4 km 方形网格，再转换 WGS84 坐标分批请求 Elevation，输出行列一致的 `elevation[r][c]` 与实际约 90 m spacing；由实测间距计算坡度、坡向。校验点数、维度、有限值和范围；来源元数据包含产品名、产品标称分辨率、网格间距、边界、坐标系、URL、抓取时间。
- 确定性热点权重按历史窗口内 FIRMS 热异常空间落格，按事件频次和有效 FRP 归一化；近期事件与历史统计分别可识别。每条事件保留来源字段，窗口边界及算法版本写入 metadata。
- 简化 FWI 规则明确输入当前天气、风向、连续无雨日，确定性映射 1–5 级，明确为项目简化火险指数而非官方加拿大 FWI。天气时间用 Pydantic 校验 UTC，`fresh` 仅在不超过 `weather_freshness_minutes`（默认 30 分钟）时成立；否则标 `stale` 并保留原因。不可用天气不得伪造 FWI 输入。
- OSM 输出区分森林面、道路、取水点、瞭望塔；构建拓扑时仅使用 `track/path` 等目标道路，不将任意 highway 当作林道。为 OSM 数据提供署名/许可 metadata。
- 风险栅格采用真实 DEM 派生坡度、简化 FWI 和历史热点权重；缺源与有效空结果分开处理，不把未知火点默认为真实风险。

### 3. 快照格式及三地离线包

- `app/data_sources/snapshots.py`：扩展 manifest 校验，逐源记录产品/端点、来源 URL、时间范围、抓取时间、分辨率、许可/署名、checksum、schema/算法版本；验证 `elevation[r][c]` 网格间距/边界与火点新字段、OSM 要素类别。保留现有 checksum 防篡改与路径边界检查。
- 建立三个真实快照目录，沿用 JSON/CSV/GeoJSON 格式及独立 manifest：凉山中心沿用现有 bbox 中心 `(102.1, 27.1)`；天目山取保护区公布坐标范围中心约 `(119.4326, 30.3618)`；大兴安岭取加格达奇区公布范围中心约 `(124.0917, 50.3667)`。三地均投影后建立精确 4 km 方形范围，manifest 同时保留中心点和 WGS84 bbox。
- 新真实包采用新的 snapshot_id，保留 `liangshan_teaching_v1` 不变且继续标记 `teaching_example=true, verified_source=false`。仅数据文件实际来自可核验 provider 且许可、署名、时间/范围和 checksum 全部齐备时，真实包才能标为 `verified_source=true`。
- 若 FIRMS 历史服务凭据或其他来源数据无法获取，不以模拟数据填包或冒称已验证；包保持不可用/未核验，并在响应/界面显示具体缺源。实现可验证的本地快照采集/校验流程，来源需可追溯。

### 4. 3D 仿地巡航、山脊 LOS 与多机调度引擎

- 复用 `app/mountain_planner.py` 已有的 `los_profile`、天气锁、能耗预算、relay 候选、coverage 与 AB 对比能力，不另起平行 planner；重点将其与真实 DEM/风险网格和真实天气输入接通，并补足缺少的运行约束和可解释输出。
- 输入真实 DEM 高程矩阵、热点/风险矩阵、AGL、风速/风向、机数、中继开关、600 Wh 电池（预留 20%，可用 480 Wh）及 6.5 kg 机型参数。仿地路径各点满足 `Z_uav = Z_DEM + H_AGL`；硬限制 `40 m <= H_AGL <= 180 m`，按当前载荷相机参数计算 GSD，并校验 0.33 m/px 上限。
- 天气锁按真实在线天气中的 10 m 风速/阵风与降水字段执行；风速超过 12.0 m/s 或达到明确定义的强降水条件，确定性返回 HTTP 403 `STOP_WEATHER`。不能把普通降雨或缺失天气默认为安全；快照/过期天气需明确提示，不作为“实时气象”。
- LOS 使用沿 DEM 栅格的 Bresenham/等价逐格遍历并对地形高程插值；沿基站—无人机/中继—目标线段校验 `DEM + 15 m` 保守植被净空。该固定 15 m 是遮挡判定假设，不宣称来自林冠高度数据。遇到山脊遮挡返回 `COMM_OCCLUDED` 与负最小净空量，并自动搜索山脊候选中继位置，给出双跳 LOS 可行性。剖面联动显示地形、基站、无人机、中继、直连/双跳 LOS 线、遮挡状态、最小净空和链路可用率；单机直连、抬高海拔 +60 m、中继三种策略可切换，并允许用户拖动巡检距离/点位即时刷新。
- 逐航点累积巡航与爬升能耗、逆风代价，600 Wh 中保留至少 120 Wh 返航储备；任一路径预算不足返回明确错误，不得只在 A/B 结果中隐藏超限。
- 风险加权多机巡检对比单机均匀扫描；输出航线/中继点、LOS 通过率、目标覆盖率、爬坡/总能耗、返航剩余电量、未覆盖高风险网格。支持火险 FIRMS 模式与松材线虫/林木枯死巡查模式（后者使用显式独立风险输入，不冒充 FIRMS 火点）。可保存的巡检结果写入既有 `patrol_missions`，沿用现有审计/快照绑定。
- 验收测试固定有效电量 480 Wh：固定海拔模式触发 HTTP 422 `TERRAIN_COLLISION_RISK`；高山 DEM 的单机直扫因 LOS 遮挡中断，启用 DEM 仿地 + 双机风险加权巡检 + 山脊中继后，目标高风险覆盖率达到 85% 或更高、返航剩余电量不少于 20%。若当前真实样区与数据产品分辨率不足以满足这一组指标，测试应暴露真实差距，不通过合成地形强行达标。

### 5. API、寻路与前端真实/教学区分

- `app/models/contracts.py`、`app/api/routes.py`：扩展摄取响应承载 `elevation`/既有 `dem_values`（提供同一栅格的明确一致字段）、森林面、瞭望塔、道路图、火点属性和来源 metadata；维持逐源 freshness 与整体降级语义，不破坏既有 `dem_values` 消费者。
- `app/geo_routing.py`：由 OSM 道路拓扑构建可寻路图，关联安全道路过滤与最近水点查询；无有效拓扑/水点时返回明确空状态。
- `frontend/src/api.ts`、`frontend/src/main.ts`、`frontend/src/fixtures.ts`：显示 DEM 实际分辨率、各源时间/状态和教学/已核验标识；有效数据缺失时不将教学数据冒充真实数据。显式离线教学模式可显示合成 fixture，但地形/火点均有教学标识并与真实数据状态隔离。
- 沙盘布局参考用户新增的交互截图：标题/说明、巡检位置滑块、三策略按钮、DEM 剖面、链路状态/最小净空/红外回传率指标、实时通报和一句话结论；拖动滑块或点击策略按钮后剖面与指标同步更新。截图中的 `3.68 km`、`-275 m`、`-246 m`、`+23 m`、`99.2%` 等数值只是教学示意，不作为真实数据默认值或验收硬编码；实测遮挡、净空和链路率须由实际 DEM/算法计算，教学示意要始终显式标记。
- `frontend/src/flightSandbox.ts` 与相关视图：接入真实 DEM 支持 3D 仿地轨迹，地形缺失时明确显示无真实 DEM 空态；实现剖面 LOS、中继点和遮挡/电量/覆盖指标交互，给出单机/中继/多机策略控制。不得在真实数据模式下用 `createTeachingTerrain()` 生成山地。

### 6. 测试

- `tests/integration/test_sector_ingest.py`、`tests/integration/test_api.py`：用 mock transport 验证各 provider 请求/响应、Elevation 批量、亮温/FRP、近期与历史热点权重、OSM 类型筛选与拓扑、天气连续无雨天数、并发/单源超时降级。
- 更新/增加 snapshot 和契约测试：4 km 范围、约 90 m spacing、网格/边界一致、UTC 与 30 分钟 freshness、缺字段、异常坐标、manifest 来源和 hash 校验、三包各自 sector 绑定；mock 测试不依赖外网。
- `tests/unit/test_mountain_planner.py`、`tests/integration/test_sim_stream.py`：以确定性 DEM/weather fixtures 覆盖 40/180 m AGL 边界、GSD 上限、12 m/s 天气锁和强降水锁、15 m LOS 净空、山脊遮挡 `COMM_OCCLUDED`、中继双跳、逐航点能耗/返航储备、风险加权多机覆盖及 A/B 对比；固定 480 Wh 可用预算验证验收样例和错误码。
- 前端测试验证无 DEM 不渲染合成山地、教学 fixture 显示教学标记、真实快照显示分辨率/来源/火点字段；沙盘测试覆盖巡航位置、AGL、LOS/中继状态、策略切换、覆盖/剩余电量更新。

## Assumptions & Decisions

- 已确认采用 Open-Meteo Elevation 返回的 Copernicus GLO-90（约 90 m）而非用户最初写的 30 m 级；界面不得标称 30 m。Open-Meteo 文档注明服务使用 90 m DEM，最多批量 100 个坐标。
- 已确认三地按 4 km × 4 km；凉山沿用原快照中心，另两地使用官方行政/保护区坐标范围的代表中心点，坐标来源写入包元数据。
- 历史热点权重暂定采用最近五个完整年度与近 10 日近期数据两个窗口；各窗口均在 metadata 明示。FIRMS 按实际产品覆盖能力采集，MODIS/VIIRS 标称分辨率分别记录。
- 在线 weather fresh 阈值沿用配置的 30 分钟；离线天气一直标 historical/stale，不标 fresh。
- 只在真实来源证据齐全时生成 `verified_source` 离线包；缺 token/数据不可得时不造数填充。

## Verification

1. `python -m pytest`：完整后端测试通过；在线适配器全部通过 fake/mock transport，无测试要求外网。
2. 前端单测与 build 通过；验证真实数据空态、教学模式、三地快照来源/分辨率状态，以及 DEM 仿地剖面、LOS 遮挡与中继策略交互。
3. 对三个快照逐一调用 `load_snapshot` 和 snapshot-only ingest；校验 4 km bbox、栅格间距、来源 metadata、所有文件 SHA-256 和 sector 绑定。
4. 用 MockTransport 覆盖 NASA/Open-Meteo/Overpass 混合成功、部分超时、缺字段、token 缺失，核实 API freshness、fallback reason、降级状态及天气年龄边界。
5. 规划器验收样例验证固定海拔 HTTP 422 `TERRAIN_COLLISION_RISK`、天气 HTTP 403 `STOP_WEATHER`、LOS `COMM_OCCLUDED`、中继双跳及 480 Wh 可用电量下覆盖率/返航储备目标；按真实 DEM 测试，不用假地形硬凑结果。
6. 抽查 API JSON：无 token 泄露；无数据时没有假山丘/假火点；`bright_ti4`、FRP 与事件日期来源可追溯。

## Source references

- Open-Meteo Elevation API（Copernicus GLO-90/90 m，批量坐标）：https://open-meteo.com/en/docs/elevation-api
- NASA FIRMS Area API：https://firms.modaps.eosdis.nasa.gov/api/area
- NASA FIRMS Archive：https://firms.modaps.eosdis.nasa.gov/download/
- NASA FIRMS API 历史日期用法：https://firms.modaps.eosdis.nasa.gov/content/academy/data_api/firms_api_use.html
- 天目山国家级自然保护区坐标范围：https://www.fnrrc.com/ziranbaohuqujianjie/9688.html
- 加格达奇区人民政府坐标范围：https://www.jgdq.gov.cn/jgdq/c100757/zoujin.shtml
- Open-Meteo Weather API：https://open-meteo.com/en/docs
- OpenStreetMap Overpass API/数据署名规则按其官方文档及 OSMF attribution/license 要求实现。
