#!/usr/bin/env node
// 头条视频下载（Node 18+，仅内置模块）。
// 行为需与 scripts/download.py 保持一致，改动时同步。
//
// 用法:
//   node download.mjs <链接> [<链接>...] [-q auto|480|720|1080] -o <文件|目录> [--json]
//   node download.mjs --text "含链接的原文(或 @文件)" [-q ...] -o <目录> [--json]
//
// - 链接支持：分享短链(m.toutiao.com/is/…)、桌面/移动正式页(/video/<id>/)、
//   /item/<id>/、m.toutiao.com/i<id>/，全部归一到移动端视频页
// - 批量（≥2 条链接）时 -o 必须是目录；单条可指定具体文件
// - 文件名冲突自动加 _2/_3 后缀；--json 输出机器可读结果（批量为数组）
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const UA_MOBILE =
  "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36";
const UA_DESKTOP =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36";
// 仅兜底用：接口 host 优先从页面引用的 JS 里动态发现，见 findHost()
const LAST_KNOWN_HOST = "https://vod.bytedanceapi.com/";
const TOKEN_MARKER = "GetPlayInfoToken"; // 判别字段，变化时见 references/troubleshooting.md
const TOKEN_FALLBACK_MARKER = "GetPlayInfo";
const MIN_TOKEN_CANDIDATE = 200;
const MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3;
const MAX_FILENAME_BYTES = 180;
const WINDOWS_RESERVED_NAMES = new Set([
  "CON", "PRN", "AUX", "NUL",
  ...Array.from({ length: 9 }, (_, index) => `COM${index + 1}`),
  ...Array.from({ length: 9 }, (_, index) => `LPT${index + 1}`)
]);
const DEFAULT_HOST_DIRECTIVES = [
  "AGENTS.md", "CLAUDE.md", "CODEX.md", ".codex/AGENTS.md", ".agents/AGENTS.md"
];
const HOST_DIRECTIVE_PATTERN =
  /(?:^|\n)\s*(?:[-*]\s*)?(?:默认)?(?:产出|输出|下载|保存)(?:目录|路径|位置)[^\n]{0,40}?`([^`\n]+)`/;

function warn(message) {
  console.error(`warn: ${message}`);
}

function die(msg) {
  console.error(`error: ${msg}`);
  process.exit(1);
}

function isTermux() {
  return Boolean(
    process.env.TERMUX_VERSION ||
    (process.env.PREFIX || "").includes("com.termux") ||
    process.env.ANDROID_ROOT === "/system"
  );
}

const USAGE =
  "用法: node download.mjs [--help] <链接> [...] [-q auto|480|720|1080] " +
  "[-o <文件|目录>] [--text 原文|@文件] [--json]";

function defaultOutputDir() {
  const cwd = process.cwd();
  const home = os.homedir();
  for (const name of DEFAULT_HOST_DIRECTIVES) {
    for (const base of [cwd, path.dirname(cwd), home]) {
      const candidate = path.join(base, name);
      if (!fs.existsSync(candidate) || !fs.statSync(candidate).isFile()) continue;
      let content;
      try {
        content = fs.readFileSync(candidate, "utf8");
      } catch {
        continue;
      }
      const match = HOST_DIRECTIVE_PATTERN.exec(content);
      if (!match) continue;
      const raw = match[1].replace(/^~(?=[/\\]|$)/, home);
      const dir = path.isAbsolute(raw) ? raw : path.resolve(path.dirname(candidate), raw);
      try {
        fs.mkdirSync(dir, { recursive: true });
        if (fs.accessSync(dir, fs.constants.W_OK) === undefined) return dir;
      } catch {
        // 继续尝试下一候选
      }
    }
  }
  if (process.env.CODEX_ON_DEVICE !== "1" && process.platform !== "win32" &&
      process.platform !== "android" && !isTermux()) {
    const workspaceDownloads = path.join(cwd, "downloads");
    try {
      fs.mkdirSync(workspaceDownloads, { recursive: true });
      fs.accessSync(workspaceDownloads, fs.constants.W_OK);
      return workspaceDownloads;
    } catch {
      // 落到系统下载目录
    }
  }
  if (process.platform === "win32") return path.join(process.env.USERPROFILE || home, "Downloads");
  if (process.platform === "android" || isTermux()) return "/sdcard/Download";
  return path.join(home, "Downloads");
}

function videoId(link) {
  const m = link.match(/\/(?:video|item)\/(\d+)|(?:\/i(\d+)\/)|(?:video_id|item_id)=(\d+)/);
  return m ? (m[1] || m[2] || m[3]) : null;
}

function parseArgs(argv) {
  const a = { links: [], q: "auto", o: null, text: null, json: false };
  for (let i = 0; i < argv.length; i++) {
    const v = argv[i];
    if (v === "--help" || v === "-h") {
      console.log(USAGE);
      process.exit(0);
    }
    if (v === "-q") {
      if (i + 1 >= argv.length) die(`-q 缺少参数\n${USAGE}`);
      a.q = argv[++i];
    } else if (v === "-o") {
      if (i + 1 >= argv.length) die(`-o 缺少参数\n${USAGE}`);
      a.o = argv[++i];
    } else if (v === "--text") {
      if (i + 1 >= argv.length) die(`--text 缺少参数\n${USAGE}`);
      a.text = argv[++i];
    } else if (v === "--json") a.json = true;
    else if (v.startsWith("-")) die(`未知参数 ${v}\n${USAGE}`);
    else a.links.push(v);
  }
  if (!["auto", "480", "720", "1080"].includes(a.q)) die(`-q 必须是 auto|480|720|1080\n${USAGE}`);
  return a;
}

async function get(url, ua = UA_MOBILE, timeout = 60, maxBytes = null) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout * 1000);
  try {
    const response = await fetch(url, {
      headers: { "User-Agent": ua },
      redirect: "follow",
      signal: controller.signal
    });
    if (!response.ok)
      throw new Error(
        `HTTP ${response.status} (${response.status === 400 || response.status === 403 ? "令牌可能失效" : "for " + url})`
      );
    if (maxBytes === null) return Buffer.from(await response.arrayBuffer());
    const reader = response.body.getReader();
    const chunks = [];
    let size = 0;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      chunks.push(value);
      size += value.length;
      if (size > maxBytes) break;
    }
    await reader.cancel().catch(() => {});
    return Buffer.concat(chunks, Math.min(size, maxBytes));
  } finally {
    clearTimeout(timer);
  }
}

function isAuthError(error) {
  return error instanceof Error && /\(令牌可能失效\)/.test(error.message);
}

function normalizeLink(link) {
  const m = link.match(/\/(?:video|item)\/(\d+)\/?/);
  return m ? `https://m.toutiao.com/i${m[1]}/` : link;
}

