#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Small YAML reader for the plugin runtime metadata subset.

This parser intentionally supports only the structures used by this plugin
package: indentation based maps/lists, inline scalar lists, quoted strings,
booleans, integers, finite decimal/scientific numbers, and folded/literal block scalars. It keeps verification
self-contained so a clean workstation does not need PyYAML installed.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any


class YAMLError(ValueError):
    """Raised when the local YAML subset cannot be parsed safely."""


FLOAT_PATTERN = re.compile(
    r"[-+]?(?:(?:\d+\.\d*|\.\d+)(?:[eE][-+]?\d+)?|\d+[eE][-+]?\d+)"
)


def safe_load(source: str) -> Any:
    """Parse a conservative YAML subset used by WorkBuddy metadata files."""
    text = source.replace(chr(0xFEFF), "")
    lines = text.splitlines()
    parser = _Parser(lines)
    return parser.parse()


def safe_load_path(path: Path) -> Any:
    """Read and parse a UTF-8 YAML file from the repository."""
    return safe_load(path.read_text(encoding="utf-8"))


class _Parser:
    """Indentation parser for maps and lists in the repository YAML subset."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.index = 0

    def parse(self) -> Any:
        self._skip_blank()
        if self.index >= len(self.lines):
            return None
        return self._parse_block(self._indent(self.lines[self.index]))

    def _parse_block(self, indent: int) -> Any:
        self._skip_blank()
        if self.index >= len(self.lines):
            return None
        line = self.lines[self.index]
        current_indent = self._indent(line)
        if current_indent < indent:
            return None
        content = self._strip_comment(line[current_indent:])
        if content == "-" or content.startswith("- "):
            return self._parse_list(indent)
        return self._parse_map(indent)

    def _parse_map(self, indent: int) -> dict[str, Any]:
        data: dict[str, Any] = {}
        while self.index < len(self.lines):
            self._skip_blank()
            if self.index >= len(self.lines):
                break
            line = self.lines[self.index]
            current_indent = self._indent(line)
            if current_indent < indent:
                break
            if current_indent > indent:
                raise YAMLError(f"unexpected indentation at line {self.index + 1}")
            content = self._strip_comment(line[current_indent:])
            if content == "-" or content.startswith("- "):
                break
            key, value = self._split_key_value(content)
            if key in data:
                raise YAMLError(f"duplicate mapping key: {key}")
            self.index += 1
            data[key] = self._parse_value_or_child(value, indent)
        return data

    def _parse_list(self, indent: int) -> list[Any]:
        items: list[Any] = []
        while self.index < len(self.lines):
            self._skip_blank()
            if self.index >= len(self.lines):
                break
            line = self.lines[self.index]
            current_indent = self._indent(line)
            if current_indent < indent:
                break
            if current_indent != indent:
                raise YAMLError(f"unexpected list indentation at line {self.index + 1}")
            content = self._strip_comment(line[current_indent:])
            if content != "-" and not content.startswith("- "):
                break
            item_text = "" if content == "-" else content[2:].strip()
            self.index += 1
            if not item_text:
                items.append(self._parse_child(indent))
                continue
            if self._looks_like_key_value(item_text):
                key, value = self._split_key_value(item_text)
                item: dict[str, Any] = {key: self._parse_value_or_child(value, indent)}
                if self._has_child(indent):
                    child = self._parse_child(indent)
                    if isinstance(child, dict):
                        overlap = set(item) & set(child)
                        if overlap:
                            raise YAMLError(f"duplicate mapping key: {sorted(overlap)[0]}")
                        item.update(child)
                    else:
                        item[key] = child
                items.append(item)
            else:
                items.append(self._parse_scalar(item_text))
        return items

    def _parse_value_or_child(self, value: str, indent: int) -> Any:
        if value in {">", "|"}:
            return self._parse_block_scalar(indent)
        if value == "":
            if self._has_child(indent):
                return self._parse_child(indent)
            return None
        return self._parse_scalar(value)

    def _parse_child(self, indent: int) -> Any:
        self._skip_blank()
        if self.index >= len(self.lines):
            return None
        child_indent = self._indent(self.lines[self.index])
        if child_indent <= indent:
            return None
        return self._parse_block(child_indent)

    def _parse_block_scalar(self, indent: int) -> str:
        collected: list[str] = []
        while self.index < len(self.lines):
            line = self.lines[self.index]
            if line.strip() == "":
                collected.append("")
                self.index += 1
                continue
            current_indent = self._indent(line)
            if current_indent <= indent:
                break
            collected.append(line[current_indent:])
            self.index += 1
        return "\n".join(collected).strip()

    def _has_child(self, indent: int) -> bool:
        probe = self.index
        while probe < len(self.lines) and self.lines[probe].strip() == "":
            probe += 1
        return probe < len(self.lines) and self._indent(self.lines[probe]) > indent

    def _skip_blank(self) -> None:
        while self.index < len(self.lines):
            stripped = self.lines[self.index].strip()
            if stripped and not stripped.startswith("#"):
                break
            self.index += 1

    @staticmethod
    def _indent(line: str) -> int:
        return len(line) - len(line.lstrip(" "))

    @staticmethod
    def _strip_comment(text: str) -> str:
        in_single = False
        in_double = False
        escaped = False
        for idx, ch in enumerate(text):
            if in_double and ch == "\\" and not escaped:
                escaped = True
                continue
            if escaped:
                escaped = False
                continue
            if ch == "'" and not in_double:
                in_single = not in_single
            elif ch == '"' and not in_single:
                in_double = not in_double
            elif ch == "#" and not in_single and not in_double:
                if idx == 0 or text[idx - 1].isspace():
                    return text[:idx].rstrip()
        return text.rstrip()

    @staticmethod
    def _looks_like_key_value(text: str) -> bool:
        return re.match(r"^[A-Za-z0-9_.-]+\s*:", text) is not None

    @staticmethod
    def _split_key_value(text: str) -> tuple[str, str]:
        if ":" not in text:
            raise YAMLError(f"missing ':' in line: {text}")
        key, value = text.split(":", 1)
        key = key.strip()
        if not key:
            raise YAMLError(f"empty key in line: {text}")
        return key, value.strip()

    def _parse_scalar(self, value: str) -> Any:
        value = value.strip()
        if value.startswith("'") != value.endswith("'"):
            raise YAMLError("invalid single-quoted scalar")
        if value.startswith('"') != value.endswith('"'):
            raise YAMLError("invalid double-quoted scalar")
        if value == "[]":
            return []
        if value == "{}":
            return {}
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            if not inner:
                return []
            return [self._parse_scalar(part) for part in self._split_inline(inner)]
        if value.startswith('"') and value.endswith('"'):
            try:
                decoded = json.loads(value)
            except json.JSONDecodeError as error:
                raise YAMLError("invalid double-quoted scalar") from error
            if not isinstance(decoded, str):
                raise YAMLError("double-quoted scalar must be a string")
            return decoded
        if value.startswith("'") and value.endswith("'"):
            inner = value[1:-1]
            if "'" in inner.replace("''", ""):
                raise YAMLError("invalid single-quoted scalar")
            return inner.replace("''", "'")
        lowered = value.lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
        if lowered in {"null", "none", "~"}:
            return None
        if re.fullmatch(r"-?\d+", value):
            return int(value)
        if FLOAT_PATTERN.fullmatch(value):
            parsed = float(value)
            if not math.isfinite(parsed):
                raise YAMLError("non-finite decimal scalar")
            return parsed
        return value

    @staticmethod
    def _split_inline(text: str) -> list[str]:
        parts: list[str] = []
        current: list[str] = []
        in_single = False
        in_double = False
        for ch in text:
            if ch == "'" and not in_double:
                in_single = not in_single
            elif ch == '"' and not in_single:
                in_double = not in_double
            if ch == "," and not in_single and not in_double:
                parts.append("".join(current).strip())
                current = []
            else:
                current.append(ch)
        if in_single or in_double:
            raise YAMLError("unterminated quoted inline scalar")
        if current:
            parts.append("".join(current).strip())
        return parts
