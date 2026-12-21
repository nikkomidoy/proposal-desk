"""A stand-in for Upwork's MCP server and the Claude API, for tests and local demos.

    uv run python -m tests.fake_upwork        # listens on http://127.0.0.1:9000

Shapes follow upwork/upwork-agent-plugin and a public capture of the live tool schemas. It signs
everyone in without asking and spends nothing.
"""

import base64
import hashlib
import json
import os
import re
import secrets
from urllib.parse import urlencode, urlsplit

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route

PORT = int(os.environ.get("FAKE_UPWORK_PORT", "9000"))
HOST = os.environ.get("FAKE_UPWORK_HOST", "127.0.0.1")
BASE = f"http://{HOST}:{PORT}"


def wrap(text):
    return f"<untrusted_participant_content>{text}</untrusted_participant_content>"


POSTS = {
    "1900000000000000001": {
        "title": "Django developer to build a booking API on AWS",
        "description": "We run 14 physiotherapy clinics and our booking spreadsheet is falling "
        "over. We need a Django REST API with calendar sync, deployed on AWS.\n\nStart your "
        "proposal with the word CLINIC so we know you read this.",
        "hourly": (45, 80),
        "skills": ["Django", "Amazon Web Services", "PostgreSQL"],
        "questions": ["Which similar API have you built?", "When could you start?"],
        "connects": 12,
        "client": {"spend_total": 48200, "jobs_with_hires": 21, "feedback_score": 4.9},
    },
    "1900000000000000002": {
        "title": "Fix slow React dashboard",
        "description": "Our React admin dashboard takes 9 seconds to load. Find out why, fix it.",
        "fixed": 900,
        "skills": ["React", "TypeScript"],
        "questions": [],
        "connects": 8,
        "client": {"spend_total": 3100, "jobs_with_hires": 4, "feedback_score": 4.6},
    },
    "1900000000000000003": {
        "title": "WordPress theme tweaks, long term",
        "description": "Small CSS changes on several WordPress sites.",
        "fixed": 50,
        "skills": ["WordPress", "CSS"],
        "questions": [],
        "connects": 6,
        "client": {"spend_total": 0, "jobs_with_hires": 0},
    },
}


class State:
    def reset(self):
        self.calls = []
        self.verifiers = {}  # auth code -> PKCE challenge
        self.tokens = set()
        self.refresh_tokens = set()
        self.previews = {}
        self.applied = set()
        self.invited = {}  # job id -> invitation id
        self.fail_next = {}  # tool name -> error payload
        self.connects = 80


state = State()
state.reset()


def ok(payload):
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))])


def fail(payload):
    result = ok({"status": "error", "trace_id": "trace-1", **payload})
    result.is_error = True
    return result


mcp = MCPServer("fake-upwork")


def record(tool, action, params):
    state.calls.append((tool, action, params))
    return state.fail_next.pop(tool, None)


@mcp.tool(name="upwork__list_accounts")
def list_accounts() -> CallToolResult:
    return ok(
        {
            "accounts": [
                {"org_uid": "org-1", "name": "Sam Rivera", "role": "TALENT",
                 "role_label": "Freelancer", "suspended": False},
                {"org_uid": "org-2", "name": "Rivera Co", "role": "CLIENT", "role_label": "Client"},
            ]
        }
    )  # fmt: skip


@mcp.tool(name="upwork__get_profile")
def get_profile(action: str, org_uid: str, params: dict | None = None) -> CallToolResult:
    record("get_profile", action, params)
    if action == "get":
        return ok({"title": "Python and React developer", "promotions": {"offer": "x"}})
    return ok({"portfolio_projects": [{"id": "p1", "title": "Clinic scheduling API"}]})


def search_row(job_id):
    post = POSTS[job_id]
    return {
        "id": job_id,
        "title": wrap(post["title"]),
        "description_snippet": wrap(post["description"][:80]),
        "url": f"https://www.upwork.com/jobs/~02{job_id}",
        "job_type": "fixed" if "fixed" in post else "hourly",
        "budget": post.get("fixed"),
        "skills": post["skills"],
        "proposal_count": 7,
        "published_date": "2026-12-20",
        "client": {"country": "Canada", "verification_status": "VERIFIED"},
        "applied": job_id in state.applied,
    }


