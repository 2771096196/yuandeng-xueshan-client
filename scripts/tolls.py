"""Offline one-way passenger-car budgets for explicitly supplied road legs."""
import json
from datetime import date
from math import isfinite
from pathlib import Path
import re
from unicodedata import normalize


_FILE = Path(__file__).resolve().parent.parent / "references" / "road-tolls.json"


def _key(name):
    value = "".join(normalize("NFKC", name).split()).casefold()
    if "://" in value or "www." in value:
        raise ValueError("请填写路线中的地名。")
    if "车牌" in value or re.search(r"[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼][a-z][a-z0-9]{5,6}", re.sub(r"[·.-]", "", value)):
        raise ValueError("估算高速费只需地名和车辆数，不用填写车牌。")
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
            starts = dict.fromkeys([variant[0], *row.get("starts", []), row["entry"]])
            ends = dict.fromkeys([variant[-1], *row.get("ends", [])])
            if variant == path:
                ends[row["exit"]] = None
            for start in starts:
                for end in ends:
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
        try:
            visit = date.fromisoformat(str(day))
        except ValueError:
            visit = None
        if visit is None or visit.isoformat() != str(day):
            raise ValueError("日期请按 YYYY-MM-DD 填写。")
    if not legs:
        result["unknown"] = ["请补充高速起点和终点。"]
        return result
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
        aliases = {}
        for name, labels in data["aliases"].items():
            for label in [name, *labels]:
                if aliases.setdefault(_key(label), name) != name:
                    raise ValueError("ambiguous toll station")
        # Keep named highway entrances distinct. The two Chengdu entrances
        # do not justify using one another's fares.
        for row in data["routes"]:
            for name in (row["entry"], row["exit"]):
                aliases.setdefault(_key(name), name)
        covered = set(aliases.values())
        pairs = _routes(data)
        result.update(currency=data["currency"], vehicle_class=data["class"],
                      checked=data["checked"], note=data["note"])
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError):
        result["unknown"] = ["高速费资料不完整，请按导航显示的金额补充。"]
        return result
    normalized = [tuple(aliases.get(_key(s), s.strip()) for s in leg) for leg in legs]
    # Resolve display names for uncovered points only. They must never
    # extend a known toll corridor or cause a guessed local toll.
    places = None
    def display(stop):
        nonlocal places
        if stop in covered:
            return stop
        if places is None:
            try:
                places = json.loads(_FILE.with_name("place-index.json").read_bytes())["places"]
            except (OSError, ValueError, TypeError, KeyError):
                places = {}
        info = places.get(_key(stop)) if isinstance(places, dict) else None
        return (info.get("name") or stop) if isinstance(info, dict) else stop
    i = 0
    while i < len(normalized):
        # Stop at a discontinuity or turn. With distinct stops the scan is
        # bounded by the size of the route catalogue, not the trip duration.
        chain = [normalized[i][0]]
        best = None
        for j in range(i, len(normalized)):
            start, end = normalized[j]
            if start != chain[-1] or end not in covered:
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
            result["unknown"].append(f"{display(start)}到{display(end)}的过路费未计")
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
