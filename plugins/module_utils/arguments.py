# SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conceal refused argument values before core validates or logs them.

Ansible can include the invocation in a validation failure or log it before
the module can reject an option itself. Keep each name for diagnostics and
replace only the value at that position. Registering the input as a secret
would also hide equal public text elsewhere.

Products own their loader, private action inputs, rules for open data and
failure reporting. Keep declared secrets marked ``no_log=True`` so core can
protect them after the walk.
"""

from __future__ import annotations

import warnings
from typing import Any

from ansible.module_utils.common.parameters import PASS_VARS
from ansible.module_utils.common.validation import check_type_dict, check_type_list

__all__ = ("CONCEALED", "conceal_arguments")

CONCEALED = "VALUE_SPECIFIED_IN_NO_LOG_PARAMETER"
"""Replacement text. A public option can legitimately contain the same string."""

_PREFIX = "_ansible_"


def _parse_dictionary(value: Any) -> dict[str, Any] | None:
    try:
        if isinstance(value, str):
            # Core falls back to literal_eval. Python can warn about escapes
            # in an input string before we have concealed the refused values.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                warnings.simplefilter("ignore", DeprecationWarning)
                parsed = check_type_dict(value)
        else:
            parsed = check_type_dict(value)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _dictionary(
    value: Any, options: dict[str, Any] | None, *, keep_text: bool
) -> tuple[Any, bool]:
    parsed = _parse_dictionary(value)
    if parsed is None:
        return CONCEALED, True
    # An open map keeps its original representation for product validation.
    # An empty suboption spec declares no legal keys.
    if options is None:
        return value, False
    result, replaced = _walk(parsed, options, root=False)
    if keep_text and isinstance(value, str) and not replaced:
        return value, False
    return result, replaced


def _passes_dictionary_probe(value: Any, options: dict[str, Any]) -> bool:
    # During no_log collection core treats both container types as one
    # dictionary or a native list of them. Nested aliases are still unresolved.
    for item in value if isinstance(value, list) else [value]:
        parsed = _parse_dictionary(item)
        if parsed is None:
            return False
        for name, option in options.items():
            child = parsed.get(name)
            nested = option.get("options")
            if child is None or nested is None:
                continue
            if option.get("type") == "dict" or (
                option.get("type") == "list" and option.get("elements") == "dict"
            ):
                if not _passes_dictionary_probe(child, nested):
                    return False
    return True


def _dictionaries(
    value: Any, options: dict[str, Any], *, keep_text: bool
) -> tuple[Any, bool]:
    if not isinstance(value, (list, str)):
        return CONCEALED, True
    try:
        items = check_type_list(value)
    except (TypeError, ValueError):
        return CONCEALED, True
    result = []
    replaced = False
    for item in items:
        walked, changed = _dictionary(
            item, options, keep_text=keep_text and isinstance(value, list)
        )
        result.append(walked)
        replaced |= changed
    if isinstance(value, list):
        return result, replaced
    # Before splitting list text, core probes it as one dictionary when
    # collecting no_log values. A quoted comma can make a child invalid
    # only in that first parse. A bad item in the split list already
    # preserves the refusal and the positions of its valid siblings.
    if (
        len(items) > 1
        and all(isinstance(item, dict) for item in result)
        and not _passes_dictionary_probe(value, options)
    ):
        return CONCEALED, True
    if keep_text and not replaced:
        return value, False
    return result, replaced


def _known(value: Any, option: dict[str, Any], *, keep_text: bool) -> tuple[Any, bool]:
    if value is None:
        return None, False
    options = option.get("options")
    if option.get("type") == "dict":
        result, replaced = _dictionary(value, options, keep_text=keep_text)
        if (
            options is not None
            and replaced
            and not isinstance(result, dict)
            and any("fallback" in child for child in options.values())
        ):
            # Core applies child fallbacks before checking the parent type.
            # An empty list still fails dict conversion but has no elements
            # for set_fallbacks to assign to.
            return [], True
        return result, replaced
    if (
        option.get("type") == "list"
        and option.get("elements") == "dict"
        and options is not None
    ):
        return _dictionaries(value, options, keep_text=keep_text)
    return value, False


def _walk(
    params: dict[str, Any], spec: dict[str, Any], *, root: bool
) -> tuple[dict[str, Any], bool]:
    # Core compares a parent in required_if before converting its children.
    # Keep untouched nested text until then. Track replacements explicitly
    # since a supplied value can equal the marker.
    aliases = {
        alias: option
        for option in spec.values()
        for alias in option.get("aliases") or ()
    }
    result = {}
    replaced = False
    for name, value in params.items():
        if root and name.startswith(_PREFIX) and name[len(_PREFIX) :] in PASS_VARS:
            result[name] = value
            continue
        option = spec.get(name, aliases.get(name))
        if option is None:
            result[name] = CONCEALED
            replaced = True
        else:
            result[name], changed = _known(value, option, keep_text=not root)
            replaced |= changed
    return result, replaced


def conceal_arguments(
    params: dict[str, Any], argument_spec: dict[str, Any]
) -> dict[str, Any]:
    """Return a fresh argument mapping with refused positions concealed.

    Call once on the decoded JSON arguments inside the product's loader,
    before validation, secret registration, invocation logging or results.
    Use string option names and a trusted core spec with unambiguous aliases.
    Invalid specifications and custom Python protocols are outside the contract.
    Reserve core's ``_ansible_`` names at the root. Only suffixes in the running
    core's ``PASS_VARS`` pass through there. At each level exact names take
    precedence over aliases. All supplied names stay visible, so keep secrets
    out of keys. Unknown values become ``CONCEALED`` without inspecting them.

    Check dictionary shapes with core. Keep valid open maps and their text
    opaque. Walk dictionaries and lists of dictionaries with suboptions
    (even empty ones), parsing text with core. Replace malformed containers
    or individual bad list items, keeping siblings in order. Before accepting
    split list text, probe the whole string as a dictionary, following declared
    subcontainers by canonical name. A malformed dictionary with a child
    fallback becomes an empty list so core refuses it without trying to
    assign the fallback. The error can name the replacement type.

    Keep untouched nested text for parent comparisons such as ``required_if``.
    Comparisons that include a concealed position see the replacement.
    Preserve declared nulls and all other known input, including raw values, choice
    errors and lists without suboptions. Core still applies defaults and
    validates the arguments. Decide refusals by name, shape or a private
    failure flag, never by comparing a value to the replacement string.

    In the product loader, decode secret-bearing open map text before core
    validates it. Otherwise core registers the whole string for ``no_log``
    and can leave individual values visible. Non-finite numbers are outside
    this helper's scope. Conceal them before core converts integer options.

    Neither input changes. Walked containers are new, but untouched values
    can be shared. Copy them before editing. The helper keeps no request
    state, registers no values, performs no I/O and emits no diagnostics.
    It cannot protect earlier decoding errors, identify secrets in public
    fields, enforce product rules or sanitize responses.

    Raises:
        TypeError: If params or argument_spec is not a dictionary.
    """
    if not isinstance(params, dict):
        raise TypeError("params must be a dictionary")
    if not isinstance(argument_spec, dict):
        raise TypeError("argument_spec must be a dictionary")
    result, _replaced = _walk(params, argument_spec, root=True)
    return result
