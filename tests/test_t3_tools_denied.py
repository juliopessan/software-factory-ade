"""As ferramentas do MCP `t3-code` que criam ou comandam agentes ficam negadas: agente so nasce pelo chief-of-staff."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "mcp__t3-code__"

DENIED = {
    # criam agente, thread ou execucao
    "delegate_task", "create_threads", "t3_thread_launch", "schedule_task", "run_scheduled_task_now",
    "write_pull_request_guides",
    # mandam mensagem, respondem no lugar da pessoa ou acordam agente
    "t3_thread_send", "t3_thread_send_attachments", "t3_queue", "t3_pending_request", "watch_pull_request",
    # param, reconfiguram ou movem agente
    "task_cancel", "delete_scheduled_task", "t3_workflow_stop", "t3_thread_interrupt", "t3_thread_configure",
    "t3_thread_transfer",
    # tiram a sessao do checkout onde o quadro existe (defaultThreadEnvMode = local)
    "t3_worktree_handoff", "t3_project_update", "t3_environment_preferences_update",
}

ALLOWED = {
    # leitura e espera
    "orchestrator_capabilities", "task_status", "list_scheduled_tasks", "t3_background_wait", "t3_thread_list",
    "t3_thread_read", "t3_thread_search", "t3_thread_wait", "t3_environment_read", "t3_environment_links",
    "t3_project_list", "t3_project_read", "t3_worktree_list", "t3_worktree_status", "list_thread_pull_requests",
    "read_pull_request_guide",
    # organizam a interface ou pedem algo a pessoa, sem iniciar nem dirigir agente
    "t3_thread_organize", "t3_thread_update", "link_pull_request", "link_pull_requests", "unlink_pull_request",
    "unlink_pull_requests", "unwatch_pull_request", "request_secret", "t3_attachment_prepare_upload",
    "t3_attachment_discard", "t3_project_create", "t3_project_clone", "t3_project_delete", "t3_environment_link",
    "t3_environment_unlink",
    # navegador, dispositivo e HTML
    "html_preview", "html_render", "device_list", "device_open", "device_close", "device_screenshot",
    "preview_act", "preview_dialog", "preview_evaluate", "preview_navigate", "preview_open", "preview_recording_start",
    "preview_recording_stop", "preview_resize", "preview_set_appearance", "preview_snapshot", "preview_status",
    "preview_wait_for", "t3_preview_list", "t3_preview_close",
}

# ferramentas declaradas por constante, e nao por texto, em tools.ts
CONSTANTS = {"HTML_RENDER_TOOL_NAME": "html_render"}


def t3_tools():
    names = set()
    for f in (ROOT / "apps/server/src/mcp/toolkits").glob("*/tools.ts"):
        for literal, const in re.findall(r'Tool\.make\(\s*(?:"([^"]+)"|(\w+))', f.read_text(encoding="utf-8")):
            names.add(literal or CONSTANTS.get(const, f"constante desconhecida: {const}"))
    return names


class TestT3ToolsDenied(unittest.TestCase):
    def setUp(self):
        self.permissions = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["permissions"]

    def test_tools_that_create_or_command_agents_are_denied(self):
        missing = sorted(t for t in DENIED if PREFIX + t not in self.permissions["deny"])
        self.assertEqual(missing, [], "protecao removida de .claude/settings.json")

    def test_nothing_from_t3_is_preapproved(self):
        self.assertEqual([r for r in self.permissions["allow"] if r.startswith(PREFIX.rstrip("_"))], [])

    def test_every_t3_tool_is_classified(self):
        # ferramenta nova, renomeada ou removida no T3 exige decisao: um deny com nome velho nao protege nada
        self.assertEqual(DENIED & ALLOWED, set())
        self.assertEqual(sorted(t3_tools() ^ (DENIED | ALLOWED)), [])


class TestT3RunsWhereTheBoardLives(unittest.TestCase):
    def test_new_threads_use_the_local_checkout(self):
        # cards sao gitignored: em worktree criado pelo T3 o quadro aparece vazio
        self.assertEqual(json.loads((ROOT / "t3.json").read_text(encoding="utf-8"))["defaultThreadEnvMode"], "local")


if __name__ == "__main__":
    unittest.main()
