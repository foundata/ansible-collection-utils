# SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Execute the documented consumer with real Ansible arguments and JSON exits."""

from __future__ import annotations

import importlib
import json
import socket
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from ansible.module_utils import basic
from ansible.module_utils.common.parameters import PASS_VARS

from ansible_collections.foundata.utils.plugins.module_utils import (
    arguments,
    http_client,
)
from ansible_collections.foundata.utils.plugins.module_utils.arguments import CONCEALED
from ansible_collections.foundata.utils.tests.unit.plugins.module_utils.loopback_server import (
    LoopbackServer,
    response_bytes,
    send_all,
)

INPUT_SECRET = "SYNTHETIC-INPUT-SECRET-129e"
RETURNED_SECRET = "UNKNOWN-RETURNED-SECRET-b912"
README = Path(__file__).resolve().parents[4] / "README.md"

secrets: ModuleType | None
try:
    secrets = importlib.import_module("ansible.module_utils.secrets")
except ModuleNotFoundError as error:
    if error.name != "ansible.module_utils.secrets":
        raise
    secrets = None


def run_example(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    responses: list[Any] | None,
    *,
    logged: list[str] | None = None,
    **options: Any,
) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    params = {
        "api_url": "https://localhost",
        "api_key": INPUT_SECRET,
        "name": "web",
        "_ansible_remote_tmp": "/tmp",
        "_ansible_keep_remote_files": False,
        "_ansible_tracebacks_for": ["error"],
        **options,
    }
    monkeypatch.setattr(
        basic, "_ANSIBLE_ARGS", json.dumps({"ANSIBLE_MODULE_ARGS": params}).encode()
    )
    if hasattr(basic, "_ANSIBLE_PROFILE"):
        monkeypatch.setattr(basic, "_ANSIBLE_PROFILE", "legacy")
    # Let core format the invocation, including integer conversions.
    messages = [] if logged is None else logged
    monkeypatch.setattr(
        basic.AnsibleModule, "log", lambda self, msg, **kwargs: messages.append(msg)
    )
    calls: list[tuple[str, str]] = []
    real_request = http_client.HttpClient.request

    def request(
        self: http_client.HttpClient, method: str, path: str, **kwargs: Any
    ) -> http_client.HttpResponse:
        calls.append((method, path))
        if responses is None:
            return real_request(self, method, path, **kwargs)
        document = responses.pop(0)
        if isinstance(document, Exception):
            raise document
        body = (
            document if isinstance(document, bytes) else json.dumps(document).encode()
        )
        return http_client.HttpResponse(200, {}, body)

    monkeypatch.setattr(http_client.HttpClient, "request", request)
    example = (
        README.read_text(encoding="utf-8")
        .split("```python\n", 1)[1]
        .split("\n```", 1)[0]
    )
    with pytest.raises(SystemExit) as exit_info:
        exec(compile(example, str(README), "exec"), {})
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert exit_info.value.code == int(result.get("failed", False))
    assert RETURNED_SECRET not in output.out + output.err + "".join(messages)
    new_secrets = result.pop("_ansible_new_secrets", None)
    assert new_secrets is None or new_secrets == [INPUT_SECRET]
    visible = json.dumps(result)
    # Core 2.21 accepts the invocation flag and still masks locally.
    if secrets is not None and options.get("_ansible_inject_invocation"):
        visible = secrets.mask_secrets(visible)
    assert INPUT_SECRET not in visible + output.err + "".join(messages)
    assert RETURNED_SECRET not in json.dumps(result)
    return result, calls


def test_example_conceals_unknown_argument_before_any_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    options: dict[str, Any] = {"extra": RETURNED_SECRET}
    if "inject_invocation" in PASS_VARS:
        options["_ansible_inject_invocation"] = True
    result, calls = run_example(monkeypatch, capsys, [], **options)
    assert result["failed"] and "extra" in result["msg"]
    assert result["invocation"]["module_args"]["extra"] == CONCEALED
    assert not calls


def test_example_registers_the_walked_mapping_once_before_validation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    conceal = arguments.conceal_arguments
    register = arguments.register_argument_secrets
    walked = []
    registered = []

    def observe_walk(
        params: dict[str, Any], argument_spec: dict[str, Any]
    ) -> dict[str, Any]:
        result = conceal(params, argument_spec)
        walked.append(result)
        return result

    def observe_registration(module: basic.AnsibleModule) -> None:
        assert not hasattr(module, "validator")
        registered.append(module.params)
        register(module)

    monkeypatch.setattr(arguments, "conceal_arguments", observe_walk)
    monkeypatch.setattr(arguments, "register_argument_secrets", observe_registration)
    result, calls = run_example(monkeypatch, capsys, [], extra=RETURNED_SECRET)
    assert result["failed"] and not calls
    assert len(walked) == len(registered) == 1
    assert registered[0] is walked[0]


