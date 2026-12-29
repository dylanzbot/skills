#!/usr/bin/env node
// 抖音视频下载（Node 18+，仅内置模块）。
// 行为需与 scripts/download.py 保持一致，改动时同步。
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const UA_MOBILE = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36";
const REFERER = "https://www.iesdouyin.com/";
const MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3;
const MAX_FILENAME_BYTES = 180;
const WINDOWS_RESERVED_NAMES = new Set([
  "CON", "PRN", "AUX", "NUL",
  ...Array.from({ length: 9 }, (_, index) => `COM${index + 1}`),
  ...Array.from({ length: 9 }, (_, index) => `LPT${index + 1}`)
]);
const RATIO_MAP = { "1080": "1080p", "720": "720p", "540": "540p" };
const RATIO_ORDER = ["1080p", "720p", "540p"];
const SHORT_PATTERN = /(?:https?:\/\/)?v\.douyin\.com\/[A-Za-z0-9_-]+/gi;
const VIDEO_PATTERN = /(?:https?:\/\/)?(?:www\.|m\.)?(?:douyin\.com\/video\/|iesdouyin\.com\/share\/video\/)(\d+)/gi;
const ROUTER_PATTERN = /_ROUTER_DATA\s*=\s*(\{.*?\})\s*;?\s*<\/script>/s;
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

async function get(url, timeout = 60, maxBytes = null, redirect = "follow", referer = null, method = "GET") {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout * 1000);
  try {
    const headers = { "User-Agent": UA_MOBILE };
    if (referer) headers.Referer = referer;
    const response = await fetch(url, { headers, redirect, method, signal: controller.signal });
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
  if (args.q !== "auto" && !Object.hasOwn(RATIO_MAP, args.q))
    die(`-q 必须是 auto|1080|720|540\n${USAGE}`);
  return args;
}

