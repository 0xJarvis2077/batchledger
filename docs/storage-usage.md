# 只读逻辑容量报告

在已有工作区运行：

```sh
python3 -m batchledger --workspace .manual-workspace storage-usage --limit 100
python3 -m batchledger --workspace .manual-workspace storage-usage --after DATASET_ID --limit 100
```

`storage-usage` 返回 `scope: logical_dataset_payload`，用于比较数据集逻辑载荷规模。
`totals` 始终覆盖工作区内全部数据集，不受 `--after` 和 `--limit` 影响；`datasets`
只包含当前页，按完整数据集 ID 升序排列。每页最多 1,000 条，默认 100 条。
只有确实存在下一条时 `has_more` 为 true，`next_after` 为本页末尾 ID；末页和空页
返回 false / null。游标是不包含在本页的 ID 边界，不要求该 ID 真实存在。

总量和条目使用相同计费方式：

- `records`：实际存储的记录数，不依赖数据集头部声明的行数。
- `record_bytes`：每条已存 JSON 的 UTF-8 字节数加一个 LF，再求和；与规范 JSONL
  的逻辑字节计费一致，中文和其他多字节字符按字节计算。
- `metadata_bytes`：已存数据集元数据 JSON 的 UTF-8 字节数，不另加换行。
- `totals.datasets`：全部数据集数量；分页条目还包含数据集 `id` 和 `name`。

空数据集也出现在报告中，记录数和记录字节数为 0；其元数据仍占逻辑字节。
相同记录出现在不同快照中时按各自存储的记录分别计费。即使空元数据对象 `{}` 也计入
其两个 UTF-8 字节。报告不会返回原始记录或元数据内容。

一次调用的总量、页面和继续游标来自同一个 SQLite 只读事务。不同调用会看到各自
开始读取时的状态；翻页期间新建的数据集可能出现在后续调用，分页不保留跨调用快照。
统计需要扫描全部记录的字节长度，页大小只限制返回条目数量，不限制全局统计开销。

这是逻辑载荷报告，**不是 SQLite 实际占盘、备份大小或可回收容量**。它不计数据集
头部的其他字段、别名、审计、队列、索引、数据库页、WAL 或空闲页；不检查引用关系、
不判定哪些数据可删除，也不提供删除操作。报告不会验证哈希或数据内容的正确性；
需要完整性检查时使用 `verify`。命令不修改记录、数据集、别名或审计。

Python 入口为 `Catalog.usage(after="", limit=100)`，底层函数为
`batchledger.storage.usage.storage_usage(database, after="", limit=100)`。
