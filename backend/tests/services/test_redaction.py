"""Tests for redaction of personal data in free text."""

from services.redaction import redact


def test_redacts_contact_details_and_tokens_but_keeps_meaning():
    text = (
        "Hi Priya Sharma\n"
        "My email is priya.s@example.com, phone +91 98765 43210, candidate id 123456789.\n"
        "Link: https://www.hackerearth.com/challenges/test/?invite=abc123&token=xyz\n"
        "Regards,\nPriya Sharma"
    )

    redacted = redact(text)

    assert redacted == (
        "Hi <NAME>\n"
        "My email is <EMAIL>, phone <NUMBER>, candidate id <NUMBER>.\n"
        "Link: https://www.hackerearth.com/challenges/test/?<REDACTED>\n"
        "Regards,\n<NAME>"
    )


def test_leaves_ordinary_sentences_alone():
    text = "Hello I am unable to start the test. It shows error 403 after 2 minutes."

    assert redact(text) == text


def test_redacts_handles_labelled_contacts_self_introductions_and_short_ids():
    text = (
        "I am Shreya Kapoor, Product Manager\n"
        "Looping in @ravi.k and broken.mail@gmail.\n"
        "Phone Number: 98765 43210\n"
        "Test name: Java Assessment\n"
        "Registration no. 122702"
    )

    assert redact(text) == (
        "I am <NAME>, Product Manager\n"
        "Looping in <HANDLE> and <HANDLE>\n"
        "Phone Number: <REDACTED>\n"
        "Test name: Java Assessment\n"
        "Registration no. <NUMBER>"
    )


def test_keeps_company_and_team_greetings_but_catches_unlabelled_signatures():
    text = (
        "Dear HackerEarth Support Team,\n"
        "Hi Team,\n"
        "My teammate, *Esha Joshi*, got the invite. Please add Jane Mary Doe jane@x.com too.\n"
        "Regards,Atul\n"
        "- Name: Saumyajit Purakayastha\n\n"
        "Ranjana"
    )

    assert redact(text) == (
        "Dear HackerEarth Support Team,\n"
        "Hi Team,\n"
        "My teammate <NAME>, got the invite. Please add <NAME> <EMAIL> too.\n"
        "Regards,\n<NAME>\n"
        "- Name: <REDACTED>\n\n"
        "<NAME>"
    )


def test_catches_sign_off_variants_all_caps_names_and_name_lines_above_emails():
    text = (
        "Panels to add\nRajat Sharma\njane@x.com\n\n"
        "Thanks & Regards,\nAmit Kumar\nThank and regards\nYOHESHWARAN R"
    )

    assert redact(text) == (
        "Panels to add\n<NAME>\n<EMAIL>\n\nThanks & Regards,\n<NAME>\nThank and regards,\n<NAME> R"
    )


def test_names_mid_sentence_are_redacted_even_in_lowercase():
    from services.redaction import redact

    assert redact("my candidate rahul sharma could not open the link") == (
        "my candidate <NAME> could not open the link"
    )
    assert "Natarajan" not in redact("Our test for Priya Natarajan failed yesterday")


def test_languages_and_products_are_not_taken_for_people():
    from services.redaction import redact

    question = "The Java compiler shows an error; does Smart Browser block ChatGPT on Greenhouse?"
    assert redact(question) == question
