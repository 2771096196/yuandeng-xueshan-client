"""Check public weather data independently of client settings and local weather tasks."""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import gzip
import hashlib
from http.client import HTTPException
from io import BytesIO
import json
import math
import os
from pathlib import Path
import plistlib
import re
import sqlite3
import subprocess
import sys
import unicodedata
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile
import zlib


BASE = "https://thoudreamer.com/weather/"
# Match the assistant's browser and desktop limits. A complete itinerary can
# include several forecasts per day, two directions and the road segments.
AGENT_TIMEOUT = 335
AGENT_RESPONSE_LIMIT = 128 * 1024
RELEASE = "https://github.com/2771096196/yuandeng-xueshan-client/releases/latest"
WINDOWS_ZIP = "ChuanxiWeather-Windows-x64.zip"
MACOS_DMG = "ChuanxiWeather-macOS-Universal.dmg"
# Desktop releases may be asynchronous. Keep a working DMG until the next is published.
MACOS_RELEASE = "1.2.23"
MACOS_DOWNLOAD = RELEASE.removesuffix("/latest") + "/download/v" + MACOS_RELEASE + "/" + MACOS_DMG
MACOS_BAIDU_SHARE = "https://pan.baidu.com/s/1PAmJ1sL3dm8dA8AKe4BmhA?pwd=24fx"


def install_guide():
    """Return public links only. Do not download, execute, or alter settings."""
    mac = sys.platform == "darwin"
    web = BASE + "outlook#site-view"
    windows = BASE + "windows/" + WINDOWS_ZIP
    mac_github = MACOS_DOWNLOAD
    return {
        "release": RELEASE,
        "windows": windows,
        "windows_github": RELEASE + "/download/" + WINDOWS_ZIP,
        "macos": mac_github,
        "macos_github": mac_github,
        "macos_sha256": mac_github + ".sha256",
        "macos_baidu": BASE + "macos/" + MACOS_DMG,
        "macos_baidu_share": MACOS_BAIDU_SHARE,
        "mac_web": web,
        "skill": BASE + "skills/yuandeng-weather.zip",
        "skill_current": BASE + "skills/current/yuandeng-weather.zip",
        "download_command": "python -X utf8 scripts/download_client.py --download",
        "recommended": windows if sys.platform == "win32" else mac_github if mac else web,
        "windows_baidu": windows,
        "web": BASE + "outlook",
        "wechat": "wxthou",
        "steps": [
            "macOS 13+（Apple Silicon / Intel 通用版 v" + MACOS_RELEASE + "）用户可从百度网盘（提取码 24fx：" + MACOS_BAIDU_SHARE + "）或 GitHub Release Assets 下载 " + MACOS_DMG + "。",
            "打开 DMG 将「愿登雪山·川西」拖入 Applications；首次打开若提示未验证开发者，请右键「打开」或在「系统设置 → 隐私与安全性」点击「仍要打开」。",
            "也可直接使用 Mac 网页版或命令行加 --web；支持 3D 预演、分层云直连与离线预报。",
        ] if mac else [
            "Windows 10/11 x64 用户可从官网百度网盘入口或 GitHub Release 的 Assets 下载 " + WINDOWS_ZIP + "。",
            "完整解压 ZIP，保留 data 和 site 文件夹，双击 ChuanxiWeather.exe。",
            "打开预报页。可用 --client 指定包含 ChuanxiControl.exe 的文件夹。",
        ],
    }


BEIJING = timezone(timedelta(hours=8))
LIMIT = 16 * 1024 * 1024
FILES = ("release.json", "feeds/outlook.json", "downloads/latest.svg", "downloads/latest.txt")
CLI = "ChuanxiControl.exe"
MODELS = ("icon", "ifs", "gfs")
INVALID = (
    OSError,
    HTTPException,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    BadZipFile,
    EOFError,
    RuntimeError,
    zlib.error,
    OverflowError,
    sqlite3.Error,
)
TTL = timedelta(hours=1)


SKILL_VERSION = "1.2.23"
SKILL_ZIP = "yuandeng-weather.zip"


def version_tuple(version):
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2}", version):
        raise ValueError("版本号无效")
    return tuple(map(int, version.split(".")))


def github_release():
    # Both ZIPs share the release tag. Inspect the redirect without downloading either.
    req = Request(RELEASE, method="HEAD", headers={"User-Agent": "yuandeng-weather",
                                                    "Cache-Control": "no-cache"})
    try:
        with build_opener(NoRedirect).open(req, timeout=3):
            raise ValueError("未返回正式版标签")
    except HTTPError as exc:
        with exc:
            prefix = RELEASE.removesuffix("latest") + "tag/v"
            location = exc.headers.get("Location", "")
            if exc.code not in (301, 302, 307, 308) or not location.startswith(prefix):
                raise ValueError("正式版地址无效") from exc
            version = location[len(prefix):]
            version_tuple(version)
            return version


def installed_client(explicit):
    """Read the local product version resource without launching the executable."""
    import ctypes as c
    control_cli = find_cli(explicit)
    if not control_cli:
        return None
    exe = str(control_cli.with_name("ChuanxiWeather.exe"))
    lib = c.WinDLL("version.dll")
    length = lib.GetFileVersionInfoSizeW(exe, None)
    if not 0 < length <= 1024 * 1024:
        return None
    data = c.create_string_buffer(length)
    ptr, size = c.POINTER(c.c_uint32)(), c.c_uint()
    if (lib.GetFileVersionInfoW(exe, 0, length, data)
            and lib.VerQueryValueW(data, "\\", c.byref(ptr), c.byref(size))
            and size.value >= 16 and ptr[0] == 0xFEEF04BD):
        return f"{ptr[2] >> 16}.{ptr[2] & 65535}.{ptr[3] >> 16}"
    return None


def installed_macos_client():
    """Read the installed macOS bundle Info.plist without launching the app."""
    candidates = (
        Path("/Applications/愿登雪山·川西.app/Contents/Info.plist"),
        Path.home() / "Applications" / "愿登雪山·川西.app" / "Contents" / "Info.plist",
    )
    for plist_path in candidates:
        if plist_path.is_file():
            info = plistlib.loads(plist_path.read_bytes())
            version = str(info.get("CFBundleShortVersionString", "")).strip()
            if version:
                version_tuple(version)
                return version
    return None


def available_mac_release(version, previous):
    # Never follow the signed attachment URL or store it in the query cache.
    version_tuple(version)
    asset = RELEASE.removesuffix("/latest") + "/download/v" + version + "/" + MACOS_DMG
    try:
        with build_opener(NoRedirect).open(Request(asset, method="HEAD"), timeout=4) as resp:
            if resp.status == 200:
                return version
    except HTTPError as exc:
        with closing(exc):
            if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location", "").startswith("https://release-assets.githubusercontent.com/"):
                return version
    except (OSError, HTTPException):
        pass
    return previous[1].get("mac_version", MACOS_RELEASE) if previous else MACOS_RELEASE


def software_updates(client=None, *, force=False):
    now = datetime.now(BEIJING)
    entry = cached("github", now)
    if not force and entry and now - instant(entry[0]) < timedelta(hours=6):
        status = "cached"
    elif (not force and (retry := cached("github_retry", now))
          and now - instant(retry[0]) < timedelta(minutes=15)
          and (not entry or instant(retry[0]) > instant(entry[0]))):
        if not entry:
            return {"status": "unavailable", "release": RELEASE}
        status = "offline"
    else:
        try:
            version = github_release()
            metadata = {"version": version}
            if sys.platform == "darwin":
                metadata["mac_version"] = available_mac_release(version, entry)
            entry, _ = save_cache("github", (now.isoformat(), metadata, None, None), now)
            status = "checked"
        except INVALID:
            save_cache("github_retry", (now.isoformat(), {}, None, None), now)
            if not entry:
                return {"status": "unavailable", "release": RELEASE}
            status = "offline"
    latest = entry[1]["version"]

    def compare(local, name, available=latest, download=None):
        state = "unknown"
        if local:
            a, b = version_tuple(local), version_tuple(available)
            state = "update_available" if a < b else "current" if a == b else "ahead"
        return {"installed": local, "latest": available, "status": state,
                "download": download or RELEASE + "/download/" + name}

    result = {"status": status, "checked_at": entry[0], "release": RELEASE,
              "skill": compare(SKILL_VERSION, SKILL_ZIP)}
    if sys.platform == "win32":
        try:
            installed = installed_client(client)
        except INVALID:
            installed = None
        result["client"] = compare(installed, WINDOWS_ZIP)
    elif sys.platform == "darwin":
        try:
            installed = installed_macos_client()
        except INVALID:
            installed = None
        mac_version = entry[1].get("mac_version", MACOS_RELEASE)
        url = RELEASE.removesuffix("/latest") + "/download/v" + mac_version + "/" + MACOS_DMG
        result["client"] = {**compare(installed, MACOS_DMG, mac_version, url), "web": BASE + "outlook#site-view"}
    else:
        result["client"] = {"status": "web_only", "web": BASE + "outlook#site-view"}
    return result


def add_software_updates(report, args):
    if report.get("ok") and report.get("source") == "public":
        report["access"] = {
            "free_web": report.get("url") or BASE + "outlook",
            "windows_baidu": BASE + "windows/" + WINDOWS_ZIP,
            "windows_github": RELEASE + "/download/" + WINDOWS_ZIP,
            "offer": "免费在线查天气。想在电脑上预演光照，可以说“帮我下载 Windows 客户端”，也可选百度网盘。",
        }
    if any(getattr(args, key, False) for key in ("local_only", "link_only", "feed", "install_guide", "agent")):
        return
    if report.get("ok") or getattr(args, "check_updates", False):
        report["software"] = software_updates(args.client, force=getattr(args, "check_updates", False))


def question(text):
    text = text.strip()
    if not text or len(text.encode("utf-16-le")) > 360 or not text.isprintable():
        raise ValueError("请用 1 到 180 个字提问。")
    if re.search(r"(?i)://|[a-z]:\\|[^\s@]+@[^\s@]+|\d{11,}|密码|验证码|密钥|身份证|token\s*[:=]", text):
        raise ValueError("请仅保留公开地名、时间和拍摄需求。")
    return text


def link(text):
    return BASE + "outlook#ask=" + quote(text, safe="!~*'()")


def find_cli(explicit=None):
    """Prefer the user's configured path. Never search or run a random CLI on PATH."""
    if sys.platform == "darwin":
        return None
    configured = explicit or os.environ.get("YUANDENG_CLIENT")
    if not configured and os.environ.get("LOCALAPPDATA"):
        config = Path(os.environ["LOCALAPPDATA"]) / "ChuanxiWeatherDesktop" / "skill-client.json"
        if config.is_file():
            configured = json.loads(config.read_text(encoding="utf-8-sig")).get("client")
    if configured:
        path = Path(configured).expanduser()
        if not explicit and not path.is_absolute():
            raise ValueError("请为客户端配置绝对路径。")
        if path.is_dir():
            path /= CLI
        path = path.resolve()
        if path.name.lower() != CLI.lower() or not path.is_file():
            raise ValueError("未找到 ChuanxiControl.exe。")
        return path
    root = Path(__file__).resolve().parents[1]
    for folder in (root.parent, root.parent.parent):
        if (folder / CLI).is_file() and (folder / "ChuanxiWeather.exe").is_file():
            return folder / CLI
    return None


def control(path, request):
    raw = json.dumps(request, ensure_ascii=False).encode("utf-8")
    result = subprocess.run(
        [str(path)],
        input=raw,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=65,
        check=False,
    )
    if len(result.stdout) > 256 * 1024:
        raise ValueError("响应过长。")
    reply = json.loads(result.stdout.decode("utf-8-sig"))
    if type(reply.get("ok")) is not bool or (result.returncode == 0) != reply["ok"]:
        raise ValueError("客户端响应不完整。")
    return reply


def desktop(path, text, model, show):
    request = {"action": "outlook.query", "query": text, "show": show}
    if model:
        request["model"] = model
    reply = control(path, request)
    if show and reply.get("error") == "wrong_page":
        page = control(path, {"action": "open.outlook"})
        return control(path, request) if page["ok"] else page
    return reply


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(name, limit):
    if name == "notices.txt":
        path, timeout = "downloads/notices.txt", 7
    elif name == "release.json":
        path, timeout = name, 12
    elif re.fullmatch(r"feeds/gold/extended[.]json[?]v=[0-9a-f]{16}", name):
        path, timeout = name, 40
    elif name == "version.json" or re.fullmatch("[a-f0-9]{64}[.]zip", name):
        path, timeout = "client-data/" + name, 12 if name == "version.json" else 40
    else:
        raise ValueError("未知的官网文件。")
    request = Request(BASE + path, headers={"Accept-Encoding": "gzip", "Cache-Control": "no-cache"})
    with build_opener(NoRedirect).open(request, timeout=timeout) as response:
        raw = response.read(limit + 1)
        if response.status != 200 or len(raw) > limit:
            raise ValueError("响应异常。")
        if response.headers.get("Content-Encoding", "").lower() == "gzip":
            with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
                raw = stream.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise ValueError("响应大小异常。")
    return raw


