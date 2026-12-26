"""Estimate driving legs between explicit registered station IDs or town names.

The bundled road graph defines the road endpoint of each stop. This module
does not geocode arbitrary text, issue requests, or verify road access.
"""
import argparse
from datetime import date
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
_DETOUR_NOTE = "已收录的路线可能绕远，直达里程和车程待核。可指定途经点分段重算。"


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
    meta = {k: data.get(k) for k in ("as_of", "attribution", "license")}
    # Scope the pair cache to this exact graph revision. A reverse lookup is
    # independent: an outbound leg may have used a one-way road.
    shortest = lru_cache(maxsize=512)(partial(_shortest, adjacency))
    reverse = [[] for _ in nodes]
    for u, edges in enumerate(adjacency):
        for v, seconds, metres, name in edges:
            reverse[v].append((u, seconds, metres, name))
    anchors = {n for _, n in stops.values() if n is not None}

    @lru_cache(maxsize=192)
    def costs(origin, inbound):
        # At most two traversals per leg for every station on the graph.
        # Keep only the road anchors and exact costs, not a path per pair.
        best, _ = _search(reverse if inbound else adjacency, origin)
        return {n: best[n] for n in anchors if n in best}

    return shortest, stops, tuple(data["towns"]), meta, costs, nodes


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


def _major_roads(path):
    # Rank by signed highway and travelled length, then restore traversal order.
    lengths = {}
    for _, _, metres, name in path:
        if name:
            lengths[name] = lengths.get(name, 0) + metres
    def priority(name):
        numbered = re.search(r"[GS]\s*\d{1,4}|国道|省道|高速", name, re.I)
        return (not numbered, -lengths[name])
    keep = set(sorted(lengths, key=priority)[:5])
    return [name for name in lengths if name in keep]


def _search(graph, origin, target=None):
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
            break
        for nxt, cost, length, name in graph[node]:
            candidate = (seconds + cost, metres + length)
            if nxt not in best or candidate < best[nxt]:
                best[nxt] = candidate
                if target is not None:
                    previous[nxt] = node, length, name
                heappush(queue, (*candidate, nxt))
    return best, previous


def _shortest(graph, origin, target):
    best, previous = _search(graph, origin, target)
    if target not in best:
        return None, [], ()
    path = []
    end = target
    while end != origin:
        start, metres, name = previous[end]
        path.append((start, end, metres, name))
        end = start
    path.reverse()
    return best[target], _major_roads(path), tuple(path)


@lru_cache(maxsize=1)
def _notice_index(path, mtime_ns, size):
    """Bind notices to the actual directed road segment, not a road name or graph ID."""
    index = {}
    for row in json.loads(path.read_bytes()).get("road_notices", []):
        left, right = row["edge"]
        if not _coord(left) or not _coord(right):
            continue
        a, b = tuple(left), tuple(right)
        road = row["road"]
        start, end = date.fromisoformat(row["start"]), date.fromisoformat(row["end"])
        label = f'{road}（{start} 至 {end}）{row["note"]}'
        index.setdefault((a, b, road), []).append((start, end, label))
        if row.get("both_directions") is True:
            index.setdefault((b, a, road), []).append((start, end, label))
    return index


def notices(stops, day):
    """Dated reference notices for the chosen route. An empty list never proves access."""
    graph, error = _validate(stops)
    if error:
        return []
    try:
        travel_day = date.fromisoformat(day)
        path = _SKILL / "references/place-index.json"
        st = path.stat()
        docs = _notice_index(path, st.st_mtime_ns, st.st_size)
    except _INVALID:
        return []
    shortest, catalogue, _, _, _, nodes = graph
    notes = {}
    for left, right in zip(stops, stops[1:]):
        a, origin = catalogue[left]
        b, target = catalogue[right]
        if origin is None or target is None:
            continue
        cost, _, path = shortest(origin, target)
        if cost is None or _excessive_detour(a, b, cost[1]):
            continue
        for u, v, _, names in path:
            for name in names.split(";"):
                edge = (tuple(nodes[u]), tuple(nodes[v]), name.strip())
                for start, end, note in docs.get(edge, ()):
                    if start <= travel_day <= end:
                        notes[note] = None
    return list(notes)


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