function extractLinks(text) {
  const out = [];
  const seen = new Set();
  for (const u of text.matchAll(/https?:\/\/[^\s"'<>（）()]+/g)) {
    let x = u[0].replace(/[,;，。；：:!?！？]+$/, "");
    let host;
    try {
      host = new URL(x).hostname;
    } catch {
      continue;
    }
    if (host !== "toutiao.com" && !host.endsWith(".toutiao.com")) continue;
    const key = videoId(x) || x.replace(/\/+$/, "");
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(x);
  }
  return out;
}

function findPlayToken(html) {
  const candidates = new Set();
  const pattern = new RegExp(`[A-Za-z0-9+/=%]{${MIN_TOKEN_CANDIDATE},}`, "g");
  for (const m of html.matchAll(pattern)) {
    candidates.add(m[0]);
    try {
      candidates.add(decodeURIComponent(m[0]));
    } catch {}
  }
  for (const c of candidates) {
    const s = c + "=".repeat((4 - (c.length % 4)) % 4);
    const raw = Buffer.from(s, "base64");
    if (!raw.includes(Buffer.from(TOKEN_MARKER)) && !raw.includes(Buffer.from(TOKEN_FALLBACK_MARKER)))
      continue;
    let obj;
    try {
      obj = JSON.parse(raw.toString("utf8"));
    } catch {
      continue;
    }
    const pairs = Array.isArray(obj)
      ? obj.map((value) => [null, value])
      : obj && typeof obj === "object"
        ? Object.entries(obj)
        : [];
    for (const [k, v] of pairs) {
      if (String(k).includes(TOKEN_MARKER) && typeof v === "string" && v.includes("="))
        return v.replaceAll("\n", "&").replace(/&+$/, "");
    }
    for (const [k, v] of pairs) {
      if (typeof v === "string" && v.includes(TOKEN_MARKER) && v.includes("="))
        return v.replaceAll("\n", "&").replace(/&+$/, "");
    }
    for (const [k, v] of pairs) {
      if (String(k).includes(TOKEN_MARKER) || String(v ?? "").includes(TOKEN_MARKER)) continue;
      const serialized = JSON.stringify(obj);
      const idx = serialized.indexOf("Action=GetPlayInfo");
      if (idx !== -1) {
        const end = serialized.indexOf('"', idx);
        return serialized.slice(idx, end === -1 ? undefined : end).replace(/\\n/g, "&");
      }
    }
  }
  return null;
}

async function findHost(html) {
  const srcs = [...html.matchAll(/<script\b[^>]*\bsrc\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))/gi)]
    .map((m) => {
      const raw = m[1] ?? m[2] ?? m[3];
      try {
        return new URL(raw.replaceAll("&amp;", "&"), "https://m.toutiao.com/").toString();
      } catch {
        return null;
      }
    })
    .filter(Boolean)
    .slice(0, 12);
  const pref = srcs.filter((s) => /player|encrypt|short_video|xg|vod|video/i.test(s));
  const rest = srcs.filter((s) => !pref.includes(s));
  for (const src of [...pref, ...rest].slice(0, 8)) {
    let body;
    try {
      body = (await get(src, UA_DESKTOP, 15, 5e6)).toString("utf8");
    } catch {
      continue;
    }
    for (const m of body.matchAll(new RegExp(`${TOKEN_MARKER}|${TOKEN_FALLBACK_MARKER}`, "g"))) {
      const seg = body.slice(Math.max(0, m.index - 400), m.index + 400);
      const urls = [...seg.matchAll(/["'](https?:\/\/[^"'\s]+)["']/g)].map((x) => x[1]);
      if (urls.length) {
        const u = urls.at(-1);
        return u.endsWith("?") ? u : u.endsWith("/") ? u + "?" : u + "/?";
      }
    }
  }
  warn(`未在 JS 中定位到接口 host，使用已知兜底 ${LAST_KNOWN_HOST}`);
  return LAST_KNOWN_HOST;
}

