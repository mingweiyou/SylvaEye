# FR-02 山地巡检规划实施计划

## Context

当前项目已具备 FR-01 离线 snapshot、DEM/天气加载、SQLite 六表和 FastAPI 统一错误响应，但尚无山地巡检规划。FR-02 需要在后端用确定性 Python 算法完成仿地航点、AGL/GSD、能耗与返航、天气停飞护栏、DEM 剖面 LOS、中继双跳和 uniform/risk-weighted A/B 对照。前端和 LLM 不参与安全判定；fixed_altitude 只能作为反例模拟，不得保存为合规计划。

## 实施方案

1. 新增 `app/mountain_planner.py`，保持核心算法不依赖 FastAPI/数据库。
   - 使用不可由请求覆盖的版本化 `PlannerConfig`：AGL 40–180m、电池 600Wh、可用预算 480Wh、每点最低剩余 120Wh、GSD 参数、15m LOS 余量、课程仿真能耗参数。
   - 实现 DEM 网格到局部米制和 bbox/WGS84 输出；复用 `load_snapshot`、`validate_dem`、`terrain_metrics`。
   - `terrain_following` 严格生成 `z_uav_m = dem_z_m + agl_m`；`fixed_altitude` 逐点重新计算 AGL，任一点越界返回稳定错误，且在事务写入前终止。
   - 实现 `GSD = agl_m * 12 / (13 * 1000)`，180m 对应约 0.1662m/px，并约束不超过 0.17m/px。
   - 实现天气护栏：阵风 `>12.0m/s`、雷暴或强降水返回 HTTP 403 `STOP_WEATHER`；12.0m/s 允许并加边界 warning。
   - 实现规格化航段能耗：平飞、逆风、上升势能，下降不返还；明确加入出航、任务航段和返回起点，逐航点计算 `600 - cumulative_consumption`，总耗电不得超过 480Wh、每点不得低于 120Wh，否则 `INSUFFICIENT_ENERGY`。
   - 实现 Bresenham/离散 DEM 剖面 LOS，端点不参与遮挡，15m clearance，profile 少于 2 返回 `INVALID_PROFILE`，中间最小 margin 小于 0 报告 `COMM_OCCLUDED`。
   - 中继候选只来自覆盖区域 DEM 网格高点，逐个检查 `base→relay` 和 `relay→UAV` 两段；无真实候选时返回 `relay_available=false` 和 warning，不虚构坐标。
   - 实现统一覆盖判据（网格中心+半网格覆盖半径）与指标计算；`uniform_single` 使用确定性蛇形/行列顺序，`risk_weighted_multi` 按风险降序、row/col 稳定平分并轮询分配，多机和能量约束共用。
   - A/B 结果使用相同 snapshot、AGL、天气、电池和覆盖判据，报告实际 coverage、high-risk coverage、能耗、LOS，不硬编码指标。

2. 扩展 `app/models/contracts.py`。
   - 增加 `PatrolPlanRequest`：`sector_id`、`snapshot_id`、`agl_m`、`uav_count`、`enable_relay`、`planner`、`flight_mode`，extra forbid。
   - 增加 `PatrolABCompareRequest` 和计划/航点/能源/LOS/中继/覆盖/A-B 响应模型，响应带 `request_id`、`algorithm_version`、snapshot ID、`simulated=true`、warnings 和 executable/status。
   - 保留统一 UTC、单位和 JSON 契约；不把课程仿真参数描述成真实飞机性能保证。

3. 扩展 `app/db/repository.py`，新增事务友好的 mission/telemetry 批量写入函数。
   - `patrol_missions` 保存模式、uav 数量、relay、完整 3D 路线和 metrics；`telemetry_events` 每个模拟航点一条，`event_type=simulated_waypoint`。
   - 规划服务只在全部安全校验通过后，在同一事务写入 mission 与 telemetry；固定高度违规、天气拒绝、能量不足和不可执行计划不得写入 `patrol_missions`。
   - 不扩展审计表，不提供审计更新/删除接口。

4. 扩展 `app/api/routes.py`。
   - 新增 `POST /api/v1/patrol/plan`：加载指定 snapshot，调用天气护栏和纯算法，成功才持久化并返回任务；错误继续使用统一 `{error, request_id}` 格式。
   - 新增 `POST /api/v1/patrol/ab-compare`：不依赖已有 mission，使用同一输入分别计算 `uniform_single` 和 `risk_weighted_multi`，返回两组指标和 delta，不保存违规或非必要的 A/B 结果。
   - 保持现有 health、sectors、ingest 行为不变。

5. 新增测试。
   - `tests/unit/test_mountain_planner.py`：AGL 39.99/40/180/180.01、GSD 公式、terrain-following 高度、fixed-altitude 山脊反例、天气 12.0/12.01/雷暴/强降水、上坡/逆风/下降/返航能耗、480Wh/120Wh、电量边界、LOS 背坡/端点/profile、中继双跳和无候选、覆盖率实际计算、A/B 确定性。
   - `tests/integration/test_patrol_api.py`：plan 成功和错误状态、成功后 mission/telemetry 写入、fixed-altitude 拒绝无数据库副作用、A/B 同基线和返回结构。
   - `tests/unit/test_mission_persistence.py`：事务回滚、外键、遥测唯一约束和只保存 executable 计划。

## 关键限制

- 规划算法是课程仿真确定性启发式，不是最优路径或真实无人机性能保证。
- LOS 是 DEM 几何近似，不是无线电 Fresnel/带宽/多径模型；中继双跳只表示几何通视。
- 所有遥测标记为 simulated。
- 不实现前端页面、SSE、火情研判、审批或真实无人机控制。

## 验证

1. 运行 `python -m pytest`，确认原有 FR-01/数据库测试和 FR-02 新测试全部通过。
2. 用 TestClient 调用 `/api/v1/patrol/plan`，检查成功响应、mission/telemetry、每航点 AGL/GSD/剩余电量/LOS。
3. 分别验证高度、天气、能量、LOS、中继错误及固定高度反例均在写库前失败。
4. 调用 `/api/v1/patrol/ab-compare` 两次，确认同一输入结果一致、覆盖率由算法计算、没有硬编码指标。
5. 检查 diff，确认没有修改 constitution.md、没有真实密钥、没有把课程仿真描述为真实性能。
