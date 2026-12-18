"""Estimate a group trip from offline scenic references and explicit cost assumptions."""
import argparse
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import sys
import unicodedata
from urllib.parse import urlsplit


WIKI = Path(__file__).resolve().parents[1] / "references" / "scenic-prices.json"
CENT = Decimal("0.01")
TRANSPORT = {
    "self_drive": ("自备车", "自驾交通费"),
    "rental": ("租车自驾", "租车"),
    "charter": ("包车", "包车费"),
    "group": ("跟团", "团费"),
    "transit": ("公共交通", "公共交通费"),
}
INCLUDED = ("住宿", "餐饮", "门票", "观光车", "油费", "过路费", "停车费", "租车")
OXYGEN = {
    "chengdu": ("成都", 6, 9),
    "destination": ("目的地", 15, 20),
    None: ("购买地未定", 6, 20),
}


def _name(s):
    if not isinstance(s, str) or not s.strip() or not s.isprintable():
        raise ValueError("请用简短的文字填写景点名称。")
    return unicodedata.normalize("NFKC", s).casefold().strip()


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


def _catalogue():
    entries = json.loads(WIKI.read_text(encoding="utf-8-sig"))["places"]
    names, ids = {}, set()
    for place in entries:
        key = _name(place["id"])
        if key in ids:
            raise ValueError("景点编号重复，请检查景点资料。")
        ids.add(key)
        for name in [place["id"], place["name"], *place.get("aliases", [])]:
            names.setdefault(_name(name), {})[key] = place
        for rate in place.get("rates", []):
            url = urlsplit(rate.get("source") or "")
            if url.scheme not in ("https", "http") or not url.hostname:
                raise ValueError("请补全景区价格来源链接。")
            if rate.get("required") is not None and type(rate["required"]) is not bool:
                raise ValueError("需要核实观光车是否必选。")
            for field in ("ticket", "shuttle", "parking"):
                if rate.get(field) is not None:
                    _number(rate[field])
    return entries, names


def _quote(place, when, unknown, included):
    item = {k: place.get(k) for k in ("id", "name", "site", "highlight", "note", "info_url", "notice_url", "outdoor_url")}
    rates = place.get("rates", [])
    matching = [r for r in rates if when and _in_season(r, when)]
    selected = matching[0] if len(matching) == 1 else None
    item.update(rates=rates, selected=selected, reference_per_person=None)
    name = place["name"]
    if selected is None:
        if "门票" not in included:
            reason = ("有多种票价，请核对票种" if matching else
                      "缺少游玩日期，未选票价" if rates and not when else "暂无该日期的票价")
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
    optional = Decimal(0)
    for item in items:
        rate = item["selected"]
        if not rate:
            continue
        if "门票" not in included:
            if rate.get("ticket") is None:
                continue
            base.append(_number(rate["ticket"]))
        if "观光车" not in included and rate.get("shuttle") is not None:
            price = _number(rate["shuttle"])
            if rate.get("required") is True:
                base.append(price)
            else:
                base.append(Decimal(0))
                optional += price
    if not base:
        return None, None
    low = sum(base) * people
    return low, low + optional * people


