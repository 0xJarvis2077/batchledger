# 架构与开发约定

BatchLedger 将本地文件组织成不可变数据快照，再把质量决定、转换血缘和任务状态
持久化，最后生成无需原工作区即可校验的交付包。目标是单机和本地 SQLite；多个
worker 使用各自连接并发领取任务。运行时只使用 Python 3.11+ 标准库。

## 数据流与依赖方向

```text
文件 → ingest → 原始快照 → transform → 类型明确的快照
                                      ↓
                                   quality
                                  ↙       ↘
                              通过分区   隔离分区 + 报告
                                  ↓
                             transform → delivery

pipeline 负责安排上述服务、保存检查点、处理失败和重试。
```

依赖方向为 `CLI / pipeline adapter → services → storage 或纯领域模块`。
`codec` 负责有限 JSON、规范编码与摘要，`errors` 负责公共错误类别。解析、规则和
转换逻辑可脱离数据库使用；服务层才决定如何保存结果。模块导入期间不读环境变量、
不联网、不建立数据库，也不修改全局日志配置。

## 模块边界

| 模块 | 输入与输出 | 关键约束 |
| --- | --- | --- |
| storage | JSON 对象记录 → 不可变 Dataset | 每次入库在事务内完成；ID 绑定内容与语义元数据；别名用版本 CAS |
| ingest | 显式路径、ReadOptions → 记录迭代器 | 保留 CSV 字符串；检查实际读取量；ZIP 不解压到磁盘 |
| quality | 记录、QualitySpec → 分区或 RowDecision | 类型不隐式转换；unique 观察全部输入；报告只在 EOF 后完整 |
| transform | 记录、TransformPlan → 结果与 lineage | 无 eval；原始数据不变；全量操作声明容量；记录阶段摘要与源行映射 |
| pipeline | 有向无环计划、已注册 handler → Job | 稳定拓扑顺序；租约 token 和 generation 隔离旧 worker；检查点持久化 |
| delivery | 固定快照 → ZIP / 版本差异 | 不覆盖目标；JSONL 是类型保真数据；CSV 为展示视图；离线重算证据 |

跨模块记录必须是字符串键和有限 JSON 值；布尔值不冒充数值。字段名始终表示字面
顶层键，点号不隐式表示嵌套访问。规范 JSON 排序对象键，记录内容摘要按输入顺序
对每行规范 UTF-8 加一个 LF 后计算 SHA-256。

## 持久化和发布

工作区含 `workspace.json`、`catalog.sqlite3` 及 SQLite 正常运行所需的 WAL 文件。
目录必须显式初始化；已初始化工作区丢失数据库会报错，避免意外创建空目录。
数据集名称是标签，不自动成为引用；命令引用使用完整 64 位 ID 或显式建立的别名。

`services.intake` 先校验源文件身份，复制成有界临时快照并核对摘要，再解析该副本。
`services.quality` 保存规范、通过/隔离分区和报告，最后写 receipt 作为发布完成标记。
`services.transform` 保存计划和血缘后发布输出快照，支持从持久输入重新计算结果。
这些服务先完成计算，再保存不可变结果；跨数据集发布中断可能留下中间快照，重试
通过内容身份复用它们，不把中间写入伪装成完整作业结果。

队列表使用独立的 pipeline schema 版本。每个 worker 的 SQLite 连接归当前线程
所有；租约校验与状态修改在同一写事务中完成。计算可能执行多次，输出发布和检查点
依赖租约隔离，外部系统副作用需要调用方自己的幂等协议。

## 可复现与验证

纯领域测试覆盖有效输入、错误边界、类型语义和确定性；服务测试覆盖真实 SQLite
事务、原始证据、回滚与复算；队列测试覆盖独立进程、崩溃、租约替换和恢复；交付
测试覆盖篡改、资源限制和同目标并发发布。所有测试使用临时目录和合成记录。

`tools/build.py` 按固定顺序和固定 ZIP 元数据打包应用源码；同一构建环境中的相同
源码产生相同 zipapp。交付 ZIP 使用固定元数据和 STORED 压缩方式，减少不同 zlib
版本带来的字节差异。哈希用于完整性检查，认证和签名不在当前协议内。

每个模块的详细权衡见 `design-storage.md`、`design-intake.md`、`design-quality.md`、
`design-transform.md`、`design-pipeline.md` 和 `design-delivery.md`。代码修改先定位
规则所属层，再添加能证明行为变化的测试；真实提交记录实现顺序，不伪造历史活动。
