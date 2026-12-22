"""Tests for turning article HTML into H2 sections of clean Markdown."""

from kb_pipeline.sections import html_to_markdown, split_into_sections


def test_html_to_markdown_keeps_structure_and_marks_media():
    body_html = (
        '<p><span style="font-weight: 400;">Go to <a href="https://x.test/s">Settings</a>.</span></p>'
        "<ul><li>First</li><li>Second</li></ul>"
        '<p><img src="a.png" alt="Screenshot_2022.png"><img src="b.png" alt="Invite dialog"></p>'
        '<iframe src="https://video"></iframe>'
    )

    assert html_to_markdown(body_html) == (
        "Go to [Settings](https://x.test/s).\n\n- First\n- Second\n\n"
        "[image][image: Invite dialog]\n\n[video]"
    )


def test_split_into_sections_uses_h2_with_overview_and_skips_empty_sections():
    body_html = (
        "<p>Intro text.</p>"
        "<h2>Invite candidates</h2><p>Click Invite.</p><h3>Bulk invites</h3><p>Upload a CSV.</p>"
        "<h2>Empty heading</h2>"
        "<h2>Resend invites</h2><p>Click Resend.</p>"
    )

    sections = split_into_sections(body_html)

    assert [(section["section_index"], section["heading"]) for section in sections] == [
        (0, "Overview"),
        (1, "Invite candidates"),
        (2, "Resend invites"),
    ]
    assert sections[1]["body_markdown"] == "Click Invite.\n\n### Bulk invites\n\nUpload a CSV."


def test_split_into_sections_without_h2_is_one_overview_section():
    assert split_into_sections("<p>Only text.</p>") == [
        {"section_index": 0, "heading": "Overview", "body_markdown": "Only text."}
    ]


def test_split_into_sections_strips_emphasis_from_headings():
    sections = split_into_sections(
        "<h2><strong>Rescheduling an interview</strong></h2><p>Steps.</p>"
    )

    assert sections[0]["heading"] == "Rescheduling an interview"
