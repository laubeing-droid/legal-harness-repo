"""D3 batch-2 edits (run once, then delete per plan §9.9)."""
from pathlib import Path

NL = "n"  # backslash-n two-char sequence used inside source string literals
Q = chr(34)

# --- activation_controller -------------------------------------------------
p = Path("src/legal_harness/governance/activation_controller.py")
text = p.read_bytes().decode("utf-8")

old1 = "def sha256(raw: bytes) -> str:\n    return hashlib.sha256(raw).hexdigest()\n\n\n"
assert old1 in text, "sha256 def"
text = text.replace(old1, "")

old2 = ('def _is_hash(value: object) -> bool:\n'
        '    return isinstance(value, str) and re.fullmatch(r"' + "[0-9a-f]{64}" + Q + ', value) is not None\n')
assert old2 in text, "is_hash def"
text = text.replace(old2, "")

anchor = "from contextlib import contextmanager\n"
assert anchor in text
text = text.replace(
    anchor,
    anchor + "\nfrom ..runtime.protocol import is_sha256_hex as _is_hash, parse_utc, sha256_hex as sha256\n",
    1,
)

old3 = ('        parsed = datetime.fromisoformat(str(value).replace(' + Q + 'Z' + Q + ', '
        + Q + '+00:00' + Q + '))\n')
assert old3 in text, "_datetime body"
text = text.replace(old3, "        parsed = parse_utc(value)\n")

old4 = ('def canonical(value: object) -> bytes:\n'
        '    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(' + Q + ',' + Q + ', '
        + Q + ':' + Q + ')) + ' + Q + '\\' + NL + Q + ').encode(' + Q + 'utf-8' + Q + ')\n')
assert old4 in text, "canonical def"
new4 = ('def canonical(value: object) -> bytes:\n'
        '    # Ledger-format canonical form: identical to runtime.protocol.canonical_json\n'
        '    # except for the trailing newline. Historical ledgers pin these bytes; the\n'
        '    # two serializers must never be merged silently.\n'
        '    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(' + Q + ',' + Q + ', '
        + Q + ':' + Q + ')) + ' + Q + '\\' + NL + Q + ').encode(' + Q + 'utf-8' + Q + ')\n')
text = text.replace(old4, new4)
p.write_bytes(text.encode("utf-8"))
print("activation_controller done")

# --- workbuddy adapter ------------------------------------------------------
p = Path("src/legal_harness_adapters/workbuddy_v1/adapter.py")
text = p.read_bytes().decode("utf-8")

old5 = ("def _sha256_file(path: Path) -> str:\n"
        "    digest = hashlib.sha256()\n"
        "    with path.open(\"rb\") as handle:\n"
        "        for chunk in iter(lambda: handle.read(1024 * 1024), b" + Q + Q + "):\n"
        "            digest.update(chunk)\n"
        "    return digest.hexdigest()\n\n\n")
assert old5 in text, "_sha256_file def"
text = text.replace(old5, "from legal_harness.runtime.protocol import sha256_file as _sha256_file\n\n\n")

start = text.index("def load_protected_key(environment_name: str) -> bytes:")
end = text.index("def verify_raw_events(")
text = (text[:start]
        + ('def load_protected_key(environment_name: str) -> bytes:\n'
           '    """Host-flavoured wrapper over the Core-owned protected key loader."""\n'
           '    try:\n'
           '        return read_protected_key(environment_name)\n'
           '    except RuntimeError as error:\n'
           '        raise HostAdapterUnavailable(str(error)) from error\n\n\n')
        + text[end:])
text = text.replace(
    "from legal_harness.governance.keys import has_link_component\n",
    "from legal_harness.governance.keys import has_link_component, read_protected_key\n",
)

