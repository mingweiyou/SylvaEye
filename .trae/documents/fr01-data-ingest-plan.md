# FR-01 林区数据加载、溯源和在线失败降级实施计划

## Context

当前仓库已具备 FastAPI、Pydantic v2、SQLite WAL、六张基础表和统一错误响应，但尚无离线快照加载、数据来源溯源、DEM/天气/FIRMS/OSM 解析、FR-01 算法或在线源降级能力。本次只实现 `spec.md` 的 FR-01，不实现后续山地规划、火情道路算法和前端业务页面。工作区没有可核验的凉山数据，因此建立明确标注为 `teaching_example: true`、`verified_source: false` 的确定性最小 fixture，不能称为真实采集或实时数据。

## 推荐实现

1. 扩展配置和 Pydantic 契约。
   - 在 `app/core/config.py` 增加快照根目录、在线 endpoint、timeout、有限重试次数、天气 freshness 阈值和 FIRMS token 环境变量名；token 只读取环境变量，不进入 manifest、数据库或响应。
   - 在 `app/models/contracts.py` 增加 manifest、逐源 metadata/freshness、DEM、天气、FIRMS、OSM、FR-01 ingest 请求/响应模型，并继续强制 UTC ISO-8601、WGS84 范围和 JSON 字段校验。
   - 复用 `app/core/errors.py` 的 `ApiError`，稳定错误码至少覆盖 `INVALID_MANIFEST`、`INVALID_DEM`、`INVALID_WEATHER`、`INVALID_FIRMS`、`INVALID_OSM`、`ONLINE_SOURCE_TIMEOUT` 和缺失必需来源。

2. 实现离线快照加载。
   - 新增 `app/data_sources/snapshots.py`、`app/data_sources/__init__.py`，读取 manifest、DEM JSON、weather JSON、FIRMS CSV、OSM GeoJSON。
   - 校验 manifest 的样区 bbox、WGS84/网格坐标系、网格间距、文件路径、来源 URL、采集时间、license/attribution、checksum 及 `teaching_example`/`verified_source` 标记。
   - 对文件做 SHA-256 校验；缺字段、路径不存在或 checksum 不符时返回稳定错误，不静默填补。
   - 新增 `data/seeds/liangshan_teaching_v1/` 最小确定性 fixture：10×10 以上有起伏 DEM、教学天气、合成 FIRMS CSV、合成 OSM FeatureCollection；manifest 明确声明教学样例、非实时、待后续替换。

3. 实现确定性地形、FWI 和 risk 计算。
   - 新增 `app/sector_ingest.py` 或服务模块，校验 DEM 至少 10×10、二维尺寸匹配、所有值有限、起伏至少 20m；所有失败统一映射 `INVALID_DEM`。
   - 新增纯函数计算规则网格坡度/坡向，使用 manifest 的水平网格间距；平坦单元坡向用 `null`/flat 语义，不伪造正北。
   - 实现教学级简化 FWI，输出并限制到 1..5，同时返回算法版本和输入摘要；不声称完整加拿大 FWI。
   - 实现 `[0,1]` risk grid，区分有效空 FIRMS 与 FIRMS 不可用，缺失数据不得静默当作低风险。

4. 实现在线适配器与按源 fallback。
   - 新增 `app/data_sources/online.py` 和可注入 transport 协议/实现；分别封装 Open-Meteo、NASA FIRMS、OSM Overpass。
   - 支持 connect/read timeout、有限重试；仅对超时、连接错误和 5xx 重试，4xx 不无限重试；日志、异常和响应不得泄露 FIRMS token。
   - 在线成功后仍走同一份解析和校验；失败或无效响应按来源回退到对应 snapshot。响应逐源记录 `source_mode`、`fetched_at`、状态、快照时间、fallback reason；整体 freshness 取必需来源最差状态，天气超过 30 分钟不能标记 fresh。
   - 提供 fake transport 注入点，测试不访问真实外网。

5. 实现摄取服务、数据库写入和 API。
   - 新增 `app/sector_ingest.py`，编排 snapshot-only 和 online-preferred/必要的 online 行为，单事务写入/复用 `forest_sectors` 和 `dem_weather_snapshots`，保留快照历史，不覆盖历史版本。
   - 在 `app/api/routes.py` 增加 `POST /api/v1/sectors/ingest`；无网络的 snapshot 模式必须成功，DEM/manifest 无效时返回统一错误格式和 request_id。
   - 复用现有六表结构，把规范化 DEM、天气、FIRMS、terrain/risk 和逐源 metadata 放入现有 JSON 列；不增加后续算法所需表，不让 GET `/sectors` 隐式联网。

6. 测试和文档边界。
   - 新增 snapshot、terrain、weather/FWI/risk、freshness、online adapter 和 ingest API 测试。
   - 覆盖离线成功、伪平地、NaN、缺字段、checksum、天气过期、在线超时/500 回退、无 fallback 失败、FWI 1/5 边界、risk [0,1]、无 token 快照模式、token 不出现在响应/metadata。
   - 更新 README 的 FR-01 启动/数据状态说明，列出教学 fixture 后续需替换为经核验来源快照；不修改 constitution.md 的安全原则，也不把任务清单中后续功能提前标完成。

## 关键文件

- `app/core/config.py`
- `app/core/errors.py`
- `app/models/contracts.py`
- `app/api/routes.py`
- `app/data_sources/snapshots.py`
- `app/data_sources/online.py`
- `app/sector_ingest.py`
- `data/seeds/liangshan_teaching_v1/manifest.json`
- `data/seeds/liangshan_teaching_v1/dem.json`
- `data/seeds/liangshan_teaching_v1/weather.json`
- `data/seeds/liangshan_teaching_v1/firms.csv`
- `data/seeds/liangshan_teaching_v1/osm.geojson`
- `tests/unit/test_snapshot_sources.py`
- `tests/unit/test_terrain.py`
- `tests/unit/test_fire_weather.py`
- `tests/unit/test_freshness.py`
- `tests/integration/test_sector_ingest.py`

## Verification

1. 运行 `python -m pytest`，确认原有数据库/API 测试和 FR-01 新测试全部通过。
2. 使用 TestClient 调用 `POST /api/v1/sectors/ingest` 的 snapshot 模式，确认无网络仍返回完整快照、terrain、FWI、risk、逐源 freshness 和教学样例声明。
3. 使用 fake transport 模拟天气超时、FIRMS 5xx、OSM 无效 payload，确认有限重试后按源回退、`degraded=true`、快照时间和原因可见。
4. 使用非法 DEM、NaN、伪平地、缺 manifest 字段和过期天气 fixture，确认稳定错误/状态，不生成伪造数据。
5. 检查 git diff，确认没有真实 token、未核验真实采集声明或对 constitution.md 的修改。
