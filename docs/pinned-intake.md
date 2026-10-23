# 固定导入文件的 SHA-256

需要导入交接时确认过的原始文件时，先通过独立可信渠道取得该文件的 SHA-256，
然后把摘要传给 `ingest --sha256`。摘要必须是 64 个小写十六进制字符。

```sh
python3 -m batchledger --workspace .batchledger ingest raw examples/orders.csv --sha256 "$SOURCE_SHA256"
```

`SOURCE_SHA256` 应来自交接记录；对收到后已经被替换的文件重新计算摘要不能证明它
就是预期的文件。这个参数核对原始文件字节（ZIP 输入核对整个归档），不会进行大小写
归一化、去除空白，也不提供作者身份认证。

Python 接口保留原有四个位置参数，新增可选关键字参数：

```python
from batchledger.services.intake import import_source

dataset = import_source(catalog, "raw", source_path, options,
                        expected_sha256=recorded_sha256)
```

省略参数保持原有行为及数据内容身份。服务在访问源文件前检查摘要格式；随后按现有
字节预算复制到私有临时文件，将复制所得摘要与预期摘要比较，再解析同一份临时文件。
摘要不匹配时不会写入数据集、行或数据目录审计事件。匹配后依然检查格式、行数和
字节上限，不能用摘要绕过解析验证。

CLI 摘要格式错误返回退出码 `2`（`validation_error`），摘要不匹配返回退出码 `5`
（`integrity_error`）；这两种失败仅在 stderr 输出 JSON，不输出成功结果。

内置流水线在提交时已记录 `source_sha256`。worker 现在把该值传入同一导入接口，
即使文件在 worker 初检完成后、导入服务开始读取前被替换，也会在发布前拒绝该文件。
任务仍遵守原有重试策略；失败的导入步骤不会产生成功检查点。已经成功检查点的导入
步骤在恢复时继续复用原不可变数据集，不要求再次读取源文件。
