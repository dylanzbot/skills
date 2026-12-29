#!/usr/bin/env python3
"""微博视频下载（纯标准库，零第三方依赖，Python 3.8+）。
行为需与 scripts/download.mjs 保持一致，改动时同步。

用法:
  python3 download.py [--help] <链接> [<链接>...] [-q auto|1080|720|540] [-o <文件|目录>] [--text "原文|@文件"] [--json]
"""
import argparse
import html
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
M_WEIBO_REFERER = "https://m.weibo.cn/"
VIDEO_REFERER = "https://h5.video.weibo.com/"
MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3
MAX_FILENAME_BYTES = 180
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
RATIO_ORDER = [("4K", 2160), ("2K", 1440), ("1080P", 1080), ("720P", 720), ("480P", 480)]
QUALITY_MAP = {"1080": "1080P", "720": "720P", "540": "480P"}
FID_PATTERN = re.compile(r"(?:1034|1024)[:：](\d{10,22})")
STATUS_URL_PATTERN = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?weibo\.com/(?:u/)?\d+/([A-Za-z0-9]{6,12}|\d{10,22})(?=$|[/?#&])",
    re.I,
)
MAPP_URL_PATTERN = re.compile(
    r"(?:https?://)?(?:mapp\.api\.weibo\.cn/fx/|m\.weibo\.cn/(?:u/)?(?:\d+/)?(?:status/)?)([A-Za-z0-9]+)(?=$|[/?#&])",
    re.I,
)
RESERVED_MAPP_PATHS = {"status", "statuses", "detail", "u", "video", "tv", "profile", "search", "fx", "html"}
SHORT_PATTERN = re.compile(r"(?:https?://)?t\.cn/[A-Za-z0-9]+", re.I)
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
    return str(text or "").replace("\\:", ":").replace("\\/", "/")


def http_get(url, timeout=60, max_bytes=None, redirect=True, referer=None, xhr=False):
    headers = {"User-Agent": UA_MOBILE}
    if referer:
        headers["Referer"] = referer
    if xhr:
        headers["X-Requested-With"] = "XMLHttpRequest"
    req = urllib.request.Request(url, headers=headers)
    opener = NO_REDIRECT_OPENER.open if not redirect else urllib.request.urlopen
    with opener(req, timeout=timeout) as response:
        if max_bytes is None:
            return response.read()
        return response.read(max_bytes + 1)


def http_post(url, body, timeout=30, referer=None, extra_headers=None):
    headers = {"User-Agent": UA_MOBILE, "Content-Type": "application/x-www-form-urlencoded"}
    if referer:
        headers["Referer"] = referer
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=body.encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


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


def is_bid(value):
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9]{5,11}", value)) and not value.isdigit()


def extract_links(text):
    """从粘贴原文提取微博视频链接，按视频 ID / fid / 短链去重保序。"""
    out, seen = [], set()
    normalized = clean_text(text)
    for candidate in re.findall(r"https?://[^\s\"'<>（）()]+", normalized):
        candidate = candidate.rstrip(".,;，。；：:!?！？")
        if "mapp.api.weibo.cn/fx/" in candidate:
            key = candidate
            if key not in seen:
                seen.add(key)
                out.append(candidate)
            continue
        fid = FID_PATTERN.search(candidate)
        status = STATUS_URL_PATTERN.search(candidate)
        mapp = MAPP_URL_PATTERN.search(candidate)
        short = SHORT_PATTERN.search(candidate)
        if fid:
            key = fid.group(1)
        elif status:
            key = status.group(1)
        elif mapp:
            if mapp.group(1).lower() in RESERVED_MAPP_PATHS:
                continue
            key = mapp.group(1)
        elif short:
            key = short.group(0).rstrip("/")
        else:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
    for token in re.findall(r"https?://t\.cn/[A-Za-z0-9]+", normalized):
        key = token.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        out.append(token)
    return out


