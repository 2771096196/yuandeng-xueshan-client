"""Estimate driving legs between explicit registered station IDs or town names.

The bundled road graph defines the road endpoint of each stop. This module
does not geocode arbitrary text, issue requests, or verify road access.
"""
import argparse
from functools import lru_cache, partial
from heapq import heappop, heappush
import json
from math import asin, cos, isfinite, radians, sin, sqrt
from pathlib import Path
import re
import sys


_SKILL = Path(__file__).resolve().parent.parent
_FILES = (_SKILL / "references/travel-roads.json",
          _SKILL.parent.parent / "data/map/travel-roads.json")
_BASIS = ("按离线路网估算两个道路参考点之间的距离和车程，城区到参考点的路段另计。按道路等级和标注限速估时，选用时较短的路。"
          "时间范围按估计值的 90%–125% 向两端取整到 5 分钟。未计停车、拥堵、临时封路、换乘和步行。"
          "出发前另查导航和当日管制。")
_INVALID = (OSError, ValueError, TypeError, OverflowError, IndexError, AttributeError, KeyError)


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high and isfinite(value)


def _coord(point):
    return (isinstance(point, list) and len(point) == 2
            and _number(point[0], -180, 180) and _number(point[1], -90, 90))


def _point(key, raw, nodes):
    mode = raw["mode"]
    node = raw.get("node")
    gap = raw.get("gap_m")
    if mode not in ("access", "nearby", "missing"):
        raise ValueError("invalid stop mode")
    if mode == "missing":
        node = None
    if node is not None and (type(node) is not int or not 0 <= node < len(nodes)):
        raise ValueError("invalid stop node")
    if node is None:
        mode = "missing"
    lon, lat = raw.get("lon"), raw.get("lat")
    road_lon, road_lat = nodes[node] if node is not None else (None, None)
    return {
        "id": key, "label": raw.get("label") or key, "name": raw.get("name") or None,
        "mode": mode, "gap_m": gap if _number(gap, 0, 40000000) else None,
        "lon": lon if _number(lon, -180, 180) else None, "lat": lat if _number(lat, -90, 90) else None,
        "road_lon": road_lon, "road_lat": road_lat,
    }, node


@lru_cache(maxsize=1)
def _read(path, mtime_ns, size):
    # Revision keys invalidate the cache on replacement. Discard render-only
    # geometry after loading the graph, keeping the CLI and web worker small.
    data = json.loads(path.read_bytes())
    if type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("invalid graph version")
    nodes = data["nodes"]
    if (not isinstance(nodes, list) or not nodes or not all(map(_coord, nodes))
            or not isinstance(data["edges"], list) or not data["edges"]):
        raise ValueError("empty graph")
    adjacency = [[] for _ in nodes]
    for edge in data["edges"]:
        a, b, metres, oneway, name, shape, seconds = edge
        if (not all(type(n) is int and 0 <= n < len(nodes) for n in (a, b))
                or type(oneway) is not int or oneway not in (0, 1)
                or any(type(n) is not int or n <= 0 for n in (metres, seconds))):
            raise ValueError("invalid edge")
        if (not isinstance(shape, list) or len(shape)<2 or not all(map(_coord,shape))
                or any(abs(x-y)>=0.00002 for i,j in ((a,0),(b,-1)) for x,y in zip(nodes[i],shape[j]))):
            raise ValueError("invalid road geometry")
        name = name.strip() if isinstance(name, str) and len(name) <= 72 and name.isprintable() else ""
        adjacency[a].append((b, seconds, metres, name))
        if not oneway:
            adjacency[b].append((a, seconds, metres, name))
    stops = {}
    for group in ("sites", "towns"):
        for key, raw in data[group].items():
            if not key or key in stops:
                raise ValueError("ambiguous stop")
            stops[key] = _point(key, raw, nodes)
    meta = {k: data.get(k) for k in ("as_of", "source", "attribution", "license")}
    # Scope the pair cache to this exact graph revision. A reverse lookup is
    # independent: an outbound leg may have used a one-way road.
    shortest = lru_cache(maxsize=512)(partial(_shortest, adjacency))
    return shortest, stops, tuple(data["towns"]), meta


def _graph():
    for path in _FILES:
        try:
            st = path.stat()
        except FileNotFoundError:
            continue
        return _read(path, st.st_mtime_ns, st.st_size)
    raise FileNotFoundError("travel-roads.json")


def places():
    """Return exact town names, without guessing alternatives if data is absent."""
    try:
        return list(_graph()[2])
    except _INVALID:
        return []


def _major_roads(previous, origin, target):
    # Rank by signed highway and travelled length, then restore traversal order.
    reverse = []
    while target != origin:
        target, metres, name = previous[target]
        if name:
            reverse.append((name, metres))
    lengths = {}
    for name, metres in reversed(reverse):
        lengths[name] = lengths.get(name, 0) + metres
    def priority(name):
        numbered = re.search(r"[GS]\s*\d{1,4}|国道|省道|高速", name, re.I)
        return (not numbered, -lengths[name])
    keep = set(sorted(lengths, key=priority)[:5])
    return [name for name in lengths if name in keep]


