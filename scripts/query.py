"""Check public weather data independently of client settings and local weather tasks."""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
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
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile
import zlib


BASE = "https://thoudreamer.com/weather/"
RELEASE = "https://github.com/2771096196/yuandeng-xueshan-client/releases/latest"
WINDOWS_ZIP = "ChuanxiWeather-Windows-x64.zip"
MACOS_DMG = "ChuanxiWeather-macOS-Universal.dmg"
# Desktop releases may be asynchronous. Keep a working DMG until the next is published.
MACOS_RELEASE = "1.2.16"
MACOS_DOWNLOAD = RELEASE.removesuffix("/latest") + "/download/v" + MACOS_RELEASE + "/" + MACOS_DMG
MACOS_BAIDU_SHARE = "https://pan.baidu.com/s/16tOcyNS3D_CGz8rHnegHuA?pwd=1234"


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
            "macOS 13+（Apple Silicon / Intel 通用版 v" + MACOS_RELEASE + "）用户可从百度网盘（提取码 1234：" + MACOS_BAIDU_SHARE + "）或 GitHub Release Assets 下载 " + MACOS_DMG + "。",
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


SKILL_VERSION = "1.2.18"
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


def peak_window(w):
    result = compact(
        w,
        ("period", "peak", "start", "end", "geometry", "recommendation_grade", "recommendation_reason"),
    )
    evidence = w.get("evidence") or {}
    if (
        w.get("geometry") in ("candidate", "view_uncertain")
        and w.get("start")
        and w.get("end")
        and evidence.get("kind") == "height_path"
        and evidence.get("height_support") is not None
    ):
        result["cloud_support"] = {
            "metric": "金山光路云况支持率",
            "pct": evidence["height_support"],
            "models": [
                compact(model, ("name", "hits", "n", "fetched")) for model in evidence.get("models", [])
            ],
        }
    return result


def model_summary(weather, model, text):
    data = weather.get("hourly_models", {}).get(model, {})
    rows = data.get("samples") or []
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
    result = {"model": model, "fetched": data["fetched"], "hours_bjt": [rows[0][0], rows[-1][0]]}
    for i, key in enumerate(("cloud_pct", "temp_c", "wind_m_s", "precip_mm"), 1):
        values = [r[i] for r in rows if type(r[i]) in (float, int) and math.isfinite(r[i])]
        if values:
            result[key] = {"min": min(values), "max": max(values), "hours": len(values)}
    return result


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
    text = text.replace("斯丁错", "斯丁措").replace("冷嘎错", "冷嘎措")
    aliases_by_name = {"四姑娘山猫鼻梁":"猫鼻梁", "塔公草原":"塔公", "折多山口":"折多山"}
    if "康定机场" not in text:
        aliases_by_name["康定 · 情歌广场"] = "康定"
    chosen = [s for s in sites if s["name"] in text or
              (s["name"] in aliases_by_name and aliases_by_name[s["name"]] in text)]
    if "云海" in text:
        info["cloud_note"] = "总云量不能确定是否有云海。按相同时刻比较机位海拔、分层云和沿途遮挡，云高缺测时请现场核实。"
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
    for site in chosen[:3]:
        row = next(d for d in site["days"] if d["date"] == str(day))
        brief = row.get("brief", {})
        weather = brief.get("weather", {})
        result = {
            "site": site["name"],
            "day_weather": compact(weather, ("summary", "cloud_pct", "rain_mm")),
        }
        if isinstance(site.get("z"), (int, float)):
            result["altitude_m"] = site["z"]
        if model:
            result["hourly_range"] = model_summary(weather, model, text)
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
                result[key] = item
        if peak:
            result["peak_windows"] = [peak_window(w) for w in windows if w["site_id"] == site["id"]]
            if not result["peak_windows"]:
                result["peak_status"] = "该机位与目标峰缺少同日逐峰分析。"
        elif re.search("金山|金色|雪山|日出|日落|傍晚", text):
            for key in ("morning", "evening"):
                result[key] = compact(
                    brief.get(key, {}),
                    ("summary", "peak", "start", "end", "pct", "metric", "detail", "fetched"),
                )
        info["sites"].append(result)
    return info


def ask_agent(text, model):
    """Opt-in online planning. Do not upload local files or workstation details."""
    if re.search(r"高反|高原反应|高原病|头痛|头晕|气短|胸闷|不舒服|血氧|病史|病历|发烧|吸氧|氧气瓶|恶心|心脏病|呼吸困难|走不稳|意识混乱|说话含糊|嗜睡|昏迷|急救|就医|医院|用药|吃药|失温|冻伤|体温|防晒|防嗮|防风衣|防冻|自查|身份证|住址|电话|微信|护照|(?:\d[ -]?){11,}", text):
        return {"ok": False, "source": "local", "error": "行前自查和健康信息请在本机查看，不会发给在线助手。",
                "reference": "references/highland.md"}
    request = Request(BASE + "agent/ask", data=json.dumps(
        {"question": text, "model": model or "icon"}, ensure_ascii=False
    ).encode(), headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with build_opener(NoRedirect).open(request, timeout=22) as r:
            raw = r.read(65537)
            if r.status != 200 or len(raw) > 65536:
                raise ValueError("响应异常")
        data = json.loads(raw)
        if not isinstance(data, dict) or type(data.get("ok")) is not bool:
            raise ValueError("响应异常")
        if not data["ok"]:
            return {"source": "assistant", "ok": False, "error": str(data.get("message") or "请补充地点或时间。")[:200]}
        if (data.get("engine") not in ("skills", "agentscope") or not isinstance(data.get("cards"), list)
                or not 1 <= len(data["cards"]) <= 12):
            raise ValueError("响应异常")
        return {"source": "assistant", "ok": True, "result": data, "url": BASE + "outlook"}
    except INVALID:
        return {"source": "assistant", "ok": False, "error": "在线助手暂不可用。可改用 --web 查询公开预报。"}


def run(args):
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


def main():
    parser = argparse.ArgumentParser(description="查询愿登雪山·川西的公开摄影预报。")
    parser.add_argument("query", nargs="?", help="中文问题，省略时读取 UTF-8 标准输入")
    parser.add_argument("--model", choices=MODELS)
    parser.add_argument("--client", help="客户端文件夹或 ChuanxiControl.exe 路径")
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
    add_software_updates(response, args)
    output = json.dumps(response, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    sys.stdout.buffer.write((output + "\n").encode("utf-8"))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
