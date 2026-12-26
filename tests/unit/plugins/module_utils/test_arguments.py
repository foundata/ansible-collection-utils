# SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check concealment before and through core validation and invocation logging."""

from __future__ import annotations

import importlib
import json
import uuid
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import Mock

import pytest
from ansible.module_utils import basic
from ansible.module_utils.common import warnings
from ansible.module_utils.common.arg_spec import ArgumentSpecValidator
from ansible.module_utils.common.parameters import PASS_VARS

from ansible_collections.foundata.utils.plugins.module_utils.arguments import (
    CONCEALED,
    conceal_arguments,
    register_argument_secrets,
)
from ansible_collections.foundata.utils.plugins.module_utils.exec import (
    exec_argument_spec,
)
from ansible_collections.foundata.utils.tests.integration.targets.arguments.library import (
    arguments_probe,
)

secrets: ModuleType | None
try:
    secrets = importlib.import_module("ansible.module_utils.secrets")
except ModuleNotFoundError:
    secrets = None


@pytest.fixture(autouse=True)
def isolate_secret_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    # A short value registered by plain core can mask unrelated later probes.
    if secrets is not None:
        monkeypatch.setattr(secrets, "_secret_masker", type(secrets._secret_masker)())


def specification() -> dict[str, Any]:
    return {
        "public": {"type": "str", "aliases": ["title"]},
        "state": {"type": "str", "choices": ["present", "absent"]},
        "settings": {
            "type": "dict",
            "aliases": ["config"],
            "options": {
                "label": {"type": "str", "aliases": ["name"]},
                "inner": {"type": "dict", "options": {}},
            },
        },
        "items": {
            "type": "list",
            "elements": "dict",
            "options": {"name": {"type": "str", "aliases": ["label"]}},
        },
        "free": {"type": "dict"},
        "private": {"type": "dict", "no_log": True},
        "secrets": {
            "type": "dict",
            "no_log": True,
            "options": {"token": {"type": "str", "no_log": True}},
        },
    }


def test_walk_preserves_spelling_order_and_controller_scope() -> None:
    assert CONCEALED == "VALUE_SPECIFIED_IN_NO_LOG_PARAMETER"
    params: dict[str, Any] = {
        "_ansible_check_mode": True,
        "_ansible_unknown": {"token": "private"},
        "title": CONCEALED,
        "public": "kept",
        "extra": [{"nested": "private"}],
        "settings": {"label": "blue", "inner": {"extra": None}},
        "config": {"name": "red", "_ansible_check_mode": "private"},
        "items": [
            {"name": "one", "extra": "private"},
            {"label": "two", "extra": "private"},
            {"name": "three"},
        ],
    }
    spec = specification()
    original = deepcopy((params, spec))
    result = conceal_arguments(params, spec)
    assert result == {
        "_ansible_check_mode": True,
        "_ansible_unknown": CONCEALED,
        "title": CONCEALED,
        "public": "kept",
        "extra": CONCEALED,
        "settings": {"label": "blue", "inner": {"extra": CONCEALED}},
        "config": {"name": "red", "_ansible_check_mode": CONCEALED},
        "items": [
            {"name": "one", "extra": CONCEALED},
            {"label": "two", "extra": CONCEALED},
            {"name": "three"},
        ],
    }
    assert list(result) == list(params)
    again = conceal_arguments(params, spec)
    assert result == again and result is not params and again is not result
    result["settings"]["inner"].clear()
    result["items"][0].clear()
    result["items"].pop()
    assert again == conceal_arguments(params, spec)
    assert (params, spec) == original


def test_open_and_unstructured_values_keep_their_representation() -> None:
    params = {
        "enabled": False,
        "count": 0,
        "public": "",
        "free": {"_ansible_check_mode": "local", "anything": None},
        "text": "anything=kept",
        "settings": None,
        "items": [],
        "raw": {"unknown": "kept"},
        "unstructured": [{"unknown": "kept"}, "malformed"],
        "state": "typo",
    }
    spec = {
        **specification(),
        "enabled": {"type": "bool"},
        "count": {"type": "int"},
        "text": {"type": "dict"},
        "raw": {"type": "raw"},
        "unstructured": {"type": "list", "elements": "dict"},
        "omitted": {"type": "str", "required": True},
        "defaulted": {"type": "str", "default": "default"},
    }
    result = conceal_arguments(params, spec)
    assert result == params
    assert result["enabled"] is False
    assert isinstance(result["count"], int) and not isinstance(result["count"], bool)


def test_empty_list_item_schema_conceals_every_value() -> None:
    spec = {"items": {"type": "list", "elements": "dict", "options": {}}}
    assert conceal_arguments({"items": [{"x": 1}]}, spec) == {
        "items": [{"x": CONCEALED}]
    }


@pytest.mark.parametrize("value", [None, "x", "xy", "xyz", ["private"], {"x": 1}])
def test_unknown_values_are_replaced_without_descent(value: Any) -> None:
    assert conceal_arguments({"unknown": value}, {}) == {"unknown": CONCEALED}


def test_bad_open_dictionary_is_concealed() -> None:
    assert conceal_arguments({"free": ["private"]}, specification()) == {
        "free": CONCEALED
    }


@pytest.mark.parametrize("value", [None, "private", ["private"], 1])
def test_bad_root_errors_are_fixed(value: Any) -> None:
    with pytest.raises(TypeError, match=r"^params must be a dictionary$"):
        conceal_arguments(value, {})
    with pytest.raises(TypeError, match=r"^argument_spec must be a dictionary$"):
        conceal_arguments({}, value)


class ArgumentModule(basic.AnsibleModule):
    def _load_params(self) -> None:
        super()._load_params()
        self.params = conceal_arguments(self.params, self.argument_spec)
        register_argument_secrets(self)


def marker() -> str:
    # Core can remember registrations across calls. Keep every probe distinct
    # and equally long so one cannot be a substring of another.
    value = "synthetic-" + uuid.uuid4().hex
    assert masked(value) == value
    return value


def masked(text: str) -> str:
    if secrets is None:
        return text
    return str(secrets.mask_secrets(text))


