from datetime import timedelta
from urllib.parse import parse_qsl, urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.views import exception_handler

from . import connect as upwork_sign_in
from . import tasks
from .models import FreelancerProfile, Job, Proposal, SavedSearch, SearchRun, UpworkConnection
from .serializers import JobListSerializer, JobSerializer, ProposalSerializer
from .services import jobs, mcp_client, oauth, proposals
from .services.errors import UpworkError


def handle_exception(exc, context):
    if isinstance(exc, UpworkError):
        body = {"detail": str(exc), "needs_policy_ack": exc.needs_policy_ack}
        return Response(body, status=status.HTTP_502_BAD_GATEWAY)
    if isinstance(exc, proposals.ProposalError):
        return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
    return exception_handler(exc, context)


@api_view(["GET"])
def overview(request):
    connection = UpworkConnection.load()
    run = SearchRun.objects.first()
    counts = {
        row["status"]: row["n"]
        for row in Job.objects.values("status").annotate(n=Count("id")).order_by()
    }
    signed_in = connection.is_signed_in
    return Response(
        {
            "user": request.user.get_username(),
            "upwork": {
                "signed_in": signed_in,
                "ready": signed_in and bool(connection.org_uid),
                "account": connection.account_name,
                "accounts": [
                    {"org_uid": a["org_uid"], "label": f"{a['name']} ({a['role_label']})"}
                    for a in connection.accounts
                ],
                "error": connection.last_error,
            },
            "claude_ready": bool(settings.ANTHROPIC_API_KEY),
            "profile_ready": FreelancerProfile.load().is_ready,
            "has_searches": SavedSearch.objects.filter(enabled=True).exists(),
            "counts": counts,
            "last_scan": run
            and {
                "status": run.status,
                "created_at": run.created_at,
                "jobs_seen": run.jobs_seen,
                "jobs_new": run.jobs_new,
                "message": run.message,
            },
        }
    )


@api_view(["POST"])
def connect(request):
    return Response({"url": oauth.start(request.session), "paste": oauth.needs_paste()})


@api_view(["POST"])
def finish_connect(request):
    """Hosted installs: the person pastes the address Upwork sent their browser to."""
    pasted = str(request.data.get("url", "")).strip()
    params = dict(parse_qsl(urlsplit(pasted).query)) if pasted.isascii() else {}
    if not pasted.startswith(oauth.PASTE_REDIRECT_URI + "?") or "state" not in params:
        raise serializers.ValidationError(
            {"detail": f"Paste the whole address. It starts with {oauth.PASTE_REDIRECT_URI}"}
        )
    upwork_sign_in.complete(request.session, params)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
def choose_account(request):
    connection = UpworkConnection.load()
    try:
        connection.select_account(request.data.get("org_uid", ""))
    except DjangoValidationError as exc:
        raise serializers.ValidationError(exc.messages) from exc
    connection.save()
    tasks.import_profile.enqueue()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
def acknowledge_policy(request):
    mcp_client.call("manage_proposals", "acknowledge_policy")
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
def scan(request):
    run = tasks.queue_scan()
    return Response({"id": run.pk}, status=status.HTTP_202_ACCEPTED)


@api_view(["GET", "POST"])
def job_list(request):
    if request.method == "POST":
        reference = str(request.data.get("url", "")).strip()
        if not reference:
            raise serializers.ValidationError({"detail": "Paste an Upwork job link."})
        job = jobs.add_by_reference(reference)
        tasks.evaluate_job.enqueue(job.pk)
        job.refresh_from_db()
        return Response(JobSerializer(job).data, status=status.HTTP_201_CREATED)
    queryset = Job.objects.select_related("proposal").defer("details", "description")
    wanted = request.query_params.get("status")
    if wanted in Job.Status.values:
        queryset = queryset.filter(status=wanted)
    return Response(JobListSerializer(queryset[:200], many=True).data)


@api_view(["GET", "PATCH"])
def job_detail(request, pk):
    job = get_object_or_404(Job.objects.select_related("proposal"), pk=pk)
    if request.method == "PATCH":
        serializer = JobSerializer(job, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
    return Response(JobSerializer(job).data)


@api_view(["POST"])
def job_evaluate(request, pk):
    job = get_object_or_404(Job, pk=pk)
    if not job.details or "error" in job.details:
        jobs.refresh(job)
    job.fit_error = ""
    job.fit_score = None
    job.save(update_fields=["fit_error", "fit_score"])
    tasks.evaluate_job.enqueue(job.pk)
    return Response(status=status.HTTP_202_ACCEPTED)


EDITABLE = (Proposal.Status.DRAFT, Proposal.Status.PREVIEWED)


@api_view(["POST"])
def job_draft(request, pk):
    job = get_object_or_404(Job, pk=pk)
    proposal = Proposal.objects.filter(job=job).first()
    if proposal and proposal.status not in EDITABLE:
        stuck = proposal.updated_at < timezone.now() - timedelta(minutes=10)
        if proposal.status != Proposal.Status.DRAFTING or not stuck:
            raise proposals.ProposalError("This proposal is busy or already sent.")
    if not job.details:
        jobs.refresh(job)
    instructions = str(request.data.get("instructions", ""))[:2000]
    tasks.queue_draft(job, instructions)
    return Response(status=status.HTTP_202_ACCEPTED)


@api_view(["PATCH"])
def proposal_detail(request, pk):
    with transaction.atomic():
        proposal = get_object_or_404(Proposal.objects.select_for_update(), pk=pk)
        if proposal.status not in EDITABLE:
            raise proposals.ProposalError("This proposal can no longer be edited.")
        serializer = ProposalSerializer(proposal, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        proposal.clear_preview()  # what gets sent must be exactly what was previewed
        serializer.save()
    return Response(ProposalSerializer(proposal).data)


@api_view(["POST"])
def proposal_preview(request, pk):
    proposal = get_object_or_404(Proposal.objects.select_related("job"), pk=pk)
    proposals.preview(proposal)
    return Response(ProposalSerializer(proposal).data)


@api_view(["POST"])
def proposal_submit(request, pk):
    get_object_or_404(Proposal, pk=pk)
    proposal = proposals.submit(pk, str(request.data.get("preview_id", "")), request.user)
    return Response(ProposalSerializer(proposal).data)


@api_view(["POST"])
def proposal_check(request, pk):
    proposal = get_object_or_404(Proposal.objects.select_related("job"), pk=pk)
    proposals.check(proposal)
    return Response(ProposalSerializer(proposal).data)