def instant(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not t.tzinfo:
        raise ValueError("缺少时区。")
    return t.astimezone(BEIJING)


def validate_manifest(manifest, now=None):
    bundle = manifest["latest"]
    digest, size = bundle["sha256"], bundle["bytes"]
    if (
        manifest.get("schema") != 1
        or manifest["audience"] != "traveller"
        or bundle["name"] != "forecast"
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
        or type(size) is not int
        or not 0 < size <= LIMIT
    ):
        raise ValueError("官网预报清单异常。")
    fetched, generated = (instant(manifest[k]) for k in ("forecast_fetched", "outlook_generated"))
    if now is not None and max(fetched, generated) > now + timedelta(minutes=5):
        raise ValueError("官网期次时间异常。")
    return manifest


def public_edition():
    manifest = validate_manifest(json.loads(download("version.json", 16384)))
    latest = manifest["latest"]
    return read_bundle(manifest, download(latest["sha256"] + ".zip", latest["bytes"]))


def read_bundle(manifest, raw):
    digest, size = manifest["latest"]["sha256"], manifest["latest"]["bytes"]
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("预报包校验失败。")
    with ZipFile(BytesIO(raw)) as archive:
        if sorted(archive.namelist()) != sorted(FILES) or any(
            not 0 < i.file_size <= LIMIT for i in archive.infolist()
        ):
            raise ValueError("预报包内容异常。")
        release = json.loads(archive.read("release.json"))
        feed = json.loads(archive.read("feeds/outlook.json"))
    edition = feed["edition"]
    if feed["audience"] != "traveller" or release["audience"] != "traveller":
        raise ValueError("仅支持公开预报。")
    for record in (release, manifest):
        if (
            record["forecast_fetched"] != edition["source_time"]
            or record["outlook_generated"] != edition["generated"]
        ):
            raise ValueError("预报期次不符。")
    if any(edition[k] != release[k] for k in ("dates", "region_source_fetched", "region_valid_until")):
        raise ValueError("区域有效期不符。")
    fetched = instant(edition["region_source_fetched"])
    if min(instant(edition["generated"]), instant(edition["region_valid_until"])) < fetched:
        raise ValueError("区域资料时间异常。")
    if edition.get("region_refresh_due_at"):
        instant(edition["region_refresh_due_at"])
    first = date.fromisoformat(edition["dates"][0])
    days = [str(first + timedelta(days=i)) for i in range(6)]
    sites = [s for r in edition["regions"] for s in r["sites"]]
    if (
        edition["dates"] != days
        or not sites
        or len(sites) != edition["site_count"]
        or len({s["id"] for s in sites}) != len(sites)
        or any([row["date"] for row in s["days"]] != days for s in sites)
    ):
        raise ValueError("机位或日期缺失。")
    return edition


def cache_path():
    root = os.getenv("LOCALAPPDATA") or os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(root) / "yuandeng-weather" / "v1" / "public.sqlite3"


def validate_notice(doc):
    if (
        doc["product"] != "yuandeng"
        or type(doc["version"]) is not int
        or not 0 <= doc["version"] < 2**31
        or doc["downloadUrl"] != BASE + "outlook"
        or any(type(doc[k]) is not bool for k in ("enabled", "downloadReady"))
        or any(
            not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}", doc[k])
            for k in ("releaseVersion", "webVersion")
        )
        or not isinstance(doc["title"], str)
        or not 0 < len(doc["title"].strip()) <= 80
    ):
        raise ValueError("公告不适用于此产品。")
    for k in ("startsAt", "endsAt"):
        if k in doc:
            instant(doc[k])
    if "startsAt" in doc and "endsAt" in doc and instant(doc["endsAt"]) <= instant(doc["startsAt"]):
        raise ValueError("公告时间无效。")
    return compact(
        doc,
        (
            "version",
            "product",
            "title",
            "releaseVersion",
            "webVersion",
            "downloadUrl",
            "downloadReady",
            "enabled",
            "startsAt",
            "endsAt",
        ),
    )


def cached(key, now, conn=None):
    try:
        if conn is None:
            path = cache_path()
            if not path.is_file():
                return None
            with closing(sqlite3.connect(path, timeout=1)) as reader:
                return cached(key, now, reader)
        checked, metadata, raw = conn.execute(
            "select checked, metadata, payload from snapshot where name=?", (key,)
        ).fetchone()
        if instant(checked) > now + timedelta(minutes=5):
            return None
        doc = json.loads(metadata)
        if key == "github_retry":
            return checked, {}, None, None
        if key == "github":
            version_tuple(doc["version"])
            return checked, doc, None, None
        if key == "notice":
            return checked, validate_notice(doc), None, None
        validate_manifest(doc, now)
        return checked, doc, raw, read_bundle(doc, raw)
    except INVALID:
        return None


def older(key, new, old):
    if key == "github_retry":
        return False
    if key == "github":
        return version_tuple(new[1]["version"]) < version_tuple(old[1]["version"])
    if key == "notice":
        return new[1]["version"] < old[1]["version"]
    return any(
        instant(new[3][k]) < instant(old[3][k])
        for k in ("generated", "source_time", "region_source_fetched")
    )


def save_cache(key, entry, now):
    """An interrupted write cannot pair a new manifest with an old package."""
    checked, doc, raw, _ = entry
    try:
        path = cache_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(path, timeout=2)) as conn, conn:
            conn.execute("begin immediate")
            conn.execute(
                "create table if not exists snapshot(name text primary key, checked text, metadata text, payload blob)"
            )
            previous = cached(key, now, conn)
            if previous and (older(key, entry, previous) or instant(previous[0]) > instant(checked)):
                return previous, "已保留更新的本机缓存。"
            conn.execute(
                "insert or replace into snapshot values(?,?,?,?)", (key, checked, json.dumps(doc), raw)
            )
        return entry, None
    except INVALID:
        return entry, "本次数据已校验，未能保存本机缓存。"


def notice_status(now, force):
    entry = cached("notice", now)
    status = "cached"
    warning = None
    if force or not entry or now - instant(entry[0]) >= TTL:
        try:
            doc = validate_notice(json.loads(download("notices.txt", 32768)))
            entry, warning = save_cache(
                "notice", (now.isoformat(timespec="seconds"), doc, None, None), now
            )
            status = "checked" if entry[1] == doc else "cached"
        except INVALID:
            if not entry:
                return {"status": "unavailable"}
            status = "offline"
    checked, n, _, _ = entry
    active = (
        n["enabled"]
        and ("startsAt" not in n or instant(n["startsAt"]) <= now)
        and ("endsAt" not in n or now < instant(n["endsAt"]))
    )
    result = {"status": status, "checked_at": checked, "version": n["version"], "active": active}
    if active:
        result.update(compact(n, ("title", "releaseVersion", "webVersion")))
        result["downloadReady"] = n["downloadReady"] and status != "offline"
    if warning:
        result["warning"] = warning
    return result


def forecast(force=False, *, check_only=False):
    """Return a verified public edition and update metadata. A check never downloads a ZIP."""
    now = datetime.now(BEIJING)
    stamp = now.isoformat(timespec="seconds")
    entry = cached("forecast", now)
    old = entry[1] if entry else None
    info = {"status": "cached"}
    if (
        check_only
        or force
        or not entry
        or now - instant(entry[0]) >= TTL
        or instant(entry[3]["region_valid_until"]) < now
    ):
        try:
            manifest = validate_manifest(json.loads(download("version.json", 16384)), now)
            pack = manifest["latest"]
            same = old and old["latest"]["sha256"] == pack["sha256"]
            behind = old and any(
                instant(manifest[k]) < instant(old[k]) for k in ("forecast_fetched", "outlook_generated")
            )
            if behind:
                info.update(status="local_newer", warning="官网清单时间较早，保留本机已校验预报。")
            elif check_only and not same:
                info.update(
                    status="available",
                    checked_at=stamp,
                    forecast=compact(
                        manifest, ("version", "forecast_fetched", "outlook_generated", "latest")
                    ),
                )
            else:
                raw = entry[2] if same else download(pack["sha256"] + ".zip", pack["bytes"])
                edition = read_bundle(manifest, raw)
                if instant(edition["region_valid_until"]) < now:
                    raise ValueError("官网预报已过期。")
                entry, warning = save_cache("forecast", (stamp, manifest, raw, edition), now)
                info["status"] = (
                    "local_newer" if entry[1] != manifest else "unchanged" if same else "updated"
                )
                if warning:
                    info["warning"] = warning
        except INVALID:
            info["status"] = "offline" if entry else "unavailable"
            if entry:
                info["warning"] = "暂时无法核实官网新版本，沿用上次已校验的缓存。"
            else:
                info["error"] = "官网预报暂不可用或未通过校验，暂无本机缓存。"
    info["notice"] = notice_status(now, force or check_only)
    if info["status"] == "available" or not entry:
        return None, info
    checked, doc, _, edition = entry
    info["checked_at"] = checked
    info["forecast"] = {
        **compact(doc, ("version", "forecast_fetched", "outlook_generated", "latest")),
        **compact(edition, ("region_source_fetched", "region_valid_until", "region_refresh_due_at")),
    }
    if instant(edition["region_valid_until"]) < now:
        info["error"] = "本机预报已过期，请联网后重新检查。"
        return None, info
    if edition.get("region_refresh_due_at") and instant(edition["region_refresh_due_at"]) <= now:
        info.setdefault("warning", "已过预计更新时间，当前仍为上次预报。")
    return edition, info


def ask_day(text, today):
    relative = {
        "大后天": 3,
        "后天": 2,
        "明天": 1,
        "明早": 1,
        "明晚": 1,
        "明日": 1,
        "昨天": -1,
        "昨晚": -1,
        "今天": 0,
        "今晚": 0,
        "今早": 0,
        "今日": 0,
    }
    matched = re.findall("|".join(relative), text)
    absolute = re.findall(r"(?:(\d{4})[年/-])?(\d{1,2})[月/-](\d{1,2})[日号]?", text)
    if len(matched) + len(absolute) > 1 or re.search(r"周|星期|礼拜|假期|未来|接下来|月底|昨夜|前天", text):
        return None
    if absolute:
        y, m, d = absolute[0]
        return date(int(y or today.year + int(today.month == 12 and int(m) == 1)), int(m), int(d))
    if matched:
        return today + timedelta(days=relative[matched[0]])
    day = re.search(r"(\d{1,2})[号日]", text)
    if day:
        return next((t for i in range(6) if (t := today + timedelta(days=i)).day == int(day[1])), None)
    return today


def compact(item, names):
    return {k: item[k] for k in names if item.get(k) is not None}


def view_summary(value):
    """Translate old bulletin captions, leaving status codes and measurements intact."""
    if not isinstance(value, str):
        return value
    captions = {
        "缺逐峰预报": "暂无这座山的预报", "峰面背光": "这面山背光",
        "前山遮挡": "山顶被前山挡住", "地形通视": "前山没挡住山顶",
        "通视临界": "地形还需确认", "地形通视临界": "地形还需确认",
        "视线可能受挡": "地形还需确认", "通视待核": "山顶能否看到还不确定",
        "山脊挡光": "山脊挡住了阳光", "资料待核": "暂时无法判断",
        "天气待核": "天气还不确定", "接近极大": "接近流星雨高峰",
        "已查目标需望远镜": "观测这些彗星需要望远镜",
    }
    return " · ".join(captions.get(part, part) for part in value.split(" · "))


def _gold_time(value):
    """Require an explicit offset for archived evidence, not the host timezone."""
    if isinstance(value, str):
        try:
            return instant(value)
        except (ValueError, OverflowError):
            pass
    return None


def _gold_number(value, low=0, high=100):
    return type(value) in (int, float) and low <= value <= high


def assess_light_path(values, *, uncertain=False):
    """Qualitative reading of a lit face's six rays. Missing values stay in their slots."""
    if not isinstance(values, (tuple, list)) or len(values) != 6:
        return None
    limits = (50, 45, 45, 50, 50, 50)
    known = [i for i, value in enumerate(values) if _gold_number(value)]
    risks = [i for i in known if values[i] > limits[i]]
    sight = any(i < 3 for i in known)
    sun = any(i >= 3 for i in known)
    if risks:
        index = max(risks, key=lambda i: values[i] - limits[i])
        summary = ("眼前有雾的可能", "途中云可能挡山", "峰顶可能被云遮住",
                   "太阳方向的云可能挡光")[min(index, 3)]
        basis = "risk"
    elif sight and sun:
        basis = "both"
        summary = "有机会，仍需确认" if uncertain or len(known) < 6 else "有机会"
    elif sight:
        basis, summary = "sight", "眼前到山顶这边云少"
    elif sun:
        basis, summary = "sun", "太阳方向云少"
    else:
        basis, summary = "geometry", "山面可能被照亮"

    missing = [name for i, name in enumerate(("眼前", "途中", "山顶")) if i not in known]
    if not sight:
        missing = ["眼前到山顶"]
    km = [str(d) for i, d in enumerate((20, 50, 90), 3) if i not in known]
    if km:
        missing.append("太阳方向" + (" " + "、".join(km) + " 公里处" if sun else ""))
    tip = ""
    if missing:
        tip = "缺" + "、".join(missing[:-1]) + ("和" if len(missing) > 1 else "") + missing[-1] + "的云量。"
    if uncertain:
        tip += "峰顶贴近前山，换个站位再确认。"
    return dict(summary=summary, tip=tip, basis=basis, known=len(known), total=6)


