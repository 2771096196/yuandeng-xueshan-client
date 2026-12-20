"""Ordered, read-only weather stops for a photographer's itinerary (Beijing time)."""
import argparse
from datetime import date, datetime, timedelta
from itertools import combinations
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from zipfile import BadZipFile, ZipFile

import query


PREFER = {
    "日出": "sunrise",
    "日落": "sunset",
    "日出金山": "morning",
    "日落金山": "evening",
    "银河": "galaxy",
    "月亮": "moon",
    "流星雨": "meteor",
    "晚霞": "afterglow",
    "白天": "weather",
}
GRADES = {"poor": 0, "marginal": 1, "fair": 2, "strong": 3}
ADVICE = ("条件不利，考虑改期", "条件有限，留意云雨和风", "可作候选，临行复核", "优先考虑，临行复核")
HOUR = timedelta(hours=1)


class Problem(ValueError):
    """An error suitable for the public JSON interface."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Problem("参数无效，请用 --help 查看支持的机位、日期和偏好格式。")


def parse(argv):
    parser = Parser(description="按输入顺序逐站查看拍摄时段和天气，所有日期使用北京时间。")
    entries = parser.add_mutually_exclusive_group(required=True)
    entries.add_argument("--sites", nargs="+", help="依次输入机位名或 ID，也可以用逗号分隔")
    entries.add_argument("--day", action="append", help="每天指定机位，同一天用逗号分隔，多天重复 --day")
    parser.add_argument("--start", help="首日 YYYY-MM-DD，默认今天")
    parser.add_argument("--days", type=int, choices=range(1, 7))
    parser.add_argument("--model", type=str.lower, choices=query.MODELS, default="icon")
    parser.add_argument("--prefer", default="日落", help="、".join(PREFER) + "，也支持对应英文键名")
    parser.add_argument("--feed", type=Path, help="本地公开 feeds/outlook.json 或预报 ZIP")
    parser.add_argument("--client", help="已打开的客户端目录或 ChuanxiControl.exe")
    parser.add_argument("--refresh", action="store_true", help="复核官网版本")
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--web", action="store_true")
    sources.add_argument("--local-only", action="store_true")
    args = parser.parse_args(argv)
    if (
        (args.web and (args.client or args.feed))
        or (args.refresh and (args.local_only or args.feed))
        or (args.feed and args.client)
    ):
        raise Problem("请选择一种预报来源。")
    args.kind = PREFER.get(args.prefer, args.prefer.lower())
    if args.kind not in PREFER.values():
        raise Problem("拍摄偏好可选" + "、".join(PREFER) + "。")
    return args


def itinerary(args, today):
    def split(value):
        return [s for s in (x.strip() for x in re.split("[,，、]", value)) if s]

    if args.day:
        groups = [split(raw) for raw in args.day]
        if args.days and args.days != len(groups):
            raise Problem("--days 须与 --day 的个数一致。")
    else:
        names = [s for raw in args.sites for s in split(raw)]
        n = args.days or min(len(names), 6)
        if not names:
            raise Problem("请指定机位名称或 ID。")
        if len(names) < n:
            groups = [[names[i * len(names) // n]] for i in range(n)]
        else:
            size, extra = divmod(len(names), n)
            groups = []
            for i in range(n):
                count = size + (i < extra)
                groups.append(names[:count])
                names = names[count:]
    if len(groups) > 6 or not all(groups) or sum(map(len, groups)) > 12:
        raise Problem("每日至少选一站，最多 6 天、合计 12 站。")
    try:
        start = date.fromisoformat(args.start) if args.start else today
    except ValueError:
        raise Problem("首日请用 YYYY-MM-DD。")
    if start < today:
        raise Problem("行程已过期，请从今天或之后的日期开始。")
    return [(str(start + timedelta(days=i)), name) for i, group in enumerate(groups) for name in group]


def file_edition(path):
    if not path.is_file():
        raise Problem("未找到本地预报文件。")
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            info = archive.getinfo("feeds/outlook.json")
            if info.file_size > query.LIMIT:
                raise Problem("预报文件过大。")
            raw = archive.read(info)
    else:
        with path.open("rb") as stream:
            raw = stream.read(query.LIMIT + 1)
    if len(raw) > query.LIMIT:
        raise Problem("预报文件过大。")
    feed = json.loads(raw.decode("utf-8-sig"))
    if feed.get("audience") != "traveller":
        raise Problem("仅支持公开版 feeds/outlook.json 或预报 ZIP。")
    return feed["edition"]


def resolve(stations, name):
    if query.lixiao_filter(stations, name) is not None:
        try:
            return query.select_site(stations,name)
        except query.StructuredError as exc:
            raise Problem(str(exc)) from exc
    exact = [s for s in stations if s["id"] == name or s["name"] == name]
    hits = exact or [s for s in stations if len(name) >= 2 and name in s["name"]]
    if len(hits) != 1:
        choices = "、".join(f'{s["name"]}({s["id"]})' for s in hits[:6])
        raise Problem("机位有歧义，请指定 ID。" + choices if hits else "机位未收录，请用登记名或 ID。")
    return hits[0]


def client_edition(path, stops, today):
    listing = query.control(path, {"action": "outlook.list", "limit": 100})
    if not listing.get("ok"):
        raise Problem("请在已打开的 Windows 客户端切换至拍摄预报。")
    dates = listing["dates"]
    if len(dates) > 6:
        raise Problem("客户端预报范围异常。")
    selected = {}
    for _, name in stops:
        site = resolve(listing["stations"], name)
        selected[site["id"]] = dict(site, days=[])
    edition = {"dates": dates, "regions": [{"sites": list(selected.values())}],
               "region_valid_until": listing.get("region_valid_until"),
               "local_forecast": listing.get("local_forecast")}
    for site in selected.values():
        for day in dates[:6]:
            if day < str(today):
                continue
            data = query.control(path, {"action": "outlook.get", "site": site["id"], "date": day})
            if not data.get("ok") or data.get("site") != site["id"] or data.get("date") != day:
                raise Problem("客户端没有返回对应的机位和日期。")
            if edition.setdefault("generated", data.get("issued")) != data.get("issued"):
                raise Problem("查询过程中预报已更新，请重新查询。")
            for field in ("region_valid_until", "local_forecast"):
                value = data.get(field, edition[field])
                if edition[field] is not None and value != edition[field]:
                    raise Problem("查询过程中预报已更新，请重新查询。")
                edition[field] = value
            edition["source_time"] = data.get("fetched")
            site["z"] = data.get("z", site.get("z"))
            site["days"].append({"date": day, "brief": data.get("brief") or {}})
    return edition


def valid(v, low=-100, high=100):
    return type(v) in (int, float) and math.isfinite(v) and low <= v <= high


def sample(brief, moment, model):
    weather = brief.get("weather") or {}
    hourly = weather.get("hourly_models") or {}
    packet = hourly.get(model) or {}
    raw = next((row for row in packet.get("samples", []) if row[0] == moment.hour), None)
    fetched = packet.get("fetched")
    if not hourly and weather.get("samples"):
        # Older mixed reports have three cloud columns, but only one wind/temperature source.
        legacy = next((r for r in weather["samples"] if r[0] == moment.hour), None)
        if legacy and len(legacy) >= 4:
            raw = [moment.hour, legacy[1 + query.MODELS.index(model)], None, None, None]
            fetched = (weather.get("sources") or {}).get(model.upper())
    _, cloud, temp, wind, rain = raw if raw and len(raw) == 5 else [None] * 5
    return {
        "time": moment.isoformat(timespec="minutes"),
        "fetched": fetched,
        "cloud_pct": cloud if valid(cloud, 0, 100) else None,
        "temp_c": temp if valid(temp) else None,
        "wind_m_s": wind if valid(wind, 0, 200) else None,
        "precip_mm": rain if valid(rain, 0, 1000) else None,
    }


def window(briefs, day, kind, model, now, expiry):
    item = briefs.get(day, {}).get(kind) or {}
    solar = kind in ("sunrise", "sunset")
    by_model = solar or kind == "weather"
    start = item.get("start") or item.get("ridge_at") or item.get("at")
    end = item.get("end") or start
    if kind == "weather":
        start, end = day + "T08:00+08:00", day + "T18:00+08:00"
    result = {
        "date": day,
        "start": start,
        "end": end,
        "score": None,
        "grade": None,
        "grade_source": model if by_model else "combined_brief",
        "best": None,
        "best_source": None,
        "cross_day": False,
        "hourly": [],
        "reason": query.view_summary(item.get("summary")) or "缺少该时段预报",
        "cloud_pct": None,
        "advice": "还不能确认拍摄时间，请换个时段再查",
    }
    if item.get("peak"):
        result["peak"] = item["peak"]
    if not start or not end or item.get("ridge_status") == "blocked":
        result["status"] = "unavailable" if item and item.get("grade") == "poor" else "missing"
        if item.get("ridge_status") == "blocked":
            result.update(status="unavailable", reason="山脊挡住了太阳" if solar else "目标被前山挡住")
        return result
    first, last = query.instant(start), query.instant(end)
    overnight = kind in ("galaxy", "moon", "meteor")
    offset = (first.date() - date.fromisoformat(day)).days
    if (
        not (offset == 0 or (overnight and offset == 1 and first.hour < 12))
        or last < first
        or last - first > 24 * HOUR
    ):
        result.update(status="missing", reason="预报时段不完整")
        return result
    result["cross_day"] = str(first.date()) != day or str(last.date()) != day
    if last < now:
        result.update(status="past", reason="拍摄时段已过", advice="请改选另一天")
        return result
    if expiry and last > expiry:
        result.update(status="missing", reason="窗口超出预报有效期")
        return result
    # A night belongs to its evening, even if the whole window is after midnight.
    # Do not turn the lowest model cloud hour into an astronomical recommendation.
    if item.get("best") and not by_model:
        best = query.instant(item["best"])
        if max(now, first) <= best <= last:
            result.update(best=best.isoformat(timespec="minutes"), best_source="combined_brief")
    # Use forecast hours actually intersecting the window. For an instantaneous solar
    # event use its published hourly sample, not the daily mean.
    first = max(first, now).replace(minute=0, second=0, microsecond=0)
    if solar:
        if not item.get("sample_at"):
            result.update(status="missing", reason="缺少日出日落对应的整点样本")
            return result
        first = last = query.instant(item["sample_at"])
        if first.date().isoformat() != day or first.minute or first.second:
            result.update(status="missing", reason="太阳时段与样本日期不一致")
            return result
    if expiry and first > expiry:
        result.update(status="missing", reason="整点样本超出预报有效期")
        return result
    rows = result["hourly"]
    while first <= last:
        rows.append(sample(briefs.get(str(first.date()), {}), first, model))
        first += HOUR
    if not rows or any(
        r[key] is None for r in rows for key in ("cloud_pct", "wind_m_s", "precip_mm", "temp_c")
    ):
        result.update(status="missing", reason="所选模式部分小时缺测，暂不评分")
        return result
    cloud = round(sum(r["cloud_pct"] for r in rows) / len(rows), 1)
    wind = max(r["wind_m_s"] for r in rows)
    rain = round(sum(r["precip_mm"] for r in rows), 2)
    result.update(cloud_pct=cloud, max_wind_m_s=wind, precip_mm=rain)
    # The old regional grade can mix several models. Reproduce weatherFor and
    # forecastItem using the same source as the hourly values shown in this result.
    if by_model:
        if solar and (
            not rows[0]["fetched"] or query.instant(rows[0]["fetched"]) > query.instant(start)
        ):
            result.update(status="missing", reason="缺少日出日落前取得的预报，暂不评分")
            return result
        pct = math.floor(cloud + 0.5)
        if pct >= 80 or (kind == "weather" and rain > 0):
            result["grade"] = "poor"
        else:
            result["grade"] = "fair" if pct <= 35 else "marginal"
    else:
        result["grade"] = item.get("grade")
    grade = GRADES.get(result["grade"])
    if grade is None:
        result.update(status="missing", reason="缺少拍摄窗口判断，暂不评分")
        return result
    sky = 3 if cloud <= 20 else 2 if cloud <= 40 else 1 if cloud < 80 else 0
    score = min(grade, sky, 1 if rain > 0 or wind >= 10 else 3)
    note = [f"平均云量 {cloud}%", f"逐时风速最高 {wind} m/s", f"累计降水 {rain} mm"]
    if not by_model:
        note.insert(0, result["reason"])
    result.update(status="ok", score=score, reason="，".join(note), advice=ADVICE[score])
    return result


def overlapping_windows(stops, now):
    """Compare real instants, never just the nominal dates or the ordered list."""
    conflicts = []
    for a, b in combinations(stops, 2):
        if a["site"] == b["site"] or any(s["status"] != "ok" for s in (a, b)):
            continue
        start = max(query.instant(a["start"]), query.instant(b["start"]))
        end = min(query.instant(a["end"]), query.instant(b["end"]))
        if start > end or end < now:
            continue
        same = bool(a["best"] and a["best"] == b["best"])
        note = "综合简报的推荐时刻相同" if same else "拍摄窗口重叠"
        conflicts.append(
            {
                "orders": [a["order"], b["order"]],
                "sites": [a["site"], b["site"]],
                "start": start.isoformat(timespec="minutes"),
                "end": end.isoformat(timespec="minutes"),
                "same_best": same,
                "message": f'{a["name"]}与{b["name"]}{note}，建议二选一。',
            }
        )
    return conflicts


def local_window(brief, day, kind, model, now, site_id, local):
    """Only the locally sampled model can outlive the regional forecast."""
    def missing(reason):
        result = window({}, day, kind, model, now, None)
        result.update(status="missing", score=None, start=None, end=None, hourly=[], reason=reason)
        return result

    if not local or site_id != local["site"] or local["model"] != model or day not in local["dates"]:
        return missing("全区资料未覆盖此日，请在客户端拉取该机位和模式的本机逐时天气。")
    if kind not in ("weather", "sunrise", "sunset"):
        return missing("本机逐时天气不能推算这项综合判断，请更新全区预报。")
    packet = ((brief.get("weather") or {}).get("hourly_models") or {}).get(model) or {}
    if (packet.get("local") is not True or not packet.get("fetched")
            or query.instant(packet["fetched"]) != query.instant(local["fetched"])):
        return missing("这次更新缺少该机位的数据，请在客户端重新获取。")
    solar = kind != "weather"
    if solar and (brief.get(kind) or {}).get("localSolar") is not True:
        return missing("缺少本机估算的日出日落时间。")
    result = window({day: brief}, day, kind, model, now, query.instant(local["valid_until"]))
    result.update(local=True, valid_until=local["valid_until"])
    if solar:
        result["reason"] += "。日出日落按地点估算。山可能挡住太阳，让它晚些露面、早些消失。"
    return result


def plan(edition, stops, kind, model, now, *, client=False):
    dates = edition["dates"]
    today = str(now.date())
    expiry = edition.get("region_valid_until")
    cutoff = query.instant(expiry) if expiry else None
    local = edition.get("local_forecast") if client else None
    if local and not (query.instant(local["fetched"]) <= now <= query.instant(local["valid_until"])):
        local = None
    if not dates or dates[-1] < today or (cutoff and cutoff < now and not local):
        if client:
            raise Problem("本机预报已过期。请更新全区预报，或在新版客户端重新拉取机位逐时天气。")
        raise Problem("本期预报已过期，请先更新。")
    if len(dates) > 6 or dates != sorted(set(dates)):
        raise Problem("预报日期异常。")
    if any(day not in dates for day, _ in stops):
        if client:
            raise Problem(f"客户端当前可查 {max(today,dates[0])} 至 {dates[-1]}，请调整日期或更新客户端预报。")
        raise Problem(f"行程超出当前预报范围，可查 {max(today,dates[0])} 至 {dates[-1]}。")
    stations = [s for r in edition["regions"] for s in r["sites"]]
    result = []
    for order, (day, name) in enumerate(stops, 1):
        site = resolve(stations, name)
        briefs = {d["date"]: d.get("brief") or {} for d in site["days"]}
        choices = []
        for d in dates:
            if d < today:
                continue
            brief = briefs.get(d, {})
            extension = any((brief.get(k) or {}).get("localSolar") is True for k in ("sunrise", "sunset"))
            if client and (extension or (cutoff and (cutoff < now or d > str(cutoff.date())))):
                value = local_window(brief, d, kind, model, now, site["id"], local)
            else:
                value = window(briefs, d, kind, model, now, cutoff)
            choices.append(value)
        chosen = next(c for c in choices if c["date"] == day)
        others = [
            c
            for c in choices
            if c["status"] == "ok"
            and c["date"] != day
            and (not chosen.get("peak") or chosen["peak"] == c.get("peak"))
            and (chosen["cloud_pct"] is None or c["cloud_pct"] < chosen["cloud_pct"])
        ]
        alternate = min(others, key=lambda c: (c["cloud_pct"], -c["score"], c["date"]), default=None)
        result.append(
            {
                "order": order,
                "site": site["id"],
                "name": site["name"],
                "elevation_m": site.get("z") if valid(site.get("z"), -500, 9000) else None,
                **chosen,
                "alternative": alternate,
            }
        )
    comparison = kind == "weather"
    conflicts = [] if comparison else overlapping_windows(result, now)
    note = "同日各站仅作天气对比。" if comparison else "跨夜拍摄请看完整起止日期。推荐时间来自综合简报。"
    if conflicts:
        note += "有重叠时段，建议在冲突机位中二选一。"
    if client and not expiry:
        note += "客户端未提供全区有效期，请更新客户端后核对。"
    if any(s.get("local") for s in result):
        note += "本机延伸数据仅适用于已拉取机位和模式，不能更新全区综合判断。"
    local_only = bool(local and result and all(s.get("local") for s in result))
    return {
        "ok": True,
        "timezone": "Asia/Shanghai",
        "model": model,
        "kind": kind,
        "issued": edition.get("generated"),
        "fetched": local["fetched"] if local_only else edition.get("source_time"),
        "valid_until": local["valid_until"] if local_only else expiry,
        "region_valid_until": expiry,
        "stops": result,
        "overlaps": conflicts,
        "travel_verified": False,
        "complete": all(s["status"] == "ok" for s in result),
        "scoring": "摄影参考分 0–3。平均云量 ≤20%、≤40%、<80%、≥80% 对应 3、2、1、0 分。"
        "有降水或风速达到 10 m/s 时至多 1 分。白天、日出和日落按所选模式评级，其他事件采用综合简报评级。"
        "各等级限制最高分，分数不代表发生概率。",
        "note": note + "未核验道路和车程，请另留转场时间。降水按所列整点前一小时的量累计。备选日期只比较同一机位的同类拍摄时段，不改变行程。",
    }


def run(args, now):
    stops = itinerary(args, now.date())
    meta = {}
    if args.feed:
        edition, source = file_edition(args.feed), "file"
    else:
        edition = None
        if not args.web and not args.refresh:
            try:
                cli = query.find_cli(args.client)
                if cli:
                    edition, source = client_edition(cli, stops, now.date()), "client"
            except (OSError, ValueError, subprocess.TimeoutExpired, KeyError, TypeError) as exc:
                if args.local_only and isinstance(exc, Problem):
                    raise
                edition = None
            if not edition and args.local_only:
                raise Problem("请先打开客户端的拍摄预报页。安装方法请运行 query.py --install-guide。")
            if not edition:
                meta["fallback"] = "本机预报不可用，使用官网公开数据。"
        if edition is None:
            edition, updates = query.forecast(force=args.refresh)
            source = "public"
            meta["updates"] = updates
            if not edition:
                return {"ok": False, "error": updates["error"], "source": source, **meta}
    return {"source": source, **meta, **plan(edition, stops, args.kind, args.model, now, client=source == "client")}


def main(argv=None):
    success = False
    try:
        args = parse(argv)
        report = run(args, datetime.now(query.BEIJING))
        query.add_software_updates(report, args)
        output = json.dumps(query.public_result(report), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        success = report["ok"]
    except Problem as exc:
        output = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)
    except (
        OSError,
        KeyError,
        AttributeError,
        ValueError,
        TypeError,
        IndexError,
        OverflowError,
        BadZipFile,
        RuntimeError,
    ):
        output = json.dumps({"ok": False, "error": "预报格式无效或数据读取失败，请检查来源。"}, ensure_ascii=False)
    sys.stdout.buffer.write((output + "\n").encode("utf-8"))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
