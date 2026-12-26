"""愿登雪山·川西。默认只列下载入口。仅 --install 解压，所有模式均不启动程序。"""
import argparse
import hashlib
from http.client import HTTPException, IncompleteRead
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time
import zlib
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile


RELEASES = "https://github.com/2771096196/yuandeng-xueshan-client/releases"
LATEST = RELEASES + "/latest"
ARCHIVE = "ChuanxiWeather-Windows-x64.zip"
SUMS = "SHA256SUMS.txt"
WEB = "https://thoudreamer.com/weather/outlook"
BAIDU = "https://thoudreamer.com/weather/windows/" + ARCHIVE
GITHUB = LATEST + "/download/" + ARCHIVE
ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com",
               "github-releases.githubusercontent.com"}
REDIRECTS = {301, 302, 303, 307, 308}
BLOCK = 1024 * 1024
MAX_ZIP = 1024 * BLOCK
# Allow useful progress across many short connections, but stop promptly on a stall.
MAX_RESUMES = 48
MAX_STALLS = 3
INSTALL_FILE = re.compile(
    r"ChuanxiWeather/(?:Chuanxi(?:Weather|Control)\.exe|"
    r"Microsoft\.Web\.WebView2\.(?:Core|WinForms)\.dll|WebView2Loader\.dll|"
    r"THIRD-PARTY-NOTICES\.txt|使用说明\.txt|本机控制\.md|licenses/[\w.-]+\.txt|"
    r"data/(?:version\.json|[0-9a-f]{64}\.zip)|"
    r"site/weather/[\w./-]+\.(?:html|css|js|mjs|json|txt|jpg|webp|png|svg)|"
    r"skills/yuandeng-weather/(?:SKILL\.md|README\.md|LICENSE|agents/openai\.yaml|"
    r"scripts/(?:query|route|download_client|roadbook|notes|road_distance|budget|tolls)\.py|"
    r"references/(?:assistant|highland|video|portrait|cosplay|field-guide|"
    r"western-loops|hiking-photo|field-production|trip-wiki|western-terms|places|expense-notes)\.md|"
    r"references/(?:trip-wiki|travel-roads|scenic-prices|road-tolls|place-index|observation-graph|visit-stops)\.json))"
)