start = text.index("def hash_plugin_tree(root: Path) -> str:")
end = text.index("class WorkBuddyHostAdapter:")
text = text[:start] + (
    "def _hash_tree(root: Path, serialize) -> str:\n"
    "    if not root.is_dir():\n"
    "        raise OSError(\"plugin_root_missing\")\n"
    "    rows: list[dict[str, str]] = []\n"
    "    for path in sorted(root.rglob(\"*\")):\n"
    "        if path.is_symlink():\n"
    "            raise ValueError(\"plugin_root_link_forbidden\")\n"
    "        if path.is_file():\n"
    "            rows.append({\"path\": path.relative_to(root).as_posix(), \"sha256\": _sha256_file(path)})\n"
    "    return hashlib.sha256(serialize(rows)).hexdigest()\n\n\n"
    "def hash_plugin_tree(root: Path) -> str:\n"
    "    return _hash_tree(root, _canonical)\n\n\n"
    "def hash_installer_v1_tree(root: Path) -> str:\n"
    '    """Recompute installer_service._safe_extract\'s installed_tree_sha256 byte-for-byte."""\n'
    "    return _hash_tree(root, lambda rows: (json.dumps(\n"
    '        rows, ensure_ascii=False, sort_keys=True, separators=(' + Q + ',' + Q + ', ' + Q + ':' + Q + '),\n'
    '    ) + ' + Q + '\\' + NL + Q + ').encode("utf-8"))\n\n\n'
) + text[end:]
p.write_bytes(text.encode("utf-8"))
print("workbuddy adapter done")

# --- qc.py ------------------------------------------------------------------
p = Path("src/legal_harness/qc.py")
text = p.read_bytes().decode("utf-8")
old6 = ('        payload["receipt_hmac"] = hmac.new(\n'
        '            self._receipt_key(),\n'
        '            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"),\n'
        '            hashlib.sha256,\n'
        '        ).hexdigest()')
assert old6 in text, "qc hmac site"
text = text.replace(old6, '        payload["receipt_hmac"] = receipt_hmac(self._receipt_key(), payload)')
text = text.replace(
    "from .runtime.protocol import canonical_json\n",
    "from .runtime.protocol import canonical_json, receipt_hmac\n",
)
p.write_bytes(text.encode("utf-8"))
print("qc done")

# --- contract_validation ----------------------------------------------------
p = Path("src/legal_harness/contracts/contract_validation.py")
text = p.read_bytes().decode("utf-8")
old7 = ('LEGAL_OUTPUTS = frozenset({"fact_inventory", "legal_research", "material_analysis", '
        '"formal_document", "decision_brief"})\n')
assert old7 in text, "LEGAL_OUTPUTS"
text = text.replace(old7, "")
idx = text.index("from .generated_contracts import")
line_end = text.index("\n", idx)
text = text[:line_end + 1] + "from .generated_contracts import OUTPUT_TYPES as LEGAL_OUTPUTS\n" + text[line_end + 1:]
p.write_bytes(text.encode("utf-8"))
print("contract_validation done")

# --- composition ------------------------------------------------------------
p = Path("targets/workbuddy/composition.py")
text = p.read_bytes().decode("utf-8")
start = text.index("def _has_link_component(path: Path) -> bool:")
nxt = text.index("\ndef ", start + 10)
text = text[:start] + text[nxt + 1:]
text = text.replace(
    "from harness.application_service import ApplicationService  # noqa: E402\n",
    "from harness.application_service import ApplicationService  # noqa: E402\n"
    "from legal_harness.governance.keys import has_link_component  # noqa: E402\n",
)
p.write_bytes(text.encode("utf-8"))
print("composition done")

# --- retirement_guard --------------------------------------------------------
p = Path("tools/workflow-tools/automation_retirement_guard.py")
text = p.read_bytes().decode("utf-8")
start = text.index("def _has_link_component(path: Path) -> bool:")
nxt = text.index("\ndef ", start + 10)
text = text[:start] + text[nxt + 1:]
text = text.replace("_has_link_component(candidate)", "has_link_component(candidate)")
anchor = "from pathlib import Path\n"
idx = text.index(anchor) + len(anchor)
bootstrap = ('\nsys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))\n'
             "from legal_harness.governance.keys import has_link_component\n")
text = text[:idx] + bootstrap + text[idx:]
if "\nimport sys\n" not in text:
    text = text.replace("import json\n", "import json\nimport sys\n", 1)
p.write_bytes(text.encode("utf-8"))
print("retirement_guard done")
