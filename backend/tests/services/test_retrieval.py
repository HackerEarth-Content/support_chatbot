"""Tests for BM25 keyword retrieval over KB sections."""

from services.retrieval import Bm25Index, tokenize


def _section(article_id: str, index: int, title: str, heading: str, body: str) -> dict:
    return {
        "article_id": article_id,
        "section_index": index,
        "title": title,
        "heading": heading,
        "body_markdown": body,
        "category_path": "Assessments: Recruiters",
    }


def test_tokenize_drops_stop_words_link_targets_and_plurals():
    assert tokenize("How do I invite Candidates? See [guide](https://x.test/invites)") == [
        "invite",
        "candidate",
        "see",
        "guide",
    ]


def test_bm25_ranks_matching_section_first_and_skips_non_matches():
    index = Bm25Index(
        [
            _section("1", 0, "Invite candidates", "Overview", "Send invites by email or CSV."),
            _section("2", 0, "Proctoring settings", "Webcam", "Turn on webcam snapshots."),
            _section("2", 1, "Proctoring settings", "Tab switching", "Detect tab switches."),
        ]
    )

    assert index.search("enable webcam proctoring", 3)[0] == "2#0"
    assert index.search("bulk invite with a CSV", 3) == ["1#0"]
    assert index.search("unrelated words entirely", 3) == []
