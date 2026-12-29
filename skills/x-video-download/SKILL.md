---
name: x-video-download
description: 把用户给出的 X（原 Twitter）视频帖子链接下载为本地 MP4；支持 x.com / twitter.com 的帖子页、/video/1 与移动端分享链接，以及从粘贴原文中提取多条链接批量下载。仅浏览、总结文字或下载非视频媒体时不用。无第三方包依赖；元数据经 fxtwitter/vxtwitter 第三方服务，Python 3.8+ 或 Node 18+ 任选其一。
---

# X 视频下载

仅处理用户给出的有限链接列表；不爬取时间线、搜索列表或受保护/付费内容，仅供个人观看。X 网页端通常要求登录/JS，脚本通过 `api.fxtwitter.com` 与 `api.vxtwitter.com` 两个第三方公开元数据服务解析并直连 `video.twimg.com` 下载 MP4。用户提供的帖子链接、用户名和状态 ID 会发送给对应服务方；如不接受该隐私边界，请勿使用本技能。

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

- 链接形态：`https://x.com/<user>/status/<id>`、`https://twitter.com/<user>/status/<id>`、
  `/status/<id>/video/1`、带 `?s=20` 等分享参数的移动端链接；统一按 `/status/<id>` 识别
- **批量**：多条链接作位置参数，或用 `--text` 把用户粘贴的整段原文丢进去
  （提取 X 链接、按帖子 ID 去重）。批量时 `-o` 必须是目录
- `-q`：默认 auto = 最高清晰度的 MP4 档；`-q 480|720|1080` 按**视频短边像素**近似选档，
  没有精确匹配时降级到最接近的一档，并在 stderr 打印提示。
  X 不提供统一 480p/720p/1080p 标称档位，例如 `760x1080` 归为 720p、`720x1280` 归为 720p
- `-o`：单条可给具体文件路径；目录/批量时文件名自动取 `作者_帖子ID.mp4`，
  冲突自动加 `_2` `_3` 后缀。省略时按下方默认路径处理
- 下载前 stderr 打印 `清晰度 大小 时长` 预告（元数据不含大小时省略）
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
| 元数据接口失败 | 默认依次尝试 `api.fxtwitter.com`、`api.vxtwitter.com`；都失败时隔段时间重跑 |
| 帖子无视频 | 如实告知该链接没有可下载的 MP4，不把图片/GIF 当视频 |
| 只有 m3u8 / 无 MP4 档 | 告知当前帖子不提供直链 MP4，本 skill 不合成 HLS 流 |
| 视频直链失败 | 按码率从高到低切换其余 MP4 档；全部失败则如实告知 |
| 批量中部分失败 | 看结果数组里 `ok:false` 的条目，向用户列出成功/失败各哪些 |

## 边界

仅供个人观看；不爬取时间线/搜索列表，不下载或外传受保护、付费或会员专属内容。

元数据接口与失效排查见 `references/troubleshooting.md`。