def _gold_layers(window, expiry):
    """Return the six aligned height samples, never the column above the camera."""
    trace = window.get("light_profile")
    if not isinstance(trace, dict) or trace.get("source") != "GFS":
        return None
    at = _gold_time(trace.get("at"))
    if (not at or not expiry or at > expiry or at != _gold_time(window.get("at"))
            or str(at.date()) != window.get("date")
            or any(trace[k] != window.get(k) for k in ("site_id", "peak_id", "date", "period") if k in trace)):
        return None
    hour = at.replace(minute=0, second=0, microsecond=0)
    expected = [hour] if at == hour else [hour, hour + timedelta(hours=1)]
    times = trace.get("times")
    values, heights = trace.get("values"), trace.get("heights_m")
    if (trace.get("status") not in ("partial", "sampled" if at == hour else "interpolated")
            or not isinstance(times, list) or len(times) != len(expected) or expected[-1] > expiry
            or any(_gold_time(t) != stamp for t, stamp in zip(times, expected))
            or not isinstance(values, list) or not isinstance(heights, list) or len(values) != 6 or len(heights) != 6):
        return None
    return [v if _gold_number(h, 0, 18000) and _gold_number(v) else None
            for h, v in zip(heights, values)]


def _gold_path_available(window, expiry):
    """A matching height sample may explain the forecast. It cannot supply a vote."""
    return any(v is not None for v in (_gold_layers(window, expiry) or ()))


