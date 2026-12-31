# Kiro IP Guard

[English](README.md) | [简体中文](README_zh.md)

Kiro IP Guard is a Windows / macOS tray app with two jobs:

1. **IP guard** – it checks that a system proxy or TUN/VPN is really on and that every public egress IP is in an allowed country/region. When the result is clearly non-compliant, it terminates Kiro, Kiro CLI, KiroCrew, Claude Code and Claude Desktop.
2. **AI config manager** – one place for the hooks, steering / rules, skills, MCP servers and agents of Kiro, Claude Code and Codex, plus **Migrate to Kiro** from Claude Code, OpenAI Codex, Google Antigravity, GitHub Copilot CLI, DeepSeek Harness, goose, MiMo Code, OpenCode and Pi.

![Results page](docs/images/settings-results.png)

> [!IMPORTANT]
> Claude's supported regions can change. The defaults (allow `US`; block `CN`, `CU`, `HK`, `IR`, `KP`, `MO`, `RU`, `SY`) are a starting point taken from the [Anthropic supported regions page](https://platform.claude.com/docs/en/api/supported-regions) and are not synced automatically. Keep them in line with the current terms.

> [!NOTE]
> The screenshots use demo data (documentation IP addresses, sample projects). Skill, MCP server, project and path names are pixelated.

## Contents

