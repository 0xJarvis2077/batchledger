# 运维与故障恢复

## 运行环境与所有权

支持 Python 3.11+（需要标准库 sqlite3）、本地文件系统与本地 SQLite。运行和离线
zipapp 构建不安装依赖。工作区通过 `init` 显式创建；每个进程/线程使用自己的数据库
连接，不跨线程共享 Catalog。CLI 会在操作结束时关闭连接，迭代 API 提前停止时应由
调用方显式关闭或使用上下文管理器。

数据库、临时索引和交付包均为明文。工作区需要足够磁盘空间容纳数据、审计、队列、
WAL 和中间结果；摘要不能代替访问控制、加密和签名。目标文件系统需要支持同目录
硬链接，才能提供备份和交付文件的原子且不覆盖的发布语义。请勿把活跃工作区放在
网络共享文件系统上，也不要手工修改 catalog.sqlite3 或删除 WAL 文件。

工作区恢复还要求目标文件系统支持原子、不覆盖的目录重命名：macOS 使用
`renamex_np`，Linux 使用 `renameat2`，Windows 使用不覆盖目标的 `rename`。
不支持该操作的系统或文件系统会拒绝恢复，不会退回可能覆盖现有目录的普通重命名。

## 退出码与操作判断

| 退出码 | 类别 | 应如何处理 |
| --- | --- | --- |
| 0 | 成功 | 读取 stdout JSON；独立校验仍应检查 verified / passed 等相关字段 |
| 2 | validation_error 或参数错误 | 修正规范、数据类型、资源预算或命令参数后重新执行 |
| 3 | not_found | 检查工作区初始化、源路径、别名或数据集 ID |
| 4 | conflict | 检查目标是否存在、CAS revision、幂等 key 是否复用不同请求 |
| 5 | integrity_error | 停止依赖该证据的交付，保留原文件并检查备份与摘要 |
| 6 | lease_error | 旧 worker 已失去发布资格；检查任务状态，不继续使用旧租约 |
| 7 | io_error | 检查文件权限、编码、路径和存储设备状态 |
| 8 | quality 门禁失败 | 这是完整质量决定；读取报告和隔离分区，再决定修正输入或规范 |
| 130 | interrupted | 操作被中断；检查持久状态，队列任务可在租约到期后恢复 |

解析参数失败时 argparse 可能输出普通帮助文本；业务异常输出 JSON。quality 的
`max_errors` 是行错误观察预算，null/省略等同于 0；**默认就是零错误门禁**。
错误预算允许通过并不让隔离行重新进入通过分区。worker 命令的退出码 0 表示本次
领取/执行调用正常返回，不保证其中每个任务都 succeeded；必须检查返回 jobs 的 state。流水线中的质量步骤若门禁失败，
会阻止后续步骤并保留已保存的质量证据。

## 备份、恢复和核对

先按 README 生成 `.demo-output`。以下目标必须尚不存在：

```sh
python3 -m batchledger --workspace .demo-output/workspace backup .demo-output/catalog-backup.sqlite3
SNAPSHOT_SHA=$(python3 -c 'import hashlib,pathlib; print(hashlib.sha256(pathlib.Path(".demo-output/catalog-backup.sqlite3").read_bytes()).hexdigest())')
python3 -m batchledger verify-backup .demo-output/catalog-backup.sqlite3 --sha256 "$SNAPSHOT_SHA"
python3 -m batchledger --workspace .demo-restored restore .demo-output/catalog-backup.sqlite3 --sha256 "$SNAPSHOT_SHA"
python3 -m batchledger --workspace .demo-restored verify
python3 -m batchledger --workspace .demo-restored rows totals
```

备份使用 SQLite online backup API，包含已提交 WAL 页和队列表，并转换为独立
DELETE journal 文件。不要复制活跃数据库的单个主文件当作备份。恢复会拒绝非空
WAL 侧车、非独立 journal 模式、结构错误、缺失引用或摘要不符；只恢复到新目录，
不会覆盖现有工作区。恢复配置使用默认值；有自定义 workspace.json 设置时，应按
实际环境重新审核配置。恢复后运行 `verify` 重算目录数据和审计链，再恢复业务操作。

