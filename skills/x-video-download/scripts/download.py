#!/usr/bin/env python3
"""X（原 Twitter）视频下载（纯标准库，零第三方依赖，Python 3.8+）。
行为需与 scripts/download.mjs 保持一致，改动时同步。

用法:
  python3 download.py [--help] <链接> [<链接>...] [-q auto|480|720|1080] [-o <文件|目录>] [--text "原文|@文件"] [--json]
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

UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36"
MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3
MAX_FILENAME_BYTES = 180
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
API_TEMPLATES = (
    "https://api.fxtwitter.com/{user}/status/{status_id}",
    "https://api.vxtwitter.com/{user}/status/{status_id}",
)
DEFAULT_HOST_DIRECTIVES = (
    "AGENTS.md", "CLAUDE.md", "CODEX.md", ".codex/AGENTS.md", ".agents/AGENTS.md"
)
HOST_DIRECTIVE_PATTERN = re.compile(
    r"(?:^|\n)\s*(?:[-*]\s*)?(?:默认)?(?:产出|输出|下载|保存)(?:目录|路径|位置)[^\n]{0,40}?`([^`\n]+)`"
)
STATUS_PATTERN = re.compile(
    r"(?:https?://)?(?:www\.|m\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,20})/status/(\d+)"
)


def warn(message):
    print("warn: " + str(message), file=sys.stderr)


def is_termux():
    return bool(
        os.environ.get("TERMUX_VERSION")
        or "com.termux" in os.environ.get("PREFIX", "")
        or os.environ.get("ANDROID_ROOT") == "/system"
    )


def http_get(url, timeout=60, max_bytes=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as response:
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


def extract_links(text):
    """从粘贴原文中提取 X 视频链接，按帖子 ID 去重保序。"""
    out, seen = [], set()
    for candidate in re.findall(r"https?://[^\s\"'<>（）()]+", text):
        candidate = candidate.rstrip(".,;，。；：:!?！？")
        m = STATUS_PATTERN.search(candidate)
        if not m or m.group(2) in seen:
            continue
        seen.add(m.group(2))
        out.append(candidate)
    return out


def parse_status(link):
    """支持位置参数中的裸用户/status ID，也支持完整链接。"""
    m = STATUS_PATTERN.search(link)
    if m:
        return m.group(1), m.group(2)
    m = re.fullmatch(r"([A-Za-z0-9_]{1,20})/status/(\d+)", link.strip())
    if m:
        return m.group(1), m.group(2)
    m = re.fullmatch(r"(\d+)", link.strip())
    if m:
        return "i", m.group(1)
    return None


def is_mp4_url(url, container=None, content_type=None):
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    if container and container.lower() != "mp4":
        return False
    if content_type and "mp4" not in content_type.lower():
        return False
    parsed = urllib.parse.urlparse(url)
    return parsed.hostname == "video.twimg.com" and parsed.path.lower().endswith(".mp4")


def extract_variants(data, api_name):
    """把 fxtwitter / vxtwitter 的响应归一为 {url, width, height, bitrate} 列表。"""
    variants = []
    if api_name == "fxtwitter":
        tweet = data.get("tweet") if isinstance(data.get("tweet"), dict) else {}
        if data.get("code") not in (None, 200):
            return [], ""
        author = tweet.get("author") or {}
        user = author.get("screen_name", "") if isinstance(author, dict) else ""
        media = tweet.get("media") or {}
        videos = media.get("videos") if isinstance(media, dict) else None
        if not isinstance(videos, list):
            videos = media.get("all") if isinstance(media, dict) else None
        for video in videos or []:
            if not isinstance(video, dict):
                continue
            entries = video.get("formats") or video.get("variants") or [video]
            for item in entries:
                if not isinstance(item, dict):
                    continue
                if not is_mp4_url(item.get("url"), item.get("container"), item.get("content_type")):
                    continue
                width, height = parse_resolution(item)
                variants.append({
                    "url": item["url"],
                    "width": width or video.get("width") or 0,
                    "height": height or video.get("height") or 0,
                    "bitrate": item.get("bitrate") or 0,
                })
        duration = (videos or [{}])[0].get("duration") if videos else None
        return variants, str(user)

    media_extended = data.get("media_extended") or []
    for item in media_extended:
        if not isinstance(item, dict) or item.get("type") != "video":
            continue
        if not is_mp4_url(item.get("url")):
            continue
        size = item.get("size") or {}
        variants.append({
            "url": item["url"],
            "width": size.get("width") or 0,
            "height": size.get("height") or 0,
            "bitrate": 0,
        })
    return variants, str(data.get("user_screen_name") or "")


def short_side(variant):
    width = int(variant.get("width") or 0)
    height = int(variant.get("height") or 0)
    return min(width, height) if width and height else 0


def parse_resolution(variant):
    """从 avc1/<width>x<height>/ 路径提取分辨率，元数据缺尺寸时兜底。"""
    url = str(variant.get("url") or "")
    m = re.search(r"/(\d{2,5})x(\d{2,5})/", url)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def filled_variants(variants):
    result = []
    for variant in variants:
        item = dict(variant)
        if not item.get("width") or not item.get("height"):
            width, height = parse_resolution(item)
            item["width"] = item.get("width") or width
            item["height"] = item.get("height") or height
        result.append(item)
    return result


def quality_label(variant):
    side = short_side(variant)
    if side >= 1000:
        return "1080p"
    if side >= 650:
        return "720p"
    if side >= 400:
        return "480p"
    return "360p" if side else "?"


def pick_variant(variants, want):
    ordered = sorted(variants, key=lambda e: (short_side(e), int(e.get("bitrate") or 0)), reverse=True)
    if want == "auto":
        return ordered[0]
    target = int(want)
    exact = [e for e in ordered if short_side(e) == target]
    if exact:
        return exact[0]
    best = min(ordered, key=lambda e: (abs(short_side(e) - target), -int(e.get("bitrate") or 0)))
    warn(f"没有 {target}p 档，改用 {quality_label(best)}")
    return best


def fetch_metadata(user, status_id):
    errors = []
    for template in API_TEMPLATES:
        api_name = "fxtwitter" if "fxtwitter" in template else "vxtwitter"
        url = template.format(user=user, status_id=status_id)
        try:
            data = json.loads(http_get(url, timeout=30, max_bytes=2_000_000).decode("utf-8", "ignore"))
        except (urllib.error.URLError, ValueError) as exc:
            errors.append(f"{api_name}: {exc}")
            continue
        if not isinstance(data, dict):
            errors.append(f"{api_name}: 响应不是 JSON 对象")
            continue
        variants, author = extract_variants(data, api_name)
        if variants:
            return filled_variants(variants), author, data.get("tweet", data) if isinstance(data, dict) else {}
        errors.append(f"{api_name}: 无可用 MP4 档")
    raise RuntimeError("获取视频元数据失败：" + "; ".join(errors))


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


def download(variants, dest, title, as_dir, preferred=None):
    out = dest
    if as_dir:
        out = os.path.join(dest, safe_filename(title) + ".mp4")
    out = unique_path(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    ordered = sorted(variants, key=lambda e: (short_side(e), int(e.get("bitrate") or 0)), reverse=True)
    if preferred is not None:
        ordered = [preferred] + [v for v in ordered if v is not preferred]
    last_err = None
    for variant in ordered:
        tmp = out + ".part"
        try:
            with open(tmp, "wb") as output_file:
                req = urllib.request.Request(variant["url"], headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=300) as response:
                    expected_header = response.headers.get("Content-Length")
                    total = 0
                    while True:
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            raise RuntimeError("下载超过 2GB 上限，已中止")
                        output_file.write(chunk)
                    if expected_header:
                        expected = int(expected_header)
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
    raise RuntimeError("所有 MP4 档均下载失败：%s" % last_err)


def process(link, want, out, as_dir):
    result = {"link": link, "ok": False}
    try:
        parsed = parse_status(link)
        if not parsed:
            raise ValueError("不是有效的 X 视频链接（需包含 /<user>/status/<id>）")
        user, status_id = parsed
        variants, author, tweet = fetch_metadata(user, status_id)
        chosen = pick_variant(variants, want)
        duration = tweet.get("media", {}).get("videos", [{}])[0].get("duration") if isinstance(tweet, dict) else None
        if duration is None and isinstance(tweet, dict):
            for item in tweet.get("media", {}).get("all", []) or []:
                if isinstance(item, dict) and item.get("duration"):
                    duration = item.get("duration")
                    break
        info = "  %s" % quality_label(chosen)
        if duration:
            info += " %.0fs" % float(duration)
        print(info, file=sys.stderr)
        title = safe_filename(author or "x", status_id)
        path, used = download(variants, out, title, as_dir, chosen)
        result.update({
            "path": path,
            "quality": quality_label(used),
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
    ap.add_argument("links", nargs="*", help="一个或多个 X 视频链接")
    ap.add_argument("--text", help="从原文提取链接（字面文本，或 @文件路径）")
    ap.add_argument("-q", default="auto", help="auto|480|720|1080（按短边近似）")
    ap.add_argument("-o", help="单条：文件或目录；批量：目录；省略时按默认路径规则")
    ap.add_argument("--json", action="store_true", help="机器可读结果（stdout）")
    args = ap.parse_args()

    if args.q not in ("auto", "480", "720", "1080"):
        ap.error("-q 必须是 auto|480|720|1080")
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
