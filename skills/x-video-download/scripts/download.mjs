#!/usr/bin/env node
// X（原 Twitter）视频下载（Node 18+，仅内置模块）。
// 行为需与 scripts/download.py 保持一致，改动时同步。
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36";
const MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3;
const MAX_FILENAME_BYTES = 180;
const WINDOWS_RESERVED_NAMES = new Set([
  "CON", "PRN", "AUX", "NUL",
  ...Array.from({ length: 9 }, (_, index) => `COM${index + 1}`),
  ...Array.from({ length: 9 }, (_, index) => `LPT${index + 1}`)
]);
const API_TEMPLATES = [
  "https://api.fxtwitter.com/{user}/status/{status_id}",
  "https://api.vxtwitter.com/{user}/status/{status_id}"
];
const DEFAULT_HOST_DIRECTIVES = [
  "AGENTS.md", "CLAUDE.md", "CODEX.md", ".codex/AGENTS.md", ".agents/AGENTS.md"
];
const HOST_DIRECTIVE_PATTERN =
  /(?:^|\n)\s*(?:[-*]\s*)?(?:默认)?(?:产出|输出|下载|保存)(?:目录|路径|位置)[^\n]{0,40}?`([^`\n]+)`/;
const STATUS_PATTERN =
  /(?:https?:\/\/)?(?:www\.|m\.|mobile\.)?(?:x|twitter)\.com\/([A-Za-z0-9_]{1,20})\/status\/(\d+)/i;
const USAGE =
  "用法: node download.mjs [--help] <链接> [...] [-q auto|480|720|1080] " +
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
  if (!["auto", "480", "720", "1080"].includes(args.q)) die(`-q 必须是 auto|480|720|1080\n${USAGE}`);
  return args;
}

async function get(url, timeout = 60, maxBytes = null) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout * 1000);
  try {
    const response = await fetch(url, { headers: { "User-Agent": UA }, signal: controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status} (${url})`);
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