class Problem(Exception):
    """Only fixed, safe messages may be shown to the caller."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, offset=0):
    req = Request(url, headers={"User-Agent": "YuandengWeather-Skill/1", "Accept-Encoding": "identity",
                                "Cache-Control": "no-cache"})
    if offset:
        req.add_header("Range", f"bytes={offset}-")
    try:
        return build_opener(NoRedirect()).open(req, timeout=60)
    except HTTPError as exc:
        if exc.code in REDIRECTS:
            return exc
        exc.close()
        if offset and exc.code in (408, 500, 502, 503, 504):
            raise HTTPException("暂时无法续传。") from None
        raise Problem("GitHub 暂时无法下载，可改用百度网盘或免费网页版。") from None


def redirect(response, url):
    location = response.headers.get("Location", "")
    if not location or "\\" in location or not location.isprintable():
        raise Problem("下载跳转无效。")
    return urljoin(url, location)


def latest_tag():
    # Pin both assets to one stable release, even if latest changes mid-download.
    for url, pattern in (
        (LATEST, r"/tag/(v[0-9]+\.[0-9]+\.[0-9]+)"),
        (LATEST + "/download/" + SUMS, r"/download/(v[0-9]+\.[0-9]+\.[0-9]+)/" + re.escape(SUMS)),
    ):
        with request(url) as response:
            if response.status == 200:
                continue
            target = redirect(response, url)
            match = re.fullmatch(re.escape(RELEASES) + pattern, target)
            if not match:
                raise Problem("无法确认官方正式版本，已停止下载。")
            return match[1]
    raise Problem("未找到可核验的 Windows 正式版。")


def open_asset(origin, offset):
    # A signed CDN URL may expire. Revisit the same pinned release on every attempt.
    url = origin
    for _ in range(5):
        response = request(url, offset)
        if response.status not in REDIRECTS:
            return response
        with response:
            url = redirect(response, url)
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.netloc not in ASSET_HOSTS or parts.fragment:
                raise Problem("下载地址不属于 GitHub 官方附件服务。")
    raise Problem("下载跳转过多，请稍后再试。")


def response_bounds(response, offset, total, limit):
    """Return the exclusive end of this response and the expected final byte count."""
    headers = response.headers
    for key in ("Content-Length", "Content-Range", "Content-Encoding"):
        if hasattr(headers, "get_all") and len(headers.get_all(key, [])) > 1:
            raise Problem("下载响应头重复。")
    if headers.get("Content-Encoding", "identity").lower() != "identity":
        raise Problem("不支持该下载编码。")
    length = headers.get("Content-Length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,15}", length) or not 0 < int(length) <= limit - offset:
            raise Problem("下载文件大小异常。")
        length = int(length)
    if not offset:
        if response.status != 200 or "Content-Range" in headers:
            raise Problem("下载响应异常。")
        return length if length is not None else limit, length
    # In particular, never append an HTTP 200 full response to a partial ZIP.
    match = re.fullmatch(r"bytes ([0-9]{1,15})-([0-9]{1,15})/([0-9]{1,15})",
                         headers.get("Content-Range", ""))
    if response.status != 206 or not match:
        raise Problem("GitHub 未返回有效的续传区间。")
    start, end, size = map(int, match.groups())
    if (start != offset or not start <= end < size <= limit or length != end - start + 1
            or (total is not None and size != total)):
        raise Problem("续传区间或文件大小不一致。")
    return end + 1, size


def asset(tag, name, limit):
    origin = RELEASES + "/download/" + tag + "/" + name
    offset = stalls = 0
    total = None
    for attempt in range(MAX_RESUMES + 1):
        before = offset
        try:
            with open_asset(origin, offset) as response:
                end, total = response_bounds(response, offset, total, limit)
                while True:
                    interrupted = False
                    try:
                        chunk = response.read(min(128 * 1024, end - offset + 1))
                    except IncompleteRead as exc:
                        chunk, interrupted = exc.partial, True
                    if not chunk:
                        if offset and (offset == total or (total is None and not interrupted)):
                            return
                        break
                    if offset + len(chunk) > end:
                        raise Problem("下载内容超过声明的区间。")
                    offset += len(chunk)
                    yield chunk
                    if interrupted:
                        break
        except (OSError, HTTPException, EOFError):
            if not offset:
                raise Problem("GitHub 下载连接中断。") from None
        if offset == total:
            return
        stalls = stalls + 1 if before == offset else 0
        # Only the ZIP has an independent pinned SHA-256 to verify after reassembly.
        if name != ARCHIVE or not offset or offset >= limit or stalls >= MAX_STALLS or attempt == MAX_RESUMES:
            raise Problem("文件下载不完整，已停止重试。")
        time.sleep(0.35 * 2**stalls)


def expected_digest(tag):
    lines = b"".join(asset(tag, SUMS, 65536)).decode("utf-8-sig").splitlines()
    entries = [s for s in lines if s.endswith(ARCHIVE)]
    if len(entries) == 1:
        match = re.fullmatch(r"([a-fA-F0-9]{64}) [ *]" + re.escape(ARCHIVE), entries[0])
        if match:
            return match[1].lower()
    raise Problem("官方校验清单缺少唯一的 Windows 安装包摘要。")


def downloads():
    if sys.platform == "win32":
        # The user's Downloads folder can be redirected to a different drive.
        import winreg
        try:
            key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as shell:
                value, _ = winreg.QueryValueEx(shell, "{374DE290-123F-4565-9164-39C4925E467B}")
            path = Path(os.path.expandvars(value))
            if path.is_absolute():
                return path
        except OSError:
            pass
    return Path.home() / "Downloads"


def check_install_files(package):
    # Only files shipped in the portable build. Directories are created locally.
    if len(package.infolist()) > 20000 or sum(i.file_size for i in package.infolist()) > 2 * MAX_ZIP:
        raise Problem("压缩包解压后过大，已停止安装。")
    for item in package.infolist():
        name = item.filename
        if (item.orig_filename != name or not INSTALL_FILE.fullmatch(name)
                or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                or item.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or any(not part or part.endswith((".", " "))
                       or re.match(r"(?i)(?:con|prn|aux|nul|(?:com|lpt)[0-9¹²³])(?:\.|$)", part)
                       for part in name.split("/"))):
            raise Problem("压缩包含不受支持的文件或路径，已停止安装。")


def verify_zip(path, for_install=False):
    with ZipFile(path) as package:
        if for_install:
            check_install_files(package)
        names = set()
        for item in package.infolist():
            name = item.filename.rstrip("/")
            if ((not name.startswith("ChuanxiWeather/") and name != "ChuanxiWeather")
                    or "\\" in name or ":" in name or name.casefold() in names
                    or any(p in ("", ".", "..") for p in name.split("/"))
                    or stat.S_ISLNK(item.external_attr >> 16)):
                raise Problem("Windows 压缩包内容异常。")
            names.add(name.casefold())
        for exe in ("ChuanxiWeather.exe", "ChuanxiControl.exe"):
            member = "ChuanxiWeather/" + exe
            if member not in package.namelist():
                raise Problem("Windows 压缩包缺少有效的主程序或控制器。")
            with package.open(member) as stream:
                if stream.read(2) != b"MZ":
                    raise Problem("Windows 程序文件无效。")


def download(directory=None, *, for_install=False):
    tag = latest_tag()
    expected = expected_digest(tag)
    folder = Path(directory).expanduser().absolute() if directory else downloads()
    folder.mkdir(parents=True, exist_ok=True)
    result = {"ok": True, "version": tag[1:], "sha256": expected,
              "release": RELEASES + "/tag/" + tag,
              "steps": ["完整解压到新文件夹，保留 data、site 和 skills。",
                        "在 Windows 10/11 x64 打开 ChuanxiWeather.exe。"]}
    target = None
    for name in (ARCHIVE, f"{Path(ARCHIVE).stem}-{tag}.zip"):
        candidate = folder / name
        if candidate.is_symlink():
            continue
        if not candidate.exists():
            target = target or candidate
        elif candidate.is_file() and candidate.stat().st_size <= MAX_ZIP:
            digest = hashlib.sha256()
            with candidate.open("rb") as src:
                while chunk := src.read(BLOCK):
                    digest.update(chunk)
            if digest.hexdigest() == expected:
                verify_zip(candidate, for_install)
                return {**result, "status": "exists", "file": str(candidate)}
    if target is None:
        raise Problem("下载目录已有不同的同名文件，请指定其他目录。")

    with tempfile.TemporaryDirectory(dir=folder, prefix=".yuandeng-") as tmp:
        partial = Path(tmp) / "client.part"
        digest = hashlib.sha256()
        with partial.open("xb") as dest:
            for chunk in asset(tag, ARCHIVE, MAX_ZIP):
                dest.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise Problem("下载的 ZIP 与官方 SHA-256 不一致，已丢弃。")
        verify_zip(partial, for_install)
        # Windows rename and POSIX hard links both fail if the final name appeared meanwhile.
        if os.name == "nt":
            partial.rename(target)
        else:
            os.link(partial, target)
    return {**result, "status": "downloaded", "file": str(target)}


def same_install(folder, package):
    """Check the entire existing tree, including extra files, without following links."""
    files = {i.filename.split("/", 1)[1]: i for i in package.infolist()}
    dirs = {p.as_posix() for name in files for p in Path(name).parents}
    pending = [folder]
    while pending:
        path = pending.pop()
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
        key = path.relative_to(folder).as_posix()
        if stat.S_ISDIR(info.st_mode) and key in dirs:
            pending.extend(path.iterdir())
            continue
        item = files.pop(key, None)
        if not item or not stat.S_ISREG(info.st_mode) or info.st_size != item.file_size:
            return False
        with path.open("rb") as local, package.open(item) as source:
            while chunk := source.read(BLOCK):
                if local.read(len(chunk)) != chunk:
                    return False
    return not files


def install(directory=None):
    result = download(directory, for_install=True)
    archive = Path(result["file"])
    target = archive.parent / ("ChuanxiWeather-v" + result["version"])
    # Use the same open file for the final digest check and extraction.
    with archive.open("rb") as stream:
        digest = hashlib.sha256()
        while chunk := stream.read(BLOCK):
            digest.update(chunk)
        if digest.hexdigest() != result["sha256"]:
            raise Problem("安装前 ZIP 校验失败，请重新下载。")
        with ZipFile(stream) as package:
            if os.path.lexists(target):
                if not same_install(target, package):
                    raise Problem("同版本目录已有不同内容，已保留原目录。请用 --output-dir 选择其他位置。")
                status = "exists"
            else:
                with tempfile.TemporaryDirectory(dir=archive.parent, prefix=".yuandeng-") as tmp:
                    for item in package.infolist():
                        path = Path(tmp) / item.filename
                        path.parent.mkdir(parents=True, exist_ok=True)
                        with package.open(item) as src, path.open("xb") as dest:
                            shutil.copyfileobj(src, dest, BLOCK)
                    # Same volume, Windows rename fails if the destination appeared meanwhile.
                    try:
                        (Path(tmp) / "ChuanxiWeather").rename(target)
                    except FileExistsError:
                        raise Problem("安装目录已被占用，已保留原目录。请用 --output-dir 选择其他位置。") from None
                status = "installed"
    return {**result, "status": status, "client_dir": str(target),
            "executable": str(target / "ChuanxiWeather.exe"),
            "steps": ["双击 ChuanxiWeather.exe 打开客户端，再进入预报页。",
                      f'助手查询时给 scripts/query.py 加上 --client "{target}"。']}


def run(args):
    if args.web:
        return {"ok": True, "status": "web", "web": WEB, "recommended": WEB}
    links = {"web": WEB, "windows_baidu": BAIDU, "windows_github": GITHUB, "release": LATEST}
    installing = getattr(args, "install", False)
    if installing and sys.platform != "win32":
        return {**links, "ok": False, "status": "error", "recommended": WEB,
                "error": "安装仅支持 Windows 10/11 x64，当前系统请直接打开免费网页版。"}
    if not args.download and not installing:
        return {**links, "ok": True, "status": "baidu" if args.baidu else "choices",
                "recommended": BAIDU if args.baidu or sys.platform == "win32" else WEB}
    try:
        return install(args.output_dir) if installing else download(args.output_dir)
    except Problem as exc:
        message = str(exc)
    except (OSError, HTTPException, ValueError, BadZipFile, RuntimeError, EOFError, zlib.error):
        # Never echo signed redirect URLs or low-level request errors.
        message = ("无法完成安装，请检查网络、磁盘空间和目录写入权限。" if installing else
                   "无法完成下载或校验，请检查网络和保存目录，或改用百度网盘。")
    action = "--install" if installing else "--download"
    folder = "--output-dir 指定的目录" if args.output_dir else "系统下载文件夹"
    fallback = (f"下载中断时，可从百度网盘下载 {ARCHIVE}，保留原文件名放到{folder}，"
                f"再用相同目录重跑 {action}。程序会联网核对官方 SHA-256，匹配后复用。")
    return {**links, "ok": False, "status": "error", "error": message,
            "recommended": BAIDU, "steps": [fallback]}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--download", action="store_true", help="下载并校验 Windows x64 ZIP")
    mode.add_argument("--install", action="store_true", help="在本机下载、校验并解压到独立版本目录，保留原目录")
    mode.add_argument("--web", action="store_true", help="只返回免费网页版")
    mode.add_argument("--baidu", action="store_true", help="优先推荐百度网盘")
    cli.add_argument("--output-dir", type=Path, help="保存 ZIP 和版本目录的位置，默认在当前用户的下载文件夹")
    result = run(cli.parse_args())
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
