# SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bound product messages while replacing supplied request secrets.

Every message follows the same rule, including a secret field's validation:
replace complete secret forms without regard to case, and case-sensitive runs
of at least eight characters shared with a plain secret. Merge touching and
overlapping matches before inserting one fixed placeholder per span. Matching
never examines inserted placeholders, even when a secret contains one.

Whole forms are plain text, JSON string contents, URL quote/quote_plus and
HTML escaping. Case folding preserves original character boundaries. Hashes,
other transformations and encoded fragments sharing no eight-character plain
run are an accepted gap, not grounds to suppress the rest of a message. The
caller supplies all request secrets; this helper does not identify secret
fields, validate product response shapes, log or retain per-call state.

Match both original and control-normalized text, so turning controls into
spaces cannot introduce a visible secret. C0, DEL and C1 become spaces; strip
and truncate only after replacement. Limit input work to a prefix plus enough
lookahead for the longest whole form or fragment window. When input continues,
stop publication before any suffix that could become a match with more input.
Redaction can otherwise shorten the prefix and expose an incomplete encoded
secret at the lookahead's far edge. Proven text after a shrinking replacement
remains publishable; long input can still yield fewer than the requested number
of characters without scanning further to fill the output.
"""

from __future__ import annotations

import html
import json
from collections.abc import Iterable, Iterator
from urllib.parse import quote, quote_plus

DEFAULT_MESSAGE_LIMIT = 512
"""Default maximum output length in characters, matching product diagnostics."""

MIN_FRAGMENT_LENGTH = 8
"""Minimum case-sensitive plain-text run to replace, limiting incidental matches."""

REDACTION = "********"
"""Fixed replacement for each union of touching or overlapping matches."""


def _strings(secrets: object) -> set[str]:
    """Collect string leaves without recursion or repeated container traversal."""
    if isinstance(secrets, (str, dict)):
        stack: list[Iterator[object]] = [iter([secrets])]
    elif isinstance(secrets, Iterable):
        stack = [iter(secrets)]
    else:
        return set()
    # Keep containers alive until traversal ends: a generator can otherwise
    # recycle an object's id and make a different container look like a cycle.
    seen: dict[int, object] = {}
    result: set[str] = set()
    while stack:
        try:
            value = next(stack[-1])
        except StopIteration:
            stack.pop()
            continue
        if isinstance(value, str):
            if value:
                result.add(value)
        elif isinstance(value, (list, dict)) and id(value) not in seen:
            seen[id(value)] = value
            stack.append(iter(value.values() if isinstance(value, dict) else value))
    return result


def _forms(secret: str) -> set[str]:
    """Generate ordinary single encodings, with optional JSON slash escaping."""
    forms = {secret, html.escape(secret), html.escape(secret, quote=False)}
    for ascii_only in (False, True):
        encoded = json.dumps(secret, ensure_ascii=ascii_only)[1:-1]
        forms.update((encoded, encoded.replace("/", "\\/")))
    for safe in ("", "/"):
        forms.add(quote(secret, safe=safe, errors="surrogatepass"))
        forms.add(quote_plus(secret, safe=safe, errors="surrogatepass"))
    return {form.casefold() for form in forms}


def _prefix(text: object, size: int) -> str:
    """Bound the input before matching, also while joining a list's strings."""
    if isinstance(text, str):
        return text[:size]
    if not isinstance(text, list):
        return ""
    parts: list[str] = []
    remaining = size
    for item in text:
        if not isinstance(item, str):
            continue
        if parts:
            parts.append(" ")
            remaining -= 1
        piece = item[:remaining]
        parts.append(piece)
        remaining -= len(piece)
        if remaining <= 0:
            break
    return "".join(parts)


def _form_matches(
    text: str, form: str, truncated: bool
) -> Iterator[tuple[int, int | None]]:
    """Find overlaps and, if truncated, unfinished suffixes with no end yet."""
    fallback = [0] * len(form)
    matched = 0
    for index in range(1, len(form)):
        while matched and form[index] != form[matched]:
            matched = fallback[matched - 1]
        if form[index] == form[matched]:
            matched += 1
        fallback[index] = matched
    matched = 0
    for index, char in enumerate(text):
        while matched and char != form[matched]:
            matched = fallback[matched - 1]
        if char == form[matched]:
            matched += 1
        if matched == len(form):
            yield index + 1 - matched, index + 1
            matched = fallback[matched - 1]
    if truncated:
        # A shorter suffix may start on a character boundary when the longest
        # starts inside a case-fold expansion, so examine the fallback chain.
        while matched:
            yield len(text) - matched, None
            matched = fallback[matched - 1]