- [Install](#install)
- [Start-up behaviour](#start-up-behaviour)
- [IP guard](#ip-guard)
- [How the public IP is checked](#how-the-public-ip-is-checked)
- [AI config manager](#ai-config-manager)
- [Migrate to Kiro](#migrate-to-kiro)
- [MCP Hub](#mcp-hub)
- [Model check](#model-check)
- [Feedback](#feedback)
- [Updates](#updates)
- [Configuration](#configuration)
- [Command line](#command-line)
- [Build](#build)
- [Privacy and permissions](#privacy-and-permissions)

## Install

### Windows installer (recommended)

Download `KiroIPGuard-Windows-x64-Setup-v<version>.exe` from [Releases](https://github.com/liu294100/kiro-ip-guard/releases) and run it. The wizard follows the Windows display language (English or Simplified Chinese).

| Welcome | Install folder | Options |
| --- | --- | --- |
| ![Welcome](docs/images/installer-welcome.png) | ![Folder](docs/images/installer-folder.png) | ![Options](docs/images/installer-tasks.png) |

- Installs for the current user into `%LOCALAPPDATA%\Programs\Kiro IP Guard`. No administrator rights are needed, and self-update keeps working.
- **"Start automatically when I sign in" is ticked by default**: after sign-in the app waits silently in the system tray.
- A desktop shortcut is ticked by default. The Start menu gets **Kiro IP Guard** and **Kiro IP Guard Settings**.
- Uninstall from *Settings → Apps*. Uninstalling removes the autostart entry and asks whether to delete the configuration and logs in `%APPDATA%\KiroIPGuard`.

### Portable ZIP

`KiroIPGuard-Windows-x64-onefile-v<version>.zip` (Windows) and the macOS ZIP contain the single executable plus `Run`, `Settings`, `Enable-Autostart` and `Disable-Autostart` launchers.

### From source

Python 3.10 or newer (3.11+ for Codex TOML files).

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

## Start-up behaviour

| How it starts | What you see |
| --- | --- |
| Opened by hand (first start after install, desktop / Start menu shortcut) | The settings window opens, and the guard runs in the tray |
| At sign-in (`--autostart`) | Nothing: it stays silently in the tray |
| Opened again while the tray is running | Only the settings window; no second tray icon |
| Settings window already open | The open window comes to the front; no second window |

Left-click the tray icon to open the window. The tray icon shows green (compliant), red (non-compliant) or yellow (not checked yet / query failed). The tray menu has *Enable monitoring*, *Open settings…*, *Check now (refresh region cache)*, *Reload configuration*, *Open configuration folder*, *Check for updates…*, *Install update* (when one is available) and *Exit*.

## IP guard

The left menu contains **IP GUARD** (Policy & Monitor, Results, Providers, Startup & Updates) and **AI CONFIG** (ending with **Model check** when enabled). **Feedback** stays at the bottom. The header shows the monitoring state and whether autostart is on.

![Policy & Monitor](docs/images/settings-policy.png)

- The proxy state and the IP policy are combined with **AND**: even a US IP is non-compliant when the required proxy / TUN is off. Running proxy tools or listening ports alone do not count as "proxy on".
- Clash/Mihomo, V2Ray/Xray, sing-box, Shadowsocks, Hiddify, NekoRay/NekoBox, Trojan, WireGuard, WARP, Tailscale and others are recognized; unknown tools work too when the system proxy or TUN/VPN is really on.
- Policy modes: `allowlist`, `blocklist`, or `combined` (blocklist first, then allowlist – the default). Countries/regions use ISO codes; IPs and CIDR ranges can be blocked too.
- Every check (default every second) asks for the current egress IP again; only the *IP → region* result is cached (600 s).
- Guarded by default, on Windows and macOS: Kiro IDE (incl. `Kiro.app` helpers), Kiro CLI, KiroCrew (app and bundled backend), Claude Code (native, npm, and the copy inside Claude Desktop) and Claude Desktop. Plain entries match process names exactly; entries with `/`, `*` or `?` are globs on the full executable path; `cmdline:<glob>` matches node / bun command lines.
- Query failures do not terminate anything by default. `fail_closed` changes that (risk of false kills when offline).

## How the public IP is checked

![Providers – STUN](docs/images/settings-providers-stun.png)

Three sources, all geolocated with the same GeoIP data (local database first, online providers only when it has no answer). Every observed egress must be compliant.

| Source | How | Counts |
| --- | --- | --- |
| HTTPS providers | `www.cloudflare.com/cdn-cgi/trace`, `cloudflare.com/cdn-cgi/trace`, `ipinfo.io/json`, then `ip.api.skk.moe`, `ipwho.is`, `ipapi.co` – queried in parallel | Every check |
| Claude routes | `claude.ai` and `api.anthropic.com` trace: the egress Claude traffic really uses | Every check |
| STUN | `stun.cloudflare.com:3478` over UDP; through the proxy's SOCKS5 UDP relay when a system proxy is on | See STUN modes |

- **Network mode** `auto` (default): through the system proxy when one is on, otherwise direct (TUN/VPN routes still apply). `direct` and `system_proxy` are manual overrides.
- Providers are addressed by domain name, not `1.1.1.1`: that address is blocked or taken over by local devices on many networks, and proxy rules match domains.
- The Results page lists providers that did not answer, so you can remove ones your proxy rules block.
- **STUN modes**
  - **Fallback** (default): when every HTTPS provider fails, the STUN egress + GeoIP decides instead of "unknown" – so `fail_closed` does not kill Kiro just because web lookups are blocked.
  - **Always**: STUN is queried on every check; a non-compliant STUN egress also terminates Kiro. (Old configs with `stun_enabled: true` become this mode.)
  - **Off**: shown on the Results page only.
- With rule-based proxies, different STUN servers can leave through different nodes (e.g. `stun.l.google.com:19302`). In *Always* mode use only servers that share Kiro's route.
- GeoIP database: [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) `Country-without-asn.mmdb`, downloaded on first run and refreshed every 2 days by default (or every N hours / weekly / monthly). A Clash/mihomo `Country.mmdb` or any GeoLite2-compatible file also works. Online fallback: Net.Coffee.

## AI config manager

The **AI CONFIG** pages bring in kiro-setting-manager (the KiroCrew app and its `ksm` CLI): hooks, steering / rules, skills, MCP servers and agents of Kiro, Claude Code and Codex, globally and per project. The tools' own files are the source of truth.

![AI config overview](docs/images/ai-overview.png)

| Page | What it does |
| --- | --- |
| Overview | Which tools each project uses, how many items of each kind, how many problems. Double-click a project to open it |
| Projects / Global | Everything in effect, filtered by kind and tool: enable / disable, migrate legacy `.kiro.hook` files to v1, open the file |
| Problems | The same checks as `ksm doctor`: unreadable files, legacy hooks, misspelled triggers, missing scripts, `python3` on Windows, steering without `fileMatchPattern`, skills without description, plaintext secrets |
| Migrate to Kiro | See below |
| MCP Hub | Switch to the shared hub / sync / back to direct, start, stop, autostart, process memory |
| History | Every change written here, by the KiroCrew app or by `ksm`; each one can be undone |
| Scan settings | Scan folders, depth, skipped folders, extra projects, backup retention, Python for the hub |

![Projects](docs/images/ai-project.png)

| Problems | History |
| --- | --- |
| ![Problems](docs/images/ai-problems.png) | ![History](docs/images/ai-history.png) |

- Every write shows a diff first, is backed up and can be undone.
- Only config files are written: `.kiro/`, `.claude/`, `.codex/`, `.agents/`, `AGENTS.md`, `CLAUDE.md`, `.mcp.json` and the matching files in your home folder. `~/.claude.json` is read-only.
- Secrets are masked as `●●●●` in lists, diffs and details.
- The data folder `~/.kiro/crew/apps/kiro-setting-manager/data` is shared with the KiroCrew app and the `ksm` CLI (`KSM_DATA` changes it), so history and undo are the same everywhere.

## Migrate to Kiro

![Migrate to Kiro](docs/images/ai-migrate.png)

The tools do **not** need to be installed: only the config files they left on this computer are read, and they are never changed. Pick one tool or **All (tools found on this computer)**, global or a project, then scan.

| Tool | Global | Project | Migrates |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/`, `~/.claude.json` | `CLAUDE.md`, `.claude/`, `.mcp.json` | rules, skills, MCP, hooks, agents |
| OpenAI Codex | `~/.codex/`, `~/.agents/skills` | `AGENTS.override.md`, `.codex/`, `.agents/skills` | rules, skills, MCP, hooks |
| Google Antigravity | `~/.gemini/config/` (rules, skills, agents, `mcp_config.json`, `hooks.json`), `~/.gemini/AGENTS.md`, `GEMINI.md` | `GEMINI.md`, `.agents/` | rules, skills, MCP, hooks, agents |
| GitHub Copilot CLI | `~/.copilot/` (`copilot-instructions.md`, `instructions/`, `agents/`, `skills/`, `mcp-config.json`) | `.github/` (same, plus `hooks/`, `mcp.json`) | rules, skills, MCP, hooks, agents |
| DeepSeek Harness | `~/.dsh/` (`AGENTS.md`, `skills/`, dsh-mcp-client entries in `cordis.patch.yml` and `profiles/*/cordis.patch.yml`) | `.dsh/` | rules, skills, MCP |
| goose | `~/.config/goose/` (Windows `%APPDATA%\Block\goose\config`): `.goosehints`, `config.yaml` extensions | `.goosehints` | rules, MCP |
| MiMo Code | `~/.config/mimocode/` | `.mimocode/` | rules, skills, MCP, agents |
| OpenCode | `~/.config/opencode/` (`opencode.json(c)` `mcp`, `AGENTS.md`, `agent(s)/`, `skill(s)/`) | `opencode.json(c)`, `.opencode/` | rules, skills, MCP, agents |
| Pi | `~/.pi/agent/` (`AGENTS.md`, `SYSTEM.md`, `APPEND_SYSTEM.md`, `prompts/`, `skills/`, `mcp.json`) | `.pi/` | rules, prompt templates, skills, MCP |
| Custom folder | any folder in one of the layouts above | | everything |

File locations follow each tool's documentation and the [cc-switch](https://github.com/farion1231/cc-switch) user manual.

- **State**: *New*, *Same content* (skipped automatically), *Different* – click **Show diff** to compare with Kiro's version, and tick *Overwrite* only if you want to replace it.
- **Rules → `.kiro/steering/*.md`**: always-on rules become `inclusion: always`; rules for some files (Claude `paths`, Copilot `applyTo`, Antigravity `trigger: glob`) become `fileMatch`; Antigravity `model_decision` becomes `auto`; manual stays `manual`. The project's `AGENTS.md` is read by Kiro directly and is not copied. Pi prompt templates become manual rules (`#name` in chat).
- **Skills → `.kiro/skills/<name>/`**, with scripts and resources copied as-is.
- **MCP → `.kiro/settings/mcp.json`**: `command`/`args`/`env` or `url`/`headers`. OpenCode command arrays are split and `{env:NAME}` becomes `${NAME}`; goose `env_keys` become `${VAR}` references; built-in extensions, OAuth sign-in and SSE are pointed out. Global migration is MCP-Hub aware.
- **Hooks → `.kiro/hooks/<source>-*.json`** (v1) from Claude Code / Codex `hooks` and Copilot CLI `.github/hooks/*.json`. Events Kiro does not have (e.g. `Notification`, `errorOccurred`) are reported.
- **Agents → `.kiro/agents/*.md`** with name, description and prompt; fields such as `tools` and `model` are reported as not carried over.

![Diff before writing](docs/images/ai-migrate-diff.png)

## MCP Hub

![MCP Hub](docs/images/ai-mcp-hub.png)

Without the hub, every Kiro / KiroCrew session starts its own copy of every stdio MCP server. In hub mode each server runs once, starts on first use and stops when idle; all sessions share it.

- You maintain `~/.kiro/settings/all-mcp.json`; `~/.kiro/settings/mcp.json` is generated from it (servers become `http://127.0.0.1:18790/mcp/<name>`).
- Names, tools and switches (`disabled`, `autoApprove`, `disabledTools`, `timeout`) stay the same. Servers that need their own browser or working directory (e.g. playwright) stay direct.
- *Switch to hub*, *Sync* and *Back to direct* show a diff first and can be undone. The hub needs a Python with the `mcp` package (`pip install mcp`); it listens on 127.0.0.1 only.

## Model check

![Model check report for three simulated responses](docs/images/tool-model-check.png)

*This offline example uses three simulated responses. No model was queried. The result is inconclusive despite a ranked list of candidates.*

**AI CONFIG → Model check** or the tray's **Model check (ModelTrace)** opens the native [ModelTrace](https://github.com/xqy2006/ModelTrace) panel (xqy2006, MIT). No browser or API key is needed. The bundled bank works offline. Responses are neither uploaded nor saved to disk by the app.

1. Copy each prompt into a fresh conversation with the same model and reasoning effort. Prompts retain the original Chinese wording to match the reference data.
2. Paste each full response into its task and click **Analyze locally**. The report lists candidates, families and probabilities including unknown origin. Inconclusive results are not attributed. Results are for reference only.
3. **Update bank** checks manually. If app update checks are enabled, the first visit per window also checks, skipping the 24 hours following a successful check. Only [JSON data](https://xqy2006.github.io/ModelTrace/data/unified_bank.json) is downloaded. A newer bank must pass compatibility and inference checks before replacing the cache. Failed checks leave local analysis available. Engine upgrades ship with the app.

## Feedback

![Feedback](docs/images/feedback.png)

Select **Feedback** at the bottom left, review the instructions and confirm both privacy notices. **Open GitHub Issues** opens the [issue list](https://github.com/liu294100/kiro-ip-guard/issues) to search, comment or submit an issue. The app does not post or attach logs, settings or screenshots.

## Updates

![Startup & Updates](docs/images/settings-startup.png)

- The app checks [GitHub Releases](https://github.com/liu294100/kiro-ip-guard/releases) shortly after start and then every 30 minutes.
- **Automatic upgrades are silent**: no window, one notification before the new version starts.
- **Manual updates** (*Update now* on this page, or *Install update* in the tray) show a progress bar with percentage, speed and time left.
- An installed copy downloads the new `Setup.exe`, verifies its SHA-256 and upgrades in place silently (keeping the options chosen at install, such as autostart), then restarts into the tray. A portable copy replaces its executable.

## Configuration

`%APPDATA%\KiroIPGuard\config.json` on Windows, `~/Library/Application Support/KiroIPGuard/config.json` on macOS (or `--config <path>`). Saved changes are applied by the running tray app within about 2 seconds. See `config.example.json`.

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | Background monitoring |
| `policy_mode` | `combined` | `allowlist`, `blocklist` or `combined` |
| `allowed_country_codes` | `["US"]` | Allowlist (ISO 3166-1 alpha-2); empty = no allowlist |
| `blocked_country_codes` | `CN/CU/HK/IR/KP/MO/RU/SY` | Blocklist |
| `blocked_ip_networks` | `[]` | IP / CIDR blocklist, e.g. `203.0.113.0/24` |
| `clash_required` | `true` | Require a working system proxy or active TUN/VPN |
| `ip_query_network_mode` | `auto` | `auto`, `direct` or `system_proxy` |
| `providers` | Cloudflare trace ×2, ipinfo.io, SKK, ipwho.is, ipapi.co | Public-IP providers |
| `claude_route_checks_enabled` | `true` | Also check `claude.ai` / `api.anthropic.com` |
| `geo_lookup_mode` | `local` | `local` (database first) or `api` |
| `geoip_db_path` | `""` | Custom GeoLite2-compatible file; empty = managed database |
| `geoip_update_mode` | `interval` | `interval` (`geoip_update_interval_hours`, 48), `weekly` or `monthly` |
| `stun_mode` | `fallback` | `fallback`, `always` or `off` |
| `stun_servers` / `stun_active_servers` | `stun.cloudflare.com:3478` | STUN servers and the ones in use |
| `stun_socks_proxy` | `""` | SOCKS5 endpoint for STUN; empty = automatic |
| `check_interval_seconds` | `1` | Check period |
| `cache_ttl_seconds` | `600` | IP → region cache |
| `request_timeout_seconds` | `8` | Network timeout |
| `fail_closed` | `false` | Terminate Kiro when the result cannot be determined |
| `process_names` | Kiro / Kiro CLI / KiroCrew / Claude Code / Claude Desktop | Guarded processes |
| `language` | `auto` | `auto`, `zh-CN` or `en` |
| `check_updates` / `auto_install_updates` | `true` / `true` | Update checks / silent automatic upgrades |

## Command line

```powershell
KiroIPGuard.exe --check-only      # check once, terminate nothing
KiroIPGuard.exe --once            # check once and enforce the policy
KiroIPGuard.exe --settings        # open the settings window
KiroIPGuard.exe --install-update  # open settings and install the latest version with progress
KiroIPGuard.exe --install-autostart / --remove-autostart
KiroIPGuard.exe --autostart       # start silently in the tray (what sign-in uses)
```

From source use `python -m ip_guard <options>`. Exit codes: `0` compliant, `2` non-compliant, `3` undetermined.

Autostart: the installed build uses the per-user `Run` registry key (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run\KiroIPGuard`, the same entry the installer writes); source mode uses the Startup folder; macOS uses `~/Library/LaunchAgents/com.local.kiro-ip-guard.plist`.

## Build

`build_feat.cfg` in the repository root applies to Windows and macOS. Under `[features]`, `model_trace = true` is the default. Set it to `false` and rebuild to remove both entries, the local engine, NumPy and the bank from the package. An external file beside the installed app cannot re-enable the feature. Feedback remains available.

```powershell
# Windows: onefile exe → portable ZIP → Setup.exe (installs Inno Setup 6 for the current user when missing)
release.bat
# only the installer
powershell -File scripts\windows\build-installer.ps1 -InstallInnoSetup
```

```bash
# macOS
chmod +x release.sh scripts/macos/*.sh
./release.sh
```

README screenshots (`docs/images/`, Windows only) are retaken with `scripts\docs\screenshots.cmd` (`ui`, `installer` or both). The settings window runs against a demo home folder built by `scripts/docs/demo_env.py` – fake projects and documentation IPs, with skill / MCP / project names pixelated – so nothing of the machine that takes them appears. Keep the window visible for about a minute; the installer shots need `release.bat` output and install nothing. To retake just the simulated examples, run `python scripts/docs/capture_ui.py --ai-examples` for migration, diff, MCP Hub and history, or `python scripts/docs/capture_ui.py --model-check` for the offline English report.

GitHub Actions: `ci.yml` compiles and runs the unit tests on Windows and macOS. `release.yml` builds the ZIPs and `Setup.exe`, writes `SHA256SUMS` and publishes a GitHub Release when a `v*` tag matching `ip_guard.__version__` is pushed.

```bash
python -m compileall -q ip_guard tests run_guard.py
python -m unittest discover -s tests -v
```

## Privacy and permissions

- Reads local process names, TCP listeners, system proxy settings and network interfaces. It does not read proxy configs, nodes or traffic, and does not change proxy, VPN, routing or Kiro program files.
- Sends public-IP requests to the configured providers and STUN servers; sends an IP to online GeoIP providers only when the local database cannot answer (or always in `api` mode). The GeoIP database is downloaded from GitHub (jsDelivr as fallback) and verified with its SHA-256.
- AI config pages read and write only the config files listed above, always with a diff, a backup and undo.
- Terminating a process usually needs the same user; Kiro running as administrator/root needs the guard to run that way too.
- Logs are written beside the configuration, one file per day, kept 7 days and 30 MB in total.