def resolve_link(link):
    """归一化链接：返回 ('fid', '<digits>') / ('bid', '<bid>') / ('mid', '<digits>')。"""
    stripped = clean_text(link).strip().rstrip(".,;，。；：:!?！？")
    fid = FID_PATTERN.search(stripped)
    if fid:
        return "fid", fid.group(1)
    status = STATUS_URL_PATTERN.search(stripped)
    if status:
        value = status.group(1)
        return ("mid" if value.isdigit() else "bid"), value
    mapp = MAPP_URL_PATTERN.search(stripped)
    if mapp:
        value = mapp.group(1)
        if value.lower() not in RESERVED_MAPP_PATHS:
            return ("mid" if value.isdigit() else "bid"), value
    if "mapp.api.weibo.cn/fx/" in stripped or "m.weibo.cn/status/" in stripped:
        return "fx", stripped
    short = SHORT_PATTERN.search(stripped)
    if short:
        short_url = short.group(0)
        if not short_url.startswith("http"):
            short_url = "https://" + short_url
        try:
            http_get(short_url, timeout=30, max_bytes=4096, redirect=False)
            raise RuntimeError("t.cn 短链未发生重定向")
        except urllib.error.HTTPError as exc:
            if exc.code not in (301, 302, 303, 307, 308):
                raise RuntimeError("t.cn 短链请求失败（HTTP %s）" % exc.code) from exc
            location = clean_text(exc.headers.get("Location") or "")
            return resolve_link(location)
    if "mapp.api.weibo.cn/fx/" in stripped or "m.weibo.cn/status/" in stripped:
        return "fx", stripped
    if re.fullmatch(r"\d{10,22}", stripped):
        return "mid", stripped
    if is_bid(stripped):
        return "bid", stripped
    raise ValueError("不是有效的微博视频链接（需包含 weibo.com 帖子、t.cn 短链或 fid）")


def parse_quality_label(label):
    match = re.search(r"(\d{3,4})\s*[Pp]", str(label or ""))
    return int(match.group(1)) if match else 0


def normalize_url(url):
    if not isinstance(url, str) or not url.startswith(("http://", "https://", "//")):
        return None
    return ("https:" + url) if url.startswith("//") else url


def dedup_urls(urls):
    result = []
    for url in urls:
        normalized = normalize_url(url)
        if normalized and normalized not in result:
            result.append(normalized)
    return result


def collect_variants(info, suffix=""):
    """从 m.weibo.cn 的 page_info 或星球视频的 Component_Play_Playinfo 收集 {label, url}。"""
    variants = []
    urls = info.get("urls") if isinstance(info.get("urls"), dict) else {}
    for label, url in urls.items():
        normalized = normalize_url(url)
        if normalized:
            variants.append({"label": str(label) + suffix, "url": normalized})
    video = info.get("video") if isinstance(info.get("video"), dict) else {}
    play_addr = video.get("play_addr") if isinstance(video.get("play_addr"), dict) else {}
    for url in play_addr.get("url_list") or []:
        normalized = normalize_url(url)
        if normalized:
            variants.append({"label": "默认" + suffix, "url": normalized})
    media = info.get("media_info") if isinstance(info.get("media_info"), dict) else {}
    for key in ("stream_url_hd", "stream_url"):
        normalized = normalize_url(media.get(key))
        if normalized:
            variants.append({"label": ("高清" + suffix) if key == "stream_url_hd" else ("默认" + suffix), "url": normalized})
    normalized = normalize_url(info.get("stream_url"))
    if normalized:
        variants.append({"label": "默认" + suffix, "url": normalized})
    seen = set()
    unique = []
    for variant in variants:
        if variant["url"] not in seen:
            seen.add(variant["url"])
            unique.append(variant)
    return unique


def fetch_by_status(value, allow_detail=True):
    errors = []
    for identifier in dict.fromkeys([value, str(value).lstrip("0")]):
        try:
            url = "https://m.weibo.cn/statuses/show?" + urllib.parse.urlencode({"id": identifier})
            raw = http_get(url, timeout=30, max_bytes=4_000_000, referer=M_WEIBO_REFERER, xhr=True).decode("utf-8", "ignore")
            data = json.loads(raw)
        except (urllib.error.URLError, ValueError) as exc:
            errors.append(str(exc))
            continue
        status = data.get("data") if isinstance(data, dict) else None
        if not isinstance(status, dict) and allow_detail:
            try:
                detail = http_get(
                    "https://m.weibo.cn/detail/" + identifier,
                    timeout=30,
                    max_bytes=4_000_000,
                    referer=M_WEIBO_REFERER,
                    xhr=True,
                ).decode("utf-8", "ignore")
                start = detail.find("$render_data")
                if start >= 0:
                    rendered, _ = json.JSONDecoder().raw_decode(detail[detail.find("{", start):])
                    rendered = rendered[0] if isinstance(rendered, list) else rendered
                    status = rendered.get("status") if isinstance(rendered, dict) else None
            except (urllib.error.URLError, ValueError) as exc:
                errors.append(str(exc))
        if not isinstance(status, dict):
            errors.append(data.get("msg", "返回数据为空") if isinstance(data, dict) else "返回异常")
            continue
        variants = collect_variants(status.get("page_info") or {})
        if not variants:
            errors.append("该微博没有可下载的 MP4")
            continue
        title = html.unescape(re.sub(r"<[^>]+>", "", status.get("text") or "")).strip()
        author = (status.get("user") or {}).get("screen_name") or "weibo"
        duration = ((status.get("page_info") or {}).get("media_info") or {}).get("duration")
        return {"variants": variants, "title": title, "author": author, "duration": duration, "id": status.get("id") or identifier}
    raise RuntimeError("获取微博帖子失败：" + "; ".join(errors))


