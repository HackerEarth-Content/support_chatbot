"""Table-of-contents router: Claude reads the KB table of contents (cached) and picks
the section ids that answer a question. Ids are checked against the KB, so the router can never
cite a section that does not exist.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from anthropic import AsyncAnthropic

_MAX_SECTIONS = 3
_MAX_OUTPUT_TOKENS = 2048
_INSTRUCTIONS = f"""\
You route HackerEarth recruiter support questions to help-centre sections.

The table of contents below lists categories (##), then articles with their sections as
"<section id> <heading>". The user message is a support question from a recruiter, often an
email with greetings, signatures or forwarded text: find what they actually need.

Return up to {_MAX_SECTIONS} section ids, most useful first, whose content would answer it.
Return an empty list if no section covers it. Use only ids that appear in the table.
Articles under candidate categories are written for candidates: choose them when the recruiter
needs something to send to a candidate or asks about the candidate's experience.

The message may end with <keyword_search_results>: sections a keyword search matched. They are
hints, often wrong: use them to notice relevant sections, never as a reason to pick one."""
_OUTPUT_FORMAT = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {"section_ids": {"type": "array", "items": {"type": "string"}}},
        "required": ["section_ids"],
        "additionalProperties": False,
    },
}


class TableOfContentsRouter:
    """route() returns up to 3 valid section ids, best first; tracks invalid ids and refusals."""

    def __init__(
        self,
        client: AsyncAnthropic,
        model: str,
        table_of_contents: str,
        section_labels: dict[str, str],
    ) -> None:
        self._client = client
        self._model = model
        # {section id: "article title > heading"}; its keys are the only ids the router may return.
        self._section_labels = section_labels
        # The table of contents is identical on every call: cache it.
        self._system = [
            {"type": "text", "text": _INSTRUCTIONS},
            {
                "type": "text",
                "text": f"<table_of_contents>\n{table_of_contents}\n</table_of_contents>",
                "cache_control": {"type": "ephemeral"},
            },
        ]
        self.invalid_ids_dropped = 0
        self.refusals = 0
        self.usage: list[dict] = []

    async def route(self, question: str, hint_section_ids: Sequence[str] = ()) -> list[str]:
        """Hints (e.g. BM25 hits) go in the user message, after the cached table of contents."""
        content = question
        if hints := [sid for sid in hint_section_ids if sid in self._section_labels]:
            listed = "\n".join(f"{sid} {self._section_labels[sid]}" for sid in hints)
            content += f"\n\n<keyword_search_results>\n{listed}\n</keyword_search_results>"
        response = await self._client.messages.create(
            model=self._model,
            max_tokens=_MAX_OUTPUT_TOKENS,
            system=self._system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "low", "format": _OUTPUT_FORMAT},
        )
        self.usage.append(response.usage.model_dump())
        if response.stop_reason == "refusal":
            self.refusals += 1
            return []
        text = next(block.text for block in response.content if block.type == "text")
        proposed = json.loads(text)["section_ids"]
        valid = [sid for sid in dict.fromkeys(proposed) if sid in self._section_labels]
        self.invalid_ids_dropped += len(set(proposed)) - len(valid)
        return valid[:_MAX_SECTIONS]
