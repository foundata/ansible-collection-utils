===============================================
foundata.utils Ansible collection Release Notes
===============================================

.. contents:: Topics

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
