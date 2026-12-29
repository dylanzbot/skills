---
name: weibo-video-download
description: 把用户给出的微博视频链接下载为本地 MP4；支持网页版 weibo.com 帖子与 t.cn 短链、微博轻享版 mapp.api.weibo.cn/fx 分享链接、客户端 video.weibo.com/show?fid=1034:<id> 与 weibo.com/tv/show/1034:<id>?from=old_pc_videoshow 视频链接及粘贴原文批量提取。仅浏览、总结文字或下载图文时不用。零第三方依赖，Python 3.8+ 或 Node 18+ 任选其一。
---

# 微博视频下载

仅处理用户给出的有限链接列表；不爬取时间线/搜索/推荐列表，不下载或外传付费、会员或权限受限内容，仅供个人观看。脚本通过公开移动端接口与星球视频组件接口获取带签名的 `video.weibocdn.com` MP4 直链，不伪造登录态。

## 运行时选择

- 有 python3（3.8+）→ 用 `scripts/download.py`
- 否则有 node（18+，内置 fetch）→ 用 `scripts/download.mjs`
- 都没有 → 告知用户缺少运行时，不代为安装

把下面的 `python3 scripts/download.py` 换成 `node scripts/download.mjs` 即可，两个脚本 CLI 与输出一致。

所有相对路径都以本 skill 目录为基准；从其他工作目录调用时，用本 skill 的绝对路径替换 `scripts/...` 与 `references/...`。宿主必须允许执行本地命令；只有对话能力、不能运行 Python/Node 或不能读取技能目录的手机 App 无法使用本 skill，应如实告知，不代为安装。

## 用法

```sh
python3 scripts/download.py [--help] <链接> [<链接>...] [-q auto|1080|720|540] [-o <文件|目录>] [--text "原文|@文件"] [--json]
node scripts/download.mjs [--help] <链接> [<链接>...] [-q auto|1080|720|540] [-o <文件|目录>] [--text "原文|@文件"] [--json]
```

- 链接形态：
  - 网页版帖子 `https://weibo.com/<uid>/<bid或mid>`（含 `?from=feed#comment` 等参数）、`https://t.cn/<code>` 短链（302 到 `video.weibo.com/show?fid=...`）
  - 轻享版分享 `https://mapp.api.weibo.cn/fx/<hash>.html`（302 到 `m.weibo.cn/status/<mid>`）
  - 客户端视频 `https://video.weibo.com/show?fid=1034:<id>`、网页打开后的 `https://weibo.com/tv/show/1034:<id>?from=old_pc_videoshow`（含复制文本中的 `https\://` 转义）
  - `m.weibo.cn/status/<mid>`、裸微博 mid 或 bid
- **批量**：多条链接作位置参数，或用 `--text` 把用户粘贴的整段原文丢进去（提取微博链接与 `t.cn` 短链，去重）。批量时 `-o` 必须是目录
- `-q`：默认 `auto` = 接口提供的最高 MP4 档（部分视频可达 1080P/2K/4K）；`1080|720|540` 匹配接口档位标签（如 `高清 1080P`、`高清 720P`），无精确档时选最接近档并提示
- `-o`：单条可给具体文件路径；目录/批量时文件名自动取 `作者_标题或正文_视频ID.mp4`，冲突自动加 `_2` `_3` 后缀。省略时按下方默认路径处理
- 下载前 stderr 打印所选清晰度与时长预告（若元数据提供）；失败时自动降级尝试其余档位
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
| Sina Visitor 验证页 / 432 / 403 | 带 `X-Requested-With: XMLHttpRequest` 请求公开接口；若触发风控，隔段时间重跑，不伪造登录态 |
| 帖子无视频 / 图文微博 | 如实告知该微博没有可下载的 MP4 |
| `fid` 对应视频不可见 | 客户端 `fid` 与帖子 mid 不同；若视频已删除或仅限登录查看，如实告知 |
| 播放直链 403 / 文件头非 MP4 | 签名过期或缺少 Referer；脚本自动降级尝试其余档位，全失败则重跑刷新签名 |
| 批量中部分失败 | 看结果数组里 `ok:false` 的条目，向用户列出成功/失败各哪些 |

## 边界

仅供个人观看；不爬取时间线/搜索列表，不下载或外传付费、会员、登录限定或权限受限内容。

链路字段与失效排查见 `references/troubleshooting.md`。