@dataclass
class Run:
    result: dict[str, Any]
    stdout: str
    stderr: str
    log: str
    operated: bool
    validated: dict[str, Any] | None

    @property
    def args(self) -> dict[str, Any]:
        return self.result["invocation"]["module_args"]

    def check_shape_failure(self, path: str, shape: str) -> None:
        expected: dict[str, Any] = {
            "failed": True,
            "msg": f"Invalid shape for '{path}'. Supply {shape}.",
        }
        # The fixture checks whether this core and run require invocation.
        if "invocation" in self.result:
            expected["invocation"] = {"module_args": {}}
        assert self.result == expected
        assert not self.operated and not self.stderr and self.log == "[]"

    def check_privacy(
        self,
        *refused: str,
        accepted: str | tuple[str, ...] = (),
        concealed_secret: bool = False,
    ) -> None:
        # Check the whole transport, including new registrations, before
        # removing metadata or applying the controller's display mask.
        raw = self.stdout + json.dumps(self.result) + self.stderr + self.log
        for value in refused:
            assert value not in raw
            assert masked(value) == value
        announced = self.result.get("_ansible_new_secrets", [])
        declared = (accepted,) if isinstance(accepted, str) else accepted
        allowed = set(declared)
        if concealed_secret:
            # Core can register the replacement under a no_log parent.
            allowed.add(CONCEALED)
        assert set(announced) <= allowed
        visible = self.result.copy()
        visible.pop("_ansible_new_secrets", None)
        displayed = masked(json.dumps(visible))
        for value in refused:
            assert value not in displayed
        for value in declared:
            if secrets is not None:
                assert value in announced and masked(value) != value
            assert value not in displayed + self.stderr + self.log


RunModule = Callable[..., Run]


@pytest.fixture
def run_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> RunModule:
    sent: list[Any] = []
    if hasattr(basic, "_logging"):
        monkeypatch.setattr(
            basic._logging,
            "log_to_system",
            lambda msg, **kwargs: sent.append([msg, kwargs]),
        )
    else:
        monkeypatch.setattr(basic, "has_journal", False)
        monkeypatch.setattr(
            basic.AnsibleModule, "_log_to_syslog", lambda self, msg: sent.append(msg)
        )

    def run(
        *,
        module_type: type[basic.AnsibleModule] = ArgumentModule,
        entry_point: Callable[[], None] | None = None,
        spec: dict[str, Any] | None = None,
        tracebacks: bool = True,
        inject: bool = True,
        **values: Any,
    ) -> Run:
        sent.clear()
        monkeypatch.setattr(warnings, "_global_warnings", {})
        # A fresh module process has not yet cached its traceback controls.
        monkeypatch.setattr(basic._traceback, "_module_tracebacks_enabled_events", None)
        monkeypatch.setattr(basic, "_PARSED_MODULE_ARGS", None)
        params = {
            "_ansible_remote_tmp": str(tmp_path),
            "_ansible_keep_remote_files": False,
            "_ansible_tracebacks_for": ["error"] if tracebacks else [],
            **values,
        }
        if inject and "inject_invocation" in PASS_VARS:
            params["_ansible_inject_invocation"] = True
        monkeypatch.setattr(
            basic, "_ANSIBLE_ARGS", json.dumps({"ANSIBLE_MODULE_ARGS": params}).encode()
        )
        if hasattr(basic, "_ANSIBLE_PROFILE"):
            monkeypatch.setattr(basic, "_ANSIBLE_PROFILE", "legacy")
        operated = False
        validated = None
        with pytest.raises(SystemExit) as exit_info:
            if entry_point is not None:
                entry_point()
                pytest.fail("The probe returned without a module result")
            module = module_type(
                argument_spec=specification() if spec is None else spec,
                supports_check_mode=True,
            )
            validated = module.params
            if "extra" in (module.params.get("settings") or {}):
                module.fail_json(
                    msg="Unknown setting. Remove settings.extra.",
                    fields=["settings.extra"],
                    error_category="argument",
                    error_code="invalid_field",
                    http_status=None,
                    operation="validate",
                    changed=False,
                    outcome="unchanged",
                    exception=None,
                )
            operated = not module.check_mode
            public = module.params["public"]
            diff = {"diff": {"after": {"public": public}}} if module._diff else {}
            module.exit_json(changed=False, public=public, **diff)
        output = capsys.readouterr()
        result = json.loads(output.out)
        assert exit_info.value.code == (1 if result.get("failed") else 0)
        assert ("invocation" in result) == (
            inject or "inject_invocation" not in PASS_VARS
        )
        assert not result.get("failed") or not operated
        return Run(
            result, output.out, output.err, json.dumps(sent), operated, validated
        )

    return run


@pytest.mark.parametrize(
    "option,value,valid",
    [
        ("public", {"label": "blue"}, True),
        ("public", CONCEALED, True),
        ("free", None, True),
        ("free", {"unknown": None}, True),
        ("free", "a=one,b=two", True),
        ("free", '{"a": "one"}', True),
        ("free", "bad", False),
        ("free", 7, False),
        ("free", ["bad"], False),
        ("config", {"name": "red"}, True),
        ("settings", None, True),
        ("settings", {"label": "red"}, True),
        ("settings", {"inner": {"extra": "bad"}}, False),
        ("items", None, True),
        ("items", [], True),
        ("items", [{"name": "one"}, {"label": "two"}], True),
        ("items", [{"name": "one"}, {"extra": "bad"}], False),
        ("state", None, False),
    ],
)
def test_core_acceptance_and_conversion_survive_the_walk(
    run_module: RunModule, option: str, value: Any, valid: bool
) -> None:
    params = {option: value}
    wrapped = run_module(**params)
    assert wrapped.operated is valid
    control = run_module(module_type=basic.AnsibleModule, **params)
    assert control.operated is valid
    if valid:
        assert wrapped.args == control.args
    else:
        assert control.result["failed"] and wrapped.result["failed"]
        assert option in wrapped.args
        assert option in wrapped.result["msg"] or "dict" in wrapped.result["msg"]


