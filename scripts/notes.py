"""Read local trip notes by explicit filters. No network or itinerary decisions."""
import argparse
import html
import json
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import urlsplit


WIKI = Path(__file__).resolve().parents[1] / "references" / "trip-wiki.json"
TOPICS = {"cos": "Cos 外景", "photo": "摄影", "travel": "旅行", "route": "路线"}
FIELDS = ("title", "author", "area", "source", "lesson", "use", "limit")


def _norm(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _tokens(values):
    if values is None:
        return set()
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set)) or not all(isinstance(t, str) for t in values):
        raise ValueError("关键词和编号请用文字或文字列表。")
    return {w for text in values for w in re.split(r"[\s,、]+", _norm(text)) if w}


def _records():
    rows = json.loads(WIKI.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list):
        raise ValueError("笔记目录格式有误。")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str)
                                                for k in ("id", "topic", "title", "url")):
            raise ValueError("笔记缺少编号、类别、标题或原文链接。")
        key = _norm(row["id"])
        link = urlsplit(row["url"])
        if (not key or key in seen or row["topic"] not in TOPICS or
                link.scheme not in ("https", "http") or not link.hostname or
                re.search(r"[\s<>]", row["url"])):
            raise ValueError("请核对笔记的编号、类别和原文链接。")
        seen.add(key)
    return rows


def lookup(topic=None, terms=None, ids=None, limit=5) -> list[dict]:
    """Filter by topic and exact IDs. Rank by distinct literal hits, then file order."""
    if topic is not None and (not isinstance(topic, str) or topic not in TOPICS):
        raise ValueError("类别可选 cos、photo、travel 或 route。")
    if type(limit) is not int or limit < 1:
        raise ValueError("返回条数须为正整数。")
    words, wanted = _tokens(terms), _tokens(ids)
    matches = []
    for row in _records():
        if topic and row["topic"] != topic:
            continue
        if wanted and _norm(row["id"]) not in wanted:
            continue
        text = _norm("\n".join(str(row.get(k) or "") for k in FIELDS))
        hits = sum(word in text for word in words)
        if words and not hits:
            continue
        matches.append((hits, row))
    matches.sort(key=lambda match: -match[0])
    return [row for _, row in matches[:limit]]


def _plain(text):
    escaped = html.escape(" ".join(str(text).split()), quote=False)
    return re.sub(r"([\\*_\[\]\x60])", r"\\\1", escaped)


def markdown(rows):
    if not rows:
        choices = " · ".join(f"{key} {name}" for key, name in TOPICS.items())
        return f"没有匹配的笔记，可换关键词或按类别查。\n\n{choices}"
    lines = []
    for row in rows:
        label = _plain(row["id"] + " · " + row["title"])
        lines.append(f"### [{label}](<{row['url']}>)")
        info = [TOPICS[row["topic"]], row.get("area"), row.get("author"), row.get("source")]
        lines.append(" · ".join(_plain(v) for v in info if v))
        for field, name in (("lesson", "经验"), ("use", "用法"), ("limit", "限制")):
            if row.get(field):
                lines.append(f"- **{name}**　{_plain(row[field])}")
        lines.append("")
    return "\n".join(lines).rstrip()


def main():
    parser = argparse.ArgumentParser(description="离线查川西旅行笔记和原文链接。")
    parser.add_argument("terms", nargs="*", help="按字面查找，多个关键词用空格分隔")
    parser.add_argument("--topic", choices=TOPICS, help="只看一个类别")
    parser.add_argument("--id", action="append", dest="ids", help="指定编号，可重复使用")
    parser.add_argument("--limit", type=int, default=5, help="最多返回几条，默认 5")
    parser.add_argument("--json", action="store_true", help="改用 UTF-8 JSON 输出")
    args = parser.parse_args()
    try:
        rows = lookup(args.topic, args.terms, args.ids, args.limit)
        payload = {"ok": True, "offline": True, "source": "trip-wiki",
                   "result": {"count": len(rows), "items": rows}}
        if not rows:
            payload["result"]["topics"] = TOPICS
        text = markdown(rows) if not args.json else json.dumps(payload, ensure_ascii=False)
    except (OSError, ValueError) as exc:
        reason = ("本地笔记不可用，请检查 references/trip-wiki.json。"
                  if isinstance(exc, (OSError, UnicodeError, json.JSONDecodeError)) else str(exc))
        payload = {"ok": False, "offline": True, "error": reason}
        text = json.dumps(payload, ensure_ascii=False) if args.json else reason
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
