"""Extracts a JSON object from an LLM completion that was instructed to end its answer with a
fenced ```json block. Centralized here because every stage that needs structured output
(specialist knowledge extraction, committee verdicts, mentor study+graph) parses the same shape
of response and should fail the same way if the model didn't comply.
"""

from __future__ import annotations

import json
import re

_JSON_FENCE = re.compile(r"```json\s*(.*?)\s*```", re.DOTALL)


class JsonExtractionError(RuntimeError):
    def __init__(self, raw_text: str):
        self.raw_text = raw_text
        super().__init__("No valid JSON object found in model response.")


def extract_json(text: str) -> dict:
    """Tries, in order: a ```json fenced block, then the whole trimmed text as JSON."""
    match = _JSON_FENCE.search(text)
    candidate = match.group(1) if match else text.strip()
    try:
        return json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise JsonExtractionError(text) from exc
