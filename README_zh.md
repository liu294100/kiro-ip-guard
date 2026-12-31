# Kiro IP Guard

[English](README.md) | [简体中文](README_zh.md)

Kiro IP Guard 是一个 Windows / macOS 托盘程序，主要做两件事：

1. **IP 守护**：确认系统代理或 TUN/VPN 真的开着，并且每个公网出口 IP 都在允许的国家/地区；明确不合规时，结束 Kiro、Kiro CLI、KiroCrew、Claude Code 和 Claude Desktop。
2. **AI 配置管理**：在一个地方管理 Kiro、Claude Code、Codex 的 hook、steering / 规则、skill、MCP 服务器和 agent；还能把 Claude Code、OpenAI Codex、Google Antigravity、GitHub Copilot CLI、DeepSeek Harness、goose、MiMo Code、OpenCode、Pi 的配置**迁移到 Kiro**。

![检测结果页](docs/images/settings-results.png)

> [!IMPORTANT]
> Claude 的可用地区可能会变。默认值（允许 `US`，禁止 `CN`、`CU`、`HK`、`IR`、`KP`、`MO`、`RU`、`SY`）是参照 [Anthropic 官方支持地区页面](https://platform.claude.com/docs/zh-CN/api/supported-regions) 设的初始参考值，不会自动同步，请按最新服务条款维护。

> [!NOTE]
> 截图为英文界面，使用的是演示数据（文档专用 IP、示例项目），其中的 Skill、MCP 服务器、项目和路径名称都打了马赛克。界面支持中文、English 和跟随系统语言，在「启动与更新」页切换。

## 目录

- [安装](#安装)
- [启动方式](#启动方式)
- [IP 守护](#ip-守护)
- [公网 IP 检测方式](#公网-ip-检测方式)
- [AI 配置管理](#ai-配置管理)
- [迁移到 Kiro](#迁移到-kiro)
- [MCP Hub](#mcp-hub)
- [模型检测](#模型检测)
- [反馈意见](#反馈意见)
- [自动更新](#自动更新)
- [配置](#配置)
- [线路切换排查](#线路切换排查)
- [命令行](#命令行)
- [打包与发布](#打包与发布)
- [权限与隐私](#权限与隐私)

## 安装

### Windows 安装包（推荐）

从 [Releases](https://github.com/liu294100/kiro-ip-guard/releases) 下载 `KiroIPGuard-Windows-x64-Setup-v<版本>.exe` 运行即可。安装界面按 Windows 显示语言自动选中文或英文。

| 欢迎页 | 安装位置 | 选项 |
| --- | --- | --- |
| ![欢迎页](docs/images/installer-welcome.png) | ![安装位置](docs/images/installer-folder.png) | ![选项](docs/images/installer-tasks.png) |

- 安装到当前用户目录 `%LOCALAPPDATA%\Programs\Kiro IP Guard`，不需要管理员权限，自动更新照常可用。
- **「开机自动启动」默认勾选**：登录 Windows 后静默驻留系统托盘。
- 「创建桌面快捷方式」默认勾选；开始菜单里有「Kiro IP Guard」和「Kiro IP Guard 设置」。
- 卸载：系统设置 → 应用 → Kiro IP Guard。卸载时会删除开机自启，并询问是否同时删除 `%APPDATA%\KiroIPGuard` 里的配置和日志。

### 便携版 ZIP

`KiroIPGuard-Windows-x64-onefile-v<版本>.zip`（Windows）和 macOS 的 ZIP 里是单文件程序，另带 `Run`、`Settings`、`Enable-Autostart`、`Disable-Autostart` 几个启动脚本。

### 源码运行

需要 Python 3.10 或更新版本；读取 Codex 的 TOML 配置需要 3.11 或更新。

```powershell
# Windows
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m ip_guard
```

```bash
# macOS
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m ip_guard
```

> [!NOTE]
> Tkinter 通常随 Windows 和 python.org 的 macOS Python 一起安装。如果 macOS 上的 Python 没有 Tk，请先用该 Python 发行版的方式装上 Tk 支持。

## 启动方式

| 怎么启动 | 会看到什么 |
| --- | --- |
| 手动打开（安装后首次启动、双击桌面或开始菜单快捷方式） | 弹出设置界面，同时在托盘后台守护 |
| 开机自启（`--autostart`） | 什么都不弹，静默驻留托盘 |
| 托盘已在运行时再打开 | 只弹设置界面，不会出现第二个托盘图标 |
| 设置窗口已经开着 | 把已开的窗口切到前台，不会再开一个 |

左键托盘图标随时打开设置界面。托盘图标颜色：绿色表示合规，红色表示不合规，黄色表示还没检查或查询失败。托盘菜单有「开启监控」「打开设置…」「立即检查（刷新地区缓存）」「重新加载配置」「打开配置目录」「检查更新…」「安装更新」（有新版本时出现）「退出」。

## IP 守护

设置窗口左侧是「IP 守护」（策略与监控、检测结果、查询源、启动与更新）和「AI 配置」菜单。启用时，「模型检测」排在「AI 配置」末尾。「反馈意见」固定在最下方。顶部横幅显示监控状态和开机启动状态。

![策略与监控](docs/images/settings-policy.png)

- 代理状态和 IP 策略是 **AND 联合判断**：即使 IP 显示在美国，要求的代理 / TUN 没开也算不合规。只有代理工具进程在跑、端口在监听，不算代理已启用。
- 兼容 Clash/Mihomo、V2Ray/Xray、sing-box、Shadowsocks、Hiddify、NekoRay/NekoBox、Trojan、WireGuard、WARP、Tailscale 等常见工具；未知工具只要系统代理或 TUN/VPN 真的开着也能识别。
- 策略模式：`allowlist`（仅白名单）、`blocklist`（仅黑名单）、`combined`（先黑名单再白名单，默认）。国家/地区用 ISO 代码，也可以按 IP 或 CIDR 网段拉黑。
- 每次检查（默认每秒一次）都重新获取当前出口 IP，**当前出口 IP 不缓存**；只缓存「某个 IP → 地区」的结果 600 秒。
- 默认守护以下程序（Windows / macOS 都覆盖）：
  - **Kiro IDE**：`kiro.exe`；`Kiro.app` 内全部进程（含 `Kiro Helper`）。
  - **Kiro CLI**：`kiro-cli`、`kiro-cli-chat`、`kiro-cli-term`；Windows `%LOCALAPPDATA%\Kiro-Cli\*`；macOS `~/.local/bin`、`Kiro CLI.app`、`~/.local/share/kiro-cli/*`。
  - **KiroCrew**：`KiroCrew.exe` 及 `Program Files\KiroCrew\*`（含内置后端 python/uv）；macOS `KiroCrew.app` 内全部进程。
  - **Claude Code**：`~/.local/bin/claude(.exe)`、`~/.local/share/claude/*`、旧版 `~/.claude/bin|local`、Claude Desktop 内置副本、npm 版（`node` 运行的 `@anthropic-ai/claude-code`）。
  - **Claude Desktop**：Windows `%LOCALAPPDATA%\AnthropicClaude\*` 与 MSIX `WindowsApps\Claude_*`；macOS `Claude.app` 内全部进程。
- 匹配规则：普通条目按进程名精确匹配；含 `/`、`*`、`?` 的条目按可执行文件完整路径通配匹配；`cmdline:<通配>` 只匹配 node / bun 进程的命令行。
- 默认查询失败时不结束进程；开启 `fail_closed`（故障关闭）后会结束，但断网时有误杀风险。

## 公网 IP 检测方式

![查询源 – STUN](docs/images/settings-providers-stun.png)

一共三种来源，地区都用同一个 GeoIP 数据判断：先查本地库，本地库没有记录时才用在线补充源。所有观测到的出口都要合规。

| 来源 | 怎么查 | 什么时候参与判断 |
| --- | --- | --- |
| 网页查询源 | `www.cloudflare.com/cdn-cgi/trace`、`cloudflare.com/cdn-cgi/trace`、`ipinfo.io/json`，后面是 `ip.api.skk.moe`、`ipwho.is`、`ipapi.co`，同时查询 | 每次检查 |
| Claude 实际路径 | `claude.ai`、`api.anthropic.com` 的 trace：Claude 流量实际从哪里出去 | 每次检查 |
| STUN | `stun.cloudflare.com:3478`，走 UDP；系统代理开着时经代理的 SOCKS5 UDP 转发 | 见下方三档 |

- **检测线路** `auto`（默认）：系统代理开着时走代理，否则直连（TUN/VPN 路由照样生效）。`direct`、`system_proxy` 是手动固定的模式。
- 查询源都用域名地址，不用 `1.1.1.1`：这个地址在很多网络里被屏蔽或被本地设备占用，而且代理规则大多按域名分流。
- 「检测结果」页会列出这次没响应的查询源，被代理规则拦掉的可以删掉。
- **STUN 三档用法**：
  - **备用**（默认）：网页查询源全部失败时，改用 STUN 出口 + GeoIP 判断，不再直接算「无法确认」，开着 `fail_closed` 也不会因为网页查询被拦而误杀 Kiro；
  - **参与判断**：每次都查，STUN 出口不合规也会结束 Kiro（旧配置里 `stun_enabled: true` 会自动变成这一档）；
  - **关闭**：只在「检测结果」页显示。
- 代理按域名分流时，不同 STUN 服务器可能走不同节点（例如 `stun.l.google.com:19302`）。选「参与判断」时只用和 Kiro 同线路的服务器。
- GeoIP 本地库：[Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) 的 `Country-without-asn.mmdb`，首次运行自动下载，默认每 2 天更新一次，也可以改成按小时间隔、每周或每月更新；也可以换成 Clash/mihomo 的 `Country.mmdb` 等 GeoLite2 兼容文件。在线补充源默认是 Net.Coffee。

## AI 配置管理

「AI 配置」这组页面整合了 kiro-setting-manager：Kiro、Claude Code、Codex 的 hook、steering / 规则、skill、MCP 服务器和 agent，全局和每个项目都能看。以各工具自己的配置文件为准。

![AI 配置总览](docs/images/ai-overview.png)

| 页面 | 内容 |
| --- | --- |
| 总览 | 每个项目用了哪几家工具、各类配置各有几个、检查出几个问题；双击进入项目 |
| 项目配置 / 全局配置 | 实际生效的全部配置，可按类型、工具筛选：启用 / 停用、旧格式 `.kiro.hook` 迁移成 v1、打开文件 |
| 问题检查 | 与 `ksm doctor` 相同：文件读不了、旧格式 hook、trigger 拼错、脚本不存在、Windows 上用 `python3`、steering 缺 `fileMatchPattern`、skill 没写 description、明文密钥 |
| 迁移到 Kiro | 见下一节 |
| MCP Hub | 一键切到 Hub / 同步 / 还原直连，启动、停止、开机自启，进程内存 |
| 修改记录 | 在这里、KiroCrew 应用和 `ksm` 命令行写过的每一次修改，都能撤销 |
| 扫描设置 | 扫描目录、扫描深度、跳过的目录、手动添加的项目、备份保留天数、Hub 用的 Python |

![项目配置](docs/images/ai-project.png)

| 问题检查 | 修改记录 |
| --- | --- |
| ![问题检查](docs/images/ai-problems.png) | ![修改记录](docs/images/ai-history.png) |

- 每次写入都先显示 diff，写前自动备份，可以撤销。
- 只写配置文件：`.kiro/`、`.claude/`、`.codex/`、`.agents/`、`AGENTS.md`、`CLAUDE.md`、`.mcp.json` 和家目录里对应的配置文件。`~/.claude.json` 只读。
- 列表、diff 和详情里的密钥一律显示成 `●●●●`。
- 数据目录 `~/.kiro/crew/apps/kiro-setting-manager/data` 与 KiroCrew 应用、`ksm` 命令行共用（环境变量 `KSM_DATA` 可改），修改记录和撤销是同一份。

## 迁移到 Kiro

![迁移到 Kiro](docs/images/ai-migrate.png)

**不需要安装这些工具**：只读取它们留在本机的配置文件，不会改动原文件。选一个工具，或者选「全部（本机检测到的工具）」，再选全局或某个项目，然后扫描。

| 工具 | 全局 | 项目 | 能迁移的内容 |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/`、`~/.claude.json` | `CLAUDE.md`、`.claude/`、`.mcp.json` | 规则、Skill、MCP、Hook、Agent |
| OpenAI Codex | `~/.codex/`、`~/.agents/skills` | `AGENTS.override.md`、`.codex/`、`.agents/skills` | 规则、Skill、MCP、Hook |
| Google Antigravity | `~/.gemini/config/`（rules、skills、agents、`mcp_config.json`、`hooks.json`）、`~/.gemini/AGENTS.md`、`GEMINI.md` | `GEMINI.md`、`.agents/` | 规则、Skill、MCP、Hook、Agent |
| GitHub Copilot CLI | `~/.copilot/`（`copilot-instructions.md`、`instructions/`、`agents/`、`skills/`、`mcp-config.json`） | `.github/`（同上，另有 `hooks/`、`mcp.json`） | 规则、Skill、MCP、Hook、Agent |
| DeepSeek Harness | `~/.dsh/`（`AGENTS.md`、`skills/`、`cordis.patch.yml` 与 `profiles/*/cordis.patch.yml` 里的 dsh-mcp-client） | `.dsh/` | 规则、Skill、MCP |
| goose | `~/.config/goose/`（Windows：`%APPDATA%\Block\goose\config`）：`.goosehints`、`config.yaml` 的 extensions | `.goosehints` | 规则、MCP |
| MiMo Code | `~/.config/mimocode/` | `.mimocode/` | 规则、Skill、MCP、Agent |
| OpenCode | `~/.config/opencode/`（`opencode.json(c)` 的 `mcp`、`AGENTS.md`、`agent(s)/`、`skill(s)/`） | `opencode.json(c)`、`.opencode/` | 规则、Skill、MCP、Agent |
| Pi | `~/.pi/agent/`（`AGENTS.md`、`SYSTEM.md`、`APPEND_SYSTEM.md`、`prompts/`、`skills/`、`mcp.json`） | `.pi/` | 规则、提示词模板、Skill、MCP |
| 自定义目录 | 任选一个目录，按上面任意一种结构读取 | | 全部 |

各工具的配置位置参考了各自的官方文档和 [cc-switch](https://github.com/farion1231/cc-switch) 用户手册。

- **状态**：「新建」；「内容相同」（自动跳过）；「内容不同」——点「查看差异」和 Kiro 现有版本对比，确实要替换时再勾选「覆盖」。
- **规则 → `.kiro/steering/*.md`**：始终生效的写成 `inclusion: always`；只对部分文件生效的（Claude `paths`、Copilot `applyTo`、Antigravity `trigger: glob`）写成 `fileMatch`；Antigravity 的 `model_decision` 写成 `auto`；手动的保持 `manual`。项目根目录的 `AGENTS.md` Kiro 本来就会读，不再复制。Pi 的提示词模板转成手动规则，聊天里用 `#名字` 引用。
- **Skill → `.kiro/skills/<名>/`**：脚本等附带文件原样复制。
- **MCP → `.kiro/settings/mcp.json`**：`command` / `args` / `env` 或 `url` / `headers`。OpenCode 的命令数组拆成 command + args，`{env:NAME}` 换成 `${NAME}`；goose 存在钥匙串里的 `env_keys` 写成 `${VAR}`；内置扩展、OAuth 登录、SSE 传输会单独提示。全局迁移在 Hub 模式下写 `all-mcp.json` 并重新生成 `mcp.json`。
- **Hook → `.kiro/hooks/<来源>-*.json`**（v1）：Claude Code / Codex 的 `hooks` 和 Copilot CLI 的 `.github/hooks/*.json`；Kiro 没有对应时机的（如 `Notification`、`errorOccurred`）会提示。
- **Agent → `.kiro/agents/*.md`**：保留 name、description 和提示词；`tools`、`model` 等字段会提示没有搬过来。

![写入前的差异预览](docs/images/ai-migrate-diff.png)

## MCP Hub

![MCP Hub](docs/images/ai-mcp-hub.png)

不用 Hub 时，每开一个 Kiro / KiroCrew 会话，所有 stdio MCP 服务器都会再启动一份。Hub 模式下每个服务器只跑一份，所有会话共用：第一次调用时才启动，闲置后自动停。

- 你维护 `~/.kiro/settings/all-mcp.json`，`~/.kiro/settings/mcp.json` 由它生成（服务器变成 `http://127.0.0.1:18790/mcp/<名字>`）。
- 服务器名、工具名、开关（`disabled`、`autoApprove`、`disabledTools`、`timeout`）都不变。需要各自打开浏览器或依赖会话工作目录的服务器（如 playwright）保持直连。
- 「一键切到 Hub」「同步」「还原直连」都先给 diff，可以撤销。Hub 需要一个装了 `mcp` 包的 Python（`pip install mcp`），只监听 127.0.0.1。

## 模型检测

![模型检测](docs/images/tool-model-check-zh.png)

「AI 配置 → 模型检测」或托盘「模型检测（ModelTrace）」在设置窗口内运行 [ModelTrace](https://github.com/xqy2006/ModelTrace)（xqy2006，MIT），不打开浏览器、不需要 API Key。检测使用内置指纹库，回答不上传、不保存到文件。

1. 逐题点击「复制题目」。同一模型、同一推理强度，每题新开一个对话。为匹配参考数据，题目保留上游原文。
2. 将每次的完整回答粘贴到对应题目，点「本地检测」。报告列出模型家族、候选概率和未知来源概率；证据不足会显示「暂不归因」。结果仅供参考。
3. 点「更新指纹库」可手动检查。开启应用更新检查时，每个设置窗口首次进入该页也会检查（上次成功后 24 小时内跳过）。只下载 [JSON 指纹数据](https://xqy2006.github.io/ModelTrace/data/unified_bank.json)，经兼容性和试算验证后才替换缓存。离线或更新失败仍使用可用的本地库，算法随应用升级。

## 反馈意见

![反馈意见](docs/images/feedback-zh.png)

点击左下角「反馈意见」，查看反馈方式并确认公开可见性和脱敏要求。点击「前往 GitHub Issues 反馈」后可在[问题列表](https://github.com/liu294100/kiro-ip-guard/issues)搜索、评论或新建反馈。程序不会代发或附加日志、配置和截图。

## 自动更新

![启动与更新](docs/images/settings-startup.png)

- 启动后不久检查一次 [GitHub Releases](https://github.com/liu294100/kiro-ip-guard/releases)，之后每 30 分钟检查一次。
- **后台自动升级是静默的**：不弹窗口，只在新版本启动前提示一次。
- **手动更新**（本页「立即更新」或托盘「安装更新」）显示进度条、百分比、速度和剩余时间。
- 安装版会下载新的 `Setup.exe`，校验 SHA-256 后静默覆盖安装（保留首次安装时选的开机自启等选项），完成后自动重启到托盘；便携版直接替换 exe。

## 配置

配置文件位置：Windows `%APPDATA%\KiroIPGuard\config.json`，macOS `~/Library/Application Support/KiroIPGuard/config.json`；也可以用 `--config` 指定。在设置窗口点「保存」后，正在运行的托盘程序约 2 秒内自动应用，不用重启。完整示例见 `config.example.json`。

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 是否开启后台监控 |
| `policy_mode` | `combined` | `allowlist`、`blocklist` 或 `combined` |
| `allowed_country_codes` | `["US"]` | 白名单（ISO 3166-1 alpha-2）；空数组表示不启用白名单 |
| `blocked_country_codes` | `CN/CU/HK/IR/KP/MO/RU/SY` | 黑名单 |
| `blocked_ip_networks` | `[]` | IP / CIDR 黑名单，例如 `203.0.113.0/24` |
| `clash_required` | `true` | 要求系统代理或 TUN/VPN 实际启用（字段名为兼容旧配置保留） |
| `clash_process_names` / `clash_proxy_ports` | 常见代理工具 / 端口 | 只用于诊断，不作为代理已启用的依据 |
| `ip_query_network_mode` | `auto` | `auto`、`direct` 或 `system_proxy` |
| `providers` | Cloudflare trace ×2、ipinfo.io、SKK、ipwho.is、ipapi.co | 公网 IP 查询源；仍是旧默认列表的配置会自动换成新列表 |
| `claude_route_checks_enabled` | `true` | 同时检测 `claude.ai`、`api.anthropic.com` 的实际出口 |
| `geo_lookup_mode` | `local` | `local`（本地库优先）或 `api`（只用在线接口） |
| `geo_providers` | Net.Coffee | 在线 GeoIP 补充源，URL 里用 `{ip}` 占位 |
| `geoip_db_path` | `""` | 自定义 GeoLite2 兼容文件；留空用自动下载、按计划更新的默认库 |
| `geoip_update_mode` | `interval` | `interval`（`geoip_update_interval_hours`，默认 48）、`weekly` 或 `monthly` |
| `stun_mode` | `fallback` | `fallback`（备用）、`always`（参与判断）或 `off`（关闭） |
| `stun_servers` / `stun_active_servers` | `stun.cloudflare.com:3478` | 可选的 STUN 服务器 / 实际生效的服务器 |
| `stun_socks_proxy` | `""` | STUN 用的 SOCKS5 端点；留空自动选择支持 UDP 转发的代理端口 |
| `check_interval_seconds` | `1` | 检查周期（秒） |
| `cache_ttl_seconds` | `600` | 「IP → 地区」缓存秒数；`0` 关闭缓存 |
| `request_timeout_seconds` | `8` | 网络超时（秒） |
| `fail_closed` | `false` | 无法确认时也结束 Kiro；开启前请评估误杀风险 |
| `process_names` | Kiro / Kiro CLI / KiroCrew / Claude Code / Claude Desktop | 守护的进程；旧版默认列表升级时自动替换，自定义列表保留 |
| `language` | `auto` | `auto`、`zh-CN` 或 `en` |
| `check_updates` / `auto_install_updates` | `true` / `true` | 检查更新 / 后台静默自动升级 |

示例：只允许美国和加拿大，同时禁止一个网段：

```json
{
  "policy_mode": "combined",
  "allowed_country_codes": ["US", "CA"],
  "blocked_country_codes": [],
  "blocked_ip_networks": ["203.0.113.0/24"]
}
```

> [!CAUTION]
> `fail_closed=true` 会在断网、DNS 故障、查询服务限流或不可用时结束 Kiro。STUN 选「备用」能减少这种情况，但默认保持 `false` 更不容易误杀。

## 线路切换排查

1. 打开「检测结果」页，点「检测当前出口（不终止进程）」，先看上方的代理状态：开着系统代理时应显示可连接的代理端点，用 TUN/VPN 时应显示活动网卡。代理工具进程和端口只用于诊断。
2. 再看 `claude.ai`、`api.anthropic.com` 和各查询源看到的本机公网出口 IP。这些接口返回的是请求方（本机出口）的 IP，不是网站服务器的 IP。
3. 有查询源一直没响应时，页面底部会列出来；多半是被代理规则拦了，可以在「查询源」页删掉。
4. 代理客户端里已经关了系统代理却还显示「系统代理」，请检查 Windows「设置 → 网络和 Internet → 代理」；程序读的是操作系统真实的代理状态，不用 `HTTP_PROXY`、`HTTPS_PROXY` 环境变量判断。
5. 推荐用「自动选择」线路：有可连接的系统代理时走代理，否则直连；TUN/VPN 属于系统路由，直连模式下照样经过 TUN/VPN。排查时可以临时切到两个手动模式。

## 命令行

```powershell
KiroIPGuard.exe --check-only      # 检查一次，不结束任何进程
KiroIPGuard.exe --once            # 检查一次并执行策略
KiroIPGuard.exe --settings        # 打开设置窗口
KiroIPGuard.exe --install-update  # 打开设置窗口并显示进度安装最新版本
KiroIPGuard.exe --install-autostart / --remove-autostart
KiroIPGuard.exe --autostart       # 静默驻留托盘（开机自启用的就是这个参数）
```

源码运行时改用 `python -m ip_guard <参数>`。退出码：`0` 合规、`2` 不合规、`3` 无法确认。

开机自启的位置：安装版写当前用户注册表 Run 项 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\KiroIPGuard`（和安装程序写的是同一项）；源码模式写「启动」文件夹；macOS 写 `~/Library/LaunchAgents/com.local.kiro-ip-guard.plist`。便携版和源码模式记录的是当前程序位置，移动后请重新开启一次。

## 打包与发布

Windows 和 macOS 共用根目录的 `build_feat.cfg`。`[features]` 下的 `model_trace = true` 默认开启。改为 `false` 后重新打包，设置和托盘入口、本地检测模块、NumPy 及指纹库均不打入成品。安装后在程序旁放同名文件不能重新开启。「反馈意见」不受此开关影响。

```powershell
# Windows：单文件 exe → 便携版 ZIP → Setup.exe（找不到 Inno Setup 6 时自动为当前用户安装）
release.bat
# 指定版本
release.bat 1.9.1
# 只打安装包
powershell -File scripts\windows\build-installer.ps1 -InstallInnoSetup
```

```bash
# macOS（必须在 macOS 上构建）
chmod +x release.sh scripts/macos/*.sh
./release.sh
```

产物都在 `release/`。安装向导的配图由 `scripts/windows/generate_installer_art.py` 生成。

README 截图（`docs/images/`，仅 Windows）用 `scripts\docs\screenshots.cmd` 重新截取，参数 `ui`、`installer` 或不带参数截全部：
- 设置窗口用 `scripts/docs/demo_env.py` 生成的演示环境运行：假的用户目录、示例项目、文档专用 IP，Skill / MCP / 项目名自动打码，截图里不会出现本机信息，也不会改动本机真实配置。运行时保持窗口可见，约 1 分钟。
- 安装向导截图需要先跑 `release.bat`，只打开向导截图，不会真的安装。
- `tests/test_docs_demo.py` 会检查演示数据和代码保持一致。

GitHub Actions：`ci.yml` 在 Windows 和 macOS 上编译并运行单元测试；`release.yml` 在推送 `v*` 标签时构建 ZIP 和 `Setup.exe`，生成 `SHA256SUMS` 并发布 GitHub Release。标签必须和 `ip_guard/__init__.py` 里的 `__version__` 一致。

```bash
git tag v1.9.1
git push origin v1.9.1
```

本地验证：

```bash
python -m compileall -q ip_guard tests run_guard.py
python -m unittest discover -s tests -v
```

## 权限与隐私

- 只读取本机进程名、TCP 监听、系统代理设置和网卡状态；不读取代理工具的配置、节点或流量内容，不修改代理、VPN、路由或 Kiro 程序文件。
- 公网 IP 请求发给配置的查询源和 STUN 服务器；只有本地 GeoIP 库查不到时（或 `api` 模式下）才把 IP 发给在线 GeoIP 补充源。本地库从 GitHub 下载（jsDelivr 备用），并用发布的 SHA-256 校验。
- AI 配置页面只读写上面列出的配置文件，每次写入都有 diff、备份和撤销。
- 结束进程通常只能结束同一用户的进程；Kiro 以管理员 / root 身份运行时，守护程序也需要同样的权限。
- 日志写在配置目录里，每天一个文件，保留 7 天，总共不超过 30 MB。