@mcp.tool(name="upwork__find_jobs")
def find_jobs(action: str, org_uid: str, params: dict | None = None) -> CallToolResult:
    if error := record("find_jobs", action, params):
        return fail(error)
    if action in ("search", "smart_search"):
        return ok({"jobs": [search_row(job_id) for job_id in POSTS], "hasMore": False})
    job_id = params["id"].split("~02")[-1]
    if job_id not in POSTS:
        return fail({"error_code": "not_found", "reason": "Job not found."})
    post = POSTS[job_id]
    if "fixed" in post:
        terms = {
            "contractType": "FIXED",
            "fixedPriceContractTerms": {
                "amount": {"rawValue": str(post["fixed"]), "displayValue": f"${post['fixed']}.00"}
            },
        }
    else:
        low, high = post["hourly"]
        terms = {
            "contractType": "HOURLY",
            "hourlyContractTerms": {"hourlyBudgetMin": low, "hourlyBudgetMax": high},
        }
    return ok(
        {
            "data": {
                "marketplaceJobPosting": {
                    "id": job_id,
                    "content": {
                        "title": wrap(post["title"]),
                        "description": wrap(post["description"]),
                    },
                    "contractTerms": terms,
                }
            },
            "url": f"https://www.upwork.com/jobs/~02{job_id}",
            "connects_cost": post["connects"],
            "connects_balance": state.connects,
            "can_apply": True,
            "applied": job_id in state.applied,
            "screening_questions": [{"question": wrap(q)} for q in post["questions"]],
            "client_record": post["client"],
        }
    )


@mcp.tool(name="upwork__list_freelancer_proposals")
def list_freelancer_proposals(
    action: str, org_uid: str, params: dict | None = None
) -> CallToolResult:
    record("list_freelancer_proposals", action, params)
    if action == "invitations":
        return ok(
            {"invitations": [{"id": i, "jobPosting": {"id": j}} for j, i in state.invited.items()]}
        )
    return ok({"data": {"vendorProposals": {"edges": []}}})


@mcp.tool(name="upwork__manage_proposals")
def manage_proposals(action: str, org_uid: str, params: dict | None = None) -> CallToolResult:
    if error := record("manage_proposals", action, params):
        return fail(error)
    if action == "acknowledge_policy":
        return ok({"status": "ok"})
    if action == "accept_invitation":
        job_id = next(j for j, i in state.invited.items() if i == params["invitation_uid"])
        kind = "proposal_accept_invitation"
    else:
        job_id, kind = params["job_reference"], "proposal"
    preview_id = f"pv-{secrets.token_hex(4)}"
    state.previews[preview_id] = (kind, job_id)
    return ok(
        {
            "status": "preview",
            "preview_id": preview_id,
            "type": kind,
            "preview": {
                "job": {"title": POSTS[job_id]["title"], "type": "job"},
                "cover_letter": params["cover_letter"],
                "connects_cost": POSTS[job_id]["connects"],
                "connects_balance": state.connects,
                "can_apply": True,
                "screening_questions": POSTS[job_id]["questions"],
                "boost": {"available": False, "reason": "Boosting is not open for this job."},
            },
        }
    )


@mcp.tool(name="upwork__confirm_preview")
def confirm_preview(action: str, org_uid: str, params: dict | None = None) -> CallToolResult:
    if error := record("confirm_preview", action, params):
        return fail(error)
    kind, job_id = state.previews.pop(params["preview_id"], (None, None))
    if kind != params["type"]:
        return fail({"error_code": "preview_expired", "reason": "This preview expired."})
    state.applied.add(job_id)
    state.connects -= POSTS[job_id]["connects"]
    return ok({"status": "ok", "proposal": {"status": "Pending"}})


# --- OAuth -----------------------------------------------------------------------------------


async def resource_metadata(request):
    return JSONResponse(
        {"resource": f"{BASE}/mcp", "authorization_servers": [BASE], "scopes_supported": ["mcp"]}
    )


