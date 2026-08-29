# 外置正式 Word 模板与终局协议

## 唯一权威

仓库不保存业务 Markdown 模板、个人表达画像或正式 DOCX。十类正式模板只从 `LH_WORD_TEMPLATE_ROOT` 读取：起诉状、答辩状、上诉状、再审申请书、代理词、法律意见书、律师函、质证意见、证据目录、庭审提纲。

当前 `rules/document-types.json` 固定 `production_ready=false`。缺任一真实用户模板、四类表达语料、授权、hash、slot 或 Word/WPS 视觉回执时，formal document 保持 `CLOSED_BLOCK`；不得用 fixture、仓库骨架或机器生成模板补位。

## 外置目录

```text
<LH_WORD_TEMPLATE_ROOT>/
  template-map.yaml
  complaint.docx
  ...
```

`template-map.yaml` 必须有 `schema_version: "1.0"`，且每个 document type 精确声明：

- `template_id`
- `template_file`：根内 `.docx` 相对路径
- `template_sha256`
- `slots`：非空且名称唯一；每项仅有 `slot_name` 与 `content_kind`

`content_kind` 只允许 `text / paragraphs / list / table`。模板必须用唯一、具名的 Word content control；书签和任意文本占位符不再是生产槽位。

## Finalization

`FinalizationService` 只接收 terminal owner 已验收结果和三项 PASS：`runtime_integrity / substance_qc / document_check`。流水线顺序固定：

1. 复核外置映射和模板 hash；拒绝路径逃逸与已存在输出。
2. 只在指定 content control 内创建受控 paragraph/run/list/table row。
3. 校验 style ID、numbering ID、section、header/footer 和 content control 外结构指纹。
4. 扫描全部 OOXML/XML/relationship part 的未关闭占位符、禁止隐私值和外部关系。
5. 在同目录 staging DOCX 上调用真实 Microsoft Word 或 WPS Writer；无 repair prompt，输出 hash、render hash、页数和 HMAC 必须闭合。
6. 将 DOCX 写入 CAS，生成 HMAC `DocumentReceipt`；所有检查通过后才原子改名到显式 delivery path，并与 TerminalResult 在 Core 中原子封账。

模板漂移、source 突变、样式/编号缺失、隐私、外链、视觉回执篡改、输出已存在或任何 QC 未通过均失败关闭；无 Python 整份重建 fallback。

## 表达语料

四类为 `litigation_document / legal_analysis / evidence_trial / lawyer_letter`。只有用户提供 before/after/final、作者与隐私授权并完成独立验证后，对应 document type 才可进入生产 enum。旧七类自动表达画像和内置伪模板已外置归档并退出生产树。

## 相关文档

- [安装合同](installation-guide.md)：正式包、授权和目标宿主安装边界。
- [当前生产状态](../rules/current-readiness.json)：确认模板与外部证据阻断。
