"""Vault CLI — command-line interface for the Document Vault.

Usage:
    python -m tools.workflow-tools.vault.cli ingest <file> [--type <type>] [--tag <tag>]
    python -m tools.workflow-tools.vault.cli search <query> [--type <type>]
    python -m tools.workflow-tools.vault.cli list [--type <type>] [--limit N]
    python -m tools.workflow-tools.vault.cli stats
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Resolve vault root relative to project
_VAULT_ROOT = Path(__file__).resolve().parent / "vault_data"

# Ensure we can import vault.py
sys.path.insert(0, str(Path(__file__).resolve().parent))

from vault import Vault  # noqa: E402


def cmd_ingest(args: argparse.Namespace) -> None:
    vault = Vault(_VAULT_ROOT)
    metadata: dict = {}
    if args.type:
        metadata["doc_type"] = args.type
    if args.tag:
        metadata["tag"] = args.tag
    doc_id = vault.ingest(Path(args.file), metadata=metadata)
    print(f"Ingested: {args.file}")
    print(f"  doc_id: {doc_id}")
    record = vault.get_metadata(doc_id)
    print(f"  doc_type: {record['doc_type']}")
    print(f"  stored: {record['stored_path']}")


def cmd_search(args: argparse.Namespace) -> None:
    vault = Vault(_VAULT_ROOT)
    results = vault.search(args.query, doc_type=args.type)
    if not results:
        print("No matching documents found.")
        return
    print(f"Found {len(results)} document(s):\n")
    for r in results:
        print(f"  [{r['doc_id']}] {r['original_name']} ({r['doc_type']})")
        print(f"    ...{r['snippet']}...")
        print()


def cmd_list(args: argparse.Namespace) -> None:
    vault = Vault(_VAULT_ROOT)
    docs = vault.list_documents(doc_type=args.type, limit=args.limit)
    if not docs:
        print("No documents in vault.")
        return
    print(f"{'doc_id':<18} {'type':<16} {'name':<40} {'ingested_at'}")
    print("-" * 100)
    for d in docs:
        print(
            f"{d['doc_id']:<18} {d.get('doc_type', 'unknown'):<16} "
            f"{d.get('original_name', '?'):<40} {d.get('ingested_at', '?')}"
        )


def cmd_stats(args: argparse.Namespace) -> None:
    vault = Vault(_VAULT_ROOT)
    stats = vault.stats()
    print(json.dumps(stats, indent=2, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="vault",
        description="Document Vault — secure storage and search for legal documents",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # ingest
    p_ingest = sub.add_parser("ingest", help="Import a document into the vault")
    p_ingest.add_argument("file", help="Path to the document file")
    p_ingest.add_argument("--type", default=None, help="Document type override")
    p_ingest.add_argument("--tag", default=None, help="Optional tag")
    p_ingest.set_defaults(func=cmd_ingest)

    # search
    p_search = sub.add_parser("search", help="Full-text search")
    p_search.add_argument("query", help="Search query string")
    p_search.add_argument("--type", default=None, help="Filter by document type")
    p_search.set_defaults(func=cmd_search)

    # list
    p_list = sub.add_parser("list", help="List documents")
    p_list.add_argument("--type", default=None, help="Filter by document type")
    p_list.add_argument("--limit", type=int, default=100, help="Max results")
    p_list.set_defaults(func=cmd_list)

    # stats
    p_stats = sub.add_parser("stats", help="Vault statistics")
    p_stats.set_defaults(func=cmd_stats)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