def lookup(places: list[str], day: str | None = None, people: int = 1,
           days: int | None = None, budget: float | None = None, km: float | None = None,
           fuel_l_per_100km: float | None = None, fuel_price: float | None = None,
           rooms: int | None = None, rental_per_day: float | None = None,
           hotel_per_room: float | None = None, food_per_person: float | None = None,
           tolls: float | None = None, parking: float | None = None,
           other: float | None = None, transport: str | None = None,
           transport_total: float | None = None, included: list[str] | None = None,
           nights: int | None = None, oxygen_count: int = 0, oxygen_buy: str | None = None) -> dict:
    """Estimate one visit per unique attraction. All totals refer to the whole group."""
    if type(people) is not int or people < 1 or any(
            v is not None and (type(v) is not int or v < 1) for v in (days, rooms)):
        raise ValueError("人数、天数、房间数请填写正整数。")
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
    when = _day(day) if day is not None else None
    cap = _number(budget) if budget is not None else None
    for amount in (km, fuel_l_per_100km, fuel_price, rental_per_day, hotel_per_room,
                   food_per_person, tolls, parking, other, transport_total):
        if amount is not None:
            _number(amount)
    browse = not places and not included and not oxygen_count and all(v is None for v in (
        days, km, budget, fuel_l_per_100km, fuel_price, rooms, rental_per_day, hotel_per_room,
        food_per_person, tolls, parking, other, transport, transport_total, nights, oxygen_buy))
    journey = days is not None or km is not None or transport is not None or transport_total is not None
    transport = transport or ("rental" if rental_per_day is not None else "self_drive")
    driving = transport in ("self_drive", "rental")
    if nights is None and days is not None:
        nights = days - 1
    entries, names = _catalogue() if places or browse else ([], {})
    items, unknown, seen = [], [], set()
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
            items.append(_quote(place, when, unknown, included))
            seen.add(place["id"])

    breakdown = []
    def add(label, low, high, basis):
        breakdown.append(dict(label=label, low=_yuan(low), high=_yuan(high), basis=basis))

    def span(value, low, high):
        return (Decimal(low), Decimal(high)) if value is None else (_number(value), _number(value))

    def unit(low, high):
        return str(low) if low == high else f"{low}–{high}"

    ticket_min, ticket_max = _admission(items, included, people)
    if ticket_min is not None:
        label = "观光车" if "门票" in included else "门票" if "观光车" in included else "门票与观光车"
        basis = f"按 {people} 名成人，每处一次"
        if ticket_max > ticket_min:
            basis += "。低值仅含明确必选车费，高值含已列观光车"
        add(label, ticket_min, ticket_max, basis)
    if "住宿" not in included:
        if nights:
            count = rooms if rooms is not None else (people + 1) // 2
            lo, hi = span(hotel_per_room, 180, 350)
            add("住宿", lo*count*nights, hi*count*nights,
                f"{count} 间 × {nights} 晚 × 每间每晚 {unit(lo,hi)} 元")
        elif nights is None and (hotel_per_room is not None or rooms is not None):
            unknown.append("缺住宿晚数，未估住宿")
    if "餐饮" not in included:
        if days is not None:
            lo, hi = span(food_per_person, 60, 100)
            add("餐饮", lo*people*days, hi*people*days,
                f"{people} 人 × {days} 天 × 每人每天 {unit(lo,hi)} 元")
        elif food_per_person is not None:
            unknown.append("缺行程天数，未估餐饮")

    mode, fare = TRANSPORT[transport]
    if transport_total is not None:
        total = _number(transport_total)
        add(fare, total, total, "按全队全程报价")
    elif transport == "rental" and "租车" not in included:
        if rental_per_day is not None and days is not None:
            daily = _number(rental_per_day)
            add("租车", daily*days, daily*days, f"{days} 天 × 每天 {daily} 元")
        elif rental_per_day is None:
            unknown.append("缺租车报价，未计租金")
        else:
            unknown.append("缺租车天数，未计租金")
    elif not driving:
        unknown.append("缺全队全程报价，未计" + fare)
    if driving and "油费" not in included:
        if km is not None:
            distance = _number(km)
            lo, hi = span(fuel_l_per_100km, 7, 10)
            a, b = span(fuel_price, 7, 9)
            add("油费", distance*lo*a/100, distance*hi*b/100,
                f"{distance} 公里 · 百公里 {unit(lo,hi)} 升 · 每升 {unit(a,b)} 元")
        elif journey or fuel_l_per_100km is not None or fuel_price is not None:
            unknown.append("缺总里程，未计油费")
    for label, value in (("过路费", tolls), ("停车费", parking), ("其他费用", other)):
        if label in included:
            continue
        if value is not None:
            add(label, _number(value), _number(value), "按所填全队总额")
        elif label != "其他费用" and journey and driving:
            unknown.append(label + "未计")
    if oxygen_count:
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
        note = ("按一辆" + mode if driving else "按" + mode) + "估算。"
    if included:
        note += "已含" + "、".join(included) + "，不重复计算。"
    if transport == "group" and not included:
        note += "团费包含哪些项目尚未确认，请核对是否与单列费用重叠。"
    if nights and rooms is None and "住宿" not in included:
        note += "每两人一间，单数多留一间。"
    if journey or nights:
        note += "未指定的单价按示例范围估算，实际价格以出行时为准。"
    if places:
        note += "景点价格以入园日官方售票页为准。"
    return dict(ok=True, offline=True, currency="CNY", day=day, people=people, days=days,
                nights=nights, transport=transport, transport_total=transport_total, included=included,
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
            lines.append(f"  {r['label']} · 成人门票 {price(r.get('ticket'))} · 观光车 {price(r.get('shuttle'))}")
            if r.get("parking") is not None:
                lines.append("  停车另计 " + price(r["parking"]))
            if r.get("valid_until"):
                lines.append("  公告有效至 " + r["valid_until"])
            if r.get("note"):
                lines.append("  " + r["note"])
            lines.append("  " + r["source"])
        if item["note"]:
            lines.append("  " + item["note"])
        if item["info_url"] and not item["rates"]:
            lines.append("  " + item["info_url"])
    def spread(low, high):
        return price(low) if low == high else price(low) + " 至 " + price(high)
    for row in report["breakdown"]:
        lines.append(row["label"] + "约 " + spread(row["low"], row["high"]) + " · " + row["basis"])
    t = report["totals"]
    if t["low"] is not None:
        lines.append("全队约 " + spread(t["low"], t["high"]) + " · 人均约 "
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
