# Document Vault

Secure storage, organization, and bulk analysis for legal documents.

## Overview

The Vault module provides a local document management system designed for legal AI workflows. It supports ingesting legal documents (DOCX, PDF, MD, TXT), extracting text content, auto-classifying by document type, and performing full-text search.

## Features

| Feature | Description |
|---------|-------------|
| **Ingest** | Import documents with automatic text extraction and metadata generation |
| **Index** | Full-text search index for fast querying across all stored documents |
| **Classify** | Auto-classify by document type: litigation, evidence, contract, judgment, legal_opinion, regulation, correspondence, other |
| **Query** | Search by content keywords, filter by document type |
| **Track** | Manifest-based tracking with ingested timestamps and file metadata |

## Directory Structure

```
vault/
├── documents/     # Original document copies
├── index/         # Extracted full-text for search
├── metadata/      # Per-document metadata (JSON)
└── manifest.json  # Vault manifest (document registry)
```

## Usage

### Python API

```python
from pathlib import Path
from vault import Vault

vault = Vault(Path("./vault_data"))

# Ingest a document
doc_id = vault.ingest(Path("起诉状.docx"), metadata={"case": "2026民初001号"})

# Search
results = vault.search("合同违约", doc_type="litigation")

# List all evidence documents
docs = vault.list_documents(doc_type="evidence")

# Get metadata
meta = vault.get_metadata(doc_id)

# Stats
stats = vault.stats()
```

### CLI

```bash
# Ingest a document
python cli.py ingest 起诉状.docx --type litigation --tag 案件001

# Search
python cli.py search "合同违约" --type litigation

# List documents
python cli.py list --type evidence

# Statistics
python cli.py stats
```

## Text Extraction

| Format | Method |
|--------|--------|
| `.docx` | zipfile → `word/document.xml` → tag-stripping |
| `.pdf` | `pdftotext` subprocess (falls back to `extraction_pending`) |
| `.md` / `.txt` | Direct file read |

## Classification Rules

Documents are classified by checking filename and content keywords against predefined rules:

- **litigation**: 起诉状, 答辩状, 上诉状, 原告, 被告
- **evidence**: 证据, 证明, 物证, 鉴定意见
- **contract**: 合同, 协议, 甲方, 乙方, 标的
- **legal_opinion**: 法律意见, 律师函, 风险提示
- **judgment**: 判决书, 裁定书, 调解书, 本院认为
- **regulation**: 法规, 条例, 规定, 办法
- **correspondence**: 函, 通知, 回复, 告知书
- **other**: fallback when no rules match