def _mark(
    text: str, forms: set[str], windows: set[str], ends: list[int], truncated: bool
) -> int:
    """Record match ends and return the frontier before any unfinished match."""
    folded_parts: list[str] = []
    boundaries = {0: 0}
    offset = 0
    for index, char in enumerate(text):
        folded = char.casefold()
        folded_parts.append(folded)
        offset += len(folded)
        boundaries[offset] = index + 1
    folded_text = "".join(folded_parts)
    frontier = len(text)
    for form in forms:
        for start, end in _form_matches(folded_text, form, truncated):
            if start not in boundaries:
                continue
            if end is None:
                frontier = min(frontier, boundaries[start])
            elif end in boundaries:
                original = boundaries[start]
                ends[original] = max(ends[original], boundaries[end])
    for start in range(len(text) - MIN_FRAGMENT_LENGTH + 1):
        end = start + MIN_FRAGMENT_LENGTH
        if text[start:end] in windows:
            ends[start] = max(ends[start], end)
    if truncated:
        for length in range(1, MIN_FRAGMENT_LENGTH):
            if len(text) >= length and any(
                window.startswith(text[-length:]) for window in windows
            ):
                frontier = min(frontier, len(text) - length)
    return frontier


def _replace(text: str, ends: list[int], frontier: int) -> str:
    """Emit each union once, including a match crossing the publication frontier."""
    parts: list[str] = []
    index = 0
    while index < frontier:
        end = ends[index]
        if end <= index:
            parts.append(text[index])
            index += 1
            continue
        parts.append(REDACTION)
        # Include adjacent intervals as well as overlaps, without sorting or
        # repeatedly rewriting long overlapping matches.
        while index < len(text) and index <= end:
            if index == end and ends[index] <= index:
                break
            end = max(end, ends[index])
            index += 1
    return "".join(parts)


def redact(
    text: object,
    secrets: Iterable[object],
    limit: int = DEFAULT_MESSAGE_LIMIT,
) -> str:
    """Return bounded product text with whole secrets and shared runs replaced.

    Args:
        text: A string or list whose string entries are joined with spaces.
            Other values produce an empty string.
        secrets: A finite iterable; nested lists and dictionaries contribute
            string values, never keys. Empty strings and non-string leaves
            are ignored. A top-level string is one secret, a dictionary
            contributes values, and non-iterable input contributes nothing.
            Cyclic containers are visited once.
        limit: Output character limit. Non-integers and booleans use the
            default; nonpositive integers produce an empty string.

    Complete plain, JSON, URL and HTML forms match by Unicode case folding;
    plain fragments match case-sensitively at MIN_FRAGMENT_LENGTH characters.
    Shorter secrets match only complete occurrences, even within a word.
    Unknown transformations such as hashes are not covered. For example,
    ``Invalid private key`` stays intact for a PEM key whose uppercase header
    shares no eight-character run with that diagnostic.

    C0, DEL and C1 controls become spaces, then the replaced result is stripped
    and cut. A final cut can shorten a placeholder. Only limit plus the longest
    form (at least MIN_FRAGMENT_LENGTH) source characters are matched. If more
    input follows, publication stops before a suffix that could complete a
    match beyond that prefix. Stripping or shrinking replacements can leave
    a shorter result; the helper does not scan further to fill it.

    No input error is logged or propagated. A custom input protocol that raises
    returns a bounded placeholder because its secret inventory could not be
    established, including when it raises SystemExit or KeyboardInterrupt.
    No per-call data is retained.
    """
    size = DEFAULT_MESSAGE_LIMIT
    try:
        if isinstance(limit, int) and not isinstance(limit, bool):
            size = max(0, int(limit))
        if size == 0 or not isinstance(text, (str, list)):
            return ""
        values = _strings(secrets)
        forms = {form for secret in values for form in _forms(secret)}
        windows = {
            secret[start : start + MIN_FRAGMENT_LENGTH]
            for secret in values
            for start in range(len(secret) - MIN_FRAGMENT_LENGTH + 1)
        }
        longest = max(map(len, forms), default=0)
        lookahead = max(MIN_FRAGMENT_LENGTH, longest)
        budget = size + lookahead
        source = _prefix(text, budget + 1)
        truncated = len(source) > budget
        source = source[:budget]
        clean = source.translate(dict.fromkeys([*range(32), *range(127, 160)], " "))
        ends = [0] * len(source)
        frontier = _mark(source, forms, windows, ends, truncated)
        if clean != source:
            frontier = min(frontier, _mark(clean, forms, windows, ends, truncated))
        return _replace(clean, ends, frontier).strip()[:size]
    except BaseException:  # The total input contract also covers exit exceptions.
        return REDACTION[:size]
