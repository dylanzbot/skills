# skills

面向支持 `SKILL.md` 并能执行本地命令的 Agent 的视频类 Skills 集合；默认使用 `.agents/skills` 布局，dsh-go 使用其自己的 `.dsh/skills` 布局。

## 仓库结构

```text
skills/
├── skills/
│   └── <platform>-video-download/
│       ├── SKILL.md
│       ├── scripts/download.py
│       ├── scripts/download.mjs
│       └── references/troubleshooting.md
├── scripts/
│   ├── install.sh
│   ├── install.ps1
│   ├── install.mjs
│   └── validate_skills.py
├── tests/
│   ├── fixtures/
│   ├── node_bridge.mjs
│   └── test_contracts.py
├── .github/workflows/validate.yml
├── .gitignore
├── LICENSE
├── requirements-dev.txt
└── README.md
```

## 包含的 Skill

| Skill | 说明 | 运行时 |
|---|---|---|
| `toutiao-video-download` | 将用户给出的今日头条视频分享链接下载为本地 MP4，支持批量与最高清晰度 | Python 3.8+ 或 Node 18+（零第三方依赖） |
| `x-video-download` | 将用户给出的 X（原 Twitter）视频帖子链接下载为本地 MP4，支持多档清晰度、批量与移动端分享链接 | Python 3.8+ 或 Node 18+；无第三方包依赖，元数据经 fxtwitter/vxtwitter 第三方服务 |
| `bilibili-video-download` | 将用户给出的哔哩哔哩视频页面链接与 `b23.tv` 短链下载为本地 MP4，支持清晰度与分 P 选择 | Python 3.8+ 或 Node 18+（零第三方依赖） |
| `douyin-video-download` | 将用户给出的抖音 PC 网页端与移动端分享链接下载为本地 MP4，支持多档清晰度与粘贴原文批量下载 | Python 3.8+ 或 Node 18+（零第三方依赖） |
| `weibo-video-download` | 将用户给出的微博网页版帖子、`t.cn` 短链、轻享版分享与客户端 `fid` 视频链接下载为本地 MP4 | Python 3.8+ 或 Node 18+（零第三方依赖） |
| `rednote-video-download` | 将用户给出的小红书网页版与 APP 分享链接下载为本地 MP4，支持粘贴原文批量提取 | Python 3.8+ 或 Node 18+（零第三方依赖） |

## 安装

Skill 能否使用取决于宿主是否同时支持三件事：发现技能目录、读取 `SKILL.md`、执行本地 Python/Node 命令并写文件。目录约定本身不等于 App 支持。安装器只负责把 `skills/*` 下的每个 skill 平铺到目标目录。

### 宿主支持边界

| 宿主或运行环境 | 安装目录 | 当前支持情况 |
|---|---|---|
| 实现 `.agents/skills` 约定的 Agent | `$HOME/.agents/skills` 或 `%USERPROFILE%\.agents\skills` | 默认布局；仍需宿主实际支持技能发现和本地命令执行 |
| dsh-go 本机引擎（Android、iOS/iPadOS、macOS、Windows、Linux） | 引擎内的 `$DSH_HOME/skills`，未设置 `DSH_HOME` 时为 `~/.dsh/skills` | 支持；安装时使用 `--layout dsh-go`，随后在技能页或 `/` 菜单确认 |
| Termux | `$HOME/.agents/skills` | 仅提供本地 shell 和运行环境，不是 Agent 适配层；不是 dsh-go 的前置条件 |
| 超级小爱、豆包、千问手机 App | 不适用 | 当前不支持：未确认这些手机 App 提供“导入 `SKILL.md` + 执行任意本地脚本”的契约；豆包工作、千问办公的桌面 Skill 能力不能推定为手机 App 支持 |

macOS 具备完整的 Python/Node 和本地文件执行环境，但仍要安装到所用 Agent 实际扫描的目录。iOS/iPadOS 受应用沙箱限制，只有 dsh-go 这类自带运行引擎并开放技能机制的宿主才可用；不能把 macOS 的支持方式直接套到 iPhone/iPad。

### macOS / Linux / Git Bash

```sh
git clone https://github.com/dylanzbot/skills.git
cd skills
./scripts/install.sh
```

