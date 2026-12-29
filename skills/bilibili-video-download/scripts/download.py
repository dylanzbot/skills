#!/usr/bin/env python3
"""B 站视频下载（纯标准库，零第三方依赖，Python 3.8+）。
行为需与 scripts/download.mjs 保持一致，改动时同步。

用法:
  python3 download.py [--help] <链接> [<链接>...] [-q auto|360|480|720|1080] [-p <分P>] [-o <文件|目录>] [--text "原文|@文件"] [--json]
"""
import argparse
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import Cookie, CookieJar
from pathlib import Path

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
REFERER = "https://www.bilibili.com/video/"
UA_DESKTOP = UA
UA_MOBILE = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36"
MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3
MAX_FILENAME_BYTES = 180
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
QUALITY_MAP = {"360": 16, "480": 32, "720": 64, "1080": 80}
QUALITY_NAMES = {16: "360p", 32: "480p", 64: "720p", 80: "1080p", 120: "4K"}
QUALITY_ORDER = [120, 80, 64, 32, 16]
BV_PATTERN = re.compile(r"BV[0-9A-Za-z]{10}")
URL_PATTERN = re.compile(r"(?:https?://)?(?:www\.|m\.)?bilibili\.com/video/(BV[0-9A-Za-z]{10})", re.I)
SHORT_PATTERN = re.compile(r"(?:https?://)?b23\.tv/[A-Za-z0-9]+")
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
COOKIE_JAR = CookieJar()
COOKIE_OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(COOKIE_JAR))


def mint_buvid():
    """领取匿名设备标识 buvid3/buvid4（不含登录态），避免无 Cookie 首请求触发 412。"""
    url = "https://api.bilibili.com/x/frontend/finger/spi"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA_DESKTOP, "Referer": "https://www.bilibili.com"})
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.loads(response.read().decode("utf-8", "ignore"))
        b3 = (data.get("data") or {}).get("b_3")
        b4 = (data.get("data") or {}).get("b_4")
        if b3:
            COOKIE_JAR.set_cookie(
                Cookie(
                    version=0, name="buvid3", value=b3, port=None, port_specified=False,
                    domain=".bilibili.com", domain_specified=True, domain_initial_dot=True,
                    path="/", path_specified=True, secure=False, expires=None, discard=True,
                    comment=None, comment_url=None, rest={}, rfc2109=False,
                )
            )
        if b4:
            COOKIE_JAR.set_cookie(
                Cookie(
                    version=0, name="buvid4", value=b4, port=None, port_specified=False,
                    domain=".bilibili.com", domain_specified=True, domain_initial_dot=True,
                    path="/", path_specified=True, secure=False, expires=None, discard=True,
                    comment=None, comment_url=None, rest={}, rfc2109=False,
                )
            )
        if b3:
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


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


def http_get(url, timeout=60, max_bytes=None, redirect=True, referer=None, ua=None):
    headers = {"User-Agent": ua or UA_DESKTOP}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    if not redirect:
        opener = NO_REDIRECT_OPENER.open
    elif COOKIE_JAR:
        opener = COOKIE_OPENER.open
    else:
        opener = urllib.request.urlopen
    with opener(req, timeout=timeout) as response:
        if max_bytes is None:
            return response.read()
        return response.read(max_bytes + 1)


def api_get(url):
    raw = http_get(url, timeout=30, max_bytes=2_000_000, referer=REFERER).decode("utf-8", "ignore")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("接口返回非 JSON（可能被风控拦截，HTTP 412）") from exc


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
    """从原文提取 B 站链接、短链与裸 BV 号，按 BV 号去重保序。"""
    out, seen = [], set()
    text = clean_text(text)
    for candidate in re.findall(r"https?://[^\s\"'<>（）()\\]+", text):
        candidate = candidate.rstrip(".,;，。；：:!?！？")
        match = URL_PATTERN.search(candidate)
        if not match and SHORT_PATTERN.fullmatch(candidate):
            out.append(candidate)
            continue
        if match:
            bvid = match.group(1)
            if bvid not in seen:
                seen.add(bvid)
                out.append(candidate)
    for token in re.findall(r"\bBV[0-9A-Za-z]{10}\b", text):
        bvid = token
        if bvid not in seen:
            seen.add(bvid)
            out.append(bvid)
    return out


