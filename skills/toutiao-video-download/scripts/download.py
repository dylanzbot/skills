#!/usr/bin/env python3
"""头条视频下载（纯标准库，零第三方依赖，Python 3.8+）。
行为需与 scripts/download.mjs 保持一致，改动时同步。

用法:
  python3 download.py <链接> [<链接>...] [-q auto|480|720|1080] -o <文件|目录> [--json]
  python3 download.py --text "含链接的原文(或 @文件)" [-q ...] -o <目录> [--json]

- 链接支持：分享短链(m.toutiao.com/is/…)、桌面/移动正式页(/video/<id>/)、
  /item/<id>/、m.toutiao.com/i<id>/，全部归一到移动端视频页
- 批量（≥2 条链接）时 -o 必须是目录；单条可指定具体文件
- 文件名冲突自动加 _2/_3 后缀；--json 输出机器可读结果（批量为数组）
"""
import argparse
import base64
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import urljoin

UA_MOBILE = ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/120 Mobile Safari/537.36")
UA_DESKTOP = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126 Safari/537.36")
# 仅兜底用：接口 host 优先从页面引用的 JS 里动态发现，见 find_host()
LAST_KNOWN_HOST = "https://vod.bytedanceapi.com/?"
TOKEN_MARKER = "GetPlayInfoToken"  # 判别字段，变化时见 references/troubleshooting.md
TOKEN_FALLBACK_MARKER = "GetPlayInfo"
MIN_TOKEN_CANDIDATE = 200
MAX_FILENAME_BYTES = 180
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}

DEFAULT_HOST_DIRECTIVES = (
    "AGENTS.md", "CLAUDE.md", "CODEX.md", ".codex/AGENTS.md", ".agents/AGENTS.md"
)
HOST_DIRECTIVE_PATTERN = re.compile(
    r"(?:^|\n)\s*(?:[-*]\s*)?(?:默认)?(?:产出|输出|下载|保存)(?:目录|路径|位置)[^\n]{0,40}?`([^`\n]+)`"
)
WINDOWS_DRIVE_PATTERN = re.compile(r"^[A-Za-z]:[/\\]")


def http_get(url, ua=UA_MOBILE, timeout=60, max_bytes=None):
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        if max_bytes is None:
            return response.read()
        return response.read(max_bytes + 1)


def warn(message):
    print("warn: " + str(message), file=sys.stderr)


def is_termux():
    return bool(
        os.environ.get("TERMUX_VERSION")
        or "com.termux" in os.environ.get("PREFIX", "")
        or os.environ.get("ANDROID_ROOT") == "/system"
    )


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


def video_id(link):
    match = re.search(r"/(?:video|item)/(\d+)|/i(\d+)/|(?:video_id|item_id)=(\d+)", link)
    if match:
        return next(group for group in match.groups() if group)
    return None


def normalize_link(link):
    """任意形态的头条链接 → 移动端视频页（播放令牌只出现在移动端页）。"""
    m = re.search(r"/(?:video|item)/(\d+)/?", link)
    if m:
        return "https://m.toutiao.com/i" + m.group(1) + "/"
    return link  # 短链 / m.toutiao.com/i<id> 等：跟随重定向即可


def extract_links(text):
    """从粘贴的原文里提取头条链接（容忍尾随标点），去重保序。"""
    out, seen = [], set()
    for u in re.findall(r"https?://[^\s\"'<>（）()]+", text):
        u = u.rstrip(".,;，。；：:!?！？")
        host = urllib.parse.urlparse(u).hostname or ""
        if host != "toutiao.com" and not host.endswith(".toutiao.com"):
            continue
        key = video_id(u) or u.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        out.append(u)
    return out


def find_play_token(html):
    """动态找令牌：不写死字段名。
    特征：一段 Base64（可能 URL 编码过），解码后是 JSON，
    其 key（或值）含 GetPlayInfoToken，对应值是换行分隔的 k=v 查询参数。"""
    candidates = []
    for m in re.finditer(r"[A-Za-z0-9+/=%]{" + str(MIN_TOKEN_CANDIDATE) + r",}", html):
        c = m.group(0)
        candidates.append(c)
        try:
            candidates.append(urllib.parse.unquote(c))
        except Exception:
            pass
    seen = set()
    for c in dict.fromkeys(candidates):
        if c in seen:
            continue
        seen.add(c)
        s = c if len(c) % 4 == 0 else c + "=" * (-len(c) % 4)
        try:
            raw = base64.b64decode(s, validate=False)
        except Exception:
            continue
        if TOKEN_MARKER.encode() not in raw and TOKEN_FALLBACK_MARKER.encode() not in raw:
            continue
        try:
            obj = json.loads(raw.decode("utf-8", "ignore"))
        except Exception:
            continue
        if isinstance(obj, dict):
            pairs = obj.items()
        elif isinstance(obj, list):
            pairs = [(None, item) for item in obj]
        else:
            pairs = []
        for k, v in pairs:  # 标记在 key 上（如 {"GetPlayInfoToken": "k=v\n..."}）
            if TOKEN_MARKER in str(k) and isinstance(v, str) and "=" in v:
                return v.replace("\n", "&").strip("&")
        for k, v in pairs:  # 兜底：标记在值里
            if isinstance(v, str) and TOKEN_MARKER in v and "=" in v:
                return v.replace("\n", "&").strip("&")
        for k, v in pairs:  # 判别字段改名后的语义兜底
            if TOKEN_MARKER in str(k) or TOKEN_MARKER in str(v):
                continue
            for nested in re.findall(r"Action=GetPlayInfo[^\r\n]*", json.dumps(obj, ensure_ascii=False)):
                return nested.replace("\\n", "&")
    return None


