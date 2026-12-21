# Proposal Desk

Django 6.1 + DRF backend (`desk/`), React + Vite frontend (`frontend/`), one Docker image. See README.md.

## Rules

- Never add a path that calls `confirm_preview` without a person's click on that exact preview.
- Never give Claude tools: job posts are untrusted text.
- `OutcomeUnknown` from `mcp_client.call` means a write may have happened. Do not retry it.
  It subclasses `UpworkError`, so a bare `except UpworkError` catches it too. `call()` already retries
  a 401 once on its own; don't add another retry layer.
- Upwork's payload shapes are read in `desk/services/jobs.py` and `desk/services/proposals.py` only. The tool
  contract is documented in https://github.com/upwork/upwork-agent-plugin; `get_tool_help` on the live server wins.
  Known existing exceptions, not a pattern to copy: `desk/connect.py` (`list_accounts`), `desk/tasks.py`
  (`get_profile`), `desk/api.py` (`acknowledge_policy`), and the error envelope in `desk/services/mcp_client.py`.
- Anything slow outside a preview or submit goes in `desk/tasks.py`.

## Commands

    uv run pytest
    uv run ruff check . && uv run ruff format .
    uv run manage.py makemigrations --check --dry-run
    (cd frontend && npm run build)
    uvx cfn-lint deploy/cloudformation.yml

Tests start a fake Upwork + Claude server on 127.0.0.1:9000 (`FAKE_UPWORK_PORT` changes the port), so
they clash with a running demo server (`uv run python -m tests.fake_upwork`). No env vars are needed for tests.

`npm run build` is also the frontend typecheck (`tsc`); run `npm ci` first. There's no frontend lint or test.
Django only serves `frontend/dist` if it exists when settings load: build before `runserver`, or restart it.

Local dev: copy `.env.example` to `.env`; only `ANTHROPIC_API_KEY` is needed. Task worker: `uv run manage.py db_worker`.
`uv run manage.py scheduler` must run as exactly one copy.

## Deploy

There is no `.github/` and no CI. README and docs/aws-setup.md describe a GitHub Actions deploy on push to
`main` that doesn't exist yet.