@pytest.mark.parametrize(
    "values,path",
    [
        ({"settings": {"inner": []}}, "settings.inner"),
        ({"settings": 7}, "settings"),
        ({"settings": []}, "settings"),
        ({"items": [{"name": "one"}, []]}, "items"),
        ({"items": [{"name": "one"}, None]}, "items"),
        ({"items": [{"name": "one"}, 7]}, "items"),
        ({"items": {"name": "one"}}, "items"),
        ({"items": 7}, "items"),
    ],
)
def test_wrong_native_shapes_fail_even_when_core_raises(
    run_module: RunModule, values: dict[str, Any], path: str
) -> None:
    wrapped = run_module(**values)
    wrapped.check_shape_failure(
        path, "a list of dictionaries" if path == "items" else "a dictionary"
    )
    try:
        control = run_module(module_type=basic.AnsibleModule, **values)
    except TypeError as error:
        # Core can test membership in the integer while setting child fallbacks.
        assert values == {"settings": 7} and "int" in str(error)
    else:
        assert control.result["failed"]


@pytest.mark.parametrize(
    "values,path",
    [
        ({"settings": "label=synthetic-refused"}, "settings"),
        ({"config": '{"name":"synthetic-refused"}'}, "settings"),
        ({"settings": {"inner": "extra=synthetic-refused"}}, "settings.inner"),
        ({"items": "name=first,name=synthetic-refused"}, "items"),
        ({"items": 'child="{},name=synthetic-refused"'}, "items"),
        (
            {"items": [{"name": "first"}, "label=synthetic-refused", {"name": "last"}]},
            "items",
        ),
        ({"settings": {"records": "name=synthetic-refused"}}, "settings.records"),
        ({"settings": {"records": ["label=synthetic-refused"]}}, "settings.records"),
        (
            {"settings": {"alt": 'inner="extra=synthetic-refused" inner={}'}},
            "settings.child",
        ),
        (
            {"settings": {"alt": r'{"token":"synthetic-refused\u0041suffix"}'}},
            "settings.child",
        ),
        ({"settings": {"alt": r"{'token':'synthetic-refused\q'}"}}, "settings.child"),
    ],
)
def test_closed_container_text_is_refused_without_parsing(
    run_module: RunModule,
    recwarn: pytest.WarningsRecorder,
    values: dict[str, Any],
    path: str,
) -> None:
    spec = specification()
    spec["items"]["options"]["child"] = {"type": "dict", "options": {}}
    spec["settings"]["options"].update(
        records=spec["items"],
        child={
            "type": "dict",
            "aliases": ["alt"],
            "options": {
                "inner": {"type": "dict", "options": {}},
                "token": {"type": "str", "no_log": True},
            },
        },
    )
    run = run_module(spec=spec, **values, _ansible_ignore_unknown_opts=True)
    assert not recwarn
    run.check_privacy("synthetic-refused")
    shape = (
        "a list of dictionaries"
        if path in ("items", "settings.records")
        else "a dictionary"
    )
    run.check_shape_failure(path, shape)


@pytest.mark.parametrize("value", ["{}", ""])
@pytest.mark.parametrize("option", ["settings", "items"])
def test_empty_options_still_require_native_containers(
    run_module: RunModule, option: str, value: str
) -> None:
    spec = specification()
    spec[option]["options"] = {}
    run = run_module(spec=spec, **{option: value})
    run.check_shape_failure(
        option, "a dictionary" if option == "settings" else "a list of dictionaries"
    )


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize(
    "kind,value",
    [
        ("dict", "label=discard"),
        ("dict", CONCEALED),
        ("dict", 0),
        ("dict", False),
        ("dict", 1.5),
        ("dict", [{"label": "discard"}]),
        ("list", "label=discard"),
        ("list", 7),
        ("list", False),
        ("list", 1.5),
        ("list", {"label": "discard"}),
        ("list", [{}, "label=discard", {}]),
        ("list", [CONCEALED]),
        ("list", [7]),
        ("list", [False]),
        ("list", [1.5]),
        ("list", [None]),
        ("list", [["discard"]]),
    ],
)
def test_shape_failure_precedes_sibling_validation_and_registration(
    run_module: RunModule,
    recwarn: pytest.WarningsRecorder,
    kind: str,
    value: Any,
    nested: bool,
) -> None:
    secret, public, invalid, generated, default = (marker() for _index in range(5))
    calls = []

    def fallback() -> str:
        calls.append("fallback")
        return generated

    def convert(text: str) -> str:
        calls.append(text)
        return text

    target: dict[str, Any] = {"type": kind, "aliases": ["alt"], "options": {}}
    if kind == "list":
        target["elements"] = "dict"
    options = {"target": target}
    supplied = {"alt": value}
    if nested:
        options = {
            "rows": {
                "type": "list",
                "elements": "dict",
                "options": {
                    "group": {"type": "dict", "aliases": ["config"], "options": options}
                },
            }
        }
        supplied = {"rows": [{}, {"config": supplied}]}
    spec = {
        "key": {"type": "str", "no_log": True},
        "public": {"type": convert},
        "automatic": {"type": "str", "fallback": (fallback, [])},
        "preset": {"type": convert, "default": default},
        "number": {"type": "int"},
        **options,
    }
    values = {"key": secret, "public": public, "number": invalid, **supplied}
    original = deepcopy((spec, values))
    wrapped = run_module(spec=spec, **values)
    wrapped.check_shape_failure(
        "rows.group.target" if nested else "target",
        "a dictionary" if kind == "dict" else "a list of dictionaries",
    )
    wrapped.check_privacy(secret, public, invalid, generated, default, "discard")
    assert not calls and not recwarn
    assert (spec, values) == original

    plain = run_module(module_type=basic.AnsibleModule, spec=spec, **values)
    assert plain.result["failed"]
    assert calls == ["fallback", public, default]
    assert plain.args["automatic"] == generated and plain.args["preset"] == default


@pytest.mark.parametrize("option", ["items", "settings"])
@pytest.mark.parametrize("required", [False, True])
def test_null_fails_when_core_requires_a_container(
    run_module: RunModule, option: str, required: bool
) -> None:
    spec = specification()
    if required:
        spec[option]["required"] = True
    else:
        spec[option]["default"] = [] if option == "items" else {}
    values = {option: None}
    plain = run_module(module_type=basic.AnsibleModule, spec=spec, **values)
    wrapped = run_module(spec=spec, **values)
    assert plain.result["failed"]
    wrapped.check_shape_failure(
        option, "a list of dictionaries" if option == "items" else "a dictionary"
    )


