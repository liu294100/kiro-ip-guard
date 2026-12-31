r"""Demo environment for the README screenshots: a fake home folder, %APPDATA% and three sample projects.

Everything here is made up (documentation IP ranges, sample names), so screenshots never show the real
user name, IPs, projects, skills or MCP servers of the machine that takes them.

    python scripts/docs/demo_env.py [target]      # default: build/docs-demo (recreated each time)

capture_ui.py builds it automatically; tests/test_docs_demo.py checks it still matches what the
AI config pages and "Migrate to Kiro" expect.
"""

from __future__ import annotations

import json
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TARGET = ROOT / "build" / "docs-demo"
PROJECTS = ("web-shop", "payments-api", "mobile-app")


def _skill(name: str, description: str) -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\nSteps for {description.lower()}.\n"


def _json(data: object) -> str:
    return json.dumps(data, indent=2) + "\n"


def files() -> dict[str, str]:
    """Relative path -> content. home/ is the fake user folder, projects/ the scan root."""
    f: dict[str, str] = {}
    # ---- Kiro (global)
    f["home/.kiro/settings/mcp.json"] = _json({"mcpServers": {
        "filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "~/work"]},
        "fetch": {"command": "uvx", "args": ["mcp-server-fetch"]},
        "github": {"url": "https://api.githubcopilot.com/mcp/", "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"}},
        "playwright": {"command": "npx", "args": ["@playwright/mcp@latest"], "disabled": True},
    }})
    f["home/.kiro/steering/team-style.md"] = "---\ninclusion: always\n---\n\nUse clear names and small functions.\n"
    f["home/.kiro/skills/release-notes/SKILL.md"] = _skill("release-notes", "Write release notes")
    f["home/.kiro/hooks/format-on-save.json"] = _json({"version": "v1", "hooks": [
        {"name": "format-on-save", "trigger": "PostFileSave", "matcher": "\\.py$",
         "action": {"type": "command", "command": "ruff format ."}}]})
    # differs from Claude's reviewer, so the migration page shows "Different" and a diff
    f["home/.kiro/agents/reviewer.md"] = '---\nname: "reviewer"\n---\n\nOlder reviewer prompt.\n'
    # ---- Claude Code
    f["home/.claude/CLAUDE.md"] = "Prefer TypeScript strict mode. Write tests first.\n"
    f["home/.claude/skills/code-review/SKILL.md"] = _skill("code-review", "Review a pull request")
    f["home/.claude/skills/release-notes/SKILL.md"] = _skill("release-notes", "Write release notes")  # same as Kiro's
    f["home/.claude/settings.json"] = _json({"hooks": {"PostToolUse": [
        {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "npm run lint"}]}]}})
    f["home/.claude.json"] = _json({"mcpServers": {"context7": {"command": "npx", "args": ["-y", "@upstash/context7-mcp"]}}})
    f["home/.claude/agents/reviewer.md"] = ("---\nname: reviewer\ndescription: Reviews diffs for bugs\ntools: Read, Grep\n---\n\n"
                                            "Review the diff and list real bugs only.\n")
    # ---- OpenAI Codex
    f["home/.codex/AGENTS.md"] = "Run the test suite before you finish.\n"
    f["home/.codex/config.toml"] = ('[mcp_servers.fetch]\ncommand = "uvx"\nargs = ["mcp-server-fetch"]\n\n'
                                    '[mcp_servers.sentry]\nurl = "https://mcp.sentry.dev/mcp"\nbearer_token_env_var = "SENTRY_TOKEN"\n')
    # ---- GitHub Copilot CLI
    f["home/.copilot/copilot-instructions.md"] = "Answer briefly. Show commands for PowerShell and bash.\n"
    f["home/.copilot/mcp-config.json"] = _json({"mcpServers": {
        "azure": {"command": "npx", "args": ["-y", "@azure/mcp@latest", "server", "start"], "tools": ["*"]}}})
    # ---- DeepSeek Harness
    f["home/.dsh/AGENTS.md"] = "Explain the plan before editing files.\n"
    f["home/.dsh/profiles/web/cordis.patch.yml"] = (
        "- insert:\n    - id: mcp-linear\n      name: '@deepseek-ai/dsh-mcp-client'\n      config:\n"
        "        serverName: linear\n        transport: streamable-http\n        url: https://mcp.linear.app/mcp\n")
    # ---- Pi
    f["home/.pi/agent/prompts/review.md"] = "Review $1 and list risky changes.\n"
    f["home/.pi/agent/APPEND_SYSTEM.md"] = "Keep answers under 200 words.\n"
    # ---- projects
    f["projects/web-shop/AGENTS.md"] = "# web-shop\n\nNext.js storefront. Run `pnpm test` before committing.\n"
    f["projects/web-shop/CLAUDE.md"] = '---\npaths: ["src/**/*.tsx"]\n---\n\nUse server components by default.\n'
    f["projects/web-shop/.kiro/steering/api-conventions.md"] = (
        '---\ninclusion: fileMatch\nfileMatchPattern: "src/api/**"\n---\n\nReturn typed errors.\n')
    f["projects/web-shop/.claude/settings.json"] = _json({"hooks": {"Stop": [
        {"hooks": [{"type": "command", "command": "pnpm test --silent"}]}]}})
    f["projects/web-shop/.mcp.json"] = _json({"mcpServers": {"stripe": {
        "command": "npx", "args": ["-y", "@stripe/mcp", "--tools=all"], "env": {"STRIPE_SECRET_KEY": "${STRIPE_SECRET_KEY}"}}}})
    f["projects/payments-api/AGENTS.md"] = "# payments-api\n\nGo service. Never log card numbers.\n"
    f["projects/payments-api/.kiro/hooks/check-secrets.kiro.hook"] = _json({
        "enabled": True, "name": "check-secrets", "description": "Scan for secrets", "version": "1",
        "when": {"type": "fileEdited", "patterns": ["**/*.go"]},
        "then": {"type": "askAgent", "prompt": "Check the edited file for hard-coded secrets."}})
    f["projects/payments-api/.github/copilot-instructions.md"] = "Use table-driven tests.\n"
    f["projects/payments-api/.github/instructions/sql.instructions.md"] = (
        '---\napplyTo: "**/*.sql"\n---\n\nAlways use parameterized queries.\n')
    f["projects/payments-api/.github/hooks/guard.json"] = _json({"version": 1, "hooks": {"preToolUse": [
        {"type": "command", "bash": "./scripts/guard.sh", "powershell": "./scripts/guard.ps1", "timeoutSec": 15}]}})
    f["projects/payments-api/opencode.json"] = _json({"$schema": "https://opencode.ai/config.json", "mcp": {
        "postgres": {"type": "local", "command": ["npx", "-y", "@modelcontextprotocol/server-postgres", "{env:DATABASE_URL}"]}}})
    f["projects/mobile-app/GEMINI.md"] = "Flutter app. Use Riverpod for state.\n"
    f["projects/mobile-app/.agents/rules/widgets.md"] = (
        '---\ntrigger: glob\nglobs: "lib/**/*.dart"\n---\n\nKeep widgets under 150 lines.\n')
    f["projects/mobile-app/.agents/skills/release-build/SKILL.md"] = _skill("release-build", "Build a signed release")
    f["projects/mobile-app/.codex/config.toml"] = '[mcp_servers.figma]\nurl = "https://mcp.figma.com/mcp"\n'
    return f


