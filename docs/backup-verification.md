# 独立核验备份

先创建独立备份，保存返回的 `sha256`，再检查它是否能恢复并通过完整性核验：

```sh
python3 -m batchledger --workspace .manual-workspace backup .manual-backup.sqlite3
python3 -m batchledger verify-backup .manual-backup.sqlite3
python3 -m batchledger verify-backup .manual-backup.sqlite3 --sha256 RECORDED_SHA256
```

`verify-backup` 不需要已有工作区，也不使用全局 `--workspace` 指定的位置。
它先检查备份结构、独立 DELETE journal 模式、SQLite 页和外键，再以准入时的摘要
为约束恢复到私有临时工作区。在副本中重算每条记录、每个数据集的哈希、数据集身份
和完整审计链，成功或失败后都清理临时恢复目录。原备份与当前工作区不被修改。

返回 `verified: true`、`schema_version`、`datasets`、`records`、审计的 `events/head`，
以及实际被核验备份的 `sha256` 和 `bytes`。给出独立保存的 `--sha256` 可固定预期备份
版本；摘要不一致或数据/审计损坏返回 `integrity_error` / 5，摘要格式不合法返回 2。
格式需为 64 位小写十六进制。省略摘要仍会验证内部一致性。

核验覆盖与目录 `verify` 相同的数据和审计证据，还实际执行一次恢复流程。它不会运行
质量或转换复算，也不会领取或恢复备份中的任务。队列表接受 SQLite 页和外键检查，
但任务处理器、重试语义以及外部源文件是否仍在，需要恢复后的业务演练另行确认。

另有独立的 [verify-queue](queue-integrity.md) 可在显式恢复的工作区检查队列计划、
请求摘要、检查点与最终结果的持久合同；它不执行任务，也不改变本命令的默认核验
范围。业务处理器及外部副作用仍需另行演练。

需要与备份规模相当的临时磁盘空间以及读取、恢复和全量哈希校验的时间。核验期间
不要改写备份；准入后替换成另一份合法备份也会因摘要不同被拒绝。恢复使用默认工作区
配置；正式恢复仍应检查自定义配置和原始任务源文件。完整性核验不提供作者认证。

Python 入口为 `batchledger.services.backup.verify_backup(path, expected_sha256=hash)`。