@pytest.mark.parametrize("mode", ["unchanged", "changed", "check"])
def test_example_projects_public_fields_on_every_success_path(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    name = "web/a b?c"
    before = {
        "name": name,
        "enabled": mode == "unchanged",
        "old_token": RETURNED_SECRET,
    }
    after = {**before, "enabled": True}
    responses = [before, after, after] if mode == "changed" else [before]
    result, calls = run_example(
        monkeypatch, capsys, responses, name=name, _ansible_check_mode=mode == "check"
    )
    assert result["item"] == {"name": name, "enabled": True}
    assert result["changed"] is (mode != "unchanged")
    assert result["changed_fields"] == ([] if mode == "unchanged" else ["enabled"])
    assert result["verified"] == ("predicted" if mode == "check" else "observed")
    assert [method for method, path in calls] == (
        ["GET", "POST", "GET"] if mode == "changed" else ["GET"]
    )
    assert all(path == "/api/items/web%2Fa%20b%3Fc" for method, path in calls)


@pytest.mark.parametrize(
    "document", [[], {"name": "wrong", "enabled": True}, {"name": "web", "enabled": 1}]
)
def test_example_rejects_malformed_or_mismatched_item(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], document: Any
) -> None:
    result, calls = run_example(monkeypatch, capsys, [document])
    assert result["failed"] and not result["changed"]
    assert result["error_code"] == "invalid_item" and result["outcome"] == "unchanged"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "options, code",
    [
        ({"deadline": 0}, "invalid_deadline"),
        ({"api_url": "not-a-url"}, "invalid_url"),
        ({"name": ".."}, "invalid_name"),
    ],
)
def test_example_catches_preflight_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    options: dict[str, Any],
    code: str,
) -> None:
    result, calls = run_example(monkeypatch, capsys, [], **options)
    assert result["failed"] and not result["changed"]
    assert result["error_code"] == code and result["outcome"] == "unchanged"
    assert not calls


@pytest.mark.parametrize("option", ["timeout", "deadline"])
@pytest.mark.parametrize("value", ["-inf", float("inf"), "NaN"])
def test_example_conceals_nonfinite_integers_before_logging(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    value: str | float,
) -> None:
    logged: list[str] = []
    result, calls = run_example(
        monkeypatch, capsys, [], logged=logged, **{option: value}
    )
    assert result["failed"] and option in result["msg"] and CONCEALED in result["msg"]
    assert not calls and not logged


@pytest.mark.parametrize("option", ["timeout", "deadline"])
def test_example_logs_and_uses_valid_integers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], option: str
) -> None:
    logged: list[str] = []
    result, calls = run_example(
        monkeypatch,
        capsys,
        [{"name": "web", "enabled": True}],
        logged=logged,
        **{option: "45"},
    )
    assert result["verified"] == "observed" and not result["changed"]
    assert [method for method, _path in calls] == ["GET"]
    assert f"{option}=45" in "".join(logged)


@pytest.fixture(params=[None, 640], ids=["configured", "640"])
def digit_limit(request: pytest.FixtureRequest) -> Iterator[int]:
    original = getattr(sys, "get_int_max_str_digits", lambda: 0)()
    if request.param is None:
        yield original
        return
    if not hasattr(sys, "set_int_max_str_digits"):
        pytest.skip("This Python has no configurable integer conversion limit")
    try:
        sys.set_int_max_str_digits(request.param)
        yield sys.get_int_max_str_digits()
    finally:
        sys.set_int_max_str_digits(original)


@pytest.mark.parametrize("option", ["timeout", "deadline"])
def test_example_refuses_decimal_lists_before_logging(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    digit_limit: int,
) -> None:
    for value in ([0, [1], digit_limit or 4300], [0, [], "F"], [0, [4, 5], 0]):
        logged: list[str] = []
        result, calls = run_example(
            monkeypatch, capsys, [], logged=logged, **{option: value}
        )
        assert (
            result["failed"] and option in result["msg"] and CONCEALED in result["msg"]
        )
        assert json.dumps(value) not in json.dumps(result)
        assert not calls and not logged


@pytest.mark.parametrize("option", ["timeout", "deadline"])
def test_example_guards_only_integers_beyond_the_digit_limit(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    digit_limit: int,
) -> None:
    if not digit_limit:
        pytest.skip("Integer conversion has no digit limit")
    logged: list[str] = []
    too_large = f"1e{digit_limit}"
    result, calls = run_example(
        monkeypatch, capsys, [], logged=logged, **{option: too_large}
    )
    assert result["failed"] and option in result["msg"] and CONCEALED in result["msg"]
    assert too_large not in json.dumps(result)
    assert not calls and not logged

    # Core can convert and log this integer. The product then rejects its range.
    result, calls = run_example(
        monkeypatch, capsys, [], logged=logged, **{option: f"1e{digit_limit - 1}"}
    )
    assert result["failed"] and result["error_code"] == f"invalid_{option}"
    assert f"{option}=1" + "0" * (digit_limit - 1) in "".join(logged)
    assert not calls


@pytest.mark.parametrize("stage", ["write", "readback"])
def test_example_retains_attempt_through_parsing_and_readback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stage: str
) -> None:
    item = {"name": "web", "enabled": False}
    responses = [item, b"not json"] if stage == "write" else [item, {}, []]
    result, calls = run_example(monkeypatch, capsys, responses)
    assert result["failed"] and result["changed"]
    assert result["outcome"] == "unknown"
    assert result["error_code"] == (
        "invalid_json" if stage == "write" else "invalid_item"
    )
    assert [method for method, path in calls].count("POST") == 1


def test_example_reports_unknown_after_overlong_write_response(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    digit_limit: int,
) -> None:
    def handler(conn: socket.socket, request: bytes) -> None:
        if request.startswith(b"GET "):
            send_all(conn, response_bytes(200, b'{"name":"web","enabled":false}'))
        else:
            send_all(
                conn,
                response_bytes(
                    201,
                    headers={"Content-Length": "1" + "0" * (digit_limit or 4300)},
                    content_length=False,
                ),
            )

    with LoopbackServer(handler) as server:
        result, calls = run_example(
            monkeypatch, capsys, None, api_url=server.url, use_proxy=False
        )
    assert result["failed"] and result["changed"] and result["outcome"] == "unknown"
    assert (result["error_category"], result["error_code"]) == (
        "transport",
        "http_protocol",
    )
    assert result["http_status"] is None
    assert [method for method, _path in calls] == ["GET", "POST"]
    assert len(server.requests) == 2
    assert server.requests[1].startswith(b"POST ")
