# SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Product message redaction, including independent generated invariants."""

from __future__ import annotations

import html
import json
import random
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import quote, quote_plus

import pytest

from ansible_collections.foundata.utils.plugins.module_utils.text import (
    DEFAULT_MESSAGE_LIMIT,
    MIN_FRAGMENT_LENGTH,
    REDACTION,
    redact,
)


def test_public_defaults() -> None:
    assert DEFAULT_MESSAGE_LIMIT == 512
    assert MIN_FRAGMENT_LENGTH == 8
    assert REDACTION == "********"
    assert redact("!" * 600, []) == "!" * 512


@pytest.mark.parametrize(
    "echo",
    [
        "SyNthetic /<&\"'\\\n\té😀",
        json.dumps("SyNthetic /<&\"'\\\n\té😀")[1:-1],
        json.dumps("SyNthetic /<&\"'\\\n\té😀", ensure_ascii=False)[1:-1],
        json.dumps("SyNthetic /<&\"'\\\n\té😀")[1:-1].replace("/", "\\/"),
        quote("SyNthetic /<&\"'\\\n\té😀"),
        quote("SyNthetic /<&\"'\\\n\té😀", safe=""),
        quote_plus("SyNthetic /<&\"'\\\n\té😀"),
        quote_plus("SyNthetic /<&\"'\\\n\té😀", safe="/"),
        html.escape("SyNthetic /<&\"'\\\n\té😀"),
        html.escape("SyNthetic /<&\"'\\\n\té😀", quote=False),
    ],
)
def test_every_whole_form_and_occurrence(echo: str) -> None:
    secret = "SyNthetic /<&\"'\\\n\té😀"
    assert redact(f"[{echo}] [{echo}]", [secret]) == f"[{REDACTION}] [{REDACTION}]"


@pytest.mark.parametrize(
    ("secret", "echo"),
    [
        ("Synthetic-Token", "sYNTHETIC-tOKEN"),
        ("a b/?", "A%20B%2f%3f"),
        ('a"b', "A&QUOT;B"),
        ("é", "\\U00E9"),
        ("Straße", "STRASSE"),
        ("STRASSE", "Straße"),
        ("Σ", "ς"),
    ],
)
def test_whole_forms_ignore_case(secret: str, echo: str) -> None:
    assert redact(f"[{echo}]", [secret]) == f"[{REDACTION}]"


def test_casefold_matches_only_complete_characters() -> None:
    assert redact("ß", ["s"]) == "ß"
    assert redact("ß", ["ss"]) == REDACTION


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[abcdefgh]", "[********]"),
        ("[abcdefg]", "[abcdefg]"),
        ("[abcdefghij]", "[********]"),
        ("[ABCDEFGH]", "[ABCDEFGH]"),
        ("[abcdefgh] and [cdefghij]", "[********] and [********]"),
    ],
)
def test_plain_fragments_have_a_case_sensitive_length_threshold(
    text: str, expected: str
) -> None:
    assert redact(text, ["!abcdefghij?"]) == expected


def test_webhook_diagnostic_keeps_protocol_words_but_redacts_the_url() -> None:
    endpoint = "hooks.example.invalid/http-relay/synthetic"
    message = (
        "The provided endpoint is invalid, no http or https protocol was specified."
    )
    assert redact(message, [endpoint]) == message
    assert redact(f"{message} {endpoint}", [endpoint]) == f"{message} {REDACTION}"


@pytest.mark.parametrize("secret", ["abcde", "abcdef", "abcdefg"])
def test_short_secret_matches_only_in_full(secret: str) -> None:
    partial = secret[:-1]
    assert redact(f"{partial} x{secret.upper()}y", [secret]) == (
        f"{partial} x{REDACTION}y"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [("abc", "********"), ("zABCdef", "z********def"), ("ab", "ab")],
)
def test_short_secrets_are_whole_occurrences_without_word_boundaries(
    text: str, expected: str
) -> None:
    assert redact(text, ["abc"]) == expected


