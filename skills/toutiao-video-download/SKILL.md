---
name: toutiao-video-download
description: 把用户给出的今日头条视频分享链接（m.toutiao.com 短链、www.toutiao.com/video/<id>/、/item/<id>/、m.toutiao.com/i<id>/）下载为本地 MP4；支持从粘贴原文中提取多条链接批量下载。仅浏览、总结视频或下载抖音 so.douyin.com 链接时不用。零第三方依赖，Python 3.8+ 或 Node 18+ 任选其一。
---

# 头条视频下载

仅处理用户给出的有限链接列表；不自行爬取频道或搜索列表，不下载付费/会员专属内容，仅供个人观看。

## 运行时选择

- 有 python3（3.8+）→ 用 `scripts/download.py`
- 否则有 node（18+，内置 fetch）→ 用 `scripts/download.mjs`
- 都没有 → 告知用户缺少运行时，不代为安装

把下面的 `python3 scripts/download.py` 换成 `node scripts/download.mjs` 即可，两个脚本 CLI 与输出一致。

所有相对路径都以本 skill 目录为基准；从其他工作目录调用时，用本 skill 的绝对路径替换 `scripts/...` 与 `references/...`。宿主必须允许执行本地命令；只有对话能力、不能运行 Python/Node 或不能读取技能目录的手机 App 无法使用本 skill，应如实告知，不代为安装。

## 用法

```sh
python3 scripts/download.py [--help] <链接> [<链接>...] [-q auto|480|720|1080] [-o <文件|目录>] [--text "原文|@文件"] [--json]
node scripts/download.mjs [--help] <链接> [<链接>...] [-q auto|480|720|1080] [-o <文件|目录>] [--text "原文|@文件"] [--json]
```

- 链接形态：分享短链（m.toutiao.com/is/…）、桌面/移动正式页（/video/<id>/）、
  /item/<id>/、m.toutiao.com/i<id>/——脚本自动归一到移动端视频页
- **批量**：多条链接作位置参数，或用 `--text` 把用户粘贴的整段原文丢进去
  （提取头条链接、按视频 ID 去重）。批量时 `-o` 必须是目录
- `-q`：默认 auto = 最高可用清晰度
- `-o`：单条可给具体文件路径；目录/批量时文件名自动取视频标题，
  冲突自动加 `_2` `_3` 后缀。省略时按下方默认路径处理
- 下载前 stderr 打印 `清晰度 大小 时长` 预告；令牌过期/失效
  （播放接口 HTTP 400/403）自动重抓页面换新令牌重试一次
- `--json`：stdout 只输出机器可读数组（单条也是单元素数组）；OK/FAIL 摘要写到 stderr：
  `{"link","ok","path","quality","size","duration","encrypted","error"?}`
- `encrypted:true` 时提醒用户该视频启用加密播放，普通播放器可能打不开，
  此时 `ok:false`，不把不可播放文件当成功

## 默认输出路径（用户未指定时）

按优先级取，命中即停：

1. 宿主指令文件（AGENTS.md 或等价物）规定了产出/下载目录 → 用它；
2. 当前会话工作空间 `./downloads/`，仅当用户在桌面环境能直接访问且 Agent 能写该目录（手机/on-device 沙箱里的工作空间用户不可见 → 跳到第 3 条）；
3. 系统下载目录兜底：`~/Downloads`（macOS/Linux）、`%USERPROFILE%\Downloads`（Windows）、`/sdcard/Download`（Android）。

用户显式指定的 `-o` 优先于以上全部。

## 失败处理

| 现象 | 处理 |
|---|---|
| 403 / 400 / 签名错误 | 播放接口 400/403 时脚本自动刷新令牌重试一次；仍失败则隔段时间重跑 |
| 页面找不到播放令牌 | 头条改版：读 `references/troubleshooting.md` 重新定位，不要凭感觉重试 |
| 只有低清晰度 | 正常，部分视频只有一档，直接下载 |
| 下载失败 | 脚本自动切 `BackupPlayUrl`；主备链都失败就如实告知，不自动重放 |
| 批量中部分失败 | 看结果数组里 `ok:false` 的条目，向用户列出成功/失败各哪些 |

## 边界

仅供个人观看；不爬取频道/搜索列表，不下载或外传付费/会员专属内容。
