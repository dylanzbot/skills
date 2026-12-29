# X 视频链路失效时的排查方法

本 skill 的 MP4 直链是**动态发现**的，不写死任何视频 CDN 地址或签名。

## 1. 元数据接口

脚本按顺序请求公开元数据接口，按 `/status/<id>` 提取帖子：

1. `https://api.fxtwitter.com/<user>/status/<id>`（也可用 `https://api.fxtwitter.com/status/<id>`）
   - `tweet.media.videos` / `tweet.media.all`：含 `duration`、`width`、`height`、`formats`（mp4/m3u8）
   - `tweet.author.screen_name`：用于默认文件名
2. `https://api.vxtwitter.com/<user>/status/<id>`（兜底）
   - `media_extended`：含 `type == "video"` 的条目与最高档 `url`，无多档 formats

当两个接口都失败或字段改名时，用浏览器打开帖子页或其 `/video/1` 页检查实际服务是否仍可用；不要硬编码第三方 API 返回的临时 CDN 签名。

## 2. 直链与清晰度

- MP4 直链域名通常为 `video.twimg.com`；脚本只接受 `container`/`content_type` 为 MP4 或 URL 以 `.mp4` 结尾的变体，跳过 `m3u8`。
- 选档按短边 `min(width, height)` 映射到 `480/720/1080`；`-q auto` 取短边最大且码率最高的档。
- 下载时流式写入临时文件，校验前 12 字节 `ftyp` 与响应 `Content-Length`；任一校验失败都不标记成功。
- X 的分辨率不是标准档位（如 `760x1080`、`720x1280` 都归为 720p），`-q 480` 等是近似档，不是精确分辨率过滤。

## 3. 常见失效

| 现象 | 排查 |
|---|---|
| 两个元数据接口都 403/5xx | 第三方服务暂时不可用或限流；隔段时间重跑，必要时更新接口顺序 |
| 返回 `code != 200` 或 `tweet` 为空 | 帖子被删除、受保护或 ID 无效；如实告知，不绕过登录 |
| 只有 m3u8 没有 mp4 | 当前帖子不提供直链 MP4；本 skill 不合成 HLS 流 |
| `video.twimg.com` 403/404 | 直链签名过期；重新运行脚本获取最新元数据 |
| 文件头不是 MP4 | CDN 返回了错误页或非 MP4 数据；脚本会自动尝试下一档 |

## 红线

- 仅供个人观看；不爬取时间线/搜索列表，不下载受保护、付费或会员专属内容。
