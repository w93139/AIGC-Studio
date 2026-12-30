"""Read-only, local source index. References are text, never file or tool requests."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import re
import unicodedata

from . import local_index, techniques
from .local_index import text as _text


LOCAL = Path(__file__).resolve().parents[1] / "local" / "methods.json"
MAX_BYTES = 2 * 1024 * 1024
FIELDS = {"id": 32, "category": 32, "title": 150, "action": 32, "usage": 800, "reason": 800}
FILTERS = {"query": 150, "category": 32, "action": 32}


def _source(value):
    if not _text(value, 400):
        return False
    match = re.fullmatch(r"([\w./-]+):([1-9]\d{0,7})(?:-([1-9]\d{0,7}))?", value)
    return bool(match and all(part not in {"", ".", ".."} for part in match[1].split("/"))
                and int(match[2]) <= int(match[3] or match[2]))


def _read():
    return validate(local_index.parse(local_index.read(LOCAL, MAX_BYTES)))


def validate(data):
    """Validate a parsed, self-contained index. No paths are dereferenced."""
    if (not isinstance(data, dict) or set(data) != {"schema", "label", "items"}
            or type(data["schema"]) is not int or data["schema"] != 1 or not _text(data["label"], 80)
            or not isinstance(data["items"], list) or not 0 < len(data["items"]) <= 2000):
        raise ValueError()
    seen = set()
    for item in data["items"]:
        if (not isinstance(item, dict) or set(item) != set(FIELDS) | {"checks", "sources"}
                or not all(_text(item[k], limit) for k, limit in FIELDS.items())
                or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", item["id"])
                or item["id"].casefold() in seen):
            raise ValueError()
        seen.add(item["id"].casefold())
        sources, checks = item["sources"], item["checks"]
        if (not isinstance(sources, list) or not 1 <= len(sources) <= 40
                or not all(map(_source, sources)) or len(set(sources)) != len(sources)
                or not isinstance(checks, list) or len(checks) > 100
                or not all(isinstance(k, str) and re.fullmatch(r"(image|video|motion|example)-[0-9]{3,5}", k)
                           for k in checks) or len(set(checks)) != len(checks)):
            raise ValueError()
    return data["label"], data["items"]


def _norm(text):
    return unicodedata.normalize("NFKC", text).casefold()


def search(query: dict):
    """Filter local entries. Totals always describe the unfiltered collection."""
    if (not isinstance(query, dict) or set(query) - set(FILTERS)
            or any(not isinstance(v, str) or len(v) > FILTERS[k]
                   or (v.strip() and not _text(v, FILTERS[k])) for k, v in query.items())):
        raise ValueError("请检查关键词、资料类别或处理建议")
    status = "ready"
    label, rows = "", []
    try:
        label, rows = _read()
    except FileNotFoundError:
        status = "missing"
    except (OSError, ValueError, RecursionError, OverflowError, AttributeError):
        status = "invalid"

    # The index remains readable if its separate checklist is missing.
    titles = {x["id"]: x["title"] for x in techniques.get()[0] if _text(x["title"], 450)} if rows else {}
    words = _norm(query.get("query", "")).split()
    filters = {k: _norm(query[k].strip()) for k in ("category", "action") if query.get(k, "").strip()}

    def matches(item):
        if any(_norm(item[k]) != v for k, v in filters.items()):
            return False
        values = [item[k] for k in FIELDS] + item["sources"] + item["checks"]
        values.extend(titles.get(k, "") for k in item["checks"])
        text = _norm(" ".join(values))
        return all(w in text for w in words)

    items = [x for x in rows if matches(x)]
    return dict(status=status, label=label, total=len(rows), matched=len(items),
                categories=dict(Counter(x["category"] for x in rows)),
                actions=dict(Counter(x["action"] for x in rows)), items=items,
                checkTitles={k: titles[k] for x in items for k in x["checks"] if k in titles})