默认目标为 `$HOME/.agents/skills`。

### dsh-go 本机引擎（Android、iOS/iPadOS、macOS、Windows、Linux）

在 dsh-go 的 App 内终端进入仓库目录，使用 Node 安装器。它只依赖 dsh-go 已内置的 Node，不要求系统提供 `cp`、`basename` 等 POSIX 命令：

```sh
node scripts/install.mjs --layout dsh-go
```

- 终端没有 `git` 时，先在 dsh-go 的可选 Alpine 环境安装 `git`，再 clone 本仓库；Android 自带 Linux 环境通常已提供 `git`。
- Android 的 dsh-go 本机引擎运行在自带 Linux 环境中，通常安装到 `/root/.dsh/skills`；不需要安装 Termux。
- iOS/iPadOS 的 dsh-go 使用内置 NodeMobile，安装位置为引擎内的 `~/.dsh/skills`；需要 Python 时另装其可选 Alpine 环境。
- `DSH_HOME` 已设置时，dsh-go 布局写入 `$DSH_HOME/skills`。
- POSIX 环境也可使用等价的 `./scripts/install.sh --layout dsh-go`。
- 在 Termux 中直接运行 `--layout dsh-go` 会被拒绝，因为 Termux 的 `HOME` 与 dsh-go 引擎隔离；确需写入挂载路径时显式传入 `--target`。

自定义目标与覆盖策略：

```sh
./scripts/install.sh --target "$HOME/.codex/skills" --force
./scripts/install.sh --target "$HOME/.agents/skills"
./scripts/install.sh --layout dsh-go --force
```

### Windows（PowerShell）

```powershell
git clone https://github.com/dylanzbot/skills.git
cd skills
.\scripts\install.ps1
```

默认目标为 `$env:USERPROFILE\.agents\skills`。安装到 dsh-go 时运行 `.\scripts\install.ps1 -Layout dsh-go`，目标为 `$env:DSH_HOME\skills` 或 `$env:USERPROFILE\.dsh\skills`。可用 `-Target` 指定目录、`-Force` 覆盖已有同名 skill。

### 手动安装

通用 `.agents/skills` 布局：

```sh
mkdir -p "$HOME/.agents/skills"
cp -R skills/toutiao-video-download skills/x-video-download "$HOME/.agents/skills/"
cp -R skills/bilibili-video-download skills/douyin-video-download skills/weibo-video-download skills/rednote-video-download "$HOME/.agents/skills/"
```

dsh-go 本机引擎布局（仅适用于具备 POSIX shell 的环境；iOS/iPadOS 基础环境优先使用上方的 Node 安装器）：

```sh
mkdir -p "${DSH_HOME:-$HOME/.dsh}/skills"
cp -R skills/* "${DSH_HOME:-$HOME/.dsh}/skills/"
```

安装后重启 dsh-go 本机引擎或新开对话，在技能页或 `/` 菜单确认技能已出现。

## 快速使用

安装完成后，不需要手动记脚本路径，直接把视频链接或分享文案发给 Agent：

```text
下载这个 B 站视频：https://www.bilibili.com/video/<视频ID>
```

```text
把这段小红书分享文案里的视频下载到 Downloads：<粘贴分享原文>
```

```text
用 x-video-download 下载这个帖子：https://x.com/<账号>/status/<帖子ID>
```

Agent 会根据链接平台选择对应 Skill。在 dsh-go 中也可以输入 `/bilibili-video-download`、`/douyin-video-download` 等技能名后调用。

也可以直接运行脚本，适合排查问题或接入其他自动化：

```sh
python3 skills/bilibili-video-download/scripts/download.py '<视频链接>' -o downloads/
node skills/douyin-video-download/scripts/download.mjs --text '<分享文案>' -o downloads/
node skills/x-video-download/scripts/download.mjs '<帖子链接>' --json
```

默认文件名包含作者、标题和视频 ID；批量或目录输出时自动避免重名。`--json` 模式下 stdout 只输出 JSON，人类可读摘要写到 stderr。

## 使用与校验

安装后，在能够加载该技能目录并执行本地命令的 Agent 中给出视频链接并要求下载即可触发。

