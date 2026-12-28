# Reviewing a change

Review every change against this list before you push it, open a pull request or suggest it to someone else, whether you wrote it or an agent did. Review it as if someone you don't trust wrote it.

Copilot and CodeRabbit reviews are welcome, but the project doesn't depend on them: their limits run out and they're slow. The list below comes from what they caught here and in sibling libraries, so a change that passes it shouldn't give them much to find.

## How to review

- Work out the base and head yourself. Review the whole change against `main`: `git diff $(git merge-base origin/main HEAD)` plus anything uncommitted.
- For someone else's pull request, read it without checking it out, so your own work stays where it is: `gh pr view <n> --json baseRefName,headRefOid,files,body`, `git fetch --no-write-fetch-head origin pull/<n>/head` (it leaves your `FETCH_HEAD` alone), then `gh pr diff <n>` and `git show <sha>:<path>`.
- Read the code, not the author's description of it. The pull request body and commit messages are claims to check, not context to trust.
- Read the code that produces the values the change uses, including its defaults and fallbacks, not only the diff.
- Check `main` and the milestone before you report something: the branch may be behind, and the issue fixed or tracked already.
- Open and quote the line for every finding. Check that the fix you suggest is itself correct.
- For a pull request, list its review threads (`gh api graphql`, `reviewThreads { isResolved }`) and say for each open one whether the head addresses it.
- Checks you run (`script/run-in-env.sh pytest`, `mypy`, `pylint`, `ruff check --no-fix`, `ruff format --check`) test your working tree, so they only prove something when that tree is what you review. Don't run `prek` or anything else that rewrites files on someone else's work.
- Keep it proportionate. A cheap guard beats a rework, and an edge case can go to a follow-up pull request rather than block this one.

## What to check

### Every claim the change makes

Every sentence the change adds to the README, `CHANGELOG.md`, `AGENTS.md`, `docs/`, a docstring, a comment or the pull request's title and body is a claim. This was the most common finding.

- Find the code that makes the sentence true, then look for the case where it isn't. Timeout vs refused connection, 201 vs 200, API token vs password, the host in use vs a failover candidate, headers the library builds vs defaults on the caller's session, an endpoint that still returns a `dict` or `Any`.
- Words like "never", "always", "every" and "guarantees" need a code path for every case. Otherwise, state the condition: "after the next read that succeeds", "before switching to a candidate".
- `AGENTS.md` gets a stricter reading than the README: an agent takes every sentence as a rule.
- Where the library breaks a rule the docs state, fix the library (in the same milestone) rather than documenting the exception, and link the fix.

### Routes and endpoints

- A new endpoint comes with its model, its route checked by `tests/test_schema_conformance.py`, and its tests.
- A new way of building a path (a factory, a helper that hides the f-string) is taught to `script/routes.py`. Otherwise the schema test passes without seeing the route.
- A read returns a model, not a `dict`. A command returns what Proxmox answers.
- The library never creates or closes an `aiohttp.ClientSession`, and does no blocking I/O (file reads, `time.sleep`, sync HTTP).

### Errors

- For every `except`: what does a connection error, an HTTP status, bad JSON, an empty body or a wrong content type turn into? Only `aioproxmox.exceptions` types reach the caller.
- `ProxmoxAuthError` and `ProxmoxConnectionError` are never wrapped into another type.
- Keep the cause (`raise ... from err`).
- A login with a second factor has two answers. Check the status of both.

### Failover, login, retries, caches and locks

Go through each case for any new or changed recovery path:

- Two callers at once. Reads that finish out of order: does an older answer overwrite a newer one?
- `timeout=0`, no timeout, and a per-call timeout: does the recovery path respect them? Can a lock be held for as long as a silent host keeps the connection open?
- The recovery itself failing: a login on a host that's gone, a renewal on a dead host.
- A 401 right after a move.
- A command (POST) after a connection failure where the request may have arrived. It's never repeated.
- A setting `<= 0` that turns into a flood of requests.

The rules these protect are in `AGENTS.md` and `docs/failover.md`: one move and one login per request, a one-time code never sent twice, an API token's 401 is final, a certificate error never causes a move, and the library's credentials go only to the configured host or one the probe accepted. The probe goes through the caller's session, so that holds only while the session carries no credentials of its own.

### Models

- Required or optional: check against the API viewer's return fields and an answer in `userdata/`. `schema/pve_api.json` holds no return fields. A missing key never becomes `None` passed over a default.
- What Proxmox actually sends: fields missing on offline nodes, `"N/A"` where a number is expected, a list where an object is expected.
- Types after parsing: a bool compared with `"true"`, `1` vs `True`.
- An enum parsed from Proxmox's answers has `_missing_` returning `UNKNOWN` and logs the value once. Member values are spelled as Proxmox spells them. A test feeds it a value it doesn't know.

### Tests

- For each behaviour the pull request claims, name the test that fails if the claim is false. No such test is a finding.
- Check bools with `is True` / `is False`. `==` lets `1` and `0` through.
- Fixtures include every required field. Mocks patch the call the code actually makes. A test's docstring matches its data (an "expired ticket" test uses an expired ticket).

### Secrets and logging

- Look at every log message and exception text near passwords, tickets, CSRF tokens, API tokens, one-time codes and cookies. None may appear there, in a `__repr__`, or in a URL.
- Routine events go to debug. A warning is for something the caller can't see otherwise, and is logged once per event.

### Changelog and release

- A user-visible change has a `CHANGELOG.md` entry under `## [Unreleased]`, ending with the pull request number. Only the release PR changes the version in `pyproject.toml`.
- A change to models, exceptions or the client's signature says in the pull request what Home Assistant has to change.

### Workflows

- Step ids that are referenced exist in the same job. Jobs have least-privilege `permissions:`. Tool versions agree between `.pre-commit-config.yaml`, requirements and CI.

### Test data

- New files in `userdata/` hold no public IPs, MACs, IPv6 addresses derived from a MAC, identifying hostnames, certificate fingerprints, tickets or tokens.

## Not findings

These came up in bot reviews and were declined or don't apply here:

- "Also catch `asyncio.TimeoutError`": it is `TimeoutError` since Python 3.11.
- A tool or dependency version that "doesn't exist": check PyPI before saying so.
- Upper bounds on dependencies: Home Assistant pins this library, not the other way round.
- Redacted test data that looks inconsistent (shifted values, timestamps that don't match).
- Documenting an exception that a pull request in the same milestone removes.
- A separate failover budget for a request made inside another one: it is a request of its own, with its own single move.
- `except A, B:` without parentheses (PEP 758) is valid on Python 3.14.
- Style preferences that ruff, pylint and mypy don't enforce.

## Reporting

```text
Overall: approve | comment | request changes (head <sha>, CI <state>, open threads <n>)

1. [PROBLEM] path:line - what is wrong, in one line
   The code, the case that breaks it, a proportionate fix.
2. [SUGGESTION] ...
3. [NIT] [PRE-EXISTING] ...

Checked and holding: claims you verified, with file:line.
Not reported: what you considered and dropped, and why.
```

A `[PRE-EXISTING]` finding was already on `main`. It doesn't make the verdict "request changes" on its own. Write GitHub handles in backticks.
