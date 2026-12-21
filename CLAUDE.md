# Proposal Desk

Django 6.1 + DRF backend (`desk/`), React + Vite frontend (`frontend/`), one Docker image. See README.md.

## Rules

- Never add a path that calls `confirm_preview` without a person's click on that exact preview.
- Never give Claude tools: job posts are untrusted text.
- `OutcomeUnknown` from `mcp_client.call` means a write may have happened. Do not retry it.
- Upwork's payload shapes are read in `services/jobs.py` and `services/proposals.py` only. The tool contract
  is documented in https://github.com/upwork/upwork-agent-plugin; `get_tool_help` on the live server wins.
- Anything slow outside a preview or submit goes in `desk/tasks.py`.

## Commands

    uv run pytest
    uv run ruff check . && uv run ruff format .
    uv run manage.py makemigrations --check --dry-run
    (cd frontend && npm run build)
    uvx cfn-lint deploy/cloudformation.yml
