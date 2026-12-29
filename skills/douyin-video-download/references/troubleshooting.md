# 抖音视频链路失效时的排查方法

本 skill 的 MP4 直链是**动态发现**的，不写死任何 CDN host 或签名参数。

## 1. 当前链路

1. `v.douyin.com/<code>`：请求时不自动跟随重定向，从 `Location` 提取 `/share/video/<id>` 的 19 位视频 ID。PC 网页端与移动端复制文本里 `https\://` 的反斜杠转义会在解析前清理。
2. `https://www.iesdouyin.com/share/video/<id>`：用移动端 UA + `Referer: https://www.iesdouyin.com/` 获取分享页 HTML，从 `<script>` 中解析 `window._ROUTER_DATA = {...}` JSON。
3. `_ROUTER_DATA.loaderData["video_(id)/page"].videoInfoRes.item_list[0]`：
   - `aweme_id`、`desc`、`author.nickname`、`video.duration`（毫秒）、`video.width/height`
   - `video.play_addr.uri` 与 `video.play_addr.url_list`（形如 `https://aweme.snssdk.com/aweme/v1/playwm/?...&video_id=<uri>`）
4. 从 `play_addr.url_list` 或 `play_addr.uri` 提取 `video_id`，构造 `https://aweme.snssdk.com/aweme/v1/play/?video_id=<uri>&ratio=<1080p|720p|540p>&line=0`。该请求 302 到带签名的 CDN MP4 直链（`*.zjcdn.com` 等）。
5. `ratio=1080p/720p/540p` 返回不同码率与文件大小；若请求档不可用或下载失败，脚本自动降级尝试其余档位。下载时带移动端 UA + `Referer: https://www.iesdouyin.com/`，并校验文件头含 `ftyp` 与响应 `Content-Length`。

## 2. 清晰度与文件名

| `-q` | `ratio` | 说明 |
|---|---|---|
| `auto` | `1080p` | 默认取最高档 |
| `1080` | `1080p` | 1080P |
| `720` | `720p` | 720P |
| `540` | `540p` | 540P |

默认文件名取 `作者_视频描述_视频ID.mp4`，控制长度并替换非法路径字符；冲突时追加 `_2` `_3`。

## 3. 常见失效

| 现象 | 排查 |
|---|---|
| 短链请求不是 302 | 短链过期或被风控；核对 `v.douyin.com/<code>` 是否复制完整，隔段时间重跑 |
| 分享页没有 `_ROUTER_DATA` | `www.douyin.com/video/<id>` 桌面页通常为 JS 壳，脚本统一走 `www.iesdouyin.com/share/video/<id>`；若仍缺失，检查页面是否改版或触发风控 |
| `status_code != 0` 或 `item_list` 为空 | 视频不可见、已删除、仅好友可见或需要登录；如实告知，不绕过权限 |
| `play_addr` 缺少 `uri` / `video_id` | 分享页字段改名；在分享页 HTML 中搜索 `play_addr`、`playwm`、`aweme/v1/play` 重新定位 |
| 播放接口 403 / 文件头非 MP4 | 签名过期或节点拒绝；脚本会降级尝试其他 `ratio`，仍失败则重跑刷新签名 |
| 图文/图集链接 | 无 `video.play_addr`，如实告知这是图文内容，不当视频下载 |
| 代理导致失败 | Clash/Hiddify 等代理若把抖音请求路由到海外节点，容易 302/403 异常；将 `douyin.com`、`iesdouyin.com`、`snssdk.com` 加入直连白名单或临时关闭代理 |

## 红线

- 仅供个人观看；不爬取首页/搜索/推荐列表，不下载直播、付费或权限受限内容。
