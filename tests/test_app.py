import json

import httpx2
import pytest

from desk.models import (
    AssistantSettings,
    FreelancerProfile,
    Job,
    Proposal,
    SavedSearch,
    SearchRun,
    UpworkConnection,
)
from desk.services import mcp_client, oauth
from desk.services.errors import NotConnected, OutcomeUnknown

pytestmark = pytest.mark.django_db

BOOKING = "1900000000000000001"


def post(client, path, data=None):
    return client.post(f"/api/{path}", json.dumps(data or {}), content_type="application/json")


def patch(client, path, data):
    return client.patch(f"/api/{path}", json.dumps(data), content_type="application/json")


def calls(state, tool):
    return [(action, params) for name, action, params in state.calls if name == tool]


@pytest.fixture
def booking(client, connected):
    """The booking job after a scan: scored, drafted, not previewed."""
    assert post(client, "scan").status_code == 202
    return Job.objects.get(upwork_id=BOOKING)


# --- Access ----------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/overview", "/api/jobs"])
def test_api_needs_staff(django_user_model, path):
    from django.test import Client

    browser = Client()
    assert browser.get(path).status_code == 403
    browser.force_login(django_user_model.objects.create_user("visitor"))
    assert browser.get(path).status_code == 403


# --- Connecting ------------------------------------------------------------------------------


def test_connecting_picks_the_only_freelancer_account_and_imports_the_profile(client, connected):
    connection = UpworkConnection.load()
    assert connection.is_ready
    assert connection.account_name == "Sam Rivera"  # not the client account
    imported = FreelancerProfile.load().upwork_profile
    assert imported["get"] == {"title": "Python and React developer"}
    assert imported["list_highlights"]["portfolio_projects"]


def test_tokens_are_encrypted_at_rest(connected):
    assert not any(token in UpworkConnection.load().tokens for token in connected.tokens)


def test_callback_rejects_a_forged_state(client, upwork):
    post(client, "upwork/connect")
    client.get("/oauth/upwork/callback?code=x&state=forged")
    connection = UpworkConnection.load()
    assert not connection.is_signed_in
    assert "expired" in connection.last_error


def test_hosted_install_signs_in_by_pasting_the_address(client, upwork, settings):
    settings.SITE_URL = "https://desk.example.com"
    started = post(client, "upwork/connect").json()
    assert started["paste"]
    address = httpx2.get(started["url"]).headers["location"]
    assert address.startswith("http://localhost:")
    # Pasting the wrong thing is explained and does not use up the sign-in.
    assert post(client, "upwork/finish", {"url": started["url"]}).status_code == 400
    forged = address.replace("state=", "state=x")
    assert post(client, "upwork/finish", {"url": address}).status_code == 204
    assert UpworkConnection.load().is_ready
    assert post(client, "upwork/finish", {"url": forged}).status_code == 502


def test_rejected_token_is_refreshed_and_the_call_repeated(connected):
    connected.tokens.clear()
    mcp_client.call("find_jobs", "smart_search")
    assert len(calls(connected, "find_jobs")) == 1


def test_dead_sign_in_disconnects_with_a_message(connected):
    connected.tokens.clear()
    connected.refresh_tokens.clear()
    with pytest.raises(NotConnected):
        mcp_client.call("find_jobs", "smart_search")
    connection = UpworkConnection.load()
    assert not connection.is_signed_in
    assert "Reconnect" in connection.last_error


# --- Finding jobs ----------------------------------------------------------------------------


def test_scan_reads_scores_and_drafts(booking):
    assert booking.description.startswith("We run 14 physiotherapy clinics")  # marker removed
    assert booking.budget == "$45 - $80/hr"
    assert booking.connects_cost == 12
    assert booking.client["country"] == "Canada"  # from the search
    assert booking.client["spend_total"] == 48200  # from the details
    assert booking.fit_score == 91
    assert booking.proposal.status == "draft"
    assert [a["question"] for a in booking.proposal.answers] == booking.screening_questions
    # Only the strong match is drafted.
    assert Proposal.objects.count() == 1
    run = SearchRun.objects.get()
    assert (run.status, run.jobs_seen, run.jobs_new) == ("done", 3, 3)


def test_second_scan_does_not_reread_or_rescore(client, connected, booking):
    before = len(calls(connected, "claude"))
    post(client, "scan")
    assert SearchRun.objects.first().jobs_new == 0
    assert len(calls(connected, "claude")) == before


