"""Builds the evidence file application/azure_devops_integration_service.py attaches to a work
item when a demand is approved: one self-contained HTML page (inline CSS, no script, no external
asset — it has to open correctly straight from an Azure DevOps attachment download) with a
plain-language summary on top, the diff exactly as the Committee analyzed it, and the Committee's
own findings below.

Replaces attaching the raw committee-opinion markdown (2026-10-12): the people who open a work
item's attachment are mostly not the ones who ran the review, and a 50 KB wall of unrendered
markdown didn't tell them what changed or what was concluded.

Everything here except the plain-language summary is deterministic — rendered from the same
Demand/CommitteeDecision rows the dashboard shows, never re-interpreted. The summary is one extra
AI call, best-effort and timeout-bounded: any failure degrades to a summary assembled from the
decision's own fields, never to a missing attachment.
"""

from __future__ import annotations

import html
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from datetime import datetime, timezone

from psycortex.container import get_ai_provider, get_repository_provider
from psycortex.domain.entities import CommitteeDecision, Demand, Project
from psycortex.domain.ports import CompletionRequest
from psycortex.infrastructure.llm.json_extract import extract_json

logger = logging.getLogger(__name__)

_SUMMARY_TIMEOUT_SECONDS = 180.0
# The summary prompt only needs enough of the diff to say what changed in plain words — the full
# diff is still rendered in the report itself, straight from Demand.description.
_MAX_DIFF_CHARS_IN_PROMPT = 12_000

_VERDICT_LABELS = {
    "aprovado": ("Aprovado", "ok"),
    "aprovado_com_recomendacoes": ("Aprovado com recomendações", "ok"),
    "sem_impacto": ("Sem impacto", "neutral"),
    "necessita_ajustes": ("Necessita ajustes", "warn"),
    "reprovado": ("Reprovado", "bad"),
    "nao_avaliado": ("Não avaliado", "neutral"),
    "rodada_incompleta": ("Rodada incompleta", "warn"),
}

_SUMMARY_SYSTEM_PROMPT = (
    "Você escreve o resumo de um parecer técnico de revisão de código para quem vai ler o "
    "requerimento sem ter participado da revisão: analistas de negócio, gestores e outros "
    "desenvolvedores. Escreva em português do Brasil, em linguagem simples e direta, sem jargão "
    "desnecessário e sem inventar nada que não esteja no material recebido. Não use markdown.\n\n"
    "Responda somente com um objeto JSON com exatamente estas chaves:\n"
    '- "o_que_mudou": 2 a 4 frases explicando o que a alteração de código faz, na prática.\n'
    '- "por_que_importa": 1 a 3 frases sobre o efeito disso para o sistema ou para quem o usa.\n'
    '- "conclusao": 2 a 4 frases com o que o comitê concluiu e o motivo principal.\n'
    '- "proximos_passos": lista de até 5 frases curtas, cada uma uma ação concreta pendente '
    "(lista vazia se não houver nenhuma)."
)


@dataclass
class _DiffFile:
    path: str
    status: str  # "adicionado" | "removido" | "alterado" | "renomeado"
    added: int = 0
    removed: int = 0
    rows: list[tuple[str, str, str, str]] = field(default_factory=list)  # (kind, old_no, new_no, text)


@dataclass
class _HumanSummary:
    what_changed: str
    why_it_matters: str
    conclusion: str
    next_steps: list[str]
    ai_generated: bool


def _extract_diff_text(description: str) -> str:
    """The diff as embedded by application/code_review_service.py (_build_demand_text /
    _build_pasted_diff_demand_text): everything between the "```diff" fence and the last closing
    fence. Empty for a demand that isn't a diff review."""
    start = description.find("```diff\n")
    if start < 0:
        return ""
    body = description[start + len("```diff\n"):]
    end = body.rfind("\n```")
    return body[:end] if end >= 0 else body