def model_answers() -> list[str]:
    rng = random.Random(66)
    return [" ".join(str(rng.randint(1, 355)) for _ in range(320)) for _ in range(3)]


def hub_view() -> dict:
    """The real Hub can live outside the demo home and respond on the same port."""
    rows = [
        ("files", True, "running", 12, 48, "", "npx -y @modelcontextprotocol/server-filesystem ~/work"),
        ("fetch", True, "running", 1, 27, "", "uvx mcp-server-fetch"),
        ("docs", True, "running", 2, 16, "", "npx -y @upstash/context7-mcp"),
        ("git", True, "stopped", 12, 9, "", "uvx mcp-server-git"),
        ("time", True, "running", 2, 5, "", "uvx mcp-server-time"),
        ("notes", True, "", 0, 0, "", "npx -y @modelcontextprotocol/server-memory"),
        ("issues", False, "", 0, 0, "HTTP server", "https://issues.example.com/mcp"),
        ("browser", False, "", 0, 0, "Separate browser per session", "npx @playwright/mcp@latest"),
    ]
    return {
        "active": True, "has_all": True, "hub": {"status": "running"}, "port": 18790, "autostart": True,
        "python": "python.exe", "script": "hub.py",
        "servers": [dict(name=name, served=served, state=state, tools=tools, calls=calls,
                         direct_reason=note, command=command)
                    for name, served, state, tools, calls, note, command in rows],
    }


