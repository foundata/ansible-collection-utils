# SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conceal unknown values and malformed containers before core validates or logs them.

Ansible can include the invocation in a validation failure or log it before
the module can reject an option itself. Keep each name for diagnostics and
replace only the value at that position. Registering the input as a secret
would also hide equal public text elsewhere.

Products own their loader, private action inputs, rules for open data and
failure reporting. Keep declared secrets marked ``no_log=True`` so core can
protect them after the walk.
"""

from __future__ import annotations

from typing import Any

from ansible.module_utils.common.parameters import PASS_VARS

__all__ = ("CONCEALED", "conceal_arguments")

CONCEALED = "VALUE_SPECIFIED_IN_NO_LOG_PARAMETER"
"""Replacement text. A public option can legitimately contain the same string."""

_PREFIX = "_ansible_"


def _known(value: Any, option: dict[str, Any]) -> Any:
    options = option.get("options")
    if value is None:
        return None
    if option.get("type") == "dict":
        if options is None:
            # Only the product knows the keys and encoding of an open map.
            return value if isinstance(value, (dict, str)) else CONCEALED
        if isinstance(value, dict):
            return _walk(value, options, root=False)
        # Core collects secrets from either a map or a list of maps. An
        # empty list fails dict conversion and gives child fallbacks no
        # parent to write to, even before core checks the parent's type.
        return []
    if (
        option.get("type") == "list"
        and option.get("elements") == "dict"
        and options is not None
    ):
        if not isinstance(value, list):
            # Likewise, an empty map passes collection but fails list conversion.
            return {}
        return [
            _walk(item, options, root=False) if isinstance(item, dict) else CONCEALED
            for item in value
        ]
    return value


def _walk(
    params: dict[str, Any], spec: dict[str, Any], *, root: bool
) -> dict[str, Any]:
    aliases = {
        alias: option
        for option in spec.values()
        for alias in option.get("aliases") or ()
    }
    result = {}
    for name, value in params.items():
        if root and name.startswith(_PREFIX) and name[len(_PREFIX) :] in PASS_VARS:
            result[name] = value
            continue
        option = spec.get(name, aliases.get(name))
        result[name] = CONCEALED if option is None else _known(value, option)
    return result


def conceal_arguments(
    params: dict[str, Any], argument_spec: dict[str, Any]
) -> dict[str, Any]:
    """Conceal unknown values and malformed containers in a fresh mapping.

    Call once on the decoded JSON arguments inside the product's loader,
    before validation, secret registration, invocation logging or results.
    Use string option names and a trusted core spec with unambiguous aliases.
    Invalid specifications and custom Python protocols are outside the contract.
    Reserve core's ``_ansible_`` names at the root. Only suffixes in the running
    core's ``PASS_VARS`` pass through there. At each level exact names take
    precedence over aliases. All supplied names stay visible, so keep secrets
    out of keys. Unknown values become ``CONCEALED`` without inspecting them.

    Walk native dictionaries and lists of dictionaries with suboptions,
    even empty schemas. Never parse text. Replace a malformed dictionary
    with an empty list and a malformed list with an empty dictionary so
    core can collect secrets before refusing the shape. Replace bad list
    items with CONCEALED in place, keeping valid siblings in order. Core
    may drop these items and report the replacement type.

    Leave open dictionaries and their text opaque. Preserve declared nulls
    and all other known input, including raw values, public choice errors
    and lists without suboptions. Core still applies defaults and validates
    the arguments. Decide refusals by name, shape or a private failure flag,
    never by comparing a value to the replacement string.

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
    return _walk(params, argument_spec, root=True)
