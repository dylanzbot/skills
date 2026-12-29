#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
SKILLS_DIR="$ROOT_DIR/skills"
TARGET=""
FORCE=0
LAYOUT="agents"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --layout)
      [ "$#" -ge 2 ] || { echo "error: --layout 缺少参数" >&2; exit 1; }
      case "$2" in
        agents|dsh-go) LAYOUT="$2" ;;
        *) echo "error: --layout 只支持 agents 或 dsh-go" >&2; exit 1 ;;
      esac
      shift 2
      ;;
    --target|-t)
      [ "$#" -ge 2 ] || { echo "error: --target 缺少参数" >&2; exit 1; }
      TARGET="$2"
      shift 2
      ;;
    --force|-f) FORCE=1; shift ;;
    --help|-h)
      echo "用法: $0 [--layout agents|dsh-go] [--target <目录>] [--force]"
      exit 0
      ;;
    *) echo "error: 未知参数 $1" >&2; exit 1 ;;
  esac
done

if [ -z "$TARGET" ]; then
  case "$LAYOUT" in
    agents)
      TARGET="${HOME:?HOME 未设置}/.agents/skills"
      ;;
    dsh-go)
      if [ -z "${DSH_HOME:-}" ] && [ -n "${TERMUX_VERSION:-}" ]; then
        echo "error: dsh-go 布局必须在 dsh-go 本机引擎终端内运行；Termux 的 HOME 与 dsh-go 引擎隔离" >&2
        exit 1
      fi
      if [ -n "${DSH_HOME:-}" ]; then
        TARGET="$DSH_HOME/skills"
      else
        TARGET="${HOME:?HOME 未设置}/.dsh/skills"
      fi
      ;;
  esac
fi

mkdir -p "$TARGET"

for skill in "$SKILLS_DIR"/*; do
  [ -d "$skill" ] || continue
  name=$(basename "$skill")
  dest="$TARGET/$name"
  if [ -e "$dest" ] || [ -L "$dest" ]; then
    if [ "$FORCE" -eq 0 ]; then
      echo "skip: $dest 已存在（加 --force 覆盖）"
      continue
    fi
    rm -rf "$dest"
  fi
  cp -R "$skill" "$dest"
  echo "installed: $dest"
done
