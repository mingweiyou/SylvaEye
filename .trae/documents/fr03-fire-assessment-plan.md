# FR-03 双光火情鉴别、教学级火线蔓延与林道绕行实施计划

## Context
当前仓库已完成 FR-01/FR-02，具备快照加载、统一错误响应、SQLite `fire_incidents` 表和基础契约，但尚无 FR-03 鉴别、火线、道路路由及 assess API。目标是在后端实现确定性、可测试的教学仿真；火线模型不宣称真实预测，前端和 LLM 不参与安全判断。

## 推荐方案

1. **新增纯算法模块 `app/fire_assessment.py`**
   - 实现 `triage_dual_band`，严格按“报备围栏→裸岩误报→真火→待复核”的顺序返回 verdict 和 evidence。
   - 在服务边界校验有限温差、烟羽置信度、风速 `[0,60]`、风向 `[0,359]`、坡度 `[0,60]`、WGS84 坐标范围；非法输入抛出 `ApiError(..., 422)`。
   - 实现 `simplified_rothermel_v1`：使用规格公式计算教学级蔓延速率，按主风方向生成 15/30/60 分钟 Polygon GeoJSON，并返回面积 `m²/ha`、模型版本、参数和明确的教学近似标记。

2. **新增地理/路由模块 `app/geo_routing.py`**
   - 由快照 bbox 中心选择适合样区的局部 UTM/米制投影；将输入坐标、道路 LineString、水源 Point 和火线几何统一投影后计算距离、面积与相交。
   - 使用 Shapely 判断道路与 30 分钟火线的相交关系，排除受威胁路段。
   - 将剩余道路 LineString 端点构造成 NetworkX 图，边权使用米制长度；以样区入口/事件附近节点到安全目标节点执行 Dijkstra，返回 GeoJSON 路线、距离、ETA 和路线状态。
   - 水源仅从快照真实 Point 中选择并吸附到可达节点；没有水源、无可达水源或没有安全路线时返回 `null` 与明确 warning/status，不推断数据。
   - 在 `pyproject.toml` 增加并固定兼容范围的 `shapely`、`networkx`、`pyproj` 依赖；不实现会伪造结果的纯 Python 几何 fallback，依赖不可用时应明确失败。

3. **扩展契约与持久化**
   - 在 `app/models/contracts.py` 增加 `IncidentAssessRequest` 及响应相关结构，保持 `extra="forbid"`、坐标和数值边界校验。
   - 在 `app/db/repository.py` 增加 `save_incident`，在一个 SQLite 事务中写入 `fire_incidents`；必要时同时追加创建事件审计，失败整体回滚。复用现有 `fire_incidents` 表，不改迁移结构。
   - `state` 使用可解释状态：真火为待审批状态，其余只记录研判结果，不生成自动批准派遣。

4. **增加 API**
   - 在 `app/api/routes.py` 增加 `POST /api/v1/incidents/assess`。
   - 复用 `load_snapshot` 和快照 sector 校验，调用算法模块，响应包含 incident ID、verdict、evidence、15/30/60 分钟火线、道路状态/绕行路线/ETA、水源和 warnings、`algorithm_version`、`simulated/teaching_example`。
   - 所有算法异常通过现有统一错误格式返回；不得由请求端覆盖安全结果。

5. **测试**
   - 新增算法单测：四种 triage 分支、阈值边界、非法输入、教学模型参数/三个时间窗口和合法 GeoJSON。
   - 新增地理路由单测：投影米制距离、道路被火线截断后的安全绕行、无安全路线、无取水点、水源不虚构。
   - 新增持久化/API 测试：成功 assess、sector/snapshot 不匹配、422 错误、`fire_incidents` 记录和事务回滚。
   - 运行全量 `python -m pytest -q`，并单独检查 FR-03 API 响应与 GeoJSON 结构。

## 关键文件

- 修改：`pyproject.toml`、`app/models/contracts.py`、`app/api/routes.py`、`app/db/repository.py`
- 新增：`app/fire_assessment.py`、`app/geo_routing.py`、FR-03 单元/集成测试
- 复用：`app/data_sources/snapshots.py`、`app/core/errors.py`、`app/db/migrations.py`、`data/seeds/liangshan_teaching_v1/osm.geojson`

## 验证与局限

验证只覆盖确定性教学算法、快照 GeoJSON、投影几何和模拟道路图。模型不等价于正式 Rothermel/FARSITE、真实火灾预报、真实燃料/气象场、消防调度或导航服务；OSM 教学道路和水源缺失时只能报告不可用。最终报告需列出这些局限及任何未解决依赖/部署问题。
