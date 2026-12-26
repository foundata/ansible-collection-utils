===============================================
foundata.utils Ansible collection Release Notes
===============================================

.. contents:: Topics

v2.3.0
======

Minor Changes
-------------

- exec - ``exec_argument_spec()`` accepts the optional arguments ``env_options`` and ``target_env_options``. A module that passes a fixed set of variable names declares them as suboptions and marks only the private ones with ``no_log``. Without the arguments both dictionaries stay open and private, as before.

Bugfixes
--------

- exec - On ansible-core 2.22, modules that declare public environment variables in ``exec.env`` or ``exec.target_env`` no longer mask ordinary values such as the locale ``C`` or the path ``/`` in later play output. Modules that accept arbitrary variable names still mask all values.

v2.2.0
======

Minor Changes
-------------

- arguments - Call ``conceal_arguments`` once in the module loader and always call ``register_argument_secrets`` on the module with that same mapping, even when empty. Together they replace unknown values with ``CONCEALED`` and refuse wrong shapes before ansible-core validates or logs the invocation. This refusal covers dictionaries and lists of dictionaries with suboptions (even an empty schema) and wrong native types at open dictionaries marked ``no_log`` directly or through a parent. Supply native containers and use one spelling per option. Decode secret-bearing open maps before registration. Supplied ``no_log`` values include unknown leaves under private parents, so core can mask matches in ordinary result fields, invocations and logs. Before ansible-core 2.22, an unknown value that overlaps a declared secret stays unregistered, so that it cannot uncover a part of the secret. Keep parameter values out of warnings. Protect converted and generated forms separately.

Bugfixes
--------

- http_client - ``HttpClient.request()`` now raises ``ApiError`` with category ``transport``, code ``http_protocol`` and no HTTP status when Python rejects a response's ``Content-Length`` for exceeding its integer conversion limit, provided the limit stays constant while the module runs. On Python 3.14.11 the same response previously raised an uncaught ``ValueError`` even after an accepted write. Reconcile the target state before retrying a possible write.
- http_client - ``HttpClient.request()`` now raises ``TransportTimeout`` with code ``deadline_exceeded`` when a socket wait times out and the deadline is exhausted by then. The code was ``socket_timeout`` before, even with no budget left. ``socket_timeout`` now always means that one wait exceeded ``timeout`` while budget remained. A product that matches ``socket_timeout`` to detect an exhausted budget must match ``deadline_exceeded`` instead. The category stays ``timeout``.

v2.1.1
======

Bugfixes
--------

- text - ``redact`` no longer replaces ordinary words that a secret happens to contain, such as ``invalid`` and ``http`` for a secret webhook URL. The minimum length of a case-sensitive plain-text fragment it replaces is eight characters instead of four, so a fragment of four to seven characters can now appear in a message. Complete secrets of any length still match in all supported forms.

v2.1.0
======

Minor Changes
-------------

- http_client - The documentation fragment describes ``api_url`` as the address the product collection names, usually the server's root, instead of suggesting a path prefix.
- text - Add ``redact`` to bound product messages and replace complete request secrets in plain, JSON, URL and HTML forms, together with case-sensitive shared plain-text runs of four or more characters. Touching or overlapping matches use one fixed placeholder; unknown transformations such as hashes remain outside the matching contract.

v2.0.0
======

Breaking Changes / Porting Guide
--------------------------------

- http_client - the endpoint option of ``http_argument_spec()`` and of the ``foundata.utils.http_client`` documentation fragment is named ``api_url`` instead of ``url``. A product reads ``module.params["api_url"]``, and its callers and ``module_defaults`` set ``api_url``. The name ``url`` is free for a product's own options. ``HttpClient`` itself is unchanged.

v1.0.1
======

Bugfixes
--------

- http_client - ``HttpClient.request()`` and ``decode_json()`` now annotate their ``body`` as ``bytes | bytearray``. Both already accepted a bytearray at run time, so a product can pass a large request body without a copy and without a cast for its type checker.

v1.0.0
======

Release Summary
---------------

First release of ``foundata.utils``, the shared module utilities of foundata's product collections: ``errors``, ``deadline``, ``http_client`` and ``exec``, and the ``foundata.utils.http_client`` and ``foundata.utils.exec`` documentation fragments.