def _validate(stops):
    if (type(stops) is not list or not 2 <= len(stops) <= 12
            or any(type(key) is not str or not 1 <= len(key) <= 80 for key in stops)):
        return None, _fail("invalid_stops")
    try:
        graph = _graph()
    except FileNotFoundError:
        return None, _fail("road_graph_unavailable")
    except _INVALID:
        return None, _fail("invalid_road_graph")
    unknown = [i for i, key in enumerate(stops) if key not in graph[1]]
    if unknown:
        return None, _fail("unknown_stop", indices=unknown)
    return graph, None


def lookup(stops: list[str]):
    """Return ordered road legs. A missing leg invalidates the whole-trip total."""
    graph, error = _validate(stops)
    return error or _lookup(graph, stops)


def _lookup(graph, stops):
    shortest, catalogue, _, meta, _, _ = graph
    results = []
    for left, right in zip(stops, stops[1:]):
        a, origin = catalogue[left]
        b, target = catalogue[right]
        missing = origin is None or target is None
        cost, names, _ = (None, [], ()) if missing else shortest(origin, target)
        detour = cost is not None and _excessive_detour(a, b, cost[1])
        if detour:
            cost, names = None, []
        leg = {"from": left, "to": right, "ok": cost is not None, **_measures(cost), "via": list(names),
               "access": list(dict.fromkeys(p["id"] for p in (a, b) if p["mode"] == "access"))}
        if detour:
            leg.update(error="incomplete_graph", note=_DETOUR_NOTE)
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


_AUTO_SECONDS = 90 * 60
_ALONG_NOTE = ("每个景点单独插入原路线，按额外行车时间排序。只算到道路接入点，"
               "未计停车、游览、接驳和步行。多点同去请重算完整路线。")


def _insertion(station, node, legs):
    """Compare A→B with A→P→B on exactly the same directed time metric."""
    best = None
    detour = False
    if node is not None:
        for i, leg, start, end, outbound, inbound in legs:
            before, after = outbound.get(node), inbound.get(node)
            if before is None or after is None:
                continue
            if (_excessive_detour(start, station, before[1])
                    or _excessive_detour(station, end, after[1])):
                detour = True
                continue
            seconds = before[0] + after[0] - leg["seconds"]
            # The fastest path can be longer than a slower alternative.
            # Keep the signed distance difference rather than inventing a zero.
            metres = before[1] + after[1] - leg["metres"]
            if best is None or (seconds, metres, i) < best[:3]:
                best = seconds, metres, i, leg, before, after

    row = dict(id=station["id"], label=station["label"], name=station["name"],
               anchor=station["name"], mode=station["mode"], gap_m=station["gap_m"])
    if best is None:
        note = ("这里没有可用的道路接入点。" if node is None else
                _DETOUR_NOTE if detour else
                "到这里或返回原路线的车程还不完整，请用导航核对。")
        return dict(row, via=[], leg_index=None, access="路线待确认", extra_km=None,
                    extra_minutes=None, extra_seconds=None, note=note)
    seconds, metres, index, leg, before, after = best
    if station["mode"] == "access":
        access = "需换乘"
        note = "车程只算到" + (station["name"] or "接驳点") + "，到景点还需另留时间。"
    elif seconds == metres == 0:
        access = "沿途"
        note = "经过附近道路，能否停车和步行距离需另查。"
    else:
        access = "需绕行"
        note = ("换走较短的路，但用时更长。" if metres < 0 else
                "绕行时间已含接回原路线的车程。")
    return dict(row, via=[leg["from"],leg["to"]], leg_index=index, access=access,
                extra_km=metres / 1000, extra_seconds=seconds,
                extra_minutes=_measures((seconds,metres))["minutes_range"],
                from_km=before[1] / 1000, to_km=after[1] / 1000, note=note)


