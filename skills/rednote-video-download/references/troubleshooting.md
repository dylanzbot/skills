# 小红书视频链路失效时的排查方法

本 skill 的 MP4 直链是**动态发现**的，不写死任何 CDN host 或签名参数。

## 1. 当前链路

1. `xhslink.com/o/<code>`：用移动端 UA 请求但不跟随重定向，从 `Location` 提取 `/discovery/item/<noteId>?...&xsec_token=<token>` 完整分享链接。
2. PC 网页版复制的 `xiaohongshu.com/discovery/item/<noteId>?...&xsec_token=<token>` 会 302 到 `rednote.com/discovery/item/...`；桌面 UA 会被导向 `/login`，因此脚本统一用移动端 UA 打开分享页（保留完整 `xsec_token` 查询参数）。
3. 页面 HTML 中解析 `window.__INITIAL_STATE__ = {...}`：JS 里的 `undefined` 值先替换为 `null`，再用 JSON 解析。
4. 数据位于 `noteData.data.noteData`：
   - `type == "video"`；`title`、`desc`、`user.nickName`、`noteId`
   - `video.capa.duration`（秒）、`video.consumer.originVideoKey`
   - `video.mediaV2`（JSON 字符串）的 `stream.h264/h265/av1[]`，或回退 `video.media.stream.h264/h265/av1[]`
   - 每项含 `master_url` / `masterUrl`、`backup_urls` / `backupUrls`、`width`、`height`、`size`、`duration`（毫秒）、`avg_bitrate`
5. `masterUrl`/`backupUrls` 为 `sns-v11.rednotecdn.com` / `sns-video-default.rednotecdn.com` 的 H.264 MP4；下载时带移动端 UA + `Referer: https://www.xiaohongshu.com/`，校验文件头 `ftyp` 与响应 `Content-Length`，主链失败自动轮换备用链。

## 2. 常见失效

| 现象 | 排查 |
|---|---|
| 分享页跳 `/login` 或缺 `__INITIAL_STATE__` | 共用桌面 UA 或被风控；让脚本用移动端 UA，并确认复制了完整 `xsec_token`；必要时重新从 APP/网页复制分享文案 |
| `xsec_token` 过期 | 重新分享获取新 token，不绕过登录或伪造签名 |
| `type != "video"` | 图文或直播笔记，如实告知，不当视频下载 |
| `video.mediaV2` / `video.media` 缺少流 | 页面字段改版或权限受限；在分享页 HTML 中搜索 `master_url`、`backup_urls`、`streamTypes` 重新定位 |
| CDN 403 / 文件头非 MP4 | 主链失败时脚本会轮换 `backupUrls`；仍失败则重跑刷新 token |
| 代理导致失败 | Clash/Hiddify 等代理若把 `xiaohongshu.com`/`rednotecdn.com` 路由到海外节点，容易跳登录或 403；加入直连白名单或临时关闭代理 |

## 红线

- 仅供个人观看；不爬取首页/搜索/推荐列表，不下载图文、直播、付费或权限受限内容。
