# 微博视频链路失效时的排查方法

本 skill 的 MP4 直链是**动态发现**的，不写死任何 CDN host 或签名参数。

## 1. 当前链路

### 帖子链接（网页版 / 轻享版 / 短链）

1. `weibo.com/<uid>/<bid或mid>` 桌面网页会 302 到 `passport.weibo.com` 访客系统，不作为数据来源。
2. `t.cn/<code>` 短链 302 到 `video.weibo.com/show?fid=1034:<id>`；解析 `fid` 走下方「客户端视频」链路。
3. `mapp.api.weibo.cn/fx/<hash>.html` 轻享版分享 302 到 `m.weibo.cn/status/<mid>`。
4. 请求 `https://m.weibo.cn/statuses/show?id=<bid或mid>`，带移动端 UA、`Referer: https://m.weibo.cn/`、`X-Requested-With: XMLHttpRequest`。
   - `data.page_info.urls`：`mp4_720p_mp4`、`mp4_hd_mp4`、`mp4_ld_mp4`
   - `data.page_info.media_info`：`stream_url`、`stream_url_hd`、`duration`
   - 若 `statuses/show` 因访客系统返回非 JSON，回退 `m.weibo.cn/detail/<mid>` 的同头请求，解析 `$render_data[0].status`。

### 客户端视频（`fid`）

1. `https://video.weibo.com/show?fid=1034:<id>` 与网页打开后的 `https://weibo.com/tv/show/1034:<id>?from=old_pc_videoshow`：
   - 移动端 UA 下两者都 302 到 `h5.video.weibo.com/show/1034:<id>`（800 字节 JS 壳）；
   - 桌面 UA 下 `weibo.com/tv/show/...` 会跳 `passport.weibo.com` 访客系统，因此脚本统一使用移动端 UA，再按下方组件接口取数据。
2. 前端 `Component_Play_Playinfo` 组件的数据来自：
   `POST https://h5.video.weibo.com/api/component?page=%2Fshow%2F1034%3A<id>`
   表单体 `data={"Component_Play_Playinfo":{"oid":"1034:<id>"}}`，带移动端 UA、`Referer: https://h5.video.weibo.com/show/1034:<id>`、`X-Requested-With: XMLHttpRequest`、`PAGE-REFERER: /show/1034:<id>`。
3. 响应 `data.Component_Play_Playinfo` 含 `title`、`author`、`mid`、`duration`、`urls`（如 `超清 4K`、`高清 1080P`、`高清 720P`、`标清 480P`）、`stream_url`。
4. 下载直链时带 `Referer: https://m.weibo.cn/` 与移动端 UA，校验文件头 `ftyp` 与响应 `Content-Length`；某档失败自动尝试其余档位。

## 2. 清晰度映射

| `-q` | 匹配标签 | 说明 |
|---|---|---|
| `auto` | 接口最高档 | 帖子常见 720P，客户端 `fid` 可达 1080P/2K/4K |
| `1080` | `1080P` | 1080P |
| `720` | `720P` | 720P |
| `540` | `480P` | 帖子接口最高常为 720P/`mp4_hd`，540P 会就近选 480P |

不同接口返回的档位标签不同（如 `高清 720P` 与 `mp4_720p_mp4`），脚本按标签中的分辨率数字匹配。

## 3. 常见失效

| 现象 | 排查 |
|---|---|
| Sina Visitor System / HTTP 432 | 公开接口偶发访客校验；隔段时间重跑，不带登录 Cookie，不尝试绕过 |
| `m.weibo.cn/api/container/getIndex` 432 | 该容器接口需登录态，本 skill 不依赖它 |
| `weibo.com/ajax/statuses/show` 403 | 桌面 AJAX 需登录态，本 skill 改用 `m.weibo.cn/statuses/show` |
| `Component_Play_Playinfo` 返回 `null` | `fid` 已失效、视频不可见或组件名变更；在 `h5.video.weibo.com/show/1034:<id>` 的 JS chunk 中重新确认组件名 |
| durl/CDN 403 | 直链签名过期或缺少 Referer；重跑脚本刷新签名 |
| 直链 HEAD 返回 403 但 GET 成功 | `video.weibocdn.com` 对 HEAD 不稳定，脚本用 GET 分块下载并校验 `ftyp` |
| 代理导致失败 | Clash/Hiddify 等代理若把 `weibo.com`/`weibocdn.com` 路由到海外节点，容易触发访客系统或 403；加入直连白名单或临时关闭代理 |

## 红线

- 仅供个人观看；不爬取时间线/搜索列表，不下载受登录、付费或权限限制的内容。