function pickQuality(list, want) {
  const num = (entry) => {
    const m = String(entry.Definition ?? "").match(/\d+/);
    return m ? +m[0] : 0;
  };
  if (want === "auto") return list.reduce((a, b) => (num(a) >= num(b) ? a : b));
  const hit = list.find((entry) => num(entry) === +want);
  if (hit) return hit;
  const best = list.reduce((a, b) => (num(a) >= num(b) ? a : b));
  warn(`没有 ${want}p 档，改用 ${best.Definition}`);
  return best;
}

function uniquePath(out) {
  if (!fs.existsSync(out)) return out;
  const dot = out.lastIndexOf(".");
  const base = dot > 0 ? out.slice(0, dot) : out;
  const ext = dot > 0 ? out.slice(dot) : "";
  let i = 2;
  while (fs.existsSync(`${base}_${i}${ext}`)) i++;
  return `${base}_${i}${ext}`;
}

async function fetchPlayInfo(link, want) {
  const page = normalizeLink(link);
  let html = (await get(page, UA_MOBILE, 60, 2e6)).toString("utf8");
  let host = await findHost(html);
  for (let attempt = 1; attempt <= 2; attempt++) {
    const query = findPlayToken(html);
    if (!query) throw new Error("页面里找不到播放令牌（头条可能改版）");
    let j;
    try {
      j = JSON.parse((await get(host + query, UA_DESKTOP)).toString("utf8"));
    } catch (e) {
      if (attempt === 1 && isAuthError(e)) {
        html = (await get(page, UA_MOBILE, 60, 2e6)).toString("utf8");
        host = await findHost(html);
        continue;
      }
      throw e;
    }
    const result = j && typeof j === "object" ? j.Result : null;
    const data = result && typeof result === "object" ? result.Data : null;
    const list = data && typeof data === "object" ? data.PlayInfoList : null;
    if (!Array.isArray(list) || !list.length)
      throw new Error("播放接口没有返回 PlayInfoList（下架/区域限制/付费？）");
    return [pickQuality(list, want), html];
  }
  throw new Error("播放接口重试后仍失败");
}

