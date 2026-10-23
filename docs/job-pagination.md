# 任务列表分页

`jobs` 按任务创建时的 `created_at` 升序排列，同一时间戳再按任务 ID 升序排列。
`--limit` 控制每页数量，范围仍为 1..1000，默认 100。响应保留 `jobs` 数组，并新增
`next_after`：确实还有符合筛选的任务时返回本页末尾的任务 ID；末页和空页为 `null`。
调用方应保存响应中的游标，逐页读取：

```sh
python3 -m batchledger --workspace ./work jobs --state pending --limit 50
python3 -m batchledger --workspace ./work jobs --state pending --limit 50 --after <next_after>
```

`--after` 是已经存在的任务 ID，格式为 32 位小写十六进制。空字符串、错误类型或格式
错误返回 `validation_error`（CLI 退出码 2）；格式正确但不存在的 ID 返回 `not_found`
（退出码 3），不会把错误游标当作第一页。游标任务可以处于其他状态：例如第一页返回
的待处理任务后来开始执行，仍可以继续查询后面的待处理任务。筛选状态只约束结果，
不会约束游标锚点。

分页使用 `(created_at, id)` 严格大于锚点的条件，不使用 OFFSET。每页内部最多读取
`limit + 1` 行判断有无下一页；公共 API 和 CLI 的 limit 上限保持 1000，额外一行不会
暴露给调用方。读取列表不会触发恢复、领取任务、更新状态或写入事件。

Python 调用保留原有 tuple 返回值和无游标行为：

```python
jobs = queue.list(state="pending", limit=50, after=previous_job_id)
jobs, next_after = queue.list_page(state="pending", limit=50, after=previous_job_id)
```

`after=None` 从头开始。`list_page` 返回 `(tuple[Job, ...], str | None)`，只在存在后续
匹配行时提供游标。即使本页恰好有 limit 行，也不会无条件声称还有下一页。

各页读取的是查询当时的状态，不是跨页冻结快照。任务在页间改变状态时，后续页面会
依据最新筛选结果；已越过锚点的任务不会再次出现。新任务只有排序位置在游标之后时
才能出现在后续页。若需要重新检查此前任务的状态，请按 ID 查询或从第一页重新扫描。

## 大队列的查询与兼容

所有状态的列表使用 `(created_at, id)` 索引，按状态筛选使用
`(state, created_at, id)` 索引。筛选条件与游标范围直接用于索引查找，避免为每页扫描
和重新排序整个任务表。worker 领取任务继续使用原来的 readiness 索引。

已有第一版队列在下一次创建 `JobQueue`（例如使用 `jobs` 或 worker）时，会在事务中
补齐缺少的两个索引。只增加索引，不重写任务、事件或检查点，不改变 schema version；
旧版程序和已有备份仍兼容。首次为大队列建索引需要时间和磁盘空间，并持有写事务，
建议在低峰时完成。后续打开不重复构建已有索引。`queue-status` 不触发这项安装。

可用标准库运行独立的合成负载基准，所有数据创建在自动清理的临时工作区：

```sh
python3 -S -m tools.benchmark_queue --jobs 100000 --page-size 50 --iterations 10
```

输出包含实际页查询的 SQLite 执行计划和预热后的中位耗时。2026-10-24 本地同环境
对照中，100,001 个任务、从中点读取 50 行：全部状态由 11.388 ms 降至 1.333 ms，
pending 筛选由 12.547 ms 降至 1.335 ms。更新前执行计划含全表扫描和临时排序；
更新后为按索引范围查找。耗时受硬件、缓存和负载影响，测试以实际索引使用、无临时
排序及结果正确性作为回归约束，不把单次耗时当作通用性能承诺。
