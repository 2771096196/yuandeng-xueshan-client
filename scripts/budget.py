"""Estimate a group trip from offline scenic references and explicit cost assumptions."""
import argparse
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import re
import sys
import unicodedata


WIKI = Path(__file__).resolve().parents[1] / "references" / "scenic-prices.json"
CENT = Decimal("0.01")
REFERENCE = {"official": "官方参考", "travel": "出行参考"}
RATE_FIELDS = ("label", "months", "ticket", "shuttle", "required", "parking",
               "published", "valid_from", "valid_until", "start_md", "end_md", "note")
FEE_FIELDS = ("kind", "label", "unit", "low", "high", "way", "status", "as_of",
              "group", "line", "valid_from", "valid_until", "status_as_of", "show_notice", "note")
TRANSPORT = {
    "self_drive": ("自备车", "自驾交通费"),
    "rental": ("租车自驾", "租车"),
    "charter": ("包车", "包车费"),
    "group": ("跟团", "团费"),
    "transit": ("公共交通", "公共交通费"),
}
INCLUDED = ("住宿", "餐饮", "门票", "观光车", "油费", "过路费", "停车费", "租车", "骑马", "摩托车", "清洁费", "接驳车", "索道", "漂流")
OXYGEN = {
    "chengdu": ("成都", 6, 9),
    "destination": ("目的地", 15, 20),
    None: ("购买地未定", 6, 20),
}


def _name(s):
    if not isinstance(s, str) or not s.strip() or not s.isprintable():
        raise ValueError("请用简短的文字填写景点名称。")
    name = unicodedata.normalize("NFKC", s).casefold().strip()
    if "://" in name or "www." in name:
        raise ValueError("请填写景点名称或编号。")
    if "车牌" in name or re.search(r"[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼][a-z][a-z0-9]{5,6}", re.sub(r"[\s·.-]", "", name)):
        raise ValueError("只需景点名称，不用填写车牌。")
    return name


def _number(n):
    if type(n) not in (int, float) or not 0 <= n <= 10**12:
        raise ValueError("金额、里程、油耗和油价请填写非负数字。")
    return Decimal(str(n))


def _yuan(amount):
    return float(amount.quantize(CENT, rounding=ROUND_HALF_UP)) if amount is not None else None


def _day(s):
    try:
        day = date.fromisoformat(s)
    except (TypeError, ValueError):
        day = None
    if day is None or day.isoformat() != s:
        raise ValueError("日期请按 YYYY-MM-DD 填写。")
    return day


def _in_season(rate, when):
    """A rate's explicit month/day range takes priority over whole-month hints."""
    start = rate.get("valid_from") or rate.get("published")
    end = rate.get("valid_until")
    if start and when < _day(start) or end and when > _day(end):
        return False
    if rate.get("start_md") or rate.get("end_md"):
        a, b = rate.get("start_md"), rate.get("end_md")
        if not (a and b):
            return False
        a, b = _day("2000-" + a), _day("2000-" + b)
        md = when.replace(year=2000)
        return a <= md <= b if a <= b else md >= a or md <= b
    return when.month in (rate.get("months") or [])


def _public_price(row, fields):
    """Keep cost attributes only, including when loading an older catalogue."""
    item = {k: row[k] for k in fields if k in row}
    # Legacy notes included publisher names and links. Never treat an
    # unclassified old price as confirmed for automatic mandatory charges.
    if "source" in row:
        item["note"] = "历史参考价，出行前请核对收费条件。"
    item["source_type"] = row.get("source_type", "travel")
    if item["source_type"] not in REFERENCE:
        raise ValueError("请核对景区价格的参考类型。")
    return item


def _catalogue():
    catalogue = json.loads(WIKI.read_text(encoding="utf-8-sig"))["places"]
    entries, names, ids = [], {}, set()
    for raw in catalogue:
        place = {k: raw[k] for k in ("id", "name", "site", "sites", "aliases", "highlight",
                                    "note", "info_published", "admission") if k in raw}
        if any(k.endswith("_url") for k in raw):
            place["note"] = "请核对当天开放范围和收费条件。"
        place["rates"] = [_public_price(r, RATE_FIELDS) for r in raw.get("rates", [])]
        place["fees"] = [_public_price(f, FEE_FIELDS) for f in raw.get("fees", [])]
        entries.append(place)
        key = _name(place["id"])
        if key in ids:
            raise ValueError("景点编号重复，请检查景点资料。")
        ids.add(key)
        for name in [place["id"], place["name"], *place.get("aliases", []), *place.get("sites", []),
                     *([place["site"]] if place.get("site") else [])]:
            names.setdefault(_name(name), {})[key] = place
        for fee in place["fees"]:
            if ((fee.get("low") is None) != (fee.get("high") is None)
                    or fee.get("low") is not None and _number(fee["high"]) < _number(fee["low"])):
                raise ValueError("项目价格区间有误。")
        for rate in place["rates"]:
            if rate.get("required") is not None and type(rate["required"]) is not bool:
                raise ValueError("需要核实观光车是否必选。")
            for field in ("ticket", "shuttle", "parking"):
                if rate.get(field) is not None:
                    _number(rate[field])
    public = json.dumps(entries, ensure_ascii=False).casefold()
    if "://" in public or "www." in public:
        raise ValueError("景点资料格式有误，请核对本地价格表。")
    return entries, names


