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

成功返回 `valid: true` 和退出码 0；计划不合法返回标准 `validation_error` 和退出码 2，
文件 IO 错误返回既有错误状态，不输出部分成功结果。