def golden_assessment(card, window, now, expiry, *, uncertain=False):
    """Assess this specific lit interval without weakening probability eligibility."""
    if not isinstance(window, dict) or window.get("geometry") not in ("candidate", "view_uncertain"):
        return None
    keys = (("site_id", "id"), ("peak_id", "peakId"), ("date", "day"), ("period", "kind"))
    start, end, at = (_gold_time(window.get(k)) for k in ("start", "end", "at"))
    if not (start and end and at and expiry and start < end and start <= at <= end and now <= end <= expiry
            and str(start.date()) == str(end.date()) == card.get("day")
            and card.get("kind") in ("morning", "evening")
            and all(window.get(k) and window[k] == card.get(v) for k, v in keys)):
        return None
    lit = window.get("face_lit_pct")
    if lit is not None and (not _gold_number(lit) or lit == 0):
        return None
    evidence = window.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    stamps = evidence.get("path_fetched")
    fresh = stamps is None or (isinstance(stamps, list) and bool(stamps) and
            all((t := _gold_time(s)) and t < start and t <= now and now - t <= timedelta(hours=36)
                for s in stamps))
    values = None
    if fresh and "light_profile" in window:
        values = _gold_layers(window, expiry)
    elif fresh:
        # Only older archives store the hourly path without an event profile.
        # Its first cell measures all cloud above the site, not at eye level.
        hour = (at + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
        path = window.get("cloud_path")
        model = window.get("path_model")
        if (isinstance(model, str) and "GFS" in model.upper().split()
                and hour <= expiry and hour.date() == at.date() and _gold_time(window.get("path_time")) == hour
                and ("valid_time" not in evidence or _gold_time(evidence["valid_time"]) == hour)
                and isinstance(path, list) and 1 <= len(path) <= 6):
            values = [None, *path[1:], *([None] * (6 - len(path)))]

    info = assess_light_path(values or [None] * 6,
                             uncertain=uncertain or window["geometry"] == "view_uncertain")
    # A known cloud obstruction on the illuminated slopes outranks sparse rays.
    profile = window.get("light_profile") if values else None
    clear = profile.get("face_clear_pct") if isinstance(profile, dict) else None
    if info["basis"] != "risk" and lit and _gold_number(clear) and clear == 0:
        info.update(summary="云可能挡住受光的山面", basis="risk")
    elif info["basis"] != "risk" and values and window.get("recommendation_grade") == "poor":
        info.update(summary="机会较小", basis="risk")
    return info


def golden_probability(card, window, now, expiry, *, profile=_gold_path_available):
    """Shared by the standalone CLI and the service. Only verified photos qualify as a probability."""
    def unavailable(note):
        return dict(kind="unavailable", pct=None, label="暂无可靠概率", note=note)

    if not window or not isinstance(window, dict):
        return unavailable("缺少这处机位和山峰的受光预报。")
    if window.get("geometry") == "view_uncertain":
        return unavailable("峰顶与前山挨得很近，实际站位会影响能否看见，暂时算不出可靠概率。")
    if window.get("geometry") != "candidate":
        return unavailable("没有可核实的受光窗口，先看山脊遮挡和受光方向。")
    keys = (("site_id", "id"), ("peak_id", "peakId"), ("date", "day"), ("period", "kind"))
    start, end, at = (_gold_time(window.get(k)) for k in ("start", "end", "at"))
    if not (start and end and start < end and end >= now and (not expiry or end <= expiry)
            and str(start.date()) == str(end.date()) == card.get("day")
            and card.get("kind") in ("morning", "evening")
            and all(window.get(k) and window[k] == card.get(v) for k, v in keys)):
        return unavailable("时段已过或资料与本次查询不符。")
    calibrated = window.get("calibrated_photo_probability")
    if (expiry and isinstance(calibrated, dict) and calibrated.get("verified") is True
            and _gold_number(calibrated.get("pct"))
            and all(calibrated.get(k) == window[k] for k, _ in keys)):
        pct = calibrated["pct"]
        return dict(kind="calibrated", pct=pct, label=f"金山概率 {pct:g}%",
                    note="使用同机位、同山峰、同一时段的已校准预报。")
    e = window.get("evidence")
    if not isinstance(e, dict):
        e = {}
    votes, pct = e.get("models"), e.get("height_support")
    if (not at or not start <= at <= end or e.get("kind") != "height_path"
            or e.get("status") not in ("ready", "partial") or e.get("conditional_on_view") is not False
            or not _gold_number(pct) or not _gold_number(e.get("pct"))
            or e["pct"] != pct or not isinstance(votes, list) or not votes):
        if expiry and profile(window, expiry):
            return unavailable("有分层云量估算，但缺少同一时刻、同一高度可核对的多组预报，算不出云况支持率。"
                               "这场也没有可用的实拍校准结果，暂时算不出金山概率。")
        return unavailable("缺少同一时段、同一高度的可核实云量，也没有可用的实拍校准结果。")
    hour = (at + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
    if _gold_time(e.get("valid_time")) != hour or _gold_time(window.get("path_time")) != hour:
        return unavailable("云量和受光时段没有对齐。")
    # Match the actual eye-height recount, not the headroom above the camera.
    basis = e.get("basis") or "camera_column"
    if basis == "eye_height":
        eye, lens, vote = e.get("eye_vote"), e.get("lens"), votes[0]
        if (not isinstance(eye, dict) or not isinstance(lens, dict)
                or eye.get("basis") != basis or eye.get("kind") != "height_path"
                or _gold_time(eye.get("time")) != hour or eye.get("status") != e.get("status")
                or not _gold_number(eye.get("pct")) or eye["pct"] != pct
                or eye.get("models") != votes or len(votes) != 1 or not isinstance(vote, dict)
                or vote.get("archive") != "raw_members" or vote.get("name") != "ECMWF ENS"
                or vote.get("configured_n") != 51 or type(lens.get("route_n")) is not int
                or type(lens.get("route_pass_n")) is not int
                or (vote.get("n"), vote.get("hits")) != (lens["route_n"], lens["route_pass_n"])
                or not _gold_number(eye.get("height_m"), -500, 10000)
                or eye["height_m"] != lens.get("height_m")
                or (_gold_number(card.get("altitude"), -500, 10000)
                    and round(card["altitude"] + 1.7) != eye["height_m"])):
            return unavailable("眼高分层与六点投票资料不符。")
        if type(e.get("gfs_eye_pass")) is not bool or e["gfs_eye_pass"] is not e.get("gfs_pass"):
            return unavailable("同一整点的眼高或光路分层不完整，无法交叉核对。")
    elif (basis != "camera_column" or e.get("eye_vote") is not None
          or ("gfs_column_pass" in e and e["gfs_column_pass"] is not e.get("gfs_pass"))):
        return unavailable("云量统计口径不一致，暂时无法核对。")
    names, stamps, ratios = set(), [], []
    for vote in votes:
        if not isinstance(vote, dict):
            return unavailable("缺少有效的集合资料。")
        name, n, hits = vote.get("name"), vote.get("n"), vote.get("hits")
        configured = vote.get("configured_n")
        stamp = _gold_time(vote.get("fetched"))
        if (not isinstance(name, str) or not name.strip() or name.strip() in names
                or type(n) is not int or type(hits) is not int or type(configured) is not int
                or not 10 <= n <= configured or not 0 <= hits <= n
                or not stamp or stamp > now or stamp >= min(start, hour)):
            return unavailable("缺少有效的集合资料。")
        names.add(name.strip())
        stamps.append(stamp)
        ratios.append(hits / n)
    paths = e.get("path_fetched")
    fetched = [_gold_time(t) for t in paths] if isinstance(paths, list) else []
    if not fetched or any(not t or t > now or t >= min(start, hour) for t in fetched):
        return unavailable("光路预报更新时间待确认。")
    oldest = min(stamps)
    if max(now, max(fetched)) - oldest > timedelta(hours=3):
        return unavailable(f"集合资料采集于 {oldest:%m-%d %H:%M}，已超过三小时，等待更新。")
    if not expiry or hour > expiry:
        return unavailable("无法核实该整点的预报有效期。")
    if abs(100 * sum(ratios) / len(ratios) - pct) > .050001:
        return unavailable("集合比例与样本数不符。")
    if pct == 50 or type(e.get("gfs_pass")) is not bool or e["gfs_pass"] != (pct > 50):
        return unavailable("不同来源对云况没有一致判断。")
    if basis == "eye_height":
        title = "眼高光路云况支持"
        note = "按同一整点机位眼高、视线中点、峰顶和三个来光高度统计。"
    else:
        title = "云况支持"
        note = "机位采用头顶总云量作参考，不能判断眼前是否有云。"
    note += "支持率不能当作金山出现的概率。"
    if e["status"] == "partial":
        note += "部分样本缺失。"
    result = dict(kind="cloud_support", basis=basis, pct=pct, label=f"{title} {pct:g}%", note=note)
    if len(votes) == 1:
        result.update(hits=votes[0]["hits"], total=votes[0]["n"])
        result["label"] += f"（{result['hits']}/{result['total']}）"
    else:
        result["note"] += "不同预报来源等权计算。"
    return result


def peak_window(w, *, full_profile=False, now=None, expiry=None, altitude=None):
    result = compact(
        w,
        ("period", "peak", "start", "end", "geometry", "recommendation_grade", "recommendation_reason"),
    )
    # The legacy hourly cloud_path starts with a whole column. Only the
    # dedicated profile measures the camera ray at eye height.
    profile = w.get("light_profile")
    if isinstance(profile, dict) and profile:
        result["light_profile"] = (profile if full_profile else
                                   {k: v for k, v in profile.items() if k not in ("overhead_layers", "steps", "rays")})
    card = dict(id=w.get("site_id"), peakId=w.get("peak_id"), day=w.get("date"),
                kind=w.get("period"), altitude=altitude)
    now = now or datetime.now(BEIJING)
    report = golden_probability(card, w, now, expiry)
    result["probability"] = report
    assessment = golden_assessment(card, w, now, expiry)
    if assessment:
        result["assessment"] = assessment
        if result.get("recommendation_grade") == "unknown":
            result["recommendation_reason"] = assessment["summary"] + "。" + assessment["tip"]
    if report["kind"] == "cloud_support":
        result["cloud_support"] = {
            "metric": "金山光路云况支持率",
            "pct": report["pct"],
            "models": [
                compact(model, ("name", "hits", "n", "fetched")) for model in w["evidence"]["models"]
            ],
        }
    return result


def _brief_gold(target, item, windows, site, day, period, now, expiry):
    """Archived brief.pct may be stale even when the point forecast was just refreshed."""
    for field in ("pct", "metric", "fetched"):
        target.pop(field, None)
    peak = item.get("peak_id")
    matches = [w for w in windows if peak and w.get("site_id") == site["id"] and w.get("date") == day
               and w.get("peak_id") == peak and w.get("period") == period]
    card = dict(id=site["id"], peakId=peak, day=day, kind=period, altitude=site.get("z"))
    window = matches[0] if len(matches) == 1 else None
    now = now or datetime.now(BEIJING)
    report = golden_probability(card, window, now, expiry)
    target["probability"] = report
    assessment = golden_assessment(card, window, now, expiry)
    if assessment:
        target["assessment"] = assessment
        if item.get("grade") in (None, "unknown") or assessment["basis"] == "risk":
            target["summary"] = assessment["summary"]
    if report["kind"] == "cloud_support":
        fetched = min(_gold_time(m["fetched"]) for m in window["evidence"]["models"])
        target.update(metric="云况支持率", pct=report["pct"], fetched=fetched.isoformat())


WEATHER_FIELDS = ("cloud_pct", "temp_c", "wind_m_s", "precip_mm")
WEATHER_LIMITS = ((0, 100), (-100, 100), (0, 200), (0, 1000))


def weather_time(value):
    """Public point data sometimes use Beijing clock strings without an offset."""
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d", value):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(BEIJING) if stamp.tzinfo else stamp.replace(tzinfo=BEIJING)
    except (ValueError, OverflowError):
        return None


def model_hours(weather, model, day=None, *, now=None, expiry=None, hour=None):
    """Use one provider only. Ambiguous hours and invalid fields stay missing."""
    packets = weather.get("hourly_models")
    legacy = packets is None and isinstance(weather.get("samples"), list)
    packet = weather if legacy else packets.get(model) if isinstance(packets, dict) else None
    if (not isinstance(packet, dict) or packet.get("model", model) != model
            or packet.get("status") in ("outside", "expired")):
        return None, expiry, {}
    fetched = (weather.get("sources") or {}).get(model.upper()) if legacy else packet.get("fetched")
    taken = weather_time(fetched)
    if now and (fetched is not None or "fetched" in packet) and (not taken or taken > now):
        return None, expiry, {}
    if packet.get("valid_until") is not None:
        until = weather_time(packet["valid_until"])
        if not until or (now and until < now) or (taken and until < taken):
            return None, expiry, {}
        expiry = min(expiry, until) if expiry else until
    if day and expiry:
        last = (expiry - instant(day + "T00:00+08:00")).total_seconds() // 3600
    else:
        last = 23
    rows = {}
    seen = set()
    samples = packet.get("samples")
    if not isinstance(samples, (list, tuple)):
        return fetched, expiry, rows
    for row in samples:
        if not isinstance(row, (list, tuple)) or not row:
            continue
        h = row[0]
        if type(h) is not int or not 0 <= h <= min(23, last) or (hour is not None and h != hour):
            continue
        if h in seen:
            rows.pop(h, None)
            continue
        seen.add(h)
        if legacy:
            # Mixed releases have per-provider clouds, GFS-only surface data and no wind.
            if not 4 <= len(row) <= 6:
                continue
            row = [h, row[1 + MODELS.index(model)], row[4] if model == "gfs" and len(row) > 4 else None,
                   None, row[5] if model == "gfs" and len(row) > 5 else None]
        if 2 <= len(row) <= 5:
            values = list(row[1:]) + [None] * (5 - len(row))
            rows[h] = [v if type(v) in (int, float) and lo <= v <= hi else None
                       for v, (lo, hi) in zip(values, WEATHER_LIMITS)]
    return fetched, expiry, rows


def model_summary(weather, model, text, *, day=None, now=None, expiry=None):
    fetched, _, samples = model_hours(weather, model, day, now=now, expiry=expiry)
    rows = [[h, *values] for h, values in sorted(samples.items())]
    at = re.search(r"(?<!\d)(\d{1,2})(?:点|时|[:：]\d\d)", text)
    if at:
        h = int(at[1])
        if 1 <= h < 12 and re.search("下午|傍晚|晚上", text):
            h += 12
        rows = [row for row in rows if row[0] == h]
    elif re.search("清晨|上午|日出|早上", text):
        rows = [row for row in rows if 6 <= row[0] < 12]
    elif re.search("黄昏|傍晚|日落|夕阳", text):
        rows = [row for row in rows if 16 <= row[0] <= 20]
    elif "下午" in text:
        rows = [row for row in rows if 12 <= row[0] < 18]
    if not rows:
        return {"model": model, "status": "所选模式或时段缺测"}
    if day and not fetched:
        return {"model": model, "status": "所选模式缺少取数时间"}
    result = {"model": model, "fetched": fetched, "hours_bjt": [rows[0][0], rows[-1][0]]}
    if day:
        taken = weather_time(fetched)
        older = [r[0] for r in rows if taken and instant(f"{day}T{r[0]:02}:00+08:00") < taken]
        if older:
            result["retrospective_hours"] = older
            result["warning"] = "这些时刻早于取数时间，仅供回看。"
    for i, key in enumerate(WEATHER_FIELDS, 1):
        values = [r[i] for r in rows if r[i] is not None]
        if values:
            result[key] = {"min": min(values), "max": max(values), "hours": len(values)}
    if not any(key in result for key in WEATHER_FIELDS):
        result["status"] = "所选模式或时段缺测"
    return result


def daytime_weather(weather, model, day, now, expiry):
    """Match the site's 08–18 window, clipping only at known issue and expiry times."""
    fetched, expiry, samples = model_hours(weather, model, day, now=now, expiry=expiry)
    taken = weather_time(fetched)
    midnight = instant(day + "T00:00+08:00")
    lo = max(8, math.ceil((taken - midnight).total_seconds() / 3600)) if taken else 24
    hi = min(18, math.floor((expiry - midnight).total_seconds() / 3600)) if expiry else 18
    rows = [samples.get(h, [None] * 4) for h in range(lo, hi + 1)]
    if not any(v is not None for row in rows for v in row):
        return {"model": model, "summary": model.upper() + " 暂无白天预报", "status": "missing"}
    cloud, temp, wind, rain = [[v for v in col if v is not None] for col in zip(*rows)]
    n = len(rows)
    pct = math.floor(sum(cloud) / n + 0.5) if len(cloud) == n else None
    total = round(sum(rain), 2) if len(rain) == n else None
    condition = ("有降水" if any(v >= .1 for v in rain) else "微量降水" if any(rain)
                 else "预报不全" if pct is None or total is None else "晴" if pct <= 20
                 else "少云" if pct <= 35 else "多云" if pct < 80 else "阴")
    temperature = "气温不全" if temp else "暂无气温"
    if len(temp) == n:
        temperature = (f"{temp[0]:g}" if n == 1 else
                       f"{math.floor(min(temp)+.5)}～{math.floor(max(temp)+.5)}") + "°C"
    summary = f"{lo}时预报" if n == 1 else (f"{lo}–{hi}时 " if n != 11 else "") + condition
    return {"model": model, "fetched": fetched, "hours_bjt": [lo, hi],
            "status": "complete" if all(len(c) == n for c in (cloud, temp, wind, rain)) else "partial",
            "summary": summary + " · " + temperature,
            "cloud_pct": pct, "rain_mm": total}


def summarize(edition, text, model, now):
    info = compact(
        edition,
        ("region_source_fetched", "region_valid_until", "region_refresh_due_at", "generated", "dates"),
    )
    if instant(edition["region_valid_until"]) < now:
        return {**info, "error": "本期预报已过期。"}
    if instant(edition["generated"]) > now + timedelta(minutes=5):
        return {**info, "error": "请核对设备时钟和预报生成时间。"}
    if info.get("region_refresh_due_at") and instant(info["region_refresh_due_at"]) <= now:
        info["warning"] = "已过预计更新时间，当前仍为上次预报。"
    span = re.search(r"(?:未来|接下来|明天起|明天开始)([一二两三四五六1-6])天", text)
    if span and (LIXIAO_ROUTE.search(text) or lixiao_terms(text)):
        n = int(span[1]) if span[1].isdigit() else "一二三四五六".index(span[1].replace("两","二")) + 1
        first = now.date() + timedelta(days=int(span[0].startswith("明天")))
        parts = [summarize(edition, text.replace(span[0], (first+timedelta(days=i)).isoformat()), model, now)
                 for i in range(n)]
        if any("error" in part for part in parts):
            return {**info,"error":"部分日期或机位没有预报，请核对本期已收录的地点和日期。","daily":parts}
        return {**info,"daily":parts}
    if "明后天" in text:
        parts = [summarize(edition, text.replace("明后天", d), model, now) for d in ("明天", "后天")]
        if any("error" in part for part in parts):
            return {**info, "error": "明后两天的预报不完整，请核对日期和地点。", "daily": parts}
        return {**info, "daily": parts}
    try:
        day = ask_day(text, now.date())
    except ValueError:
        day = None
    if not day or str(day) not in edition["dates"] or day < now.date():
        return {**info, "error": "请指定预报范围内的一个日期。"}
    info["date"] = str(day)
    sites = [s for r in edition["regions"] for s in r["sites"]]
    text = re.sub("斯[丁汀][措错]", "斯丁措", text).replace("冷嘎错", "冷嘎措")
    aliases_by_name = {"四姑娘山猫鼻梁":"猫鼻梁", "塔公草原":"塔公", "折多山口":"折多山"}
    if "康定机场" not in text:
        aliases_by_name["康定 · 情歌广场"] = "康定"
    chosen = [s for s in sites if s["name"] in text or
              (s["name"] in aliases_by_name and aliases_by_name[s["name"]] in text)]
    corridor = lixiao_filter(sites, text)
    if corridor is not None:
        requested = lixiao_terms(text)
        if not requested:
            corridor = [s for s in corridor if s["id"] in ("p63","p68","p69")]
        if not corridor or requested and len(corridor) < len(requested):
            return {**info, "error": "本期预报没有收录所选的理小路机位，不能用其他地点的天气代替。"}
        chosen = corridor + [s for s in chosen if s["id"] not in LIXIAO_SITES]
        info["road_note"] = LIXIAO_NOTICE
    if "云海" in text:
        info["cloud_note"] = "总云量不能确定是否有云海。要看同一时刻云顶是否低于机位，山前有没有云挡住视线。"
    chosen = [
        s for s in chosen if not any(s["name"] != t["name"] and s["name"] in t["name"] for t in chosen)
    ]
    if not chosen:
        aliases = ("牛背山", "折多山", "四姑娘山", "九寨沟", "达古冰川", "黄龙", "八郎生都", "格聂之眼")
        chosen = [s for s in sites if any(a in text and s["name"].startswith(a) for a in aliases)]
    peaks = {p["name"] for s in sites for p in s.get("peaks", [])}
    windows = [w for w in edition.get("windows", []) if w["date"] == str(day)]
    peaks.update(w["peak"] for w in windows)
    peak = max((p for p in peaks if p in text), key=len, default=None)
    if not peak:
        peak = next(
            (b for a, b in (("贡嘎", "贡嘎主峰"), ("雅拉", "雅拉雪山"), ("格聂主峰", "格聂主峰")) if a in text), None
        )
    if peak:
        windows = [w for w in windows if w["peak"] == peak]
        info["peak"] = peak
    morning = re.search("日出|晨|早上|上午|明早", text)
    evening = re.search("日落|夕|傍晚|黄昏|明晚|下午", text)
    if bool(morning) != bool(evening):
        period = "morning" if morning else "evening"
        windows = [w for w in windows if w["period"] == period]
    if not chosen and peak:
        grade = {"strong": 0, "fair": 1, "marginal": 2, "poor": 3}
        ids = list(
            dict.fromkeys(
                w["site_id"]
                for w in sorted(windows, key=lambda w: grade.get(w.get("recommendation_grade"), 4))
            )
        )
        chosen = sorted((s for s in sites if s["id"] in ids), key=lambda s: ids.index(s["id"]))
    if not chosen:
        return {**info, "error": "请告诉我机位或雪山名称，如斯丁措或贡嘎主峰。"}
    info["matched_sites"] = len(chosen)
    info["sites"] = []
    expiry = instant(edition["region_valid_until"])
    for site in chosen[:3]:
        row = next(d for d in site["days"] if d["date"] == str(day))
        brief = row.get("brief") or {}
        weather = brief.get("weather") or {}
        result = {
            "site": site["name"],
            "day_weather": daytime_weather(weather, model or "icon", str(day), now, expiry),
        }
        if isinstance(site.get("z"), (int, float)):
            result["altitude_m"] = site["z"]
        if model:
            result["hourly_range"] = model_summary(weather, model, text, day=str(day), now=now, expiry=expiry)
        for key in ("sunrise", "sunset"):
            if brief.get(key):
                result[key] = compact(brief[key], ("at", "ridge_at", "blue_start", "blue_end"))
        for key, hint in (
            ("afterglow", "霞|傍晚|日落"),
            ("galaxy", "银河|星空|银心|拍星"),
            ("moon", "月相|月亮|满月|星空|银河"),
            ("comet", "彗星"),
            ("meteor", "流星"),
        ):
            if re.search(hint, text) and brief.get(key):
                item = compact(
                    brief[key], ("summary", "start", "end", "pct", "metric", "detail", "fetched")
                )
                if "summary" in item:
                    item["summary"] = view_summary(item["summary"])
                result[key] = item
        if peak:
            result["peak_windows"] = [peak_window(w, now=now, expiry=expiry, altitude=site.get("z"))
                                      for w in windows if w["site_id"] == site["id"]]
            if not result["peak_windows"]:
                result["peak_status"] = "还没有这座山当天在该机位的光照预报。"
        elif re.search("金山|金色|雪山|日出|日落|傍晚", text):
            for key in ("morning", "evening"):
                result[key] = compact(
                    brief.get(key, {}),
                    ("summary", "peak", "start", "end", "pct", "metric", "detail", "fetched"),
                )
                if "summary" in result[key]:
                    result[key]["summary"] = view_summary(result[key]["summary"])
                if result[key]:
                    _brief_gold(result[key], brief[key], edition.get("windows", []), site, str(day), key, now, expiry)
        info["sites"].append(result)
    return info


def ask_agent(text, model, *, site=None):
    """Opt-in online planning. Do not upload local files or workstation details."""
    if re.search(r"高反|高原反应|高原病|头痛|头晕|气短|胸闷|不舒服|血氧|病史|病历|发烧|吸氧|氧气瓶|恶心|心脏病|呼吸困难|走不稳|意识混乱|说话含糊|嗜睡|昏迷|急救|就医|医院|用药|吃药|失温|冻伤|体温|防晒|防嗮|防风衣|防冻|自查|身份证|住址|电话|微信|护照|(?:\d[ -]?){11,}", text):
        return {"ok": False, "source": "local", "error": "行前自查和健康信息请在本机查看，不会发给在线助手。",
                "reference": "references/highland.md"}
    payload = {"question": text, "model": model or "icon"}
    if site is not None:
        payload["site"] = site
    request = Request(BASE + "agent/ask", data=json.dumps(
        payload, ensure_ascii=False
    ).encode(), headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with build_opener(NoRedirect).open(request, timeout=AGENT_TIMEOUT) as r:
            raw = r.read(AGENT_RESPONSE_LIMIT + 1)
            if r.status != 200 or len(raw) > AGENT_RESPONSE_LIMIT:
                raise ValueError("响应异常")
        data = json.loads(raw)
        if not isinstance(data, dict) or type(data.get("ok")) is not bool:
            raise ValueError("响应异常")
        if not data["ok"]:
            return {"source": "assistant", "ok": False, "error": str(data.get("message") or "请补充地点或时间。")[:200]}
        if (data.get("engine") not in ("skills", "agentscope") or not isinstance(data.get("cards"), list)
                or len(data["cards"]) > 12 or (not data["cards"] and not
                    (isinstance(data.get("message"),str) and data["message"].strip()))):
            raise ValueError("响应异常")
        return {"source": "assistant", "ok": True, "result": data, "url": BASE + "outlook"}
    except INVALID:
        return {"source": "assistant", "ok": False, "error": "在线助手暂不可用。可改用 --web 查询公开预报。"}


# Structured requests resolve names against the catalogue before contacting
# any assistant. The only coordinates in the response belong to public sites.
KINDS = {
    "weather": "天气", "sunrise": "日出", "sunset": "日落",
    "morning": "日出金山", "evening": "日落金山", "afterglow": "晚霞",
    "blue_am": "清晨蓝调", "blue_pm": "晚蓝调", "moon": "赏月",
    "galaxy": "银河", "meteor": "流星雨", "comet": "彗星", "peak": "雪山遮挡",
}
KIND_ALIASES = {
    "白天天气": "weather", "逐时天气": "weather", "云量": "weather",
    "早蓝调": "blue_am", "日出蓝调": "blue_am", "日落蓝调": "blue_pm",
    "月相": "moon", "月亮": "moon", "星空": "galaxy",
    "雪山": "peak", "山峰": "peak", "遮挡": "peak",
    **{label: key for key, label in KINDS.items()},
}
SITE_ALIASES = {
    "塔公": "塔公草原", "康定": "康定 · 情歌广场", "康定城区": "康定 · 情歌广场",
    "猫鼻梁": "四姑娘山猫鼻梁", "折多山": "折多山口",
    "斯丁错": "斯丁措", "冷嘎错": "冷嘎措", "五花海": "九寨沟-五花海",
}
# Keep the camera IDs independent of the edition. Older offline releases must
# not turn a missing valley into a forecast for a neighbouring attraction.
LIXIAO_SITES = {
    "p60": ("朴头二道桥", "朴头镇二道桥", "理小路入口", "理县二道桥"),
    "p61": ("毕棚沟庄房村", "庄房村"),
    "p62": ("毕棚沟游客中心", "毕棚沟游客服务中心", "毕棚沟景区门口"),
    "p63": ("凉台沟口·阳光情人谷", "凉台沟口", "凉台沟", "凉台沟口阳光情人谷", "阳光情人谷", "凉台沟情人谷"),
    "p64": ("飞天瀑布段", "理小路飞天瀑布", "飞天瀑布"),
    "p65": ("岩之友营地", "岩之友"),
    "p66": ("原始森林瀑布段", "红石滩原始森林瀑布", "原始森林瀑布"),
    "p67": ("雷神王瀑布",),
    "p68": ("理小路红石滩段", "理小路红石滩", "理县红石滩", "凉台沟红石滩"),
    "p69": ("大二普", "大二普沟", "大二普营地", "大二普草甸", "大二浦"),
    "p70": ("结斯乡向花村", "结斯向花村", "向花村"),
    "p71": ("结斯沟长河坝", "结斯长河坝"),
    "p72": ("结斯乡",),
    "p73": ("结斯沟口理小路驿站", "理小路驿站", "结斯沟口", "陈麻子桥附近", "陈麻子桥"),
}
LIXIAO_ROUTE = re.compile(r"理小(?:公)?路|理县(?:到|至|去|往|→|-|—)小金|小金(?:县)?(?:到|至|去|往|→|-|—)理县|国道662线?|G662", re.I)
LIXIAO_REVERSE = re.compile(r"小金(?:县)?(?:到|至|去|往|→|-|—)理县|从小金(?:县)?(?:出发|进)")
LIXIAO_NOTICE = "理小路冬季可能临时管制。预报不能确认通车，出发前请查阿坝州路况和两端交警通知。"


def lixiao_terms(text):
    """Return named station IDs in order; use the more specific of overlapping names."""
    clean = re.sub(r"\s+", "", text)
    entries = []
    for sid, names in LIXIAO_SITES.items():
        for name in names:
            entries.extend((m.start(), -len(name), sid) for m in re.finditer(re.escape(name), clean))
        entries.extend((m.start(), -len(sid), sid) for m in re.finditer(
            rf"(?<![a-z0-9]){sid}(?![a-z0-9])", clean, re.I))
    if LIXIAO_ROUTE.search(clean) or entries:
        entries.extend((m.start(), -3, "p68") for m in re.finditer("红石滩", clean))
    if "毕棚沟" in clean:
        entries.extend((m.start(), -4, "p62") for m in re.finditer("游客中心", clean))
    ids, end = [], -1
    for start, length, sid in sorted(entries):
        if start >= end:
            if sid not in ids:
                ids.append(sid)
            end = start - length
    return ids


def lixiao_filter(sites, search):
    ids = lixiao_terms(search)
    if not ids and not LIXIAO_ROUTE.search(re.sub(r"\s+", "", search)):
        return None
    if not ids:
        ids = list(LIXIAO_SITES)
        if LIXIAO_REVERSE.search(search):
            ids.reverse()
    available = {s["id"]:s for s in sites}
    return [available[sid] for sid in ids if sid in available]


DAY_OFFSETS = {"今天": 0, "明天": 1, "后天": 2, "大后天": 3, "today": 0, "tomorrow": 1}


class StructuredError(ValueError):
    """A user-facing message, never the untrusted command line."""


def requested_days(value, count, today, *, limit=6):
    value = (value if value is not None else "今天").strip().lower()
    if type(count) is not int or not 1 <= count <= limit:
        raise StructuredError(f"--days 请选择 1 到 {limit} 天。")
    try:
        if value in DAY_OFFSETS:
            start = today + timedelta(days=DAY_OFFSETS[value])
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            start = date.fromisoformat(value)
        else:
            raise ValueError
        return [(start + timedelta(days=i)).isoformat() for i in range(count)]
    except (ValueError, OverflowError):
        raise StructuredError("--date 请使用有效的 YYYY-MM-DD、今天、明天或后天。") from None


def requested_kinds(value):
    result = []
    for key in re.split("[,，、]", value.lower()):
        key = key.strip()
        key = KIND_ALIASES.get(key, key)
        items = {"金山": ("morning", "evening"), "日照金山": ("morning", "evening"),
                 "蓝调": ("blue_am", "blue_pm"), "all": tuple(KINDS), "全部": tuple(KINDS)}
        for kind in items.get(key, (key,)):
            if kind not in KINDS:
                raise StructuredError("--kind 支持 " + "、".join(KINDS.values()) + " 或 all。")
            if kind not in result:
                result.append(kind)
    return result


def site_key(name):
    return re.sub(r"[\s·•.－_-]", "", name).casefold()


@lru_cache(maxsize=1)
def location_catalogue():
    """Resolve explicit CLI arguments with the same identifiers as station_options."""
    path = Path(__file__).resolve().parent.parent / "references/place-index.json"
    try:
        data = json.loads(path.read_bytes())
        aliases = {}
        for sid, place in data["places"].items():
            for alias in [place["name"], *place["aliases"]]:
                aliases.setdefault(site_key(alias), set()).add(sid)
        corridors = {site_key(label): record for record in data.get("corridor_filters", [])
                     for label in record["names"]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, {}
    return aliases, corridors


def site_match(place, term, include_area=False):
    keys = ("id", "name", "region", "location", "address") if include_area else ("id", "name")
    return any(term in site_key(place.get(field) or "") for field in keys)


def site_info(site, dates):
    return {"id": site["id"], "name": site["name"], "region": site.get("region"),
            "address": site.get("address") or site.get("location"), "location": site.get("location"),
            "lat": site.get("lat"), "lon": site.get("lon"), "altitude_m": site.get("z"),
            "dates": dates}


def select_site(sites, value):
    key = site_key(value)
    aliases, roads = location_catalogue()
    # A named area can collect several viewpoints without being a forecast point itself.
    if key in roads:
        raise StructuredError(roads[key]["note"] + "请用 --list-sites 查机位，再选一个 ID。")
    corridor = lixiao_filter(sites, value)
    if corridor is not None:
        if not corridor:
            raise StructuredError("这期预报没有收录所选的理小路机位，请先检查更新。")
        if len(lixiao_terms(value)) != 1:
            raise StructuredError("理小路有多个机位。请先用 --list-sites 理小路，再选一个名称或 ID。")
        return corridor[0]
    name = site_key(SITE_ALIASES.get(value.strip(), value))
    exact = [s for s in sites if key == s["id"].casefold()]
    exact = exact or [s for s in sites if site_key(s["name"]) == name]
    hits = exact or ([s for s in sites if s["id"] in aliases[key]] if key in aliases else
                     [s for s in sites if len(key) >= 2 and site_match(s, key)])
    if len(hits) != 1:
        options = "、".join(f'{s["name"]}({s["id"]})' for s in hits[:8])
        raise StructuredError("请用 ID 区分机位。" + options if hits else "未匹配到机位，请用 --list-sites 先查登记名或 ID。")
    return hits[0]


def selected_weather(weather, model, day, *, now=None, expiry=None):
    fetched, _, samples = model_hours(weather, model, day, now=now, expiry=expiry)
    rows = [{"time": f"{day}T{h:02}:00+08:00", "cloud_pct": cloud, "temp_c": temp,
             "wind_m_s": wind, "precip_mm": rain}
            for h, (cloud, temp, wind, rain) in sorted(samples.items())]
    taken = weather_time(fetched)
    complete = taken and len(rows) == 24 and all(None not in values for values in samples.values())
    has_data = any(v is not None for values in samples.values() for v in values)
    result = {"model": model, "fetched": fetched, "hourly": rows,
              "status": "complete" if complete else "partial" if has_data else "missing"}
    if rows and not taken:
        result["warning"] = "缺少取数时间，无法确认预报时效。"
    elif taken:
        earlier = [h for h in sorted(samples) if instant(f"{day}T{h:02}:00+08:00") < taken]
        if earlier:
            result.update(retrospective_hours=earlier, warning="这些时刻早于取数时间，仅供回看。")
    return result


def extended_station(edition, site, axis, now):
    """Only accept the website's versioned extended board for this exact traveller edition."""
    release = json.loads(download("release.json", 16384))
    version = release.get("extended_version")
    if not isinstance(version, str) or not re.fullmatch("[0-9a-f]{16}", version):
        raise StructuredError("官网还没有本期十五日趋势，请先查六日预报。")
    if (release.get("audience") != "traveller" or release["outlook_generated"] != edition["generated"]
            or release["forecast_fetched"] != edition["source_time"]
            or any(release[k] != edition[k] for k in ("dates", "region_source_fetched", "region_valid_until"))):
        raise StructuredError("十五日趋势与六日预报期次不同，请加 --refresh 后重试。")
    raw = download("feeds/gold/extended.json?v=" + version, 4_000_000)
    if hashlib.sha256(raw).hexdigest()[:16] != version:
        raise StructuredError("十五日趋势校验失败，请稍后重试。")
    board = json.loads(raw)
    ids = {s["id"] for r in edition["regions"] for s in r["sites"]}
    station = board["table"][site["id"]]
    if (board["issued"] != edition["generated"] or board["isoDates"] != axis
            or set(board["table"]) != ids or release["sites"] != len(ids)
            or not instant(board["issued"]) <= instant(board["fetched"]) <= now + timedelta(minutes=5)
            or any(not _gold_number(station[k], site[k] - tolerance, site[k] + tolerance) for k, tolerance in
                   (("lat", 1e-5), ("lon", 1e-5), ("z", 1)))
            or [row["sky"]["date"] for row in station["days"]] != axis):
        raise StructuredError("十五日趋势的日期、机位或取数时间不一致，请稍后重试。")
    note = board["extension"]["note"]
    if not isinstance(note, str) or len(note) > 240:
        raise StructuredError("十五日趋势来源说明异常。")
    phase = board.get("phaseForecast")
    windows = {}
    if (isinstance(phase, dict) and phase.get("fetched") == board["fetched"]
            and isinstance(phase.get("days"), dict)):
        windows = phase["days"].get(site["id"], {})
    return station["days"], windows, {"issued": board["issued"], "fetched": board["fetched"], "version": version,
                             "source_note": note, "surface_model": "gfs",
                             "warning": "第七至十五天仅供参考，临近出发请复核。气温、风速及降水取 GFS，云量见逐时来源。"}


def trend_weather(row, day, meta, windows):
    """Display the published values. Never relabel a combined or single-source curve as ICON."""
    cloud, wx, sources = row["cloud"], row["wx"], row.get("cloudSource")
    if (not isinstance(cloud, list) or not isinstance(wx, list) or len(cloud) != 24 or len(wx) != 24
            or (sources is not None and (not isinstance(sources, list) or len(sources) != 24))):
        raise StructuredError("十五日趋势的逐时记录不完整。")
    # Early days carry a board-wide cutover note instead of a per-hour source array.
    cuts = re.findall(r"(\d{1,2})/(\d{1,2}) (\d{1,2})时起云量仅(IFS|GFS|ICON)", meta["source_note"])
    start = instant(meta["issued"]).date()
    transitions = []
    for month, dom, hour, model in cuts:
        year = start.year + (int(month) < start.month)
        transitions.append((datetime(year, int(month), int(dom), int(hour), tzinfo=BEIJING), model))
    hourly = []
    for h, values in enumerate(wx):
        if not isinstance(values, list) or len(values) != 4:
            raise StructuredError("十五日趋势的天气字段不完整。")
        when = f"{day}T{h:02}:00+08:00"
        source = sources[h] if sources is not None else next(
            (m for t, m in reversed(transitions) if instant(when) >= t), "ICON+IFS" if transitions else "未标明")
        if source not in ("ICON+IFS", "ICON", "IFS", "GFS", "未标明", None):
            raise StructuredError("十五日趋势的云量来源不明。")
        c, temp, wind, rain = [v if type(v) in (int, float) and lo <= v <= hi else None
                              for v, (lo, hi) in zip([cloud[h], *values[1:]], WEATHER_LIMITS)]
        hourly.append(dict(time=when, cloud_pct=c, cloud_source=source if c is not None else None,
                           temp_c=temp, wind_m_s=wind, precip_mm=rain))
    count = sum(r[k] is not None for r in hourly for k in ("cloud_pct", "temp_c", "wind_m_s", "precip_mm"))
    weather = {"model": "trend", "fetched": meta["fetched"], "hourly": hourly,
               "status": "complete" if count == 96 else "partial" if count else "missing"}
    phase = windows.get(day) if isinstance(windows, dict) else None
    if count and isinstance(phase, dict):
        for key, label in (("snow", "snow_window"), ("clear", "clear_after_snow_window")):
            value = phase.get(key)
            if (isinstance(value, str) and len(value) <= 120 and
                    re.fullmatch(r"\d\d–\d\d 时(?:、\d\d–\d\d 时)*", value)
                    and all(0 <= int(a) < int(b) <= 24 for a, b in re.findall(r"(\d\d)–(\d\d)", value))):
                weather[label] = value
    return {"date": day, "weather": weather}


def solar_hour(item, day):
    """Check the published sample against the nearest hour of the actual ridge crossing."""
    event = weather_time(item.get("ridge_at") or item.get("at"))
    hour = weather_time(item.get("sample_at"))
    if not event or event.date().isoformat() != day or not hour:
        return None
    nearest = (event + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
    return hour if hour == nearest else None


def solar_status(item, hour, fetched, now, expiry):
    event = weather_time(item.get("ridge_at") or item.get("at"))
    taken = weather_time(fetched)
    if not event or not hour:
        return "missing"
    if item.get("status") in ("expired", "outside") or (expiry and max(event, hour) > expiry):
        return "outside"
    if not taken or taken >= event or taken > hour or (now and taken > now):
        return "missing"
    return "forecast"


def structured_day(site, row, windows, kinds, model, *, now=None, expiry=None, rows=None):
    day = row["date"]
    result = {"date": day}
    brief = row.get("brief") or {}
    for kind in kinds:
        item = brief.get(kind) or {}
        if kind == "weather":
            result[kind] = selected_weather(item, model, day, now=now, expiry=expiry)
        elif kind == "peak":
            peaks = (site.get("peaks") or []) + (site.get("other_peaks") or [])
            result[kind] = [compact(p, ("id", "name", "z", "distance_km", "bearing", "altitude_deg",
                                        "status", "outside_standard_range", "critical_km")) for p in peaks]
        elif kind in ("blue_am", "blue_pm"):
            sun = brief.get("sunrise" if kind == "blue_am" else "sunset") or {}
            result[kind] = {"start": sun.get("blue_start"), "end": sun.get("blue_end")}
        elif kind in ("sunrise", "sunset"):
            solar = compact(item, ("at", "ridge_at", "ridge_status", "az", "ridge_az", "blue_start", "blue_end"))
            hour = solar_hour(item, day)
            fetched, cloud = None, None
            cutoff = expiry
            if hour:
                sample_day = hour.date().isoformat()
                source = row if sample_day == day else (rows or {}).get(sample_day, {})
                weather = (source.get("brief") or {}).get("weather") or {}
                fetched, cutoff, samples = model_hours(weather, model, sample_day, now=now, expiry=expiry,
                                                        hour=hour.hour)
                cloud = samples.get(hour.hour, [None])[0]
            status = solar_status(item, hour, fetched, now, cutoff)
            if status != "forecast":
                cloud = None
            elif cloud is None:
                status = "missing"
            event = weather_time(item.get("ridge_at") or item.get("at"))
            if item.get("status") == "past" or (event and now and event < now):
                status = "past"
            result[kind] = {**solar, "model": model, "sample_at": hour.isoformat(timespec="minutes") if hour else None,
                            "cloud_pct": cloud, "fetched": fetched if cloud is not None else None, "status": status}
        else:
            result[kind] = compact(item, ("summary", "detail", "grade", "peak", "peak_id", "start", "end",
                                                 "best", "sky_start", "sky_end", "metric", "pct", "fetched",
                                                 "cloud_pct", "phase", "illumination_pct", "sample_at",
                                                 "azimuth_deg", "altitude_deg", "target", "magnitude", "name"))
            if "summary" in result[kind]:
                result[kind]["summary"] = view_summary(result[kind]["summary"])
            if kind in ("morning", "evening"):
                _brief_gold(result[kind], item, windows, site, day, kind, now, expiry)
                result[kind]["windows"] = [
                    {**peak_window(w, full_profile=True, now=now, expiry=expiry, altitude=site.get("z")),
                     **compact(w, ("peak_id", "at", "face_lit_pct", "path_time", "path_model",
                                                      "cloud_path"))}
                    for w in windows if w["site_id"] == site["id"] and w["date"] == day and w["period"] == kind
                ]
    return result


def _structured_source(args, listing):
    """Use read-only desktop calls when requested. Never fetch an online fallback in local-only mode."""
    path = None
    if not (args.web or args.refresh or args.agent or (listing and not args.client and not args.local_only)):
        try:
            path = find_cli(args.client)
            if path:
                request = {"action": "outlook.list", "limit": 100}
                data = control(path, request)
                if not args.no_show and not listing and data.get("error") == "wrong_page":
                    if control(path, {"action": "open.outlook"}).get("ok"):
                        data = control(path, request)
                if data.get("ok"):
                    return path, data, data["stations"], {}
        except INVALID + (subprocess.TimeoutExpired,):
            pass
    if args.local_only:
        raise StructuredError("无法读取本机机位，请在 Windows 客户端打开预报页。")
    edition, updates = forecast(force=args.refresh)
    if not edition:
        raise StructuredError(updates.get("error") or "没有可用的公开预报。")
    sites = [{**s, "region": r["name"]} for r in edition["regions"] for s in r["sites"]]
    return None, edition, sites, {"updates": updates}


def structured(args):
    defaults = dict(query=None, site=None, date=None, days=None, kind=None, list_sites=None,
                    model=None, web=False, agent=False, refresh=False, local_only=False,
                    no_show=False, link_only=False, client=None, install_guide=False, check_updates=False)
    args = argparse.Namespace(**{**defaults, **vars(args)})
    now = datetime.now(BEIJING)
    listing = args.list_sites is not None
    if args.query is not None or args.link_only or args.install_guide or args.check_updates:
        raise StructuredError("结构化查询请单独使用 --site 或 --list-sites。")
    if listing:
        if args.agent or any(v is not None for v in (args.site, args.date, args.days, args.kind)):
            raise StructuredError("--list-sites 仅接受可选的地区或机位筛选词，请勿同时指定查询参数。")
        search = question(args.list_sites) if args.list_sites else ""
    else:
        if not args.site:
            raise StructuredError("请用 --site 指定机位，或先用 --list-sites 查看可选地点。")
        search = question(args.site)
        days = requested_days(args.date, args.days if args.days is not None else 1, now.date(),
                              limit=15 if args.web else 6)
        kinds = requested_kinds(args.kind if args.kind is not None else "weather")
        if args.agent and len(days) * len(kinds) > 12:
            raise StructuredError("在线助手一次最多查 12 项。需要完整逐日资料请改用 --web。")
    path, edition, sites, metadata = _structured_source(args, listing)
    model = args.model or "icon"
    expiry = edition.get("region_valid_until")
    end = str(instant(expiry).date()) if expiry else None
    available = [d for d in edition["dates"] if d >= str(now.date()) and (not end or d <= end)]
    report = {"source": "client" if path else "public", "url": BASE + "outlook", **metadata}
    result = {"dates": available, "timezone": "Asia/Shanghai", "valid_until": expiry,
              **compact(edition, ("generated", "source_time", "region_source_fetched", "region_refresh_due_at"))}
    if not available or (expiry and instant(expiry) < now):
        raise StructuredError("本期预报已过期，请先更新。")
    if listing:
        key = site_key(search)
        aliases, corridors = location_catalogue()
        matches = lixiao_filter(sites, search)
        if key in corridors:
            record = corridors[key]
            available_sites = {s["id"]:s for s in sites}
            matches = [available_sites[sid] for sid in record["sites"] if sid in available_sites]
            result["road_note"] = record["note"]
        if matches is None:
            matches = [s for s in sites if not key or s["id"] in aliases.get(key, ()) or site_match(s, key, True)
                       or site_key(s["name"]) == site_key(SITE_ALIASES.get(search, search))]
        result.update(sites=[site_info(s, available) for s in matches], count=len(matches))
        return {**report, "ok": True, "result": result}
    extended = args.web and days[-1] > available[-1]
    axis = requested_days(edition["dates"][0], 15, now.date(), limit=15) if extended else available
    if days[0] < available[0] or any(d not in axis for d in days):
        return {**report, "ok": False, "error": "请求超出预报覆盖范围，请按可用日期重新选择。", "result": result}
    site = select_site(sites, search)
    if extended:
        if kinds != ["weather"] or args.model:
            raise StructuredError("第七至十五天仅支持官网天气趋势，请使用 --web --kind 天气 且不指定 --model。")
        try:
            trend_rows, phase_windows, result["trend"] = extended_station(edition, site, axis, now)
        except StructuredError:
            raise
        except INVALID:
            raise StructuredError("本期十五日趋势暂不可用或校验失败，请稍后重试。") from None
        result["forecast_dates"] = available
        result["trend"]["dates"] = axis[6:]
        available = [d for d in axis if d >= str(now.date())]
    result.update(site=site_info(site, available), dates=days, kinds=kinds, model=model)
    if extended:
        result["model"] = "mixed" if days[0] in edition["dates"] else "trend"
    labels = "，".join(KINDS[k] for k in kinds)
    schedule = "，".join(d + " " + labels for d in days)
    if args.agent:
        # Put only a catalogue ID into the existing site field. Names like
        # “红原月亮湾” would otherwise be read as a second request for moonrise.
        reply = ask_agent(question("当前机位，" + schedule), model, site=site["id"])
        if reply["ok"]:
            data = reply["result"]
            expected = {(site["id"], d, k) for d in days for k in kinds}
            actual = {(c.get("id"), c.get("day"), c.get("kind")) for c in data["cards"]}
            if actual != expected or data.get("model") != model:
                raise StructuredError("在线解析的机位、日期或项目与请求不符，请改用 --web 查看原始预报。")
            data["site"] = result["site"]
        return reply

    text = site["name"] + "，" + schedule
    rows = {d["date"]: d for d in site.get("days", [])}
    result["daily"] = []
    issued = edition.get("generated")
    for day in days:
        if extended and day not in edition["dates"]:
            result["daily"].append(trend_weather(trend_rows[axis.index(day)], day, result["trend"], phase_windows))
            continue
        windows = edition.get("windows", [])
        if path:
            packet = control(path, {"action": "outlook.get", "site": site["id"], "date": day})
            if not packet.get("ok") or packet.get("site") != site["id"] or packet.get("date") != day:
                raise StructuredError("客户端未返回指定机位和日期，请核对预报页。")
            # outlook.list can omit the issue timestamp. Do not assess a
            # newer or older detail packet against the list's validity window.
            packet_expiry = packet.get("region_valid_until")
            if ((issued is not None and issued != packet.get("issued")) or
                    (expiry and packet_expiry is not None and instant(expiry) != instant(packet_expiry))):
                raise StructuredError("查询过程中预报已更新，请重试。")
            issued = packet.get("issued")
            windows = packet.get("windows", [])
            rows[day] = {"date": day, "brief": packet.get("brief")}
            site = {**site, "peaks": packet.get("peaks", [])}
        if day not in rows:
            raise StructuredError("该机位缺少所选日期的预报。")
        result["daily"].append(structured_day(site, rows[day], windows, kinds, model, now=now,
                                              expiry=instant(expiry) if expiry else None, rows=rows))
    result["generated"] = issued
    if path:
        result["shown"] = False
    if extended:
        report["url"] = BASE + "?daily=1#windows"
    elif len(text.encode("utf-16-le")) <= 360:
        report["url"] = link(text)
        if path and not args.no_show:
            shown = desktop(path, text, model, True)
            result["shown"] = bool(shown.get("ok") and shown.get("shown"))
    return {**report, "ok": True, "result": result}


def _check_event(card, local, when, model):
    """Bind the selected time to the same local event, never to prose from the agent."""
    kind, peak, day = card["kind"], card.get("peakId"), card["day"]
    brief = local["brief"]
    item = brief.get(kind) or {}
    if peak:
        summit = next((p for p in local["peaks"] if p["id"] == peak), None)
        if not summit:
            raise StructuredError("客户端没有这组机位和雪山，请核对版本。")
        if kind == "peak":
            return
        if summit.get("has_sightline") is False or summit.get("status") not in ("potentially_visible", "uncertain"):
            if summit.get("status") == "blocked" and summit.get("has_sightline") is not False:
                raise StructuredError("山顶被前山挡住了，请换个机位。")
            raise StructuredError("还不能确认这里能否看到山顶，请先核对机位。")
        window = next((w for w in local.get("windows", ()) if w.get("site_id") == local["site"]
                       and w.get("date") == day and w.get("period") == kind and w.get("peak_id") == peak), None)
        item = window or (item if item.get("peak_id") == peak else {})
    if kind == "weather":
        rows = selected_weather(item, model, day)["hourly"]
        if when.minute or not any(instant(row["time"]) == when and any(v is not None for k, v in row.items()
                                  if k != "time") for row in rows):
            raise StructuredError("客户端所选模式在该时刻缺测，请换一张卡片。")
        return
    if kind in ("sunrise", "sunset"):
        start = end = item.get("ridge_at") or item.get("at")
        if item.get("ridge_status") == "blocked":
            raise StructuredError("该时刻太阳被山脊遮挡，无法确认日出日落窗口。")
    elif kind in ("blue_am", "blue_pm"):
        solar = brief.get("sunrise" if kind == "blue_am" else "sunset") or {}
        start, end = solar.get("blue_start"), solar.get("blue_end")
    else:
        start, end = item.get("start"), item.get("end")
    if not start or not end or not instant(start) <= when <= instant(end):
        raise StructuredError("卡片时刻与客户端的观景窗口不符，请刷新预报后重试。")


def demonstrate(packet, index, client, mode, model):
    """Display one card by ID using only local, allow-listed read and view operations."""
    cards = packet.get("cards")
    if (packet.get("ok") is not True or packet.get("engine") not in ("skills", "agentscope")
            or not isinstance(cards, list) or type(index) is not int or not 1 <= index <= len(cards) <= 12):
        raise StructuredError("没有对应编号的卡片，请按本次返回顺序从 1 开始选择。")
    card = cards[index - 1]
    sid, day, kind, peak = card["id"], card["day"], card["kind"], card.get("peakId")
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sid) or kind not in KINDS or model not in MODELS
            or mode not in ("calendar", "scene") or packet.get("model") != model
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)):
        raise StructuredError("卡片的机位、日期、项目或天气模式不符合要求。")
    if kind in ("peak", "morning", "evening"):
        if not isinstance(peak, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", peak):
            raise StructuredError("此卡片缺少已登记的目标雪山。")
    elif peak is not None:
        raise StructuredError("该项目不接受额外雪山参数。")
    first = date.fromisoformat(day)
    now = datetime.now(BEIJING)
    issued = instant(packet["generated"])
    if issued > now + timedelta(minutes=5) or first > now.date() + timedelta(days=5):
        raise StructuredError("卡片超出当前预报范围。")
    when = None
    if kind == "peak":
        if mode == "scene" or "when" in card or first < now.date():
            raise StructuredError("雪山方位卡没有拍摄时刻，请选有效日期的风景点位。")
    else:
        stamp = card.get("when")
        if not isinstance(stamp, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}\+08:00", stamp):
            raise StructuredError("该卡片没有可核对的北京时间，无法展示。")
        when = instant(stamp)
        overnight = kind in ("moon", "galaxy", "meteor", "comet") and when.hour < 12
        if (when.date() < now.date() or when.date() != first and not (
                overnight and when.date() == first + timedelta(days=1))):
            raise StructuredError("卡片日期与观景时刻不符。")
    path = find_cli(client)
    if not path:
        raise StructuredError("请在 Windows 电脑上打开客户端，并指定正确目录。")

    def call(action, **fields):
        result = control(path, {"action": action, **fields})
        if result.get("ok") is not True:
            raise StructuredError("客户端未完成展示，请检查当前页面、程序版本和预报资料。")
        return result

    caps = call("capabilities")
    actions = caps["actions"]
    needed = {"status", "open.outlook", "outlook.get"}
    needed.update({"outlook.show"} if mode == "calendar" else {"open.scene","scene.set","scene.get"})
    if caps.get("protocol") != 1 or not needed.issubset(actions):
        raise StructuredError("客户端不支持所选展示方式，请检查更新。")
    status = call("status")
    if status.get("version") != caps.get("version") or instant(status["outlook_generated"]) != issued:
        raise StructuredError("客户端与在线预报版本不一致，请先同步数据再试。")
    if status.get("page") != "outlook" and call("open.outlook").get("ready") is not True:
        raise StructuredError("客户端风景点位还未就绪。")
    local = call("outlook.get", site=sid, date=day)
    # A single direct forecast adds days to the whole calendar. Its presence
    # does not replace the regional edition's issue, expiry or event windows.
    if (local.get("page") != "outlook" or local["site"] != sid or local["name"] != card["name"]
            or local["date"] != day or instant(local["issued"]) != issued
            or instant(local.get("region_source_fetched") or local["fetched"]) != instant(packet["fetched"])):
        raise StructuredError("客户端机位或预报批次与卡片不一致，未展示。")
    expiry = instant(local["region_valid_until"])
    if expiry < now or first > expiry.date() or (when and when > expiry):
        raise StructuredError("观景时刻已超出天气预报有效期。")
    _check_event(card, local, when, model)
    target = dict(site=sid, model=model)
    if peak:
        target["peak"] = peak
    if mode == "calendar":
        target.update(date=day, kind=kind, issued=local["issued"])
        current = call("outlook.show", **target)
        verified = current.get("page") == "outlook" and current.get("shown") is True
    else:
        if call("open.scene").get("ready") is not True:
            raise StructuredError("3D 现场还未就绪。")
        target["when"] = when.strftime("%Y-%m-%dT%H:%M")
        call("scene.set", **target)
        current = call("scene.get")
        verified = current.get("page") == "scene" and current.get("playing") is False
        if current.get("forecast_issued"):
            verified = verified and instant(current["forecast_issued"]) == issued
    if not verified or not all(current.get(k) == v for k, v in target.items()):
        raise StructuredError("客户端返回的画面与所选卡片不一致，未确认展示。")
    return {"shown": True, "index": index, "mode": mode, "kind": kind, "day": day, **target}


FIELD_GUIDE = Path(__file__).resolve().parents[1] / "references" / "field-guide.md"
WIKI_SUPPLEMENTS = ("hiking-photo.md", "western-loops.md", "field-production.md", "western-terms.md")

# Phrases map to words in question titles. Bundled guides are the only source
# of answers, links and validity dates. No query is used as a filename.
WIKI_TOPICS = {
    "康定多云": "康定 情歌广场 折多山 折多山口 红海子 p01 p05 honghaizi 云海 云高 多云",
    "防晒": "防晒 防嗮 防风 保暖 穿什么 衣服 太阳镜 紫外线 雪地 帽子",
    "姑弄村": "雅拉 雅拉雪山 亚拉雪山 塔公草原 姑弄村 八郎生都 p11 p09 河谷 前景",
    "带爸妈": "四姑娘山 四姑娘 双桥沟 红杉林 p23 老人 长辈 父母 爸妈 带娃 观光车 末班 关门 入园 闭园",
    "锅庄坪": "四姑娘山 锅庄坪 海子沟 p25 扎营 露营 帐篷 过夜 夜爬 穿越 防火期",
    "九寨沟": "九寨 镜海 五花海 无人机 禁飞 航拍 候补 门票",
    "猫鼻梁": "猫鼻梁 p22 幺妹峰 幺妹 四姑娘山 航拍 复刻 同款 地面视角 受光 遮挡 山脊 蓝调 日落 背光",
    "牛背山": "牛背山 p18 云海 白茫茫 云顶 云层 多云",
    "峰顶和前山": "峰顶和前山 山顶可能被挡 阳光可能被挡 通视临界 通世透界 山脊可能挡住 地形通视 视线临界 来光方向 山脊挡光",
    "受光面积和支持率": "受光面积 支持率 云况支持率 受光比例 云量 金山概率 成功率 几率",
    "鱼子西和塔公": "鱼子西 鱼子溪 yuzixi 塔公 p13 银河 星空 观星 月光 转场 金山 连拍 赶场",
    "汉服": "甲根坝 换衣 更衣 换装 汉服 走几分钟 溪桥 白裙",
    "双人cos": "双桥沟 cos 约拍 商拍 商业 许可 收费拍 披风 妆造 化妆 试拍 合影 合照 自拍 脚架 道具 收队",
    "草甸": "甲根坝 草甸 倒影 花期 花田 取景点",
    "串联几处": "新都桥 鱼子西 自驾 赶路 迟到 多站 转场 一天跑 串联 顺路",
    "第一班车": "首班 头班 第一班 接驳 住宿 住哪 民宿 酒店 住到 行李 排队 沟口",
    "少走路": "四姑娘山 四姑娘 双桥沟 长坪沟 选沟 少走 省力 轻松 幺妹峰 么妹峰 幺姑娘 观光车",
    "四姑娜措": "双桥沟 红杉林 四姑娜措 四姑娜错 倒影 湖面 半天 p23",
    "木骡子": "长坪沟 木骡子 木骡子营地 枯树滩 喇嘛寺 徒步 走多远 几公里 折返 往返 栈道 爬升 p24",
    "毕棚沟": "长坪沟 毕棚沟 长穿毕 长坪穿毕 穿越 穿到 冬季 防火期 上海子 p40",
    "木雅金塔": "塔公 塔公草原 雅拉 亚拉 雅拉雪山 亚拉雪山 日照金山 木雅金塔 金塔 同框 爬坡 p13",
    "拍光影": "塔公 新都桥 光影 杨树 河谷 秋色 傍晚 xinduqiao",
    "川西大环线和小环线": "川西大小环线 大小环线 川西环线 川西环游 川西小环游 川西大环游 小环游 大环游 川西小环 川西大环 区别 自驾怎么选",
    "小环线正穿还是反穿": "正反穿 正穿 反穿 反着走 倒着走 顺走 顺时针 逆时针 进出 顺逆时针 亮点 结合天气",
    "外景踩点": "踩点 探路 勘景 踩线 外景 取景 踩机位 山头 机位 山头机位 旅拍",
    "理小路怎么走": "理小路 理县到小金 小金到理县 g662 冬管 管制 封路 结冰 理小隧道 驿站 陈麻子桥",
    "凉台沟和大二普": "理小路 凉台沟 凉台沟口 阳光情人谷 大二普 大二浦 理小路红石滩 红石滩 p63 p68 p69",
    "只有3天": "康定 泸定 木格措 木格错 3天 三天 3日 三日 周末 短途 自驾",
    "小环线7天": "川西小环线 小环线 大小环线 7天 七天 7日 七日 一周 自驾 丹巴 甲居藏寨 中路藏寨 塔公 四姑娘山",
    "10天只想看": "10天 十天 10日 十日 稻城亚丁 亚丁 南线往返 川藏南线 南线 g318 理塘 洛绒牛场",
    "大环线14天": "川西大环线 大环线 大小环线 14天 十四天 14日 十四日 两周 北进南出 北线进南线回 川藏北线 北线 g317 色达 马尔康 甘孜县 新龙",
    "通告单": "cos coser cosplay 旅拍 外景 选景 取景 通告 通告单 通告表 拍摄计划 排期 角色照 环境照 满月 月亮 雪山配月 月山同框",
    "拆分预算": "四人 4人 自驾 外拍 预算 成本 开销 花费 费用 分摊 aa 行李 装车 装载 后备箱 后备厢 车型",
    "同款构图": "同款 实拍 复盘 照搬 构图 复刻 参考图 同款能复刻 同款怎么拍",
}


def _wiki_key(text):
    return re.sub(r"[^a-z0-9\u3400-\u9fff]", "", unicodedata.normalize("NFKC", text).casefold())


def _wiki_questions(path):
    """Keep headings and answer boundaries local to each trusted guide."""
    content = path.read_text(encoding="utf-8-sig")
    headings = list(re.finditer(r"^(##|###) (.+)$", content, re.M))
    section = ""
    for i, heading in enumerate(headings):
        title = heading[2].strip()
        if heading[1] == "##":
            section = title
            continue
        if not title.endswith(("？", "?")):
            continue
        end = headings[i+1].start() if i+1 < len(headings) else len(content)
        body = content[heading.end():end].strip()
        if body:
            yield {"file": "references/" + path.name, "section": section, "question": title}, body


def _wiki_stations(keyword, labels):
    """Resolve registered names only. A longer label owns its whole span."""
    text = unicodedata.normalize("NFKC", keyword).casefold().strip().rstrip("?!。")
    key = site_key(text)
    if key in labels:
        owners = labels[key]
        return (list(owners) if len(owners) == 1 else []), ""

    # Keep short names such as 康定 and 塔公 for whole-label searches. An
    # airport, temple or grassland can have a different registered station.
    candidates = [label for label in labels if len(label) >= 3 and label in key]
    candidates.sort(key=len, reverse=True)
    found = []
    for label in candidates:
        if label not in key:
            continue
        if label.isascii() and not re.search(r"(?<![a-z0-9])" + label + r"(?![a-z0-9])", text):
            continue
        if len(labels[label]) == 1:
            found.append((key.index(label), next(iter(labels[label]))))
        key = key.replace(label, " " * len(label))
    return list(dict.fromkeys(sid for _, sid in sorted(found))), key


def _wiki_station_items(keyword, faq):
    """Optional local data. No script imports, network, or user-supplied paths."""
    try:
        places = json.loads(FIELD_GUIDE.with_name("place-index.json").read_bytes())["places"]
        labels = {}
        for sid, place in places.items():
            for value in [sid, place["name"], *place["aliases"]]:
                label = _wiki_key(value)
                if label:
                    labels.setdefault(label, set()).add(sid)
        sites, rest = _wiki_stations(keyword, labels)
        if not sites:
            return [], False
        rows = json.loads(FIELD_GUIDE.with_name("trip-wiki.json").read_bytes())
        if not isinstance(rows, list):
            return [], False
        fields = {"id", "topic", "area", "title", "lesson", "use", "limit"}
        notes = {}
        for row in rows:
            if not isinstance(row, dict) or set(row) != fields:
                continue
            if not all(isinstance(t, str) and t.strip() and not re.search(
                    r"//|(?:https?|javascript|mailto):|www\.|\]\(|原文链接|原作者", t, re.I) for t in row.values()):
                continue
            code = row["id"]
            if code in notes or not re.fullmatch(r"[A-Z][0-9]+", code):
                return [], False
            notes[code] = row

        # A concrete request such as 新都桥杨树 or 冷嘎措骑马 can be more
        # specific than the default stop note. Break ties in editorial order.
        pairs = set(re.findall(r"(?=([\u3400-\u9fff]{2}))", rest))
        items = []
        seen = set()
        for sid in sites:
            place = places[sid]
            names = [place["name"], *place["aliases"]]
            choices = []
            for code in place["wiki_ids"]:
                row = notes.get(code)
                if not row or not any(len(n) >= 3 and (n in row["title"] or n in row["lesson"]) for n in names):
                    continue
                body = row["lesson"] + row["use"] + row["limit"]
                score = sum(pair in row["title"] or pair in body for pair in pairs)
                choices.append((score, dict(file="references/trip-wiki.json", section=row["area"],
                                            question=row["title"], body=body, wiki_id=code)))
            if choices:
                item = max(choices, key=lambda pair: pair[0])[1]
                if item["wiki_id"] not in seen:
                    items.append(item)
                    seen.add(item["wiki_id"])
        # A FAQ about a different viewpoint can match a shared mountain name.
        # Keep the original answer first for matching questions and station IDs.
        first = not rest and _wiki_key(keyword) not in places
        if faq and not first:
            other, _ = _wiki_stations(faq["question"], labels)
            if other or len(sites) > 1:
                first = set(sites).isdisjoint(other)
        return items, first
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # Older packages include only the FAQ files.
        return [], False


def field_guide(keyword):
    """Search offline, keeping the original document order on ties."""
    report = {"source": "wiki", "offline": True, "ok": False}
    if len(keyword) > 180 or (keyword.strip() and not _wiki_key(keyword)):
        return {**report, "error": "请用 180 字以内的地点或关键词查询。"}
    try:
        questions = list(_wiki_questions(FIELD_GUIDE))
    except (OSError, UnicodeError):
        return {**report, "error": "无法读取本地攻略，请检查技能包里的 references/field-guide.md。"}
    if not questions:
        return {**report, "error": "本地攻略缺少问题目录，请检查技能包是否完整。"}
    for filename in WIKI_SUPPLEMENTS:
        try:
            questions.extend(_wiki_questions(FIELD_GUIDE.with_name(filename)))
        except (OSError, UnicodeError):
            continue  # Older and partially updated packages may lack optional guides.
    key = _wiki_key(keyword)
    original = unicodedata.normalize("NFKC", keyword).casefold()
    duration = re.search(r"(?:[0-9]+|[一二三四五六七八九十]+)(?:天|周|日(?!出|落|历|照))", key)
    matches = []
    for row, body in questions:
        if not key:
            matches.append((0, row))
            continue
        name = _wiki_key(row["question"])
        plain = _wiki_key(re.sub(r"\]\([^)]+\)", "]", body))
        score = 10 if key in name else 6 if key in plain else 3 if key in _wiki_key(row["section"]) else 0
        # Count overlapping aliases (四姑娘山 / 四姑娘) only once per question.
        aliases = {word for anchor, phrases in WIKI_TOPICS.items() if anchor in name for word in phrases.split()}
        # A stated trip length carries more weight than the shared route name.
        if duration and duration[0] in aliases:
            score += 5
        remaining = key
        for word in sorted(aliases, key=lambda word: (-len(word), word)):
            if word not in remaining:
                continue
            if word.isascii() and not re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", original):
                continue
            score += len(word)
            remaining = remaining.replace(word, " ")
        if score:
            matches.append((score, {**row, "body": body}))
    items = [row for _, row in sorted(matches, key=lambda item: -item[0])]
    if key:
        advice, first = _wiki_station_items(keyword, items[0] if items else None)
        at = 0 if first else 1
        items[at:at] = advice
    result = {"mode": "search" if key else "index", "count": len(items), "items": items,
              "note": "本地攻略不含实时天气、票务和路况。出发前请复核当日公告，过期安排不可沿用。"}
    if not items:
        result["note"] = "本地攻略未找到匹配内容。用 --wiki 查看问题目录，或改用地点和关键词。"
    return {**report, "ok": True, "result": result}


def run(args):
    if getattr(args, "wiki", None) is not None:
        if any(k != "wiki" and v is not None and v is not False for k, v in vars(args).items()):
            return {"ok": False, "error": "--wiki 仅用于离线查攻略，请单独使用。"}
        return field_guide(args.wiki)
    index, mode = getattr(args, "show_result", None), getattr(args, "show_mode", None)
    if index is None and mode is None:
        return _query(args)
    if (not getattr(args, "agent", False) or not getattr(args, "client", None) or getattr(args, "no_show", False)
            or type(index) is not int or not 1 <= index <= 12 or mode not in (None, "calendar", "scene")
            or any(getattr(args, key, False) for key in ("local_only","web","link_only","refresh","check_updates","install_guide"))):
        return {"ok": False, "shown": False, "error": "请同时使用 --agent、--client 和 --show-result 1 至 12，勿加 --no-show。"}
    reply = _query(args)
    if not reply.get("ok") or reply.get("source") != "assistant":
        return {**reply, "shown": False}
    try:
        display = demonstrate(reply["result"], index, args.client, mode or "calendar", getattr(args,"model",None) or "icon")
    except StructuredError as exc:
        return {**reply, "ok": False, "shown": False, "error": str(exc)}
    except INVALID + (subprocess.TimeoutExpired,):
        return {**reply, "ok": False, "shown": False, "error": "未能核实卡片或客户端状态，无法确认展示。"}
    return {**reply, "shown": True, "display": display}


def _query(args):
    if any(getattr(args, field, None) is not None for field in ("site", "date", "days", "kind", "list_sites")):
        try:
            return structured(args)
        except StructuredError as exc:
            return {"ok": False, "error": str(exc)}
        except INVALID + (subprocess.TimeoutExpired,):
            return {"ok": False, "error": "无法完成查询，请核对公开机位、日期和资料来源。"}
    if getattr(args, "install_guide", False):
        return {"ok": True, "source": "guide", "install": install_guide()}
    check = getattr(args, "check_updates", False)
    refresh = getattr(args, "refresh", False)
    if (check or refresh) and (args.local_only or args.link_only):
        return {"ok": False, "error": "离线模式不能检查官网更新。"}
    if check or (refresh and args.query is None):
        _, updates = forecast(force=True, check_only=check)
        response = {
            "ok": "error" not in updates and updates["status"] != "offline",
            "source": "public",
            "updates": updates,
            "url": BASE + "outlook",
        }
        if not response["ok"]:
            response["error"] = updates.get("error") or updates["warning"]
        return response
    text = question(
        args.query if args.query is not None else sys.stdin.buffer.read(1024).decode("utf-8-sig")
    )
    if getattr(args, "agent", False):
        return ask_agent(text, args.model)
    url = link(text)
    if args.link_only:
        return {"ok": True, "source": "link", "url": url}
    reason = "客户端未配置"
    if not args.web and not refresh:
        try:
            path = find_cli(args.client)
            if path:
                reply = desktop(path, text, args.model, not args.no_show)
                if reply["ok"] or reply.get("error") not in (
                    "wrong_page",
                    "unknown_action",
                    "unavailable",
                    "not_ready",
                    "navigation_timeout",
                    "control_error",
                ):
                    return {"ok": reply["ok"], "source": "client", "result": reply, "url": url}
                reason = "客户端不可用或不支持此查询"
        except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError, TypeError):
            reason = "客户端未连接或配置无效"
        if args.local_only:
            return {"ok": False, "source": "client", "error": reason, "url": url, "install": install_guide()}
    response = {"source": "public", "url": url}
    if not args.web and not refresh:
        response["fallback"] = reason
        response["install"] = install_guide()
    try:
        edition, updates = forecast(force=refresh)
        response["updates"] = updates
        if edition is None:
            return {**response, "ok": False, "error": updates["error"]}
        model = args.model or next((m for m in MODELS if m in text.lower()), None)
        if not model and re.search("降水|雨|雪量|气温|温度|天气|风速|风力|多云|云量|几度", text):
            model = "icon"
        result = summarize(edition, text, model, datetime.now(BEIJING))
        if result.get("error"):
            response["error"] = result.pop("error")
        return {**response, "ok": "error" not in response, "result": result}
    except INVALID:
        return {**response, "ok": False, "error": "官网预报暂不可用或未通过校验，请稍后再试。"}


_WEB_LINK = re.compile(r"""(?:https?://|www\.)[^\s<>"'()\[\]，。、；！？]+""", re.I)


def public_result(value):
    """Do not re-export external references from older clients or online replies."""
    if isinstance(value, dict):
        return {k: public_result(v) for k, v in value.items()
                if k not in ("source_url", "source_urls", "review_url", "info_url",
                             "history_url", "notice_url", "outdoor_url", "author")}
    if isinstance(value, list):
        return [public_result(v) for v in value]
    if not isinstance(value, str) or not _WEB_LINK.search(value):
        return value
    text = re.sub(r"\[([^\]\n]+)\]\(<?(?:https?://|www\.)[^)\n]+\)", r"\1", value, flags=re.I)
    return _WEB_LINK.sub(lambda m: m[0] if (
        m[0].startswith((BASE, RELEASE.removesuffix("/latest") + "/"))
        or m[0] == MACOS_BAIDU_SHARE
    ) else "", text).strip()


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        text = "参数用法有误，请用 --help 查看选项。"
        if message.startswith("argument --"):
            text = message.split(":", 1)[0].removeprefix("argument ") + " " + text
        sys.stdout.buffer.write((json.dumps({"ok": False, "error": text}, ensure_ascii=False) + "\n").encode())
        self.exit(2)


def main():
    parser = JsonParser(description="查询愿登雪山·川西的公开摄影预报。")
    parser.add_argument("query", nargs="?", help="中文问题，省略时读取 UTF-8 标准输入")
    parser.add_argument("--model", type=str.lower, choices=MODELS)
    parser.add_argument("--wiki", nargs="?", const="", metavar="关键词",
                        help="单独使用，按地点或关键词离线查川西攻略，省略关键词列出问题目录")
    parser.add_argument("--list-sites", nargs="?", const="", metavar="筛选词", help="列出公开机位、位置与可查日期")
    parser.add_argument("--site", help="机位登记名称、简称或 ID")
    parser.add_argument("--date", help="北京时间起始日期，YYYY-MM-DD、今天、明天或后天")
    parser.add_argument("--days", type=int, help="连续 1 到 6 天；--web 查询天气可到本期第 15 天，远期为趋势")
    parser.add_argument("--kind", help="天气、日落、银河等，多个项目用逗号分隔，all 查全部")
    parser.add_argument("--client", help="客户端文件夹或 ChuanxiControl.exe 路径")
    parser.add_argument("--show-result", type=int, choices=range(1, 13), metavar="编号",
                        help="与 --agent 和 --client 同用，展示本次回答中指定编号的卡片（从 1 开始）")
    parser.add_argument("--show-mode", choices=("calendar", "scene"),
                        help="指定展示位置，calendar 为风景点位（默认），scene 为 3D 现场")
    parser.add_argument("--no-show", action="store_true", help="不切换页面，不打开侧栏")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install-guide", action="store_true", help="只显示客户端安装说明和官网链接")
    mode.add_argument("--agent", action="store_true", help="显式使用在线 AI 规划，问题会发送至云端和模型服务，仅输入公开地点和拍摄需求")
    mode.add_argument("--web", action="store_true", help="仅读取官网公开预报")
    mode.add_argument("--link-only", action="store_true", help="离线生成侧栏链接")
    mode.add_argument("--local-only", action="store_true", help="只用本机客户端，不回退官网")
    update = parser.add_mutually_exclusive_group()
    update.add_argument("--check-updates", action="store_true", help="立即检查 GitHub 上的 Skill 和客户端版本、官网预报及公告，不下载程序或预报包")
    update.add_argument("--refresh", action="store_true", help="复核官网并按需更新公开预报缓存，可附查询问题")
    args = parser.parse_args()
    if args.agent and (args.check_updates or args.refresh):
        parser.error("--agent 不与更新命令合用。")
    if args.check_updates and args.query is not None:
        parser.error("只查版本时无需问题，查询天气请用 --refresh 加问题。")
    try:
        response = run(args)
    except ValueError:
        response = {"ok": False, "error": "请用 1 到 180 个字提问，仅保留公开地名、时间和拍摄需求。"}
    if args.wiki is None:
        add_software_updates(response, args)
    output = json.dumps(public_result(response), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    sys.stdout.buffer.write((output + "\n").encode("utf-8"))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
