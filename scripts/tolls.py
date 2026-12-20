"""Offline one-way passenger-car budgets for explicitly supplied road legs."""
import json
from math import isfinite
from pathlib import Path
import re
from unicodedata import normalize


_FILE = Path(__file__).resolve().parent.parent / "references" / "road-tolls.json"


def _key(name):
    value = "".join(normalize("NFKC", name).split()).casefold()
    if "://" in value or "www." in value:
        raise ValueError("请填写路线中的地名。")
    return value


def _routes(data):
    """Index quoted pairs. Intermediate stops can be omitted but not reordered."""
    pairs = {}
    for row in data["routes"]:
        path = row["stops"]
        # Different destinations can use the same exit. An extension never
        # creates a price for just the local part beyond the toll station.
        variants = [path]
        for tail in row.get("tails", []):
            variants.extend(path + tail[:n] for n in range(1, len(tail) + 1))
        for variant in variants:
            for start in [variant[0], *row.get("starts", [])]:
                for end in [variant[-1], *row.get("ends", [])]:
                    middle = variant[1:-1]
                    pairs.setdefault((start, end), []).append((row, middle, False))
                    pairs.setdefault((end, start), []).append((row, middle[::-1], True))
    return pairs


def _match(pairs, stops):
    for row, via, reverse in pairs.get((stops[0], stops[-1]), ()):
        if row.get("require_any") and not set(row["require_any"]).intersection(stops):
            continue
        remaining = iter(via)
        if all(stop in remaining for stop in stops[1:-1]):
            return row, reverse
    return None


def _quote_item(row, reverse, names, vehicles):
    entry, exit_ = row["entry"], row["exit"]
    if reverse:
        entry, exit_ = exit_, entry
    # The old catalogue stored publisher names beside fare descriptions.
    # Keep its route and amounts without exposing its attribution metadata.
    note = row["note"] if row.get("basis") else "历史参考价，请核对实际出入口和费用。"
    if names[0 if reverse else -1] != row["stops"][-1] and row.get("tails"):
        note = f"只计{entry}至{exit_}。{note}"
    if reverse:
        note += "反方向按同一段费用估算。"
    return {
        "from": names[0], "to": names[-1], "via": names[1:-1],
        "entry": entry, "exit": exit_, "roads": row["roads"],
        "low": row["low"] * vehicles, "high": row["high"] * vehicles,
        "per_vehicle_low": row["low"], "per_vehicle_high": row["high"],
        "basis": row.get("basis") or "历史通行费参考", "note": note,
        "reference_dates": row.get("reference_dates", []),
    }


def quote_tolls(legs, vehicles=1, day=None):
    """Return group totals for known highway legs only, with explicit gaps.

    A continuous run through a sequence of quoted waypoints gets one fare.
    A turnaround or disconnected departure starts a new one-way run.
    The itinerary start date alone cannot determine a toll exit time.
    """
    if type(vehicles) is not int or not 1 <= vehicles <= 100:
        raise ValueError("请填写实际用车数。")
    if not isinstance(legs, (tuple, list)) or any(
            not isinstance(leg, (tuple, list)) or len(leg) != 2
            or not all(isinstance(s, str) and s.strip() for s in leg) for leg in legs):
        raise ValueError("每段高速需要起点和终点。")
    result = {
        "day": str(day) if day is not None else None, "vehicles": vehicles,
        "low": None, "high": None, "items": [], "unknown": [],
    }
    if day is not None:
        _key(str(day))
    try:
        data = json.loads(_FILE.read_bytes())
    except (OSError, ValueError):
        result["unknown"] = ["缺高速费参考资料，请按导航显示的金额补充。"]
        return result
    try:
        # A missing fare or route is an incomplete catalogue, never a zero
        # toll or a reason to substitute a shorter route without saying so.
        for row in data["routes"]:
            if (not all(type(row[k]) in (int, float) and isfinite(row[k]) for k in ("low","high"))
                    or not 0 <= row["low"] <= row["high"] or len(row["stops"]) < 2
                    or not all(isinstance(row[k], str) and row[k].strip() for k in ("entry","exit","roads","note"))
                    or not all(re.fullmatch(r"\d{4}(?:-\d{2}){0,2}", dt) for dt in row.get("reference_dates", []))):
                raise ValueError("incomplete toll quote")
        aliases = {_key(label): name for name, labels in data["aliases"].items()
                   for label in [name, *labels]}
        pairs = _routes(data)
        result.update(currency=data["currency"], vehicle_class=data["class"],
                      checked=data["checked"], note=data["note"])
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError):
        result["unknown"] = ["高速费资料不完整，请按导航显示的金额补充。"]
        return result
    normalized = [tuple(aliases.get(_key(s), s.strip()) for s in leg) for leg in legs]
    i = 0
    while i < len(normalized):
        # Stop at a discontinuity or turn. With distinct stops the scan is
        # bounded by the size of the route catalogue, not the trip duration.
        chain = [normalized[i][0]]
        best = None
        for j in range(i, len(normalized)):
            start, end = normalized[j]
            if start != chain[-1] or end not in data["aliases"]:
                break
            # A town and the lookout in that town may share the same exit.
            if end != start:
                if end in chain:
                    break
                chain.append(end)
            match = _match(pairs, chain)
            if match:
                best = (j, chain.copy(), *match)
        if best is None:
            start, end = normalized[i]
            result["unknown"].append(f"{start}到{end}的过路费未计")
            i += 1
            continue
        j, names, row, reverse = best
        result["items"].append(_quote_item(row, reverse, names, vehicles))
        i = j + 1
    if result["items"]:
        for key in ("low", "high"):
            result[key] = sum(item[key] for item in result["items"])
    public = json.dumps(result, ensure_ascii=False).casefold()
    if "://" in public or "www." in public:
        raise ValueError("高速费资料格式有误，请核对本地价格表。")
    return result
