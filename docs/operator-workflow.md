# 从预检到备份的离线演练

在仓库根目录执行一次即可得到真实任务、质量证据、交付文件和经过核验的备份：

```sh
python3 -S -m tools.demo --output .operator-demo
```

目标目录必须不存在。样例输入全部是合成订单，无需网络或第三方包。演练按以下顺序
运行公开服务，不用伪造任务结果或预先生成的交付文件：

1. 预检计划，保存固定的源摘要和计划摘要；提交前再次准备计划并要求摘要匹配。
2. 通过真实队列执行导入、转换、质量隔离和汇总；再次提交相同 key 验证任务复用。
3. 对完整的规范化输入试跑零错误门禁，观察 1 行错误导致失败，但试跑不写质量产物。
4. 对通过分区发布严格质量决定，从两份回执复算规范、通过/隔离分区及完整报告。
5. 复算转换，核对版本差异，导出完整 JSONL 和 CSV/JSONL 交付包，并用交付摘要校验。
6. 生成工作区备份，以备份摘要约束临时恢复，重算数据哈希和审计链；记录队列概览。

## 可检查的产物

| 文件或目录 | 内容 |
| --- | --- |
| `workspace/` | 不可变快照、显式别名、真实任务及检查点 |
| `pipeline-preview.json` | 规范化计划、源身份、执行顺序和计划摘要 |
| `quality-preview.json` | 全部规范化输入在零错误门禁下的失败报告；没有发布额外分区 |
| `strict-spec.json` | 可继续试跑的零错误质量规范 |
| `totals.jsonl` | 通过公开 `export_jsonl` 导出的两行汇总，金额合计 7000 分 |
| `delivery.zip` | 含 CSV 展示、原始 JSONL、manifest 和 provenance 的交付包 |
| `backup.sqlite3` | 已经通过临时恢复核验的独立 SQLite 备份 |
| `result.json` | 上述操作的 ID、摘要、计数、质量复算、队列状态和备份核验结果 |

质量样例允许一个行错误，因此 `quality_passed` 为 true，但坏行仍在隔离分区。
`quality_preview.passed` 为 false，表示同一完整输入不满足零错误预算；
`strict_passed` 为 true，表示移除坏行后的通过分区满足零错误预算。这些值并不矛盾。

## 手动复核

```sh
bl() { python3 -S -m batchledger --workspace .operator-demo/workspace "$@"; }
bl queue-status
bl alias-show totals
bl replay-quality quality-receipt
bl replay-quality strict-receipt
bl replay-transform totals
bl verify
python3 -S -m batchledger verify-backup .operator-demo/backup.sqlite3
```

`result.json` 中的 `backup.sha256` 和 `delivery.sha256` 可分别传给 `verify-backup` 和
`verify-bundle` 的 `--sha256` 选项。演练内部已经这样核对；独立接收方应从可信记录
获取预期值。若要重复整个演练，请选择新的输出目录，旧产物不会被覆盖。