def resolve_bvid(link):
    """返回 (bvid, 是否短链)：完整链接直接取 BV 号，短链取 302 Location。"""
    stripped = clean_text(link).strip().rstrip(".,;，。；：:!?！？")
    match = URL_PATTERN.search(stripped)
    if match:
        return match.group(1), False
    if re.fullmatch(r"BV[0-9A-Za-z]{10}", stripped):
        return stripped, False
    short = SHORT_PATTERN.search(stripped)
    if short:
        try:
            short_url = short.group(0)
            http_get(short_url if short_url.startswith("http") else "https://" + short_url, redirect=False)
        except urllib.error.HTTPError as exc:
            location = exc.headers.get("Location") or ""
            match = URL_PATTERN.search(location)
            if match:
                return match.group(1), True
            raise RuntimeError("短链重定向未指向 B 站视频页") from exc
        raise RuntimeError("短链未发生重定向")
    raise ValueError("不是有效的 B 站视频链接（需包含 BV 号或 b23.tv 短链）")


def fetch_json(url, ua=None):
    raw = http_get(url, timeout=30, max_bytes=2_000_000, referer=REFERER, ua=ua).decode("utf-8", "ignore")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("接口返回非 JSON（可能被风控拦截，HTTP 412）") from exc
    if not isinstance(data, dict):
        raise RuntimeError("接口返回异常")
    code = data.get("code")
    if code != 0:
        message = data.get("message") or "未知错误"
        if code in (-62002, -40355):
            raise RuntimeError("视频不可见或需要大会员/付费（code=%s）：%s" % (code, message))
        raise RuntimeError("B 站接口错误（code=%s）：%s" % (code, message))
    return data.get("data")


def pick_quality(accept_quality, want):
    available = [int(q) for q in (accept_quality or []) if int(q) in QUALITY_ORDER]
    if not available:
        available = [16]
    if want == "auto":
        return max(available)
    target = QUALITY_MAP[want]
    if target in available:
        return target
    closest = min(available, key=lambda q: abs(q - target))
    warn("没有 %sp 档，改用 %s" % (want, QUALITY_NAMES.get(closest, closest)))
    return closest


def quality_label(qn):
    return QUALITY_NAMES.get(int(qn or 0), str(qn or "?"))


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
    return re.sub(r"\s+", " ", cleaned).strip() or "video"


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


def download_segment(segment, path, referer=None, ua=None):
    """下载单个 durl 分段：先直接流式下载，长度不足或失败则按 Range 分块补齐。"""
    expected = int(segment.get("size") or 0)
    candidates = [segment.get("url")] + list(segment.get("backup_url") or [])

    def open_url(url, range_header=None):
        headers = {"User-Agent": ua or UA_DESKTOP, "Referer": referer or REFERER}
        if range_header:
            headers["Range"] = range_header
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)

    for url in candidates:
        if not url:
            continue
        tmp = path + ".part"
        try:
            with open(tmp, "wb") as output_file:
                with open_url(url) as response:
                    raw_length = response.headers.get("Content-Length")
                    total = 0
                    header_checked = False
                    while True:
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        if not header_checked:
                            if b"ftyp" not in chunk[:12]:
                                raise RuntimeError("文件头不是 MP4")
                            header_checked = True
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            raise RuntimeError("下载超过 2GB 上限，已中止")
                        output_file.write(chunk)
                    if raw_length and not expected:
                        http_length = int(raw_length)
                        if http_length >= 0 and total != http_length:
                            raise RuntimeError("下载不完整：期望 %d 字节，实际 %d 字节" % (http_length, total))
            if expected and total > expected:
                raise RuntimeError("下载内容超过接口声明大小：%d > %d" % (total, expected))
            if total > 0 and (not expected or total == expected):
                return tmp, total
            if expected:
                warn("直链在 %d/%d 字节处中断，改用 Range 分块补齐" % (total, expected))
                with open(tmp, "r+b") as output_file:
                    output_file.truncate(total)
                    output_file.seek(total)
                    CHUNK = 1024 * 1024
                    while total < expected:
                        end = min(total + CHUNK - 1, expected - 1)
                        succeed = False
                        for candidate in candidates:
                            if not candidate:
                                continue
                            try:
                                with open_url(candidate, "bytes=%d-%d" % (total, end)) as response:
                                    if response.status != 206:
                                        continue
                                    chunk = response.read(end - total + 1)
                                if len(chunk) != end - total + 1:
                                    continue
                                output_file.write(chunk)
                                total += len(chunk)
                                succeed = True
                                break
                            except Exception:
                                continue
                        if not succeed:
                            raise RuntimeError("Range 分块下载失败（偏移 %d）" % total)
                return tmp, total
            raise RuntimeError("下载内容为空")
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if os.path.exists(tmp):
                os.remove(tmp)
    raise RuntimeError("分段所有直链均失败：%s" % last_err)