@pytest.mark.parametrize(
    "option,value",
    [
        ("items", 7),
        ("items", "name=discard"),
        ("items", {"name": "discard"}),
        ("items", [{}, 7]),
        ("settings", "label=discard"),
        ("settings", [{}]),
    ],
)
def test_shape_failure_never_populates_a_child(
    run_module: RunModule, option: str, value: Any
) -> None:
    generated, default = marker(), marker()
    calls = []

    def fallback() -> str:
        calls.append("fallback")
        return generated

    def convert(text: str) -> str:
        calls.append(text)
        return text

    spec = specification()
    spec[option]["no_log"] = True
    spec[option]["options"].update(
        automatic={"type": "str", "no_log": False, "fallback": (fallback, [])},
        preset={"type": convert, "default": default},
        private={"type": "dict", "no_log": True, "default": {"field": default}},
    )
    wrapped = run_module(spec=spec, **{option: value})
    wrapped.check_shape_failure(
        option, "a dictionary" if option == "settings" else "a list of dictionaries"
    )
    wrapped.check_privacy(generated, default, "discard")
    assert not calls


@pytest.mark.parametrize("tracebacks", [False, True])
@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize("option,value", [("settings", [[]]), ("items", 7)])
def test_bad_integer_cannot_displace_the_shape_error(
    run_module: RunModule, tracebacks: bool, private: bool, option: str, value: Any
) -> None:
    spec = {"number": {"type": "int", "no_log": private}, **specification()}
    prefix = marker()
    number = prefix + "'quoted\""
    params = {
        "spec": spec,
        "number": number,
        option: value,
        "inject": False,
        "tracebacks": tracebacks,
    }
    wrapped = run_module(**params)
    wrapped.check_shape_failure(
        option, "a dictionary" if option == "settings" else "a list of dictionaries"
    )
    wrapped.check_privacy(prefix)
    plain = run_module(module_type=basic.AnsibleModule, **params)
    assert plain.result["failed"] and option in plain.result["msg"]
    assert prefix not in plain.result["msg"]
    assert bool(plain.result.get("exception")) is tracebacks


def spec_with_root_secret(*, secret_first: bool) -> dict[str, Any]:
    spec = specification()
    spec["items"]["options"]["child"] = {"type": "dict", "options": {}}
    secret = {"key": {"type": "str", "no_log": True}}
    return {**secret, **spec} if secret_first else {**spec, **secret}


def test_bad_dictionary_with_child_fallback_fails_without_changing_spec(
    run_module: RunModule,
) -> None:
    def fixed_mode() -> str:
        return "blue"

    spec = specification()
    spec["settings"]["options"]["mode"] = {
        "type": "str",
        "fallback": (fixed_mode, []),
    }
    original = deepcopy(spec)
    control = run_module(module_type=basic.AnsibleModule, spec=spec, settings=[])
    wrapped = run_module(spec=spec, settings=[])
    assert control.result["failed"]
    wrapped.check_shape_failure("settings", "a dictionary")

    refused = marker()
    bad = run_module(spec=spec, settings=[{"mode": refused}])
    bad.check_shape_failure("settings", "a dictionary")
    bad.check_privacy(refused)
    for settings, expected in (({}, "blue"), ({"mode": "green"}, "green")):
        control = run_module(
            module_type=basic.AnsibleModule, spec=spec, settings=settings
        )
        wrapped = run_module(spec=spec, settings=settings)
        assert control.operated and wrapped.operated
        assert wrapped.args == control.args
        assert wrapped.args["settings"]["mode"] == expected
    assert spec == original


@pytest.mark.parametrize("option", ["settings", "items"])
@pytest.mark.parametrize("item", [False, True])
def test_child_fallback_cannot_turn_refused_text_into_an_exception(
    run_module: RunModule, option: str, item: bool
) -> None:
    spec = specification()
    spec[option]["options"]["mode"] = {"type": "str", "fallback": (str, ["blue"])}
    refused = marker()
    text = f"mode={refused}"
    run = run_module(spec=spec, **{option: [text] if item else text})
    assert run.result["failed"] and not run.operated
    run.check_privacy(refused)


@pytest.mark.parametrize("mode,valid", [("on", False), ("off", True)])
def test_scalar_dependency_on_a_suboption_survives_the_walk(
    run_module: RunModule, mode: str, valid: bool
) -> None:
    spec = specification()
    spec["settings"]["options"]["confirm"] = {"type": "bool"}
    spec["settings"]["required_if"] = [["label", "on", ["confirm"]]]
    params = {"spec": spec, "settings": {"name": mode}}
    control = run_module(module_type=basic.AnsibleModule, **params)
    wrapped = run_module(**params)
    assert control.operated is wrapped.operated is valid
    assert wrapped.args == control.args
    if not valid:
        assert wrapped.result["failed"] and "confirm" in wrapped.result["msg"]


@pytest.mark.parametrize("value", ["X", "Q7", "R8?"])
def test_short_unknown_values_leave_the_offending_names(
    run_module: RunModule, value: str
) -> None:
    run = run_module(
        public="kept",
        extra=value,
        _ansible_unknown=value,
        settings={"extra": value, "_ansible_check_mode": value},
        items=[{"name": "kept", "extra": value}],
    )
    assert run.result["failed"]
    for name in (
        "_ansible_unknown",
        "settings.extra",
        "settings._ansible_check_mode",
        "items.extra",
    ):
        assert name in run.result["msg"]
    assert run.args["extra"] == run.args["_ansible_unknown"] == CONCEALED
    assert run.args["settings"]["extra"] == CONCEALED
    assert run.args["settings"]["_ansible_check_mode"] == CONCEALED
    assert run.args["items"][0]["extra"] == CONCEALED
    assert run.args["items"][0]["name"] == "kept"


