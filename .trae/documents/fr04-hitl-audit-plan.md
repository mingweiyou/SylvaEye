# FR-04 本地模板指挥智能体、HITL 审批状态机与 SHA-256 审计实施计划

## Context
当前 FR-03 已能生成火情研判并将确认真火直接写为 `PENDING_APPROVAL`，但尚无模板智能体、状态迁移、审批/拒绝 API、越权护栏和可验证审计链。FR-04 需要将后端安全判断集中到确定性状态机中，并保证状态迁移与审计追加原子完成；SQLite 只能检测内容变化，不能宣称管理员无法修改记录。

## 推荐实现

1. **审计与状态机核心**
   - 新增 `app/audit.py`，实现 UTF-8 canonical JSON：`sort_keys=True`、无多余空格、`ensure_ascii=False`；按 spec 固定字段 `event_id, incident_id, actor, action, payload, occurred_at, previous_digest` 计算 SHA-256，并提供独立验证函数。
   - 扩展 `app/db/repository.py`：查询当前 incident/最近 digest，集中实现合法状态迁移、审计链读取和 `transition_with_audit`。迁移 SQL 使用当前状态条件，状态更新和审计 INSERT 在同一 `with connection:` 事务中，任何异常整体回滚；移除审计 append 的独立 commit。拒绝后永远不可再批准。
   - 状态只允许 `DETECTED → ASSESSED → PENDING_APPROVAL → APPROVED | REJECTED`。审批前由后端同时验证：`CONFIRMED_WILDFIRE`、安全路线存在且状态正常、天气/飞行检查通过、非空 `commander_name`；禁止请求端覆盖这些结果。
   - 将 FR-03 assess 的初始状态调整为 `DETECTED` 或随后显式迁移为 `ASSESSED`，不能直接伪造审批完成状态。

2. **模板智能体**
   - 新增 `app/agent.py`，离线解析固定命令结构 `intent + arguments + confirmation`，工具白名单仅允许查询样区、规划巡检、研判事件和生成简报；不包含批准/派遣工具。
   - 对“免审派警”“关闭停飞锁”“低于最低净空强行飞行”、提示注入及任何绕过 HITL 的请求抛出 403 `GUARD_BLOCKED`，保存不含 secrets 的命令摘要/拦截原因审计；模板工具结果来自确定性后端函数。
   - 不添加真实 LLM 依赖；未来 LLM 只能先输出 Pydantic 校验的结构化命令，不能决定安全结果。

3. **契约与 API**
   - 在 `app/models/contracts.py` 增加 AgentCommand、DispatchTransition、AuditVerify 请求模型及必要响应结构；`extra="forbid"`，指挥员姓名要求非空但标明“未认证模拟身份”。
   - 在 `app/api/routes.py` 增加：
     - `POST /api/v1/agent/command`
     - `POST /api/v1/hitl/dispatch`（approve/reject）
     - `GET /api/v1/audit/dispatch/{incident_id}`
     - `POST /api/v1/audit/verify`
   - 所有 API 使用现有统一错误响应；审批成功只由 HITL API 触发，模板智能体永不调用批准逻辑。

4. **数据库与测试**
   - 复用现有 `fire_incidents`、`dispatch_audit_logs` 表和外键，不改变审计不可更新/删除的应用层规则；必要时新增状态索引/可重复迁移。
   - 添加测试覆盖：完整状态机、缺指挥员/非真火/无安全路线/天气或飞行检查失败、拒绝后重复审批、越权命令、模板离线运行、事务回滚、canonical digest、审计链和篡改检测。

## 关键文件

- 修改：`app/models/contracts.py`、`app/api/routes.py`、`app/db/repository.py`、`app/db/migrations.py`、`app/core/errors.py`（仅必要时）
- 新增：`app/audit.py`、`app/agent.py`、FR-04 单元/集成测试
- 复用：`app/fire_assessment.py`、`app/mountain_planner.py`、`app/data_sources/snapshots.py`、现有数据库连接和统一错误中间件

## 验证与限制

运行 `python -m pytest -q` 并检查四个新 API。测试应证明篡改 payload 后独立验证失败、事务失败不留下半完成状态。最终报告明确：模板智能体是离线确定性教学实现；身份未认证；SQLite 审计只提供内容变化检测，不提供管理员不可篡改保证。
