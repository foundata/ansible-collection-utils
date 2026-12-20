#!/usr/bin/python
# SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

DOCUMENTATION = r"""
---
module: arguments_probe
short_description: Exercise argument privacy in a module payload
description: "Test-only consumer that returns the public names after validation."
version_added: "2.2.0"
author: "foundata Development Team (@foundata)"
options:
  items:
    description: "Records with public names."
    type: list
    elements: dict
    required: true
    suboptions:
      name:
        description: "Public record name."
        type: str
        required: true
        aliases:
          - label
  token:
    description: "Synthetic secret for core to protect."
    type: str
    required: true
"""

EXAMPLES = r"""
---
- name: "Read a public name through its alias"
  arguments_probe:
    items:
      - label: "example"
    token: "synthetic-input"
"""

RETURN = r"""
---
names:
  description: "Public names in input order."
  type: list
  elements: str
  returned: success
"""

from ansible.module_utils.basic import AnsibleModule

from ansible_collections.foundata.utils.plugins.module_utils.arguments import (
    CONCEALED,
    conceal_arguments,
    register_argument_secrets,
)


class ArgumentModule(AnsibleModule):
    def _load_params(self) -> None:
        super()._load_params()
        items = self.params.get("items")
        check_extra = (
            isinstance(items, list)
            and bool(items)
            and isinstance(items[0], dict)
            and "extra" in items[0]
        )
        self.params = conceal_arguments(self.params, self.argument_spec)
        # Registration can strip invocation. Check the probe's fixed field
        # here and keep both inputs out of the failure before registration.
        # A shape refusal leaves no arguments to inspect.
        if (
            check_extra
            and self.params
            and self.params["items"][0].get("extra") != CONCEALED
        ):
            self.params = {}
            self.fail_json(
                msg="Probe field was left visible. Check the argument loader.",
                exception=None,
            )
        register_argument_secrets(self)


def main() -> None:
    module = ArgumentModule(
        argument_spec={
            "items": {
                "type": "list",
                "elements": "dict",
                "required": True,
                "options": {
                    "name": {"type": "str", "required": True, "aliases": ["label"]}
                },
            },
            "token": {"type": "str", "required": True, "no_log": True},
        },
        supports_check_mode=True,
    )
    module.exit_json(
        changed=False, names=[item["name"] for item in module.params["items"]]
    )


if __name__ == "__main__":
    main()