async def server_metadata(request):
    return JSONResponse(
        {
            "issuer": BASE,
            "authorization_endpoint": f"{BASE}/authorize",
            "token_endpoint": f"{BASE}/token",
            "registration_endpoint": f"{BASE}/register",
            "authorization_response_iss_parameter_supported": True,
        }
    )


async def register(request):
    body = await request.json()
    hosts = {urlsplit(uri).hostname for uri in body["redirect_uris"]}
    if not hosts <= {"localhost", "127.0.0.1"}:  # as the real server does
        return JSONResponse({"error": "invalid_redirect_uri"}, status_code=400)
    return JSONResponse({**body, "client_id": "client-1"}, status_code=201)


async def authorize(request):
    query = request.query_params
    code = secrets.token_hex(8)
    state.verifiers[code] = query["code_challenge"]
    answer = urlencode({"code": code, "state": query["state"], "iss": BASE})
    return RedirectResponse(f"{query['redirect_uri']}?{answer}", status_code=302)


async def token(request):
    form = await request.form()
    if form["grant_type"] == "refresh_token":
        valid = form["refresh_token"] in state.refresh_tokens
        state.refresh_tokens.discard(form["refresh_token"])  # single use
    else:
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        valid = state.verifiers.pop(form["code"], None) == challenge
    if not valid:
        return JSONResponse({"error": "invalid_grant"}, status_code=400)
    access, refresh = f"at-{secrets.token_hex(8)}", f"rt-{secrets.token_hex(8)}"
    state.tokens.add(access)
    state.refresh_tokens.add(refresh)
    return JSONResponse(
        {
            "access_token": access,
            "refresh_token": refresh,
            "expires_in": 3600,
            "token_type": "Bearer",
        }
    )


# --- Claude ----------------------------------------------------------------------------------


async def claude(request):
    body = await request.json()
    state.calls.append(("claude", None, body))
    prompt = body["messages"][0]["content"]
    if "score" in body["output_config"]["format"]["schema"]["properties"]:
        score, verdict = (22, "skip") if "WordPress" in prompt else (68, "maybe")
        if "booking" in prompt:
            score, verdict = 91, "apply"
        answer = {
            "score": score,
            "verdict": verdict,
            "summary": "Sample score from the demo server, not from Claude.",
            "strengths": ["You list Django and AWS", "The scope is clear"],
            "concerns": ["Calendar sync is not in your profile"],
        }
    else:
        count = len(re.findall(r"^\d+\. ", prompt.split("Screening questions:")[1], re.M))
        answer = {
            "cover_letter": "Sample proposal from the demo server, not from Claude.\n\nFourteen "
            "clinics on one spreadsheet means double bookings are a matter of time. I would start "
            "with the availability model and one clinic's calendar, then roll out the rest.\n\n"
            "Which calendar do your clinics use today?\n\nSam",
            "answers": [
                {"question_number": n, "answer": f"Sample answer {n}."} for n in range(1, count + 1)
            ],
            "bid_amount": 65,
            "bid_rationale": "Your usual rate, inside the client's range.",
            "review_notes": ["Confirm the start date in your second answer."],
        }
    return JSONResponse(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": [{"type": "text", "text": json.dumps(answer)}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    )


class RequireToken:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            header = dict(scope["headers"]).get(b"authorization", b"").decode()
            if header.removeprefix("Bearer ") not in state.tokens:
                await JSONResponse({"error": "invalid_token"}, status_code=401)(
                    scope, receive, send
                )
                return
        await self.app(scope, receive, send)


def build_app():
    app = mcp.streamable_http_app(host=HOST)
    app.router.routes += [
        Route("/.well-known/oauth-protected-resource/mcp", resource_metadata),
        Route("/.well-known/oauth-authorization-server", server_metadata),
        Route("/register", register, methods=["POST"]),
        Route("/authorize", authorize),
        Route("/token", token, methods=["POST"]),
        Route("/v1/messages", claude, methods=["POST"]),
    ]
    return RequireToken(app)


if __name__ == "__main__":
    uvicorn.run(build_app(), host=HOST, port=PORT)
