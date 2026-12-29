#!/usr/bin/env python3
"""抖音视频下载（纯标准库，零第三方依赖，Python 3.8+）。
行为需与 scripts/download.mjs 保持一致，改动时同步。

用法:
  python3 download.py [--help] <链接> [<链接>...] [-q auto|1080|720|540] [-o <文件|目录>] [--text "原文|@文件"] [--json]
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

UA_MOBILE = (
    "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Mobile Safari/537.36"
)
REFERER = "https://www.iesdouyin.com/"
MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3
MAX_FILENAME_BYTES = 180
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
RATIO_MAP = {"1080": "1080p", "720": "720p", "540": "540p"}
RATIO_ORDER = ["1080p", "720p", "540p"]
SHORT_PATTERN = re.compile(r"(?:https?://)?v\.douyin\.com/[A-Za-z0-9_-]+", re.I)
VIDEO_PATTERN = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?(?:douyin\.com/video/|iesdouyin\.com/share/video/)(\d+)",
    re.I,
)
ROUTER_PATTERN = re.compile(r"_ROUTER_DATA\s*=\s*(\{.*?\})\s*;?\s*</script>", re.S)
DEFAULT_HOST_DIRECTIVES = (
    "AGENTS.md", "CLAUDE.md", "CODEX.md", ".codex/AGENTS.md", ".agents/AGENTS.md"
)
HOST_DIRECTIVE_PATTERN = re.compile(
    r"(?:^|\n)\s*(?:[-*]\s*)?(?:默认)?(?:产出|输出|下载|保存)(?:目录|路径|位置)[^\n]{0,40}?`([^`\n]+)`"
)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


NO_REDIRECT_OPENER = urllib.request.build_opener(NoRedirect)


def warn(message):
    print("warn: " + str(message), file=sys.stderr)


def is_termux():
    return bool(
        os.environ.get("TERMUX_VERSION")
        or "com.termux" in os.environ.get("PREFIX", "")
        or os.environ.get("ANDROID_ROOT") == "/system"
    )


def http_get(url, timeout=60, max_bytes=None, redirect=True, referer=None, ua=None, method="GET"):
    headers = {"User-Agent": ua or UA_MOBILE}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers, method=method)
    opener = NO_REDIRECT_OPENER.open if not redirect else urllib.request.urlopen
    with opener(req, timeout=timeout) as response:
        if max_bytes is None:
            return response.read()
        return response.read(max_bytes + 1)


def default_output_dir():
    """按 SKILL.md 的优先级决定默认输出目录：宿主指令 → ./downloads → 系统下载目录。"""
    cwd = Path.cwd()
    for name in DEFAULT_HOST_DIRECTIVES:
        candidates = [cwd / name, cwd.parent / name, Path.home() / name]
        for candidate in candidates:
            if not candidate.is_file():
                continue
            try:
                content = candidate.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            match = HOST_DIRECTIVE_PATTERN.search(content)
            if match:
                raw = match.group(1).strip()
                path = Path(os.path.expandvars(os.path.expanduser(raw)))
                if not path.is_absolute():
                    path = candidate.parent / path
                try:
                    path.mkdir(parents=True, exist_ok=True)
                    if os.access(path, os.W_OK):
                        return str(path)
                except OSError:
                    pass
    if os.environ.get("CODEX_ON_DEVICE") == "1" or sys.platform == "android" or is_termux():
        pass
    elif sys.platform == "win32":
        pass
    else:
        workspace_downloads = cwd / "downloads"
        try:
            workspace_downloads.mkdir(parents=True, exist_ok=True)
            if os.access(workspace_downloads, os.W_OK):
                return str(workspace_downloads)
        except OSError:
            pass
    if sys.platform == "win32":
        return os.path.join(os.environ.get("USERPROFILE", str(Path.home())), "Downloads")
    if sys.platform == "android" or is_termux():
        return "/sdcard/Download"
    return str(Path.home() / "Downloads")


def clean_text(text):
    return str(text or "").replace("\\:", ":").replace("\\/", "/")


def extract_links(text):
    """从粘贴原文提取抖音短链/视频链接与裸视频 ID，按 ID 去重保序。"""
    out, seen = [], set()
    normalized = clean_text(text)
    for candidate in re.findall(r"https?://[^\s\"'<>（）()]+", normalized):
        candidate = candidate.rstrip(".,;，。；：:!?！？")
        match = VIDEO_PATTERN.search(candidate)
        short = SHORT_PATTERN.search(candidate)
        if not match and not short:
            continue
        key = match.group(1) if match else short.group(0).rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
    for match in VIDEO_PATTERN.finditer(normalized):
        video_id = match.group(1)
        if video_id in seen:
            continue
        seen.add(video_id)
        out.append(video_id)
    for match in SHORT_PATTERN.finditer(normalized):
        short = match.group(0)
        if short.rstrip("/") in seen:
            continue
        seen.add(short.rstrip("/"))
        out.append(short)
    return out


def resolve_video_id(link):
    """把短链/正式页/裸 ID 统一解析为 19 位抖音视频 ID。"""
    stripped = clean_text(link).strip().rstrip(".,;，。；：:!?！？")
    match = VIDEO_PATTERN.search(stripped)
    if match:
        return match.group(1)
    if re.fullmatch(r"\d{12,22}", stripped):
        return stripped
    short = SHORT_PATTERN.search(stripped)
    if short:
        short_url = short.group(0)
        if not short_url.startswith("http"):
            short_url = "https://" + short_url
        try:
            http_get(short_url, timeout=30, max_bytes=4096, redirect=False)
            raise RuntimeError("分享短链未发生重定向")
        except urllib.error.HTTPError as exc:
            if exc.code not in (301, 302, 303, 307, 308):
                raise RuntimeError("分享短链请求失败（HTTP %s）" % exc.code) from exc
            location = clean_text(exc.headers.get("Location") or "")
            match = VIDEO_PATTERN.search(location)
            if match:
                return match.group(1)
            raise RuntimeError("短链重定向未指向抖音视频页") from exc
    raise ValueError("不是有效的抖音视频链接（需包含 v.douyin.com 短链或视频 ID）")


def fetch_item(video_id):
    url = "https://www.iesdouyin.com/share/video/" + video_id
    body = http_get(url, timeout=30, max_bytes=4_000_000, referer=REFERER).decode("utf-8", "ignore")
    match = ROUTER_PATTERN.search(body)
    if not match:
        raise RuntimeError("分享页未返回 _ROUTER_DATA（页面改版或被风控拦截）")
    try:
        router = json.loads(match.group(1))
    except ValueError as exc:
        raise RuntimeError("_ROUTER_DATA 不是合法 JSON") from exc
    loader = router.get("loaderData") or {}
    video_info = (loader.get("video_(id)/page") or {}).get("videoInfoRes") or {}
    items = video_info.get("item_list") or []
    if video_info.get("status_code") not in (None, 0) or not items:
        raise RuntimeError("视频不可见、已删除或需要登录（status_code=%s）" % video_info.get("status_code"))
    item = items[0]
    if not isinstance(item, dict):
        raise RuntimeError("分享页 item_list 结构异常")
    return item


def build_variants(item):
    video = item.get("video") or {}
    play_addr = video.get("play_addr") or {}
    uri = play_addr.get("uri")
    template = None
    for url in play_addr.get("url_list") or []:
        if not isinstance(url, str) or "video_id=" not in url:
            continue
        parsed = urllib.parse.urlparse(url)
        video_id = urllib.parse.parse_qs(parsed.query).get("video_id", [None])[0]
        if video_id:
            template = "https://aweme.snssdk.com/aweme/v1/play/?video_id=" + video_id + "&ratio=%s&line=0"
            break
    if not template and uri:
        template = "https://aweme.snssdk.com/aweme/v1/play/?video_id=" + uri + "&ratio=%s&line=0"
    if not template:
        raise RuntimeError("视频元数据缺少 play_addr")
    variants = []
    for ratio in RATIO_ORDER:
        variants.append({"ratio": ratio, "url": template % ratio})
    return variants


def pick_ratio(want, available=None):
    if want == "auto":
        return RATIO_ORDER[0]
    target = RATIO_MAP.get(want)
    if not target:
        raise ValueError("-q 必须是 auto|1080|720|540")
    return target


def unique_path(out):
    if not os.path.exists(out):
        return out
    base, ext = os.path.splitext(out)
    index = 2
    while os.path.exists("%s_%d%s" % (base, index, ext)):
        index += 1
    return "%s_%d%s" % (base, index, ext)


def sanitize(text):
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", str(text or ""))
    return re.sub(r"\s+", "_", cleaned).strip("_") or "video"


def truncate_utf8(text, max_bytes):
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", "ignore").rstrip(" ._")


def safe_filename(*parts):
    cleaned = [sanitize(part) for part in parts if str(part or "").strip()]
    if not cleaned:
        cleaned = ["video"]
    tail = "_" + cleaned[-1] if len(cleaned) > 1 else ""
    if len(tail.encode("utf-8")) >= MAX_FILENAME_BYTES:
        tail = ""
    prefix = "_".join(cleaned[:-1] if tail else cleaned)
    budget = MAX_FILENAME_BYTES - len(tail.encode("utf-8"))
    stem = truncate_utf8(prefix, budget) + tail
    stem = stem.strip(" ._") or "video"
    if stem.split(".")[0].upper() in WINDOWS_RESERVED_NAMES:
        stem = "_" + stem
    return stem


def probe_size(url):
    try:
        headers = {"User-Agent": UA_MOBILE, "Referer": REFERER}
        req = urllib.request.Request(url, headers=headers, method="HEAD")
        with urllib.request.urlopen(req, timeout=20) as response:
            length = response.headers.get("Content-Length")
            return int(length) if length and length.isdigit() else None
    except Exception:  # noqa: BLE001
        return None


def download(variants, dest, title, as_dir, preferred_ratio=None):
    ordered = list(variants)
    if preferred_ratio:
        ordered.sort(key=lambda item: item["ratio"] != preferred_ratio)
    out = dest if not as_dir else os.path.join(dest, safe_filename(title) + ".mp4")
    out = unique_path(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    last_err = None
    for variant in ordered:
        tmp = out + ".part"
        try:
            with open(tmp, "wb") as output_file:
                req = urllib.request.Request(
                    variant["url"], headers={"User-Agent": UA_MOBILE, "Referer": REFERER}
                )
                with urllib.request.urlopen(req, timeout=300) as response:
                    raw_length = response.headers.get("Content-Length")
                    total = 0
                    while True:
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            raise RuntimeError("下载超过 2GB 上限，已中止")
                        output_file.write(chunk)
                    if raw_length:
                        expected = int(raw_length)
                        if expected >= 0 and total != expected:
                            raise RuntimeError("下载不完整：期望 %d 字节，实际 %d 字节" % (expected, total))
            with open(tmp, "rb") as input_file:
                if b"ftyp" not in input_file.read(12):
                    raise RuntimeError("文件头不是 MP4")
            os.replace(tmp, out)
            return out, variant
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if os.path.exists(tmp):
                os.remove(tmp)
    raise RuntimeError("所有清晰度均下载失败：%s" % last_err)


def process(link, want, out, as_dir):
    result = {"link": link, "ok": False}
    try:
        video_id = resolve_video_id(link)
        item = fetch_item(video_id)
        variants = build_variants(item)
        ratio = pick_ratio(want)
        video = item.get("video") or {}
        duration_ms = video.get("duration")
        duration = round(duration_ms / 1000, 1) if duration_ms else None
        chosen = next(v for v in variants if v["ratio"] == ratio)
        size = probe_size(chosen["url"])
        info = "  %s" % ratio
        if size:
            info += " %.1fMB" % (size / 1048576)
        if duration:
            info += " %ss" % duration
        print(info, file=sys.stderr)
        author = (item.get("author") or {}).get("nickname") or "douyin"
        desc = item.get("desc") or "video"
        title = safe_filename(author, desc, video_id)
        path, used = download(variants, out, title, as_dir, ratio)
        result.update({
            "path": path,
            "quality": used["ratio"],
            "size": os.path.getsize(path),
            "duration": duration,
            "ok": True,
        })
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)
        print("error: %s: %s" % (link, exc), file=sys.stderr)
    return result


def main():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("links", nargs="*", help="一个或多个抖音视频链接")
    ap.add_argument("--text", help="从原文提取链接（字面文本，或 @文件路径）")
    ap.add_argument("-q", default="auto", help="auto|1080|720|540")
    ap.add_argument("-o", help="单条：文件或目录；批量：目录；省略时按默认路径规则")
    ap.add_argument("--json", action="store_true", help="机器可读结果（stdout）")
    args = ap.parse_args()

    if args.q != "auto" and args.q not in RATIO_MAP:
        ap.error("-q 必须是 auto|1080|720|540")
    links = list(args.links)
    if args.text:
        if args.text.startswith("@"):
            try:
                with open(args.text[1:], encoding="utf-8", errors="ignore") as source_file:
                    text = source_file.read()
            except OSError as exc:
                print("error: 读取原文文件失败: %s" % exc, file=sys.stderr)
                sys.exit(1)
        else:
            text = args.text
        links += extract_links(text)
    if not links:
        print("error: 没有链接（传位置参数，或用 --text 传含链接的原文）", file=sys.stderr)
        sys.exit(1)

    out = args.o if args.o is not None else default_output_dir()
    if not args.o and len(links) > 1:
        warn("未指定 -o，批量下载使用默认目录: " + out)
    as_dir = len(links) > 1 or os.path.isdir(out) or out.endswith(("/", "\\"))
    if len(links) > 1 and not as_dir:
        print("error: 批量下载时 -o 必须是目录", file=sys.stderr)
        sys.exit(1)

    results = [process(link, args.q, out, as_dir) for link in links]
    if args.json:
        print(json.dumps(results, ensure_ascii=False))
        for item in results:
            if item["ok"]:
                print("OK   %s -> %s" % (item["link"], item["path"]), file=sys.stderr)
            else:
                print("FAIL %s (%s)" % (item["link"], item.get("error", "?")), file=sys.stderr)
    else:
        for item in results:
            if item["ok"]:
                print("OK   %s -> %s" % (item["link"], item["path"]))
            else:
                print("FAIL %s (%s)" % (item["link"], item.get("error", "?")))
    sys.exit(0 if all(item["ok"] for item in results) else 1)


if __name__ == "__main__":
    main()
