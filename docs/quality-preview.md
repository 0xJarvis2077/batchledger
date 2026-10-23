# 试跑质量规范

调试规则时可以先检查已有快照，不生成新的数据产物：

```sh
python3 -m batchledger --workspace .manual-workspace quality-check typed examples/quality-spec.json
```

`quality-check REF SPEC` 校验源快照并流式执行完整规范，返回固定的 `source_id` 和
完整报告，包括 `passed`、`counts`、规则计数、问题样本、统计及规范/输入摘要。
它与正式 `quality` 使用同一质量引擎和资源预算，正常通过返回 0；完整评估后门禁失败
返回 8，并仍在 stdout 输出报告。规范损坏或超过硬资源限制返回 2，stdout 没有部分
报告。源快照损坏返回 5。

命令不写入通过分区、隔离分区、规范、报告、回执、别名或审计。它只保留有界的问题样本
和字段统计，不物化全部通过/隔离行；唯一性规则使用有界临时 SQLite 索引。修改规范后
可以重复执行，确认后再运行 `quality REF NAME SPEC` 保存正式证据。

试跑与正式发布之间不锁定别名或规范文件。需要针对同一版本发布时，使用试跑返回的
完整 `source_id`，并保留试跑时使用的规范文件；需要自动提交保护时可使用
[流水线预检摘要](pipeline-preflight.md)。允许错误预算不会改变坏行被隔离的决定。

两个质量命令都按实际读取量限制规范文件为 1 MiB，不依赖读取前的文件大小。
Python 入口为 `batchledger.services.quality.preview_quality(catalog, reference, spec)`，
返回同样的报告；Python 调用以 `passed` 判断门禁，不通过时不会抛出异常。