日常可用 [verify-backup](backup-verification.md) 先在自动清理的临时工作区演练，核验
数据与审计是否可恢复。它不使用当前工作区，也不领取备份中的任务；原文件保持不变。

需要检查任务证据时，可在活跃工作区或显式恢复的独立工作区运行
[verify-queue](queue-integrity.md)。它核验计划、策略与请求摘要、检查点及最终结果的
持久合同，不安装队列、不恢复到期任务，也不验证自定义结果指向的外部业务产物。
临时锁冲突返回 4，损坏证据返回 5；事件和策略的核验预算可显式调整。

任务队列若包含尚未到期的 running 租约，恢复的 worker 仍需要等待租约到期，避免
两个仍可能存活的 worker 同时发布。恢复演练应使用独立目录和受控 worker；不要让
原工作区和恢复副本同时代表同一生产任务。

## 任务恢复与取消

先用 [queue-status](queue-status.md) 查看全部任务的状态计数、可执行/退避等待数量、
过期租约和下一次可执行时间。查看不会触发恢复；过期租约在恢复前仍属于 running。

任务状态为 pending、running、succeeded、dead、cancelled。任务 key 绑定规范计划
和重试策略；相同请求返回同一任务。每次领取增加 attempt 和 generation，检查点、
心跳和最终结果写入均校验当前租约。到达截止时间即视为过期，旧 worker 不能延迟
发布完成结果。

worker 在步骤之间心跳，单个同步步骤必须在 lease-seconds 内完成。租约应覆盖最慢
步骤加上合理余量，不能用扩大重试次数替代容量评估。过期领取触发有限恢复扫描；
失败任务按有限次数和退避策略重新待领，耗尽后进入 dead。操作员检查事件和错误后，
才使用 `retry ID` 明确重试 dead 任务；成功检查点会保留。cancelled / succeeded
任务不能隐式重启，重新执行需新请求 key。

可先运行 `recover-jobs --dry-run --limit 100` 只读预演本批候选、pending/dead 去向和
退避时间；这只是观察，不预留任务，其他 worker 的后续动作仍会改变实际恢复结果。
确认后去掉 `--dry-run` 单独处理到期租约，而不启动处理器或读取任务源文件。
返回的 recovered 是已处理租约数，包含回到 pending 和耗尽预算转为 dead 的任务；
检查点保留，旧 worker 仍被租约校验拒绝。活租约不受影响，更多说明见
[租约恢复](lease-recovery.md)。查看较大积压时使用 [jobs 游标分页](job-pagination.md)，
在 CAS 更新别名前先用 [alias-show](alias-inspection.md) 读取当前修订号。

取消会立即撤销发布资格；正在执行的 Python handler 可能继续计算到返回。尚未保存
检查点的步骤在崩溃后可能重复执行；服务创建的不可变快照通过内容身份复用。直接
调用外部系统的自定义 handler 必须自行设计幂等机制。应用不宣称任意副作用恰好一次。

自定义 handler 应只返回小型 artifact ID 和计数，不内嵌完整数据。每个 checkpoint
及聚合后的最终 result 都有 256 KiB 上限；最终结果超限会进入 dead，重复 retry
无法减少结果大小，需要修改计划或 handler 配置并用新 key 提交。

## 容量与失败边界

可先用 `storage-usage --limit 100` 观察全部数据集的记录和元数据逻辑字节总量，
并按 ID 游标查看明细。它只读且不返回原始记录；不估算 SQLite/WAL 实际占盘或
可回收容量，也不判定数据能否删除。计费、全局扫描成本和分页一致性见
[逻辑容量报告](storage-usage.md)。

