# Changelog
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