def history() -> dict:
    rows = [
        ("10:42:16", "Migrate 3 items from Claude Code to Kiro", "create", ["steering/claude-global.md", "hooks/claude-settings.json", "agents/reviewer.md"]),
        ("10:36:02", "Sync MCP Hub configuration", "edit", ["settings/all-mcp.json", "settings/mcp.json"]),
        ("10:28:45", "Enable the format-on-save hook", "edit", ["hooks/format-on-save.json"]),
        ("10:21:08", "Update project coding rules", "edit", ["steering/team-style.md"]),
        ("10:14:32", "Migrate 1 skill from Claude Code to Kiro", "create", ["skills/code-review/SKILL.md"]),
        ("10:08:25", "Switch MCP servers to Hub mode", "edit", ["settings/all-mcp.json", "settings/mcp.json"]),
        ("09:52:11", "Disable the format-on-save hook", "edit", ["hooks/format-on-save.json"]),
        ("09:46:03", "Migrate 1 rule from OpenAI Codex to Kiro", "create", ["steering/codex-global.md"]),
    ]
    return {"changes": [
        {"id": str(i), "at": "2026-12-18 " + stamp, "label": label, "undone": stamp == "09:52:11",
         "files": [{"op": op, "path": "~/.kiro/" + path} for path in paths]}
        for i, (stamp, label, op, paths) in enumerate(rows)
    ]}


def paths(target: Path) -> dict[str, Path]:
    return {"home": target / "home", "appdata": target / "appdata", "localappdata": target / "localappdata",
            "ksm": target / "ksm", "projects": target / "projects"}


def build(target: Path = DEFAULT_TARGET, geoip_from: Path | None = None) -> dict[str, Path]:
    """(Re)create the demo environment. geoip_from: a folder with *.mmdb to copy (the real GeoIP database),
    so the Results page shows an available local database; without it the page says it is missing."""
    target = Path(target).resolve()
    if target.exists():
        shutil.rmtree(target)
    p = paths(target)
    for rel, text in files().items():
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8", newline="\n")
    app = p["appdata"] / "KiroIPGuard"
    app.mkdir(parents=True, exist_ok=True)
    p["localappdata"].mkdir(parents=True, exist_ok=True)
    if geoip_from is not None and Path(geoip_from).is_dir():
        for db in Path(geoip_from).glob("*.mmdb"):
            shutil.copy2(db, app / db.name)
        for meta in Path(geoip_from).glob("*.mmdb.json"):
            shutil.copy2(meta, app / meta.name)
    p["ksm"].mkdir(parents=True, exist_ok=True)
    (p["ksm"] / "settings.json").write_text(json.dumps({
        "roots": [str(p["projects"])], "depth": 2, "exclude": [], "extra": [], "keep_days": 30, "hub_python": "",
    }, indent=2), encoding="utf-8")
    return p


if __name__ == "__main__":
    out = build(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_TARGET)
    print("Demo environment:", out["home"].parent)
