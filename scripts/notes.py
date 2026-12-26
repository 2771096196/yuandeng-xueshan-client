"""Read local trip notes by explicit filters. No network or itinerary decisions."""
import argparse
import html
import json
from pathlib import Path
import re
import sys
import unicodedata


WIKI = Path(__file__).resolve().parents[1] / "references" / "trip-wiki.json"
TOPICS = {"cos": "Cos 外景", "photo": "摄影", "travel": "旅行", "route": "路线"}
FIELDS = ("title", "area", "lesson", "use", "limit")
RECORD = ("id", "topic", *FIELDS)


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
        if (not isinstance(row, dict) or set(row) != set(RECORD) or
                not all(isinstance(row.get(k), str) and row[k].strip() and
                        not re.search(r"(?:https?://|www\.|\]\(|javascript:)", row[k], re.I)
                        for k in RECORD)):
            raise ValueError("请检查攻略的地点、主题、建议和适用条件。")
        key = _norm(row["id"])
        if key in seen or row["topic"] not in TOPICS:
            raise ValueError("请核对攻略的编号和类别。")
        seen.add(key)
    return rows


def _label(text):
    return " ".join(_norm(text).split())


def _station_order(name):
    """Use reviewed links only for a single, unambiguous station label.

    Keep the index beside the selected wiki. Standalone/custom note libraries
    without an index retain the original literal search.
    """
    try:
        index = json.loads(WIKI.with_name("place-index.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    places = index.get("places") if isinstance(index, dict) else None
    if not isinstance(places, dict):
        return {}
    selected = None
    for place in places.values():
        if not isinstance(place, dict) or not isinstance(place.get("aliases", []), list):
            continue
        candidates = [place.get("name"), *place.get("aliases", [])]
        if any(isinstance(s, str) and _label(s) == name for s in candidates):
            if selected is not None:
                return {}
            selected = place
    ids = selected.get("wiki_ids") if selected else None
    if not isinstance(ids, list) or not all(isinstance(key, str) for key in ids):
        return {}
    return {key: rank for rank, key in enumerate(dict.fromkeys(map(_norm, ids)))}


def lookup(topic=None, terms=None, ids=None, limit=5) -> list[dict]:
    """Prefer a named stop's notes, otherwise rank by distinct hits then file order."""
    if topic is not None and (not isinstance(topic, str) or topic not in TOPICS):
        raise ValueError("类别可选 cos、photo、travel 或 route。")
    if type(limit) is not int or limit < 1:
        raise ValueError("返回条数须为正整数。")
    words, wanted = _tokens(terms), _tokens(ids)
    preferred = {}
    if words and not wanted:
        values = [terms] if isinstance(terms, str) else terms
        phrases = {_label(t) for t in values if t.strip()}
        if len(phrases) == 1:
            preferred = _station_order(next(iter(phrases)))
            if preferred:
                # A middle dot inside a station label isn't another keyword.
                words = phrases
    matches = []
    for row in _records():
        if topic and row["topic"] != topic:
            continue
        key = _norm(row["id"])
        if wanted and key not in wanted:
            continue
        text = _norm("\n".join(str(row.get(k) or "") for k in FIELDS))
        hits = sum(word in text for word in words)
        if words and not hits and key not in preferred:
            continue
        matches.append((preferred.get(key, len(preferred)), -hits, row))
    matches.sort(key=lambda match: match[:2])
    return [row for _, _, row in matches[:limit]]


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
        lines.append(f"### {label}")
        info = [TOPICS[row["topic"]], row["area"]]
        lines.append(" · ".join(_plain(v) for v in info if v))
        for field, name in (("lesson", "经验"), ("use", "建议"), ("limit", "注意")):
            if row.get(field):
                lines.append(f"- **{name}**　{_plain(row[field])}")
        lines.append("")
    return "\n".join(lines).rstrip()


def main():
    parser = argparse.ArgumentParser(description="按地点、拍摄目标或出行方式离线查川西攻略。")
    parser.add_argument("terms", nargs="*", help="单个地名优先查本站笔记。多个关键词用空格分隔，含空格的完整地名加引号")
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