function decodeHtmlEntities(text) {
  return text
    .replaceAll("&amp;", "&")
    .replaceAll("&quot;", '"')
    .replaceAll("&#39;", "'")
    .replaceAll("&apos;", "'")
    .replaceAll("&lt;", "<")
    .replaceAll("&gt;", ">");
}

function getTitle(html) {
  for (const tag of html.match(/<meta\b[^>]*>/gi) || []) {
    if (!/\bproperty\s*=\s*["']og:title["']/i.test(tag)) continue;
    const m = tag.match(/\bcontent\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/i);
    if (m) return decodeHtmlEntities(m[1] ?? m[2] ?? m[3]).trim();
  }
  return "video";
}

function sanitize(title) {
  return (
    title
      .replace(/[\\/:*?"<>|\r\n]+/g, "_")
      .replace(/\s+/g, " ")
      .trim()
      .replace(/\s*_\s*/g, "_")
      || "video"
  );
}

function truncateUtf8(text, maxBytes) {
  let output = "";
  for (const character of String(text || "")) {
    if (Buffer.byteLength(output + character, "utf8") > maxBytes) break;
    output += character;
  }
  return output.replace(/[ ._]+$/g, "");
}

function safeFilename(...parts) {
  let cleaned = parts.map(sanitize).filter(Boolean);
  if (!cleaned.length) cleaned = ["video"];
  let tail = cleaned.length > 1 ? `_${cleaned[cleaned.length - 1]}` : "";
  if (Buffer.byteLength(tail, "utf8") >= MAX_FILENAME_BYTES) tail = "";
  const prefixParts = tail ? cleaned.slice(0, -1) : cleaned;
  const prefix = prefixParts.join("_");
  const budget = MAX_FILENAME_BYTES - Buffer.byteLength(tail, "utf8");
  let stem = `${truncateUtf8(prefix, budget)}${tail}`.replace(/^[ ._]+|[ ._]+$/g, "") || "video";
  if (WINDOWS_RESERVED_NAMES.has(stem.split(".")[0].toUpperCase())) stem = `_${stem}`;
  return stem;
}

function waitForDrain(writer) {
  return new Promise((resolve, reject) => {
    const onDrain = () => {
      writer.off("error", onError);
      resolve();
    };
    const onError = (error) => {
      writer.off("drain", onDrain);
      reject(error);
    };
    writer.once("drain", onDrain);
    writer.once("error", onError);
  });
}

function finishWriter(writer) {
  return new Promise((resolve, reject) => {
    const onFinish = () => {
      writer.off("error", onError);
      resolve();
    };
    const onError = (error) => {
      writer.off("finish", onFinish);
      reject(error);
    };
    writer.once("finish", onFinish);
    writer.once("error", onError);
    writer.end();
  });
}

async function streamResponseToFile(response, tmp) {
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  if (!response.body) throw new Error("响应无内容");
  const rawLength = response.headers.get("content-length");
  const expected = rawLength === null ? null : Number(rawLength);
  const reader = response.body.getReader();
  const writer = fs.createWriteStream(tmp);
  let size = 0;
  let headerLength = 0;
  const header = Buffer.alloc(12);
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > MAX_DOWNLOAD_BYTES) {
        await reader.cancel().catch(() => {});
        throw new Error("下载超过 2GB 上限，已中止");
      }
      if (headerLength < header.length) {
        const take = Math.min(header.length - headerLength, value.length);
        header.set(value.subarray(0, take), headerLength);
        headerLength += take;
      }
      if (!writer.write(value)) await waitForDrain(writer);
    }
    await finishWriter(writer);
  } catch (error) {
    await reader.cancel().catch(() => {});
    writer.destroy();
    throw error;
  }
  if (!header.subarray(0, headerLength).includes(Buffer.from("ftyp")))
    throw new Error("文件头不是 MP4");
  if (expected !== null && Number.isFinite(expected) && expected >= 0 && size !== expected)
    throw new Error(`下载不完整：期望 ${expected} 字节，实际 ${size} 字节`);
  return size;
}

async function download(entry, dest, title, asDir) {
  let out = dest;
  if (asDir) out = path.join(dest, safeFilename(title) + ".mp4");
  out = uniquePath(out);
  fs.mkdirSync(path.dirname(out), { recursive: true });
  let lastErr = null;
  for (const key of ["MainPlayUrl", "BackupPlayUrl"]) {
    const url = entry[key];
    if (!url) continue;
    const tmp = out + ".part";
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 300 * 1000);
    try {
      const response = await fetch(url, {
        headers: { "User-Agent": UA_MOBILE },
        signal: controller.signal
      });
      await streamResponseToFile(response, tmp);
      fs.renameSync(tmp, out);
      return out;
    } catch (e) {
      lastErr = e;
      try {
        fs.unlinkSync(tmp);
      } catch {}
    } finally {
      clearTimeout(timer);
    }
  }
  throw new Error(`下载失败（主链与备链均失败）：${lastErr}`);
}

