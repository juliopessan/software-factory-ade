"""O PRD padrao e o template sao versionados e portaveis: nada da maquina de origem vai junto."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRD = ROOT / "docs" / "specs" / "prd-marketplace-b2b.md"
TPL = ROOT / "docs" / "specs" / "templates" / "feature.md"
LOCAL = re.compile(r"(/home/|/root/|/Users/|/tmp/|[A-Za-z]:\\\\|claude\.ai/code/session_|\.pdf\b)")


class PrdPadrao(unittest.TestCase):
    def test_files_exist_and_linked(self):
        self.assertTrue(PRD.exists() and TPL.exists())
        self.assertIn("docs/specs/prd-marketplace-b2b.md", (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("templates/feature.md", PRD.read_text(encoding="utf-8"))

    def test_no_machine_specific_content(self):
        for p in (PRD, TPL):
            hits = LOCAL.findall(p.read_text(encoding="utf-8"))
            self.assertEqual(hits, [], f"{p.name}: conteudo local/da maquina {hits}")

    def test_template_has_required_fields(self):
        t = TPL.read_text(encoding="utf-8")
        for f in ("ID / Épico:", "Critério observável:", "Fora de escopo:", "Rótulo:", "Fatias (dono:caminho):",
                  "Dinheiro/fisco:", "Evidência esperada:", "Context pack:"):
            self.assertIn(f, t)

    def test_prd_keeps_evidence_and_gate_rules(self):
        s = PRD.read_text(encoding="utf-8")
        self.assertIn("compact_at_tokens = 400000", s)
        self.assertIn("nunca `PASS`", s)  # exploracao de navegador nao vira evidencia
        for v in ("Aprovando", "Fazendo merge"):
            self.assertIn(v, s)  # listados como proibidos na secao 7.4


if __name__ == "__main__":
    unittest.main()
