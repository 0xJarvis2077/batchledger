# 提交前检查流水线

在已初始化的工作区中，先预览再提交：

```sh
python3 -m batchledger --workspace .batchledger pipeline-check examples/pipeline-plan.json
python3 -m batchledger --workspace .batchledger pipeline-submit examples/pipeline-plan.json --key orders-v1
```

`pipeline-check PLAN` 复用实际提交的解析和规范化路径，检查 DAG、内置处理器配置、
输入文件及显式快照引用。输入文件按计划文件目录解析，输出 `plan` 包含解析后的绝对
路径、源摘要与固定的快照 ID；`ordered_steps` 给出实际拓扑执行顺序，`plan_hash`
对应规范化计划的内容摘要。原始计划文件的实际读取上限为 8 MiB。

检查不会创建队列表、任务、检查点或数据产物，不执行 handler。它需要已有工作区，
以便验证和固定别名引用。输出可能包含本机路径和计划配置，应按原计划的权限保存。
预检是当前时点的检查；正式提交仍重新读取并检查输入，不预留别名版本或锁住源文件。

## 确认提交的仍是已检查的输入

需要将预检与正式提交关联时，保存 `plan_hash`，传入 `--expected-plan-hash`：

```sh
python3 -m batchledger --workspace .batchledger pipeline-check examples/pipeline-plan.json > .pipeline-preview.json
PLAN_HASH=$(python3 -c 'import json; print(json.load(open(".pipeline-preview.json", encoding="utf-8"))["plan_hash"])')
python3 -m batchledger --workspace .batchledger pipeline-submit examples/pipeline-plan.json --key reviewed-orders-v1 --expected-plan-hash "$PLAN_HASH"
```

提交重新读取计划、核对源文件并解析别名，然后比较完整规范化计划的摘要。源字节、
解析选项、处理规则、输出名称、依赖关系或别名目标改变都会被发现。摘要不同返回
`conflict` / 退出码 4，不安装队列表、不创建任务或数据产物。先重新预检、确认变化，
再使用新的摘要提交。64 位小写十六进制格式不合法时返回 `validation_error` / 2。

比较的是规范化计划，不是原 JSON 文件的字节；空白或对象键顺序变化不会造成冲突。
预览中返回的 `plan` 本身也可另存为 JSON 后提交。摘要不包含 `--key`、重试次数和
重试间隔；这些仍由已有幂等请求检查保护。省略此选项保留原有提交行为。

该检查不是源文件锁或上传。提交成功后，worker 仍使用固定源摘要和数据集 ID；
源文件随后被更换会在执行时失败，不会读取新版本代替原输入。Python 调用可使用
`prepare_plan(catalog, definition, base_directory, expected_plan_hash=hash)`。

成功返回 `valid: true` 和退出码 0；计划不合法返回标准 `validation_error` 和退出码 2，
文件 IO 错误返回既有错误状态，不输出部分成功结果。
