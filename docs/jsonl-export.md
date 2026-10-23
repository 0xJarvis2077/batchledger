# 完整 JSONL 导出

需要把全部记录交给下游程序时，可以直接导出一个文件：

```sh
python3 -m batchledger --workspace .manual-workspace export-jsonl totals .manual-totals.jsonl
```

`export-jsonl REF DESTINATION` 导出完整快照，不受 `rows --limit` 分页影响。输出为
UTF-8 规范 JSON，每条记录一行并以 LF 结束，保留原始行序、JSON 类型、Unicode、
嵌套值与公式样式字符串。它与 `export` 交付包中的 `records.jsonl` 字节完全一致。
空快照产生零字节文件。可直接用 `ingest NAME FILE --format jsonl` 再导入。

stdout 输出文件元数据：`path`、`format: jsonl`、固定的 `dataset_id`、`rows`、`bytes`
及 `sha256`。成功时该摘要等于源数据集的 `content_hash`。别名在开始时解析一次，
导出过程中切换别名不会切换输入。导出不写入目录、别名或审计。

默认最多 100 万行、单条记录 1 MiB、总文件 512 MiB，可通过 `--max-rows`、
`--max-record-bytes`、`--max-bytes` 显式调整。单条限制不含结尾 LF，总字节数包含 LF。
限制必须是正整数；超限会报错，不截断成功结果。Python API 为
`export_jsonl(catalog, reference, destination, JsonlLimits(...))`，两者从
`batchledger.delivery` 导入。

源数据先完成目录完整性校验，实际写出的记录流也重新比较行数与内容摘要。文件先写入
目标目录中的私有临时文件，刷新后以不覆盖方式原子发布。目标已存在、包括悬空符号
链接时返回冲突；失败或中断会清理临时文件。需要足够空间容纳完整输出文件。

JSONL 是纯记录交换格式，不携带 manifest、来源与父子关系，也不转义电子表格公式。
需要交付证据或 CSV 展示时使用原有 `export --csv` 创建完整交付包。
