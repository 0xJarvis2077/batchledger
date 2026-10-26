# 只恢复过期租约，不执行任务

```sh
python3 -m batchledger --workspace .batchledger recover-jobs --limit 100
python3 -m batchledger --workspace .batchledger jobs --state pending
python3 -m batchledger --workspace .batchledger jobs --state dead
```

`recover-jobs` 让操作员在启动 worker 前处理崩溃遗留的租约，不领取任务、不调用处理器，
不会因为恢复本身开始读取源文件或生成数据。每次最多处理 `--limit` 个已到期的 running
租约，默认 100，合法范围 1..1000；使用当前时钟，不提供人为提前过期的参数。

返回 `{"recovered": N}`，其中 N 是本次已处理的过期租约数：还有重试预算的回到 pending，
耗尽预算的转为 dead。因此 N 不等于重新入队的数量。未到期租约和终态任务保持原样，
已经完成的检查点保留；旧 worker 失去写检查点和发布结果的资格。

本命令复用 worker 领取时的事务恢复机制，按队列的退避策略设置后续可领取时间，
不绕过尝试次数或取消规则。可重复调用以处理较大的积压；没有过期租约时返回 0。
恢复后按任务状态和事件决定是否运行 worker 或明确重试 dead 任务。

## 执行前预演

```sh
python3 -m batchledger --workspace .batchledger recover-jobs --dry-run --limit 100
```

`--dry-run` 用一次观察时刻和同一个只读数据库快照，预览本批将处理的过期租约。
它不安装队列表、不改变任务或检查点、不写事件，也不读取任务源文件或调用处理器。
尚未使用队列的已初始化工作区返回空列表。`--limit` 仍为 1..1000，默认 100。

返回 `observed_at`（Unix 秒）、`jobs` 和 `has_more`。候选条件与实际恢复一致：
仍在 running 且 `lease_until <= observed_at`，按 `lease_until,id` 升序取本批。
每条候选包含 `id`、`generation`、`attempts`、`max_attempts`、`lease_until`、
`next_state` 和 `available_at`，不包含租约令牌、任务计划或源路径。
`has_more` 只表示在这个快照中本批之后还有过期候选，不是下一页游标。

`next_state` 为 pending 或 dead，依据实际恢复共用的重试策略计算。
pending 的 `available_at` 是观察时刻加相应退避时间；耗尽预算的 dead 任务则为
观察时刻。预演保留尝试次数、代次和完成检查点，不替任务增加一次尝试。

Python 入口为 `pipeline.inspection.preview_recovery(database, now=..., limit=...)`。
传入时刻必须为有限非负数；省略时只读取一次当前时钟，CLI 不提供模拟时间选项。
预演是观察结果，未预留任务。另一个 worker 可能先恢复并领取任务，操作员也可能
取消任务；之后的实际恢复会按当时的状态重新检查。需要执行时去掉 `--dry-run`，
原有返回 `{"recovered": N}` 的合同保持不变。
