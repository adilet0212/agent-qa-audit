"""Reads data/raw_emails/*.txt (input) and data/expected/*.json (DRAFT expectations)."""

import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
RAW_DIR = DATA / "raw_emails"
EXPECTED_DIR = DATA / "expected"


def raw_names() -> list[str]:
    """Every raw email's name, e.g. "unit_trap_kg_01", sorted."""
    return sorted(p.stem for p in RAW_DIR.glob("*.txt"))


def load_raw(name: str) -> dict:
    """The email as the API takes it: subject, receivedAt, body (no messageId).

    File format: line 1 "Subject: ...", line 2 "Received: ...", a blank line, then the body.
    """
    text = (RAW_DIR / f"{name}.txt").read_text(encoding="utf-8")
    subject_line, received_line, _blank, body = text.split("\n", 3)
    return {
        "subject": subject_line.removeprefix("Subject: "),
        "receivedAt": received_line.removeprefix("Received: "),
        # Files end with a newline that isn't part of the email body.
        "body": body.removesuffix("\n"),
    }


def load_expected(name: str) -> dict:
    return json.loads((EXPECTED_DIR / f"{name}.json").read_text(encoding="utf-8"))


def names_where(predicate) -> list[str]:
    """Raw-email names whose DRAFT expectation matches `predicate(expected_dict)`."""
    return [n for n in raw_names() if predicate(load_expected(n))]
