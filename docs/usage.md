# 使用指南

以下操作从仓库根目录执行，适用 Python 3.11+。全局 `--workspace PATH` 放在
子命令前；省略时使用当前目录下的 `.batchledger`。成功结果为 stdout 上的 JSON；
错误为 stderr 上的 JSON，参数解析错误由 argparse 输出。本文不需要 jq。

## 快速样例和逐步操作

`python3 -m tools.demo --output .demo-output` 使用真实队列、服务和交付 API 执行完整
M1–M6 流程，输出目录必须不存在。结果包含任务 ID、检查点、质量计数、版本差异计数
及交付包校验结果。要观察每一步，可在另一个全新工作区执行下面的 POSIX
shell 脚本。`field` 只用标准库读取命令返回值，保存 ID 后建立显式别名。
新版演练还保存预检、规则试跑、质量回执复算与备份核验，参见[操作演练](operator-workflow.md)。

```sh
bl() { python3 -m batchledger --workspace .manual-workspace "$@"; }
field() { python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }
bl init
RAW=$(bl ingest orders.raw examples/orders.csv | field id)
bl alias raw "$RAW"
bl rows raw
bl profile raw
bl infer-schema raw
TYPED=$(bl transform raw orders.typed examples/normalize-plan.json | field dataset_id)
bl alias typed "$TYPED"
bl quality typed orders.quality examples/quality-spec.json > .manual-quality.json
CLEAN=$(field dataset_id < .manual-quality.json)
REJECTED=$(field rejected_id < .manual-quality.json)
REPORT=$(field report_id < .manual-quality.json)
RECEIPT=$(field receipt_id < .manual-quality.json)
bl alias clean "$CLEAN"
bl alias quarantine "$REJECTED"
bl quality-report "$REPORT"
bl replay-quality "$RECEIPT"
bl rows quarantine
TOTALS=$(bl transform clean orders.totals examples/aggregate-plan.json | field dataset_id)
bl alias totals "$TOTALS"
bl rows totals
bl replay-transform totals
bl lineage totals
bl verify
```

CSV 保留所有字段为字符串，例如 `order_id="001"` 和 `quantity="2"`；导入不猜测
字段类型。规范化计划去掉 region 两端空白、转大写，显式把数量和单价转换为整数。
金额使用整数分，避免二进制浮点金额舍入。转换语法或数据错误会终止整个转换；如需
把不可转换的单元格交给质量隔离，显式设置 cast 的 `on_error: "null"` 并配置类型规则。

样例质量规范显式设置 `max_errors: 1`，允许批次出现一个行错误，但错误行仍进入
隔离分区，不进入聚合。**`max_errors` 省略、null 或 0 都表示零错误预算**；
规范中建议显式写 `max_errors: 0`，让严格门禁意图清楚可见。预算统计的是行错误观察次数，
并非被隔离的行数。`min_rows` / `max_rows` 作用于总输入行数。门禁失败返回退出码
8 和完整报告；格式损坏、输入异常或容量超限不会产生成功的部分报告。

合成数据的预期结果为 5 行输入、4 行通过、1 行隔离，编号 004 的 quantity=-2。
最终两行汇总为 NORTH: orders=2、units=5、amount_cents=4000；SOUTH: orders=2、
units=5、amount_cents=3000。`tools.demo` 还会用 `max_errors: 0` 对通过分区再检查。

## 导出与版本比较

继续使用上面的 `bl` 函数和工作区：

```sh
DELIVERY_SHA=$(bl export totals .manual-delivery.zip --csv --column region --column orders --column units --column amount_cents | field sha256)
python3 -m batchledger verify-bundle .manual-delivery.zip --sha256 "$DELIVERY_SHA"
bl diff typed clean --key order_id --sample-limit 3
```

差异结果应有 1 条 removed 和 4 条 unchanged。JSONL 是保留类型的事实数据；CSV
把缺失和 null 都显示为空，嵌套值显示为规范 JSON。`--column` 必须覆盖所有源字段，
重复指定决定列顺序。默认对公式前缀字符串加单引号；只有确定需要原样展示时才使用
`--allow-formulas`。导出目标必须不存在，校验无需打开工作区。
`--sha256` 接受导出结果中的 64 位小写十六进制归档摘要，可从独立记录传给接收方。
它与执行校验的同一私有副本比较，匹配后仍检查全部结构和语义；不匹配返回退出码 5，
摘要格式错误返回退出码 2。省略时保持原有的包内一致性校验。

