"""Remove personal data from free text before it is stored or shown (tickets, messages, feedback).

Two passes: patterns (emails, numbers, tokens in links, names after a cue such as "I am", a
greeting or a sign-off), then a named-entity pass (Presidio with spaCy's en_core_web_md) for
names anywhere in a sentence, including lowercase ones. NER is statistical: it can miss an
unusual name and can take a product or language name for a person, so technology and product
names the bot hears often are never redacted (_NOT_PEOPLE).
"""

from __future__ import annotations

import asyncio
import functools
import re

from presidio_analyzer import AnalyzerEngine
from presidio_analyzer.nlp_engine import NlpEngineProvider

# Capitalised words that open or close emails but are not names.
_NOT_A_NAME = (
    r"(?!(?:Team|Support|Sir|Madam|Mam|All|There|Everyone|Hackerearth|HackerEarth|Thanks|Regards"
    r"|Please|Kindly|Hope|HR|IST|AI|OA|PFA)\b)"
)
# One name word: Capitalised or ALL CAPS, 2+ letters, optionally *bold*, a whole word.
_NAME_WORD = rf"{_NOT_A_NAME}\*?[A-Z](?:[a-z'-]+|[A-Z]+)\*?(?!\w)"

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Anything else containing "@": @mentions, handles, emails split by a line break, passwords.
_AT_TOKEN = re.compile(r"\S*@\S*")
# Query strings and fragments carry invite tokens and session ids; the host and path stay.
_URL_QUERY = re.compile(r"(https?://[^\s?#]+)[?#]\S*")
# Phone numbers, order/candidate ids and other long digit runs (spaces, dots, dashes allowed).
_LONG_NUMBER = re.compile(r"\+?\d[\d\s().-]{6,}\d|\b\d{5,}\b")
# "Phone: ...", "- Candidate Name - ...": the whole value after a contact label.
_LABELLED_CONTACT = re.compile(
    r"(?im)^([ \t]*[-*•]?[ \t]*(?:(?:candidate |full |first |last |user )?name"
    r"|(?:mobile|phone|contact)(?: no\.?| number)?)[ \t]*[:\-])[^\n]+"
)
# "I am Firstname Lastname", "my teammate, *First Last*": 2+ name words after a cue.
_INTRODUCED_NAME = re.compile(
    r"\b((?i:my name is|i am|i'm|this is|teammate|team leader|colleague|candidate))"
    rf"[ \t,:]+{_NAME_WORD}(?:[ \t]+{_NAME_WORD})+"
)
# "add Jane Mary Doe <EMAIL>": the name written next to an (already redacted) email.
_NAME_BEFORE_EMAIL = re.compile(
    rf"{_NAME_WORD}(?:[ \t]+{_NAME_WORD}){{1,3}}(?=[ \t(\[]*\n?[ \t]*<EMAIL>)"
)
_GREETING_NAME = re.compile(
    rf"(?m)^((?i:hi|hello|hey|dear))[ \t]+{_NAME_WORD}(?:[ \t]+{_NAME_WORD})?"
)
# The sign-off word, then the name on the same line ("Regards,Atul") or the next ones.
_SIGN_OFF_NAME = re.compile(
    r"(?m)^((?i:(?:best |warm |kind )?regards|thanks?(?: ?(?:&|and) regards)?|thank you"
    r"|sincerely|cheers))"
    rf",?[ \t]*(?:\n[ \t]*)*{_NAME_WORD}(?:[ \t]+{_NAME_WORD}){{0,3}}"
)
# A bare name as the last line of a message ("...help.\n\nRanjana").
_TRAILING_SIGNATURE = re.compile(rf"\n[ \t]*{_NAME_WORD}(?:[ \t]+{_NAME_WORD}){{0,2}}[ \t]*\Z")


_NER_MODEL = "en_core_web_md"  # catches lowercase names the small model misses; ~7 ms a message
_NER_MIN_SCORE = 0.5
# Words NER takes for people in support questions: languages, tools, products, integrations.
_NOT_PEOPLE = frozenset(
    word.lower()
    for word in (
        "Java",
        "Python",
        "JavaScript",
        "TypeScript",
        "Ruby",
        "Rust",
        "Go",
        "Golang",
        "Swift",
        "Kotlin",
        "Scala",
        "Julia",
        "Perl",
        "Dart",
        "Elixir",
        "Haskell",
        "Clojure",
        "Groovy",
        "Pascal",
        "Fortran",
        "Lua",
        "Node",
        "React",
        "Angular",
        "Django",
        "Flask",
        "Spring",
        "Selenium",
        "Jupyter",
        "Docker",
        "Kubernetes",
        "HackerEarth",
        "FaceCode",
        "Smart Browser",
        "ChatGPT",
        "Copilot",
        "Claude",
        "Gemini",
        "Greenhouse",
        "Lever",
        "Workday",
        "SmartRecruiters",
        "iCIMS",
        "Zoho",
        "Darwinbox",
        "Slack",
        "Zoom",
        "Chrome",
        "Firefox",
        "Safari",
        "Edge",
    )
)
_PLACEHOLDER = re.compile(r"<[A-Z]+>")


@functools.cache
def _name_analyzer() -> AnalyzerEngine:
    """Loaded on first use (about a second), then shared."""
    nlp_engine = NlpEngineProvider(
        nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": _NER_MODEL}],
        }
    ).create_engine()
    return AnalyzerEngine(nlp_engine=nlp_engine, supported_languages=["en"])


def warm_up() -> None:
    _name_analyzer()


def _redact_names(text: str) -> str:
    findings = _name_analyzer().analyze(
        text=text, language="en", entities=["PERSON"], score_threshold=_NER_MIN_SCORE
    )
    for finding in sorted(findings, key=lambda f: f.start, reverse=True):
        name = text[finding.start : finding.end]
        if name.lower() in _NOT_PEOPLE or _PLACEHOLDER.search(name):
            continue
        text = text[: finding.start] + "<NAME>" + text[finding.end :]
    return text


def redact(text: str) -> str:
    text = _EMAIL.sub("<EMAIL>", text)
    text = _URL_QUERY.sub(r"\1?<REDACTED>", text)
    text = _AT_TOKEN.sub("<HANDLE>", text)
    text = _LABELLED_CONTACT.sub(r"\1 <REDACTED>", text)
    text = _LONG_NUMBER.sub("<NUMBER>", text)
    text = _NAME_BEFORE_EMAIL.sub("<NAME>", text)
    text = _INTRODUCED_NAME.sub(r"\1 <NAME>", text)
    text = _GREETING_NAME.sub(r"\1 <NAME>", text)
    text = _SIGN_OFF_NAME.sub(r"\1,\n<NAME>", text)
    text = _TRAILING_SIGNATURE.sub("\n<NAME>", text)
    return _redact_names(text)


async def aredact(text: str) -> str:
    """redact() off the event loop: name detection takes ~60 ms on a reply, which would stall
    every other open stream on this process."""
    return await asyncio.to_thread(redact, text)