@pytest.mark.parametrize("skip_walk", [False, True])
def test_probe_checks_fixed_field_before_registration(
    run_module: RunModule, monkeypatch: pytest.MonkeyPatch, skip_walk: bool
) -> None:
    accepted, refused = marker(), marker()
    if skip_walk:
        monkeypatch.setattr(
            arguments_probe, "conceal_arguments", lambda params, spec: params
        )
    run = run_module(
        entry_point=arguments_probe.main,
        items=[{"name": "first", "extra": refused}],
        token=accepted,
    )
    assert run.result["failed"] and "names" not in run.result
    assert "Invoked" not in run.log
    if skip_walk:
        assert "Probe field was left visible" in run.result["msg"]
        assert run.args == {}
        run.check_privacy(accepted, refused)
    else:
        assert "items.extra" in run.result["msg"]
        assert run.args["items"][0]["extra"] == CONCEALED
        run.check_privacy(refused, accepted=accepted)


@pytest.mark.parametrize("private_parent", [False, True])
def test_registration_includes_unknown_leaves_only_below_private_parents(
    private_parent: bool,
) -> None:
    previous, unknown = marker(), marker()
    # No unknown value below may overlap a declared one: older cores would
    # not get it.
    leaf, open_value = (f"{marker().replace('0', 'g')}#" for _index in range(2))
    public = "synthetic-public"
    spec = specification()
    spec["items"].update(aliases=["records"], no_log=private_parent)
    spec["items"]["options"]["key"] = {
        "type": "str",
        "aliases": ["ref"],
        "no_log": not private_parent,
    }
    spec["items"]["options"]["child"] = {"type": "dict", "options": {}}
    subtree = {"nested": [unknown, "X", "Q7", "R8?", 0, 3.5, None, False, True, ""]}
    params = conceal_arguments(
        {
            "records": [{"ref": leaf, "child": {"extra": subtree}}],
            "private": {"field": [open_value, -654321987, None, False, ""]},
            "extra": public,
            "public": public,
        },
        spec,
    )
    assert params["records"][0]["child"]["extra"] == params["extra"] == CONCEALED
    assert unknown not in json.dumps(params) and masked(unknown) == unknown
    original = deepcopy((params, spec))
    module = Mock(
        spec=basic.AnsibleModule,
        argument_spec=spec,
        params=params,
        no_log_values={previous},
    )
    register_argument_secrets(module)
    expected = {previous, leaf, open_value, "-654321987"}
    if private_parent:
        expected.update({unknown, "X", "Q7", "R8?", "0", "3.5"})
    assert module.no_log_values == expected
    assert masked(public) == public
    if secrets is not None:
        assert (masked(unknown) != unknown) is private_parent
    assert (module.params, module.argument_spec) == original


def test_refusal_exposes_neither_supplied_nor_converted_secrets(
    run_module: RunModule,
) -> None:
    quoted, escaped = marker(), marker()
    number = "00042190375"
    text = quoted + "'double\""
    nested = escaped + "\\tail"
    spec = specification()
    spec["number"] = {"type": "int", "no_log": True}
    spec["key"] = {"type": "str", "no_log": True}
    spec["settings"]["options"]["token"] = {"type": "str", "no_log": True}
    values = {"number": number, "key": [text], "config": {"token": nested}}

    run = run_module(spec=spec, **values, items=[7])
    run.check_shape_failure("items", "a list of dictionaries")
    # These fragments survive integer conversion, quoting and log escaping.
    run.check_privacy(str(int(number)), quoted, escaped)

    module = Mock(
        spec=basic.AnsibleModule,
        argument_spec=spec,
        params=conceal_arguments(values, spec),
        no_log_values=set(),
    )
    register_argument_secrets(module)
    assert module.no_log_values == {number, text, nested}


@pytest.mark.parametrize("prefix", [[], [{"name": "first", "extra": "discard"}]])
def test_probe_refuses_a_bad_item_before_registration(
    run_module: RunModule, prefix: list[dict[str, str]]
) -> None:
    token, refused = marker(), marker()
    run = run_module(
        entry_point=arguments_probe.main,
        items=[*prefix, f"name={refused}"],
        token=token,
    )
    run.check_shape_failure("items", "a list of dictionaries")
    run.check_privacy(refused, token)


@pytest.mark.parametrize("secret_first", [False, True])
@pytest.mark.parametrize(
    "values",
    [
        {"settings": []},
        {"items": {}},
        {"items": [7]},
        {"items": 'child="{},name=second"'},
    ],
)
def test_malformed_container_never_exposes_a_root_secret(
    run_module: RunModule, values: dict[str, Any], secret_first: bool
) -> None:
    spec = spec_with_root_secret(secret_first=secret_first)
    # Use distinct values so a registration in the control cannot mask a leak.
    plain_key, wrapped_key = marker(), marker()
    plain = run_module(
        module_type=basic.AnsibleModule, spec=spec, key=plain_key, **values
    )
    wrapped = run_module(spec=spec, key=wrapped_key, **values)
    assert plain.result["failed"] and wrapped.result["failed"]
    assert "Invoked" not in plain.log + wrapped.log
    # Core finishes its scan for a single map or a list of maps. Its scan
    # can fail for a bad item or a quoted list, losing even unrelated secrets.
    if values in ({"settings": []}, {"items": {}}):
        plain.check_privacy(accepted=plain_key)
    assert wrapped.args == {}
    wrapped.check_privacy(wrapped_key)


@pytest.mark.parametrize("private_parent", [False, True])
def test_bad_item_discards_siblings_and_uses_declared_names(
    run_module: RunModule, private_parent: bool
) -> None:
    spec = specification()
    spec["items"].update(aliases=["records"], no_log=private_parent)
    spec["items"]["options"]["key"] = {
        "type": "str",
        "aliases": ["credential"],
        "no_log": not private_parent,
    }
    spec["settings"]["options"]["children"] = spec["items"]
    first, last, nested, unknown, refused = (marker() for _index in range(5))
    run = run_module(
        spec=spec,
        private={"values": [nested, None, False, ""]},
        config={
            "records": [
                {"credential": first, "extra": unknown},
                [refused],
                {"key": last},
            ]
        },
    )
    run.check_shape_failure("settings.children", "a list of dictionaries")
    run.check_privacy(unknown, refused, first, last, nested)


