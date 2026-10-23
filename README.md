# BatchLedger

把本地批次文件变成可追溯、可复算、可独立校验的数据交付物。BatchLedger 提供
CSV / JSONL / JSON / ZIP 导入、不可变数据目录、质量隔离、声明式转换、可恢复任务
和确定性交付包，适合单机离线处理需要保留处理证据的小型至中型批次。

运行和构建只需要 **Python 3.11+（含 SQLite）**。运行时仅使用标准库，不需要
安装依赖、数据库服务、网络或凭证。请先进入仓库根目录执行下列命令。

## 五分钟体验

```sh
python3 -m batchledger --version
python3 -m tools.demo --output .demo-output
python3 -m batchledger --workspace .demo-output/workspace rows totals
python3 -m batchledger --workspace .demo-output/workspace quality-report quality-report
python3 -m batchledger --workspace .demo-output/workspace verify
```

样例全部为合成订单：5 行 CSV 的编号 `001` 和数字字符串原样保留；显式转换后，
质量规则隔离 1 行负数量，通过的 4 行再次经过零错误门禁，汇总成 NORTH 4000 分、
SOUTH 3000 分。四个数据步骤通过真实队列执行，保存检查点并验证相同请求复用任务。
工具生成 `result.json`、`strict-spec.json`、`totals.jsonl` 和带 CSV 的 `delivery.zip`，
验证转换可复算、交付包完整且版本差异只移除了坏行。输出目录必须不存在；再次体验
请换一个目录。还可以手动再导出一份：

```sh
python3 -m batchledger --workspace .demo-output/workspace export totals .demo-output/delivery-copy.zip --csv > .demo-output/export.json
DELIVERY_SHA=$(python3 -c 'import json; print(json.load(open(".demo-output/export.json", encoding="utf-8"))["sha256"])')
python3 -m batchledger verify-bundle .demo-output/delivery-copy.zip --sha256 "$DELIVERY_SHA"
```

交付包带有原始 JSONL、可选 CSV、manifest 和 provenance，可在没有原工作区的
机器上校验。CSV 默认转义可能触发电子表格公式的字符串，JSONL 保持原值。
`verify-bundle --sha256` 可与交付时另行保存的摘要核对，发现被替换的完整归档；
不提供此参数时仍执行包内一致性校验。

## 离线构建与验证

```sh
python3 -m unittest discover -s tests -v
python3 tools/build.py
python3 -S dist/batchledger.pyz --version
python3 -S dist/batchledger.pyz --workspace .demo-output/workspace rows totals
```

`dist/batchledger.pyz` 只打包应用源码，复制到另一台有 Python 3.11+ 和 SQLite 的
机器即可运行；示例和测试留在仓库内。`-S` 禁用 site packages，证明启动不依赖
第三方包。开发用 Ruff、mypy 和 coverage 是可选检查工具，不参与运行或构建。

## 项目地图

| 入口 | 责任 |
| --- | --- |
| `batchledger/commands`、`services` | JSON CLI 与跨模块业务编排 |
| `batchledger/storage` | SQLite 事务、不可变快照、CAS 别名、审计、备份 |
| `batchledger/ingest` | 有界解析、ZIP 检查、源字节身份、统计与模式建议 |
| `batchledger/quality` | 严格规则、跨行去重、通过/隔离分区和完整报告 |
| `batchledger/transform` | 显式类型转换、表达式、排序/聚合/关联、行血缘与复算 |
| `batchledger/pipeline` | 持久任务、租约隔离、重试、检查点和取消 |
| `batchledger/delivery` | 确定性导出、独立校验和按业务键比较版本 |
| `examples`、`tools/demo.py`、`tests` | 合成输入、可运行服务示例与行为测试 |

[使用指南](docs/usage.md) 包含完整命令表和流水线示例；[运维指南](docs/operations.md)
说明资源、退出码、备份和故障恢复；[架构说明](docs/architecture.md) 介绍模块边界；
[后续计划](docs/roadmap.md) 记录尚未实施的工作及原因。各阶段的设计依据位于
`docs/design-*.md`；[阶段证据](docs/milestones.md) 提供实现范围和历史验收入口。
[实测验收记录](docs/verification.md) 包含精确 SHA、六阶段统计和已通过的 CI；
提交历史记录本次实际实现过程，样例不包含生产或个人数据。

提交前可用 [pipeline-check](docs/pipeline-preflight.md) 预览固定输入和执行顺序，
提交时传入 `--expected-plan-hash` 可拒绝预检后发生变化的计划或输入；
导入时用 [ingest --sha256](docs/pinned-intake.md) 指定预期源文件版本。
运维时可[分页查询任务](docs/job-pagination.md)、[查询别名修订号](docs/alias-inspection.md)，
或[只恢复过期租约](docs/lease-recovery.md)再决定是否启动 worker。
用 [queue-status](docs/queue-status.md) 可一次查看全部积压、重试等待和过期租约数量。
交付前可用 [replay-quality](docs/quality-replay.md) 从回执复算质量决定，核对通过分区、
隔离分区和完整报告；转换产物可用 `replay-transform` 复算。
调整规则时先用 [quality-check](docs/quality-preview.md) 流式试跑，确认后再发布质量产物。
备份后可用 [verify-backup](docs/backup-verification.md) 在临时目录演练恢复并核验数据与审计链。
需要向下游程序传递纯记录时，可用 [export-jsonl](docs/jsonl-export.md) 原子导出完整快照。

## 使用边界

工作区面向单机本地文件系统；SQLite 文件与交付包是明文。哈希校验提供内部完整性
证据，不证明作者身份。流水线可能重复计算，持久检查点和内容身份用于恢复；长步骤
必须在租约内完成。排序、聚合和物化分区有显式容量上限，超限报错，不静默截断。
源文件在任务真正执行前必须保留。详细限制与容量选择见运维指南。
