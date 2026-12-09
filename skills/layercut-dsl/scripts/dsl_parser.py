#!/usr/bin/env python3
"""
dsl_parser.py (v1.1.3): Zero-dependency YAML & JSON storyboard loader for LayerCut DSL.
Uses PyYAML automatically if installed; otherwise uses a clean built-in parser
supporting nested mappings, sequences, inline arrays [a, b], quoted strings,
booleans, numbers, null, and # comments.
"""

import json
import re
from pathlib import Path
from typing import Any


def _strip_inline_comment(line: str) -> str:
    in_single = False
    in_double = False
    escape = False
    for i, ch in enumerate(line):
        if escape:
            escape = False
            continue
        if ch == "\\" and in_double:
            escape = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if i == 0 or line[i - 1].isspace():
                return line[:i].rstrip()
    return line.rstrip()


def _split_inline_items(inner: str) -> list[str]:
    items: list[str] = []
    cur: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    escape = False
    for ch in inner:
        if escape:
            cur.append(ch)
            escape = False
            continue
        if ch == "\\" and in_double:
            cur.append(ch)
            escape = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            cur.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            cur.append(ch)
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
                cur.append(ch)
            elif ch in "]}":
                depth -= 1
                cur.append(ch)
            elif ch == "," and depth == 0:
                items.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        items.append(tail)
    return items


def _parse_scalar(raw: str) -> Any:
    s = raw.strip()
    if s == "" or s in ("null", "Null", "NULL", "~"):
        return None
    # YAML 1.1 booleans, aligned with PyYAML's safe_load resolution
    if s in ("true", "True", "TRUE", "yes", "Yes", "YES", "on", "On", "ON"):
        return True
    if s in ("false", "False", "FALSE", "no", "No", "NO", "off", "Off", "OFF"):
        return False
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        if s.startswith('"'):
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                return s[1:-1]
        return s[1:-1].replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(it) for it in _split_inline_items(inner)]
    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        if not inner:
            return {}
        out: dict[str, Any] = {}
        for pair in _split_inline_items(inner):
            k, v = _split_key_value(pair, tight=True)
            out[k] = _parse_scalar(v)
        return out
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?", s):
        return float(s)
    return s


def _split_key_value(text: str, tight: bool = False) -> tuple[str, str]:
    in_single = False
    in_double = False
    for i, ch in enumerate(text):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            # Block mappings require ": " (or end of line); inline flow
            # mappings such as {a: 1} also accept a tight "a:1" split.
            if i + 1 == len(text) or text[i + 1].isspace() or tight:
                key = text[:i].strip().strip("'\"")
                val = text[i + 1:].strip()
                return key, val
    raise ValueError(f"Invalid YAML key-value line: {text!r}")


def _is_key_value(text: str) -> bool:
    in_single = False
    in_double = False
    for i, ch in enumerate(text):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if i + 1 == len(text) or text[i + 1].isspace():
                return True
    return False