def test_scan_never_starts_an_application(connected, booking):
    assert not calls(connected, "manage_proposals")
    assert not calls(connected, "confirm_preview")


def test_scan_stops_when_rate_limited(client, connected):
    SavedSearch.objects.create(name="Zebra", query="django")
    connected.fail_next["find_jobs"] = {
        "error_code": "rate_limited",
        "reason": "Slow down.",
        "retry_after_seconds": 60,
    }
    post(client, "scan")
    run = SearchRun.objects.get()
    assert run.status == "failed"
    assert "Slow down." in run.message
    assert len(calls(connected, "find_jobs")) == 1


def test_new_job_limit(client, connected):
    AssistantSettings.objects.update_or_create(pk=1, defaults={"max_new_jobs_per_scan": 1})
    post(client, "scan")
    assert Job.objects.exclude(details={}).count() == 1


def test_keyword_search_sends_only_the_filters_in_use():
    search = SavedSearch(mode="keywords", query="django", rate_min=50)
    assert search.to_mcp() == (
        "search",
        {
            "query": "django",
            "sort": "recency",
            "limit": 10,
            "rate_min": 50,
            "verified_payment_only": True,
        },
    )


def test_add_job_from_link(client, connected):
    response = post(client, "jobs", {"url": f"https://www.upwork.com/jobs/~02{BOOKING}"})
    assert response.status_code == 201
    assert response.json()["fit_score"] == 91
    missing = post(client, "jobs", {"url": "https://www.upwork.com/jobs/~021"})
    assert missing.status_code == 502
    assert "Job not found." in missing.json()["detail"]


# --- Claude ----------------------------------------------------------------------------------


def test_claude_request(connected, booking):
    body = next(params for _, params in calls(connected, "claude"))
    assert "Built a scheduling API" in body["system"][0]["text"]
    assert body["messages"][0]["content"].startswith("<job_post>")
    assert "tools" not in body  # a job post can never trigger an action
    assert body["fallbacks"] == "default"


def test_missing_key_is_reported_on_the_job(client, connected, settings):
    settings.ANTHROPIC_API_KEY = ""
    post(client, "scan")
    assert "ANTHROPIC_API_KEY" in Job.objects.first().fit_error


def test_rewrite_sends_the_request_and_current_draft(client, connected, booking):
    assert post(client, f"jobs/{booking.pk}/draft", {"instructions": "Shorter"}).status_code == 202
    prompt = calls(connected, "claude")[-1][1]["messages"][0]["content"]
    assert "Shorter" in prompt
    assert booking.proposal.cover_letter in prompt


# --- Proposals -------------------------------------------------------------------------------


def preview(client, job):
    return post(client, f"proposals/{job.proposal.pk}/preview")


def test_preview_then_submit(client, connected, booking, admin_user):
    shown = preview(client, booking).json()
    assert shown["status"] == "previewed"
    action, params = calls(connected, "manage_proposals")[0]
    assert action == "create"
    assert params["job_reference"] == BOOKING
    assert params["charged_amount"] == 65.0
    assert len(params["answers"]) == 2
    assert connected.connects == 80  # a preview is free

    path = f"proposals/{booking.proposal.pk}/submit"
    sent = post(client, path, {"preview_id": shown["preview_id"]}).json()
    assert sent["status"] == "submitted"
    assert connected.connects == 68
    booking.refresh_from_db()
    assert booking.status == "applied"
    assert booking.proposal.submitted_by == admin_user

    # A second click cannot spend again.
    assert post(client, path, {"preview_id": shown["preview_id"]}).status_code == 409
    assert len(calls(connected, "confirm_preview")) == 1


def test_editing_after_a_preview_requires_a_new_one(client, connected, booking):
    shown = preview(client, booking).json()
    edited = patch(client, f"proposals/{shown['id']}", {"cover_letter": "Different text"}).json()
    assert edited["status"] == "draft"
    response = post(client, f"proposals/{shown['id']}/submit", {"preview_id": shown["preview_id"]})
    assert response.status_code == 409
    assert not calls(connected, "confirm_preview")


def test_invited_jobs_accept_the_invitation(client, connected, booking):
    connected.invited[BOOKING] = "inv-1"
    assert preview(client, booking).json()["status"] == "previewed"
    action, params = calls(connected, "manage_proposals")[0]
    assert action == "accept_invitation"
    assert params["invitation_uid"] == "inv-1"


