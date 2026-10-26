# 只读核验持久队列

```sh
python3 -m batchledger --workspace .manual-workspace verify-queue
```

`verify-queue` 在单个 SQLite 只读事务内检查当前支持的第一版队列结构与执行证据，
返回 `verified`、`installed`、`schema_version` 以及已检查的 `jobs`、`checkpoints`、
`events` 数量。不存在队列时返回 `installed: false`、`schema_version: null` 和零计数，
不安装表或索引。缺少部分队列表、结构不匹配或不支持的版本返回 `integrity_error` / 5，
不会尝试修复。
临时 SQLite `BUSY` / `LOCKED` 锁冲突返回 `conflict` / 4，可以在锁释放后重试；
这类冲突不会被报告为持久证据损坏。

核验覆盖以下持久化合同：

- 核心队列表的列、主键与外键形状、版本记录、任务引用和请求 key 唯一性。
- 规范 JSON 计划和重试策略，计划的类型与 DAG 约束，以及将两者绑定的请求摘要。
- 任务状态、尝试预算、租约凭据及数值字段。过期租约属于可恢复状态，本身不是损坏。
- 检查点的有界对象结果、计划步骤、已完成依赖及合法代次；成功任务必须具备全部
  计划检查点和一个合法的最终对象结果。
- 事件详情的规范 JSON 对象和时间数值。

自定义 handler 的结果只需满足已有的有界 JSON 对象合同，不要求存在 `steps`、
`dataset_id` 或其他内置服务字段。重试保留的旧代次检查点仍合法，手工 retry 后
attempts 可以为 0。核验只要求时间是有限非负数，不对显式注入的跨代时钟增加单调性
规则，也不要求事件时间按事件 ID 递增。

计划沿用 1 MiB 入库上限，单个检查点和最终结果沿用 256 KiB 及 64 层嵌套合同。
核验先使用 SQL 检查每列 UTF-8 字节数，再取出并解析受限 JSON；不会一次加载整张
任务表或事件表。重试策略及单个事件详情各默认允许 1 MiB，这是**本次核验的资源
预算**，不是新增的历史入库限制；较大的合法历史事件可显式调整：

```sh
python3 -m batchledger --workspace .manual-workspace verify-queue --max-event-bytes 4194304 --max-policy-bytes 1048576
```

两项预算均须为正整数；预算不合法返回 validation_error / 2，持久证据超出预算返回
integrity_error / 5，并指出可调整的预算名称。错误信息不会回显计划、结果或事件详情。
事件不额外套用处理器结果专属的 64 层深度限制，仍受 JSON 解析器本身的能力约束。
完整核验需要遍历队列；资源预算限制单项 JSON，不限制总任务数量或所需时间。

命令不会运行 handler、访问任务源文件、续租、领取、取消或恢复任务，也不变更
数据集、别名、审计或队列记录。它检查的是持久证据的结构与内部一致性，不重演历史
事件、不认证写入者，也不验证自定义结果中的任意引用、业务输出或外部副作用。
索引的有无不属于逻辑证据检查，命令不会为旧队列补建新索引。

备份中的数据及审计可先用 `verify-backup` 核验；需要核对队列逻辑时，将备份显式
恢复到独立工作区后再调用 `verify-queue`。现有备份核验合同保持原范围。

Python 入口为：

```python
from batchledger.pipeline.health import verify_queue

report = verify_queue(
    catalog.database,
    max_policy_bytes=1_048_576,
    max_event_bytes=1_048_576,
)
```