_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _parse_diff(diff_text: str) -> list[_DiffFile]:
    files: list[_DiffFile] = []
    current: _DiffFile | None = None
    old_no = new_no = 0
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            match = re.match(r"^diff --git a/(.*) b/(.*)$", line)
            current = _DiffFile(path=match.group(2) if match else line[len("diff --git "):], status="alterado")
            files.append(current)
            in_hunk = False
            continue
        if current is None:
            # A pasted before/after diff (difflib.unified_diff) has no "diff --git" line at all.
            if line.startswith("--- "):
                current = _DiffFile(path="código colado", status="alterado")
                files.append(current)
            else:
                continue
        if not in_hunk:
            if line.startswith("new file mode"):
                current.status = "adicionado"
            elif line.startswith("deleted file mode"):
                current.status = "removido"
            elif line.startswith("rename to "):
                current.status = "renomeado"
            elif line.startswith("Binary files "):
                current.rows.append(("note", "", "", "Arquivo binário — conteúdo não exibido."))
        match = _HUNK_HEADER.match(line)
        if match:
            in_hunk = True
            old_no, new_no = int(match.group(1)), int(match.group(2))
            current.rows.append(("hunk", "", "", line))
        elif not in_hunk:
            continue
        elif line.startswith("+"):
            current.rows.append(("add", "", str(new_no), line[1:]))
            current.added += 1
            new_no += 1
        elif line.startswith("-"):
            current.rows.append(("del", str(old_no), "", line[1:]))
            current.removed += 1
            old_no += 1
        elif line.startswith("\\"):
            current.rows.append(("note", "", "", line[2:]))
        else:
            current.rows.append(("ctx", str(old_no), str(new_no), line[1:]))
            old_no += 1
            new_no += 1
    return files


def _fallback_summary(decision: CommitteeDecision, files: list[_DiffFile]) -> _HumanSummary:
    label = _VERDICT_LABELS.get(str(decision.consolidated_verdict), (str(decision.consolidated_verdict), "neutral"))[0]
    added, removed = sum(f.added for f in files), sum(f.removed for f in files)
    what = (
        f"A alteração toca {len(files)} arquivo(s), com {added} linha(s) adicionada(s) e {removed} removida(s). "
        "O detalhe de cada arquivo está na seção \"O que mudou no código\"."
        if files else "Esta demanda não tem um diff de código associado."
    )
    return _HumanSummary(
        what_changed=what,
        why_it_matters="",
        # decision.summary already spells out an incomplete round (who didn't evaluate, and that
        # it is not a verdict) — see application/committee_service.py:_summary.
        conclusion=(
            f"{len(decision.individual_verdicts)} especialista(s) avaliaram a mudança. Veredito do comitê: {label}."
            if decision.consolidated_verdict.is_judgment else decision.summary
        ),
        next_steps=list(decision.pending_items[:5]),
        ai_generated=False,
    )


def _generate_human_summary(demand: Demand, decision: CommitteeDecision, diff_text: str, files: list[_DiffFile]) -> _HumanSummary:
    verdict_lines = [
        f"- {v.specialist_key} ({v.status}): {v.findings}\n  Riscos: {v.risks or 'nenhum'}\n  Recomendações: {v.recommendations or 'nenhuma'}"
        for v in decision.individual_verdicts
    ]
    user_message = "\n".join([
        f"Título da demanda: {demand.title}",
        f"Veredito consolidado do comitê: {decision.consolidated_verdict}",
        "",
        "Arquivos alterados:",
        *[f"- {f.path} ({f.status}, +{f.added} -{f.removed})" for f in files],
        "",
        "Diff (pode estar truncado):",
        diff_text[:_MAX_DIFF_CHARS_IN_PROMPT],
        "",
        "Pareceres dos especialistas:",
        *verdict_lines,
        "",
        "Itens pendentes: " + ("; ".join(decision.pending_items) or "nenhum"),
        "Itens rejeitados: " + ("; ".join(decision.rejected_items) or "nenhum"),
    ])

    def _call():
        return get_ai_provider().complete(
            CompletionRequest(
                system_prompt=_SUMMARY_SYSTEM_PROMPT, user_message=user_message, max_tokens=1500,
                metadata={"specialist_key": "evidence-report-summary", "demand_id": str(demand.id)},
            )
        )

    # Same shutdown(wait=False) shape as application/mentor_review_service.py — a `with` block
    # would wait for the call to actually return even after the timeout already fired.
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        result = pool.submit(_call).result(timeout=_SUMMARY_TIMEOUT_SECONDS)
        parsed = extract_json(result.text)
        what, conclusion = parsed.get("o_que_mudou"), parsed.get("conclusao")
        if not isinstance(what, str) or not what.strip() or not isinstance(conclusion, str) or not conclusion.strip():
            raise ValueError("resposta sem o_que_mudou/conclusao")
        why = parsed.get("por_que_importa")
        steps = parsed.get("proximos_passos")
        return _HumanSummary(
            what_changed=what.strip(),
            why_it_matters=why.strip() if isinstance(why, str) else "",
            conclusion=conclusion.strip(),
            next_steps=[s.strip() for s in steps if isinstance(s, str) and s.strip()][:5] if isinstance(steps, list) else [],
            ai_generated=True,
        )
    except FutureTimeoutError:
        logger.info("demand=%s resumo do relatório de evidência: tempo esgotado após %.0fs — usando resumo padrão", demand.id, _SUMMARY_TIMEOUT_SECONDS)
    except Exception:  # noqa: BLE001 — the summary is an enrichment, never a reason to lose the attachment
        logger.exception("demand=%s resumo do relatório de evidência falhou — usando resumo padrão", demand.id)
    finally:
        pool.shutdown(wait=False)
    return _fallback_summary(decision, files)