@pytest.mark.parametrize(
    ("text", "secrets"),
    [
        ("abcdefghijklmnop", ["!abcdefgh?", "!ijklmnop?"]),
        ("abcdefghijkl", ["!abcdefgh?", "!efghijkl?"]),
        ("abcdef", ["abcd", "cdef"]),
        ("aaaaaa", ["aaaa"]),
        ("abcabc", ["abc"]),
    ],
)
def test_touching_and_overlapping_matches_have_one_placeholder(
    text: str, secrets: list[str]
) -> None:
    assert redact(f"[{text}]", secrets) == f"[{REDACTION}]"
    assert redact(f"[{text}]", reversed(secrets)) == f"[{REDACTION}]"


def test_secret_can_be_the_entire_message() -> None:
    assert redact("synthetic complete value", ["synthetic complete value"]) == REDACTION


def test_pem_header_does_not_match_lowercase_diagnostic_fragments() -> None:
    # Synthetic text, not a usable private key.
    pem = "-----BEGIN PRIVATE KEY-----\nQUJDREVGR0hJSktMTU5P\n-----END PRIVATE KEY-----"
    assert redact("Invalid private key", [pem]) == "Invalid private key"
    assert redact("Invalid PRIVATE KEY", [pem]) == "Invalid********"


def test_placeholder_inside_secret_does_not_reprocess_inserted_text() -> None:
    assert redact("[abcdefgh]", ["abcdefgh********ijkl"]) == "[********]"
    assert redact("[abcdefgh********ijkl]", ["abcdefgh********ijkl"]) == "[********]"
    assert redact("[********]", ["********"]) == "[********]"
    assert redact("[original]", ["*"]) == "[original]"


@pytest.mark.parametrize("limit", [1, 3, 4, 8, 12, 16, 20, 32])
def test_match_crossing_output_cut_is_replaced_before_cutting(limit: int) -> None:
    secret = "Synthetic / value"
    for echo in (secret.swapcase(), quote(secret, safe=""), quote_plus(secret)):
        assert redact("!!!" + echo + "?", [secret], limit) == ("!!!********?")[:limit]


@pytest.mark.parametrize("visible", range(1, MIN_FRAGMENT_LENGTH))
def test_fragment_crossing_output_cut_is_replaced_before_cutting(visible: int) -> None:
    fragment = "a" * MIN_FRAGMENT_LENGTH
    prefix = "!" * (DEFAULT_MESSAGE_LIMIT - visible)
    assert redact(prefix + fragment, [f"-{fragment}-"]) == prefix + REDACTION[:visible]


@pytest.mark.parametrize("visible", range(1, MIN_FRAGMENT_LENGTH))
def test_unfinished_fragment_at_lookahead_edge_is_withheld(visible: int) -> None:
    fragment = "a" * MIN_FRAGMENT_LENGTH
    secret = f"-{fragment}-"
    limit = 16
    # Adjacent whole matches shrink to one placeholder. Only part of the
    # fragment fits in the scan, and it cannot start a whole-secret match.
    budget = limit + len(secret)
    prefix = "x" * (budget - visible - 1) + "|"
    assert redact(prefix + fragment, ["x", secret], limit) == REDACTION + "|"
    assert redact(prefix + fragment[:visible], ["x", secret], limit) == (
        REDACTION + "|" + fragment[:visible]
    )


def test_minimum_lookahead_bounds_input_even_without_secrets() -> None:
    limit = 16
    assert redact(" " * limit + "!" * limit, [], limit) == "!" * MIN_FRAGMENT_LENGTH


def test_lookahead_tail_cannot_leak_after_redaction_shrinks_the_prefix() -> None:
    secret = " /" * 30
    echo = quote(secret, safe="")
    text = "abcd" * 25 + echo + echo
    result = redact(text, ["abcd", secret], limit=16)
    assert result == REDACTION


def test_long_input_publishes_only_the_prefix_proved_by_lookahead() -> None:
    assert redact("abcd!" * 1000, ["abcd"], 10) == "********!*"


def test_long_secret_replacement_keeps_proven_following_text() -> None:
    secret = "Synthetic" * 100
    assert redact(secret + "!" * 2000, [secret], 32) == REDACTION + "!" * 24


