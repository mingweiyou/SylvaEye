# FR-05 前端工作台实施计划

## Context
当前前端是 TypeScript + Vite + 原生 DOM，只有基础 health/sectors 页面和 Vitest 单测；后端已有 FR-01 至 FR-04 API，但没有 SSE 和导出接口。目标是在不更换现有前端框架的前提下，交付可离线完成主流程的响应式工作台。前端只展示后端安全结论，不自行推导风险、审批或飞行安全；课程数据必须标明教学仿真、历史/离线或缺失状态。

## 推荐实现

1. **前端状态与 API 层**
   - 保留原生 DOM + TypeScript + Vite，不引入 React/Vue。
   - 扩展 `frontend/src/api.ts`，封装 health、sectors ingest、patrol plan/A-B、incident assess、agent、HITL、audit query/verify；统一处理 `error/request_id`。
   - 新增 `state.ts`，维护单一 `AppState`：样区、snapshot/online、任务模式、loading/error/offline/stale、规划、火情、SSE、HITL、审计等。缺失值统一显示“暂无”，不转为 0。
   - 新增 `fixtures.ts`，提供明确标记的离线教学快照响应；网络失败时只进入 offline/historical 状态，不伪造实时数据或安全结论。

2. **工作台渲染**
   - 重写 `main.ts` 为事件驱动的单页工作台，新增可访问的表单、按钮、标签和状态区域。
   - 新增 `canvas.ts`：Canvas 只按后端返回 DEM/risk/火点/道路/水点/路线/火线坐标绘制 2.5D 视图，提供图例、单位、来源时间、仿真声明；风险颜色同时显示文字等级。
   - 新增 `render.ts` 或同等渲染模块，分区展示：
     - 样区/来源/任务模式和 stale/degraded/offline 状态
     - 地形风险图、剖面/LOS 余量、AGL/GSD、算法版本、模拟红外 PIP
     - 巡检规划表单、单机/多机 A/B 指标和简单 SVG/CSS 图表
     - 火情工单、双光证据、15/30/60 分钟切换、绕行路线和 ETA
     - 模板智能体结果、SSE 连接/断开状态
     - 审批前检查、批准/拒绝、审计时间线、验证结果
   - 新增 `export.ts`，导出当前后端返回的 JSON 和 GeoJSON；文件名和内容包含教学仿真/快照标识，不补齐缺失字段。

3. **SSE 与降级**
   - 新增 `stream.ts`，优先连接后端 SSE；当前后端无 SSE 时显示“连接不可用”，使用明确标记的本地教学事件 fallback，支持断线、重连提示、序号去重和结束状态。
   - fallback 不改变后端安全状态、不自动批准、不将模拟遥测标成实时。

4. **响应式和无障碍**
   - 扩展 `style.css`：桌面多列、窄屏单列，所有表单与按钮可操作；Canvas 使用固定最小高度并在窄屏缩放，避免控件重叠；补充 focus 样式、`aria-live`、表格表头和状态文本。
   - 明确处理 loading、empty、offline、stale、validation error、server error、pending、approved、rejected。

5. **测试与运行**
   - 扩展 Vitest：状态/缺失值、API 错误映射、Canvas 调用、SSE fallback/去重、导出内容和关键 DOM 状态。
   - 增加 Playwright 作为开发依赖和配置，新增至少一条离线完整流程：启动页面→选择教学 snapshot→加载工作台→规划/A-B→火情窗口→蔓延切换→agent→HITL 状态→审计验证→JSON/GeoJSON 导出→断线状态检查。测试通过 mock API/fixture 保证不依赖外网；不替换现有 Vite 技术栈。
   - 运行 `cd frontend && npm test && npm run build && npx playwright test`；开发运行 `npm run dev`，后端按现有命令启动并由 Vite `/api` 代理。

## 关键文件

- 修改：`frontend/src/main.ts`、`frontend/src/api.ts`、`frontend/src/style.css`、`frontend/package.json`
- 新增：`frontend/src/state.ts`、`frontend/src/render.ts`、`frontend/src/canvas.ts`、`frontend/src/stream.ts`、`frontend/src/export.ts`、`frontend/src/fixtures.ts`、Vitest/Playwright 测试和配置
- 复用：现有 `/api/v1` 后端契约、Vite `/api` 代理、FR-01 至 FR-04 返回字段

## 验证与限制

最终报告前端测试、TypeScript 构建和 Playwright 结果，并提供启动命令/URL。SSE 和导出后端接口尚不存在时，前端必须明确展示不可用或教学 fallback；不得声称为实时数据、真实火情、真实飞行控制或不可篡改审计。
