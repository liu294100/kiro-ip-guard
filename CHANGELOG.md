# Changelog
## v1.9.1
- Fixed release tests that assumed a Chinese system language. Policy, proxy, STUN and migration checks now specify the language they verify. The Windows proxy test also runs on systems without a Windows registry.
- Autostart tests now compare resolved executable paths, including when temporary folders use Windows short names or macOS symlinks.
- Replaced blank History, MCP Hub, migration and diff screenshots with examples from a simulated workspace. The English ModelTrace screenshot shows an offline report for three synthetic responses.

## v1.9.0
### Windows installer (Setup.exe)
- New `KiroIPGuard-Windows-x64-Setup-v1.9.0.exe`: English and Simplified Chinese (picked from the system language), dark wizard, installs for the current user without administrator rights; self-update keeps working.
- **"Start automatically when I sign in" is ticked by default**: after sign-in the app waits silently in the system tray. A desktop shortcut is offered too.
- Start menu entries **Kiro IP Guard** and **Kiro IP Guard Settings**. Uninstalling closes the app, removes autostart and asks whether to delete the configuration and logs.
- `release.bat` builds the installer as step 3 (and installs Inno Setup 6 for the current user when it is missing). GitHub Releases publish the installer, and `SHA256SUMS` covers it.

### Start-up
- Opening the app by hand (first start after install, a shortcut) shows the window and guards from the tray; autostart (`--autostart`) stays silently in the tray.
- Opening the app while the tray is running shows only the window, never a second tray icon. Left-click the tray icon to open the window.
- Only one settings window at a time: opening it again brings the open one to the front.
- The packaged build's autostart now uses the per-user `Run` registry key (the same entry the installer writes), so no console window flashes at sign-in. The Startup-folder script of older versions is removed automatically.

### New interface
- Dark neon theme, Microsoft YaHei UI / PingFang SC fonts for Chinese, animated gradient header with status lamps, dark title bar on Windows 10/11.
- The scrollable menu groups **IP GUARD** and **AI CONFIG** above a fixed **Feedback** entry. Checkboxes show a tick instead of an X.
- Feedback explains how to report issues and request features in Chinese and English. After two privacy confirmations, the button opens the GitHub issue list. No data is posted automatically.
- Every page, including the AI config pages and their notes, is available in English and Chinese.
- The language follows the system by default (`language: auto`). On Windows the display language is read with `GetUserDefaultUILanguage` instead of the regional format, so English Windows with a Chinese region shows English; macOS uses the first preferred language. The installer also picks its language from the Windows display language.

### AI config manager (kiro-setting-manager built in)
- Overview, Projects, Global, Problems, MCP Hub, History and Scan settings: view, enable / disable and check the hooks, steering / rules, skills, MCP servers and agents of Kiro, Claude Code and Codex, and migrate legacy `.kiro.hook` files to v1.
- Shares `~/.kiro/crew/apps/kiro-setting-manager/data` with the KiroCrew app and the `ksm` CLI, so history and undo are the same everywhere. Every write shows a diff first, is backed up and can be undone.
- macOS builds now include the MCP Hub script.

### Migrate to Kiro
- Sources: Claude Code, OpenAI Codex, Google Antigravity, GitHub Copilot CLI, DeepSeek Harness, goose, MiMo Code, OpenCode, Pi and any folder; **All** scans every tool found on this computer. The tools need not be installed: only their config files are read, never changed.
- Rules / prompts, skills, MCP servers, hooks and agents are converted into the project's `.kiro/` or the global `~/.kiro/`. How a rule applies is kept: Claude `paths`, Copilot `applyTo` and Antigravity `trigger: glob` become `fileMatch`, `model_decision` becomes `auto`, `manual` stays manual; Pi prompt templates become manual rules.
- MCP formats: `mcpServers` / `servers` JSON, Codex TOML, OpenCode / MiMo Code `mcp` (local / remote, JSONC and `{env:NAME}`), goose `config.yaml` extensions, DeepSeek Harness dsh-mcp-client entries in `cordis.patch.yml`. Global migration is MCP-Hub aware.
- Hooks from Claude Code / Codex and Copilot CLI `.github/hooks/*.json` (bash or powershell, whichever fits this system).
- Items Kiro already has are marked **Same content** (skipped) or **Different** (**Show diff** compares both; overwrite is optional). Tool names, environment variables, OAuth sign-in and the like are pointed out one by one. File locations follow each tool's documentation and the cc-switch (farion1231/cc-switch) user manual.

