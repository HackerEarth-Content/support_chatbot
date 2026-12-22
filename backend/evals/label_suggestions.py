"""Claude-suggested labels for the recruiter golden set, for a support agent to confirm.

Offline evaluation tooling. Run from backend/ with `uv run python -m evals.label_suggestions`.
Agent-reply links (evals.agent_reply_labels) cover 24 of 205 questions and name one answer an
agent chose, not every acceptable one. Here Claude Opus 5.5 (a different model from the routers
under test) proposes every section that would answer each redacted question; the review sheet
shows the proposals next to the agent's links. A reviewer fills `confirmed_section_ids`; only
confirmed ids become `expected_section_ids`, which keeps the labels from simply echoing Claude.
"""

from __future__ import annotations

import asyncio
import csv
import json

from anthropic import AsyncAnthropic

from core.config import settings
from core.database import db_manager
from evals.golden_set import write_jsonl
from services.knowledge_base import load_recruiter_sections, render_table_of_contents, section_id

_GOLDEN_SET_PATH = settings.DATA_DIR / "golden_set" / "recruiter_questions.jsonl"
_REVIEW_SHEET_PATH = settings.DATA_DIR / "golden_set" / "label_review.csv"
_MODEL = "claude-opus-5-5"
_MAX_SUGGESTIONS = 5
_PARALLEL_CALLS = 4
_INSTRUCTIONS = f"""\
You label a test set for a HackerEarth help-centre search system. Each user message is a real
support question from a recruiter (redacted; often an email with greetings or forwarded text).

Using the table of contents, list every section whose content would answer the question or
give the recruiter the next step, most useful first, at most {_MAX_SUGGESTIONS}. Include
candidate-facing sections when the recruiter would forward them to a candidate. Set covered to
false and return no ids when nothing in the help centre answers it (for example account-specific
requests only support staff can handle). Use only ids from the table."""
_OUTPUT_FORMAT = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {
            "covered": {"type": "boolean"},
            "section_ids": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["covered", "section_ids"],
        "additionalProperties": False,
    },
}


async def suggest_labels(
    client: AsyncAnthropic, table_of_contents: str, valid_ids: set[str], question: str
) -> dict:
    response = await client.messages.create(
        model=_MODEL,
        max_tokens=8192,
        system=[
            {"type": "text", "text": _INSTRUCTIONS},
            {
                "type": "text",
                "text": f"<table_of_contents>\n{table_of_contents}\n</table_of_contents>",
                "cache_control": {"type": "ephemeral"},
            },
        ],
        messages=[{"role": "user", "content": question}],
        output_config={"effort": "medium", "format": _OUTPUT_FORMAT},
    )
    if response.stop_reason == "refusal":
        return {"covered": None, "section_ids": [], "usage": response.usage.model_dump()}
    text = next(block.text for block in response.content if block.type == "text")
    suggestion = json.loads(text)
    ids = [sid for sid in dict.fromkeys(suggestion["section_ids"]) if sid in valid_ids]
    return {
        "covered": suggestion["covered"],
        "section_ids": ids[:_MAX_SUGGESTIONS],
        "usage": response.usage.model_dump(),
    }


async def build_review_sheet() -> dict:
    questions = [json.loads(line) for line in _GOLDEN_SET_PATH.read_text().splitlines()]
    await db_manager.initialize()
    try:
        async with db_manager.session_factory() as session:
            sections = await load_recruiter_sections(session)
    finally:
        await db_manager.close()
    label_by_id = {
        section_id(row["article_id"], row["section_index"]): f"{row['title']} > {row['heading']}"
        for row in sections
    }
    title_by_article = {row["article_id"]: row["title"] for row in sections}
    table_of_contents = render_table_of_contents(sections)

    limit = asyncio.Semaphore(_PARALLEL_CALLS)
    async with AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY) as client:

        async def suggest(question: dict) -> dict:
            async with limit:
                return await suggest_labels(
                    client,
                    table_of_contents,
                    label_by_id.keys(),
                    f"{question['subject']}\n{question['question']}",
                )

        suggestions = await asyncio.gather(*(suggest(question) for question in questions))

    with _REVIEW_SHEET_PATH.open("w", newline="") as sheet:
        writer = csv.writer(sheet)
        writer.writerow(
            [
                "ticket_id",
                "category",
                "expected_behaviour",
                "subject",
                "question",
                "agent_linked_articles",
                "claude_covered",
                "claude_section_ids",
                "claude_sections",
                "confirmed_section_ids",
                "reviewer_notes",
            ]
        )
        for question, suggestion in zip(questions, suggestions, strict=True):
            question["suggested_section_ids"] = suggestion["section_ids"]
            question["suggested_covered"] = suggestion["covered"]
            writer.writerow(
                [
                    question["ticket_id"],
                    question["category"],
                    question["expected_behaviour"],
                    question["subject"],
                    question["question"],
                    "\n".join(
                        title_by_article.get(article_id, f"(not citable) {article_id}")
                        for article_id in question.get("expected_article_ids", [])
                    ),
                    suggestion["covered"],
                    " ".join(suggestion["section_ids"]),
                    "\n".join(label_by_id[sid] for sid in suggestion["section_ids"]),
                    "",
                    "",
                ]
            )
    write_jsonl(_GOLDEN_SET_PATH, questions)

    usage_keys = (
        "input_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
        "output_tokens",
    )
    return {
        "questions": len(questions),
        "covered": sum(suggestion["covered"] is True for suggestion in suggestions),
        "not_covered": sum(suggestion["covered"] is False for suggestion in suggestions),
        "refused": sum(suggestion["covered"] is None for suggestion in suggestions),
        "agent_link_agreement": agreement(questions),
        "usage": {
            key: sum(suggestion["usage"].get(key) or 0 for suggestion in suggestions)
            for key in usage_keys
        },
        "review_sheet": str(_REVIEW_SHEET_PATH),
    }


def agreement(questions: list[dict]) -> str:
    """Of agent-labelled questions, how many suggestions include an agent-linked article."""
    labelled = [question for question in questions if question.get("expected_article_ids")]
    agreeing = sum(
        any(
            sid.partition("#")[0] in question["expected_article_ids"]
            for sid in question["suggested_section_ids"]
        )
        for question in labelled
    )
    return f"{agreeing}/{len(labelled)}"


if __name__ == "__main__":  # offline tool; never imported or run by the API
    print(json.dumps(asyncio.run(build_review_sheet()), indent=2))