def _esc(text: object) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def _rich(text: str | None) -> str:
    """Specialist text is model output that often carries light markdown (`code`, **bold**, line
    breaks). Escaped first, then only those three are turned back into markup — nothing from the
    text itself is ever emitted as raw HTML."""
    escaped = _esc((text or "").strip())
    escaped = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", escaped)
    paragraphs = [p.strip().replace("\n", "<br>") for p in re.split(r"\n\s*\n", escaped) if p.strip()]
    return "".join(f"<p>{p}</p>" for p in paragraphs)


def _badge(status: object) -> str:
    label, tone = _VERDICT_LABELS.get(str(status), (str(status), "neutral"))
    return f'<span class="badge {tone}">{_esc(label)}</span>'


def _format_datetime(value: datetime | None) -> str:
    """Timestamps are stored as naive UTC; a reader of the attachment expects the server's local
    time, same as the clock on their own work item."""
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().strftime("%d/%m/%Y %H:%M")


def _list_section(title: str, items: list[str], tone: str) -> str:
    if not items:
        return ""
    rows = "".join(f"<li>{_rich(item)}</li>" for item in items)
    return f'<div class="box {tone}"><h3>{_esc(title)} <span class="count">{len(items)}</span></h3><ul>{rows}</ul></div>'


def _render_diff(files: list[_DiffFile], truncated: bool) -> str:
    if not files:
        return '<p class="muted">Esta demanda não tem um diff de código associado.</p>'
    parts = ['<table class="files"><thead><tr><th>Arquivo</th><th>Situação</th><th class="num">Linhas</th></tr></thead><tbody>']
    for index, diff_file in enumerate(files):
        parts.append(
            f'<tr><td><a href="#arquivo-{index}"><code>{_esc(diff_file.path)}</code></a></td>'
            f'<td><span class="tag {diff_file.status}">{_esc(diff_file.status)}</span></td>'
            f'<td class="num"><span class="plus">+{diff_file.added}</span> <span class="minus">−{diff_file.removed}</span></td></tr>'
        )
    parts.append("</tbody></table>")
    if truncated:
        parts.append('<p class="note">O diff foi truncado por tamanho na análise; o trecho abaixo é exatamente o que o comitê avaliou.</p>')
    for index, diff_file in enumerate(files):
        parts.append(
            f'<details class="diff" id="arquivo-{index}" open><summary><code>{_esc(diff_file.path)}</code>'
            f'<span class="tag {diff_file.status}">{_esc(diff_file.status)}</span>'
            f'<span class="stat"><span class="plus">+{diff_file.added}</span> <span class="minus">−{diff_file.removed}</span></span></summary>'
            '<div class="diff-scroll"><table class="code">'
        )
        for kind, old_no, new_no, text in diff_file.rows:
            if kind in ("hunk", "note"):
                parts.append(f'<tr class="{kind}"><td class="ln"></td><td class="ln"></td><td class="src">{_esc(text)}</td></tr>')
            else:
                sign = {"add": "+", "del": "−", "ctx": " "}[kind]
                parts.append(
                    f'<tr class="{kind}"><td class="ln">{old_no}</td><td class="ln">{new_no}</td>'
                    f'<td class="src"><span class="sign">{sign}</span>{_esc(text)}</td></tr>'
                )
        parts.append("</table></div></details>")
    return "".join(parts)


