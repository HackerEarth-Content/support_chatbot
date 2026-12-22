"""Which help-centre articles the candidate bot keeps: only those written for candidates.

The decision is a reviewed list, not a model: an article is kept when its category is a
candidate category, or when it is one of the few candidate-facing articles filed under a
recruiter category. Recruiter categories are listed too, so a category on neither list (one
HubSpot added since) is excluded and reported until someone puts it on one list or the other.
"""

from __future__ import annotations

# Category paths (and everything under them) written for candidates and event participants.
CANDIDATE_CATEGORIES = (
    "Assessments: Candidates",
    "Campus > Candidate FAQs",
    "Frequently Asked Questions (FAQs) > Assessments: Candidates",
    "Frequently Asked Questions (FAQs) > GDPR compliance (Candidates)",
    "Frequently Asked Questions (FAQs) > General",
    "Hackathons and Hiring Challenges",
    "Innovation management: Participants",
)

# Category paths reviewed and left out: written for recruiters, admins or other products.
RECRUITER_CATEGORIES = (
    "Assessments: ATS integrations",
    "Assessments: Best practices",
    "Assessments: Product updates",
    "Assessments: Recruiters",
    "Bootcamp",
    "Campus > Recruiter FAQs",
    "Campus > Recruiters",
    "FaceCode",
    "Frequently Asked Questions (FAQs) > Assessments: Recruiters",
    "Frequently Asked Questions (FAQs) > GDPR compliance (Recruiters)",
    "Frequently Asked Questions (FAQs) > HackerEarth Vs ChatGPT",
    "HackerEarth's documentations",
    "Innovation management: Admin",
    "OnScreen",
    "Problem setting for HackerEarth",
    "Profiles",
    "SSO",
    "Upskilling",
)

# Candidate-facing articles filed under a recruiter category: {article_id: title, for reading}.
CANDIDATE_ARTICLES = {
    "193111504731": "FaceCode minimum system requirements",
    "193117589291": "FaceCode waiting room: how it works and key features",
}

CANDIDATE = "candidate"
RECRUITER = "recruiter"
UNREVIEWED = "unreviewed"


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == prefix or path.startswith(prefix + " > ") for prefix in prefixes)


def audience_of(article_id: str, category_path: str | None) -> str:
    if article_id in CANDIDATE_ARTICLES:
        return CANDIDATE
    if not category_path:
        return UNREVIEWED
    if _under(category_path, CANDIDATE_CATEGORIES):
        return CANDIDATE
    if _under(category_path, RECRUITER_CATEGORIES):
        return RECRUITER
    return UNREVIEWED


def keep_candidate_content(
    category_rows: list[dict], article_rows: list[dict]
) -> tuple[list[dict], list[dict], dict]:
    """(categories, articles, report): only candidate articles and the categories above them.

    report: how many articles were left out, and the categories on neither list (by path) with
    how many articles each, so a new category is noticed instead of silently dropped.
    """
    kept, left_out, unreviewed = [], 0, {}
    for row in article_rows:
        audience = audience_of(row["article_id"], row["category_path"])
        if audience == CANDIDATE:
            kept.append(row)
            continue
        left_out += 1
        if audience == UNREVIEWED:
            path = row["category_path"] or "(no category)"
            unreviewed[path] = unreviewed.get(path, 0) + 1
    kept_paths = {row["category_path"] for row in kept if row["category_path"]}
    categories = [
        category
        for category in category_rows
        if any(
            path == category["path"] or path.startswith(category["path"] + " > ")
            for path in kept_paths
        )
    ]
    report = {
        "articles_for_candidates": len(kept),
        "articles_not_for_candidates": left_out,
        "unreviewed_categories": dict(sorted(unreviewed.items())),
    }
    return categories, kept, report
