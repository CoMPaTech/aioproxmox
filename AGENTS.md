# Agent guide for aioproxmox

Async, typed Python library (`aioproxmox` on PyPI) for Proxmox products, so far the Proxmox VE API. It began as the client for the Home Assistant core integration (`homeassistant/components/proxmoxve`), and HA is still its main consumer: it pins an exact version, so anything that changes the models, the exceptions or the client's signature also needs a change in HA.

HA is not the only audience, though. aioproxmox is a general async client for any Python caller, so don't shape its API around what HA happens to need (HA-specific naming, HA concepts in models, behaviour only HA wants).

## Design

aioproxmox is deliberately not a thin path-to-JSON wrapper like proxmoxer. It models what it fetches (README, "Why another Proxmox library"):

- **Scope:** the aim is everything Proxmox: more of VE, then Backup Server (PBS) and Datacenter Manager (PDM). The focus so far was a properly released async library for HA, which is why the layout below is VE-only: one `ProxmoxVE` client, one `endpoints.py`, `model/pve.py` and `schema/pve_api.json`.
  - `SERVICES` in `aioproxmox/__init__.py` and the `pyproject.toml` keywords already anticipate PBS and PDM.
  - When another product is added, give it its own models, endpoints and schema extract next to the VE ones, and keep transport, auth and failover shared. Agree the layout in an issue first, rather than reshaping the VE code in passing.
- A read returns a typed model, never the raw dict. A command returns what Proxmox answers: the task ID (UPID) where it queues a task, `None` for the node power commands (`reboot`, `shutdown`). A new endpoint comes with its model, its schema-checked route and its tests in the same change.
- Coverage grows one modelled endpoint at a time. Don't add a generic "get any path" helper that returns untyped data to cover more ground.
- When the README compares this library with others, describe the design difference, not the other projects' shortcomings.
- The repository is meant to move to a GitHub organization. Take links from `pyproject.toml` `[project.urls]` rather than hard-coding the owner in new places.

## Layout

- `aioproxmox/__init__.py`: the client.
  - `ProxmoxVE` holds the host list, failover, `request()` and the endpoint roots (`cluster`, `access`, `nodes(node)`).
  - Auth classes: `ProxmoxHTTPAuth` (password, optional TOTP) and `ProxmoxHTTPApiTokenAuth` (API token), both on `ProxmoxHTTPAuthBase`.
- `aioproxmox/endpoints.py`: the chainable paths (`pve.nodes("pvex").qemu(102).status.current()`), see Design for what they return.
- `aioproxmox/model/pve.py`: mashumaro dataclasses on `ProxmoxVEDataClass`. An enum parsed from Proxmox's answers falls back to `UNKNOWN` through `_missing_` and logs the value once (`_log_unknown`), rather than raising; a new one does the same.
- `aioproxmox/exceptions.py`: everything derives from `ProxmoxError`. HA maps `ProxmoxAuthError`, `ProxmoxConnectionError` (with `ProxmoxSSLError`, `ProxmoxTimeoutError`) and `ProxmoxAPIError` to setup, auth and not-ready states.
- `aioproxmox/privileges.py` with `_privilege_data.py`: which privilege a route checks. The data file is generated; never edit it by hand. `_privilege_text.py` is the hand-written part, for checks Proxmox only describes in text: write each one from the Proxmox source, not from the API viewer's description alone.
- `schema/pve_api.json`: trimmed extract of Proxmox's `apidoc.js` (paths, methods, parameter names, enum values, permission checks). See `docs/schema.md`.
- `script/`: `live_test.py` (read-only run against a real cluster), `refresh_pve_api.py`, `generate_privileges.py`, `routes.py` (reads routes out of `endpoints.py` with `ast`).
- `docs/`: `certificates.md`, `failover.md`, `schema.md`. Update these when the behaviour they describe changes. `review.md` is the review checklist.
- `.claude/agents/reviewer.md`: the review agent for Claude Code, see Review before you push.

## Conventions

- **Start from Proxmox's documentation.** Before adding or changing an endpoint, read it in the [API viewer](https://pve.proxmox.com/pve-docs/api-viewer/) (parameters, return fields and their types, required privileges) and, for what a value means, the [admin guide](https://pve.proxmox.com/pve-docs/). Name model fields as the API does.
- **The schema extract is what routes are tested against.** The API viewer is where you read; `schema/pve_api.json` is what the tests check.
  - `tests/test_schema_conformance.py` holds every route in `endpoints.py` against `schema/pve_api.json`: path, method, parameter names, and fixed values such as `command`.
  - `script/routes.py` finds routes statically. A new way of building a path (a new factory, a helper that hides the f-string) needs teaching there, or the test can't see it.
  - After a Proxmox release: `python script/refresh_pve_api.py`, then `python script/generate_privileges.py`, then commit both. The privilege test fails if the generated data is stale.
- **Then check what Proxmox actually sends.** The documentation is the starting point, not the whole story; where a real answer differs, the model accepts both and a comment says why.
  - Fields go missing: guests on a node that has been offline for more than about 5 minutes come without name, `maxcpu`, `maxmem` and so on. Give them defaults rather than failing the whole parse.
  - Types vary: e.g. a disk's `wearout` is the string `"N/A"` for an HDD.
  - When in doubt, check against a real cluster and add the redacted answer to `userdata/`.
