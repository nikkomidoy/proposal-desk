# Proposal Desk

Finds Upwork jobs that suit you, scores them, and drafts a proposal with answers to the client's
screening questions. You edit, preview the Connects cost, and decide what gets sent.

```
Upwork's official MCP server ──► Django (search, preview, submit) ──► React app
                                     │                                 Django admin
                                     └──► Claude (score, write)
```

- **Finding jobs** uses `https://mcp.upwork.com/mcp`, Upwork's own server, with your normal Upwork
  sign-in. No scraping and no Upwork API key.
- **Claude** only reads the job and your profile. It has no Upwork access, so nothing written in a
  job post can make it act.
- **Submitting** always takes two clicks from you: *Preview on Upwork* (free, the client sees
  nothing), then *Submit and spend N Connects*. There is no auto-apply, by design: Upwork's plugin
  guidelines require a person's approval for every submission.

## Run it locally

Needs [uv](https://docs.astral.sh/uv/) and Node 22.

```bash
cp .env.example .env            # add ANTHROPIC_API_KEY
uv sync
(cd frontend && npm ci && npm run build)
uv run manage.py migrate
uv run manage.py createsuperuser
```

Then run these in separate terminals:

```bash
uv run manage.py runserver      # http://localhost:8000
uv run manage.py db_worker      # searches and Claude calls
uv run manage.py scheduler      # optional: searches on a schedule
```

For frontend work, also run `npm run dev` in `frontend/` and open <http://localhost:5173>.

### Demo

`uv run python -m tests.fake_upwork` stands in for both Upwork and Claude, with three sample jobs.
Uncomment the two demo lines in `.env`, set `ANTHROPIC_API_KEY=demo`, and restart the server and worker.

## First-time setup

1. **Admin → My profile**: describe real projects and results. This matters most: proposals may only
   use facts from here and from your Upwork profile.
2. **Connect Upwork** in the app. Your Upwork profile and portfolio are imported.
3. **Admin → Saved searches**: one search based on your Upwork profile is already there. Add
   keyword searches with budget, rate or competition filters.
4. **Admin → Assistant settings**: how often to search (default: every 6 hours), how many new jobs to
   read per search, and the score from which a proposal is drafted automatically.

You can also paste any Upwork job link into the app.

## Good to know

- Upwork limits how often you can search; current limits are at <https://www.upwork.com/ai/mcp>.
- If the connection drops while submitting, the app never retries by itself. *Check with Upwork*
  finds out whether the proposal arrived.
- Not included: boosting, attachments and portfolio highlights. Add those on upwork.com.
- The default model, Claude Opus 5.6, requires 30-day data retention at Anthropic. Set `CLAUDE_MODEL`
  to use another one. If a safety check declines a request, the API retries on a fallback model.

## Deploy

See [docs/aws-setup.md](docs/aws-setup.md). After the one-time setup, pushing to `main` deploys.

## Tests

```bash
uv run pytest
uv run ruff check .
```

Tests talk to the stand-in server over real MCP and OAuth.