## 提交和运行流水线

`examples/pipeline-plan.json` 包含 ingest → normalize → quality → totals 四个步骤。
每个 handler 的 config 都是内嵌 JSON；不会从配置动态加载 Python 代码。只有一个
直接依赖时，下游自动使用该步骤 `result.dataset_id`；也可显式给 quality/transform
配置 `source` 为完整数据集 ID 或别名，此时不允许同时声明依赖。内置数据步骤
要求恰好一个直接依赖或无依赖的显式 source，不支持多个数据源自动合并。

```sh
pbl() { python3 -m batchledger --workspace .pipeline-workspace "$@"; }
field() { python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }
pbl init
pbl pipeline-check examples/pipeline-plan.json
JOB=$(pbl pipeline-submit examples/pipeline-plan.json --key orders-demo-v1 --max-attempts 3 --retry-delay 0 | field id)
pbl worker --id demo-worker --lease-seconds 300 --max-jobs 1
pbl jobs --limit 10
pbl job "$JOB"
pbl job-events "$JOB"
pbl checkpoints "$JOB"
```

相对 ingest 路径按计划文件所在目录解析；提交保存绝对路径和源 SHA-256。显式
source 别名也在提交时固定为快照 ID。执行时仍须保留源文件，内容变化会失败，提交
本身不是文件上传或源快照。上例应从仓库根目录提交，计划内路径为 `orders.csv`。重复使用同一 key、相同规范计划和重试策略返回
原任务；同一 key 改变请求会发生冲突。步骤内的 quality 门禁失败阻止后续步骤。

worker 是有界执行器，处理至多 `--max-jobs` 个可领取任务后返回；没有可领取任务时
不无限等待。按需由操作员再次调用。租约过期后，后续领取会进行有限数量的恢复检查。
成功检查点会复用，未保存检查点的步骤可能再次计算；细节见运维指南。

`pipeline-check` 只输出规范化计划、摘要和执行顺序，不入队或执行，正式提交时会重新
检查输入。使用 `pipeline-submit --expected-plan-hash HASH` 可要求它与预检结果一致；
不一致时返回冲突且不入队。详见[预检说明](pipeline-preflight.md)。任务积压可用返回的 `next_after`
继续 `jobs --after ID`；完成页返回 null，详见[任务分页](job-pagination.md)。
需要只处理过期租约而不执行任务时，运行 `recover-jobs --limit N`，然后检查任务状态。

## 完整命令表

表中大写项为需要替换的参数。详细的参数校验和默认值可用各命令的 `--help` 查看。
所有目录命令均接受全局 `--workspace PATH`；`verify-bundle`、`verify-backup` 不需要工作区。