function extractLinks(text) {
  const out = [];
  const seen = new Set();
  const normalized = cleanText(text);
  for (const match of normalized.matchAll(/https?:\/\/[^\s"'<>（）()]+/g)) {
    const candidate = match[0].replace(/[,;，。；：:!?！？]+$/, "");
    const full = VIDEO_PATTERN.exec(candidate);
    VIDEO_PATTERN.lastIndex = 0;
    const short = SHORT_PATTERN.exec(candidate);
    SHORT_PATTERN.lastIndex = 0;
    if (full) {
      if (seen.has(full[1])) continue;
      seen.add(full[1]);
      out.push(candidate);
    } else if (short) {
      const key = short[0].replace(/\/+$/, "");
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(candidate);
    }
  }
  for (const match of normalized.matchAll(VIDEO_PATTERN)) {
    const videoId = match[1];
    if (seen.has(videoId)) continue;
    seen.add(videoId);
    out.push(videoId);
  }
  for (const match of normalized.matchAll(SHORT_PATTERN)) {
    const key = match[0].replace(/\/+$/, "");
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(match[0]);
  }
  return out;
}

async function resolveVideoId(link) {
  const stripped = cleanText(link).trim().replace(/[,;，。；：:!?！？]+$/, "");
  const full = VIDEO_PATTERN.exec(stripped);
  VIDEO_PATTERN.lastIndex = 0;
  if (full) return full[1];
  if (/^\d{12,22}$/.test(stripped)) return stripped;
  const short = SHORT_PATTERN.exec(stripped);
  SHORT_PATTERN.lastIndex = 0;
  if (short) {
    const url = short[0].startsWith("http") ? short[0] : "https://" + short[0];
    const response = await get(url, 30, 0, "manual");
    const location = cleanText(response.headers.get("location") || "");
    const match = VIDEO_PATTERN.exec(location);
    VIDEO_PATTERN.lastIndex = 0;
    if (match) return match[1];
    throw new Error("短链重定向未指向抖音视频页");
  }
  throw new Error("不是有效的抖音视频链接（需包含 v.douyin.com 短链或视频 ID）");
}

async function fetchItem(videoId) {
  const url = `https://www.iesdouyin.com/share/video/${videoId}`;
  const response = await get(url, 30, 4e6, "follow", REFERER);
  const match = ROUTER_PATTERN.exec(response.body.toString("utf8"));
  if (!match) throw new Error("分享页未返回 _ROUTER_DATA（页面改版或被风控拦截）");
  let router;
  try {
    router = JSON.parse(match[1]);
  } catch {
    throw new Error("_ROUTER_DATA 不是合法 JSON");
  }
  const videoInfo = router?.loaderData?.["video_(id)/page"]?.videoInfoRes || {};
  const items = videoInfo.item_list || [];
  if (videoInfo.status_code != null && videoInfo.status_code !== 0)
    throw new Error(`视频不可见、已删除或需要登录（status_code=${videoInfo.status_code}）`);
  if (!items.length || typeof items[0] !== "object")
    throw new Error("视频不可见、已删除或需要登录（item_list 为空）");
  return items[0];
}

function buildVariants(item) {
  const playAddr = item?.video?.play_addr || {};
  let template = null;
  for (const url of playAddr.url_list || []) {
    if (typeof url !== "string" || !url.includes("video_id=")) continue;
    const videoId = new URL(url).searchParams.get("video_id");
    if (videoId) {
      template = `https://aweme.snssdk.com/aweme/v1/play/?video_id=${videoId}&ratio=%s&line=0`;
      break;
    }
  }
  if (!template && playAddr.uri)
    template = `https://aweme.snssdk.com/aweme/v1/play/?video_id=${playAddr.uri}&ratio=%s&line=0`;
  if (!template) throw new Error("视频元数据缺少 play_addr");
  return RATIO_ORDER.map((ratio) => ({ ratio, url: template.replace("%s", ratio) }));
}

function pickRatio(want) {
  if (want === "auto") return RATIO_ORDER[0];
  return RATIO_MAP[want];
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

async function probeSize(url) {
  try {
    const response = await get(url, 20, 0, "follow", REFERER, "HEAD");
    const length = Number(response.headers.get("content-length"));
    return Number.isFinite(length) && length > 0 ? length : null;
  } catch {
    return null;
  }
}

async function fetchStream(url, dest) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 300 * 1000);
  try {
    const response = await fetch(url, {
      headers: { "User-Agent": UA_MOBILE, Referer: REFERER },
      signal: controller.signal
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    if (!response.body) throw new Error("响应无内容");
    const rawLength = response.headers.get("content-length");
    const expected = rawLength === null ? null : Number(rawLength);
    const reader = response.body.getReader();
    const writer = fs.createWriteStream(dest);
    let size = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.length;
        if (size > MAX_DOWNLOAD_BYTES) {
          await reader.cancel().catch(() => {});
          throw new Error("下载超过 2GB 上限，已中止");
        }
        if (!writer.write(value)) await waitForDrain(writer);
      }
      await finishWriter(writer);
    } catch (error) {
      await reader.cancel().catch(() => {});
      writer.destroy();
      throw error;
    }
    if (expected !== null && Number.isFinite(expected) && expected >= 0 && size !== expected)
      throw new Error(`下载不完整：期望 ${expected} 字节，实际 ${size} 字节`);
  } finally {
    clearTimeout(timer);
  }
}

async function download(variants, dest, title, asDir, preferredRatio = null) {
  const ordered = [...variants];
  if (preferredRatio) ordered.sort((left, right) => Number(left.ratio !== preferredRatio) - Number(right.ratio !== preferredRatio));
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
      if (!header.includes(Buffer.from("ftyp")))
        throw new Error("文件头不是 MP4");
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
    const videoId = await resolveVideoId(link);
    const item = await fetchItem(videoId);
    const variants = buildVariants(item);
    const ratio = pickRatio(want);
    const durationMs = item?.video?.duration;
    const duration = durationMs ? Math.round(Number(durationMs) / 100) / 10 : null;
    const chosen = variants.find((variant) => variant.ratio === ratio);
    const size = await probeSize(chosen.url);
    let info = `  ${ratio}`;
    if (size) info += ` ${(size / 1048576).toFixed(1)}MB`;
    if (duration) info += ` ${duration}s`;
    console.error(info);
    const author = item?.author?.nickname || "douyin";
    const desc = item?.desc || "video";
    const title = safeFilename(author, desc, videoId);
    const [filePath, used] = await download(variants, out, title, asDir, ratio);
    result.path = filePath;
    result.quality = used.ratio;
    result.size = fs.statSync(filePath).size;
    result.duration = duration;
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
  buildVariants,
  defaultOutputDir,
  download,
  extractLinks,
  isTermux,
  pickRatio,
  safeFilename,
  sanitize
};
