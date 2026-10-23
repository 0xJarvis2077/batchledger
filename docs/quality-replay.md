# 复算质量决定

保存 `quality` 返回的 `receipt_id`，之后可以独立复核这次质量判断：

```sh
python3 -m batchledger --workspace .manual-workspace replay-quality RECEIPT_ID
```

参数接受质量回执的完整 ID 或指向回执的别名。通过分区、报告或原始数据的 ID 都不能
替代回执，因为回执是在所有分区和报告写完后发布的完成标记。Python 入口是
`batchledger.services.quality_replay.replay_quality(catalog, receipt_reference)`。

复算会检查回执、原始输入、质量规范、通过分区、隔离分区及报告的内容哈希，核对它们
的来源和规范引用，再从原始输入重新运行已保存的规范。逐行比较两个分区的值、类型
与顺序，比较完整报告（含计数、问题样本、字段统计）和最终回执。内容哈希一致但质量
判断不一致的分区或报告也会被拒绝。

成功输出 `replayed: true`、`receipt_id`、`source_id`、`passed` 和 `counts`，退出码
为 0。**原质量门禁失败也可以成功复算**，此时 `passed: false`；它说明当时失败的
判断可重现，不表示数据已通过门禁。证据缺失、损坏、引用不一致或复算不同返回
`integrity_error` / 5；非回执引用返回 `validation_error` / 2；入口不存在返回 3。

该命令不写入数据集、别名、审计或任务。比较按流读取，不额外物化通过和隔离分区；
唯一性索引、问题样本和统计仍受保存规范的预算限制。所有关联快照都必须保留；不需要
最初的 CSV/JSONL 文件，因为使用的是已导入的不可变数据。哈希与复算用于内部完整性
和可重现性检查，不证明作者身份。正在被外部程序直接修改的数据库不在支持范围内。
