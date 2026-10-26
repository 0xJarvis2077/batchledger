# 试跑转换计划

调试转换时，可以完整计算结果并查看少量输出，不保存新的数据快照：

```sh
python3 -m batchledger --workspace .manual-workspace transform-check raw examples/normalize-plan.json
python3 -m batchledger --workspace .manual-workspace transform-check raw examples/normalize-plan.json --sample-limit 0
```

`transform-check REF PLAN [--sample-limit N]` 与正式 `transform` 共用源校验和转换
步骤。它固定 REF 指向的数据集 ID，验证源快照头部、记录摘要和身份，再完整执行计划。
排序、去重、分组和 lookup 同样可用；样本条数不限制参与计算的输入或输出。
lookup 只使用计划内嵌的参考记录，其内容包含在 `plan_digest` 中，不读取外部引用；
重复参考键仍在执行前拒绝。试跑返回前还会核对实际输入的完整摘要及行数。

成功时 stdout 输出一个 JSON 对象，退出码为 0，包含：

| 字段 | 含义 |
| --- | --- |
| `version`、`complete` | 报告版本 1；完整执行成功后 `complete` 为 true |
| `source_id`、`plan_digest` | 固定输入快照与规范化计划的身份 |
| `input_count`、`input_digest` | 全部输入行数与内容摘要 |
| `output_count`、`output_digest`、`output_bytes` | 全部输出行数、内容摘要和规范 UTF-8 JSON 记录字节数 |
| `stages` | 各操作的序号、名称、操作摘要及完整输入/输出统计，与正式血缘记录相同 |
| `sample` | 输出前缀，每项为 `{"output_row": 1, "record": {...}}`；位置从 1 开始 |
| `sample_limit` | 请求的最大样本数，默认 5，允许 0–100 的整数 |
| `sample_bytes`、`sample_byte_limit` | 实际样本数组的规范 UTF-8 JSON 字节数；固定上限为 1 MiB |
| `sample_omitted` | 未展示的输出行数，等于 `output_count - len(sample)` |

样本字节数包括整个数组的方括号、逗号、行号和 record 包装；空数组占 2 字节。
达到条数限制或下一整行放不进字节预算时，样本立即停止，不截断单元格，也不跳过
大行去展示后面的行。因此完整执行成功时也可能没有样本，但所有摘要和计数仍完整。
`sample_limit=0` 不输出记录，仍检查全部行；样本以外出现错误也会使整个命令失败。
报告没有逐行来源映射，完整来源证据由正式 `transform` 保存。

计划仍按实际读取量限制为 8 MiB；计划中的 `max_rows`、`max_bytes` 继续约束输入和
中间结果。执行使用现有物化引擎，样本限制只约束报告展示，不降低排序或分组的计算
内存需求。输入/计划/资源错误返回 2，未知引用返回 3，损坏快照返回 5，文件 I/O
或编码错误返回 7；失败时 stdout 不输出部分报告，错误写入 stderr。

试跑不会写入计划、来源证据、输出快照、别名或审计事件。确认结果后，使用返回的完整
`source_id` 和同一份计划执行 `transform SOURCE_ID NAME PLAN`，再用
`replay-transform REF` 复算正式产物。试跑不会锁住之后的别名或计划文件，重新修改
计划需要重新检查。Python 入口为
`batchledger.services.transform.preview_transform(catalog, reference, plan, sample_limit=5)`。
