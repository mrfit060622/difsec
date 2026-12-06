"""Regression test: node names (not just edge labels) must be sanitized before being embedded
in the regenerated Mermaid text — an unescaped quote or embedded newline in an LLM-generated
theme/demand-title would otherwise corrupt the diagram syntax."""

from __future__ import annotations

from psycortex.domain.ports import GraphFact
from psycortex.infrastructure.docgen.engine import render_graph_mermaid


def test_quotes_and_newlines_in_node_names_are_sanitized():
    facts = [
        GraphFact(
            source_name='A "quoted" theme\nwith a newline',
            target_name="Another node",
            relation='depends on "this"',
        )
    ]

    mermaid = render_graph_mermaid(facts)

    assert mermaid.startswith("flowchart TD")
    # No unescaped double quote should appear inside a node/edge text segment.
    for line in mermaid.splitlines()[1:]:
        # Each content line has exactly the syntax quotes (node labels) or none (edge lines);
        # a raw '"' from user content would show up as an extra, unbalanced quote.
        assert line.count('"') in (0, 2)
    assert "with a newline" in mermaid  # content preserved, just de-linebroken
    # The node's own text must collapse to a single line — no raw newline inside a `["..."]` label.
    node_line = next(line for line in mermaid.splitlines() if "with a newline" in line)
    assert node_line.count("\n") == 0
    assert '"quoted"' not in mermaid  # inner quotes were replaced, not left dangling


def test_facts_resolve_to_named_nodes_and_sanitize():
    facts = [
        GraphFact(source_name='Add "input" validation', target_name="pydantic", relation="uses"),
    ]

    mermaid = render_graph_mermaid(facts)

    assert mermaid.startswith("flowchart TD")
    assert "pydantic" in mermaid
    assert "uses" in mermaid
    assert '"input"' not in mermaid  # sanitized
    for line in mermaid.splitlines()[1:]:
        assert line.count('"') in (0, 2)


def test_empty_facts_produces_bare_flowchart():
    assert render_graph_mermaid([]) == "flowchart TD\n"