def fetch_by_fid(fid):
    oid = "1034:" + fid
    page = "/show/" + oid
    url = "https://h5.video.weibo.com/api/component?" + urllib.parse.urlencode({"page": page})
    payload = "data=" + urllib.parse.quote(json.dumps({"Component_Play_Playinfo": {"oid": oid}}))
    raw = http_post(
        url,
        payload,
        timeout=30,
        referer=VIDEO_REFERER + oid,
        extra_headers={"X-Requested-With": "XMLHttpRequest", "PAGE-REFERER": page},
    ).decode("utf-8", "ignore")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("星球视频接口返回非 JSON（可能被风控拦截）") from exc
    info = (data.get("data") or {}).get("Component_Play_Playinfo")
    if not isinstance(info, dict):
        raise RuntimeError("fid 对应的视频不可见或接口改版（%s）" % (data.get("msg") or "无数据"))
    variants = collect_variants(info)
    if not variants:
        raise RuntimeError("该视频没有可下载的 MP4")
    return {
        "variants": variants,
        "title": info.get("title") or "video",
        "author": info.get("author") or "weibo",
        "duration": info.get("duration"),
        "id": info.get("mid") or fid,
    }


def fetch_by_fx(url):
    """轻享版分享链接 302 到 m.weibo.cn/status/<mid>，取移动端公开数据。"""
    try:
        http_get(url, timeout=30, max_bytes=4096, redirect=False)
        raise RuntimeError("轻享版分享链接未发生重定向")
    except urllib.error.HTTPError as exc:
        if exc.code not in (301, 302, 303, 307, 308):
            raise RuntimeError("轻享版分享链接请求失败（HTTP %s）" % exc.code) from exc
        location = clean_text(exc.headers.get("Location") or "")
    match = re.search(r"/status/(\d+)", location)
    if not match:
        raise RuntimeError("轻享版重定向未指向微博帖子")
    return fetch_by_status(match.group(1))


def pick_variant(variants, want):
    ranked = sorted(variants, key=lambda item: (parse_quality_label(item["label"]), len(item["url"])), reverse=True)
    if want == "auto":
        return ranked[0]
    target = QUALITY_MAP[want]
    exact = [item for item in ranked if parse_quality_label(item["label"]) == parse_quality_label(target)]
    if exact:
        return exact[0]
    best = min(ranked, key=lambda item: abs(parse_quality_label(item["label"]) - parse_quality_label(target)))
    warn("没有 %s 档，改用 %s" % (target, best["label"]))
    return best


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
    ordered = list(variants)
    if preferred is not None:
        ordered = [preferred] + [item for item in ordered if item is not preferred]
    out = dest if not as_dir else os.path.join(dest, safe_filename(title) + ".mp4")
    out = unique_path(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    last_err = None
    for variant in ordered:
        tmp = out + ".part"
        try:
            with open(tmp, "wb") as output_file:
                req = urllib.request.Request(
                    variant["url"], headers={"User-Agent": UA_MOBILE, "Referer": M_WEIBO_REFERER}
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
        kind, value = resolve_link(link)
        if kind == "fid":
            meta = fetch_by_fid(value)
        elif kind == "fx":
            meta = fetch_by_fx(value)
        else:
            meta = fetch_by_status(value)
        chosen = pick_variant(meta["variants"], want)
        duration = meta.get("duration")
        info = "  %s" % chosen["label"]
        if duration:
            info += " %ss" % duration
        print(info, file=sys.stderr)
        title = safe_filename(meta["author"], meta["title"], meta["id"])
        path, used = download(meta["variants"], out, title, as_dir, chosen)
        result.update({
            "path": path,
            "quality": used["label"],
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
    ap.add_argument("links", nargs="*", help="一个或多个微博视频链接")
    ap.add_argument("--text", help="从原文提取链接（字面文本，或 @文件路径）")
    ap.add_argument("-q", default="auto", help="auto|1080|720|540")
    ap.add_argument("-o", help="单条：文件或目录；批量：目录；省略时按默认路径规则")
    ap.add_argument("--json", action="store_true", help="机器可读结果（stdout）")
    args = ap.parse_args()

    if args.q != "auto" and args.q not in QUALITY_MAP:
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
