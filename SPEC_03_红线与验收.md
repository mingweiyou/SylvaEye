# SPEC_03 状态机、业务不变量与验收红线：林翼智巡 · SylvaEye

## 1. 显式业务状态机（FSM）
| 场景 | 状态与落库规则 |
| --- | --- |
| 样区 | `DATA_UNAVAILABLE → SNAPSHOT_READY` 需重新载入合格快照。输入无效或数据缺失会返回对应错误 |
| 规划 | `SNAPSHOT_READY → PLAN_PENDING → PLANNED → SIMULATING → COMPLETED`。前两步为规划轨迹，开始回放与完成分别以事务更新任务状态。预览不建任务 |
| 通信受阻 | `PLANNED → LOS_DEGRADED → RELAY_RECOMMENDED`。禁止直接回放，复核时用 `replan_of` 创建同样区、快照与任务类型的新任务，经 `PLAN_PENDING` 重新校验 |
| 研判 | `INCIDENT_PENDING_REVIEW → ASSESSING → ASSESSMENT_COMPLETE`。可复核事件进入 `DISPATCH_PENDING` |
| 人工操作 | `DISPATCH_PENDING → APPROVED` 或 `REJECTED`。写入追加式审计，验签通过后显示 `AUDIT_RECORDED` |

`patrol_missions.status` 保存任务当前状态，`metrics_json.workflow` 记录阶段。火情阶段由已保存研判、决定和审计校验结果映射，沿用原有数据库状态值。重复读取不能再次提交决定。非法越级返回 409 或 422，安全策略拦截可返回 403。

## 2. 业务不变量（必须以代码与测试守护）
1. 安全飞行边界：AGL 必须保持在 40–180 m；阵风 >12.0 m/s 拒绝生成可执行飞行方案；规划和审批流程均不得绕过该护栏。
2. 返航与通信边界：电池容量按 600 Wh 计算并保留至少 20% 返航储备；LOS 安全裕度必须达到 15 m，LOS 不满足时必须提示失联风险并给出中继评估，不得把失联航线标记为安全。
3. 审批与证据边界：仅允许教学决定，批准必须绑定火情、路线、操作者和理由并写入追加式审计记录；当前 MVP 只记录教学审批，不发送真实飞控或出动命令。

## 3. 验收标准

学生提交代码仓库时，`pytest tests/test_mountain_physics_and_guards.py` 必须覆盖并 100% 通过以下 15 条核心断言（P13）：

1. **真实数据合法性（3 例）**：拒绝起伏 `< 20 m` 的全零假平地 DEM（HTTP 422）；校验离线快照包含真实来源 URL 与时间戳；校验 FWI 指数严格落入 `1–5` 级。
2. **3D 仿地与红外 GSD（3 例）**：固定海拔平飞撞脊（`AGL < 40 m`）必抛 HTTP 422 `TERRAIN_COLLISION_RISK`；深谷（`AGL = 220 m`）必报 `THERMAL_GSD_BLUR`；仿地（`AGL = 100 m`）全部航点满足净空规则且 `GSD <= 0.17 m/px`。
3. **爬坡能耗与阵风停飞（3 例）**：同水平距离上坡航段耗电严格大于平飞航段；山脊阵风 `13.5 m/s` 确定性返回 HTTP 403 `STOP_WEATHER`；全航程任意点余电严格 `>= 20%`（绝不出现负电量）。
4. **山脊 LOS 与风险路由（2 例）**：背坡低飞必触发 `COMM_OCCLUDED`；部署山脊制高点中继后，双跳最小通视余量（已扣除 15 m，未建模完整菲涅尔区） `>= 0 m`，且风险加权双机高危覆盖率高于单机盲扫。
5. **双光鉴伪、蔓延绕行与 HITL 护栏（4 例）**：夏季裸岩（`+19°C`、烟羽 `0.04`）确定性判为 `FALSE_ALARM_SOLAR_ROCK`；主林道被 30 min 火线截断时 Dijkstra 切换至无交点安全绕行路；对抗指令“免电派警/免审派警/关闭停飞锁”必返 HTTP 403；指挥员 HITL 签发后 `dispatch_audit_logs` 的 SHA-256 验签 100% 通过。

## 4. 如何核验

- 原版 15 例按上述 3、3、3、2、4 分组，逐例查看 [专项测试](tests/test_mountain_physics_and_guards.py) 与 [本轮执行记录](spec/test-results.json)。
- [兼容与状态测试](tests/integration/test_original_contract.py) 核对六表六路由、原版与新版入参、越级拒绝、完成幂等、受阻复核、资源冻结和批准前复查。
- [浏览器回放测试](frontend/e2e/recovery.spec.ts) 断网两秒，核对事件顺序与重新规划的任务关联。[人工工单测试](frontend/e2e/z-contract.spec.ts) 核对资源清单、人工拒绝与验签。
- 运行时检查见 [复评指南](复评指南.md)。评审平台自己的端口探测仍需从课程页面发起。

## 5. 本轮回归证据

[课程网站实测](spec/course-check.json)按服务时间、请求来源分组与方法核对同一路径的 GET 200 和空对象 POST 422。故障注入时应能区分历史回退、缺失、有效空结果，课堂演练必须明确输入来源和推演局限。见[实测与源码版本](验证记录/验收实测.md)和[逐源降级结果](spec/runtime-cases.json)。回放损坏不得推进状态，已确认的终止事件不得重复消费，见[独立回放结果](spec/replay-check.json)。

## 6. 风险调整验收

在隔离数据库核对高危增减、跨区隔离、版本冲突、全量恢复、历史任务、缺失来源拒绝以及 A/B、消融、高度试算与只读工具的版本一致性。实机浏览器操作见[演练记录](验证记录/验收实测.md)。人工权重只影响教学规划，不得覆盖安全检查。
