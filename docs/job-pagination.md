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
