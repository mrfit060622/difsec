"""The "busca de precedente" half of application/review_material_service.py: which values a diff
brings in, and whether the repository already uses them. Adversarial case that motivated it
(2026-10-13): a synthetic change setting `@CD_INTEGRACAO = 947`, a code used nowhere, was approved
because reviewers had no way to tell it from `@CD_INTEGRACAO = 2`, which the same file already used.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from psycortex.application import review_material_service as service

_DIFF = """\
--- a/Classe/ExecutaSerasa.cs
+++ b/Classe/ExecutaSerasa.cs
@@ -10,5 +10,6 @@
                     sSql = "exec PR_ADAPP_FASES_INTEGRACOES @TP_MANUT='ADAPP_FASES_INTEGRACOES_S3'";
-                    sSql += ", @CD_INTEGRACAO = null";
+                    sSql += ", @CD_INTEGRACAO = 947";
+                    cmd.Parameters.Add("@DS_ARQUIVO", SqlDbType.VarChar).Value = "Relatório Serasa";
+                    cmd.Parameters.Add("@TP_ARQUIVO", SqlDbType.Char).Value = "PDF";
"""


def test_only_code_like_literals_given_to_a_name_of_their_own_are_searched():
    # `.Value = "..."` (a member access) and free text never count: reporting "no precedent" for a
    # description string would manufacture the very doubt the material exists to remove.
    assert service._new_literal_assignments(_DIFF) == [("@CD_INTEGRACAO", "947")]


def test_a_value_the_removed_line_already_had_is_not_new():
    diff = "-    x.Call(\"@CD_INTEGRACAO = 2\");\n+    y.Call(\"@CD_INTEGRACAO = 2\");\n"
    assert service._new_literal_assignments(diff) == []


def test_object_named_only_in_the_hunk_context_is_still_found():
    assert "PR_ADAPP_FASES_INTEGRACOES" in service._hunk_context_identifiers(_DIFF)
    assert "PR_ADAPP_FASES_INTEGRACOES" not in service._changed_line_identifiers(_DIFF)


@pytest.mark.skipif(shutil.which("git") is None, reason="git não está no PATH")
def test_precedent_search_tells_an_invented_value_from_an_established_one(tmp_path):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "Outro.cs").write_text('sSql += ", @CD_INTEGRACAO = 2";\nWHERE CD_INTEGRACAO = 2\n', encoding="utf-8")
    (tmp_path / "ExecutaSerasa.cs").write_text('sSql += ", @CD_INTEGRACAO = 947";\nsSql += ", @CD_INTEGRACAO = 2";\n', encoding="utf-8")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "c")

    diff = '+sSql += ", @CD_INTEGRACAO = 947";\n+sSql += ", @CD_INTEGRACAO = 2";\n'
    report = service._precedent_search(tmp_path, "HEAD", diff, {"ExecutaSerasa.cs"}, [])

    invented, established = report.split("`@CD_INTEGRACAO = 2`")
    assert "nenhuma outra ocorrência" in invented
    assert "2 outra(s) ocorrência(s) em 1 arquivo(s)" in established
