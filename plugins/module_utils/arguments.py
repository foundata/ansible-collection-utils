# SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conceal unknown values and refuse invalid argument shapes in the loader.

Ansible can include the invocation in a validation failure or log it before
the module can reject an option itself. Keep unknown names for diagnostics
and replace their values. Under a no_log parent, retain their secret leaves
for registration so core can mask matches in ordinary result fields,
invocations and logs. Keep parameter values out of warnings because older
cores can leave structured warning text unmasked.

Refuse malformed dictionaries and lists of dictionaries with suboptions
(even an empty schema) and wrong native types at private open dictionaries.
Giving core a substitute can run child fallbacks or expose an unrelated
value in a conversion error. Products own their loader, private action
inputs, rules for open data and local refusals.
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


class _RefusedArguments(dict[str, Any]):
    """Carry only the first shape error across the loader's two calls."""

    def __init__(self, path: tuple[str, ...], expected: str) -> None:
        super().__init__()
        self.message = f"Invalid shape for '{'.'.join(path)}'. Supply {expected}."


class _ArgumentsWithSecrets(dict[str, Any]):
    """Keep concealed private leaves out of the mapping's keys and values."""

    def __init__(self, params: dict[str, Any], concealed: set[str]) -> None:
        super().__init__(params)
        self.concealed = concealed


def _known(
    value: Any,
    option: dict[str, Any],
    path: tuple[str, ...],
    concealed: set[str],
    *,
    private: bool,
) -> Any:
    options = option.get("options")
    if options is None:
        # Only the product knows the keys and encoding of an open map.
        if (
            option.get("type") == "dict"
            and value is not None
            and not isinstance(value, (dict, str))
        ):
            # A substitute would lose masking for matches in sibling errors.
            if private:
                return _RefusedArguments(path, "a dictionary")
            return CONCEALED
        return value
    # Core skips type validation for an optional null without a default.
    if value is None and not option.get("required") and option.get("default") is None:
        return None
    if option.get("type") == "dict":
        if not isinstance(value, dict):
            return _RefusedArguments(path, "a dictionary")
        return _walk(value, options, path, concealed, private=private)
    if option.get("type") == "list" and option.get("elements") == "dict":
        if not isinstance(value, list):
            return _RefusedArguments(path, "a list of dictionaries")
        records = []
        for item in value:
            if not isinstance(item, dict):
                return _RefusedArguments(path, "a list of dictionaries")
            record = _walk(item, options, path, concealed, private=private)
            if isinstance(record, _RefusedArguments):
                return record
            records.append(record)
        return records
    return value


def _canonical_names(spec: dict[str, Any]) -> dict[str, str]:
    aliases = {
        alias: name
        for name, option in spec.items()
        for alias in option.get("aliases") or ()
    }
    aliases.update({name: name for name in spec})
    return aliases


def _walk(
    params: dict[str, Any],
    spec: dict[str, Any],
    path: tuple[str, ...],
    concealed: set[str],
    *,
    private: bool = False,
) -> dict[str, Any]:
    names = _canonical_names(spec)
    result = {}
    for name, value in params.items():
        if not path and name.startswith(_PREFIX) and name[len(_PREFIX) :] in PASS_VARS:
            result[name] = value
            continue
        canonical = names.get(name)
        if canonical is None:
            if private:
                concealed.update(_secret_strings(value))
            result[name] = CONCEALED
            continue
        option = spec[canonical]
        walked = _known(
            value,
            option,
            (*path, canonical),
            concealed,
            private=private or option.get("no_log", False),
        )
        if isinstance(walked, _RefusedArguments):
            return walked
        result[name] = walked
    return result


