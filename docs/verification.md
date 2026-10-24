# 实测验收记录

本记录对应不可变标签 `m6-delivery`，提交 `16cc341076924723853cf95333a227d12b25972f`。
该次验收记录提交只补充测量结果与链接，没有移动阶段标签或修改当时的应用代码。
之后的 PR 已继续迭代应用；下面的 75 个提交、192 个文件和 732 项测试均属于固定的
`m6-delivery` 历史快照，不能作为最新 main 的统计。记录日期为 2026-10-23（Asia/Tokyo）。
后续应用版本的独立核对见 [2026-10-24 提交前自检](submission-preflight.md)。

## 结构与阶段门槛

- 标签内共有 **75 个真实提交**，其中 **53 个非合并提交**。
- **192 个 Python 代码文件**：应用 99、测试 90、构建/示例/验收工具 3；Markdown 和数据样例不计入代码。
- 六个连续阶段均有祖先关系，前阶段终点直接作为后阶段起点；每阶段至少 10 个代码文件且超过 2,000 行代码改动。
- 代码改动行数按 `git diff --numstat` 的 `.py` 新增行加删除行统计，包含测试；不把文档行数作为代码。

| 阶段 | 起点 | 终点 | 改动代码文件 | 改动代码行 |
| --- | --- | --- | ---: | ---: |
| M1 | [4f8d40d](https://github.com/0xJarvis2077/batchledger/commit/4f8d40d8cea48788325c19c81c7278f2a95f4d18) | [d6c84fe](https://github.com/0xJarvis2077/batchledger/commit/d6c84fe6fc9cc00ce416a26d882ab51397329bd1) | 34 | 2,078 |
| M2 | [d6c84fe](https://github.com/0xJarvis2077/batchledger/commit/d6c84fe6fc9cc00ce416a26d882ab51397329bd1) | [35facbc](https://github.com/0xJarvis2077/batchledger/commit/35facbc46fb56414838fc32755c764a9af979244) | 31 | 2,670 |
| M3 | [35facbc](https://github.com/0xJarvis2077/batchledger/commit/35facbc46fb56414838fc32755c764a9af979244) | [45c7b3b](https://github.com/0xJarvis2077/batchledger/commit/45c7b3bc2faabed2f7f0cb32c3e0a91aa08def03) | 41 | 3,040 |
| M4 | [45c7b3b](https://github.com/0xJarvis2077/batchledger/commit/45c7b3bc2faabed2f7f0cb32c3e0a91aa08def03) | [cda2ed5](https://github.com/0xJarvis2077/batchledger/commit/cda2ed58db2893ba1143380297bd890c1f18076c) | 37 | 3,280 |
| M5 | [cda2ed5](https://github.com/0xJarvis2077/batchledger/commit/cda2ed58db2893ba1143380297bd890c1f18076c) | [ea24d4e](https://github.com/0xJarvis2077/batchledger/commit/ea24d4e08b2247881dfdfea12bd091de363565ff) | 27 | 2,704 |
| M6 | [ea24d4e](https://github.com/0xJarvis2077/batchledger/commit/ea24d4e08b2247881dfdfea12bd091de363565ff) | [16cc341](https://github.com/0xJarvis2077/batchledger/commit/16cc341076924723853cf95333a227d12b25972f) | 35 | 3,563 |

用于填写阶段起点的完整 SHA：

- M1：`4f8d40d8cea48788325c19c81c7278f2a95f4d18`
- M2：`d6c84fe6fc9cc00ce416a26d882ab51397329bd1`
- M3：`35facbc46fb56414838fc32755c764a9af979244`
- M4：`45c7b3bc2faabed2f7f0cb32c3e0a91aa08def03`
- M5：`cda2ed58db2893ba1143380297bd890c1f18076c`
- M6：`ea24d4e08b2247881dfdfea12bd091de363565ff`

机器可读的完整起止 SHA、分类统计和前后探针结果见 [history-verification.json](history-verification.json)。
阶段背景、设计选择、外部行为和验收方法见 [milestones.md](milestones.md)。

## 实际执行结果

[完整历史验收运行](https://github.com/0xJarvis2077/batchledger/actions/runs/39821908834) 已成功完成。
它从完整 Git 历史还原七个边界，不依赖当前工作目录源码，以 Python 3.14 的 `-S` 模式分别构建并运行各版本自身测试；六个起点探针均缺少相应功能，六个终点探针均完成真实处理场景。
本目录 JSON 是从该运行日志的机器可读结果提取的测量值，不是手写预期值。

[m6 阶段应用提交的 CI](https://github.com/0xJarvis2077/batchledger/actions/runs/39821863346) 已成功完成：

- Python 3.11 与 3.14 各运行 **732 项测试**，全部通过。
- Ruff 代码及格式检查通过；mypy 检查 **99 个应用模块**，无错误。
- coverage 启用分支度量，汇总覆盖率 **97%**（4,731 条语句，1,854 个分支）。
- 标准库离线 zipapp 构建和 `python -S` 启动通过。
- 本地独立源码副本逐块执行 README 的 3 段、使用指南的 3 段和运维指南的 1 段 shell 示例，全部通过；包括实际队列执行、隔离、重放、差异、导出、无原工作区验证、备份与按 SHA 恢复。

当时从 m6 源码生成的 `dist/batchledger.pyz` SHA-256 为 `0b02d158b6adc4ab7bd5b30dc8f6394b745aeb383f1509edcb57d9c1ab8511e1`。
该值记录此处构建环境的产物；不同 Python/zlib 版本可能产生不同压缩字节，不把跨环境字节相等作为应用正确性的前提。可执行文件可由源码重新生成，无需将二进制提交进 Git。

## 复验与提交边界

```sh
git fetch --tags
python3 -S tools/verify_history.py --output /tmp/batchledger-history.json
python3 -m unittest discover -s tests -q
python3 tools/build.py
python3 -S dist/batchledger.pyz --version
```

仓库保持私有。工作样例均为合成数据；代码与可达历史扫描未发现凭据或真实业务数据迹象。后续计划列出六项具体、尚未实施且说明原因的工作，见 [roadmap.md](roadmap.md)。

这里记录的是仓库与 CI 的实测结果。尚未上传到任务平台，也没有使用平台的上传或审核次数；平台最终审核结论应以其实际结果为准。
