# 检查别名与 CAS 修订号

别名把人类可读名称指向不可变数据集。`show latest` 返回目标数据集；
`alias-show latest` 返回别名自己的名称、目标、修订号与更新时间，便于下一次
使用 `alias --expected-revision` 做比较交换。

```sh
python3 -m batchledger --workspace .demo-output/workspace alias latest totals
python3 -m batchledger --workspace .demo-output/workspace alias-show latest
python3 -m batchledger --workspace .demo-output/workspace aliases --limit 100
```

`alias-show` 输出结构如下，`dataset_id` 为完整的 64 位内容身份，时间为 UTC：

```json
{"name":"latest","dataset_id":"<64 lowercase hexadecimal characters>","revision":1,"updated_at":"<UTC timestamp>"}
```

读取当前修订号后，更新目标时传入这个整数。若另一个写入者已更新同一个别名，
原修订号会失败并返回退出码 4，调用方应重新检查当前目标与修订号再决定如何处理。
检查命令不会创建别名、递增修订号或追加审计事件。缺失别名返回退出码 3。

## 有界分页

`aliases` 返回 `aliases` 数组和 `next_after`。数组中每项与 `alias-show` 输出相同，
不同别名即使指向同一个数据集也分别显示。结果按名称以 SQLite 二进制顺序升序排列，
所以大写字母在小写字母之前。`--limit` 默认 100，取值范围 1–1000；
`--after` 是排他的名称游标，默认空字符串表示第一页。非空游标遵循别名的名称规则：
以英文字母起始，仅使用字母、数字、下划线、点或连字符，总长最多 128 字符。
游标不必仍是一个存在的别名。

```sh
python3 -m batchledger --workspace .demo-output/workspace aliases --after latest --limit 100
```

只有在本次读取确实还存在下一条别名时，`next_after` 才是本页最后一个名称；
否则为 JSON `null`，即使末页刚好填满 `--limit`。空结果同样返回 `null`。
重复请求不会写入目录。跨请求不固定数据库快照：并发更新能显示新的修订号，
游标之前的新名称不会出现在后续页，游标之后的新名称可能出现在后续页。

Python 调用方可使用 `catalog.aliases.list_page(after="", limit=100)`，返回
`(list[Alias], next_after)`；原先的 `catalog.aliases.list()` 仍返回全部别名，
保持现有调用兼容。非整数或越界页大小、非法名称游标会抛出 `ValidationError`，
CLI 返回结构化错误及退出码 2。