def conceal_arguments(
    params: dict[str, Any], argument_spec: dict[str, Any]
) -> dict[str, Any]:
    """Conceal unknown values or return an empty mapping carrying a refusal.

    Call once on the decoded JSON arguments inside the product's loader,
    before validation, secret registration, invocation logging or results.
    Use string option names and a trusted core spec with unambiguous aliases.
    Invalid specifications and custom Python protocols are outside the contract.
    Reserve core's ``_ansible_`` names at the root. Only suffixes in the running
    core's ``PASS_VARS`` pass through there. At each level exact names take
    precedence over aliases. Keep secrets out of keys because names can stay
    visible. Unknown values become ``CONCEALED``. Only under a ``no_log``
    parent does the returned mapping carry their secret leaves privately
    for registration.

    Walk native dictionaries and lists of dictionaries with suboptions,
    even empty schemas. Stop at the first wrong shape, including a bad list
    item or text, without parsing it. Preserve an optional null where core
    skips the type check.

    Leave open dictionaries and their text opaque, even malformed text.
    Refuse other non-null types at an open dictionary if it or a parent
    has ``no_log``. Otherwise replace them with ``CONCEALED``.
    Preserve all other known input, including raw values, public choice
    errors and lists without suboptions. With valid shapes, core applies
    defaults and validates the arguments. Decide refusals by name, shape
    or a private failure flag, never by marker equality.

    Assign the returned mapping directly to ``module.params`` and keep it
    through ``register_argument_secrets``. Rebuilding a plain dictionary
    or walking twice loses a pending refusal or saved private leaves.
    Omitting the second call or skipping it on an empty mapping also
    bypasses the refusal. If core receives that empty mapping, it has no
    controller flags. Defaults and fallbacks can run with check mode off
    and logging enabled, and the task can silently succeed.

    Supply only one spelling of an option. Giving both a name and its alias
    can change which value core validates. Whole-container comparisons such
    as ``required_if`` see the walked value. Both cases can change whether
    core accepts the task. Prefer a scalar discriminator.

    Decode secret-bearing open map text in the product loader, including
    under aliases. Registering a whole string can leave converted values
    visible. Guard against non-finite numbers and scalar conversions that
    overflow or exceed Python's integer digit limit. Always call
    ``register_argument_secrets`` before returning to core.

    Neither input changes. Walked containers are new, but untouched values
    can be shared. Copy them before editing. The helper keeps no global
    request state, registers no values, performs no I/O and emits no diagnostics.
    It cannot protect earlier decoding errors, identify secrets in public
    fields, enforce product rules or sanitize responses.

    Raises:
        TypeError: If params or argument_spec is not a dictionary.
    """
    if not isinstance(params, dict):
        raise TypeError("params must be a dictionary")
    if not isinstance(argument_spec, dict):
        raise TypeError("argument_spec must be a dictionary")
    concealed: set[str] = set()
    result = _walk(params, argument_spec, (), concealed)
    if concealed and not isinstance(result, _RefusedArguments):
        return _ArgumentsWithSecrets(result, concealed)
    return result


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
    names = _canonical_names(spec)
    for name, value in params.items():
        canonical = names.get(name)
        if canonical is None:
            continue
        option = spec[canonical]
        protected = private or option.get("no_log", False)
        children = option.get("options")
        if children is None:
            if protected:
                yield from _secret_strings(value)
            continue
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                yield from _declared_secrets(item, children, private=protected)


def _can_split(value: str, secret: str) -> bool:
    """Tell whether masking value first can leave a part of secret visible."""
    if value == secret:
        return False
    return value in secret or any(
        secret.endswith(value[:size]) or secret.startswith(value[-size:])
        for size in range(1, min(len(value), len(secret)))
    )


def register_argument_secrets(module: AnsibleModule) -> None:
    """End a refused invocation or register supplied no_log values.

    Call in the loader after assigning the result of ``conceal_arguments``
    and decoding secret-bearing open maps, before returning to core. For a
    malformed dictionary or list of dictionaries with suboptions (even an
    empty schema), or a wrong native type at a private open dictionary,
    call ``fail_json`` with the declared path and expected shape, empty
    arguments and no traceback. Otherwise follow declared names and aliases
    and include unknown values concealed under a private parent.
    A secret contributes nonempty strings and numbers as text, excluding
    keys, booleans and nulls. Products must protect converted and generated
    forms separately, including defaults and fallback values.

    Add the collected strings to the module's ``no_log_values`` and pass
    them to core's secret registry where available. The 2.22.1 registry
    strips surrounding spaces, tabs, carriage returns and newlines and
    drops strings that are then empty. Older cores replace one string
    after the other, so an unknown value that is a part of a declared
    secret, or starts or ends with the other end of one, could leave the
    rest of that secret visible. There, do not register such a value: it
    stays ``CONCEALED`` at its own position, but core does not mask it in
    other fields. Leave parameter values and the spec unchanged.
    """
    if isinstance(module.params, _RefusedArguments):
        # With traceback capture enabled, exception=None adds the call stack.
        module.fail_json(
            msg=module.params.message, invocation={"module_args": {}}, exception=""
        )
    values = set(_declared_secrets(module.params, module.argument_spec))
    if isinstance(module.params, _ArgumentsWithSecrets):
        unknown = set(module.params.concealed)
        module.params.concealed.clear()
        if _secrets is None:
            unknown = {
                value
                for value in unknown
                if not any(_can_split(value, secret) for secret in values)
            }
        values |= unknown
    module.no_log_values.update(values)
    if _secrets is not None:
        _secrets.register_secrets(values)
