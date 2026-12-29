#!/usr/bin/env node
// 小红书（RedNote）视频下载（Node 18+，仅内置模块）。
// 行为需与 scripts/download.py 保持一致，改动时同步。
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const UA_MOBILE = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36";
const REFERER = "https://www.xiaohongshu.com/";
const MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3;
const MAX_FILENAME_BYTES = 180;
const WINDOWS_RESERVED_NAMES = new Set([
  "CON", "PRN", "AUX", "NUL",
  ...Array.from({ length: 9 }, (_, index) => `COM${index + 1}`),
  ...Array.from({ length: 9 }, (_, index) => `LPT${index + 1}`)
]);
const ITEM_ID_PATTERN = /(?:\/discovery\/item\/|\/explore\/)([0-9a-f]{16,32})/i;
const XHS_URL_PATTERN = /(?:https?:\/\/)?(?:www\.)?(?:xiaohongshu\.com|rednote\.com)\/(?:discovery\/item\/|explore\/)[0-9a-f]{16,32}/i;
const XHS_SHORT_PATTERN = /(?:https?:\/\/)?xhslink\.com\/[A-Za-z0-9/_-]+/gi;
const STATE_MARKER = "window.__INITIAL_STATE__=";
const DEFAULT_HOST_DIRECTIVES = [
  "AGENTS.md", "CLAUDE.md", "CODEX.md", ".codex/AGENTS.md", ".agents/AGENTS.md"
];
const HOST_DIRECTIVE_PATTERN =
  /(?:^|\n)\s*(?:[-*]\s*)?(?:默认)?(?:产出|输出|下载|保存)(?:目录|路径|位置)[^\n]{0,40}?`([^`\n]+)`/;
const USAGE =
  "用法: node download.mjs [--help] <链接> [...] [-o <文件|目录>] [--text 原文|@文件] [--json]";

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
  return String(text || "").replace(/\\:/g, ":").replace(/\\\//g, "/").replace(/\\\./g, ".");
}

async function get(url, timeout = 60, maxBytes = null, redirect = "follow", referer = null) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout * 1000);
  try {
    const headers = { "User-Agent": UA_MOBILE };
    if (referer) headers.Referer = referer;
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
  const args = { links: [], o: null, text: null, json: false };
  for (let index = 0; index < argv.length; index++) {
    const value = argv[index];
    if (value === "--help" || value === "-h") {
      console.log(USAGE);
      process.exit(0);
    }
    if (["-o", "--text"].includes(value)) {
      if (index + 1 >= argv.length) die(`${value} 缺少参数\n${USAGE}`);
      const next = argv[++index];
      if (value === "-o") args.o = next;
      else args.text = next;
    } else if (value === "--json") args.json = true;
    else if (value.startsWith("-")) die(`未知参数 ${value}\n${USAGE}`);
    else args.links.push(value);
  }
  return args;
}

function extractLinks(text) {
  const out = [];
  const seen = new Set();
  for (const match of cleanText(text).matchAll(/https?:\/\/[^\s"'<>（）()]+/g)) {
    const candidate = match[0].replace(/[,;，。；：:!?！？]+$/, "");
    const item = ITEM_ID_PATTERN.exec(candidate);
    const short = XHS_SHORT_PATTERN.exec(candidate);
    XHS_SHORT_PATTERN.lastIndex = 0;
    const key = item ? item[1] : short ? short[0].replace(/\/+$/, "") : null;
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push(candidate);
  }
  return out;
}

async function resolveLink(link) {
  const stripped = cleanText(link).trim().replace(/[,;，。；：:!?！？]+$/, "");
  if (XHS_URL_PATTERN.test(stripped) && ITEM_ID_PATTERN.test(stripped)) return stripped;
  const short = XHS_SHORT_PATTERN.exec(stripped);
  XHS_SHORT_PATTERN.lastIndex = 0;
  if (short) {
    const url = short[0].startsWith("http") ? short[0] : "https://" + short[0];
    const response = await get(url, 30, 0, "manual");
    const location = cleanText(response.headers.get("location") || "");
    if (XHS_URL_PATTERN.test(location) && ITEM_ID_PATTERN.test(location)) return location;
    throw new Error("短链重定向未指向小红书笔记页");
  }
  throw new Error("不是有效的小红书视频链接（需包含 xiaohongshu.com/rednote.com 笔记或 xhslink.com 短链）");
}

function parseInitialState(html) {
  const start = html.indexOf(STATE_MARKER);
  if (start < 0) throw new Error("分享页缺少 __INITIAL_STATE__（可能需要 xsec_token 或触发登录/风控）");
  const brace = html.indexOf("{", start + STATE_MARKER.length);
  if (brace < 0) throw new Error("__INITIAL_STATE__ 结构异常");
  const end = html.indexOf("</script>", brace);
  const chunk = html.slice(brace, end > 0 ? end : undefined).trim().replace(/;$/, "").replace(/:undefined(?=[,}])/g, ":null");
  try {
    return JSON.parse(chunk);
  } catch {
    throw new Error("__INITIAL_STATE__ 不是合法 JSON（页面结构可能已变更）");
  }
}

function normalizeUrl(url) {
  if (typeof url !== "string" || !/^(https?:\/\/|\/\/)/.test(url)) return null;
  return url.startsWith("//") ? "https:" + url : url;
}

function parseMediaV2(video) {
  const variants = [];
  let mediaV2 = video?.mediaV2;
  if (typeof mediaV2 === "string") {
    try {
      mediaV2 = JSON.parse(mediaV2);
    } catch {
      mediaV2 = null;
    }
  }
  const sources = [];
  if (mediaV2 && typeof mediaV2 === "object") {
    for (const codec of ["h264", "h265", "av1"]) {
      for (const item of mediaV2?.stream?.[codec] || []) {
        sources.push({ codec, item, url: normalizeUrl(item.master_url || item.masterUrl), backups: item.backup_urls || item.backupUrls || [] });
      }
    }
  }
  if (!sources.length) {
    for (const codec of ["h264", "h265", "av1"]) {
      for (const item of video?.media?.stream?.[codec] || []) {
        sources.push({ codec, item, url: normalizeUrl(item.masterUrl || item.master_url), backups: item.backupUrls || item.backup_urls || [] });
      }
    }
  }
  const seen = new Set();
  for (const source of sources) {
    if (!source.url || seen.has(source.url)) continue;
    seen.add(source.url);
    variants.push({
      url: source.url,
      size: Number(source.item.size || 0),
      width: Number(source.item.width || 0),
      height: Number(source.item.height || 0),
      duration: Number(source.item.duration || 0),
      codec: source.codec,
      label: `${source.codec.toUpperCase()} ${source.item.width || "?"}x${source.item.height || "?"}`,
      backups: source.backups.map(normalizeUrl).filter(Boolean)
    });
  }
  return variants;
}

async function fetchNote(url) {
  const response = await get(url, 30, 4e6, "follow", REFERER);
  const state = parseInitialState(response.body.toString("utf8"));
  const noteData = state?.noteData?.data?.noteData || {};
  if (noteData.type !== "video")
    throw new Error(`该笔记不是视频内容（type=${noteData.type || "unknown"}）`);
  const video = noteData.video || {};
  const variants = parseMediaV2(video);
  if (!variants.length) throw new Error("视频笔记未返回可下载的 MP4 流（可能需要登录或权限受限）");
  return {
    variants,
    title: noteData.title || noteData.desc || "video",
    author: noteData.user?.nickName || "rednote",
    id: noteData.noteId || ITEM_ID_PATTERN.exec(url)?.[1] || "video",
    duration: video?.capa?.duration || variants[0].duration / 1000
  };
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
      headers: { "User-Agent": UA_MOBILE, Referer: REFERER },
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

async function download(variants, dest, title, asDir) {
  let out = asDir ? path.join(dest, safeFilename(title) + ".mp4") : dest;
  out = uniquePath(out);
  fs.mkdirSync(path.dirname(out) || ".", { recursive: true });
  const ranked = [...variants].sort((left, right) => right.width * right.height - left.width * left.height);
  let lastErr = null;
  for (const variant of ranked) {
    const tmp = out + ".part";
    for (const url of [...new Set([variant.url, ...(variant.backups || [])])]) {
      try {
        await fetchStream(url, tmp);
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
  }
  throw new Error(`所有清晰度均下载失败：${lastErr}`);
}

async function processOne(link, out, asDir) {
  const result = { link, ok: false };
  try {
    const url = await resolveLink(link);
    const meta = await fetchNote(url);
    const chosen = [...meta.variants].sort((left, right) => right.width * right.height - left.width * left.height)[0];
    let info = `  ${chosen.label}`;
    if (chosen.size) info += ` ${(chosen.size / 1048576).toFixed(1)}MB`;
    if (meta.duration) info += ` ${meta.duration}s`;
    console.error(info);
    const title = safeFilename(meta.author, meta.title, meta.id);
    const [filePath, used] = await download(meta.variants, out, title, asDir);
    result.path = filePath;
    result.quality = used.label;
    result.size = fs.statSync(filePath).size;
    result.duration = meta.duration ?? null;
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
  for (const link of links) results.push(await processOne(link, out, asDir));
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
  defaultOutputDir,
  download,
  extractLinks,
  isTermux,
  parseInitialState,
  parseMediaV2,
  safeFilename,
  sanitize
};