@pytest.mark.parametrize("form", ["native", "fields", "json"])
def test_open_secret_map_keeps_core_conversion_and_registration(form: str) -> None:
    value = marker()
    native = {"mode": value}
    supplied = {
        "native": native,
        "fields": f"mode={value}",
        "json": json.dumps(native),
    }[form]
    spec = specification()
    params = {"private": supplied}
    wrapped = conceal_arguments(params, spec)
    assert wrapped == params
    validator = ArgumentSpecValidator(spec)
    for candidate in (params, wrapped):
        result = validator.validate(candidate)
        assert not result.error_messages
        assert result.validated_parameters["private"] == native
        assert result._no_log_values == {
            supplied if isinstance(supplied, str) else value
        }


def test_exec_environment_masks_only_private_variables(run_module: RunModule) -> None:
    private = marker()
    public = "Check /run/user/1000 for LANG C and HOME / on port 8011"
    host = {"XDG_RUNTIME_DIR": "/run/user/1000", "HOME": "/", "DEBUG": 1}
    spec = exec_argument_spec(
        env_options={
            "XDG_RUNTIME_DIR": {"type": "str"},
            "HOME": {"type": "str"},
            "DEBUG": {"type": "int"},
        },
        target_env_options={
            "LANG": {"type": "str"},
            "PRIVATE": {"type": "str", "no_log": True},
        },
    )
    run = run_module(
        spec={**spec, "public": {"type": "str"}},
        exec={
            "kind": "package",
            "user": "test",
            "target_user": "test",
            "env": host,
            "target_env": {"LANG": "C", "PRIVATE": private},
        },
        public=public,
    )
    assert run.operated
    assert run.validated is not None and run.validated["exec"]["env"] == host
    assert run.validated["exec"]["target_env"] == {"LANG": "C", "PRIVATE": private}
    assert masked(run.result["public"]) == masked(run.args["public"]) == public
    assert public in run.log
    assert masked("PLAY RECAP") == "PLAY RECAP"
    run.check_privacy(accepted=private)


@pytest.mark.parametrize("options", [{}, {"LANG": {"type": "str"}}])
def test_closed_exec_env_refuses_unknown_value_and_keeps_target_private(
    run_module: RunModule, options: dict[str, Any]
) -> None:
    refused, private = marker(), marker()
    run = run_module(
        spec=exec_argument_spec(env_options=options),
        exec={
            "kind": "package",
            "user": "test",
            "target_user": "test",
            "env": {"UNKNOWN": refused},
            "target_env": {"OTHER": private},
        },
    )
    assert run.result["failed"] and "UNKNOWN" in run.result["msg"]
    assert run.args["exec"]["env"]["UNKNOWN"] == CONCEALED
    run.check_privacy(refused, accepted=private)


@pytest.mark.parametrize("leaf", [False, True])
@pytest.mark.parametrize("ignore_unknown", [False, True])
def test_declared_secret_is_protected_without_a_secret_parent(
    run_module: RunModule, leaf: bool, ignore_unknown: bool
) -> None:
    accepted, refused = marker(), marker()
    spec = specification()
    options = spec["settings"]["options"] if leaf else spec
    options["token"] = {"type": "str", "no_log": True}
    values = {"token": accepted}
    run = run_module(
        spec=spec,
        extra=refused,
        _ansible_ignore_unknown_opts=ignore_unknown,
        **({"settings": values} if leaf else values),
    )
    assert run.operated is ignore_unknown
    assert ("Invoked" in run.log) is ignore_unknown
    assert run.args["extra"] == CONCEALED
    run.check_privacy(refused, accepted=accepted)


@pytest.mark.parametrize("value", ["broken", "a=one", "{", ""])
def test_open_dictionary_text_is_opaque_even_when_malformed(value: str) -> None:
    params = {"free": value, "private": value}
    assert conceal_arguments(params, specification()) == params


@pytest.mark.parametrize("module_type", [basic.AnsibleModule, ArgumentModule])
def test_optional_open_alias_inherits_privacy_and_accepts_null(
    run_module: RunModule, module_type: type[basic.AnsibleModule]
) -> None:
    spec = specification()
    spec["parent"] = {
        "type": "dict",
        "no_log": True,
        "options": {"metadata": {"type": "dict", "aliases": ["meta"], "no_log": False}},
    }
    run = run_module(module_type=module_type, spec=spec, parent={"meta": None})
    assert run.operated and run.validated is not None
    assert run.validated["parent"]["metadata"] is None
    assert run.args["parent"]["metadata"] is None


@pytest.mark.parametrize("value", [7, 0, False, 1.5, []])
def test_bad_open_secret_map_is_refused_before_registration(
    run_module: RunModule, value: Any
) -> None:
    wrapped = run_module(private=value)
    wrapped.check_shape_failure("private", "a dictionary")
    plain = run_module(module_type=basic.AnsibleModule, private=value)
    assert plain.result["failed"] and "private" in plain.result["msg"]


@pytest.mark.parametrize("inject", [False, True])
@pytest.mark.parametrize("inherited", [False, True])
def test_private_open_map_failure_precedes_a_quoted_sibling_error(
    run_module: RunModule,
    recwarn: pytest.WarningsRecorder,
    inject: bool,
    inherited: bool,
) -> None:
    secret, value = marker(), marker()
    converted = []

    def convert(text: str) -> str:
        converted.append(text)
        return text

    options = {
        "metadata": {"type": "dict", "aliases": ["meta"], "no_log": not inherited}
    }
    supplied: dict[str, Any] = {"meta": [value]}
    if inherited:
        options = {
            "rows": {
                "type": "list",
                "elements": "dict",
                "no_log": True,
                "options": options,
            }
        }
        supplied = {"rows": [supplied]}
    spec = {
        "port": {"type": "int"},
        "public": {"type": convert},
        "key": {"type": "str", "no_log": True},
        **options,
    }
    public = f"row-{value}-name"
    params = {"port": value, "public": public, "key": secret, **supplied}
    wrapped = run_module(spec=spec, inject=inject, **params)
    wrapped.check_shape_failure(
        "rows.metadata" if inherited else "metadata", "a dictionary"
    )
    wrapped.check_privacy(value, secret)
    assert not converted and not recwarn

    plain = run_module(
        module_type=basic.AnsibleModule, spec=spec, inject=inject, **params
    )
    assert plain.result["failed"] and "port" in plain.result["msg"]
    assert converted == [public]
    plain.check_privacy(accepted=(value, secret))
    assert not recwarn


