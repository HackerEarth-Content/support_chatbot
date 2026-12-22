"""Turn an article's HTML into retrievable sections: one per <h2>, as clean Markdown.

A section is the unit the bot retrieves and cites. Text before the first <h2> becomes
an "Overview" section. Screenshots become `[image: <alt>]` markers so the model knows a visual
exists without seeing it.
"""

from __future__ import annotations

import re

from markdownify import MarkdownConverter

# Bump when the output below changes: it is part of the snapshot content hash, so the next sync
# rebuilds every section instead of reporting the help centre as unchanged.
SECTION_FORMAT_VERSION = 2

_OVERVIEW_HEADING = "Overview"
_H2_LINE = re.compile(r"(?m)^## +(.+?)\s*$")
_FILE_NAME_ALT = re.compile(r"(?i)\.(png|jpe?g|gif|webp)$|^screenshot|^image")
_BLANK_LINES = re.compile(r"\n{3,}")
# Headings are often bolded in the editor; the markers are noise in the table of contents.
_EMPHASIS_MARKERS = re.compile(r"[*_`]+")


class _ArticleConverter(MarkdownConverter):
    def convert_img(self, el, text, parent_tags):
        alt_text = (el.get("alt") or "").strip()
        if not alt_text or _FILE_NAME_ALT.search(alt_text):
            return "[image]"
        return f"[image: {alt_text}]"

    def convert_iframe(self, el, text, parent_tags):
        return "[video]"

    convert_video = convert_iframe


def html_to_markdown(body_html: str) -> str:
    markdown = _ArticleConverter(
        heading_style="ATX", bullets="-", escape_underscores=False, escape_asterisks=False
    ).convert(body_html)
    return _BLANK_LINES.sub("\n\n", markdown).strip()


def split_into_sections(body_html: str) -> list[dict]:
    """[{"section_index", "heading", "body_markdown"}], skipping sections with no body."""
    markdown = html_to_markdown(body_html)
    headings = list(_H2_LINE.finditer(markdown))
    boundaries = [(0, _OVERVIEW_HEADING, 0)] + [
        (match.start(), _EMPHASIS_MARKERS.sub("", match.group(1)).strip(), match.end())
        for match in headings
    ]
    sections = []
    for position, (_, heading, body_start) in enumerate(boundaries):
        body_end = boundaries[position + 1][0] if position + 1 < len(boundaries) else len(markdown)
        body_markdown = markdown[body_start:body_end].strip()
        if body_markdown:
            sections.append(
                {"section_index": len(sections), "heading": heading, "body_markdown": body_markdown}
            )
    return sections