def parse_yaml_stdlib(text: str) -> Any:
    """Parse standard declarative YAML (nested dicts, lists, inline arrays/dicts, scalars)."""
    tokens: list[tuple[int, str, int]] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        if "\t" in raw_line[:len(raw_line) - len(raw_line.lstrip())]:
            raise ValueError(f"Line {lineno}: Tabs are not allowed for YAML indentation; use spaces.")
        cleaned = _strip_inline_comment(raw_line)
        if not cleaned.strip() or cleaned.strip() in ("---", "..."):
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        tokens.append((indent, cleaned.lstrip(" "), lineno))

    if not tokens:
        return {}

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        if idx >= len(tokens):
            return None, idx
        first_indent, first_content, _ = tokens[idx]
        if first_content.startswith("- ") or first_content == "-":
            return parse_seq(idx, first_indent)
        return parse_map(idx, first_indent)

    def parse_seq(idx: int, seq_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        while idx < len(tokens):
            indent, content, lineno = tokens[idx]
            if indent < seq_indent:
                break
            if indent > seq_indent or not (content.startswith("- ") or content == "-"):
                break
            rest = content[2:].strip() if content.startswith("- ") else ""
            idx += 1
            if not rest:
                if idx < len(tokens) and tokens[idx][0] > seq_indent:
                    val, idx = parse_block(idx, tokens[idx][0])
                    items.append(val)
                else:
                    items.append(None)
            elif _is_key_value(rest):
                # Inline map item starting on the "- key: val" line
                item_map: dict[str, Any] = {}
                k, v = _split_key_value(rest)
                key_indent = seq_indent + 2
                if v != "":
                    item_map[k] = _parse_scalar(v)
                else:
                    if idx < len(tokens) and tokens[idx][0] > key_indent:
                        sub_val, idx = parse_block(idx, tokens[idx][0])
                        item_map[k] = sub_val
                    else:
                        item_map[k] = None
                # Parse sibling keys belonging to this list item map
                while idx < len(tokens) and tokens[idx][0] >= key_indent:
                    c_ind, c_txt, _ = tokens[idx]
                    if c_ind > key_indent:
                        raise ValueError(f"Line {tokens[idx][2]}: Unexpected indentation inside list mapping.")
                    if c_txt.startswith("- ") or c_txt == "-":
                        break
                    sk, sv = _split_key_value(c_txt)
                    idx += 1
                    if sv != "":
                        item_map[sk] = _parse_scalar(sv)
                    else:
                        if idx < len(tokens) and tokens[idx][0] > key_indent:
                            sub_val, idx = parse_block(idx, tokens[idx][0])
                            item_map[sk] = sub_val
                        else:
                            item_map[sk] = None
                items.append(item_map)
            else:
                items.append(_parse_scalar(rest))
        return items, idx

    def parse_map(idx: int, map_indent: int) -> tuple[dict[str, Any], int]:
        mapping: dict[str, Any] = {}
        while idx < len(tokens):
            indent, content, lineno = tokens[idx]
            if indent < map_indent:
                break
            if indent > map_indent:
                raise ValueError(f"Line {lineno}: Unexpected indentation ({indent} > {map_indent}).")
            if content.startswith("- ") or content == "-":
                break
            k, v = _split_key_value(content)
            idx += 1
            if v != "":
                mapping[k] = _parse_scalar(v)
            else:
                if idx < len(tokens) and tokens[idx][0] > map_indent:
                    sub_val, idx = parse_block(idx, tokens[idx][0])
                    mapping[k] = sub_val
                else:
                    mapping[k] = None
        return mapping, idx

    result, end_idx = parse_block(0, tokens[0][0])
    if end_idx < len(tokens):
        raise ValueError(
            f"Line {tokens[end_idx][2]}: Unable to parse the remaining content "
            f"({tokens[end_idx][1]!r}); check indentation and structure."
        )
    return result


def load_dsl_file(path: Path) -> dict[str, Any]:
    """Load a LayerCut DSL storyboard from .yaml, .yml, or .json."""
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
    else:
        try:
            import yaml  # type: ignore
            data = yaml.safe_load(raw)
        except ImportError:
            data = parse_yaml_stdlib(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Storyboard root in '{path}' must be a YAML/JSON mapping/object.")
    return data


_YAML_RESERVED_WORDS = {"true", "false", "null", "yes", "no", "on", "off", "y", "n", "~"}
_YAML_PLAIN_FORBIDDEN_FIRST = "-?:,[]{}#&*!|>'\"%@`"


def _needs_yaml_quote(s: str) -> bool:
    """True when a plain (unquoted) YAML scalar would not round-trip safely."""
    if s == "" or s != s.strip():
        return True
    if s.lower() in _YAML_RESERVED_WORDS:
        return True
    if s[0] in _YAML_PLAIN_FORBIDDEN_FIRST:
        return True
    if s[-1] == ":" or s.startswith("'") or s.endswith("'"):
        return True
    if ": " in s or " #" in s or any(ch in s for ch in ("[", "]", "{", "}", ",", "\n", "\t", '"')):
        return True
    # Numeric-looking strings must stay strings on re-parse
    if re.fullmatch(r"-?\d+", s) or re.fullmatch(r"-?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?", s):
        return True
    return False


def dump_yaml_stdlib(obj: Any, indent: int = 0) -> str:
    """Serialize a Python dict/list cleanly to human-friendly YAML without PyYAML."""
    sp = " " * indent

    def fmt_scalar(v: Any) -> str:
        if v is None:
            return "null"
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return str(v)
        s = str(v)
        if _needs_yaml_quote(s):
            return json.dumps(s, ensure_ascii=False)
        return s

    if isinstance(obj, dict):
        lines = []
        for k, v in obj.items():
            if isinstance(v, list) and all(not isinstance(x, (dict, list)) for x in v):
                inline = "[" + ", ".join(fmt_scalar(x) for x in v) + "]"
                lines.append(f"{sp}{k}: {inline}")
            elif isinstance(v, (dict, list)) and v:
                lines.append(f"{sp}{k}:")
                lines.append(dump_yaml_stdlib(v, indent + 2))
            elif isinstance(v, list):
                lines.append(f"{sp}{k}: []")
            elif isinstance(v, dict):
                lines.append(f"{sp}{k}: {{}}")
            else:
                lines.append(f"{sp}{k}: {fmt_scalar(v)}")
        return "\n".join(lines)

    def emit_map_entry(lines: list[str], prefix: str, k: Any, v: Any) -> None:
        """Append one `key: value` line (or block) for a mapping inside a list.

        Empty containers must be emitted as `{}` / `[]`: routing them
        through fmt_scalar would quote them into the *strings* "{}" / "[]"
        and corrupt the value on re-parse.
        """
        if isinstance(v, list) and all(not isinstance(x, (dict, list)) for x in v):
            inline = "[" + ", ".join(fmt_scalar(x) for x in v) + "]"
            lines.append(f"{prefix}{k}: {inline}")
        elif isinstance(v, (dict, list)) and v:
            lines.append(f"{prefix}{k}:")
            lines.append(dump_yaml_stdlib(v, indent + 4))
        elif isinstance(v, list):
            lines.append(f"{prefix}{k}: []")
        elif isinstance(v, dict):
            lines.append(f"{prefix}{k}: {{}}")
        else:
            lines.append(f"{prefix}{k}: {fmt_scalar(v)}")

    if isinstance(obj, list):
        lines = []
        for item in obj:
            if isinstance(item, dict) and item:
                keys = list(item.keys())
                emit_map_entry(lines, f"{sp}- ", keys[0], item[keys[0]])
                for k in keys[1:]:
                    emit_map_entry(lines, f"{sp}  ", k, item[k])
            elif isinstance(item, dict):
                lines.append(f"{sp}- {{}}")
            elif isinstance(item, list) and not item:
                lines.append(f"{sp}- []")
            elif isinstance(item, list):
                # Nested list: emit a bare "-" and recurse one level
                # deeper. Routing it through fmt_scalar would stringify
                # it into a quoted "[1, 2]" and corrupt the value on
                # re-parse (round-5 audit).
                lines.append(f"{sp}-")
                lines.append(dump_yaml_stdlib(item, indent + 2))
            else:
                lines.append(f"{sp}- {fmt_scalar(item)}")
        return "\n".join(lines)

    return f"{sp}{fmt_scalar(obj)}"