@pytest.mark.parametrize("number", [*range(32), *range(127, 160)])
def test_control_characters_become_spaces(number: int) -> None:
    assert redact("a" + chr(number) + "b", []) == "a b"


def test_controls_cannot_hide_a_secret_or_create_one_in_the_output() -> None:
    assert redact("[ab\ncd]", ["ab\ncd"]) == "[********]"
    assert redact("[ab\ncd]", ["ab cd"]) == "[********]"
    assert redact("[abcd\nefg]", ["!abcd efg?"]) == "[********]"


def test_strip_and_limit_follow_replacement() -> None:
    assert redact("\0\t  hello\x85 world \x7f", []) == "hello  world"
    assert redact("hello world", [], 7) == "hello w"
    assert redact("    ", ["    "]) == REDACTION
    assert redact(" \t\r\n ", []) == ""
    assert redact("  ab  ", [" ab"]) == REDACTION


def test_list_text_joins_only_strings() -> None:
    assert redact(["one", 3, None, ["nested"], "two"], []) == "one two"
    assert redact(["ab", "cd"], ["ab cd"]) == REDACTION
    assert redact(["!" * 1000, "tail"], [], 12) == "!" * 12


@pytest.mark.parametrize("text", [None, 42, False, {}, (), b"abc", object()])
def test_non_string_text_is_empty(text: object) -> None:
    assert redact(text, ["abc"]) == ""


def test_nested_secret_values_and_generator_without_keys_or_numbers() -> None:
    secrets = [{"public-key": ["alpha", {"nested-key": "bravo"}, 1234, True, ""]}]
    assert redact("alpha bravo public-key nested-key 1234 True", iter(secrets)) == (
        "******** ******** public-key nested-key 1234 True"
    )
    assert redact("alpha", "alpha") == REDACTION
    assert redact("alpha", {"ignored": "alpha"}) == REDACTION


def test_cycles_and_deep_secret_containers_are_finite() -> None:
    cycle: list[Any] = ["alpha"]
    mapping: dict[str, Any] = {"self": cycle, "value": "bravo"}
    cycle.extend([cycle, mapping])
    deep: list[Any] = [cycle]
    for _depth in range(2000):
        deep = [deep]
    assert redact("alpha bravo", deep) == "******** ********"


def test_generator_of_temporary_containers_contributes_every_secret() -> None:
    rng = random.Random(114)
    values = [
        "".join(rng.choices("abcdefghijklmnopqrstuvwxyz", k=10)) for _value in range(30)
    ]
    assert redact("|".join(values), ([value] for value in values)) == "|".join(
        [REDACTION] * len(values)
    )


@pytest.mark.parametrize("secrets", [None, 42, True, [1234, False, None, ""], b"alpha"])
def test_invalid_and_empty_secret_values_are_ignored(secrets: Any) -> None:
    assert redact("alpha 1234 True", secrets) == "alpha 1234 True"


@pytest.mark.parametrize("limit", [None, "12", True, False, 2.5, float("nan"), []])
def test_invalid_limits_use_default(limit: Any) -> None:
    assert redact("!" * 600, [], limit) == "!" * DEFAULT_MESSAGE_LIMIT


@pytest.mark.parametrize("limit", [0, -1, -999])
def test_nonpositive_limits_return_empty(limit: int) -> None:
    assert redact("message", [], limit) == ""


@pytest.mark.parametrize(
    "failure", [ValueError, TypeError, RuntimeError, KeyboardInterrupt, SystemExit]
)
def test_broken_input_protocol_returns_a_bounded_placeholder(
    failure: type[BaseException],
) -> None:
    def broken() -> Iterator[str]:
        yield "alpha"
        raise failure("synthetic input protocol failure")

    assert redact("alpha bravo", broken()) == REDACTION
    assert redact("alpha bravo", broken(), 3) == "***"


def test_unpaired_surrogates_are_supported_without_encoding_errors() -> None:
    assert redact("[\ud800]", ["\ud800"]) == "[********]"
    assert redact("[\\ud800]", ["\ud800"]) == "[********]"


