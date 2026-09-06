"""D8 request-factory delegation (one-shot)."""
from pathlib import Path
import re

DELEGATES = {
    "tests/test_s1_contracts.py": (
        "def request(**changes: object) -> dict[str, object]:",
        "def request(**changes: object) -> dict[str, object]:\n    return baseline_request(**changes)",
    ),
    "tests/test_s2_matter_store.py": (
        "def request(matter_id: str, **changes: object) -> dict[str, object]:",
        "def request(matter_id: str, **changes: object) -> dict[str, object]:\n"
        "    return baseline_request(matter_id=matter_id, **changes)",
    ),
    "tests/test_s2_public_entry.py": (
        "def request(**changes: object) -> dict[str, object]:",
        "def request(**changes: object) -> dict[str, object]:\n    return baseline_request(**changes)",
    ),
    "tests/test_s3_host_adapter.py": (
        "def request(matter_id: str = \"matter-1\", task_id: str = \"task-1\") -> dict[str, object]:",
        "def request(matter_id: str = \"matter-1\", task_id: str = \"task-1\") -> dict[str, object]:\n"
        "    return baseline_request(matter_id=matter_id, task_id=task_id)",
    ),
    "tests/test_s6_qc_finalization.py": (
        "def request(matter_id: str, output_type: str) -> dict[str, object]:",
        "def request(matter_id: str, output_type: str) -> dict[str, object]:\n"
        "    return baseline_request(matter_id=matter_id, output_type=output_type)",
    ),
    "tests/test_u2_runtime.py": (
        "def request(matter_id: str, task_id: str) -> dict[str, object]:",
        "def request(matter_id: str, task_id: str) -> dict[str, object]:\n"
        "    return baseline_request(matter_id=matter_id, task_id=task_id)",
    ),
    "tests/test_u4_workbuddy_adapter.py": (
        "def request(matter_id: str, task_id: str) -> dict[str, object]:",
        "def request(matter_id: str, task_id: str) -> dict[str, object]:\n"
        "    return baseline_request(matter_id=matter_id, task_id=task_id)",
    ),
}

for relative, (signature, delegate) in DELEGATES.items():
    p = Path(relative)
    text = p.read_bytes().decode("utf-8")
    if "baseline_request(**changes)" in text or "baseline_request(matter_id=" in text:
        print(f"skip (already delegated): {relative}")
        continue
    start = text.index(signature)
    end = text.index("return value", start)
    end = text.index("\n", end) + 1
    text = text[:start] + delegate + "\n" + text[end:]
    if "from tests.helpers.runtime_fixture import" in text:
        # extend an existing runtime_fixture import
        m = re.search(r"from tests\.helpers\.runtime_fixture import \(([^)]*)\)", text)
        if m and "baseline_request" not in m.group(1):
            text = text.replace(m.group(0), m.group(0).replace("import (", "import (").replace(")", ", baseline_request)"))
        elif "baseline_request" not in text:
            m2 = re.search(r"from tests\.helpers\.runtime_fixture import ([^\n(]+)", text)
            text = text.replace(m2.group(0), m2.group(0) + ", baseline_request", 1)
    else:
        # insert a fresh import after the sys.path bootstrap
        m = re.search(r"sys\.path\.insert\([^\n]*\)\n", text)
        insert_at = text.index("\n", text.index(m.group(0))) + 1 if m else text.index("\n\n") + 2
        text = text[:insert_at] + "from tests.helpers.runtime_fixture import baseline_request  # noqa: E402\n" + text[insert_at:]
    p.write_bytes(text.encode("utf-8"))
    print("delegated:", relative)