@pytest.mark.parametrize("tracebacks", [False, True])
def test_unwrapped_control_exposes_an_unknown_value(
    run_module: RunModule, tracebacks: bool
) -> None:
    value = marker()
    run = run_module(
        module_type=basic.AnsibleModule, extra=value, tracebacks=tracebacks
    )
    assert run.result["failed"] and "extra" in run.result["msg"]
    assert run.args["extra"] == value and value in run.stdout
    assert bool(run.result.get("exception")) is tracebacks


@pytest.mark.parametrize("tracebacks", [False, True])
@pytest.mark.parametrize("ignore_unknown", [False, True])
@pytest.mark.parametrize("check", [False, True])
def test_core_and_local_refusals_protect_every_output(
    run_module: RunModule, tracebacks: bool, ignore_unknown: bool, check: bool
) -> None:
    root, nested, private, accepted, public = (marker() for _index in range(5))
    run = run_module(
        tracebacks=tracebacks,
        _ansible_ignore_unknown_opts=ignore_unknown,
        _ansible_check_mode=check,
        _ansible_diff=True,
        public=public,
        extra={"token": root},
        settings={"label": "kept", "extra": nested},
        secrets={"token": accepted, "extra": private},
    )
    assert run.result["failed"] and not run.operated
    assert bool(run.result.get("exception")) is tracebacks
    assert run.args["public"] == public and run.args["settings"]["label"] == "kept"
    assert run.args["extra"] == run.args["settings"]["extra"] == CONCEALED
    assert run.args["secrets"]["extra"] == CONCEALED
    run.check_privacy(root, nested, accepted=(accepted, private), concealed_secret=True)
    if ignore_unknown:
        assert public in run.log and "Invoked" in run.log
        assert run.result["fields"] == ["settings.extra"]
        assert run.result["outcome"] == "unchanged" and not run.result["changed"]
    else:
        assert "settings.extra" in run.result["msg"]


@pytest.mark.parametrize("inject", [False, True])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("case", ["unsupported", "ignored", "choice"])
def test_private_unknown_masks_matches_in_public_output_like_core(
    run_module: RunModule,
    recwarn: pytest.WarningsRecorder,
    inject: bool,
    contained: bool,
    case: str,
) -> None:
    spec = specification()
    if case == "choice":
        spec["public"]["choices"] = ["red", "green"]
    for module_type in (basic.AnsibleModule, ArgumentModule):
        # A registration in the control must not mask a leak in the helper.
        value = marker()
        public = f"row-{value}-name" if contained else value
        run = run_module(
            module_type=module_type,
            spec=spec,
            inject=inject,
            public=public,
            secrets={"extra": value},
            _ansible_ignore_unknown_opts=case == "ignored",
        )
        wrapped = module_type is ArgumentModule
        run.check_privacy(accepted=value, concealed_secret=wrapped)
        assert not recwarn and not run.stderr
        if "invocation" in run.result:
            assert "public" in run.args
            if wrapped:
                assert run.args["secrets"]["extra"] == CONCEALED
            if contained:
                assert run.args["public"].startswith("row-")
                assert run.args["public"].endswith("-name")
        if case == "ignored":
            assert run.operated and "public" in run.result
            assert "Invoked" in run.log and "public=" in run.log
        else:
            assert run.result["failed"] and run.log == "[]"
            if case == "choice":
                assert "public" in run.result["msg"] and "red" in run.result["msg"]
            else:
                assert "secrets.extra" in run.result["msg"]


@pytest.mark.parametrize("case", ["ignored", "choice"])
@pytest.mark.parametrize(
    "unknown,public,older,newer",
    [
        ("blue", "a blue sky here", "a ******** here", "a $REDACTED$ here"),
        ("lue sk", "a blue sky here", "a ******** here", "a $REDACTED$ here"),
        ("sky gold", "a blue sky gold", "a ******** gold", "a $REDACTED$"),
        ("gold blue", "a gold blue sky", "a gold ********", "a $REDACTED$"),
        ("blue", "a blue hat", "a blue hat", "a $REDACTED$ hat"),
    ],
)
def test_private_unknown_cannot_split_a_declared_secret(
    run_module: RunModule,
    unknown: str,
    public: str,
    older: str,
    newer: str,
    case: str,
) -> None:
    # Older cores replace one string after the other. Had they the unknown
    # value as well, the order could leave a part of "blue sky" visible.
    spec = specification()
    if case == "choice":
        spec["public"]["choices"] = ["valid"]
    early: set[str] = set()

    class ObservedModule(ArgumentModule):
        def _load_params(self) -> None:
            super()._load_params()
            early.update(self.no_log_values)

    run = run_module(
        module_type=ObservedModule,
        spec=spec,
        public=public,
        secrets={"token": "blue sky", "extra": ["garden", unknown]},
        _ansible_ignore_unknown_opts=case == "ignored",
    )
    expected = older if secrets is None else newer
    assert early == {"blue sky", "garden"} | (set() if secrets is None else {unknown})
    if case == "choice":
        assert masked(run.result["msg"]) == (
            f"value of public must be one of: valid, got: {expected}"
        )
        return
    assert run.operated and run.validated is not None
    assert run.validated["public"] == public
    assert run.validated["secrets"]["extra"] == CONCEALED
    assert masked(run.result["public"]) == masked(run.args["public"]) == expected
    assert f"public={expected}" in run.log


def test_private_unknown_around_a_declared_secret_is_registered(
    run_module: RunModule,
) -> None:
    run = run_module(
        public="a big blue sky today",
        secrets={"token": "blue sky", "extra": "big blue sky"},
        _ansible_ignore_unknown_opts=True,
    )
    assert run.operated
    # The floor masks in set order, so "big" can stay visible there.
    for text in (masked(run.result["public"]), masked(run.args["public"]), run.log):
        assert "blue" not in text and "sky" not in text