def _visit_fees(place, when):
    """Only the visit day can establish that a service is suspended.

    A notice without an end date proves neither permanent closure nor a
    reopening on the day after it was last checked. Never reuse an old fare.
    """
    for raw in place.get("fees", []):
        start = _day(raw["valid_from"]) if raw.get("valid_from") else None
        end = _day(raw["valid_until"]) if raw.get("valid_until") else None
        if when and ((start and when < start) or (end and when > end)):
            continue
        fee = dict(raw)
        if fee["status"] == "unavailable":
            fee["low"] = fee["high"] = None
            fee["show_notice"] = True
            checked = _day(fee["status_as_of"]) if fee.get("status_as_of") else None
            # A dated bulletin may apply across an interval. A single
            # observation with no announced start only confirms that day.
            first, last = start or checked, end or checked
            if not (when and first and last and first <= when <= last):
                fee["status"] = "unknown"
        yield fee


def _quote(place, when, unknown, included):
    item = {k: place.get(k) for k in ("id", "name", "site", "highlight", "note", "info_published")}
    rates = place.get("rates", [])
    matching = [r for r in rates if when and _in_season(r, when)]
    selected = matching[0] if len(matching) == 1 else None
    fees = list(_visit_fees(place, when))
    # The compact tool result exposes the place note even without a request
    # to pay for this particular activity.
    notices = [fee["note"] for fee in fees if fee.get("show_notice") and fee.get("note")]
    if notices:
        item["note"] = (item.get("note") or "") + "".join(dict.fromkeys(notices))
    # Do not show another season's rate (especially a temporary waiver) as
    # a fallback for a dated visit. Without a date keep the comparison.
    item.update(rates=matching if when else rates, selected=selected, reference_per_person=None,
                visit_day=when.isoformat() if when else None, fees=fees)
    name = place["name"]
    if selected is None:
        # A roadside stop or a town can have parking, access or activity
        # charges without a general adult ticket. A missing fare stays null.
        if not rates and place.get("admission") == "by_activity":
            item["admission"] = "by_activity"
            return item
        if "门票" not in included:
            tickets = [f for f in fees if f["kind"] == "ticket" and f["status"] != "unavailable"]
            if matching or len(tickets) > 1:
                reason = "有多种票价，请核对票种"
            elif not when and (rates or any(t.get("valid_from") or t.get("valid_until") for t in tickets)):
                reason = "缺少游玩日期，未选票价"
            elif tickets and tickets[0].get("high") is not None:
                ticket = tickets[0]
                reason = ("门票曾免费，当天收费待核" if ticket["status"] == "unknown" and ticket["high"] == 0
                          else "门票有参考价，尚未选择，未计入")
            else:
                reason = "暂无该日期的票价"
            unknown.append(name + " · " + reason)
        elif "观光车" not in included:
            unknown.append(name + " · 景区交通另核")
        return item
    ticket, shuttle = selected.get("ticket"), selected.get("shuttle")
    if ticket is None and "门票" not in included:
        unknown.append(name + " · 门票待确认")
    elif ticket is not None:
        value = _number(ticket)
        if shuttle is not None:
            item["with_shuttle_per_person"] = _yuan(value + _number(shuttle))
            if selected.get("required") is True:
                value += _number(shuttle)
        item["reference_per_person"] = _yuan(value)
    if "观光车" in included:
        return item
    if selected.get("required") is True and shuttle is None:
        unknown.append(name + " · 必选观光车价格待确认")
    if selected.get("required") is None:
        unknown.append(name + " · 观光车是否必选待确认")
    return item