function extractLinks(text) {
  const out = [];
  const seen = new Set();
  for (const match of text.matchAll(/https?:\/\/[^\s"'<>（）()]+/g)) {
    const candidate = match[0].replace(/[,;，。；：:!?！？]+$/, "");
    const parsed = STATUS_PATTERN.exec(candidate);
    if (!parsed || seen.has(parsed[2])) continue;
    seen.add(parsed[2]);
    out.push(candidate);
  }
  return out;
}

function parseStatus(link) {
  const full = STATUS_PATTERN.exec(link);
  if (full) return [full[1], full[2]];
  const trimmed = link.trim();
  const shorthand = trimmed.match(/^([A-Za-z0-9_]{1,20})\/status\/(\d+)$/);
  if (shorthand) return [shorthand[1], shorthand[2]];
  const bareId = trimmed.match(/^(\d+)$/);
  if (bareId) return ["i", bareId[1]];
  return null;
}

function isMp4Url(url, container = null, contentType = null) {
  if (typeof url !== "string" || !url.startsWith("https://")) return false;
  if (container && container.toLowerCase() !== "mp4") return false;
  if (contentType && !contentType.toLowerCase().includes("mp4")) return false;
  try {
    const parsed = new URL(url);
    return parsed.hostname === "video.twimg.com" && parsed.pathname.toLowerCase().endsWith(".mp4");
  } catch {
    return false;
  }
}

function extractVariants(data, apiName) {
  const variants = [];
  if (apiName === "fxtwitter") {
    if (data.code !== undefined && data.code !== 200) return [variants, ""];
    const tweet = data.tweet && typeof data.tweet === "object" ? data.tweet : {};
    const author = tweet.author && typeof tweet.author === "object" ? tweet.author : {};
    const media = tweet.media && typeof tweet.media === "object" ? tweet.media : {};
    const videos = Array.isArray(media.videos)
      ? media.videos
      : Array.isArray(media.all) ? media.all : [];
    for (const video of videos) {
      if (!video || typeof video !== "object") continue;
      const entries = video.formats || video.variants || [video];
      for (const item of entries) {
        if (!item || typeof item !== "object") continue;
        if (!isMp4Url(item.url, item.container, item.content_type)) continue;
        const match = String(item.url || "").match(/\/(\d{2,5})x(\d{2,5})\//);
        variants.push({
          url: item.url,
          width: (match ? Number(match[1]) : 0) || video.width || 0,
          height: (match ? Number(match[2]) : 0) || video.height || 0,
          bitrate: item.bitrate || 0
        });
      }
    }
    return [variants, String(author.screen_name || "")];
  }
  for (const item of data.media_extended || []) {
    if (!item || item.type !== "video" || !isMp4Url(item.url)) continue;
    variants.push({
      url: item.url,
      width: (item.size && item.size.width) || 0,
      height: (item.size && item.size.height) || 0,
      bitrate: 0
    });
  }
  return [variants, String(data.user_screen_name || "")];
}

function shortSide(variant) {
  const width = Number(variant.width || 0);
  const height = Number(variant.height || 0);
  return width && height ? Math.min(width, height) : 0;
}

function filledVariants(variants) {
  return variants.map((variant) => {
    const item = { ...variant };
    if (!item.width || !item.height) {
      const match = String(item.url || "").match(/\/(\d{2,5})x(\d{2,5})\//);
      if (match) {
        item.width = item.width || Number(match[1]);
        item.height = item.height || Number(match[2]);
      }
    }
    return item;
  });
}

function qualityLabel(variant) {
  const side = shortSide(variant);
  if (side >= 1000) return "1080p";
  if (side >= 650) return "720p";
  if (side >= 400) return "480p";
  return side ? "360p" : "?";
}

function sortVariants(variants) {
  return [...variants].sort((left, right) =>
    (shortSide(right) - shortSide(left)) || (Number(right.bitrate || 0) - Number(left.bitrate || 0))
  );
}

function pickVariant(variants, want) {
  const ordered = sortVariants(variants);
  if (want === "auto") return ordered[0];
  const target = Number(want);
  const exact = ordered.filter((entry) => shortSide(entry) === target);
  if (exact.length) return exact[0];
  const best = ordered.reduce((current, entry) =>
    Math.abs(shortSide(entry) - target) < Math.abs(shortSide(current) - target) ? entry : current
  );
  warn(`没有 ${target}p 档，改用 ${qualityLabel(best)}`);
  return best;
}

async function fetchMetadata(user, statusId) {
  const errors = [];
  for (const template of API_TEMPLATES) {
    const apiName = template.includes("fxtwitter") ? "fxtwitter" : "vxtwitter";
    const url = template.replace("{user}", user).replace("{status_id}", statusId);
    let data;
    try {
      data = JSON.parse((await get(url, 30, 2e6)).toString("utf8"));
    } catch (error) {
      errors.push(`${apiName}: ${error.message}`);
      continue;
    }
    if (!data || typeof data !== "object") {
      errors.push(`${apiName}: 响应不是 JSON 对象`);
      continue;
    }
    const [variants, author] = extractVariants(data, apiName);
    if (variants.length) return [filledVariants(variants), author, data.tweet || data];
    errors.push(`${apiName}: 无可用 MP4 档`);
  }
  throw new Error("获取视频元数据失败：" + errors.join("; "));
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

async function download(variants, dest, title, asDir, preferred = null) {
  let out = dest;
  if (asDir) out = path.join(dest, safeFilename(title) + ".mp4");
  out = uniquePath(out);
  fs.mkdirSync(path.dirname(out), { recursive: true });
  const ordered = preferred
    ? [preferred, ...sortVariants(variants).filter((entry) => entry !== preferred)]
    : sortVariants(variants);
  let lastErr = null;
  for (const variant of ordered) {
    const tmp = out + ".part";
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 300 * 1000);
    try {
      const response = await fetch(variant.url, {
        headers: { "User-Agent": UA },
        signal: controller.signal
      });
      await streamResponseToFile(response, tmp);
      fs.renameSync(tmp, out);
      return [out, variant];
    } catch (error) {
      lastErr = error;
      try {
        fs.unlinkSync(tmp);
      } catch {}
    } finally {
      clearTimeout(timer);
    }
  }
  throw new Error(`所有 MP4 档均下载失败：${lastErr}`);
}

async function processOne(link, want, out, asDir) {
  const result = { link, ok: false };
  try {
    const parsed = parseStatus(link);
    if (!parsed) throw new Error("不是有效的 X 视频链接（需包含 /<user>/status/<id>）");
    const [user, statusId] = parsed;
    const [variants, author, tweet] = await fetchMetadata(user, statusId);
    const chosen = pickVariant(variants, want);
    let duration = tweet?.media?.videos?.[0]?.duration;
    if (duration === undefined) {
      for (const item of tweet?.media?.all || []) {
        if (item?.duration) {
          duration = item.duration;
          break;
        }
      }
    }
    let info = `  ${qualityLabel(chosen)}`;
    if (duration) info += ` ${Math.round(Number(duration))}s`;
    console.error(info);
    const title = safeFilename(author || "x", statusId);
    const [filePath, used] = await download(variants, out, title, asDir, chosen);
    result.path = filePath;
    result.quality = qualityLabel(used);
    result.size = fs.statSync(filePath).size;
    result.duration = duration ?? null;
    result.ok = true;
  } catch (error) {
    result.error = String(error?.message || error);
    console.error(`error: ${link}: ${result.error}`);
  }
  return result;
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

  const out = args.o ?? defaultOutputDir();
  if (!args.o && links.length > 1) warn(`未指定 -o，批量下载使用默认目录: ${out}`);
  const asDir =
    links.length > 1 ||
    (fs.existsSync(out) && fs.statSync(out).isDirectory()) ||
    /[/\\]$/.test(out);
  if (links.length > 1 && !asDir) die("批量下载时 -o 必须是目录");

  const results = [];
  for (const link of links) results.push(await processOne(link, args.q, out, asDir));
  if (args.json) {
    console.log(JSON.stringify(results));
    for (const item of results)
      console.error(item.ok ? `OK   ${item.link} -> ${item.path}` : `FAIL ${item.link} (${item.error ?? "?"})`);
  } else {
    for (const item of results)
      console.log(item.ok ? `OK   ${item.link} -> ${item.path}` : `FAIL ${item.link} (${item.error ?? "?"})`);
  }
  process.exitCode = results.every((item) => item.ok) ? 0 : 1;
}

export {
  defaultOutputDir,
  download,
  extractLinks,
  extractVariants,
  isTermux,
  parseStatus,
  pickVariant,
  safeFilename,
  sanitize
};
