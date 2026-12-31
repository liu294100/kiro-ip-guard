from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ip_guard.aitools import crossmigrate as cm


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


SKILL = "---\nname: demo\ndescription: demo skill\n---\n\nDo the demo.\n"


class CrossMigrateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.home = base / "home"
        self.project = base / "proj"
        self.home.mkdir()
        self.project.mkdir()
        self._env = patch.dict(os.environ, {"APPDATA": str(self.home / "AppData" / "Roaming")})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def by_kind(self, cands: list[cm.Candidate], kind: str) -> list[cm.Candidate]:
        return [c for c in cands if c.kind == kind and not c.info_only]

    # ------------------------------------------------------------ tools

    def test_antigravity_global_rules_skills_mcp_agents(self) -> None:
        cfg = self.home / ".gemini" / "config"
        write(cfg / "AGENTS.md", "Global antigravity rule\n")
        write(cfg / "rules" / "py.md", "---\ntrigger: glob\nglobs: \"**/*.py\"\n---\nUse black.\n")
        write(cfg / "rules" / "ask.md", "---\ntrigger: model_decision\ndescription: when reviewing\n---\nReview.\n")
        write(cfg / "skills" / "demo" / "SKILL.md", SKILL)
        write(cfg / "mcp_config.json", json.dumps({"mcpServers": {
            "remote": {"serverUrl": "https://mcp.example.com/mcp", "headers": {"X-Key": "${KEY}"}},
            "local": {"command": "npx", "args": ["-y", "pkg"], "disabled": True}}}))
        write(cfg / "agents" / "reviewer.md", "---\nname: reviewer\ndescription: reviews\nmodel: x\n---\nReview code.\n")

        cands = cm.plan("antigravity", None, self.home)
        steering = {c.name: c for c in self.by_kind(cands, "steering")}
        self.assertIn("inclusion: always", steering["antigravity-global"].text)
        self.assertIn("inclusion: fileMatch", steering["antigravity-rules-py"].text)
        self.assertIn('fileMatchPattern: "**/*.py"', steering["antigravity-rules-py"].text)
        self.assertIn("inclusion: auto", steering["antigravity-rules-ask"].text)
        self.assertEqual(["demo"], [c.name for c in self.by_kind(cands, "skill")])
        mcp = {c.name: c.server for c in self.by_kind(cands, "mcp")}
        self.assertEqual("https://mcp.example.com/mcp", mcp["remote"]["url"])
        self.assertTrue(mcp["local"]["disabled"])
        agent = self.by_kind(cands, "agent")[0]
        self.assertIn('name: "reviewer"', agent.text)
        self.assertTrue(any("model" in n for n in agent.notes))

    def test_antigravity_project_uses_agents_folder(self) -> None:
        write(self.project / "AGENTS.md", "root agents\n")
        write(self.project / "GEMINI.md", "gemini rules\n")
        write(self.project / ".agents" / "rules" / "api.md", "---\ntrigger: always_on\n---\nAPI rules\n")
        write(self.project / ".agents" / "mcp_config.json", json.dumps({"mcpServers": {"x": {"command": "uvx", "args": ["x"]}}}))
        cands = cm.plan("antigravity", self.project, self.home)
        names = {c.name for c in self.by_kind(cands, "steering")}
        self.assertEqual({"antigravity-gemini-md", "antigravity-rules-api"}, names)
        self.assertTrue(any(c.info_only and c.name == "AGENTS.md" for c in cands))
        target = self.by_kind(cands, "steering")[0].target
        self.assertTrue(target.startswith(str(self.project / ".kiro" / "steering")))
        self.assertEqual(["x"], [c.name for c in self.by_kind(cands, "mcp")])

    def test_copilot_instructions_agents_hooks_mcp(self) -> None:
        write(self.project / ".github" / "copilot-instructions.md", "Repo instructions\n")
        write(self.project / ".github" / "instructions" / "ts.instructions.md",
              "---\napplyTo: \"**/*.ts,**/*.tsx\"\n---\nTS rules\n")
        write(self.project / ".github" / "agents" / "planner.agent.md", "---\ndescription: plans\ntools: [read]\n---\nPlan.\n")
        write(self.project / ".github" / "skills" / "demo" / "SKILL.md", SKILL)
        write(self.project / ".github" / "hooks" / "guard.json", json.dumps({"version": 1, "hooks": {
            "preToolUse": [{"type": "command", "bash": "./check.sh", "powershell": "./check.ps1", "timeoutSec": 15}],
            "sessionStart": [{"type": "command", "bash": "echo hi"}],
            "errorOccurred": [{"type": "command", "bash": "echo err"}]}}))
        write(self.project / ".github" / "mcp.json", json.dumps({"servers": {"gh": {"type": "http", "url": "https://api.example/mcp"}}}))

        cands = cm.plan("copilot", self.project, self.home)
        steering = {c.name: c for c in self.by_kind(cands, "steering")}
        self.assertIn("copilot-instructions", steering)
        ts = steering["copilot-instructions-ts"]
        self.assertIn("inclusion: fileMatch", ts.text)
        self.assertIn("{**/*.ts,**/*.tsx}", ts.text)
        agent = self.by_kind(cands, "agent")[0]
        self.assertEqual("planner", agent.name)
        self.assertEqual(["demo"], [c.name for c in self.by_kind(cands, "skill")])
        hook = self.by_kind(cands, "hook")[0]
        triggers = sorted(h["trigger"] for h in hook.hooks)
        self.assertEqual(["PreToolUse", "SessionStart"], triggers)
        pre = next(h for h in hook.hooks if h["trigger"] == "PreToolUse")
        self.assertEqual(15, pre["timeout"])
        self.assertTrue(any("errorOccurred" in n for n in hook.notes))
        self.assertEqual("https://api.example/mcp", self.by_kind(cands, "mcp")[0].server["url"])

    def test_copilot_global_home(self) -> None:
        base = self.home / ".copilot"
        write(base / "copilot-instructions.md", "Personal\n")
        write(base / "mcp-config.json", json.dumps({"mcpServers": {"s": {"command": "npx", "args": ["-y", "s"], "tools": ["*"]}}}))
        cands = cm.plan("copilot", None, self.home)
        self.assertEqual(["copilot-global"], [c.name for c in self.by_kind(cands, "steering")])
        server = self.by_kind(cands, "mcp")[0].server
        self.assertEqual({"command": "npx", "args": ["-y", "s"]}, server)

    def test_deepseek_harness_cordis_patch(self) -> None:
        dsh = self.home / ".dsh"
        write(dsh / "AGENTS.md", "dsh global\n")
        write(dsh / "skills" / "demo" / "SKILL.md", SKILL)
        write(dsh / "profiles" / "web" / "cordis.patch.yml", """
- id: subagent-codex
  name: '@deepseek-ai/dsh-subagent-codex'
- insert:
    - id: mcp-linear
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: linear
        transport: streamable-http
        url: https://mcp.linear.app/mcp
    - id: mcp-fs
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: fs
        transport: stdio
        command: npx
        args: ['-y', '@modelcontextprotocol/server-filesystem', '.']
        timeout: !!js 30 * 1000
    - id: oauth
      name: '@dsh-external/dsh-oauth-mcp-client'
      config:
        serverName: brand
        url: 'https://connector.example/mcp'
""")
        write(dsh / "profiles" / "desktop" / "cordis.patch.yml", """
- insert:
    - id: mcp-linear
      name: '@deepseek-ai/dsh-mcp-client'
      config: {serverName: linear, transport: streamable-http, url: https://mcp.linear.app/mcp}
""")
        cands = cm.plan("dsh", None, self.home)
        self.assertEqual(["dsh-global"], [c.name for c in self.by_kind(cands, "steering")])
        self.assertEqual(["demo"], [c.name for c in self.by_kind(cands, "skill")])
        mcp = {c.name: c for c in self.by_kind(cands, "mcp")}
        self.assertEqual({"linear", "fs", "brand"}, set(mcp))
        self.assertEqual("npx", mcp["fs"].server["command"])
        self.assertEqual("https://mcp.linear.app/mcp", mcp["linear"].server["url"])
        self.assertTrue(any("OAuth" in n for n in mcp["brand"].notes))

    def test_goose_hints_and_extensions(self) -> None:
        goose = self.home / "AppData" / "Roaming" / "Block" / "goose" / "config" if os.name == "nt" \
            else self.home / ".config" / "goose"
        write(goose / ".goosehints", "Global goose hints\n")
        write(goose / "config.yaml", """
GOOSE_PROVIDER: openai
extensions:
  developer:
    enabled: true
    name: developer
    type: builtin
  memory:
    name: Knowledge Graph Memory
    cmd: npx
    args: [-y, '@modelcontextprotocol/server-memory']
    enabled: true
    envs: {LOG: info}
    env_keys: [MEMORY_KEY]
    type: stdio
    timeout: 300
  remote:
    uri: http://localhost:8080/mcp
    enabled: false
    type: streamable_http
""")
        write(self.project / ".goosehints", "Project hints\n")
        cands = cm.plan("goose", None, self.home)
        self.assertEqual(["goose-global-hints"], [c.name for c in self.by_kind(cands, "steering")])
        mcp = {c.name: c for c in self.by_kind(cands, "mcp")}
        self.assertEqual({"memory", "remote"}, set(mcp))
        self.assertEqual("npx", mcp["memory"].server["command"])
        self.assertEqual("${MEMORY_KEY}", mcp["memory"].server["env"]["MEMORY_KEY"])
        self.assertTrue(mcp["remote"].server["disabled"])
        self.assertTrue(any(c.name == "developer" and c.info_only for c in cands))
        project = cm.plan("goose", self.project, self.home)
        self.assertEqual(["goose-hints"], [c.name for c in self.by_kind(project, "steering")])

    def test_opencode_jsonc_mcp_agents_skills(self) -> None:
        oc = self.home / ".config" / "opencode"
        write(oc / "AGENTS.md", "OpenCode global\n")
        write(oc / "opencode.jsonc", """{
  // comment
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "local-one": {"type": "local", "command": ["bunx", "mcp-a", "--x"], "environment": {"K": "{env:MY_K}"}, "enabled": true},
    "remote-one": {"type": "remote", "url": "https://r.example/mcp", "headers": {"Authorization": "Bearer {env:TOKEN_X}"}, "enabled": false},
  },
}""")
        write(oc / "agent" / "review.md", "---\ndescription: reviewer\nmode: subagent\nmodel: anthropic/x\n---\nReview!\n")
        write(oc / "skill" / "demo" / "SKILL.md", SKILL)
        cands = cm.plan("opencode", None, self.home)
        self.assertEqual(["opencode-global"], [c.name for c in self.by_kind(cands, "steering")])
        mcp = {c.name: c.server for c in self.by_kind(cands, "mcp")}
        self.assertEqual({"command": "bunx", "args": ["mcp-a", "--x"], "env": {"K": "${MY_K}"}}, mcp["local-one"])
        self.assertEqual("Bearer ${TOKEN_X}", mcp["remote-one"]["headers"]["Authorization"])
        self.assertTrue(mcp["remote-one"]["disabled"])
        agent = self.by_kind(cands, "agent")[0]
        self.assertEqual("review", agent.name)
        self.assertTrue(any("subagent" in n for n in agent.notes))
        self.assertEqual(["demo"], [c.name for c in self.by_kind(cands, "skill")])

    def test_mimo_code_project(self) -> None:
        write(self.project / ".mimocode" / "mimocode.json", json.dumps({"mcp": {"servers": {
            "m": {"type": "local", "command": ["uvx", "m-server"]}}}}))
        write(self.project / ".mimocode" / "skills" / "demo" / "SKILL.md", SKILL)
        cands = cm.plan("mimo", self.project, self.home)
        self.assertEqual({"command": "uvx", "args": ["m-server"]}, self.by_kind(cands, "mcp")[0].server)
        self.assertEqual(["demo"], [c.name for c in self.by_kind(cands, "skill")])

    def test_pi_agent_dir(self) -> None:
        pi = self.home / ".pi" / "agent"
        write(pi / "AGENTS.md", "Pi global\n")
        write(pi / "APPEND_SYSTEM.md", "Extra system\n")
        write(pi / "prompts" / "review.md", "Review $1 carefully\n")
        write(pi / "skills" / "demo" / "SKILL.md", SKILL)
        write(pi / "mcp.json", json.dumps({"mcpServers": {"p": {"command": "npx", "args": ["p"], "enabled": False}}}))
        cands = cm.plan("pi", None, self.home)
        steering = {c.name: c for c in self.by_kind(cands, "steering")}
        self.assertEqual({"pi-global", "pi-global-append-system", "pi-prompt-review"}, set(steering))
        self.assertIn("inclusion: manual", steering["pi-prompt-review"].text)
        self.assertTrue(self.by_kind(cands, "mcp")[0].server["disabled"])
        self.assertEqual(["demo"], [c.name for c in self.by_kind(cands, "skill")])

    def test_claude_and_codex_still_work(self) -> None:
        write(self.project / "CLAUDE.md", "---\npaths: [\"src/**\"]\n---\nClaude rules\n")
        write(self.project / ".claude" / "settings.json", json.dumps({"hooks": {"PostToolUse": [
            {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "npm run lint"}]}]}}))
        write(self.project / ".codex" / "config.toml", '[mcp_servers.fetch]\ncommand = "uvx"\nargs = ["mcp-server-fetch"]\n')
        claude = cm.plan("claude", self.project, self.home)
        rule = self.by_kind(claude, "steering")[0]
        self.assertIn("inclusion: fileMatch", rule.text)
        hook = self.by_kind(claude, "hook")[0]
        self.assertEqual("Edit|Write", hook.hooks[0]["matcher"])
        codex = cm.plan("codex", self.project, self.home)
        self.assertEqual("uvx", self.by_kind(codex, "mcp")[0].server["command"])

    # ------------------------------------------------------------ all / detect / changes

    def test_detect_and_all_sources_dedupe(self) -> None:
        write(self.project / ".mcp.json", json.dumps({"mcpServers": {"same": {"command": "npx", "args": ["a"]}}}))
        write(self.project / ".github" / "mcp.json", json.dumps({"mcpServers": {"same": {"command": "npx", "args": ["a"]}}}))
        write(self.project / ".pi" / "APPEND_SYSTEM.md", "pi\n")
        found = cm.detect(self.project, self.home)
        self.assertTrue(found["claude"] and found["copilot"] and found["pi"])
        self.assertFalse(found["goose"])
        cands = cm.plan(cm.ALL_SOURCES, self.project, self.home)
        self.assertEqual(1, len([c for c in cands if c.kind == "mcp" and c.name == "same"]))
        self.assertTrue(any(c.tool == "pi" for c in cands))

    def test_changes_for_project_writes_kiro_files(self) -> None:
        write(self.project / ".opencode" / "agents" / "a.md", "---\ndescription: d\n---\nbody\n")
        write(self.project / "opencode.json", json.dumps({"mcp": {"x": {"type": "local", "command": ["uvx", "x"]}}}))
        write(self.project / ".github" / "hooks" / "h.json", json.dumps({"version": 1, "hooks": {
            "postToolUse": [{"type": "command", "bash": "echo ok"}]}}))
        cands = cm.plan("opencode", self.project, self.home) + cm.plan("copilot", self.project, self.home)
        changes, copies, _notes = cm.changes_for(cands, self.project, self.home)
        paths = {Path(c.path).relative_to(self.project).as_posix(): c for c in changes}
        self.assertIn(".kiro/agents/a.md", paths)
        self.assertIn(".kiro/settings/mcp.json", paths)
        self.assertIn(".kiro/hooks/copilot-h.json", paths)
        mcp = json.loads(paths[".kiro/settings/mcp.json"].text)
        self.assertEqual({"command": "uvx", "args": ["x"]}, mcp["mcpServers"]["x"])
        hooks = json.loads(paths[".kiro/hooks/copilot-h.json"].text)
        self.assertEqual("v1", hooks["version"])
        self.assertEqual("PostToolUse", hooks["hooks"][0]["trigger"])
        self.assertEqual([], copies)

    def test_existing_targets_are_skipped_unless_overwrite(self) -> None:
        write(self.project / ".pi" / "SYSTEM.md", "system\n")
        write(self.project / ".kiro" / "steering" / "pi-project-system.md", "already\n")
        cands = cm.plan("pi", self.project, self.home)
        self.assertTrue(cands[0].exists)
        for language, skipped in (("zh-CN", "跳过"), ("en", "Skipped")):
            with self.subTest(language=language), patch.object(cm, "_LANG", language):
                changes, _c, notes = cm.changes_for(cands, self.project, self.home)
                self.assertEqual([], changes)
                self.assertTrue(any(skipped in n for n in notes), notes)
        changes, _c, _n = cm.changes_for(cands, self.project, self.home, overwrite=True)
        self.assertEqual(1, len(changes))

    def test_jsonc_and_yaml_helpers(self) -> None:
        self.assertEqual({"a": "x//y", "b": [1]}, json.loads(cm.strip_jsonc('{"a": "x//y", /* c */ "b": [1,],}')))
        self.assertEqual([{"v": "1 + 1"}], cm.load_yaml("- v: !!js 1 + 1\n"))


if __name__ == "__main__":
    unittest.main()
