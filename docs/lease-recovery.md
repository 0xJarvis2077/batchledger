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