def test_uncovered_transformation_remains_publishable() -> None:
    assert redact("digest: 0123456789", ["synthetic-value"]) == "digest: 0123456789"


def test_four_megabytes_with_a_long_secret_finishes_promptly() -> None:
    secret = "AbCd" * 4096
    text = "[" + secret + "]" + "!" * (4 * 1024 * 1024 - len(secret) - 2)
    started = time.monotonic()
    result = redact(text, [secret])
    elapsed = time.monotonic() - started
    print(f"text.redact: 4 MiB, 16384-character secret: {elapsed:.6f}s")
    assert result == "[********]" + "!" * (DEFAULT_MESSAGE_LIMIT - 10)
    # Broad enough for a loaded host; catches full-input quadratic scans.
    assert elapsed < 10.0


def test_long_overlapping_unicode_secret_finishes_promptly() -> None:
    # URL encoding makes the lookahead much longer than the plain form;
    # every offset in this prefix is an overlapping whole-secret match.
    secret = "é" * 16384
    text = "é" * (2 * 1024 * 1024)
    started = time.monotonic()
    assert redact(text, [secret]) == REDACTION
    elapsed = time.monotonic() - started
    print(f"text.redact: 4 MiB UTF-8, overlapping Unicode secret: {elapsed:.6f}s")
    assert elapsed < 10.0


def test_generated_redaction_matches_independent_character_coverage() -> None:
    rng = random.Random(112)
    for case in range(300):
        secrets = [
            "".join(rng.choices("abcde", k=rng.randrange(MIN_FRAGMENT_LENGTH, 18)))
            for _secret in range(3)
        ]
        text = "".join(rng.choices("abcde! ", k=rng.randrange(1, 90)))
        # Random strings rarely share a long run. Seed both matches and
        # near misses while leaving some messages entirely random.
        if case % 3:
            offset = rng.randrange(len(text) + 1)
            length = rng.randrange(MIN_FRAGMENT_LENGTH - 1, len(secrets[0]) + 1)
            text = text[:offset] + secrets[0][:length] + text[offset:]
        covered: set[int] = set()
        for start in range(len(text)):
            for end in range(start + 1, len(text) + 1):
                candidate = text[start:end]
                if any(
                    candidate.casefold() == secret.casefold()
                    or (len(candidate) >= MIN_FRAGMENT_LENGTH and candidate in secret)
                    for secret in secrets
                ):
                    covered.update(range(start, end))
        expected = ""
        for index, char in enumerate(text):
            if index not in covered:
                expected += char
            elif index - 1 not in covered:
                expected += REDACTION
        result = redact(text, secrets)
        assert result == expected.strip()[:DEFAULT_MESSAGE_LIMIT]
        limit = rng.randrange(1, 25)
        shortened = redact(text, secrets, limit)
        # A bounded scan may stop early at an unfinished match, but must
        # preserve a prefix of the full independently redacted diagnostic.
        assert expected.strip().startswith(shortened)
        assert len(shortened) <= limit
        for outside in result.split(REDACTION):
            for index in range(len(outside) - MIN_FRAGMENT_LENGTH + 1):
                assert all(
                    outside[index : index + MIN_FRAGMENT_LENGTH] not in secret
                    for secret in secrets
                )
        if not covered:
            assert result == text.strip()[:DEFAULT_MESSAGE_LIMIT]


def test_generated_unshared_text_equals_bounded_text() -> None:
    rng = random.Random(113)
    for _case in range(200):
        text = "".join(rng.choices("ABCDE\0\n\x7f\x85 ", k=rng.randrange(100)))
        secret = "".join(rng.choices("vwxyz", k=rng.randrange(MIN_FRAGMENT_LENGTH, 30)))
        clean = "".join(
            " " if ord(char) < 32 or 127 <= ord(char) <= 159 else char for char in text
        )
        limit = rng.randrange(100, 150)
        assert redact(text, [secret], limit) == clean.strip()[:limit]