def find_host(html):
    """动态找播放接口 host：页面引用的 JS 里 GetPlayInfo 前后拼出的 https 前缀。"""
    srcs = [
        html_lib.unescape(urljoin("https://m.toutiao.com/", match))
        for match in re.findall(r"""<script\b[^>]*\bsrc\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""", html, re.I)
        for match in [next(group for group in match if group)]
    ][:12]
    pref = [s for s in srcs if re.search(r"player|encrypt|short_video|xg|vod|video", s, re.I)]
    rest = [s for s in srcs if s not in pref]
    for src in (pref + rest)[:8]:
        try:
            body = http_get(src, UA_DESKTOP, 15, max_bytes=5_000_000).decode("utf-8", "ignore")
        except Exception:
            continue
        for m in re.finditer(TOKEN_MARKER + "|" + TOKEN_FALLBACK_MARKER, body):
            seg = body[max(0, m.start() - 400): m.start() + 400]
            urls = re.findall(r'["\'](https?://[^"\'\s]+)["\']', seg)
            if urls:
                u = urls[-1]
                return u if u.endswith("?") else (u + "?" if u.endswith("/") else u + "/?")
    warn("未在 JS 中定位到接口 host，使用已知兜底 " + LAST_KNOWN_HOST)
    return LAST_KNOWN_HOST


def pick_quality(play_list, want):
    def num(e):
        m = re.search(r"(\d+)", str(e.get("Definition", "")))
        return int(m.group(1)) if m else 0
    if want == "auto":
        return max(play_list, key=num)
    for e in play_list:
        if num(e) == int(want):
            return e
    best = max(play_list, key=num)
    print("warn: 没有 %sp 档，改用 %s" % (want, best.get("Definition")), file=sys.stderr)
    return best


def unique_path(out):
    if not os.path.exists(out):
        return out
    base, ext = os.path.splitext(out)
    i = 2
    while os.path.exists("%s_%d%s" % (base, i, ext)):
        i += 1
    return "%s_%d%s" % (base, i, ext)


def fetch_play_info(link, want):
    """抓页 → 令牌 → 播放信息；令牌失效（400/403）自动刷新一次。
    返回 (entry, html)；html 供取标题等复用。"""
    page = normalize_link(link)
    html = http_get(page, UA_MOBILE, max_bytes=2_000_000).decode("utf-8", "ignore")
    host = find_host(html)
    for attempt in (1, 2):
        query = find_play_token(html)
        if not query:
            raise RuntimeError("页面里找不到播放令牌（头条可能改版）")
        try:
            j = json.loads(http_get(host + query, UA_DESKTOP).decode("utf-8", "ignore"))
        except urllib.error.HTTPError as e:
            if attempt == 1 and e.code in (400, 403):
                # 令牌过期/失效：重抓页面换新令牌，再试一次
                html = http_get(page, UA_MOBILE, max_bytes=2_000_000).decode("utf-8", "ignore")
                host = find_host(html)
                continue
            raise
        result = j.get("Result") if isinstance(j, dict) else None
        data = result.get("Data") if isinstance(result, dict) else None
        play_list = data.get("PlayInfoList") if isinstance(data, dict) else None
        if not isinstance(play_list, list) or not play_list:
            raise RuntimeError("播放接口没有返回 PlayInfoList（下架/区域限制/付费？）")
        return pick_quality(play_list, want), html
    raise RuntimeError("播放接口重试后仍失败")


def get_title(html):
    for tag in re.findall(r"<meta\b[^>]*>", html, re.I):
        if not re.search(r'\bproperty\s*=\s*["\']og:title["\']', tag, re.I):
            continue
        m = re.search(r'\bcontent\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', tag, re.I)
        if m:
            return html_lib.unescape(next(group for group in m.groups() if group is not None)).strip()
    return "video"


def sanitize(title):
    t = re.sub(r'[\\/:*?"<>|\r\n]+', "_", title)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s*_\s*", "_", t)  # 冒号→下划线后清理残留空格
    return t or "video"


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


