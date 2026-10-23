# 队列运行概览

```sh
python3 -m batchledger --workspace .pipeline-workspace queue-status
```

命令从一个一致的只读数据库快照统计所有任务，不受 `jobs --limit` 限制。
返回 `observed_at`（Unix 秒）、`total`、五种任务状态的 `states` 计数，以及：

- `pending.ready`：`available_at <= observed_at`，现在已满足领取时间条件。
- `pending.delayed`：尚未到领取时间的任务，包括自动重试退避。
- `pending.oldest_ready_at`：可领取任务中最早的 `available_at`；没有时为 null。
- `pending.next_available_at`：未来最早的领取时间；没有延迟任务时为 null。
- `running.active`：租约尚未到期的任务数。
- `running.expired`：租约已经到期但尚未恢复的任务数，仍计入 `states.running`。
- `running.next_lease_expiry`：尚未过期租约中最早的到期时间；没有时为 null。

看到 expired 可先用 `recover-jobs` 恢复，再检查待执行任务；看到 delayed 可等到
next_available_at 后再次调用 worker。概览不包含计划、源路径、结果或租约凭证，
不会领取、续租、恢复任务或产生事件。尚未使用队列的已初始化工作区返回零计数，
也不会安装队列表。`ready` 只表示时间条件满足，不保证输入仍存在或处理一定成功。

Python 入口为 `JobQueue.status(now=...)`，使用队列注入的时钟。未初始化队列的
工作区可调用 `pipeline.inspection.queue_status(database, now=...)`。传入时刻必须
是有限非负数；CLI 使用当前时钟，不提供模拟时间选项。查询会扫描任务元数据，返回
固定大小的汇总，不加载各任务的计划和结果。并发更新会在下次查询体现。