发布前可运行与 CI 相同的校验：

```sh
python3 -m pip install -r requirements-dev.txt
python3 scripts/validate_skills.py
python3 -m unittest discover -s tests -v
```

校验内容：使用 PyYAML 校验 frontmatter YAML 合法性、`name` 与目录名一致、`description` 长度、相对链接/脚本引用存在、脚本语法（Python `ast.parse` / Node `--check`，若运行时可用）。

`tests/` 提供完全离线的行为测试：平台元数据 fixture、本地模拟 HTTP 服务、Python/Node 双运行时契约、`--json` stdout 解析、下载中断拒绝、B 站 Range 续传、长文件名、Termux 检测、`.agents/skills` 与 dsh-go 安装布局。测试不访问真实平台，因此 412、风控或网络波动不会影响测试结论。

## 平台说明

- **macOS**：具备完整的 Python/Node 和本地文件执行环境；按所用 Agent 的目录安装即可，dsh-go 使用 `--layout dsh-go`。
- **Android**：dsh-go 本机引擎自带 Linux 和 Node，不需要 Termux；下载到手机公共下载目录前需在 dsh-go 中开启“访问手机文件”。Termux 仅作为需要本地 shell 时的独立运行环境。
- **iOS/iPadOS**：dsh-go 本机引擎内置 NodeMobile，可通过其终端安装到 `~/.dsh/skills`；Python 需另装可选 Alpine 环境。其他手机助手若无技能导入和本地命令执行能力，不能运行本 Skill。
- **运行边界**：纯手机/on-device 宿主若没有 Python/Node，或不允许执行本地命令，Skill 会如实告知不支持，不代为安装。
- X 的网页端通常需要登录/JS，脚本通过第三方公开元数据服务 `api.fxtwitter.com` / `api.vxtwitter.com` 解析 MP4 直链；用户提供的帖子链接、用户名和状态 ID 会发送给对应服务方。如不接受该隐私边界，请勿使用 X Skill；如链路失效，按 `skills/x-video-download/references/troubleshooting.md` 排查。
- B 站网页与普通 view 接口常触发 412 风控，脚本主动领取匿名 `buvid3/buvid4`（不含登录态）并改用公开分页与播放接口；若代理把 `bilibili.com` 路由到海外节点，请加入直连白名单或临时关闭代理。如链路失效，按 `skills/bilibili-video-download/references/troubleshooting.md` 排查。
- 抖音 PC 网页端与移动端复制的分享文案可直接整段传给 `--text`；脚本从 `v.douyin.com` 短链 302 解析视频 ID，若代理把抖音域名路由到海外节点，请加入直连白名单。如链路失效，按 `skills/douyin-video-download/references/troubleshooting.md` 排查。
- 微博网页版帖子、轻享版 `mapp.api.weibo.cn/fx/...` 与客户端 `video.weibo.com/show?fid=...` 均支持；桌面网页与 `weibo.com/ajax` 常跳访客系统或 403，脚本改用 `m.weibo.cn` 公开接口与星球视频组件接口。如链路失效，按 `skills/weibo-video-download/references/troubleshooting.md` 排查。
- 小红书 PC 网页版与 APP 分享文案可直接整段传给 `--text`；脚本用移动端 UA 读取公开分享页的 `__INITIAL_STATE__`，需保留 `xsec_token`。如链路失效，按 `skills/rednote-video-download/references/troubleshooting.md` 排查。
- 如需校验 `toutiao-video-download` 的下载链路是否失效，按 `skills/toutiao-video-download/references/troubleshooting.md` 重新定位播放令牌与接口 host。

## 使用边界

- 仅处理用户明确给出的有限链接，不爬取首页、搜索或推荐列表，不下载直播、付费、受保护或需要绕过权限的内容。
- 仅用于个人备份和观看，使用前请自行确认目标平台的条款、版权和当地法律要求。
- 平台接口、播放令牌和风控策略会变化；412、403 或临时网络波动不一定是脚本错误，先按对应 `references/troubleshooting.md` 排查。
- 本项目与各视频平台无关联，按 MIT 许可提供，不附带可用性保证。

## 许可

见 [LICENSE](LICENSE)。
