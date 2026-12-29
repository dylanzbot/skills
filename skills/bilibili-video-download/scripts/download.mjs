#!/usr/bin/env node
// B 站视频下载（Node 18+，仅内置模块）。
// 行为需与 scripts/download.py 保持一致，改动时同步。
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const UA_DESKTOP = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36";
const UA_MOBILE = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36";
const REFERER = "https://www.bilibili.com/video/";
const MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3;
const MAX_FILENAME_BYTES = 180;
const WINDOWS_RESERVED_NAMES = new Set([
  "CON", "PRN", "AUX", "NUL",
  ...Array.from({ length: 9 }, (_, index) => `COM${index + 1}`),
  ...Array.from({ length: 9 }, (_, index) => `LPT${index + 1}`)
]);
const QUALITY_MAP = { "360": 16, "480": 32, "720": 64, "1080": 80 };
const QUALITY_NAMES = { 16: "360p", 32: "480p", 64: "720p", 80: "1080p", 120: "4K" };
const QUALITY_ORDER = [120, 80, 64, 32, 16];
const BV_PATTERN = /BV[0-9A-Za-z]{10}/g;
const URL_PATTERN = /(?:https?:\/\/)?(?:www\.|m\.)?bilibili\.com\/video\/(BV[0-9A-Za-z]{10})/gi;
const SHORT_PATTERN = /(?:https?:\/\/)?b23\.tv\/[A-Za-z0-9]+/i;
const DEFAULT_HOST_DIRECTIVES = [
  "AGENTS.md", "CLAUDE.md", "CODEX.md", ".codex/AGENTS.md", ".agents/AGENTS.md"
];
const HOST_DIRECTIVE_PATTERN =
  /(?:^|\n)\s*(?:[-*]\s*)?(?:默认)?(?:产出|输出|下载|保存)(?:目录|路径|位置)[^\n]{0,40}?`([^`\n]+)`/;
const USAGE =
  "用法: node download.mjs [--help] <链接> [...] [-q auto|360|480|720|1080] " +
  "[-p <分P>] [-o <文件|目录>] [--text 原文|@文件] [--json]";

function warn(message) {
  console.error(`warn: ${message}`);
}

let cookieHeader = "";

async function mintBuvid() {
  try {
    const response = await fetch("https://api.bilibili.com/x/frontend/finger/spi", {
      headers: { "User-Agent": UA_DESKTOP, Referer: "https://www.bilibili.com" },
      signal: AbortSignal.timeout(10 * 1000)
    });
    if (!response.ok) return false;
    const data = await response.json();
    const b3 = data?.data?.b_3;
    const b4 = data?.data?.b_4;
    if (!b3) return false;
    cookieHeader = `buvid3=${b3}` + (b4 ? `; buvid4=${b4}` : "");
    return true;
  } catch {
    return false;
  }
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
  const args = { links: [], q: "auto", p: 1, o: null, text: null, json: false };
  for (let index = 0; index < argv.length; index++) {
    const value = argv[index];
    if (value === "--help" || value === "-h") {
      console.log(USAGE);
      process.exit(0);
    }
    if (["-q", "-p", "-o", "--text"].includes(value)) {
      if (index + 1 >= argv.length) die(`${value} 缺少参数\n${USAGE}`);
      const next = argv[++index];
      if (value === "-q") args.q = next;
      else if (value === "-p") args.p = Number(next);
      else if (value === "-o") args.o = next;
      else args.text = next;
    } else if (value === "--json") args.json = true;
    else if (value.startsWith("-")) die(`未知参数 ${value}\n${USAGE}`);
    else args.links.push(value);
  }
  if (args.q !== "auto" && !Object.hasOwn(QUALITY_MAP, args.q))
    die(`-q 必须是 auto|360|480|720|1080\n${USAGE}`);
  if (!Number.isInteger(args.p) || args.p < 1) die(`-p 必须 >= 1\n${USAGE}`);
  return args;
}

async function get(url, timeout = 60, maxBytes = null, redirect = "follow", ua = UA_DESKTOP) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout * 1000);
  try {
    const headers = { "User-Agent": ua, "Referer": REFERER };
    if (cookieHeader) headers.Cookie = cookieHeader;
    const response = await fetch(url, {
      headers,
      redirect,
      signal: controller.signal
    });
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

async function apiGet(url, ua = UA_DESKTOP) {
  const response = await get(url, 30, 2e6, "follow", ua);
  if (response.status === 412 || response.status === 403)
    throw new Error("接口被风控拦截（HTTP " + response.status + "），请隔段时间重跑");
  let data;
  try {
    data = JSON.parse(response.body.toString("utf8"));
  } catch {
    throw new Error("接口返回非 JSON（可能被风控拦截）");
  }
  if (!data || typeof data !== "object") throw new Error("接口返回异常");
  if (data.code !== 0) {
    const message = data.message || "未知错误";
    if (data.code === -62002 || data.code === -40355)
      throw new Error(`视频不可见或需要大会员/付费（code=${data.code}）：${message}`);
    throw new Error(`B 站接口错误（code=${data.code}）：${message}`);
  }
  return data.data;
}

function extractLinks(text) {
  const out = [];
  const seen = new Set();
  text = cleanText(text);
  for (const match of text.matchAll(/https?:\/\/[^\s"'<>（）()\\]+/g)) {
    const candidate = match[0].replace(/[,;，。；：:!?！？]+$/, "");
    const full = URL_PATTERN.exec(candidate);
    URL_PATTERN.lastIndex = 0;
    if (full) {
      const bvid = full[1];
      if (seen.has(bvid)) continue;
      seen.add(bvid);
      out.push(candidate);
    } else {
      const short = SHORT_PATTERN.exec(candidate);
      SHORT_PATTERN.lastIndex = 0;
      if (short) out.push(short[0]);
    }
  }
  for (const match of text.matchAll(BV_PATTERN)) {
    const bvid = match[0];
    if (seen.has(bvid)) continue;
    seen.add(bvid);
    out.push(bvid);
  }
  return out;
}

async function resolveBvid(link) {
  const stripped = cleanText(link).trim().replace(/[,;，。；：:!?！？]+$/, "");
  const full = URL_PATTERN.exec(stripped);
  URL_PATTERN.lastIndex = 0;
  if (full) return [full[1], false];
  if (/^BV[0-9A-Za-z]{10}$/.test(stripped)) return [stripped, false];
  const short = SHORT_PATTERN.exec(stripped);
  SHORT_PATTERN.lastIndex = 0;
  if (short) {
    const url = short[0].startsWith("http") ? short[0] : "https://" + short[0];
    const response = await get(url, 30, 0, "manual", UA_DESKTOP);
    const location = response.headers.get("location") || "";
    const match = URL_PATTERN.exec(location);
    URL_PATTERN.lastIndex = 0;
    if (match) return [match[1], true];
    throw new Error("短链重定向未指向 B 站视频页");
  }
  throw new Error("不是有效的 B 站视频链接（需包含 BV 号或 b23.tv 短链）");
}

function pickQuality(acceptQuality, want) {
  const available = (acceptQuality || []).map(Number).filter((qn) => QUALITY_ORDER.includes(qn));
  if (!available.length) available.push(16);
  if (want === "auto") return Math.max(...available);
  const target = QUALITY_MAP[want];
  if (available.includes(target)) return target;
  const closest = available.reduce((current, qn) =>
    Math.abs(qn - target) < Math.abs(current - target) ? qn : current
  );
  warn(`没有 ${want}p 档，改用 ${qualityLabel(closest)}`);
  return closest;
}

function qualityLabel(qn) {
  return QUALITY_NAMES[Number(qn || 0)] || String(qn || "?");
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
    .replace(/\s+/g, " ")
    .trim() || "video";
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

async function fetchUrl(url, rangeHeader = null, referer = REFERER, ua = UA_DESKTOP) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 60 * 1000);
  try {
    const headers = { "User-Agent": ua, "Referer": referer };
    if (rangeHeader) headers.Range = rangeHeader;
    return await fetch(url, { headers, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function downloadSegment(segment, filePath, referer = REFERER, ua = UA_DESKTOP) {
  const expected = Number(segment.size || 0);
  const candidates = [segment.url, ...(segment.backup_url || [])].filter(Boolean);
  let lastErr = null;
  for (const url of candidates) {
    const tmp = filePath + ".part";
    try {
      const response = await fetchUrl(url, null, referer, ua);
      let size = await streamResponseToFile(response, tmp);
      if (expected && size > expected)
        throw new Error(`下载内容超过接口声明大小：${size} > ${expected}`);
      if (size > 0 && (!expected || size === expected)) return [tmp, size];
      if (expected) {
        warn(`直链在 ${size}/${expected} 字节处中断，改用 Range 分块补齐`);
        const CHUNK = 1024 * 1024;
        while (size < expected) {
          const end = Math.min(size + CHUNK - 1, expected - 1);
          let succeeded = false;
          for (const candidate of candidates) {
            try {
              const partial = await fetchUrl(candidate, `bytes=${size}-${end}`, referer, ua);
              if (partial.status !== 206) continue;
              const block = Buffer.from(await partial.arrayBuffer());
              if (block.length !== end - size + 1) continue;
              fs.appendFileSync(tmp, block);
              size += block.length;
              succeeded = true;
              break;
            } catch {
              continue;
            }
          }
          if (!succeeded) throw new Error(`Range 分块下载失败（偏移 ${size}）`);
        }
        return [tmp, size];
      }
      throw new Error("下载内容为空");
    } catch (error) {
      lastErr = error;
      try {
        fs.unlinkSync(tmp);
      } catch {}
    }
  }
  throw new Error(`分段所有直链均失败：${lastErr}`);
}

async function download(durlList, dest, title, asDir, referer = REFERER, ua = UA_DESKTOP) {
  let out = dest;
  if (asDir) out = path.join(dest, safeFilename(title) + ".mp4");
  out = uniquePath(out);
  fs.mkdirSync(path.dirname(out) || ".", { recursive: true });
  const partFiles = [];
  try {
    for (let index = 0; index < durlList.length; index++) {
      const [tmp] = await downloadSegment(durlList[index], out + (durlList.length === 1 ? "" : `.${index}`), referer, ua);
      partFiles.push(tmp);
    }
    if (partFiles.length === 1) {
      fs.renameSync(partFiles[0], out);
      partFiles.length = 0;
    } else {
      const destHandle = fs.openSync(out, "w");
      const buffer = Buffer.alloc(256 * 1024);
      try {
        for (const tmp of partFiles) {
          const sourceHandle = fs.openSync(tmp, "r");
          try {
            let bytesRead;
            while ((bytesRead = fs.readSync(sourceHandle, buffer, 0, buffer.length, null)) > 0)
              fs.writeSync(destHandle, buffer, 0, bytesRead);
          } finally {
            fs.closeSync(sourceHandle);
          }
        }
      } finally {
        fs.closeSync(destHandle);
      }
      for (const tmp of partFiles) fs.unlinkSync(tmp);
      partFiles.length = 0;
    }
    return out;
  } catch (error) {
    for (const tmp of partFiles) {
      try {
        fs.unlinkSync(tmp);
      } catch {}
    }
    throw error;
  }
}

async function processOne(link, want, page, out, asDir) {
  const result = { link, ok: false };
  try {
    const [bvid] = await resolveBvid(link);
    await mintBuvid();
    const pageUrl = "https://api.bilibili.com/x/player/pagelist?" + new URLSearchParams({ bvid }).toString();
    let pagelist;
    try {
      pagelist = await apiGet(pageUrl, UA_DESKTOP);
    } catch {
      pagelist = await apiGet(pageUrl, UA_MOBILE);
    }
    if (!Array.isArray(pagelist) || !pagelist.length) throw new Error("视频没有可用分 P");
    if (page < 1 || page > pagelist.length)
      throw new Error(`分 P 序号 ${page} 超出范围（共 ${pagelist.length} P）`);
    const part = pagelist[page - 1];
    if (!part.cid) throw new Error("分页信息缺少 cid");
    const referer = `https://www.bilibili.com/video/${bvid}/`;
    const errors = [];
    const attempts = [
      { ua: UA_DESKTOP, round: 0 },
      { ua: UA_MOBILE, round: 0 },
      { ua: UA_DESKTOP, round: 1 },
      { ua: UA_MOBILE, round: 1 }
    ];
    for (const { ua, round: roundIndex } of attempts) {
      try {
        const probe = await apiGet(
          "https://api.bilibili.com/x/player/playurl?"
          + new URLSearchParams({ bvid, cid: String(part.cid), qn: "80", fnval: "0", fourk: "1" }).toString(),
          ua
        );
        const qn = pickQuality(probe.accept_quality, want);
        const play = await apiGet(
          "https://api.bilibili.com/x/player/playurl?"
          + new URLSearchParams({ bvid, cid: String(part.cid), qn: String(qn), fnval: "0", fourk: "1" }).toString(),
          ua
        );
        const durlList = play.durl || [];
        if (!durlList.length) throw new Error("播放接口没有返回 durl（视频不可见或需要权限？）");
        const actualQn = play.quality || qn;
        const size = durlList.reduce((sum, item) => sum + Number(item.size || 0), 0);
        const duration = part.duration;
        let info = `  ${qualityLabel(actualQn)}`;
        if (size) info += ` ${(size / 1048576).toFixed(1)}MB`;
        if (duration) info += ` ${duration}s`;
        console.error(info);
        const partTitle = sanitize(part.part || `P${page}`);
        const title = pagelist.length === 1
          ? safeFilename(partTitle, bvid)
          : safeFilename(`P${page}`, partTitle, bvid);
        result.path = await download(durlList, out, title, asDir, referer, ua);
        result.quality = qualityLabel(actualQn);
        result.size = fs.statSync(result.path).size;
        result.duration = duration ?? null;
        result.ok = true;
        return result;
      } catch (error) {
        const message = String(error?.message || error);
        if (message.includes("不可见或需要大会员") || message.includes("B 站接口错误")) throw error;
        errors.push(`${ua === UA_DESKTOP ? "desktop" : "mobile"}#${roundIndex + 1}: ${message}`);
        if (roundIndex === 0 && (message.includes("412") || message.includes("403") || message.includes("风控"))) {
          await mintBuvid();
          await new Promise((resolve) => setTimeout(resolve, 300 + Math.floor(Math.random() * 400)));
        }
      }
    }
    throw new Error("所有 UA 均下载失败：" + errors.join("; "));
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
  for (const link of links) results.push(await processOne(link, args.q, args.p, out, asDir));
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
  downloadSegment,
  extractLinks,
  isTermux,
  pickQuality,
  safeFilename,
  sanitize
};