| 命令语法 | 行为 |
| --- | --- |
| `--version`、`--help` | 显示版本或帮助 |
| `init` | 初始化工作区；兼容配置的重复初始化是幂等的 |
| `store NAME INPUT [--parent REF]` | 从不超过 16 MiB 的 JSON 对象数组入库 |
| `ingest NAME SOURCE [--sha256 HASH] [--format csv/jsonl/json/zip] [--encoding NAME] [--delimiter CHAR] [--max-rows N] [--max-file-bytes N] [--member NAME] [--skip-blank-lines]` | 有界源快照导入，可固定预期源摘要；ZIP member 名精确匹配 |
| `list [--name NAME] [--after ID] [--limit N]` | 按 ID 游标列出快照，名称只是筛选标签 |
| `show REF`、`lineage REF` | 查看快照头或祖先链 |
| `rows REF [--after INDEX] [--limit N]` | 读取记录页；默认 after=-1，下一页使用返回的 next_after |
| `alias NAME REF [--expected-revision N]` | CAS 更新别名；新建用 0，更新使用当前 revision |
| `aliases [--after NAME] [--limit N]`、`alias-show NAME` | 分页查看别名，或读取更新前所需的当前目标和修订号 |
| `audit [--after ID] [--limit N]`、`summary`、`verify` | 审计页、目录计数和完整性验证 |
| `storage-usage [--after ID] [--limit N]` | 全局逻辑载荷容量和有界数据集明细；不是实际占盘或可回收容量 |
| `backup DESTINATION` | 在线一致 SQLite 备份，拒绝覆盖 |
| `restore SNAPSHOT [--sha256 HASH]` | 恢复到全局 workspace 指定的新目录 |
| `verify-backup SNAPSHOT [--sha256 HASH]` | 在临时目录演练恢复并核验数据、身份和审计链，结束后清理 |
| `profile REF`、`infer-schema REF`，均可加 `--max-rows N`、`--max-columns N`、`--max-distinct-per-column N` | 完整核验固定来源并统计，返回快照身份、生效预算；不改变数据 |
| `quality REF NAME SPEC`、`quality-report REF` | 保存通过/隔离分区及报告，或读回完整报告 |
| `quality-check REF SPEC` | 流式试跑规范并返回完整报告，不写入任何质量产物；失败门禁返回 8 |
| `replay-quality RECEIPT_REF` | 复算回执关联的质量决定、分区和报告，不产生新数据 |
| `transform REF NAME PLAN`、`replay-transform REF` | 保存转换与血缘，或重新计算并比对证据 |
| `transform-check REF PLAN [--sample-limit N]` | 全量试跑同一转换引擎，仅返回摘要、阶段统计及有界输出样本，不发布数据 |
| `pipeline-submit PLAN --key KEY [--expected-plan-hash HASH] [--max-attempts N] [--retry-delay SECONDS]` | 提交幂等流水线请求，可要求匹配预检摘要 |
| `pipeline-check PLAN` | 预览规范化计划、固定源身份和执行顺序，不创建任务或产物 |
| `worker --id WORKER [--lease-seconds N] [--max-jobs N]` | 有界领取和执行任务 |
| `jobs [--state STATE] [--after ID] [--limit N]`、`job ID` | 分页查看任务列表或单个任务 |
| `recover-jobs [--limit N] [--dry-run]` | 预演或处理过期租约；预演返回候选及重试去向，不改变任务 |
| `queue-status` | 汇总全部任务状态、可执行/等待任务和有效/过期租约 |
| `verify-queue [--max-policy-bytes N] [--max-event-bytes N]` | 只读核验持久队列结构、请求、检查点和结果，不领取或恢复任务 |
| `job-events ID [--after ID] [--limit N]`、`checkpoints ID` | 查看状态事件与已完成步骤 |
| `cancel ID`、`retry ID` | 取消任务，或明确重试 dead 任务 |
| `export REF DESTINATION [--csv] [--column FIELD] [--allow-formulas]` | 发布不覆盖的确定性交付 ZIP |
| `export-jsonl REF DESTINATION [--max-bytes N] [--max-record-bytes N] [--max-rows N]` | 原子导出完整规范 JSONL，保留行序与类型，拒绝覆盖 |
| `verify-bundle PATH [--sha256 HASH] [--max-bytes N] [--max-member-bytes N] [--max-expanded-bytes N] [--max-record-bytes N] [--max-rows N]` | 独立校验交付包，可核对另存的归档摘要并调整预算 |
| `diff LEFT RIGHT --key FIELD [--sample-limit N] [--max-rows N] [--max-index-bytes N]` | 以唯一业务键比较；复合键重复 --key |

引用 REF 接受完整 64 位十六进制 ID 或显式别名，名称标签不会自动解析为快照。
`list` 的 `--after` 为数据集 ID，`rows` 为零基记录位置，`audit` 为事件 ID，不可混用。
`diff` 遇到缺失或重复业务键会报错；`--sample-limit 0` 只保留准确计数。
别名分页的 after 是名称，任务分页的 after 是任务 ID，均与记录页的整数位置不同。

画像和模式建议保留原字段结构，并增加 `source_id`、`source_content_hash`、`complete`
与 `limits`。行数或字段数超限报错，不会静默抽样；distinct 饱和仍遍历全部记录，
返回 null 及下界。默认值、错误与来源证据见[完整画像](catalog-profile.md)。