def along_route(stops, candidates=None, limit=8):
    """Return optional stops only. The base route and its cost stay unchanged.

    With explicit station IDs, include all distinct requested places, including
    those sharing a park entrance or lacking data. Automatically suggested
    points exclude duplicate road anchors, distant diversions and missing roads.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        return _fail("invalid_limit", items=[])
    explicit = candidates is not None
    if explicit and (type(candidates) is not list or len(candidates)>160
                     or any(type(k) is not str or not 1 <= len(k) <= 80 for k in candidates)):
        return _fail("invalid_candidates", items=[])
    graph, error = _validate(stops)
    if error:
        return dict(error, items=[])
    _, catalogue, towns, _, costs, _ = graph
    result = _lookup(graph, stops)
    legs = []
    for i, leg in enumerate(result["legs"]):
        if not leg["ok"]:
            continue
        start, a = catalogue[leg["from"]]
        end, b = catalogue[leg["to"]]
        legs.append((i,leg,start,end,costs(a,False),costs(b,True)))
    ids = dict.fromkeys(candidates) if explicit else catalogue
    existing = {catalogue[k][1] for k in stops}
    rows = []
    for key in ids:
        if key in towns or key in stops or key not in catalogue:
            continue
        station, node = catalogue[key]
        if not explicit and (node is None or node in existing or station["label"] in stops):
            continue
        item = _insertion(station, node, legs)
        if explicit or (item["extra_seconds"] is not None and item["extra_seconds"] <= _AUTO_SECONDS):
            rows.append(item)
    rows.sort(key=lambda r: (r["extra_seconds"] is None, r["extra_seconds"], r["extra_km"],
                             r["mode"]=="access", r["gap_m"] is None, r["gap_m"], r["id"]))
    if not explicit:
        unique = {}
        for row in rows:
            unique.setdefault(catalogue[row["id"]][1], row)
        rows = list(unique.values())[:limit]
    else:
        unknown = [i for i,k in enumerate(candidates) if k not in catalogue or k in towns]
        if unknown:
            result["unknown_candidate_indices"] = unknown
    # Only decorate returned candidates, never build the road graph from text.
    index_path = _SKILL / "references/place-index.json"
    if index_path.is_file():
        index = json.loads(index_path.read_text(encoding="utf-8-sig"))["places"]
        for row in rows:
            info = index.get(row["id"])
            if info:
                row["place"] = {k:info[k] for k in ("name","tags","highlight","wiki_ids","price_id","peaks")}
    result.update(items=rows, max_extra_minutes=None if explicit else _AUTO_SECONDS//60,
                  scope=_ALONG_NOTE + ("" if explicit else
                      f"只列预计多开不超过 {_AUTO_SECONDS//60} 分钟的地点，同一公路接入点只列一处，最多 {limit} 处。"))
    if not result["ok"]:
        result["scope"] += "原路线有缺段，只比较有完整道路资料的分段。"
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid arguments")


def main(argv=None):
    parser = _Parser(description="用随包路网估算车程，不能用于导航。", allow_abbrev=False)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--places", action="store_true", help="列出可用的城镇名")
    group.add_argument("--stops", nargs="+", help="按行程顺序输入 2 到 12 个机位 ID 或城镇名")
    parser.add_argument("--along", nargs="*", help="查沿途景点。例 --along 康定 新都桥")
    parser.add_argument("--candidates", nargs="+", help="只比较这些机位 ID，包含较远地点和缺少车程的地点")
    parser.add_argument("--limit", type=int, help="自动推荐最多显示几处，默认 8")
    parser.add_argument("--day", help="按出行日期核对原路线已收录的管制通告，YYYY-MM-DD")
    try:
        args = parser.parse_args(argv)
        if args.day is not None and (args.places or str(date.fromisoformat(args.day)) != args.day):
            parser.error("invalid date")
        if args.along is None:
            if args.candidates or args.limit is not None or not (args.places or args.stops):
                parser.error("missing mode")
        elif args.places or (args.stops and args.along and args.candidates):
            parser.error("ambiguous route")
    except ValueError:
        result = _fail("invalid_arguments")
    else:
        try:
            if args.along is not None:
                requested = args.candidates
                if args.stops and args.along:
                    requested = args.along
                result = along_route(args.stops or args.along, requested,
                                     args.limit if args.limit is not None else 8)
            else:
                result = {"ok": True, "places": list(_graph()[2])} if args.places else lookup(args.stops)
            if args.day and result.get("legs"):
                result["notices"] = notices(args.stops or args.along, args.day)
        except FileNotFoundError:
            result = _fail("road_graph_unavailable")
        except _INVALID:
            result = _fail("invalid_road_graph")
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, allow_nan=False)+"\n").encode("utf-8"))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