def download(durl_list, dest, title, as_dir, referer=None, ua=None):
    out = dest
    if as_dir:
        out = os.path.join(dest, safe_filename(title) + ".mp4")
    out = unique_path(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    part_files = []
    try:
        total_written = 0
        for index, segment in enumerate(durl_list):
            tmp, written = download_segment(segment, out + ("" if len(durl_list) == 1 else ".%d" % index), referer=referer, ua=ua)
            part_files.append(tmp)
            total_written += written
        if len(part_files) == 1:
            os.replace(part_files[0], out)
            part_files.clear()
        else:
            with open(out, "wb") as merged:
                for tmp in part_files:
                    with open(tmp, "rb") as source:
                        while True:
                            chunk = source.read(256 * 1024)
                            if not chunk:
                                break
                            merged.write(chunk)
            for tmp in part_files:
                os.remove(tmp)
            part_files.clear()
        return out
    except Exception:
        for tmp in part_files:
            if os.path.exists(tmp):
                os.remove(tmp)
        raise


def process(link, want, page, out, as_dir):
    result = {"link": link, "ok": False}
    try:
        bvid, was_short = resolve_bvid(link)
        mint_buvid()
        def fetch_with_ua(url):
            try:
                return fetch_json(url, UA_DESKTOP)
            except (urllib.error.URLError, RuntimeError):
                return fetch_json(url, UA_MOBILE)

        pagelist = fetch_with_ua(
            "https://api.bilibili.com/x/player/pagelist?" + urllib.parse.urlencode({"bvid": bvid})
        )
        if not isinstance(pagelist, list) or not pagelist:
            raise RuntimeError("视频没有可用分 P")
        if page < 1 or page > len(pagelist):
            raise ValueError("分 P 序号 %d 超出范围（共 %d P）" % (page, len(pagelist)))
        part = pagelist[page - 1]
        cid = part.get("cid")
        if not cid:
            raise RuntimeError("分页信息缺少 cid")
        referer = "https://www.bilibili.com/video/%s/" % bvid
        errors = []
        for ua in (UA_DESKTOP, UA_MOBILE):
            for round_index in range(2):
                try:
                    probe = fetch_json(
                        "https://api.bilibili.com/x/player/playurl?"
                        + urllib.parse.urlencode({"bvid": bvid, "cid": cid, "qn": 80, "fnval": 0, "fourk": 1}),
                        ua,
                    )
                    qn = pick_quality(probe.get("accept_quality"), want)
                    play = fetch_json(
                        "https://api.bilibili.com/x/player/playurl?"
                        + urllib.parse.urlencode({"bvid": bvid, "cid": cid, "qn": qn, "fnval": 0, "fourk": 1}),
                        ua,
                    )
                    durl_list = play.get("durl") or []
                    if not durl_list:
                        raise RuntimeError("播放接口没有返回 durl（视频不可见或需要权限？）")
                    actual_qn = play.get("quality") or qn
                    size = sum(int(item.get("size") or 0) for item in durl_list)
                    duration = part.get("duration")
                    info = "  %s" % quality_label(actual_qn)
                    if size:
                        info += " %.1fMB" % (size / 1048576)
                    if duration:
                        info += " %ss" % duration
                    print(info, file=sys.stderr)
                    part_title = sanitize(part.get("part") or ("P%d" % page))
                    title = safe_filename(part_title, bvid) if len(pagelist) == 1 else safe_filename("P%d" % page, part_title, bvid)
                    result["path"] = download(durl_list, out, title, as_dir, referer=referer, ua=ua)
                    result["quality"] = quality_label(actual_qn)
                    result["size"] = os.path.getsize(result["path"])
                    result["duration"] = duration
                    result["ok"] = True
                    return result
                except Exception as exc:  # noqa: BLE001
                    message = str(exc)
                    if "不可见或需要大会员" in message or "接口错误" in message:
                        raise
                    errors.append("%s#%d: %s" % ("desktop" if ua == UA_DESKTOP else "mobile", round_index + 1, message))
                    if round_index == 0 and ("412" in message or "403" in message or "风控" in message):
                        mint_buvid()
                        time.sleep(0.3 + random.random() * 0.4)
        raise RuntimeError("所有 UA 均下载失败：" + "; ".join(errors))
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
    ap.add_argument("links", nargs="*", help="一个或多个 B 站视频链接")
    ap.add_argument("--text", help="从原文提取链接（字面文本，或 @文件路径）")
    ap.add_argument("-q", default="auto", help="auto|360|480|720|1080")
    ap.add_argument("-p", type=int, default=1, help="多 P 视频的 1 起始分 P，默认 1")
    ap.add_argument("-o", help="单条：文件或目录；批量：目录；省略时按默认路径规则")
    ap.add_argument("--json", action="store_true", help="机器可读结果（stdout）")
    args = ap.parse_args()

    if args.q != "auto" and args.q not in QUALITY_MAP:
        ap.error("-q 必须是 auto|360|480|720|1080")
    if args.p < 1:
        ap.error("-p 必须 >= 1")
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

    results = [process(link, args.q, args.p, out, as_dir) for link in links]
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