_CSS = """
:root{--ink:#1c2430;--muted:#5d6878;--line:#dfe4ea;--bg:#f4f6f9;--card:#fff;--brand:#1f4e8c;
--ok:#1a7f4b;--ok-bg:#e6f5ec;--warn:#a05a00;--warn-bg:#fff3dc;--bad:#b3261e;--bad-bg:#fde9e7;--neutral:#4a5565;--neutral-bg:#e9edf2}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 "Segoe UI",Roboto,Helvetica,Arial,sans-serif}
.page{max-width:1080px;margin:0 auto;padding:24px 20px 48px}
header.top{background:var(--brand);color:#fff;border-radius:12px;padding:26px 28px}
header.top .kicker{font-size:12px;letter-spacing:.08em;text-transform:uppercase;opacity:.85}
header.top h1{margin:6px 0 14px;font-size:22px;line-height:1.3;word-break:break-word}
.meta{display:flex;flex-wrap:wrap;gap:8px 22px;font-size:13px}
.meta b{font-weight:600;opacity:.85;margin-right:4px}
.meta code{background:rgba(255,255,255,.16);color:#fff}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:22px 26px;margin-top:18px}
h2{margin:0 0 14px;font-size:18px;color:var(--brand)}
h3{margin:0 0 8px;font-size:15px}
p{margin:0 0 10px}
code{font:13px Consolas,"Cascadia Mono",Menlo,monospace;background:#eef1f5;border-radius:4px;padding:1px 5px;word-break:break-word}
.muted,.note{color:var(--muted);font-size:13px}
.badge{display:inline-block;border-radius:999px;padding:3px 12px;font-size:12px;font-weight:600;white-space:nowrap}
.badge.ok{background:var(--ok-bg);color:var(--ok)}.badge.warn{background:var(--warn-bg);color:var(--warn)}
.badge.bad{background:var(--bad-bg);color:var(--bad)}.badge.neutral{background:var(--neutral-bg);color:var(--neutral)}
.verdict{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:16px}
.verdict .badge{font-size:14px;padding:6px 16px}
.summary-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px}
.summary-grid>div{background:#f8fafc;border:1px solid var(--line);border-radius:10px;padding:14px 16px;overflow-wrap:anywhere}
.summary-grid h3{color:var(--muted);font-size:12px;letter-spacing:.06em;text-transform:uppercase}
.steps{margin:14px 0 0;padding-left:20px}.steps li{margin-bottom:4px}
.human{border-left:4px solid var(--brand);background:#f8fafc;border-radius:0 10px 10px 0;padding:12px 16px;margin-top:16px}
table.files{width:100%;border-collapse:collapse;margin-bottom:14px;font-size:14px}
table.files th,table.files td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line)}
table.files th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
.num{text-align:right!important;white-space:nowrap}
.plus{color:var(--ok);font-weight:600}.minus{color:var(--bad);font-weight:600}
.tag{display:inline-block;border-radius:4px;padding:1px 8px;font-size:12px;background:var(--neutral-bg);color:var(--neutral);margin-left:8px}
.tag.adicionado{background:var(--ok-bg);color:var(--ok)}.tag.removido{background:var(--bad-bg);color:var(--bad)}
td .tag{margin-left:0}
details.diff{border:1px solid var(--line);border-radius:8px;margin-top:12px;overflow:hidden}
details.diff>summary{cursor:pointer;background:#f1f4f8;padding:9px 14px;font-size:14px}
details.diff .stat{float:right;font-size:13px}
.diff-scroll{overflow-x:auto}
table.code{border-collapse:collapse;width:100%;font:12.5px/1.5 Consolas,"Cascadia Mono",Menlo,monospace}
table.code td{padding:0 8px;vertical-align:top}
td.ln{width:1%;min-width:44px;text-align:right;color:#8a94a3;background:#f7f9fb;border-right:1px solid var(--line);user-select:none}
td.src{white-space:pre-wrap;word-break:break-word}
.sign{display:inline-block;width:14px;color:#8a94a3;user-select:none}
tr.add td.src{background:#e6ffec}tr.add td.ln{background:#ccffd8}
tr.del td.src{background:#ffebe9}tr.del td.ln{background:#ffd7d5}
tr.hunk td{background:#ddf4ff;color:#0550ae}tr.note td{color:var(--muted);font-style:italic}
.box{border:1px solid var(--line);border-left-width:4px;border-radius:8px;padding:14px 18px;margin-top:12px}
.box.bad{border-left-color:var(--bad)}.box.warn{border-left-color:var(--warn)}.box.ok{border-left-color:var(--ok)}.box.neutral{border-left-color:var(--brand)}
.box ul{margin:0;padding-left:20px}.box li{margin-bottom:8px}.box li p{margin:0}
.count{display:inline-block;background:var(--neutral-bg);color:var(--neutral);border-radius:999px;font-size:12px;padding:0 8px;margin-left:4px}
details.spec{border:1px solid var(--line);border-radius:10px;margin-top:12px}
details.spec>summary{cursor:pointer;padding:12px 16px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}
details.spec .who{font-weight:600}details.spec .key{color:var(--muted);font-size:13px}
details.spec .body{padding:4px 18px 14px;border-top:1px solid var(--line)}
details.spec h4{margin:14px 0 4px;font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em}
footer{color:var(--muted);font-size:12px;text-align:center;margin-top:22px}
@media print{body{background:#fff}.page{max-width:none;padding:0}section,header.top{break-inside:avoid-page;border-radius:0}
details.diff,details.spec{break-inside:auto}header.top{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def _render_html(
    project: Project, demand: Demand, decision: CommitteeDecision, summary: _HumanSummary,
    files: list[_DiffFile], truncated: bool, roles_by_key: dict[str, str],
) -> str:
    work_items = (demand.external_reference or {}).get("work_item_ids") or []
    meta = [f"<span><b>Demanda</b>#{_esc(demand.id)}</span>", f"<span><b>Projeto</b>{_esc(project.name)}</span>"]
    if work_items:
        meta.append(f"<span><b>Requerimento</b>{_esc(', '.join(str(w) for w in work_items))}</span>")
    if demand.analyzed_commit:
        meta.append(f"<span><b>Commit analisado</b><code>{_esc(demand.analyzed_commit[:10])}</code></span>")
    meta.append(f"<span><b>Análise</b>{_esc(_format_datetime(demand.created_at))}</span>")
    meta.append(f"<span><b>Rodada</b>{_esc(decision.round_number)}</span>")

    if decision.approved_by:
        human = (
            f'<div class="human"><strong>Aprovado por {_esc(decision.approved_by)}</strong> em {_esc(_format_datetime(decision.approved_at))}'
            f"{_rich(decision.approval_justification)}</div>"
        )
    elif decision.rejected_by:
        human = (
            f'<div class="human"><strong>Reprovado por {_esc(decision.rejected_by)}</strong> em {_esc(_format_datetime(decision.rejected_at))}'
            f"{_rich(decision.rejection_justification)}</div>"
        )
    else:
        human = ""

    summary_cards = [f"<div><h3>O que mudou</h3>{_rich(summary.what_changed)}</div>"]
    if summary.why_it_matters:
        summary_cards.append(f"<div><h3>Por que importa</h3>{_rich(summary.why_it_matters)}</div>")
    summary_cards.append(f"<div><h3>O que o comitê concluiu</h3>{_rich(summary.conclusion)}</div>")
    steps = (
        "<h3 style=\"margin-top:16px\">Próximos passos</h3><ol class=\"steps\">"
        + "".join(f"<li>{_rich(step)}</li>" for step in summary.next_steps) + "</ol>"
    ) if summary.next_steps else ""
    summary_origin = (
        "Resumo redigido por IA a partir do diff e dos pareceres abaixo; em caso de divergência, valem os pareceres."
        if summary.ai_generated else "Resumo montado automaticamente a partir dos dados do parecer."
    )

    specialists = []
    for verdict in decision.individual_verdicts:
        role = roles_by_key.get(verdict.specialist_key)
        blocks = [f"<h4>Achados</h4>{_rich(verdict.findings)}"]
        if (verdict.risks or "").strip():
            blocks.append(f"<h4>Riscos</h4>{_rich(verdict.risks)}")
        if (verdict.recommendations or "").strip():
            blocks.append(f"<h4>Recomendações</h4>{_rich(verdict.recommendations)}")
        if (verdict.justification or "").strip():
            blocks.append(f"<h4>Justificativa</h4>{_rich(verdict.justification)}")
        specialists.append(
            f'<details class="spec"><summary><span class="who">{_esc(role or verdict.specialist_key)}</span>'
            + (f'<span class="key">{_esc(verdict.specialist_key)}</span>' if role else "")
            + f'{_badge(verdict.status)}</summary><div class="body">{"".join(blocks)}</div></details>'
        )

    committee_lists = "".join([
        _list_section("Itens rejeitados", decision.rejected_items, "bad"),
        _list_section("Itens pendentes", decision.pending_items, "warn"),
        _list_section("Riscos", decision.risks, "warn"),
        _list_section("Recomendações", decision.recommendations, "neutral"),
        _list_section("Itens aprovados", decision.approved_items, "ok"),
    ])

    return f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Parecer técnico — demanda #{_esc(demand.id)}</title>
<style>{_CSS}</style>
</head>
<body>
<div class="page">
<header class="top">
<div class="kicker">DifSec · Parecer técnico de revisão de código</div>
<h1>{_esc(demand.title)}</h1>
<div class="meta">{"".join(meta)}</div>
</header>

<section>
<h2>Em poucas palavras</h2>
<div class="verdict"><span>Veredito do comitê</span>{_badge(decision.consolidated_verdict)}
<span class="muted">{len(decision.individual_verdicts)} especialista(s) · {len(files)} arquivo(s) · <span class="plus">+{sum(f.added for f in files)}</span> <span class="minus">−{sum(f.removed for f in files)}</span></span></div>
<div class="summary-grid">{"".join(summary_cards)}</div>
{steps}
{human}
<p class="note" style="margin-top:14px">{_esc(summary_origin)}</p>
</section>

<section>
<h2>O que mudou no código</h2>
{_render_diff(files, truncated)}
</section>

<section>
<h2>Conclusões do comitê</h2>
{committee_lists or '<p class="muted">O comitê não registrou itens, riscos ou recomendações.</p>'}
</section>

<section>
<h2>Parecer de cada especialista</h2>
<p class="muted">Clique em um especialista para abrir o parecer completo.</p>
{"".join(specialists)}
</section>

<footer>Gerado pelo DifSec em {_esc(_format_datetime(datetime.now(timezone.utc)))} · demanda #{_esc(demand.id)}</footer>
</div>
</body>
</html>
"""


def build_evidence_report(project: Project, demand: Demand) -> tuple[str, bytes] | None:
    """(file_name, content) for the work-item attachment, or None when this demand has no
    Committee decision to report on (the caller then falls back to the committee-opinion
    document it already has)."""
    with get_repository_provider() as repos:
        run = repos.pipelines.get_run_by_demand(demand.id)
        decisions = repos.pipelines.list_committee_decisions(run.id) if run else []
        roles_by_key = {s.key: s.role for s in repos.projects.list_specialists(project.id, active_only=False)}
    if not decisions:
        return None
    decision = max(decisions, key=lambda d: d.round_number)

    diff_text = _extract_diff_text(demand.description)
    files = _parse_diff(diff_text)
    truncated = "[diff truncado" in diff_text
    summary = _generate_human_summary(demand, decision, diff_text, files)
    page = _render_html(project, demand, decision, summary, files, truncated, roles_by_key)
    return f"parecer-tecnico-demanda-{demand.id}.html", page.encode("utf-8")