def _shortest(graph, origin, target):
    # Match the map's lexicographic cost: elapsed seconds, then metres.
    # Distance, time and road labels always describe the same directed path.
    queue = [(0, 0, origin)]
    best = {origin: (0, 0)}
    previous = {}
    while queue:
        seconds, metres, node = heappop(queue)
        if best[node] != (seconds, metres):
            continue
        if node == target:
            return (seconds, metres), _major_roads(previous, origin, target)
        for nxt, cost, length, name in graph[node]:
            candidate = (seconds + cost, metres + length)
            if nxt not in best or candidate < best[nxt]:
                best[nxt] = candidate
                previous[nxt] = node, length, name
                heappush(queue, (*candidate, nxt))
    return None, []


def _minutes_label(window):
    """Keep a rounded zero lower bound from suggesting a zero-minute drive."""
    if window is None:
        return None
    low, high = window
    if high == 0:
        return "同一公路接入点"
    if low == 0:
        return f"{high} 分钟内"
    if high < 60:
        return f"{low}–{high} 分钟"

    def duration(n):
        h, m = divmod(n, 60)
        return (f"{h}小时" if h else "") + (f"{m}分" if m else "")
    return duration(low) + "–" + duration(high)


def _measures(cost, prefix=""):
    seconds, metres = cost or (None, None)
    # 90–125% of nominal driving time, rounded out to five-minute boundaries.
    # Round only after adding the whole path, including for itinerary totals.
    window = [(seconds * 9 // 3000) * 5, ((seconds + 239) // 240) * 5] if cost else None
    return {prefix+"metres": metres, prefix+"km": metres / 1000 if cost else None,
            prefix+"seconds": seconds, prefix+"minutes": (seconds + 30) // 60 if cost else None,
            prefix+"minutes_range": window, prefix+"minutes_label": _minutes_label(window)}


def _excessive_detour(a, b, metres):
    """Reject suspicious detours; direct distance is never a travel estimate."""
    if metres <= 60000:
        return False
    lat1, lat2 = radians(a["road_lat"]), radians(b["road_lat"])
    dlon = radians(b["road_lon"] - a["road_lon"])
    h = sin((lat2 - lat1) / 2)**2 + cos(lat1) * cos(lat2) * sin(dlon / 2)**2
    direct = 2 * 6371000 * asin(sqrt(min(1, h)))
    return metres > direct * 3.3


def _fail(code, **fields):
    return dict(ok=False, error=code, legs=[], **_measures(None, "total_"), **fields)


def lookup(stops: list[str]):
    """Return ordered road legs. A missing leg invalidates the whole-trip total."""
    if (type(stops) is not list or not 2 <= len(stops) <= 12
            or any(type(key) is not str or not 1 <= len(key) <= 80 for key in stops)):
        return _fail("invalid_stops")
    try:
        shortest, catalogue, _, meta = _graph()
    except FileNotFoundError:
        return _fail("road_graph_unavailable")
    except _INVALID:
        return _fail("invalid_road_graph")
    unknown = [i for i, key in enumerate(stops) if key not in catalogue]
    if unknown:
        return _fail("unknown_stop", indices=unknown)
    results = []
    for left, right in zip(stops, stops[1:]):
        a, origin = catalogue[left]
        b, target = catalogue[right]
        missing = origin is None or target is None
        cost, names = (None, []) if missing else shortest(origin, target)
        detour = cost is not None and _excessive_detour(a, b, cost[1])
        if detour:
            cost, names = None, []
        leg = {"from": left, "to": right, "ok": cost is not None, **_measures(cost), "via": list(names),
               "access": list(dict.fromkeys(p["id"] for p in (a, b) if p["mode"] == "access"))}
        if detour:
            leg.update(error="incomplete_graph", note="路网暂不完整，无法可靠估算这段的里程和车程。")
        elif cost is None:
            leg["error"] = "no_road_access" if missing else "disconnected"
        elif origin == target:
            leg["same_road_point"] = True
        results.append(leg)
    complete = all(leg["ok"] for leg in results)
    totals = (sum(leg["seconds"] for leg in results), sum(leg["metres"] for leg in results)) if complete else None
    output = dict(ok=complete, stops=[dict(catalogue[k][0]) for k in stops], legs=results,
                  basis=_BASIS, **_measures(totals, "total_"), **meta)
    if not complete:
        output["error"] = "incomplete_route"
    return output


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid arguments")


def main(argv=None):
    parser = _Parser(description="用随包路网估算车程，不能用于导航。", allow_abbrev=False)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--places", action="store_true", help="列出可用的城镇名")
    group.add_argument("--stops", nargs="+", help="按行程顺序输入 2 到 12 个机位 ID 或城镇名")
    try:
        args = parser.parse_args(argv)
    except ValueError:
        result = _fail("invalid_arguments")
    else:
        try:
            result = {"ok": True, "places": list(_graph()[2])} if args.places else lookup(args.stops)
        except FileNotFoundError:
            result = _fail("road_graph_unavailable")
        except _INVALID:
            result = _fail("invalid_road_graph")
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, allow_nan=False)+"\n").encode("utf-8"))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
