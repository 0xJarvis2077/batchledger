# 固定来源的完整画像和模式建议

`profile` 和 `infer-schema` 会先固定别名对应的快照 ID，验证该快照的头部、行序和
摘要，再完整读取记录。返回值新增 `source_id`、`source_content_hash`、`complete`
和实际生效的 `limits`，保留原有 `rows/columns` 或 `rows_observed/fields`。
它们不发布数据集、别名或审计事件，也不会保存原始字符串样例。

```sh
python3 -m batchledger --workspace .demo-output/workspace profile totals --max-rows 100000 --max-columns 100 --max-distinct-per-column 200
python3 -m batchledger --workspace .demo-output/workspace infer-schema totals --max-rows 100000 --max-columns 100
```

两个命令都支持以下正整数预算，默认值保持兼容：

| 参数 | 默认值 | 超限行为 |
| --- | --- | --- |
| `--max-rows` | 1000000 | 返回退出码 2，不返回部分报告 |
| `--max-columns` | 1000 | 限制单行及全批次字段集合，超限返回 2 |
| `--max-distinct-per-column` | 1000 | 继续完整读取；distinct 饱和后返回 null 和准确下界 |

distinct 预算只限制保留的身份集合，不抽样或截断数据。完整源快照核验会读取源记录，
统计预算限制后续画像计算。空快照会返回空字段列表和零行。损坏的快照返回退出码 5，
即使其记录仍能解析，也不会给出成功的统计报告。

模式建议只反映这份固定输入：字符串 `"001"` 仍是 string，观测到的 required 不会
自动成为后续数据的强制规则。缺失字段和显式 null 分开统计，晚出现的字段也计算
此前记录的缺失数量。Python API 位于 `batchledger.services.profile`，使用已有的
`ProfileOptions` 控制预算。
