---
name: douyin-video-download
description: 把用户给出的抖音视频分享链接（PC 网页端与移动端复制的 v.douyin.com 短链、www.douyin.com/video/<id>、iesdouyin.com/share/video/<id> 及粘贴原文）下载为本地 MP4；支持多档清晰度与批量下载。仅浏览、总结文字或下载图文时不用。零第三方依赖，Python 3.8+ 或 Node 18+ 任选其一。
---

# 抖音视频下载

仅处理用户给出的有限链接列表；不爬取首页/搜索/推荐列表，不下载或外传直播、付费或权限受限内容，仅供个人观看。脚本通过分享短链 302 定位视频 ID，读取公开分享页的 `_ROUTER_DATA` 获取 `play_addr`，再请求 `aweme.snssdk.com/aweme/v1/play` 下载 MP4。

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

- 链接形态：PC 网页端复制文本里的 `https://v.douyin.com/<code>/`、移动端复制文本里的
  `https\://v.douyin.com/<code>/`（反斜杠转义自动修复）、`https://www.douyin.com/video/<id>`、
  `https://www.iesdouyin.com/share/video/<id>` 及裸视频 ID
- **批量**：多条链接作位置参数，或用 `--text` 把用户粘贴的整段分享文案丢进去
  （提取短链/视频链接/裸 ID，按视频 ID 去重）。批量时 `-o` 必须是目录
- `-q`：默认 auto = 1080p；`1080|720|540` 通过播放接口 `ratio` 参数选档，
  若某档不可用或下载失败，自动降级尝试其余档位
- `-o`：单条可给具体文件路径；目录/批量时文件名自动取 `作者_视频描述_视频ID.mp4`，
  冲突自动加 `_2` `_3` 后缀。省略时按下方默认路径处理
- 下载前 stderr 打印 `清晰度 大小 时长` 预告（HEAD 拿不到大小时省略）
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
| 短链 302 失败 / 重定向异常 | 检查是否复制完整 `v.douyin.com/<code>` 短链；隔段时间重跑 |
| 分享页无 `_ROUTER_DATA` | 页面改版或被风控拦截；读 `references/troubleshooting.md` 重新定位数据字段 |
| `status_code != 0` / `item_list` 为空 | 视频不可见、已删除或需要登录；如实告知，不绕过权限 |
| 播放直链 403 / 文件头非 MP4 | 自动降级尝试其余清晰度；全失败则重跑以刷新签名 |
| 批量中部分失败 | 看结果数组里 `ok:false` 的条目，向用户列出成功/失败各哪些 |

## 边界

仅供个人观看；不爬取首页/搜索/推荐列表，不下载直播、付费或权限受限内容。

链路字段与失效排查见 `references/troubleshooting.md`。
