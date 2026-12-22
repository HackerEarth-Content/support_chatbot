"""Tests for keeping only candidate articles in help-centre snapshots."""

import pytest

from kb_pipeline.audience import audience_of, keep_candidate_content


@pytest.mark.parametrize(
    ("article_id", "path", "audience"),
    [
        ("1", "Assessments: Candidates > Test environment", "candidate"),
        ("1", "Frequently Asked Questions (FAQs) > General", "candidate"),
        ("1", "Hackathons and Hiring Challenges > Hackathons", "candidate"),
        ("1", "Assessments: Recruiters > Invites", "recruiter"),
        ("1", "Assessments: Candidatesx", "unreviewed"),  # a prefix, not the category
        ("1", "Frequently Asked Questions (FAQs) > GDPR compliance (Recruiters)", "recruiter"),
        ("193111504731", "FaceCode > FaceCode and its features", "candidate"),  # listed article
        ("2", "FaceCode > FaceCode and its features", "recruiter"),
        ("1", "Brand new category", "unreviewed"),
        ("1", None, "unreviewed"),
    ],
)
def test_each_article_is_judged_by_its_reviewed_category(article_id, path, audience):
    assert audience_of(article_id, path) == audience


def test_only_candidate_articles_and_the_categories_above_them_are_kept():
    categories = [
        {"category_id": "1", "path": "Frequently Asked Questions (FAQs)"},
        {"category_id": "2", "path": "Frequently Asked Questions (FAQs) > General"},
        {"category_id": "3", "path": "Frequently Asked Questions (FAQs) > Assessments: Recruiters"},
        {"category_id": "4", "path": "Assessments: Recruiters"},
    ]
    articles = [
        {"article_id": "a", "category_path": "Frequently Asked Questions (FAQs) > General"},
        {
            "article_id": "b",
            "category_path": "Frequently Asked Questions (FAQs) > Assessments: Recruiters",
        },
        {"article_id": "c", "category_path": "Assessments: Recruiters"},
        {"article_id": "d", "category_path": "Webinars"},
    ]

    kept_categories, kept_articles, report = keep_candidate_content(categories, articles)

    assert [article["article_id"] for article in kept_articles] == ["a"]
    assert [category["category_id"] for category in kept_categories] == ["1", "2"]
    assert report == {
        "articles_for_candidates": 1,
        "articles_not_for_candidates": 3,
        "unreviewed_categories": {"Webinars": 1},
    }
