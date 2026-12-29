---
name: bilibili-video-download
description: 把用户给出的哔哩哔哩（B 站）视频链接下载为本地 MP4；支持 www.bilibili.com/video/BV...、带 t/trackid/spm_id_from 等参数的页面链接、b23.tv 短链及粘贴原文批量提取。仅浏览/总结内容或下载大会员/付费内容时不用。零第三方依赖，Python 3.8+ 或 Node 18+ 任选其一。
---

# B 站视频下载

仅处理用户给出的有限链接列表；不爬取频道/搜索/推荐列表，不下载或外传大会员、付费、点播专属内容，仅供个人观看。B 站网页与 `web-interface/view` 常触发 412 风控，脚本先向 `x/frontend/finger/spi` 领取匿名设备标识 `buvid3/buvid4`（不含登录态），改用公开分页与播放地址接口获取带签名的 MP4 直链；若代理把 `bilibili.com` 流量劫持到海外节点，请将 B 站加入代理直连白名单或临时关闭代理。

## 运行时选择

- 有 python3（3.8+）→ 用 `scripts/download.py`
- 否则有 node（18+，内置 fetch）→ 用 `scripts/download.mjs`
- 都没有 → 告知用户缺少运行时，不代为安装

把下面的 `python3 scripts/download.py` 换成 `node scripts/download.mjs` 即可，两个脚本 CLI 与输出一致。

所有相对路径都以本 skill 目录为基准；从其他工作目录调用时，用本 skill 的绝对路径替换 `scripts/...` 与 `references/...`。宿主必须允许执行本地命令；只有对话能力、不能运行 Python/Node 或不能读取技能目录的手机 App 无法使用本 skill，应如实告知，不代为安装。

## 用法

```sh
python3 scripts/download.py [--help] <链接> [<链接>...] [-q auto|360|480|720|1080] [-p <分P>] [-o <文件|目录>] [--text "原文|@文件"] [--json]
node scripts/download.mjs [--help] <链接> [<链接>...] [-q auto|360|480|720|1080] [-p <分P>] [-o <文件|目录>] [--text "原文|@文件"] [--json]
```

- 链接形态：`https://www.bilibili.com/video/BV1E8k9z6EyW?t=683.5`、
  带 `trackid`/`spm_id_from`/`vd_source` 的分享页、`b23.tv/x78JHsK` 短链（跟随 302 取 BV 号）、
  `BV1E8k9z6EyW` 裸 BV 号；复制文本中的 `https\://` 转义会自动修复；`?t=` 起始时间与追踪参数不影响下载，默认下载整段视频
- **批量**：多条链接作位置参数，或用 `--text` 把用户粘贴的整段原文丢进去
  （提取 B 站链接/短链/BV 号、按 BV 号去重）。批量时 `-o` 必须是目录
- `-p`：多 P 视频的 1 起始分 P，默认 `1`
- `-q`：默认 auto = 接口允许的最高 MP4 档；`360|480|720|1080` 映射到 B 站 qn
  （16/32/64/80），若该视频未开放该档则如实选最接近的可用档并提示
- `-o`：单条可给具体文件路径；目录/批量时文件名自动取「分P标题_BV号.mp4」，
  冲突自动加 `_2` `_3` 后缀。省略时按下方默认路径处理
- 下载前 stderr 打印 `清晰度 大小 时长` 预告；直链失败时自动尝试备用 CDN 与多段 durl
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
| 412 / 风控页 | 脚本已主动领取匿名 `buvid3` 并绕开易拦截接口；若仍 412，先检查是否走了代理（需直连 `bilibili.com`），再隔段时间重跑；不伪造登录态 |
| `-62002` / `-40355` | 视频不可见或需要大会员/付费；如实告知，不绕过权限 |
| 只有 360P / 720P | 未登录接口常见限制，正常现象，直接下载可用最高档 |
| 播放直链 403 | 签名过期、Referer/UA/CDN 节点不匹配；脚本会轮换桌面/移动 UA、备用 CDN 并分段补齐，仍失败则重跑刷新签名 |
| 批量中部分失败 | 看结果数组里 `ok:false` 的条目，向用户列出成功/失败各哪些 |

## 边界

仅供个人观看；不爬取频道/搜索列表，不下载或外传大会员、付费或会员专属内容。

接口字段与失效排查见 `references/troubleshooting.md`。
