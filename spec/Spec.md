# SylvaEye 工程契约索引

基础验收按 [SPEC_01](../SPEC_01_目标与边界.md) 的单样区四步演练执行。接口与存储演进见 [SPEC_02](../SPEC_02_数据与接口.md)，状态与专项测试见 [SPEC_03](../SPEC_03_红线与验收.md)。Three.js、多样区、森林健康人工标注与复访、本机 MCP 只读工具和消融实验单列为扩展。外部模型与第三方宿主尚未联调。


以[系统规格](../spec.md)第 4 章和 [运行时 OpenAPI](openapi.yaml) 为验收依据。对应的 Pydantic 定义由 [contracts.py](contracts.py) 导出，SQLite 初始化见 [schema.sql](schema.sql)。

[复评指南](../复评指南.md)列出运行命令、自动化验证和模拟边界。[消融实验](experiment-results.json)记录三套快照及各组原始测量值。[本机自检](live-check.json)只记录最近一次检查的结果，不能据此判断当前端口仍然在线。

本轮覆盖随航演练、跨季对照、本机 MCP 和在线故障隔离。[自动化结果](test-results.json)保留逐条测试名、耗时或通过状态。[跨端口记录](browser-check.json)来自本机独立 Chrome 页面，本次[课程网页探测](course-check.json)单独留存。

1.8 版增量见 [接口契约](../SPEC_02_数据与接口.md)。[故障与回放记录](runtime-cases.json)包含四类来源的超时、503、内容异常、全离线规划和 SSE 终止游标结果。用 [复评指南](../复评指南.md) 复现实验。