### Model check (ModelTrace)
- **AI CONFIG → Model check** and the tray shortcut now run [ModelTrace](https://github.com/xqy2006/ModelTrace) (MIT, by xqy2006) in the settings window. Three responses are analyzed locally using a bundled fingerprint bank with validated JSON updates. No browser, API key or answer upload.
- Windows and macOS builds read `build_feat.cfg`. Set `model_trace = false` to omit both entry points, the engine, NumPy and the bank. Enabled by default.

### IP checks
- Default providers are now `www.cloudflare.com/cdn-cgi/trace`, `cloudflare.com/cdn-cgi/trace` and `ipinfo.io/json`, followed by the previous three. `1.1.1.1` is not used: many networks block it or local devices take it over. Configs still holding the old default list get the new one.
- The Results page lists providers that did not answer.
- STUN has three modes: **Fallback** (new default) – when every HTTPS provider fails, the STUN egress + GeoIP (local database first, online providers next) decides instead of "unknown"; **Always** – queried on every check (configs that had "STUN takes part in the policy" ticked become this mode); **Off** – shown on the Results page only.

### Updates
- Automatic upgrades are now **silent**: no window, one notification before the new version starts.
- Manual updates (Settings → **Update now**, tray → **Install update**) show **percentage**, speed and time left.
- A copy installed with Setup.exe downloads the new Setup.exe, verifies its SHA-256 and upgrades in place silently, so the Windows app list, shortcuts, uninstaller and autostart stay in step; it then restarts into the tray. A portable copy still replaces its executable.

### Docs and CI
- README (English and Chinese) rewritten with screenshots of the English interface for the installer, IP checks, STUN, AI config, migration, MCP Hub and updates (`docs/images/`, demo data, skill / MCP / project names pixelated).
- `scripts\docs\screenshots.cmd` retakes the settings-window and installer screenshots; the demo environment comes from `scripts/docs/demo_env.py`.
- CI and release workflows run the unit tests again.

## v1.8.4
### Fix: v1.8.3 crashed on start
- v1.8.3 stopped right after launch with `ValueError: <bound method TrayApplication._open_settings ...>`. The tray menu library (pystray) only accepts menu handlers with up to two parameters, and the **Open settings…** handler had gained a third one. The handler is back to two parameters; the update window is opened through a separate helper.
- Because v1.8.3 could not start, it could not update itself either. Install v1.8.4 manually from the Releases page if you are on v1.8.3.
- When an automatic update finds the settings window already open, it now asks you to click **Update now** there instead of replacing the program behind the open window.
- New test: every tray menu handler must have at most two parameters, so this cannot ship again.

## v1.8.3
### Update button and progress bar
- Settings → Startup and updates has a new **Update now** button next to **Check for updates**. After a check finds a new version, the button installs it directly from the settings window.
- Installing shows a progress bar with percentage, downloaded / total MB, speed and estimated time left, then the verify and install stages. The window cannot be closed while an update is installing, and a failed update can be retried.
- Automatic updates and the tray menu's **Install update** now open the same window and show the same progress, instead of installing silently in the background. If the window cannot be opened, the previous silent install is used.
- When the installation finishes, the window closes and the tray restarts into the new version.
- New command-line option `--install-update` opens the settings window and installs the latest version with progress.

## v1.8.2
### Automatic update fixes
- The first update check now runs about 20 seconds after start, and then every 30 minutes (was every 2 hours). A newly published release reaches running installs much sooner.
- A failed check (offline, GitHub connection reset, release assets not uploaded yet) is retried after 10 minutes instead of waiting a full cycle.
- When an update is installed, an open settings window is closed before the app restarts. Previously the settings window kept running from the old executable, so it still showed the old version and options after the update.
- Closing the settings window during an update no longer reloads the configuration into the process that is shutting down.
- Exiting from the tray menu also closes an open settings window.

## v1.8.1
### Configurable GeoIP update schedule
- The managed `Country-without-asn.mmdb` is now refreshed every 2 days by default (was 7 days).
- New settings under Settings → Providers → **Update schedule**: every N hours (`geoip_update_mode: "interval"`, `geoip_update_interval_hours`, 1–8760), weekly on a weekday and time (`"weekly"`, `geoip_update_weekday` 1 = Monday … 7 = Sunday, `geoip_update_time` `HH:MM` local time), or monthly on the Nth weekday (`"monthly"`, `geoip_update_week_of_month` 1–4, 5 = last).
- A scheduled run that was missed while the computer was off happens on the next check. Failed downloads are still retried after 1 hour.
- The settings window shows the schedule and the next update time. Custom `geoip_db_path` files are still never updated.

## v1.8.0
### KiroCrew and Claude Code guarded by default
- The default `process_names` now covers, on both Windows and macOS: Kiro IDE (incl. macOS `Kiro.app` helper processes), Kiro CLI (`kiro-cli`, `kiro-cli-chat`, `kiro-cli-term`, everything under `%LOCALAPPDATA%\Kiro-Cli`), KiroCrew (app and bundled backend under `Program Files\KiroCrew` / `KiroCrew.app`), Claude Code (native installer `~/.local/bin/claude` + `~/.local/share/claude/versions`, older `~/.claude/local` / `~/.claude/bin`, the copy bundled by Claude Desktop, and npm installs running under node), and Claude Desktop (`%LOCALAPPDATA%\AnthropicClaude`, MSIX `WindowsApps\Claude_*`, `Claude.app`).
- `process_names` entries that contain `/`, `*` or `?` are glob patterns matched against the full executable path (case-insensitive, `/` separators). Plain entries keep exact name matching. The guard never matches its own executable.
- `cmdline:<glob>` entries match the command line of `node` / `bun` processes only (used for `@anthropic-ai/claude-code`).
- `config_version` is now 3. A saved list that still equals the old Kiro-only default is upgraded automatically; customized lists are kept.

### Local GeoIP database first
- New setting `geo_lookup_mode` (Settings → Providers → Region lookup). The default is `local`: the region of each egress IP is read from a local mmdb file, and the online GeoIP providers are called only when the file is missing or has no record. `api` keeps the previous online-only behavior.
- The default database is `Country-without-asn.mmdb` from [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip). It is downloaded in the background to the configuration folder on first use, verified with its SHA-256 file, and refreshed every 7 days. Failed downloads are retried after 1 hour; until then the online providers are used.
- `geoip_db_path` can point at any GeoLite2/GeoIP2 Country compatible file, such as the `Country.mmdb` from Clash or mihomo. Custom files are never downloaded or overwritten.
- The Providers tab is now scrollable and shows the database status, with **Choose file...**, **Restore default location**, and **Update local database** buttons. A custom path is checked when saving and must point at an existing file.
- The Results tab shows the region reported by each IP provider and the GeoIP region side by side, plus where the GeoIP region came from (local database or online API). A summary line shows the lookup mode and database status, and IPs whose two regions differ are listed after a test.
### STUN egress check
- New STUN (RFC 5389) client with no extra dependencies. The route is chosen automatically: when a system proxy is active, requests go through the proxy's SOCKS5 UDP relay (Clash/mihomo mixed ports support this); otherwise they are sent as plain UDP, and TUN rules still apply. The SOCKS5 port is chosen the same way the HTTPS checks detect proxies. The app tries the system proxy port first, then the ports on the common-port list (`clash_proxy_ports`) that detected proxy tools are listening on. It uses the first port that accepts SOCKS5 UDP and remembers it for the next check. So v2rayN works even when its system proxy points at the HTTP-only port 10809. `stun_socks_proxy` sets a port manually.
- Default server: `stun.cloudflare.com:3478`. Add more in `stun_servers` and choose any number of them as active (`stun_active_servers`). Settings → Providers shows a selectable list.
- `stun_enabled` is off by default. When on, every active STUN egress must pass the IP policy as well. If all STUN servers fail, the status is unknown and `fail_closed` decides.
- The Results tab has a new **Method** column (HTTPS direct, HTTPS system proxy, STUN UDP direct, or STUN via SOCKS5). It always shows the STUN rows, marked display only while STUN is off, and failed servers with their error.
- Fixed: the region from `ip.api.skk.moe` could be read from its coordinate field `loc`. Only two-letter ISO codes are accepted now.
- New dependency: `maxminddb`.

## v1.6.0

### Automatic log cleanup

- Logs are now written to one file per day, for example `kiro-ip-guard-2026-10-31.log`. Files are never renamed, so the tray and settings processes can write to them at the same time without the Windows rollover errors that previously stopped old logs from being removed.
- A daily file that reaches 5 MB continues in `-1.log`, `-2.log`, and so on.
- Logs older than 7 days are deleted automatically. When all logs together exceed 30 MB, the oldest files are deleted first.
- Cleanup runs at startup, when the date changes, and every 10 minutes.
- Old `kiro-ip-guard.log` and `.log.1`–`.log.3` files from earlier versions are removed automatically.
- A check result is logged only when it changes. An unchanged result is repeated once every 10 minutes to show the guard is still running. This removes most of the log volume caused by the default 1-second check interval.
- Logs stay in the configuration folder.

### One-click and automatic updates

- When a new version is found, the tray menu shows **Install update vX (restarts automatically)**. The app:
  1. Downloads the package for your platform and the `SHA256SUMS` file from the GitHub Release.
  2. Verifies the SHA-256 checksum and stops if it does not match.
  3. Replaces the running build. On Windows, the running `KiroIPGuard.exe` is renamed to `.exe.old` and the new executable is put in its place. On macOS, the package is extracted with `ditto` so signatures and permissions are kept, and the `.app` bundle is replaced the same way.
  4. Starts the new version with the same arguments and exits. The new version removes the `.old` backup after the previous process has exited.
- If installation fails, the original files are restored and a notification links you to the manual download.
- New option in **Settings → Startup & Updates**: **Automatically download, verify, install and restart when an update is found**. It is on by default, so the background check (at startup and every 2 hours) installs new versions without asking. Turn it off to be notified and install from the tray menu instead.
- **Check for updates** in the settings window points you to the tray menu, because the tray process owns the running executable and performs the replacement.
- Automatic installation is not available when running from source, when the app folder is not writable (such as `Program Files`), when macOS runs the app from a temporary read-only location, or when no package exists for your platform (macOS packages are currently built for Apple Silicon only). In these cases the tray menu opens the download page instead.

### Build

- The macOS release package is now built on the `macos-26` runner because GitHub is retiring `macos-14`.

### Upgrade note

Self-update starts working from this version. Users on v1.5.2 or earlier need to install v1.6.0 manually once; later updates can then be installed with one click or automatically.
