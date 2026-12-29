# B 站视频链路失效时的排查方法

本 skill 的播放直链是**动态发现**的，不写死任何 CDN host 或签名参数。

## 1. 当前链路

1. `b23.tv/<code>`：请求时不自动跟随重定向，从 `Location` 中提取 `/video/BV...` 的 BV 号。
2. `https://api.bilibili.com/x/frontend/finger/spi`：带浏览器 UA 与 `Referer: https://www.bilibili.com` 领取匿名设备标识 `data.b_3`（`buvid3`）、`data.b_4`（`buvid4`），以 `Cookie: buvid3=...; buvid4=...` 注入后续请求；仅标识设备，不含登录态，每次运行重新领取以免复用过期值。领取失败不阻断流程，仍可退回无 Cookie 请求。
3. `https://api.bilibili.com/x/player/pagelist?bvid=<bvid>`：返回分 P 数组，含 `cid`、`page`、`part`（标题）、`duration`。
4. `https://api.bilibili.com/x/player/playurl?bvid=<bvid>&cid=<cid>&qn=<qn>&fnval=0&fourk=1`：返回 `data.durl`，每项是带签名的 MP4 分段，含 `url`、`size`、`length`；`data.accept_quality`、`data.support_formats` 给出可用档位。
5. 下载时带 `Referer: https://www.bilibili.com/video/<BV>/`；优先桌面 Chrome UA，必要时回退移动端 UA；首轮遇 412/403 会重新领取 `buvid` 并短暂等待后重试。多段 `durl` 按序写入同一文件。部分 CDN 直链会提前断连，脚本按 `durl.size` 用 `Range: bytes=start-end` 逐块补齐，并轮换主/备 CDN。

## 2. 清晰度映射

| `-q` | `qn` | 接口常见说明 |
|---|---|---|
| `360` | 16 | 流畅 360P |
| `480` | 32 | 清晰 480P |
| `720` | 64 | 高清 720P |
| `1080` | 80 | 高清 1080P（未登录通常不可见） |
| `auto` | 80 → 64 → 32 → 16 | 按 `accept_quality` 从高到低取首个可用档 |

网页/普通 view 接口在未登录时常返回 412 风控；分页与播放地址接口通常仍可用，但未登录只能拿到免费公开档（常见 360P/720P）。

### 412 / 403 与代理

- B 站对完全不带 `buvid3` 的请求常直接返回 412；主动领取匿名 `buvid3/buvid4` 可显著降低触发概率，且不涉及账号登录态。
- Clash / Hiddify / 系统代理若把 `bilibili.com`、`b23.tv` 路由到海外或 SOCKS 节点，容易握手失败或触发 412；将 B 站域名加入直连白名单，或临时关闭代理后重试。
- 裸网页和 `x/web-interface/view` 在本机几乎稳定 412（返回约 3.4KB 风控页）；`x/player/pagelist` 与 `x/player/playurl` 通常稳定 200，因此本脚本不依赖前者。
- CDN 直链 403 或只传 2MB/18MB/25MB 后断连，与 UA、Referer 与 CDN 节点有关；桌面 Chrome UA + 对应视频页 Referer 更稳，签名过期时重跑脚本刷新直链。

## 3. 常见失效

| 现象 | 排查 |
|---|---|
| 播放接口返回 412 | 先确认 `bilibili.com` 走直连而非代理；再隔段时间重跑，让脚本重新领取匿名 `buvid3`；不要伪造登录态或绕过风控 |
| `code=-62002` / `-40355` | 视频不可见、删除或大会员/付费专属；如实告知，不硬试 |
| `code=-404` | BV 号无效；核对链接 |
| durl 请求 403 | 直链签名过期、缺少 Referer、UA/CDN 组合被拦；脚本会轮换桌面/移动端 UA、`backup_url`、重新领取 `buvid3` 与 Range 补齐，仍失败则重跑刷新签名 |
| 只下到 2MB 就结束 | Akamai 直链提前断连；Range 补齐逻辑应自动续传至 `durl.size` |
| 文件头不是 MP4 | CDN 返回了错误页；脚本会尝试下一个备用 url 或同一分段的其余 CDN |
| 多 P 视频下错分 P | 用 `-p <分P序号>` 指定（从 1 开始） |

## 红线

- 仅供个人观看；不爬取频道/搜索列表，不下载受大会员/付费/权限限制的内容。
