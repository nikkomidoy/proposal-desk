import logging
from datetime import timedelta

from django.tasks import task
from django.utils import timezone

from .models import (
    AssistantSettings,
    FreelancerProfile,
    Job,
    Proposal,
    SavedSearch,
    SearchRun,
    UpworkConnection,
)
from .services import ai, jobs, mcp_client, proposals
from .services.errors import NotConnected, UpworkError

log = logging.getLogger(__name__)
STALE = timedelta(minutes=30)


def queue_scan() -> SearchRun:
    """Start a scan, or return the one already in progress."""
    active = SearchRun.objects.filter(
        status__in=[SearchRun.Status.QUEUED, SearchRun.Status.RUNNING],
        created_at__gt=timezone.now() - STALE,
    ).first()
    if active:
        return active
    run = SearchRun.objects.create()
    scan.enqueue(run.pk)
    return run


def queue_draft(job: Job, instructions: str = "") -> Proposal:
    proposal, _ = Proposal.objects.get_or_create(job=job)
    proposal.clear_preview()
    proposal.status = Proposal.Status.DRAFTING
    proposal.error = ""
    proposal.save()
    draft_proposal.enqueue(proposal.pk, instructions)
    return proposal


@task()
def scan(run_id: int) -> None:
    run = SearchRun.objects.get(pk=run_id)
    run.status = SearchRun.Status.RUNNING
    run.save()
    problems = []
    try:
        searches = list(SavedSearch.objects.filter(enabled=True))
        if not searches:
            problems.append("No enabled saved searches. Add one in the admin.")
        stopped = False
        for saved in searches:
            try:
                seen, new = jobs.search(saved)
                run.jobs_seen += seen
                run.jobs_new += new
            except NotConnected:
                raise
            except UpworkError as exc:
                problems.append(f"{saved.name}: {exc}")
                if exc.retry_after:  # rate limited: leave the rest for the next scan
                    stopped = True
                    break
        if not stopped:
            problems += _read_new_jobs()
        run.status = SearchRun.Status.FAILED if problems else SearchRun.Status.DONE
    except NotConnected as exc:
        problems.append(str(exc))
        run.status = SearchRun.Status.FAILED
    except Exception:
        problems.append("The scan stopped unexpectedly. See the worker log.")
        run.status = SearchRun.Status.FAILED
        raise
    finally:
        run.message = "\n".join(problems)
        run.finished_at = timezone.now()
        run.save()


def _read_new_jobs() -> list[str]:
    limit = AssistantSettings.load().max_new_jobs_per_scan
    waiting = Job.objects.filter(status=Job.Status.NEW, details={}).order_by("-found_at", "pk")
    for job in waiting[:limit]:
        try:
            jobs.refresh(job)
        except NotConnected:
            raise
        except UpworkError as exc:
            if exc.retry_after:
                return [f"Upwork asked to slow down: {exc}"]
            # Closed or private posting: record it so it is not fetched on every scan.
            job.details = {"error": str(exc)}
            job.fit_error = f"Could not read this job: {exc}"
            job.save(update_fields=["details", "fit_error"])
            continue
        if job.status == Job.Status.NEW and job.can_apply is not False:
            evaluate_job.enqueue(job.pk)
    return []


@task()
def evaluate_job(job_id: int) -> None:
    job = Job.objects.get(pk=job_id)
    try:
        fit = ai.score(job)
    except ai.AIError as exc:
        job.fit_error = str(exc)
        job.save(update_fields=["fit_error"])
        return
    job.fit_score = fit.score
    job.fit_verdict = fit.verdict
    job.fit_summary = fit.summary
    job.fit_strengths = fit.strengths
    job.fit_concerns = fit.concerns
    job.fit_error = ""
    job.save(update_fields=[f for f in vars(job) if f.startswith("fit_")])

    settings = AssistantSettings.load()
    if (
        settings.auto_draft
        and fit.score >= settings.auto_draft_min_score
        and fit.verdict != "skip"
        and not Proposal.objects.filter(job=job).exists()
    ):
        queue_draft(job)


@task()
def draft_proposal(proposal_id: int, instructions: str = "") -> None:
    proposal = Proposal.objects.select_related("job").get(pk=proposal_id)
    if proposal.status == Proposal.Status.DRAFTING:
        proposals.write_draft(proposal, instructions)


@task()
def import_profile() -> None:
    """Copy the Upwork profile and portfolio, so proposals can cite real work."""
    if UpworkConnection.load().role != "TALENT":
        return  # agency accounts have no personal profile
    imported = {}
    for action in ("get", "list_highlights"):
        try:
            data = jobs.clean(mcp_client.call("get_profile", action))
        except UpworkError as exc:
            log.warning("Upwork profile import (%s) failed: %s", action, exc)
            continue
        data.pop("promotions", None)
        imported[action] = data
    if imported:
        FreelancerProfile.load()
        FreelancerProfile.objects.filter(pk=1).update(upwork_profile=imported)
