#!/usr/bin/env node
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SKILLS_DIR = path.join(ROOT_DIR, "skills");

function usage() {
  return "用法: node install.mjs [--layout agents|dsh-go] [--target <目录>] [--force]";
}

function fail(message) {
  console.error(`error: ${message}`);
  process.exit(1);
}

function parseArgs(argv) {
  let layout = "agents";
  let target = "";
  let force = false;
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--layout") {
      const value = argv[index + 1];
      if (!["agents", "dsh-go"].includes(value)) fail("--layout 只支持 agents 或 dsh-go");
      layout = value;
      index += 1;
    } else if (arg === "--target" || arg === "-t") {
      if (!argv[index + 1]) fail("--target 缺少参数");
      target = argv[index + 1];
      index += 1;
    } else if (arg === "--force" || arg === "-f") {
      force = true;
    } else if (arg === "--help" || arg === "-h") {
      console.log(usage());
      process.exit(0);
    } else {
      fail(`未知参数 ${arg}`);
    }
  }
  return { layout, target, force };
}

function resolveTarget({ layout, target }) {
  if (target) return path.resolve(target);
  if (layout === "agents") return path.join(os.homedir(), ".agents", "skills");
  if (!process.env.DSH_HOME && (process.env.TERMUX_VERSION || (process.env.PREFIX || "").includes("com.termux"))) {
    fail("dsh-go 布局必须在 dsh-go 本机引擎终端内运行；Termux 的 HOME 与 dsh-go 引擎隔离");
  }
  const dshHome = process.env.DSH_HOME || path.join(os.homedir(), ".dsh");
  return path.join(dshHome, "skills");
}

const options = parseArgs(process.argv.slice(2));
const target = resolveTarget(options);
fs.mkdirSync(target, { recursive: true });

for (const entry of fs.readdirSync(SKILLS_DIR, { withFileTypes: true })) {
  if (!entry.isDirectory()) continue;
  const source = path.join(SKILLS_DIR, entry.name);
  const destination = path.join(target, entry.name);
  if (fs.existsSync(destination)) {
    if (!options.force) {
      console.log(`skip: ${destination} 已存在（加 --force 覆盖）`);
      continue;
    }
    fs.rmSync(destination, { recursive: true, force: true });
  }
  fs.cpSync(source, destination, { recursive: true });
  console.log(`installed: ${destination}`);
}
