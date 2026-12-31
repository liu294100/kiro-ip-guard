"""Names shared by the backend, the CLI and the tests."""

from __future__ import annotations

APP_NAME = "kiro-setting-manager"
APP_TITLE = "Kiro 配置管理"
BASE = "/api/apps/" + APP_NAME

KINDS = ("hook", "steering", "skill", "mcp", "agent")
TOOLS = ("kiro", "claude", "codex")

KIND_LABEL = {"hook": "Hook", "steering": "Steering / 规则", "skill": "Skill", "mcp": "MCP", "agent": "Agent"}
TOOL_LABEL = {"kiro": "Kiro", "claude": "Claude Code", "codex": "Codex"}

# folders never walked when looking for projects
SKIP_DIRS = frozenset({
    ".git", "node_modules", "target", "build", "dist", "out", ".idea", ".vscode", ".gradle", ".mvn",
    "venv", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".tox", "vendor", "logs", "tmp-build",
})

# a folder is a project when it has one of these
PROJECT_MARKERS = (".kiro", ".claude", ".codex", ".agents", "AGENTS.md", "CLAUDE.md", ".mcp.json")

# Kiro v1 hook triggers (kiro.dev/docs/hooks/types, IDE 1.0 + CLI V3), compatibility spellings included
KIRO_TRIGGERS = frozenset({
    "SessionStart", "Stop", "UserPromptSubmit", "PreTaskExec", "PostTaskExec", "PreToolUse", "PostToolUse",
    "PostFileCreate", "PostFileSave", "PostFileDelete", "SubagentStop", "SessionEnd", "PreCompact", "PostCompact",
    "PermissionRequest", "permissionRequest", "AgentSpawn", "agentSpawn", "Manual",
})

# IDE 0.x `.kiro.hook` when.type -> v1 trigger (kiro.dev/docs/ide/whats-new-v1/hooks)
LEGACY_TRIGGER = {
    "agentSpawn": "SessionStart",
    "agentStop": "Stop",
    "promptSubmit": "UserPromptSubmit",
    "preToolUse": "PreToolUse",
    "postToolUse": "PostToolUse",
    "fileCreated": "PostFileCreate",
    "fileEdited": "PostFileSave",
    "fileDeleted": "PostFileDelete",
    "preTaskExecution": "PreTaskExec",
    "postTaskExecution": "PostTaskExec",
}

KIRO_INCLUSION = frozenset({"always", "fileMatch", "manual", "auto"})