@pytest.mark.parametrize("module_type", [basic.AnsibleModule, ArgumentModule])
def test_structured_warning_can_retain_a_masked_public_match(
    run_module: RunModule, module_type: type[basic.AnsibleModule]
) -> None:
    # An ignored password option triggers a real warning from core.
    message = "Module did not set no_log for password"
    run = run_module(
        module_type=module_type,
        public=message,
        secrets={"extra": "did not set"},
        password="unused",
        _ansible_ignore_unknown_opts=True,
    )
    assert run.operated and not run.stderr
    warning = run.result["warnings"][0]["event"]["msg"]
    expected = message.replace(
        "did not set", "********" if secrets is None else "$REDACTED$"
    )
    assert masked(run.result["public"]) == masked(run.args["public"]) == expected
    assert f"public={expected}" in run.log
    if secrets is None:
        assert warning == message
    else:
        assert masked(warning) == expected


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize(
    "public", ["maple-45", "prefix-maple-45-cedar-43-oak-83-suffix"]
)
def test_private_records_preserve_allowed_public_alias_and_mask_all_matches(
    run_module: RunModule, wrapped: bool, public: str
) -> None:
    early: set[str] = set()

    class ObservedModule(ArgumentModule):
        def _load_params(self) -> None:
            super()._load_params()
            early.update(self.no_log_values)

    spec = {
        "public": {"type": "str", "aliases": ["title"], "choices": [public]},
        "rows": {
            "type": "list",
            "elements": "dict",
            "aliases": ["records"],
            "no_log": True,
            "options": {"part": {"type": "dict", "options": {}, "no_log": False}},
        },
    }
    run = run_module(
        module_type=ObservedModule if wrapped else basic.AnsibleModule,
        spec=spec,
        title=public,
        records=[
            {"left": "maple-45", "part": {"unknown": "cedar-43"}},
            {"right": ["oak-83"]},
        ],
        _ansible_ignore_unknown_opts=True,
    )
    assert run.operated and run.validated is not None
    assert run.validated["public"] == run.validated["title"] == public
    if wrapped:
        assert early == {"maple-45", "cedar-43", "oak-83"}
    replacement = "********" if secrets is None else "$REDACTED$"
    if public == "maple-45":
        expected = CONCEALED if secrets is None else replacement
    else:
        expected = f"prefix-{replacement}-{replacement}-{replacement}-suffix"
        assert f"public={expected}" in run.log
    assert masked(run.result["public"]) == masked(run.args["public"]) == expected
    assert masked(run.args["title"]) == expected


@pytest.mark.parametrize("short", ["X", "Q7", "R8?", None])
def test_public_unknown_leaves_equal_public_text_visible_and_unregistered(
    run_module: RunModule, short: str | None
) -> None:
    public = short or marker()
    for module_type in (basic.AnsibleModule, ArgumentModule):
        accepted = marker()
        run = run_module(
            module_type=module_type,
            _ansible_ignore_unknown_opts=True,
            public=public,
            settings={"extra": public},
            secrets={"token": accepted},
        )
        assert run.result["failed"] and run.result["fields"] == ["settings.extra"]
        assert run.args["public"] == public and f"public={public}" in run.log
        expected = CONCEALED if module_type is ArgumentModule else public
        assert run.args["settings"]["extra"] == expected
        assert masked(public) == public
        run.check_privacy(accepted=accepted)


@pytest.mark.parametrize("unrelated", [False, True])
def test_bad_parents_stay_private_alongside_other_errors(
    run_module: RunModule, unrelated: bool
) -> None:
    free, closed, outer, unknown, accepted = (marker() for _index in range(5))
    settings = "label=" + closed + " malformed"
    items = {"unknown": outer}
    for supplied, path, shape in (
        ({"config": settings, "items": items}, "settings", "a dictionary"),
        ({"items": items, "config": settings}, "items", "a list of dictionaries"),
    ):
        run = run_module(
            free=[free],
            **supplied,
            secrets={"token": accepted},
            **({"extra": unknown, "state": "typo"} if unrelated else {}),
        )
        run.check_shape_failure(path, shape)
        run.check_privacy(free, closed, outer, unknown, accepted)


def test_first_private_open_or_closed_shape_error_precedes_fallbacks(
    run_module: RunModule,
) -> None:
    generated = Mock(return_value="computed")
    spec = {
        "metadata": {"type": "dict", "no_log": True, "aliases": ["meta"]},
        "settings": {"type": "dict", "options": {}, "aliases": ["config"]},
        "public": {"type": "str", "fallback": (generated, [])},
    }
    for supplied, path in (
        ({"meta": [], "config": True}, "metadata"),
        ({"config": True, "meta": []}, "settings"),
    ):
        wrapped = run_module(spec=spec, **supplied)
        wrapped.check_shape_failure(path, "a dictionary")
        generated.assert_not_called()
        plain = run_module(module_type=basic.AnsibleModule, spec=spec, **supplied)
        assert plain.result["failed"]
        generated.assert_called_once_with()
        generated.reset_mock()


def test_core_quotes_a_public_choice_typo_alongside_an_unknown_option(
    run_module: RunModule,
) -> None:
    value = marker()
    run = run_module(state="typo", extra=value)
    assert run.result["failed"] and "typo" in run.result["msg"]
    assert run.args["state"] == "typo" and run.args["extra"] == CONCEALED
    run.check_privacy(value)


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("diff", [False, True])
@pytest.mark.parametrize("inject", [False, True])
def test_success_preserves_core_controls_and_declared_secrets(
    run_module: RunModule, check: bool, diff: bool, inject: bool
) -> None:
    public, accepted = marker(), marker()
    run = run_module(
        inject=inject,
        _ansible_check_mode=check,
        _ansible_diff=diff,
        title=public,
        secrets={"token": accepted},
    )
    assert not run.result.get("failed") and not run.result["changed"]
    assert run.operated is not check
    assert public in run.log and run.result["public"] == public
    if inject:
        assert run.args["title"] == run.args["public"] == public
    if diff:
        assert run.result["diff"] == {"after": {"public": public}}
    else:
        assert "diff" not in run.result
    run.check_privacy(accepted=accepted)


def test_alias_warning_remains_available_during_a_refusal(
    run_module: RunModule,
) -> None:
    value = marker()
    run = run_module(title="blue", public="red", extra=value)
    assert run.result["failed"] and "extra" in run.result["msg"]
    warning = json.dumps(run.result["warnings"])
    assert "public" in warning and "title" in warning
    run.check_privacy(value)