def _admission(items, included, people):
    """Apply inclusions to the estimate only. Preserve the published fares for review."""
    base = []
    charged = set()
    optional = Decimal(0)
    for item in items:
        rate = item["selected"]
        if not rate:
            continue
        # A selected ticket or shuttle is already itemised for its exact
        # passenger count. Do not also charge its all-adult reference.
        booked = {fee["kind"] for fee in item["fees"] if fee.get("counted")}
        if "门票" not in included and "ticket" not in booked:
            if rate.get("ticket") is not None:
                charged.add("门票")
                base.append(_number(rate["ticket"]) * item.get("ticket_count", people))
            elif "shuttle_count" not in item:
                continue  # Only the explicitly priced services can be quoted.
        if "观光车" not in included and "shuttle" not in booked and rate.get("shuttle") is not None:
            price = _number(rate["shuttle"])
            charged.add("观光车")
            if "shuttle_count" in item:
                base.append(price * item["shuttle_count"])
            elif rate.get("required") is True:
                base.append(price * people)
            else:
                base.append(Decimal(0))
                optional += price * people
    if not base:
        return None, None, None
    low = sum(base)
    return low, low + optional, "与".join(k for k in ("门票", "观光车") if k in charged)


def _toll_quote(legs, vehicles, day):
    # Both the bundled Skill and the server load scripts by file path.
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location("_weather_tolls", Path(__file__).with_name("tolls.py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.quote_tolls(legs, vehicles=vehicles, day=day)


def _restrict_lines(items, names, places, choices):
    """A registered entrance alias narrows the fees, even if the choice uses a generic ID."""
    lines = {}
    for label in [*places, *(c.get("place") for c in choices if isinstance(c, dict))]:
        key = _name(label)
        matched = names.get(key, {})
        if len(matched) != 1:
            continue
        place = next(iter(matched.values()))
        for fee in place["fees"]:
            line = fee.get("line")
            if line and key.endswith(_name(line) + "线"):
                if lines.setdefault(place["id"], line) != line:
                    raise ValueError(place["name"] + "的不同入口请分开比较，不能叠加收费。")
    for item in items:
        line = lines.get(item["id"])
        if line:
            item["fees"] = [fee for fee in item["fees"] if not fee.get("line") or fee["line"] == line]


def _selected_services(items, choices, names, included, people, vehicles, parking, driving, unknown, add):
    """Point-specific extras are separate from adult admission and shuttle tariffs."""
    def key_for(row, fee):
        # Only an explicit choice group is exclusive. Distinct uphill and
        # downhill rides can share a kind without being alternatives.
        option = fee.get("group") or (fee["kind"], fee["label"], fee["way"])
        return row["id"], option

    def clear_fare_gap(row, kind):
        # A priced selection supersedes the generic ticket or bus message.
        tokens = ("门票", "票价") if kind == "ticket" else ("观光车",)
        unknown[:] = [s for s in unknown if not (s.startswith(row["name"]+" · ")
                                                  and any(word in s for word in tokens))]

    chosen = {}
    lines = {}
    coverage = {"parking": "停车费", "shuttle": "观光车", "ticket": "门票",
                "horse": "骑马", "motorcycle": "摩托车", "cleaning": "清洁费",
                "transfer": "接驳车", "cable": "索道", "rafting": "漂流"}
    for request in choices:
        if not isinstance(request, dict):
            raise ValueError("请逐项选择景点、项目和参加人数。")
        matched = names.get(_name(request.get("place")), {})
        if len(matched) != 1:
            raise ValueError("选接驳项目时，请写明具体景点。")
        place = next(iter(matched.values()))
        row = next((v for v in items if v["id"] == place["id"]), None)
        if not row:
            raise ValueError("请一并填写要游览的景点。")
        kind = request.get("kind")
        if not isinstance(kind, str) or kind not in coverage:
            raise ValueError("请核对要计费的景区项目。")
        if coverage[kind] in included or (kind == "parking" and (parking is not None or not driving)):
            continue
        candidates = [v for v in row["fees"] if v["kind"] == kind
                      and (not request.get("label") or v["label"] == request["label"])
                      and (not request.get("way") or v["way"] == request["way"])]
        # A seasonal price can be the only ticket or shuttle entry.
        # Charge the selected quantities independently of party size.
        rate = row.get("selected") or {}
        round_trip = kind == "shuttle" and request.get("way") == "round_trip"
        if (kind in ("ticket", "shuttle") and rate.get(kind) is not None
                and not any(v["kind"] == kind for v in row["fees"])
                and request.get("label") in (None, "", rate.get("label"))
                and (request.get("way") in (None, "visit") or round_trip)):
            count = people if request.get("count") is None else request["count"]
            if type(count) is not int or not 1 <= count <= people:
                raise ValueError(coverage[kind] + "人数不能超过同行人数。")
            if row.setdefault(kind + "_count", count) != count:
                raise ValueError("请核对同一景区的" + coverage[kind] + "人数。")
            if kind == "shuttle":
                unknown[:] = [s for s in unknown if s != row["name"] + " · 观光车是否必选待确认"]
                if round_trip:
                    row["shuttle_round_trip"] = True
            continue
        if len(candidates) != 1:
            if not row.get("visit_day") and any(c.get("valid_from") or c.get("valid_until") for c in candidates):
                reason = "请提供游玩日期再核对" + coverage[kind]
            elif not candidates:
                if kind == "ticket" and not row.get("selected") and not row.get("admission") and not any(
                        f["kind"] == kind for f in row["fees"]):
                    continue  # _quote already identified the unpriced ticket.
                reason = coverage[kind] + "缺少对应报价，未另计"
            else:
                reason = coverage[kind] + "有多种报价，请指定项目、入口和单程或往返"
            unknown.append(row["name"] + " · " + reason)
            continue
        entry = candidates[0]
        if not row.get("visit_day") and (entry.get("valid_from") or entry.get("valid_until")):
            unknown.append(row["name"] + " · 请提供游玩日期再核对" + entry["label"])
            continue
        if entry.get("line") and lines.setdefault(row["id"], entry["line"]) != entry["line"]:
            raise ValueError(row["name"]+"的不同入口请分开比较，不能叠加收费。")
        units = vehicles if entry["unit"] == "car" else people
        count = request.get("count") if request.get("count") is not None else units
        if type(count) is not int or not 1 <= count <= units:
            raise ValueError("使用数量不能超过本次人数或车辆数。")
        key = key_for(row, entry)
        if key in chosen and chosen[key] != (entry, count):
            raise ValueError(row["name"] + "有两种替代方案，请选一种，或分开比较。")
        chosen[key] = (entry, count)

    for row in items:
        for fee in row["fees"]:
            kind, label = fee["kind"], fee["label"]
            fee["counted"] = False
            option = chosen.get(key_for(row, fee))
            title = label if label.startswith(row["name"]) else row["name"] + " · " + label
            if option and option[0] is not fee:
                continue
            if fee["status"] == "unavailable":
                if option:
                    unknown.append(title + "当天不可选，未计费")
                continue
            if coverage[kind] in included or (kind == "parking" and (parking is not None or not driving)):
                continue
            if not option and kind in ("ticket", "shuttle") and (row.get("selected") or {}).get(kind) is not None:
                continue
            if not option and not (fee["status"] == "required" and fee["source_type"] == "official"
                                   and not fee.get("group") and row.get("visit_day")):
                continue
            lo, hi = fee.get("low"), fee.get("high")
            if lo is None or hi is None:
                reason = "恢复时间及收费待核，未计费" if fee.get("status_as_of") else "价格待确认"
                unknown.append(title + reason)
                continue
            if fee["status"] == "unknown" and hi == 0:
                if kind in ("ticket","shuttle"):
                    clear_fare_gap(row, kind)
                unknown.append(row["name"] + " · " + label + "曾免费，当天收费待核")
                continue
            count = option[1] if option else (vehicles if fee["unit"] == "car" else people)
            unit = {"person": "人", "car": "辆", "horse": "匹"}[fee["unit"]]
            trip = {"one_way": "单程", "round_trip": "往返", "visit": "每次"}[fee["way"]]
            ref = REFERENCE[fee["source_type"]] + "价"
            price = str(lo) if lo == hi else f"{lo}–{hi}"
            as_of = " · "+str(fee["as_of"]) if fee.get("as_of") else ""
            add(row["name"] + " · " + label, _number(lo)*count, _number(hi)*count,
                f"{trip} · {count} {unit} × {price} 元，{ref}{as_of}")
            fee.update(counted=True, count=count)
            if kind in ("ticket","shuttle"):
                clear_fare_gap(row, kind)
            if fee["status"] == "unknown":
                unknown.append(title + "已按参考价预留，运营和收费待核")


def lookup(places: list[str], day: str | None = None, people: int = 1,
           days: int | None = None, budget: float | None = None, km: float | None = None,
           fuel_l_per_100km: float | None = None, fuel_price: float | None = None,
           rooms: int | None = None, rental_per_day: float | None = None,
           hotel_per_room: float | None = None, food_per_person: float | None = None,
           tolls: float | None = None, parking: float | None = None,
           other: float | None = None, transport: str | None = None,
           transport_total: float | None = None, included: list[str] | None = None,
           nights: int | None = None, oxygen_count: int = 0, oxygen_buy: str | None = None,
           people_per_room: int | None = None, hotel_range: list | None = None,
           vehicles: int = 1, road_legs: list | None = None, visit_days: dict | None = None,
           fee_choices: list | None = None, tolls_only: bool = False) -> dict:
    """Estimate one visit per unique attraction. All totals refer to the whole group."""
    if type(people) is not int or people < 1 or any(
            v is not None and (type(v) is not int or v < 1) for v in (days, rooms, people_per_room)):
        raise ValueError("人数、天数、房间数请填写正整数。")
    if type(vehicles) is not int or not 1 <= vehicles <= 100:
        raise ValueError("请填写实际用车数。")
    if hotel_range is not None:
        if hotel_per_room is not None:
            raise ValueError("房价请填每间每晚的单价或区间，任选一种。")
        if not isinstance(hotel_range, list) or len(hotel_range) != 2 or _number(hotel_range[1]) < _number(hotel_range[0]):
            raise ValueError("每间每晚的房价请按从低到高填写，例如 100 到 300 元。")
    if fee_choices is not None and not isinstance(fee_choices, list):
        raise ValueError("请列出要计入的景区项目。")
    if visit_days is not None and not isinstance(visit_days, dict):
        raise ValueError("请按景点指定入园日期。")
    if road_legs is not None and (not isinstance(road_legs, list) or any(
            not isinstance(leg,(list,tuple)) or len(leg)!=2 or
            not all(isinstance(k,str) and k.strip() for k in leg) for leg in road_legs)):
        raise ValueError("每段高速需要起点和终点。")
    if not isinstance(places, list):
        raise ValueError("请逐个提供景点名称或编号。")
    if transport is not None and (not isinstance(transport, str) or transport not in TRANSPORT):
        raise ValueError("请选择自驾、租车、包车、跟团或公共交通。")
    if included is None:
        included = []
    if not isinstance(included, list) or any(v not in INCLUDED for v in included):
        raise ValueError("已含项目可选" + "、".join(INCLUDED) + "。")
    included = list(dict.fromkeys(included))
    if nights is not None and (type(nights) is not int or nights < 0):
        raise ValueError("住宿晚数请填非负整数。")
    if type(oxygen_count) is not int or oxygen_count < 0:
        raise ValueError("便携氧气罐数请填全队计划购买的总罐数。")
    if oxygen_buy is not None and (not isinstance(oxygen_buy, str) or oxygen_buy not in OXYGEN):
        raise ValueError("购买地可选成都或目的地，未定请留空。")
    if tolls_only and (not road_legs and tolls is None or places or transport_total is not None or transport not in (None,"self_drive","rental")):
        raise ValueError("只查高速费时请提供自驾路段的起点和终点。")
    when = _day(day) if day is not None else None
    cap = _number(budget) if budget is not None else None
    for amount in (km, fuel_l_per_100km, fuel_price, rental_per_day, hotel_per_room,
                   food_per_person, tolls, parking, other, transport_total):
        if amount is not None:
            _number(amount)
    browse = not places and not road_legs and not fee_choices and not hotel_range and not people_per_room and not included and not oxygen_count and all(v is None for v in (
        days, km, budget, fuel_l_per_100km, fuel_price, rooms, rental_per_day, hotel_per_room,
        food_per_person, tolls, parking, other, transport, transport_total, nights, oxygen_buy))
    journey = bool(road_legs) or days is not None or km is not None or transport is not None or transport_total is not None
    transport = transport or ("rental" if rental_per_day is not None else "self_drive")
    driving = transport in ("self_drive", "rental")
    if nights is None and days is not None:
        nights = days - 1
    entries, names = _catalogue() if places or visit_days or browse else ([], {})
    items, unknown, seen = [], [], set()
    dated = {}
    for key, stamp in (visit_days or {}).items():
        matches = names.get(_name(key), {})
        if len(matches) != 1:
            raise ValueError("请给入园日期指定一个已收录的具体景点。")
        place = next(iter(matches.values()))
        visit = _day(stamp)
        if dated.setdefault(place["id"], visit) != visit:
            raise ValueError(place["name"] + "有不同的入园日期，请按实际游览日分别估算。")
    for requested in places:
        matches = names.get(_name(requested), {})
        if not matches:
            unknown.append(requested + " · 未收录，请核对名称")
            continue
        if len(matches) > 1:
            unknown.append(requested + " · 请指定 " + "、".join(p["name"] for p in matches.values()))
            continue
        place = next(iter(matches.values()))
        if place["id"] not in seen:
            items.append(_quote(place, dated.get(place["id"], when), unknown, included))
            seen.add(place["id"])

    breakdown = []
    def add(label, low, high, basis):
        breakdown.append(dict(label=label, low=_yuan(low), high=_yuan(high), basis=basis))

    def span(value, low, high):
        return (Decimal(low), Decimal(high)) if value is None else (_number(value), _number(value))

    def unit(low, high):
        return str(low) if low == high else f"{low}–{high}"

    services = []
    _restrict_lines(items, names, places, fee_choices or [])
    _selected_services(items, fee_choices or [], names, included, people, vehicles, parking, driving,
                       unknown, lambda *entry: services.append(entry))
    ticket_min, ticket_max, label = _admission(items, included, people)
    if ticket_min is not None:
        basis = f"全队 {people} 人，成人价，每处一次"
        for item in items:
            for kind, title in (("ticket_count", "门票"), ("shuttle_count", "观光车")):
                if kind in item:
                    basis += f"。{item['name']}{title}按行程选择，计 {item[kind]} 人"
            if item.get("shuttle_round_trip"):
                basis += "。观光车按一次游览列价，往返范围以票面为准"
        if ticket_max > ticket_min:
            basis += "。低值仅含明确必选车费，高值含已列观光车"
        add(label, ticket_min, ticket_max, basis)
    for entry in services:
        add(*entry)
    direct_entries = [_number(f["low"]) * f["count"] for item in items for f in item["fees"]
                      if f.get("counted") and f["kind"] in ("ticket", "shuttle")]
    if direct_entries:
        ticket_min = (ticket_min or Decimal(0)) + sum(direct_entries)
    lodging = None
    if "住宿" not in included and not tolls_only:
        if nights:
            share = people_per_room or 2
            count = rooms if rooms is not None else (people + share - 1) // share
            if rooms and people_per_room and rooms * people_per_room < people:
                raise ValueError("按这个入住人数，房间还不够。请核对需要几间房。")
            lo, hi = map(_number, hotel_range) if hotel_range else span(hotel_per_room, 180, 350)
            assumed = not rooms and not people_per_room and people > 1
            question = ("两个人住一间，还是各住一间？" if people == 2 else "住宿准备几人一间，或一共订几间？") if assumed else ""
            lodging = dict(rooms=count, people_per_room=people_per_room if rooms else share, nights=nights,
                           low=_yuan(lo), high=_yuan(hi), assumed=assumed, question=question)
            add("住宿", lo*count*nights, hi*count*nights,
                f"{count} 间 × {nights} 晚 × 每间每晚 {unit(lo,hi)} 元"+
                ("（预留，未查实时房价）" if hotel_per_room is None and not hotel_range else "（按所填房价）"))
        elif nights is None and (hotel_per_room is not None or rooms or people_per_room or hotel_range):
            unknown.append("缺住宿晚数，未估住宿")
    if "餐饮" not in included and not tolls_only:
        if days is not None:
            lo, hi = span(food_per_person, 60, 100)
            add("餐饮", lo*people*days, hi*people*days,
                f"{people} 人 × {days} 天 × 每人每天 {unit(lo,hi)} 元"+
                ("（预留）" if food_per_person is None else "（按所填餐标）"))
        elif food_per_person is not None:
            unknown.append("缺行程天数，未估餐饮")

    mode, fare = TRANSPORT[transport]
    if transport_total is not None:
        total = _number(transport_total)
        add(fare, total, total, "按全队全程报价")
    elif transport == "rental" and "租车" not in included and not tolls_only:
        if rental_per_day is not None and days is not None:
            daily = _number(rental_per_day)
            add("租车", daily*days*vehicles, daily*days*vehicles, f"{vehicles} 辆 × {days} 天 × 每天 {daily} 元")
        elif rental_per_day is None:
            unknown.append("缺租车报价，未计租金")
        else:
            unknown.append("缺租车天数，未计租金")
    elif not driving:
        unknown.append("缺全队全程报价，未计" + fare)
    if driving and "油费" not in included and not tolls_only:
        if km is not None:
            distance = _number(km) * vehicles
            lo, hi = span(fuel_l_per_100km, 7, 10)
            a, b = span(fuel_price, 7, 9)
            assumptions = "、".join(k for k,v in (("油耗",fuel_l_per_100km),("油价",fuel_price)) if v is None)
            add("油费", distance*lo*a/100, distance*hi*b/100,
                f"{vehicles} 辆 × {km} 公里 · 百公里 {unit(lo,hi)} 升 · 每升 {unit(a,b)} 元"+
                (f"（{assumptions}按假设）" if assumptions else "（按所填油耗和油价）"))
        elif journey or fuel_l_per_100km is not None or fuel_price is not None:
            unknown.append("缺总里程，未计油费")
    toll_quote = None
    for label, value in (("过路费", tolls), ("停车费", parking), ("其他费用", other)):
        if label in included or (tolls_only and label != "过路费"):
            continue
        if label in ("过路费", "停车费") and transport in ("group", "transit"):
            continue
        if value is not None:
            add(label, _number(value), _number(value), "按所填全队总额")
        elif label == "过路费" and driving and road_legs:
            toll_quote = _toll_quote(road_legs, vehicles, day)
            if toll_quote["low"] is not None:
                legs = toll_quote["items"]
                coverage = f"按 {len(legs)} 段已知报价"
                if len(legs) == 1:
                    coverage = "按单程"
                elif len(legs) == 2 and (legs[0]["entry"], legs[0]["exit"]) == (legs[1]["exit"], legs[1]["entry"]):
                    coverage = "往返各计一次"
                if toll_quote["unknown"]:
                    coverage += "，只计有报价的路段"
                add(label, _number(toll_quote["low"]), _number(toll_quote["high"]),
                    f"{vehicles} 辆小客车，{coverage}，通行费以实际收费站为准")
            gaps = toll_quote["unknown"]
            if len(gaps) > 2:
                unknown.append(f"另有 {len(gaps)} 段通行费待核对，详见分段明细")
            else:
                unknown.extend(gaps)
        elif label != "其他费用" and journey and driving:
            if label == "停车费" and any(f["kind"] == "parking" and f["counted"]
                                       for item in items for f in item["fees"]):
                unknown.append("只计已选停车场，其他车位及超时费用另核")
            else:
                unknown.append(label + "未计")
    if oxygen_count and not tolls_only:
        where, low, high = OXYGEN[oxygen_buy]
        add("便携氧气", Decimal(low)*oxygen_count, Decimal(high)*oxygen_count,
            f"全队 {oxygen_count} 罐 × 每罐 {low}–{high} 元（{where}）。同规格经验估价，非实时报价，非必需。")

    low = sum(_number(x["low"]) for x in breakdown) if breakdown else None
    high = sum(_number(x["high"]) for x in breakdown) if breakdown else None
    totals = dict(low=_yuan(low), high=_yuan(high), budget=_yuan(cap),
                  per_person_low=_yuan(low/people) if low is not None else None,
                  per_person_high=_yuan(high/people) if high is not None else None)
    note = ""
    if journey:
        note = (("按一辆" if vehicles == 1 else f"按 {vehicles} 辆") + mode if driving else "按" + mode) + "估算。"
    if included:
        note += "已含" + "、".join(included) + "，不重复计算。"
    if transport == "group" and not included:
        note += "团费包含哪些项目尚未确认，请核对是否与单列费用重叠。"
    if toll_quote and toll_quote["items"]:
        note += "高速费按常用走法估算，实际金额看出入口和当天优惠。"
    if lodging and lodging["assumed"]:
        note += "暂按两人一间，单数多留一间。"
    if (journey or nights) and not tolls_only:
        note += "未指定的单价按示例范围估算，实际价格以出行时为准。"
    if any(item.get("admission") == "by_activity" for item in items):
        note += "沿途场地费和停车费只计已选项目，收费以现场公示为准。"
    if any(item.get("admission") != "by_activity" for item in items):
        note += "景点价格以入园日官方售票页为准。"
    return dict(ok=True, offline=True, currency="CNY", day=day, people=people, days=days,
                nights=nights, vehicles=vehicles, lodging=lodging, toll_quote=toll_quote, transport=transport, transport_total=transport_total, included=included,
                items=items, catalogue=[{"id": p["id"], "name": p["name"]} for p in entries] if browse else [],
                ticket_reference=_yuan(ticket_min), breakdown=breakdown, totals=totals,
                unknown=unknown, note="按景点名或编号查票价和特色。" if browse else note)


def _show(report):
    def price(value):
        return "待确认" if value is None else f"{value:,.2f}".rstrip("0").rstrip(".") + " 元"

    lines = [f"全队 {report['people']} 人" + (f" · {report['day']}" if report["day"] else "")]
    for row in report["catalogue"]:
        lines.append(row["id"] + " · " + row["name"])
    for item in report["items"]:
        lines.append(item["name"] + " · " + (item["highlight"] or ""))
        for r in [item["selected"]] if item["selected"] else item["rates"]:
            admission = "成人门票 " + price(r.get("ticket"))
            if r.get("ticket") == 0:
                admission += "（免票）"
            if r.get("shuttle") is not None or r.get("required") is True:
                admission += " · 观光车 " + price(r.get("shuttle"))
            lines.append(f"  {r['label']} · {admission} · {REFERENCE[r['source_type']]}")
            if r.get("parking") is not None:
                lines.append("  停车另计 " + price(r["parking"]))
            if r.get("valid_until"):
                lines.append("  公告有效至 " + r["valid_until"])
            if r.get("note"):
                lines.append("  " + r["note"])
        for fee in item["fees"]:
            # The same ticket can appear in both the season table and a
            # bundled fee record. Do not display a contradictory "未计".
            if (not fee["counted"] and fee["status"] == "required" and fee["kind"] in ("ticket", "shuttle")
                    and fee["low"] is not None
                    and fee["low"] == fee["high"] == (item["selected"] or {}).get(fee["kind"])):
                continue
            charge = "已计" if fee["counted"] else ("暂停" if fee["status"] == "unavailable" else "未计")
            cost = price(fee["low"]) if fee["low"] == fee["high"] else f'{fee["low"]}–{fee["high"]} 元'
            unit = {"person":"人","car":"辆","horse":"匹"}[fee["unit"]]
            way = {"one_way":"单程","round_trip":"往返","visit":"每次"}[fee["way"]]
            if fee["low"] is None:
                lines.append(f'  {fee["label"]} · {"暂停" if fee["status"] == "unavailable" else "价格待确认"}')
            elif fee["status"] == "unknown" and fee["high"] == 0:
                lines.append(f'  {fee["label"]} · 曾免费，当天收费待核')
            else:
                as_of = " · " + str(fee["as_of"]) if fee.get("as_of") else ""
                name = fee["label"] if way in fee["label"] else fee["label"] + " · " + way
                lines.append(f'  {name} · {cost}/{unit} · {charge}{as_of} · {REFERENCE[fee["source_type"]]}')
        if item["note"]:
            lines.append("  " + item["note"])
    def spread(low, high):
        return price(low) if low == high else price(low) + " 至 " + price(high)
    for row in report["breakdown"]:
        lines.append(row["label"] + "约 " + spread(row["low"], row["high"]) + " · " + row["basis"])
    for leg in (report.get("toll_quote") or {}).get("items", []):
        lines.append(f'  {leg["entry"]} → {leg["exit"]} · 单程每辆 {spread(leg["per_vehicle_low"], leg["per_vehicle_high"])} · {leg["basis"]}')
    if (report.get("lodging") or {}).get("question"):
        lines.append(report["lodging"]["question"])
    t = report["totals"]
    if t["low"] is not None:
        lines.append(("已知费用小计约 " if report["unknown"] else "全队约 ") + spread(t["low"], t["high"]) + " · 人均约 "
                     + spread(t["per_person_low"], t["per_person_high"]))
        if t["budget"] is not None:
            lines.append("全队预算 " + price(t["budget"]))
    return "\n".join(lines + report["unknown"] + [report["note"]])


def main():
    parser = argparse.ArgumentParser(description="离线查景点、票价和行程花销。金额单位为元。")
    parser.add_argument("places", nargs="*", help="景点名称、别名或编号，不填则列出目录")
    parser.add_argument("--day", help="游玩日期 YYYY-MM-DD")
    parser.add_argument("--people", type=int, default=1)
    parser.add_argument("--days", type=int)
    parser.add_argument("--rooms", type=int)
    parser.add_argument("--people-per-room", type=int, help="每间最多住几人，余数另开一间")
    parser.add_argument("--hotel-range", nargs=2, type=float, metavar=("LOW", "HIGH"), help="每间每晚房价区间")
    parser.add_argument("--vehicles", type=int, default=1)
    parser.add_argument("--tolls-only", action="store_true", help="只查高速费，搭配 --road-leg 使用")
    parser.add_argument("--road-leg", dest="road_legs", action="append", nargs=2, metavar=("FROM","TO"))
    parser.add_argument("--fee-choices", type=json.loads, help="要计入的景区项目 JSON 列表")
    parser.add_argument("--visit-days", type=json.loads, help="景点到游玩日期的 JSON 对照表")
    parser.add_argument("--nights", type=int, help="实际住宿晚数，默认比行程天数少一晚")
    parser.add_argument("--transport", choices=TRANSPORT, help="自驾、租车、包车、跟团或公共交通")
    parser.add_argument("--transport-total", type=float, help="已知的全队全程交通或团费总报价")
    parser.add_argument("--included", action="append", choices=INCLUDED, help="报价已含项目，可重复添加")
    parser.add_argument("--oxygen-count", type=int, default=0, help="仅在已决定购买时填写全队总罐数")
    parser.add_argument("--oxygen-buy", choices=("chengdu", "destination"), help="用成都或目的地的同规格经验价")
    for flag in ("budget", "km", "fuel-l-per-100km", "fuel-price", "rental-per-day",
                 "hotel-per-room", "food-per-person", "tolls", "parking", "other"):
        parser.add_argument("--" + flag, type=float)
    parser.add_argument("--json", action="store_true")
    args = vars(parser.parse_args())
    as_json = args.pop("json")
    try:
        report = lookup(**args)
        result = _show(report) if not as_json else json.dumps(report, ensure_ascii=False)
    except (OSError, KeyError, ValueError, TypeError) as e:
        reason = (str(e) if type(e) is ValueError else "景点资料暂不可用，请检查 references/scenic-prices.json。")
        result = json.dumps(dict(ok=False, offline=True, error=reason), ensure_ascii=False) if as_json else reason
        sys.stdout.buffer.write((result + "\n").encode("utf-8"))
        return 1
    sys.stdout.buffer.write((result + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
