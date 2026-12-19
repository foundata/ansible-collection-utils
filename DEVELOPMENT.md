# Development

<!--
SPDX-FileCopyrightText: foundata GmbH <https://foundata.com>
SPDX-License-Identifier: GPL-3.0-or-later
-->

Changes follow foundata's
[Ansible module guide](https://foundata.com/en/guidelines/ansible-modules/), in
particular its rules for shared code and documentation fragments. Each module
utility's docstring states the rules it enforces and why; a change keeps them
or revises them there.

## Table of contents<a id="toc"></a>

- [Prerequisites](#prerequisites)
- [Checks](#checks)
- [Boundaries](#boundaries)
- [Changing a helper](#helper-changes)
- [Consumers of an unreleased revision](#consumers)
- [Unit test iteration](#test-iteration)
- [Troubleshooting](#troubleshooting)
- [Releases](#releases)

## Prerequisites<a id="prerequisites"></a>

- [uv](https://docs.astral.sh/uv/), or [nox](https://nox.thea.codes/) with
  [antsibull-nox](https://docs.ansible.com/projects/antsibull-nox/) in one
  Python environment.
- [Podman](https://podman.io/) or Docker for the container-backed `ansible-test`
  sessions. With both installed, nox uses Podman; set
  `ANTSIBULL_NOX_CONTAINER_ENGINE`, for example to `auto-prefer-docker`, to
  prefer Docker.

This utility collection has no product endpoint or Molecule scenario.

Use an Ansible version matching [`meta/runtime.yml`](./meta/runtime.yml).
Collection dependencies are declared in [`galaxy.yml`](./galaxy.yml).

## Checks<a id="checks"></a>

Run the checks from the collection's Git root. With
[nox installed](#prerequisites), `nox` replaces `uv run noxfile.py`.

```bash
uv run noxfile.py                 # format, then run default checks
CI=true uv run noxfile.py         # check only
uv run noxfile.py -l              # list sessions
uv run noxfile.py -s lint         # Python, plugin YAML and typed unit tests
uv run noxfile.py -s helper-lint  # Python helpers
uv run noxfile.py -s ansible-test-sanity
uv run noxfile.py -s ansible-test-units
uv run noxfile.py -s ansible-test-integration
```

Among the default sessions:

- `runtime-check` installs the built collection in isolation and keeps only what
  ships: `meta/`, `plugins/`, `roles/` and `playbooks/`. It checks Python
  imports, module documentation, role loading and syntax, and the roles'
  documentation as `ansible-doc -t role` shows it, then runs the unit tests
  against that installation. To check the exact archive of a
  [release](#releases):

  ```sh
  uv run noxfile.py -s runtime-check -- --artifact /path/to/collection.tar.gz
  ```

- `ansible-lint` runs with foundata's rules from `ansible-lint-foundata`,
  after checking that the rules the configuration enables are active. With
  `nox --no-venv` and the extension missing, it warns and runs only the stock
  rules.
- `ansible-lint` only reports, with or without `CI=true`; correct its findings
  by hand. Its fix mode is not available: ansible-lint refuses it with this
  project's `.yamllint`, whose brace and comment rules its formatter cannot
  meet, and says so in every run.
- `ansible-lint` also checks the examples: each fenced `yaml` or `yml` block of
  `README.md` and the roles' READMEs that holds a list of plays or tasks, and
  each module's `EXAMPLES`. It lists the other blocks, such as variables or
  inventories, as skipped. A block that is not valid YAML fails with its source
  and line, and so does an option that a task gives one of the collection's own
  modules and that `ansible-doc` does not document. It lints a copy of each
  example in `.nox/ansible-lint/tmp/examples/`, named after its source and the
  line that opens it; a finding's line is the source's. Nothing fixes the
  copies, so correct the source; `# noqa` works in an example as anywhere. With
  `nox --no-venv` the examples are not linted.
- `helper-lint` checks the Python outside `plugins/` with
  [ruff.toml](./ruff.toml): `extensions/molecule/`, the roles' `files/`,
  `tools/`, `scripts/` and `tests/` apart from `tests/unit/`,
  `tests/integration/` and `tests/output/`. Add it to CI configurations that
  list sessions explicitly.
- `docs` is a default session while a role has `meta/argument_specs.yml`.
  [DocSmith](https://foundata.com/en/projects/ansible-docsmith/) validates the
  argument specs and writes the variable documentation into the marked regions
  of the READMEs and beside the variables in `defaults/`, formatted by rumdl as
  `.ansible-docsmith.toml` configures. Without such a role, the session does
  nothing and says so.

Put the collection's own pytest suites below `tests/unit/` so ansible-test
runs them. Other Python below `tests/` is linted by `helper-lint` but is not
run as a test suite.

A plain run applies the project's own rewrites before checking: Python and
Markdown formatting. With `CI=true` every
session only checks. The default sessions also validate the changelog fragments
and the generated `changelogs/changelog.yaml`, each on its own. Except for
`helper-lint`, arguments after `--` go to the session's tool unchanged.

Session definitions: [noxfile.py](noxfile.py).
Built-in session settings: [antsibull-nox.toml](antsibull-nox.toml).
Run one nox chain at a time per container store. While editing, run the
sessions of one ansible-core release, such as
`uv run noxfile.py -s ansible-test-sanity-2.21` (`-l` lists them), and the
default sessions before a commit.

Below a deep checkout, nox gives each session a short symbolic link as
`TMPDIR`, because Unix socket paths are limited in length. A test of code that
refuses symbolic links in a path resolves `TMPDIR` first.

Without `TMPDIR`, the sessions use `/var/tmp/nox-<uid>` instead of `/tmp`, which
is often a small tmpfs. Every run shares this directory, and only you may use
it. Nox warns and keeps `/tmp` when the directory has another owner or other
permissions.

Select the `ansible-test-*` meta sessions by name. Tags select nothing:
antsibull-nox registers them for its CI matrix generator only. `-l` also lists
the single lanes; run one by its name, for example
`uv run noxfile.py -s ansible-test-units-2.21-3.14`.

Set `max_version` in the ansible-test session configuration to omit an
unreleased series; otherwise its lane installs the GitHub stable branch before a
PyPI release.

The unit and integration lanes cover every admitted ansible-core version, each
on its payload floor and upper Python as `antsibull-nox.toml` sets them. The
`http_client` unit tests drive a scripted loopback server through stalled,
trickled, redirected, oversized, compressed, short and malformed responses and
TLS with a certificate that `openssl` generates per run; a fake opener raises
every exception type of `open_url`. The `errors` tests run a real
`AnsibleModule` with a synthetic secret, with traceback capture from 2.19 on,
beside a control that shows the leak without `exception=None`. The `arguments`
tests compare validation with and without concealment, capture invocation logs
and check raw results, secret registrations and controller masking separately.
The integration targets drive test-only consumer modules through real tasks. The
`exec` target needs GNU coreutils. None of these tests qualifies a product.

## Boundaries<a id="boundaries"></a>

This collection was rendered from the `collection_default` variant of
[foundata's Ansible skeletons](https://foundata.com/en/projects/ansible-skeletons/)
and follows the check tooling of the `collection_modules_appliance` variant,
which replaced `collection_modules_grid`.
Licensing, the changelog configuration, `tests/config.yml`, `.ansible-lint`,
`.yamllint` and `noxfile.py` come from the skeleton, and skeleton changes reach
them as backports. A plugin-only collection differs from the render:

- It has no `roles/`, `FIXME.md`, `requirements.txt` or `extensions/molecule`.
  Molecule needs a target to converge, and a utility collection has none.
- `noxfile.py` leaves out the `import-check` and `molecule` sessions of the
  module skeletons. `import-check` expects modules in the archive, and there is
  no Molecule scenario; `build-import-check` runs the Galaxy importer instead.
- `antsibull-nox.toml` adds the `lint`, `ansible_test_units` and
  `ansible_test_integration_w_default_container` sessions, which `ruff.toml`
  and `.mypy.ini` configure.

`foundata.utils` owns product-independent mechanics and nothing else:

```text
plugins/module_utils/arguments.py     concealment of refused argument values
plugins/module_utils/errors.py        exception base, error schema, safe failure
plugins/module_utils/deadline.py      one monotonic budget per operation
plugins/module_utils/http_client.py   bounded byte transport over open_url
plugins/module_utils/exec.py          supervised byte commands and locator records
plugins/doc_fragments/http_client.py  the mechanical connection options
plugins/doc_fragments/exec.py         the mechanical execution locator options
tests/unit/plugins/module_utils/      unit tests and a loopback server
tests/integration/targets/            test-only consumer modules and a server process
```

`http_client` and `exec` import `deadline` and `errors` independently, so a
module payload carries only what it uses. [`arguments`](./README.md#arguments)
walks the core argument specification. Each product owns its module subclass,
action metadata, checks inside open data, request secrets and refusal messages.

Each helper is published with at least one product consumer that passed its
installed-artifact acceptance with it. A second consumer shows that an
interface is general rather than one product's shape:

- `errors`, `deadline`, `http_client` and the `foundata.utils.http_client`
  fragment serve `foundata.opnsense` and `foundata.zammad`, so they have their
  second consumer.
- `exec` and the `foundata.utils.exec` fragment serve `foundata.zammad`. They
  wait for `foundata.nextcloud` and its `occ` commands as the second consumer.
- Qualification of `arguments` is pending. Start with `foundata.zammad` and
  `foundata.opnsense` as the first two consumers. Include `foundata.bootimus`,
  `foundata.nextcloud` and `foundata.zfs` in the archive checks. Each candidate
  must actually call `conceal_arguments` from its loader to qualify the helper.

## Changing a helper<a id="helper-changes"></a>

The README's [included content](./README.md#content) lists the supported
symbols. Names with a leading underscore and incidental imports are internal.
Signatures, exceptions, defaults, error codes and fragment options of the listed
symbols are versioned: a change that breaks one needs a new major version, and
the consumers pin `foundata.utils` below the next major version.

Add a changelog fragment for every user-visible change, as
[`CONTRIBUTING.md`](./CONTRIBUTING.md#submitting-changes) describes. Before
publication, every consumer that [Boundaries](#boundaries) names qualifies the
release archive, as step 5 of [Releases](#releases) describes.

## Consumers of an unreleased revision<a id="consumers"></a>

A product collection that tests against an unreleased revision of
`foundata.utils` serves it from a tree on `ANSIBLE_COLLECTIONS_PATH`: build this
collection with `ansible-galaxy collection build`, install the archive into a
run-owned path with `ansible-galaxy collection install -p <path>`, and export
`ANSIBLE_COLLECTIONS_PATH=<path>` for the consumer's checks. antsibull-nox
resolves collections through `ansible-galaxy collection list`, so every session,
the `ansible-test` lanes included, sees the copy. Do not put local paths into
`antsibull-nox.toml`. The `import-check` session of a consumer fails until the
`foundata.utils` revision it needs resolves from that path.

## Unit test iteration<a id="test-iteration"></a>

For quick iteration, run the unit tests directly with `pytest` and
ansible-core in one Python environment. The TLS cases need the `openssl`
command, and some `exec` cases use GNU `timeout`. The tests import this
collection as `ansible_collections.foundata.utils`, so link the checkout into a
scratch tree first. From the collection root:

```sh
scratch="$(mktemp -d)"
mkdir -p "${scratch}/ansible_collections/foundata"
ln -s "$(pwd)" "${scratch}/ansible_collections/foundata/utils"
PYTHONPATH="${scratch}" python -m pytest tests/unit -s --import-mode=importlib
```

The `-s` flag prints the measured times of the loopback transport cases. The
`ansible-test-units` lanes remain the reference, because they cover every
admitted ansible-core and Python pair.

## Troubleshooting<a id="troubleshooting"></a>

To recover a short-path directory left by a killed Nox invocation, find it as
`nox.*` below `XDG_RUNTIME_DIR`, or below `/var/tmp` without one;
`uv run noxfile.py` leaves two. Read its `owner.json` at the exact path. It
records the path, the creator's host, PID and creation time and the directory's
device and inode. On that host, the invocation ended if no process has the PID
or the process holding it started after the creation time. Also confirm that
none of your processes has the path in its environment or working directory,
because a session's children outlive Nox. Compare the path without following
links. It holds only `owner.json` and numbered links to temporary directories.
Delete those entries by name, keep the link targets, and remove the directory
with `rmdir`. Leave symlinked or replaced paths and uncertain creators for
investigation. Nox itself removes only the unchanged directory its invocation
created.

A killed Nox invocation can also leave `antsibull-nox-*` directories below
`TMPDIR`, by default `/var/tmp/nox-<uid>`. Delete them when no Nox invocation of
yours runs.

## Releases<a id="releases"></a>

Each change users notice adds a fragment to `changelogs/fragments/`;
`00-fragment-template.txt` lists the sections. `release` turns the fragments
into `CHANGELOG.rst` and `changelogs/changelog.yaml`, so neither file is edited
by hand.

Releases require `releasing>=8,<9` for the `release` command. Install the
development requirement in the maintainer's Python environment:

```sh
python -m pip install -r requirements-dev.txt
```

`release build` runs the committed revision's Ansible sanity tests before
building the archive.

Antsibull's configuration is in
[`changelogs/config.yaml`](./changelogs/config.yaml). Release metadata comes
from [`galaxy.yml`](./galaxy.yml) and [`.releasing.toml`](./.releasing.toml).

Maintainers use foundata's
[Ansible collection release procedure](https://github.com/foundata/releasing/blob/main/docs/ansible-collections.md).
It covers release preparation, building from the committed revision, publication
to Ansible Galaxy, and verification. Publishing requires the maintainer's Galaxy
and GitHub credentials.

A release of this collection consists of:

- one Semantic Versioning `X.Y.Z` version in [`galaxy.yml`](./galaxy.yml)
- its changelog entry, which antsibull-changelog generates from
  `changelogs/fragments/`
- one `vX.Y.Z` Git tag and one GitHub release for that tag
- the collection archive, published on Ansible Galaxy.

The maintainer needs foundata's `release` command, `ansible-galaxy`,
`antsibull-changelog`, an authenticated `gh`, a Galaxy API token and push
access. `build_ignore` keeps `.releasing.toml` out of the archive. The commands
below need Bash.

Galaxy accepts a version once and never replaces it, so every check after step
4 runs against the archive built there. A helper is published only after at
least one product collection passed its installed-artifact acceptance with it;
[Boundaries](#boundaries) names the consumers.

1. **Run the checks and decide the version.** Every session must pass before
   the release starts.

   ```bash
   version="<CHANGEME version>" # major.minor.patch

   CI=true uv run noxfile.py
   uv run noxfile.py -s ansible-test-sanity
   uv run noxfile.py -s ansible-test-units
   uv run noxfile.py -s ansible-test-integration
   ```

   A change that breaks a versioned interface needs a new major version; see
   [Changing a helper](#helper-changes).

2. **Move the version and the changelog to the new release.**

   ```bash
   release version bump "${version}"
   release changelog release "${version}"
   release changelog check --version "${version}"
   release changelog show "${version}"
   ```

   `changelog show` prints the entry that the GitHub release will carry.

3. **Review and commit the release preparation.** The tag will name this
   commit.

   ```bash
   git diff
   git add --all
   git commit -m "release: prepare ${version}"
   git status --short # must print nothing
   ```

4. **Build from the committed revision.**

   ```bash
   dist="../dist-${version}"
   release build --out "${dist}" --expect "${version}"
   sha256sum "${dist}"/*.tar.gz
   ```

   `build` refuses an existing output directory. Remove it before a rebuild.
   `dist` is a fixed path beside the checkout, so after an interruption, set
   `version` and `dist` again in a new shell and continue with the next step.

5. **Qualify the built archive with its consumers.** Install the archive from
   `${dist}` into a fresh collections path and run each consumer's default
   checks, integration targets and Molecule scenario against it, as
   [Consumers of an unreleased revision](#consumers) describes, on the lowest
   supported ansible-core series and on the newest release. The consumers'
   `import-check` sessions resolve the documentation fragments they use from
   that path. Record the archive checksum with the consumer results. A failure
   needs a fix, a new preparation commit and a new build.

6. **Tag the built revision, then push branch and tag.**

   ```bash
   release tag create "${version}" --manifest "${dist}/artifacts.json"
   release push "${version}"
   ```

7. **Publish the validated archive on Galaxy.** Keep the token out of shell
   history and process arguments:

   ```bash
   export ANSIBLE_GALAXY_SERVER_LIST=galaxy
   export ANSIBLE_GALAXY_SERVER_GALAXY_URL=https://galaxy.ansible.com/api/
   printf 'Galaxy API token: '
   read -rs ANSIBLE_GALAXY_SERVER_GALAXY_TOKEN
   printf '\n'
   export ANSIBLE_GALAXY_SERVER_GALAXY_TOKEN
   release publish "${dist}/artifacts.json"
   unset ANSIBLE_GALAXY_SERVER_GALAXY_TOKEN
   ```

8. **Create the GitHub release and verify the publication.**

   ```bash
   release forge release-create "${version}" --manifest "${dist}/artifacts.json"
   release verify "${dist}/artifacts.json"
   ```

   After an interruption,
   `release status "${version}" --manifest "${dist}/artifacts.json"` lists the
   open steps. The procedure's
   [recovery section](https://github.com/foundata/releasing/blob/main/docs/ansible-collections.md#if-something-goes-wrong)
   says which steps can be repeated.