def download(entry, dest, title, as_dir):
    out = dest
    if as_dir:
        out = os.path.join(dest, safe_filename(title) + ".mp4")
    out = unique_path(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    last_err = None
    for key in ("MainPlayUrl", "BackupPlayUrl"):
        url = entry.get(key)
        if not url:
            continue
        tmp = out + ".part"
        try:
            with open(tmp, "wb") as f:
                req = urllib.request.Request(url, headers={"User-Agent": UA_MOBILE})
                with urllib.request.urlopen(req, timeout=300) as r:
                    raw_length = r.headers.get("Content-Length")
                    total = 0
                    while True:
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > 2 * 1024 ** 3:
                            raise RuntimeError("下载超过 2GB 上限，已中止")
                        f.write(chunk)
                    if raw_length:
                        expected = int(raw_length)
                        if expected >= 0 and total != expected:
                            raise RuntimeError("下载不完整：期望 %d 字节，实际 %d 字节" % (expected, total))
            with open(tmp, "rb") as f:
                if b"ftyp" not in f.read(12):
                    raise RuntimeError("文件头不是 MP4")
            os.replace(tmp, out)
            return out
        except Exception as e:  # noqa: BLE001
            last_err = e
            if os.path.exists(tmp):
                os.remove(tmp)
    raise RuntimeError("下载失败（主链与备链均失败）：%s" % last_err)


def process(link, q, out, as_dir):
    r = {"link": link, "ok": False}
    try:
        entry, html = fetch_play_info(link, q)
        size, dur = entry.get("Size"), entry.get("Duration")
        enc = entry.get("EncryptionMethod") or ""
        info = "  %s" % entry.get("Definition", "?")
        if size:
            info += " %.1fMB" % (size / 1048576)
        if dur:
            info += " %ds" % round(dur)
        print(info, file=sys.stderr)
        r["path"] = download(entry, out, get_title(html), as_dir)
        r["quality"] = entry.get("Definition")
        r["size"] = os.path.getsize(r["path"])
        r["duration"] = dur
        r["encrypted"] = bool(enc)
        if enc:
            warn("该视频启用了加密播放，普通播放器可能无法打开")
            try:
                os.remove(r["path"])
            except OSError:
                pass
            del r["path"], r["quality"], r["size"], r["duration"]
            r["error"] = "该视频启用了加密播放，无法直接保存"
            print("error: %s: %s" % (link, r["error"]), file=sys.stderr)
            return r
        r["ok"] = True
    except Exception as e:  # noqa: BLE001
        r["error"] = str(e)
        print("error: %s: %s" % (link, e), file=sys.stderr)
    return r


def main():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("links", nargs="*", help="一个或多个链接")
    ap.add_argument("--text", help="从原文提取链接（字面文本，或 @文件路径）")
    ap.add_argument("-q", default="auto", help="auto|480|720|1080")
    ap.add_argument("-o", help="单条：文件或目录；批量：目录；省略时按默认路径规则")
    ap.add_argument("--json", action="store_true", help="机器可读结果（stdout）")
    a = ap.parse_args()

    if a.q not in ("auto", "480", "720", "1080"):
        ap.error("-q 必须是 auto|480|720|1080")
    links = list(a.links)
    if a.text:
        if a.text.startswith("@"):
            try:
                with open(a.text[1:], encoding="utf-8", errors="ignore") as text_file:
                    src = text_file.read()
            except OSError as e:
                print("error: 读取原文文件失败: %s" % e, file=sys.stderr)
                sys.exit(1)
        else:
            src = a.text
        links += extract_links(src)
    if not links:
        print("error: 没有链接（传位置参数，或用 --text 传含链接的原文）", file=sys.stderr)
        sys.exit(1)

    out = a.o if a.o is not None else default_output_dir()
    if not a.o and len(links) > 1:
        warn("未指定 -o，批量下载使用默认目录: " + out)
    as_dir = len(links) > 1 or os.path.isdir(out) or out.endswith(("/", "\\"))
    if len(links) > 1 and not as_dir:
        print("error: 批量下载时 -o 必须是目录", file=sys.stderr)
        sys.exit(1)

    results = [process(l, a.q, out, as_dir) for l in links]
    if a.json:
        print(json.dumps(results, ensure_ascii=False))
        for r in results:
            if r["ok"]:
                print("OK   %s -> %s" % (r["link"], r["path"]), file=sys.stderr)
            else:
                print("FAIL %s (%s)" % (r["link"], r.get("error", "?")), file=sys.stderr)
    else:
        for r in results:
            if r["ok"]:
                print("OK   %s -> %s" % (r["link"], r["path"]))
            else:
                print("FAIL %s (%s)" % (r["link"], r.get("error", "?")))
    sys.exit(0 if all(r["ok"] for r in results) else 1)


if __name__ == "__main__":
    main()
