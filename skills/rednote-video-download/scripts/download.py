#!/usr/bin/env python3
"""小红书（RedNote）视频下载（纯标准库，零第三方依赖，Python 3.8+）。
行为需与 scripts/download.mjs 保持一致，改动时同步。

用法:
  python3 download.py [--help] <链接> [<链接>...] [-o <文件|目录>] [--text "原文|@文件"] [--json]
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
REFERER = "https://www.xiaohongshu.com/"
MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3
MAX_FILENAME_BYTES = 180
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
ITEM_ID_PATTERN = re.compile(r"(?:/discovery/item/|/explore/)([0-9a-f]{16,32})", re.I)
XHS_URL_PATTERN = re.compile(
    r"(?:https?://)?(?:www\.)?(?:xiaohongshu\.com|rednote\.com)/(?:discovery/item/|explore/)[0-9a-f]{16,32}",
    re.I,
)
XHS_SHORT_PATTERN = re.compile(r"(?:https?://)?xhslink\.com/[A-Za-z0-9/_-]+", re.I)
STATE_MARKER = "window.__INITIAL_STATE__="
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


def clean_text(text):
    return str(text or "").replace("\\:", ":").replace("\\/", "/").replace("\\.", ".")


def http_get(url, timeout=60, max_bytes=None, redirect=True, referer=None):
    headers = {"User-Agent": UA_MOBILE}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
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


def extract_links(text):
    """从粘贴原文提取小红书分享链接，按笔记 ID / 短链去重保序。"""
    out, seen = [], set()
    for candidate in re.findall(r"https?://[^\s\"'<>（）()]+", clean_text(text)):
        candidate = candidate.rstrip(".,;，。；：:!?！？")
        item = ITEM_ID_PATTERN.search(candidate)
        short = XHS_SHORT_PATTERN.search(candidate)
        if not item and not short:
            continue
        key = item.group(1) if item else short.group(0).rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
    return out


def resolve_link(link):
    """短链不跟随 302，从 Location 提取带 xsec_token 的完整笔记链接。"""
    stripped = clean_text(link).strip().rstrip(".,;，。；：:!?！？")
    if XHS_URL_PATTERN.search(stripped) and ITEM_ID_PATTERN.search(stripped):
        return stripped
    short = XHS_SHORT_PATTERN.search(stripped)
    if short:
        short_url = short.group(0)
        if not short_url.startswith("http"):
            short_url = "https://" + short_url
        try:
            http_get(short_url, timeout=30, max_bytes=4096, redirect=False)
            raise RuntimeError("小红书短链未发生重定向")
        except urllib.error.HTTPError as exc:
            if exc.code not in (301, 302, 303, 307, 308):
                raise RuntimeError("小红书短链请求失败（HTTP %s）" % exc.code) from exc
            location = clean_text(exc.headers.get("Location") or "")
            if XHS_URL_PATTERN.search(location) and ITEM_ID_PATTERN.search(location):
                return location
            raise RuntimeError("短链重定向未指向小红书笔记页")
    raise ValueError("不是有效的小红书视频链接（需包含 xiaohongshu.com/rednote.com 笔记或 xhslink.com 短链）")


def parse_initial_state(html):
    """解析 window.__INITIAL_STATE__；JS 的 undefined 值替换为 null。"""
    start = html.find(STATE_MARKER)
    if start < 0:
        raise RuntimeError("分享页缺少 __INITIAL_STATE__（可能需要 xsec_token 或触发登录/风控）")
    brace = html.find("{", start + len(STATE_MARKER))
    if brace < 0:
        raise RuntimeError("__INITIAL_STATE__ 结构异常")
    end = html.find("</script>", brace)
    chunk = html[brace:end if end > 0 else None].strip().rstrip(";")
    chunk = re.sub(r":undefined(?=[,}])", ":null", chunk)
    try:
        return json.loads(chunk)
    except ValueError as exc:
        raise RuntimeError("__INITIAL_STATE__ 不是合法 JSON（页面结构可能已变更）") from exc


def parse_media_v2(video):
    """mediaV2.stream 与 media.stream 二选一，统一为 {url, size, width, height, duration}。"""
    variants = []
    media_v2 = video.get("mediaV2")
    if isinstance(media_v2, str):
        try:
            media_v2 = json.loads(media_v2)
        except ValueError:
            media_v2 = None
    if isinstance(media_v2, dict):
        streams = media_v2.get("stream") or {}
        for codec in ("h264", "h265", "av1"):
            for item in streams.get(codec) or []:
                url = item.get("master_url") or item.get("masterUrl")
                if not isinstance(url, str) or not url.startswith(("http://", "https://", "//")):
                    continue
                variants.append({
                    "url": ("https:" + url) if url.startswith("//") else url,
                    "size": item.get("size") or 0,
                    "width": item.get("width") or 0,
                    "height": item.get("height") or 0,
                    "duration": item.get("duration") or 0,
                    "codec": codec,
                    "label": "%s %sx%s" % (codec.upper(), item.get("width") or "?", item.get("height") or "?"),
                    "backups": [("https:" + u) if u.startswith("//") else u for u in (item.get("backup_urls") or []) if isinstance(u, str)],
                })
    media = video.get("media") if isinstance(video.get("media"), dict) else {}
    if not variants:
        streams = media.get("stream") or {}
        for codec in ("h264", "h265", "av1"):
            for item in streams.get(codec) or []:
                url = item.get("masterUrl") or item.get("master_url")
                if not isinstance(url, str) or not url.startswith(("http://", "https://", "//")):
                    continue
                variants.append({
                    "url": ("https:" + url) if url.startswith("//") else url,
                    "size": item.get("size") or 0,
                    "width": item.get("width") or 0,
                    "height": item.get("height") or 0,
                    "duration": item.get("duration") or 0,
                    "codec": codec,
                    "label": "%s %sx%s" % (codec.upper(), item.get("width") or "?", item.get("height") or "?"),
                    "backups": [("https:" + u) if u.startswith("//") else u for u in (item.get("backupUrls") or []) if isinstance(u, str)],
                })
    seen = set()
    unique = []
    for item in variants:
        if item["url"] not in seen:
            seen.add(item["url"])
            unique.append(item)
    return unique


def fetch_note(url):
    body = http_get(url, timeout=30, max_bytes=4_000_000, referer=REFERER).decode("utf-8", "ignore")
    state = parse_initial_state(body)
    note_data = ((state.get("noteData") or {}).get("data") or {}).get("noteData") or {}
    if note_data.get("type") != "video":
        raise RuntimeError("该笔记不是视频内容（type=%s）" % note_data.get("type", "unknown"))
    video = note_data.get("video") or {}
    variants = parse_media_v2(video)
    if not variants:
        raise RuntimeError("视频笔记未返回可下载的 MP4 流（可能需要登录或权限受限）")
    return {
        "variants": variants,
        "title": note_data.get("title") or note_data.get("desc") or "video",
        "author": (note_data.get("user") or {}).get("nickName") or "rednote",
        "id": note_data.get("noteId") or (ITEM_ID_PATTERN.search(url).group(1) if ITEM_ID_PATTERN.search(url) else "video"),
        "duration": ((video.get("capa") or {}).get("duration")) or (variants[0].get("duration") or 0) / 1000,
    }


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


def download(variants, dest, title, as_dir):
    out = dest if not as_dir else os.path.join(dest, safe_filename(title) + ".mp4")
    out = unique_path(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    ranked = sorted(variants, key=lambda item: (item.get("width") or 0) * (item.get("height") or 0), reverse=True)
    last_err = None
    for variant in ranked:
        tmp = out + ".part"
        candidates = [variant["url"]] + list(variant.get("backups") or [])
        try:
            for url in dict.fromkeys(candidates):
                try:
                    with open(tmp, "wb") as output_file:
                        req = urllib.request.Request(url, headers={"User-Agent": UA_MOBILE, "Referer": REFERER})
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
            raise RuntimeError("所有直链均失败：%s" % last_err)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    raise RuntimeError("所有清晰度均下载失败：%s" % last_err)


def process(link, out, as_dir):
    result = {"link": link, "ok": False}
    try:
        url = resolve_link(link)
        meta = fetch_note(url)
        chosen = sorted(meta["variants"], key=lambda item: (item.get("width") or 0) * (item.get("height") or 0), reverse=True)[0]
        info = "  %s" % chosen["label"]
        if chosen.get("size"):
            info += " %.1fMB" % (chosen["size"] / 1048576)
        if meta.get("duration"):
            info += " %ss" % meta["duration"]
        print(info, file=sys.stderr)
        title = safe_filename(meta["author"], meta["title"], meta["id"])
        path, used = download(meta["variants"], out, title, as_dir)
        result.update({
            "path": path,
            "quality": used["label"],
            "size": os.path.getsize(path),
            "duration": meta["duration"],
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
    ap.add_argument("links", nargs="*", help="一个或多个小红书视频链接")
    ap.add_argument("--text", help="从原文提取链接（字面文本，或 @文件路径）")
    ap.add_argument("-o", help="单条：文件或目录；批量：目录；省略时按默认路径规则")
    ap.add_argument("--json", action="store_true", help="机器可读结果（stdout）")
    args = ap.parse_args()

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

    results = [process(link, out, as_dir) for link in links]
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