async function runOne(link, q, out, asDir) {
  const r = { link, ok: false };
  try {
    const [entry, html] = await fetchPlayInfo(link, q);
    const size = entry.Size;
    const dur = entry.Duration;
    const enc = entry.EncryptionMethod || "";
    let info = `  ${entry.Definition ?? "?"}`;
    if (size) info += ` ${(size / 1048576).toFixed(1)}MB`;
    if (dur) info += ` ${Math.round(dur)}s`;
    console.error(info);
    r.path = await download(entry, out, getTitle(html), asDir);
    r.quality = entry.Definition;
    r.size = fs.statSync(r.path).size;
    r.duration = dur;
    r.encrypted = Boolean(enc);
    if (enc) {
      warn("该视频启用了加密播放，普通播放器可能无法打开");
      try {
        fs.unlinkSync(r.path);
      } catch {}
      delete r.path;
      delete r.quality;
      delete r.size;
      delete r.duration;
      r.error = "该视频启用了加密播放，无法直接保存";
      console.error(`error: ${link}: ${r.error}`);
      return r;
    }
    r.ok = true;
  } catch (e) {
    r.error = String(e?.message || e);
    console.error(`error: ${link}: ${r.error}`);
  }
  return r;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
const a = parseArgs(process.argv.slice(2));
let links = [...a.links];
if (a.text) {
  let src = a.text;
  if (a.text.startsWith("@")) {
    try {
      src = fs.readFileSync(a.text.slice(1), "utf8");
    } catch (e) {
      die(`读取原文文件失败: ${e.message}`);
    }
  }
  links.push(...extractLinks(src));
}
if (!links.length) die("没有链接（传位置参数，或用 --text 传含链接的原文）");

const out = a.o ?? defaultOutputDir();
if (!a.o && links.length > 1) warn(`未指定 -o，批量下载使用默认目录: ${out}`);
const asDir =
  links.length > 1 ||
  (fs.existsSync(out) && fs.statSync(out).isDirectory()) ||
  /[/\\]$/.test(out);
if (links.length > 1 && !asDir) die("批量下载时 -o 必须是目录");

const results = [];
for (const l of links) results.push(await runOne(l, a.q, out, asDir));
if (a.json) {
  console.log(JSON.stringify(results));
  for (const r of results)
    console.error(r.ok ? `OK   ${r.link} -> ${r.path}` : `FAIL ${r.link} (${r.error ?? "?"})`);
} else {
  for (const r of results)
    console.log(r.ok ? `OK   ${r.link} -> ${r.path}` : `FAIL ${r.link} (${r.error ?? "?"})`);
}
process.exitCode = results.every((r) => r.ok) ? 0 : 1;

}

export {
  defaultOutputDir,
  download,
  extractLinks,
  findPlayToken,
  isTermux,
  pickQuality,
  safeFilename,
  sanitize
};