| 层 | 默认主要预算 | 内存 / 磁盘行为 |
| --- | --- | --- |
| ingest | 源文件 64 MiB；JSON 数组 16 MiB；100 万行；物理行/单字段 1,048,576 字符 | CSV/JSONL 按记录流式处理；JSON 数组有界物化；实际读取量也检查 |
| ZIP intake | 100 个成员；metadata 2 MiB；展开总量 256 MiB；压缩比 100 | 不提取路径；选定成员也不跳过其余目录条目的安全检查 |
| quality | 10 万行；每条 1 MiB；10 万 distinct rule/key；1000 issues；256 字段统计 | unique 用临时 SQLite；物化 API 保存两分区；流式 API 保留有界样本 |
| transform | 10 万行；64 MiB；100 个操作；计划 8 MiB | 行操作可流式；sort/dedupe/group/lookup 为有界全量操作；每阶段检查预算 |
| pipeline | 128 步；4096 依赖边；计划 1 MiB；单步骤 config 64 KiB；checkpoint 和最终结果各 256 KiB | 队列/检查点/事件持久化；结果只传小型元数据，不传完整数据批次 |
| delivery | ZIP/成员 512 MiB；展开 768 MiB；metadata/记录 1 MiB；100 万行 | 导出和校验都使用私有临时文件；检查声明和实际数据 |
| diff | 每侧 100 万行；逻辑索引字节 512 MiB；样本字节 1 MiB | 临时 SQLite，数据库页开销另计；默认每类最多20个样本 |

容量上限限制逻辑数据规模，不等同于进程 RSS 或操作系统磁盘配额。选择符合本机资源
的预算，尤其避免直接把质量物化上限相乘后当作可承受批次。需要逐行处理时使用
`quality.validate_iter` 或 `transform.iter_transformed`，并在提前停止时关闭迭代器。
无法流式执行的转换会明确拒绝流式接口，不默默改变算法。

可先用 [transform-check](transform-preview.md) 全量试跑转换，避免调试时发布计划、
来源证据和输出快照。样本最多 100 行、规范 JSON 数组最多 1 MiB；`--sample-limit 0`
仍验证全部输入和输出。这些限制只约束报告，不降低现有物化算法的内存需求。

JSON 文件入口按实际读取字节限额：工作区配置 64 KiB、质量规范 1 MiB、转换计划和
流水线文件 8 MiB、`store` 数组 16 MiB。读取最多为预算加一个探测字节，超限在解码和
解析前报错；读取前的文件大小变化不能绕过预算。UTF-8 多字节字符按字节计费。

源文件导入服务会核对快照字节身份；流水线提交保存路径、源摘要和计划，源文件须
保留到实际执行，源内容变化会使任务失败。JSON 解析错误或容量超限回滚整个入库；完整质量检查才生成隔离分区。
ZIP/文件迭代提前停止仅释放资源，不代表已校验未读部分或其 CRC。

## 交付完整性与信息范围

交付前可运行 [replay-quality RECEIPT_REF](quality-replay.md) 确认质量证据可复算。
返回的 `replayed: true` 与 `passed` 含义不同：失败门禁的正确复算仍返回退出码 0，
但 `passed` 保持 false；只有读取 `passed` 才能判断是否达到当时的门禁要求。

`verify-bundle` 重新校验规范 JSONL、行数、manifest、provenance、CSV 展示及目录
身份，不依赖工作区。返回 `authenticity: not_authenticated` 表示没有作者认证；
攻击者若能一致地重写整个包，普通摘要不能识别作者变化。父数据集 ID 只是合法引用，
交付包不包含完整祖先链。若需要组织层面的认证，另行制定签名和可信公钥协议。

接收方可通过 `verify-bundle PATH --sha256 HASH` 核对交付方独立记录的归档摘要。
`HASH` 为导出结果中的 64 位小写十六进制 `sha256`；应从可信记录取得预期值，
而不是只对收到的同一文件现算一个值。校验在受限私有副本上比较摘要，并继续完成
全部包内验证；摘要不匹配返回退出码 5，格式错误返回 2，均不输出成功结果。
Python API 使用 `verify_bundle(path, limits, expected_sha256=hash)`，现有调用可省略新参数。
该摘要固定字节身份，`authenticity` 仍为 `not_authenticated`。

差异样本可能包含 before/after 业务值；分享报告前应按数据权限处理。默认字段统计
不保存样例值，质量 issue 也不回显原始单元格。仓库示例和测试只包含合成数据。