- **Failover and auth are subtle; read `docs/failover.md` before touching them.**
  - Each request moves host at most once and logs in again at most once.
  - A one-time code is never sent twice. After a two-factor login, a ticket that can't be renewed raises `ProxmoxAuthError`.
  - Credentials go to the configured host, and to another host only after the failover probe has seen it answer like Proxmox: the probe asks `access/ticket` without any of the library's credentials before the client switches to a candidate. It still goes through the caller's session, so it relies on that session carrying no credentials of its own (default headers, cookies).
  - The configured host stays first in the host list, and known hosts keep their place.
- **`verify_ssl`** is `True`, `False` or an `ssl.SSLContext`, and the same value is used for the login, every request and the probe (`docs/certificates.md`).
- **Errors:** map aiohttp and HTTP errors to the `aioproxmox.exceptions` types. Don't let a bare `aiohttp` or `KeyError` escape to the caller.
  - Never wrap a `ProxmoxAuthError` or `ProxmoxConnectionError` into another type. Callers act on them differently (HA starts reauth on the first and marks the entry not ready on the second), so turning either into, say, `ResourceNotFoundError` hides the real problem.
- **Read-only by default:** `script/live_test.py` and the tests start, stop or snapshot nothing. Keep it that way.
- **No secrets in logs, exceptions or models:** passwords, tickets, CSRF tokens, API token values and OTP codes stay in the auth objects and in request headers or bodies only.
  - Usernames, hosts, paths and VMIDs may appear in messages. Credentials never go in a URL or query string, because aiohttp errors quote the URL.
  - A non-200 answer to `access/ticket` keeps the answer's body in the error, never anything from the request. With `verify_ssl` off the host isn't proven to be Proxmox, so don't add more of the answer than that.
  - Don't give the auth classes a `__repr__` or dataclass form that would print their fields.
- **Python 3.14:** `except A, B:` (PEP 758) is valid syntax here. Don't "fix" it where it appears.

## What Home Assistant expects of the library

HA's `proxmoxve` integration claims these quality scale rules on the library's behalf, so a change that breaks one breaks the integration's rating. They are good practice for any async caller, so they apply to the whole library, not only to what HA uses:

- **`inject-websession`:** the caller passes in the `aiohttp.ClientSession`. Never create or close a session here.
- **`strict-typing`:** ship `py.typed` and keep `mypy.ini` as it is: don't loosen it, and don't add a `# type: ignore` without an error code. Public functions and models are fully typed.
- **`dependency-transparency`:** the source is public under an OSI license, and releases are built and published only by `release.yml` from `main`. That workflow also adds the attestation and the `v<version>` tag. Never publish by hand.
- **No blocking I/O in the event loop:** no file reads, `time.sleep` or sync HTTP in library code. Building an `ssl.SSLContext` reads files, so that stays with the caller, in an executor.
- **Logging:**
  - Use the module's `_LOGGER` and never configure logging or `print`. HA's manifest lists the `aioproxmox` logger.
  - Routine events (renewals, retries, probes) go to debug.
  - Warning is for what the caller can't see otherwise, such as a move to another host, and is logged once per event, not per request. HA itself logs when the integration becomes unavailable and when it is back, so don't log that again here.
- **Fixes belong here:** HA integrations may not work around library limitations. When HA needs different behaviour, change the library and bump the pin.
- **Dependency bumps in HA contain nothing else:** the bump PR links this release's changelog. The `CHANGELOG.md` entry is what HA reviewers read, so it says what changed for a caller.

## Test data

- `userdata/*.json` holds redacted raw API answers, loaded through `tests/conftest.py`.
- Never commit unredacted data: public IPs, hostnames that identify a person, certificate fingerprints, tickets, tokens and so on.

## Checks

Run everything with prek. The hooks cover ruff, pyupgrade, codespell, bandit, yamllint, shellcheck, markdown lint, pytest with coverage, pylint and mypy:

```sh
prek run --all-files
```

Run a single tool through `script/run-in-env.sh`, e.g. `script/run-in-env.sh pytest tests/test_failover.py`.

CI (`.github/workflows/test.yml`) runs the same checks on push and on pull requests from forks. `release.yml` publishes to PyPI from `main` when the version in `pyproject.toml` isn't there yet.

## Review before you push

Review every change against [`docs/review.md`](docs/review.md) before you push it, open or update a pull request, or suggest it to someone, and review it as hard as you would someone else's. Don't count on Copilot or CodeRabbit to catch what you missed.

With Claude Code, hand the review to the `reviewer` agent (`.claude/agents/reviewer.md`). It starts from the code, not from your reasoning about it. Give it the branch or pull request, not your conclusions. Fix what it finds, or say in the pull request why you didn't.

## Changes and releases

- Every user-visible change gets a `CHANGELOG.md` entry (Keep a Changelog) under `## [Unreleased]`, ending with the PR number, e.g. `(#94)`. Don't bump `pyproject.toml` in a feature or fix PR: `release.yml` publishes as soon as `main` has a version PyPI doesn't. The release PR renames `[Unreleased]` to the version and sets it in `pyproject.toml`.
- Model changes: keep existing fields and types backwards compatible where possible (add optional fields). Note in the PR what HA needs to change.
- Write GitHub handles in backticks in commit messages and PR descriptions, so nobody gets pinged by accident.
