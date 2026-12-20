# SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conceal unknown values and malformed containers before core validates or logs them.

Ansible can include the invocation in a validation failure or log it before
the module can reject an option itself. Keep each name for diagnostics and
replace only the value at that position. Registering the input as a secret
would also hide equal public text elsewhere.

Products own their loader, private action inputs, rules for open data and
failure reporting. Mark declared secrets ``no_log=True`` and register them
after concealment. One bad list item can interrupt core's own collection.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import ModuleType
from typing import TYPE_CHECKING, Any

from ansible.module_utils.common.parameters import PASS_VARS

if TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule

_secrets: ModuleType | None
try:
    from ansible.module_utils import secrets as _secrets
except ImportError:
    # Older cores mask the module result using only module.no_log_values.
    _secrets = None

__all__ = ("CONCEALED", "conceal_arguments", "register_argument_secrets")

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


def _by_name(spec: dict[str, Any]) -> dict[str, Any]:
    aliases = {
        alias: option
        for option in spec.values()
        for alias in option.get("aliases") or ()
    }
    return {**aliases, **spec}


def _walk(
    params: dict[str, Any], spec: dict[str, Any], *, root: bool
) -> dict[str, Any]:
    options = _by_name(spec)
    result = {}
    for name, value in params.items():
        if root and name.startswith(_PREFIX) and name[len(_PREFIX) :] in PASS_VARS:
            result[name] = value
            continue
        option = options.get(name)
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
    even empty schemas. Refuse text at these positions without parsing it,
    including text in individual list items. Replace a malformed dictionary
    with an empty list and a malformed list with an empty dictionary so
    core can collect secrets before refusing the shape. The empty list
    also prevents child fallbacks from writing to a malformed dictionary.
    Replace bad list items with ``CONCEALED`` in place, keeping valid siblings
    in order. Core may drop these items and report the replacement type.

    Leave open dictionaries and their text opaque, even malformed text.
    At open dictionary positions replace other non-null types with
    ``CONCEALED``. Preserve declared nulls and all other known input, including
    raw values, public choice errors and lists without suboptions. Core
    still applies defaults and validates the arguments. Decide refusals by
    name, shape or a private failure flag, never by marker equality.

    Supply only one spelling of an option. Giving both a name and its alias
    can change which value core validates. Whole-container comparisons such
    as ``required_if`` see the walked value. Both cases can change whether
    core accepts the task. Prefer a scalar discriminator.

    Decode secret-bearing open map text in the product loader, including
    under aliases. Registering a whole string can leave converted values
    visible. Guard integer options against non-finite numbers, including
    text forms, before core converts them. Call ``register_argument_secrets``
    before returning to core. A bad list item can interrupt core's own
    collection of unrelated secrets.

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


def _secret_strings(value: Any) -> Iterator[str]:
    """Collect JSON values as core does for a declared secret, skipping keys."""
    if isinstance(value, dict):
        for item in value.values():
            yield from _secret_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _secret_strings(item)
    elif isinstance(value, str):
        if value:
            yield value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield str(value)


def _declared_secrets(
    params: dict[str, Any], spec: dict[str, Any], *, private: bool = False
) -> Iterator[str]:
    options = _by_name(spec)
    for name, value in params.items():
        option = options.get(name)
        if option is None:
            continue
        protected = private or option.get("no_log", False)
        children = option.get("options")
        if children is None:
            if protected:
                yield from _secret_strings(value)
            continue
        # Skip refused list items even under a private parent. A bad item
        # must neither contribute a secret nor hide its valid siblings.
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                yield from _declared_secrets(item, children, private=protected)


def register_argument_secrets(module: AnsibleModule) -> None:
    """Register supplied no_log values even when core cannot finish its scan.

    Call in the loader after assigning the result of ``conceal_arguments``
    and decoding secret-bearing open maps, before returning to core. Follow
    declared names and aliases, including descendants of a private parent.
    A secret contributes nonempty strings and numbers as text, excluding
    keys, booleans and nulls. Core handles defaults and fallbacks.

    Update the module's ``no_log_values`` and, where available, core's secret
    registry for controller masking. Leave parameters and the spec unchanged.
    """
    values = set(_declared_secrets(module.params, module.argument_spec))
    module.no_log_values.update(values)
    if _secrets is not None:
        _secrets.register_secrets(values)
