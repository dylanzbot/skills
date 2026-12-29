#!/usr/bin/env node
// 微博视频下载（Node 18+，仅内置模块）。
// 行为需与 scripts/download.py 保持一致，改动时同步。
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const UA_MOBILE = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36";
const M_WEIBO_REFERER = "https://m.weibo.cn/";
const VIDEO_REFERER = "https://h5.video.weibo.com/";
const MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3;
const MAX_FILENAME_BYTES = 180;
const WINDOWS_RESERVED_NAMES = new Set([
  "CON", "PRN", "AUX", "NUL",
  ...Array.from({ length: 9 }, (_, index) => `COM${index + 1}`),
  ...Array.from({ length: 9 }, (_, index) => `LPT${index + 1}`)
]);
const QUALITY_MAP = { "1080": "1080P", "720": "720P", "540": "480P" };
const FID_PATTERN = /(?:1034|1024)[:：](\d{10,22})/;
const STATUS_URL_PATTERN = /(?:https?:\/\/)?(?:www\.|m\.)?weibo\.com\/(?:u\/)?\d+\/([A-Za-z0-9]{6,12}|\d{10,22})(?=$|[/?#&])/i;
const MAPP_URL_PATTERN = /(?:https?:\/\/)?(?:mapp\.api\.weibo\.cn\/fx\/|m\.weibo\.cn\/(?:u\/)?(?:\d+\/)?(?:status\/)?)([A-Za-z0-9]+)(?=$|[/?#&])/i;
const RESERVED_MAPP_PATHS = new Set(["status", "statuses", "detail", "u", "video", "tv", "profile", "search", "fx", "html"]);
const SHORT_PATTERN = /(?:https?:\/\/)?t\.cn\/[A-Za-z0-9]+/gi;
const DEFAULT_HOST_DIRECTIVES = [
  "AGENTS.md", "CLAUDE.md", "CODEX.md", ".codex/AGENTS.md", ".agents/AGENTS.md"
];
const HOST_DIRECTIVE_PATTERN =
  /(?:^|\n)\s*(?:[-*]\s*)?(?:默认)?(?:产出|输出|下载|保存)(?:目录|路径|位置)[^\n]{0,40}?`([^`\n]+)`/;
const USAGE =
  "用法: node download.mjs [--help] <链接> [...] [-q auto|1080|720|540] " +
  "[-o <文件|目录>] [--text 原文|@文件] [--json]";

function warn(message) {
  console.error(`warn: ${message}`);
}

function die(message) {
  console.error(`error: ${message}`);
  process.exit(1);
}

function isTermux() {
  return Boolean(
    process.env.TERMUX_VERSION ||
    (process.env.PREFIX || "").includes("com.termux") ||
    process.env.ANDROID_ROOT === "/system"
  );
}

function cleanText(text) {
  return String(text || "").replace(/\\:/g, ":").replace(/\\\//g, "/");
}

async function get(url, timeout = 60, maxBytes = null, redirect = "follow", referer = null, xhr = false) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout * 1000);
  try {
    const headers = { "User-Agent": UA_MOBILE };
    if (referer) headers.Referer = referer;
    if (xhr) headers["X-Requested-With"] = "XMLHttpRequest";
    const response = await fetch(url, { headers, redirect, signal: controller.signal });
    if (maxBytes === 0) {
      await response.body?.cancel().catch(() => {});
      return { status: response.status, headers: response.headers, body: Buffer.alloc(0) };
    }
    if (maxBytes !== null && response.body) {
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
      return { status: response.status, headers: response.headers, body: Buffer.concat(chunks, Math.min(size, maxBytes)) };
    }
    return { status: response.status, headers: response.headers, body: Buffer.from(await response.arrayBuffer()) };
  } finally {
    clearTimeout(timer);
  }
}

async function post(url, body, timeout = 30, referer = null, extraHeaders = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout * 1000);
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: { "User-Agent": UA_MOBILE, "Content-Type": "application/x-www-form-urlencoded", ...(referer ? { Referer: referer } : {}), ...extraHeaders },
      body,
      signal: controller.signal
    });
    return Buffer.from(await response.arrayBuffer());
  } finally {
    clearTimeout(timer);
  }
}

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
        fs.accessSync(dir, fs.constants.W_OK);
        return dir;
      } catch {
        // 继续尝试下一候选
      }
    }
  }
  if (process.env.CODEX_ON_DEVICE !== "1" && process.platform !== "android" && !isTermux()) {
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

function parseArgs(argv) {
  const args = { links: [], q: "auto", o: null, text: null, json: false };
  for (let index = 0; index < argv.length; index++) {
    const value = argv[index];
    if (value === "--help" || value === "-h") {
      console.log(USAGE);
      process.exit(0);
    }
    if (["-q", "-o", "--text"].includes(value)) {
      if (index + 1 >= argv.length) die(`${value} 缺少参数\n${USAGE}`);
      const next = argv[++index];
      if (value === "-q") args.q = next;
      else if (value === "-o") args.o = next;
      else args.text = next;
    } else if (value === "--json") args.json = true;
    else if (value.startsWith("-")) die(`未知参数 ${value}\n${USAGE}`);
    else args.links.push(value);
  }
  if (args.q !== "auto" && !Object.hasOwn(QUALITY_MAP, args.q))
    die(`-q 必须是 auto|1080|720|540\n${USAGE}`);
  return args;
}

function extractLinks(text) {
  const out = [];
  const seen = new Set();
  const normalized = cleanText(text);
  for (const match of normalized.matchAll(/https?:\/\/[^\s"'<>（）()]+/g)) {
    const candidate = match[0].replace(/[,;，。；：:!?！？]+$/, "");
    if (candidate.includes("mapp.api.weibo.cn/fx/")) {
      if (!seen.has(candidate)) {
        seen.add(candidate);
        out.push(candidate);
      }
      continue;
    }
    const fid = FID_PATTERN.exec(candidate);
    const status = STATUS_URL_PATTERN.exec(candidate);
    const mapp = MAPP_URL_PATTERN.exec(candidate);
    const short = SHORT_PATTERN.exec(candidate);
    SHORT_PATTERN.lastIndex = 0;
    const key = fid ? fid[1] : status ? status[1] : mapp && !RESERVED_MAPP_PATHS.has(mapp[1].toLowerCase()) ? mapp[1] : short ? short[0].replace(/\/+$/, "") : null;
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push(candidate);
  }
  return out;
}

async function resolveLink(link) {
  const stripped = cleanText(link).trim().replace(/[,;，。；：:!?！？]+$/, "");
  const fid = FID_PATTERN.exec(stripped);
  if (fid) return ["fid", fid[1]];
  const status = STATUS_URL_PATTERN.exec(stripped);
  if (status) return [/^\d+$/.test(status[1]) ? "mid" : "bid", status[1]];
  const mapp = MAPP_URL_PATTERN.exec(stripped);
  if (mapp && !RESERVED_MAPP_PATHS.has(mapp[1].toLowerCase())) return [/^\d+$/.test(mapp[1]) ? "mid" : "bid", mapp[1]];
  if (/mapp\.api\.weibo\.cn\/fx\/|m\.weibo\.cn\/status\//.test(stripped)) return ["fx", stripped];
  const short = SHORT_PATTERN.exec(stripped);
  SHORT_PATTERN.lastIndex = 0;
  if (short) {
    const url = short[0].startsWith("http") ? short[0] : "https://" + short[0];
    const response = await get(url, 30, 0, "manual");
    const location = cleanText(response.headers.get("location") || "");
    return resolveLink(location);
  }
  if (/mapp\.api\.weibo\.cn\/fx\/|m\.weibo\.cn\/status\//.test(stripped)) return ["fx", stripped];
  if (/^\d{10,22}$/.test(stripped)) return ["mid", stripped];
  if (/^[A-Za-z][A-Za-z0-9]{5,11}$/.test(stripped)) return ["bid", stripped];
  throw new Error("不是有效的微博视频链接（需包含 weibo.com 帖子、t.cn 短链或 fid）");
}

function parseQualityLabel(label) {
  const match = /(\d{3,4})\s*[Pp]/.exec(String(label || ""));
  return match ? Number(match[1]) : 0;
}

function normalizeUrl(url) {
  if (typeof url !== "string" || !/^(https?:\/\/|\/\/)/.test(url)) return null;
  return url.startsWith("//") ? "https:" + url : url;
}

function collectVariants(info, suffix = "") {
  const variants = [];
  if (info?.urls && typeof info.urls === "object") {
    for (const [label, url] of Object.entries(info.urls)) {
      const normalized = normalizeUrl(url);
      if (normalized) variants.push({ label: String(label) + suffix, url: normalized });
    }
  }
  for (const url of info?.video?.play_addr?.url_list || []) {
    const normalized = normalizeUrl(url);
    if (normalized) variants.push({ label: "默认" + suffix, url: normalized });
  }
  const media = info?.media_info || {};
  for (const key of ["stream_url_hd", "stream_url"]) {
    const normalized = normalizeUrl(media[key]);
    if (normalized) variants.push({ label: (key === "stream_url_hd" ? "高清" : "默认") + suffix, url: normalized });
  }
  const stream = normalizeUrl(info?.stream_url);
  if (stream) variants.push({ label: "默认" + suffix, url: stream });
  const seen = new Set();
  return variants.filter((variant) => {
    if (seen.has(variant.url)) return false;
    seen.add(variant.url);
    return true;
  });
}

async function fetchByStatus(value, allowDetail = true) {
  const errors = [];
  for (const identifier of [...new Set([value, String(value).replace(/^0+/, "")])]) {
    let data;
    try {
      const url = "https://m.weibo.cn/statuses/show?" + new URLSearchParams({ id: identifier }).toString();
      const response = await get(url, 30, 4e6, "follow", M_WEIBO_REFERER, true);
      data = JSON.parse(response.body.toString("utf8"));
    } catch (error) {
      errors.push(String(error?.message || error));
    }
    let status = data?.data;
    if (!status && allowDetail) {
      try {
        const detail = await get("https://m.weibo.cn/detail/" + identifier, 30, 4e6, "follow", M_WEIBO_REFERER, true);
        const markup = detail.body.toString("utf8");
        const start = markup.indexOf("$render_data");
        if (start >= 0) {
        const rendered = JSON.parse(markup.slice(markup.indexOf("{", start), markup.indexOf("}[0]", start) + 1));
          status = (Array.isArray(rendered) ? rendered[0] : rendered)?.status;
        }
      } catch (error) {
        errors.push(String(error?.message || error));
      }
    }
    if (!status || typeof status !== "object") {
      errors.push(String(data?.msg || "返回数据为空"));
      continue;
    }
    const variants = collectVariants(status.page_info || {});
    if (!variants.length) {
      errors.push("该微博没有可下载的 MP4");
      continue;
    }
    const title = String(status.text || "").replace(/<[^>]+>/g, "").trim();
    const author = status.user?.screen_name || "weibo";
    const duration = status.page_info?.media_info?.duration;
    return { variants, title, author, duration, id: status.id || identifier };
  }
  throw new Error("获取微博帖子失败：" + errors.join("; "));
}

async function fetchByFid(fid) {
  const oid = "1034:" + fid;
  const page = "/show/" + oid;
  const url = "https://h5.video.weibo.com/api/component?" + new URLSearchParams({ page }).toString();
  const payload = "data=" + encodeURIComponent(JSON.stringify({ Component_Play_Playinfo: { oid } }));
  let data;
  try {
    data = JSON.parse(
      (await post(url, payload, 30, VIDEO_REFERER + oid, { "X-Requested-With": "XMLHttpRequest", "PAGE-REFERER": page })).toString("utf8")
    );
  } catch {
    throw new Error("星球视频接口返回非 JSON（可能被风控拦截）");
  }
  const info = data?.data?.Component_Play_Playinfo;
  if (!info || typeof info !== "object")
    throw new Error("fid 对应的视频不可见或接口改版（" + (data?.msg || "无数据") + "）");
  const variants = collectVariants(info);
  if (!variants.length) throw new Error("该视频没有可下载的 MP4");
  return {
    variants,
    title: info.title || "video",
    author: info.author || "weibo",
    duration: info.duration,
    id: info.mid || fid
  };
}

function pickVariant(variants, want) {
  const ranked = [...variants].sort((left, right) =>
    parseQualityLabel(right.label) - parseQualityLabel(left.label) || right.url.length - left.url.length
  );
  if (want === "auto") return ranked[0];
  const target = parseQualityLabel(QUALITY_MAP[want]);
  const exact = ranked.filter((variant) => parseQualityLabel(variant.label) === target);
  if (exact.length) return exact[0];
  const best = ranked.reduce((current, variant) =>
    Math.abs(parseQualityLabel(variant.label) - target) < Math.abs(parseQualityLabel(current.label) - target) ? variant : current
  );
  warn(`没有 ${QUALITY_MAP[want]} 档，改用 ${best.label}`);
  return best;
}

function uniquePath(out) {
  if (!fs.existsSync(out)) return out;
  const dot = out.lastIndexOf(".");
  const base = dot > 0 ? out.slice(0, dot) : out;
  const ext = dot > 0 ? out.slice(dot) : "";
  let index = 2;
  while (fs.existsSync(`${base}_${index}${ext}`)) index++;
  return `${base}_${index}${ext}`;
}

function sanitize(text) {
  return String(text || "")
    .replace(/[\\/:*?"<>|\r\n]+/g, "_")
    .replace(/\s+/g, "_")
    .replace(/^_+|_+$/g, "") || "video";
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

async function fetchStream(url, dest) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 300 * 1000);
  try {
    const response = await fetch(url, {
      headers: { "User-Agent": UA_MOBILE, Referer: M_WEIBO_REFERER },
      signal: controller.signal
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    if (!response.body) throw new Error("响应无内容");
    const rawLength = response.headers.get("content-length");
    const expected = rawLength === null ? null : Number(rawLength);
    let size = 0;
    const reader = response.body.getReader();
    const writer = fs.createWriteStream(dest);
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.length;
        if (size > MAX_DOWNLOAD_BYTES) throw new Error("下载超过 2GB 上限，已中止");
        if (!writer.write(value)) await new Promise((resolve) => writer.once("drain", resolve));
      }
      if (expected !== null && Number.isFinite(expected) && expected >= 0 && size !== expected)
        throw new Error(`下载不完整：期望 ${expected} 字节，实际 ${size} 字节`);
    } finally {
      writer.end();
      await new Promise((resolve, reject) => writer.once("finish", resolve).once("error", reject));
    }
  } finally {
    clearTimeout(timer);
  }
}

async function download(variants, dest, title, asDir, preferred = null) {
  const ordered = preferred ? [preferred, ...variants.filter((variant) => variant !== preferred)] : [...variants];
  let out = asDir ? path.join(dest, safeFilename(title) + ".mp4") : dest;
  out = uniquePath(out);
  fs.mkdirSync(path.dirname(out) || ".", { recursive: true });
  let lastErr = null;
  for (const variant of ordered) {
    const tmp = out + ".part";
    try {
      await fetchStream(variant.url, tmp);
      const handle = fs.openSync(tmp, "r");
      const header = Buffer.alloc(12);
      try {
        fs.readSync(handle, header, 0, 12, 0);
      } finally {
        fs.closeSync(handle);
      }
      if (!header.includes(Buffer.from("ftyp"))) throw new Error("文件头不是 MP4");
      fs.renameSync(tmp, out);
      return [out, variant];
    } catch (error) {
      lastErr = error;
      try {
        fs.unlinkSync(tmp);
      } catch {}
    }
  }
  throw new Error(`所有清晰度均下载失败：${lastErr}`);
}

async function processOne(link, want, out, asDir) {
  const result = { link, ok: false };
  try {
    const [kind, value] = await resolveLink(link);
    let meta;
    if (kind === "fid") meta = await fetchByFid(value);
    else if (kind === "fx") {
      const response = await get(value, 30, 0, "manual");
      const location = cleanText(response.headers.get("location") || "");
      const mid = /\/status\/(\d+)/.exec(location)?.[1];
      if (!mid) throw new Error("轻享版重定向未指向微博帖子");
      meta = await fetchByStatus(mid);
    } else meta = await fetchByStatus(value);
    const chosen = pickVariant(meta.variants, want);
    const duration = meta.duration;
    let info = `  ${chosen.label}`;
    if (duration) info += ` ${duration}s`;
    console.error(info);
    const title = safeFilename(meta.author, meta.title, meta.id);
    const [filePath, used] = await download(meta.variants, out, title, asDir, chosen);
    result.path = filePath;
    result.quality = used.label;
    result.size = fs.statSync(filePath).size;
    result.duration = duration ?? null;
    result.ok = true;
    return result;
  } catch (error) {
    result.error = String(error?.message || error);
    console.error(`error: ${link}: ${result.error}`);
    return result;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const args = parseArgs(process.argv.slice(2));
  let links = [...args.links];
  if (args.text) {
    let text = args.text;
    if (text.startsWith("@")) {
      try {
        text = fs.readFileSync(text.slice(1), "utf8");
      } catch (error) {
        die(`读取原文文件失败: ${error.message}`);
      }
    }
    links.push(...extractLinks(text));
  }
  if (!links.length) die("没有链接（传位置参数，或用 --text 传含链接的原文）");

  const out = args.o !== null ? args.o : defaultOutputDir();
  if (args.o === null && links.length > 1) warn(`未指定 -o，批量下载使用默认目录: ${out}`);
  const asDir = links.length > 1 || (fs.existsSync(out) && fs.statSync(out).isDirectory()) || /[\\/]$/.test(out);
  if (links.length > 1 && !asDir) die("批量下载时 -o 必须是目录");

  const results = [];
  for (const link of links) results.push(await processOne(link, args.q, out, asDir));
  if (args.json) {
    console.log(JSON.stringify(results));
    for (const item of results) {
      if (item.ok) console.error(`OK   ${item.link} -> ${item.path}`);
      else console.error(`FAIL ${item.link} (${item.error || "?"})`);
    }
  } else {
    for (const item of results) {
      if (item.ok) console.log(`OK   ${item.link} -> ${item.path}`);
      else console.log(`FAIL ${item.link} (${item.error || "?"})`);
    }
  }
  process.exit(results.every((item) => item.ok) ? 0 : 1);
}

export {
  collectVariants,
  defaultOutputDir,
  download,
  extractLinks,
  isTermux,
  pickVariant,
  safeFilename,
  sanitize
};
