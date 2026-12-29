---
name: rednote-video-download
description: 把用户给出的小红书（RedNote）视频笔记下载为本地 MP4；支持 PC 网页版 xiaohongshu.com/rednote.com/discovery/item 分享文案、APP xhslink.com 短链及粘贴原文批量提取。仅浏览、总结文字或下载图文/直播时不用。零第三方依赖，Python 3.8+ 或 Node 18+ 任选其一。
---

# 小红书视频下载

仅处理用户给出的有限链接列表；不爬取首页/搜索/推荐列表，不下载或外传付费、会员或权限受限内容，仅供个人观看。脚本用移动端 UA 打开公开分享页，从 `window.__INITIAL_STATE__` 提取 MP4 直链，不伪造登录态。

## 运行时选择

- 有 python3（3.8+）→ 用 `scripts/download.py`
- 否则有 node（18+，内置 fetch）→ 用 `scripts/download.mjs`
- 都没有 → 告知用户缺少运行时，不代为安装

把下面的 `python3 scripts/download.py` 换成 `node scripts/download.mjs` 即可，两个脚本 CLI 与输出一致。

所有相对路径都以本 skill 目录为基准；从其他工作目录调用时，用本 skill 的绝对路径替换 `scripts/...` 与 `references/...`。宿主必须允许执行本地命令；只有对话能力、不能运行 Python/Node 或不能读取技能目录的手机 App 无法使用本 skill，应如实告知，不代为安装。

## 用法

```sh
python3 scripts/download.py [--help] <链接> [<链接>...] [-o <文件|目录>] [--text "原文|@文件"] [--json]
node scripts/download.mjs [--help] <链接> [<链接>...] [-o <文件|目录>] [--text "原文|@文件"] [--json]
```

- 链接形态：PC 网页版复制文案里的 `https\://www.xiaohongshu.com/discovery/item/<id>?...&xsec_token=...`、
  `rednote.com/discovery/item/<id>`、`/explore/<id>`，以及 APP 复制文案里的 `https\://xhslink.com/o/<code>`
  （不跟随 302，直接从 `Location` 提取带 `xsec_token` 的完整链接）；自动清理复制文本中的 `https\://`、`\.` 转义
- **批量**：多条链接作位置参数，或用 `--text` 把用户粘贴的整段分享文案丢进去
  （提取笔记链接/短链、按笔记 ID 去重）。批量时 `-o` 必须是目录
- 默认选取接口提供的最高分辨率 MP4 流（常见 H.264 720P，少数含 H.265/AV1）；主链失败自动轮换 `backupUrls`
- `-o`：单条可给具体文件路径；目录/批量时文件名自动取 `作者_标题或正文_笔记ID.mp4`，
  冲突自动加 `_2` `_3` 后缀。省略时按下方默认路径处理
- 下载前 stderr 打印 `编码 分辨率 大小 时长` 预告
- `--json`：stdout 只输出机器可读数组（单条也是单元素数组）；OK/FAIL 摘要写到 stderr：
  `{"link","ok","path","quality","size","duration","error"?}`

## 默认输出路径（用户未指定时）

按优先级取，命中即停：

1. 宿主指令文件（AGENTS.md 或等价物）规定了产出/下载目录 → 用它；
2. 当前会话工作空间 `./downloads/`，仅当用户在桌面环境能直接访问且 Agent 能写该目录（手机/on-device 沙箱里的工作空间用户不可见 → 跳到第 3 条）；
3. 系统下载目录兜底：`~/Downloads`（macOS/Linux）、`%USERPROFILE%\Downloads`（Windows）、`/sdcard/Download`（Android）。

用户显式指定的 `-o` 优先于以上全部。

## 失败处理

| 现象 | 处理 |
|---|---|
| 跳登录页 / 缺少 `__INITIAL_STATE__` | 分享链接的 `xsec_token` 缺失或过期；重新从 APP/网页复制完整分享文案，不伪造登录态 |
| 提示不是视频内容 | 该笔记为图文/直播，如实告知，不当视频下载 |
| 未返回 MP4 流 | 视频可能权限受限或页面结构改版；读 `references/troubleshooting.md` 重新定位字段 |
| CDN 403 / 文件头非 MP4 | 自动轮换 `masterUrl` 与 `backupUrls`；全部失败则重跑刷新分享 token |
| 批量中部分失败 | 看结果数组里 `ok:false` 的条目，向用户列出成功/失败各哪些 |

## 边界

仅供个人观看；不爬取首页/搜索/推荐列表，不下载图文、直播、付费或权限受限内容。

链路字段与失效排查见 `references/troubleshooting.md`。
