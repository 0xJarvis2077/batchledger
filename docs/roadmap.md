# 后续计划

以下条目均未实现。它们是当前边界以外的能力扩展，不替代现有正确性、错误处理和
完整性检查。每条先定义可验收行为，再决定是否改变公开 API 或持久化格式。

当前已有 [storage-usage](storage-usage.md) 提供只读逻辑容量观测，作为评估保留策略的
准备能力；它没有引用扫描、可回收判定或删除操作，下列保留与回收计划仍未实现。

1. **TODO：签名交付与可信公钥管理。** 计划在 `batchledger/delivery/manifest.py`、
   `batchledger/delivery/verify.py` 和交付命令适配层扩展独立签名文件、可信公钥选择及轮换说明，
   让接收方验证作者身份。尚未开展，因为当前需求只要求离线完整性，密钥生命周期、
   签名算法和兼容协议还没有明确约定，不能将普通摘要包装成认证机制。

2. **TODO：长步骤的协作心跳与取消检查。** 计划扩展 `batchledger/pipeline/runner.py`、
   `batchledger/pipeline/handlers.py` 及服务适配边界，让可协作的 handler 在处理批次间续租并检查
   取消状态。尚未开展，因为当前同步 handler 合同只保证节点之间心跳，需要先设计
   不共享 SQLite 连接的上下文 API，并验证旧 worker 无法在失租后继续发布结果。

3. **TODO：显式数据集保留策略和回收预演。** 计划在 `batchledger/storage/queries.py`、
   `batchledger/storage/catalog.py` 以及服务发布 receipt 的引用边界实现引用扫描、保留期限和只读
   回收预演，之后再设计删除事务。尚未开展，因为不可变中间快照也是恢复证据，必须
   明确别名、父子关系、任务检查点和交付证据的保留规则后才能安全释放磁盘空间。

4. **TODO：外部排序和更大批次的磁盘预算。** 计划在 `batchledger/transform/ordering.py`、
   `batchledger/transform/grouping.py`、`batchledger/delivery/diff_index.py` 与相关 options 边界添加分块归并、
   临时文件容量预算和故障清理。尚未开展，因为当前显式上限覆盖目标规模，需要先用
   合成负载量测内存与 SQLite 开销，再决定外部算法及中断恢复的复杂度是否值得引入。

5. **TODO：工作区版本升级和回退演练。** 计划围绕 `batchledger/storage/schema.py`、
   `batchledger/pipeline/schema.py`、`batchledger/storage/backup.py` 建立版本迁移目录、升级前备份和兼容性
   验证测试。尚未开展，因为当前只有第一版持久格式，没有已发布旧版本需要迁移；
   后续新增字段前应先定义升级事务、失败回滚和老备份可读范围，而非现场修改数据库。

6. **TODO：受控远程来源适配器。** 计划保持 `batchledger/ingest/reader.py` 的本地解析
   合同，在新增来源适配层实现显式下载、大小与超时预算、内容快照和来源身份记录。
   尚未开展，因为当前产品要求完全离线运行，也没有远程凭证和重试协议；未来即使
   增加 HTTP 或对象存储，解析器也只消费已验证的本地快照，不从配置动态执行代码。