def test_unanswered_question_blocks_the_preview(client, connected, booking):
    answers = [{**a, "answer": ""} for a in booking.proposal.answers]
    patch(client, f"proposals/{booking.proposal.pk}", {"answers": answers})
    response = preview(client, booking)
    assert response.status_code == 409
    assert "screening question" in response.json()["detail"]
    assert not calls(connected, "manage_proposals")


def test_already_applied_on_upwork(client, connected, booking):
    connected.applied.add(BOOKING)
    assert preview(client, booking).status_code == 409
    booking.refresh_from_db()
    assert booking.status == "applied"
    assert not calls(connected, "manage_proposals")


def test_policy_prompt_reaches_the_person(client, connected, booking):
    connected.fail_next["manage_proposals"] = {
        "error_code": "policy_acknowledgement_required",
        "reason": "Keep payments on Upwork.",
    }
    response = preview(client, booking)
    assert response.json()["needs_policy_ack"] is True
    assert "Keep payments on Upwork." in response.json()["detail"]
    assert post(client, "upwork/acknowledge-policy").status_code == 204


def test_refused_submission_returns_to_draft(client, connected, booking):
    shown = preview(client, booking).json()
    connected.fail_next["confirm_preview"] = {
        "error_code": "insufficient_connects",
        "reason": "Not enough Connects.",
    }
    after = post(client, f"proposals/{shown['id']}/submit", {"preview_id": shown["preview_id"]})
    assert after.json()["status"] == "draft"
    assert "Not enough Connects." in after.json()["error"]


@pytest.mark.parametrize(("arrived", "settled"), [(True, "submitted"), (False, "draft")])
def test_lost_connection_is_settled_by_asking_upwork(
    client, connected, booking, monkeypatch, arrived, settled
):
    shown = preview(client, booking).json()
    real_call = mcp_client.call

    def drop(tool, *args, **kwargs):
        if tool != "confirm_preview":
            return real_call(tool, *args, **kwargs)
        if arrived:
            real_call(tool, *args, **kwargs)
        raise OutcomeUnknown("dropped")

    monkeypatch.setattr(mcp_client, "call", drop)
    path = f"proposals/{shown['id']}"
    after = post(client, f"{path}/submit", {"preview_id": shown["preview_id"]}).json()
    assert after["status"] == "unknown"
    # No blind retry while the outcome is open.
    assert preview(client, booking).status_code == 409
    assert post(client, f"{path}/check").json()["status"] == settled


def test_network_failure_counts_as_unknown(connected, settings):
    settings.UPWORK_MCP_URL = "http://127.0.0.1:9/mcp"
    with pytest.raises(OutcomeUnknown):
        mcp_client.call("confirm_preview", "confirm")


# --- Pages and schedule ----------------------------------------------------------------------


def test_job_status_can_change_but_not_to_applied(client, booking):
    assert (
        patch(client, f"jobs/{booking.pk}", {"status": "dismissed"}).json()["status"] == "dismissed"
    )
    assert patch(client, f"jobs/{booking.pk}", {"status": "applied"}).status_code == 400


def test_pages_render(client, booking):
    for path in ["/healthz", "/readyz", "/api/jobs?status=new", "/api/overview", "/admin/"]:
        assert client.get(path).status_code == 200, path
    for model in ["freelancerprofile", "assistantsettings", "upworkconnection"]:
        assert client.get(f"/admin/desk/{model}/", follow=True).status_code == 200, model
    for model, pk in [("job", booking.pk), ("proposal", booking.proposal.pk), ("savedsearch", 1)]:
        assert client.get(f"/admin/desk/{model}/").status_code == 200, model
        assert client.get(f"/admin/desk/{model}/{pk}/change/").status_code == 200, model


def test_scan_schedule(connected):
    from datetime import timedelta

    from django.utils import timezone

    from desk.management.commands.scheduler import scan_is_due

    assert scan_is_due()
    run = SearchRun.objects.create()
    assert not scan_is_due()
    SearchRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - timedelta(hours=7))
    assert scan_is_due()
    AssistantSettings.objects.update(auto_scan=False)
    assert not scan_is_due()


def test_expired_token_refreshes_before_the_call(connected, monkeypatch):
    first = oauth.access_token()
    monkeypatch.setattr(oauth, "REFRESH_MARGIN", 99999)
    assert oauth.access_token() != first
