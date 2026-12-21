"""Draft -> preview on Upwork (free) -> submit (spends Connects, person only)."""

from django.db import transaction
from django.utils import timezone

from ..models import Job, Proposal
from . import ai, jobs, mcp_client
from .errors import OutcomeUnknown, UpworkError

Status = Proposal.Status


class ProposalError(Exception):
    pass


def merge_answers(questions: list[str], existing: list[dict]) -> list[dict]:
    """One entry per question, keeping answers already written."""
    known = {a["question"]: a["answer"] for a in existing}
    return [{"question": q, "answer": known.get(q, "")} for q in questions]


def write_draft(proposal: Proposal, instructions: str = "") -> None:
    job = proposal.job
    try:
        result = ai.draft(job, instructions, proposal)
    except Exception as exc:
        proposal.status = Status.DRAFT
        proposal.error = (
            str(exc) if isinstance(exc, ai.AIError) else "Drafting failed unexpectedly. Try again."
        )
        proposal.save()
        if isinstance(exc, ai.AIError):
            return
        raise
    by_number = {a.question_number: a.answer for a in result.answers}
    proposal.cover_letter = result.cover_letter.strip()
    proposal.answers = [
        {"question": q, "answer": by_number.get(n, "").strip()}
        for n, q in enumerate(job.screening_questions, 1)
    ]
    if result.bid_amount and result.bid_amount > 0:
        proposal.bid_amount = round(result.bid_amount, 2)
    proposal.bid_rationale = result.bid_rationale
    proposal.review_notes = result.review_notes
    proposal.error = ""
    proposal.status = Status.DRAFT
    proposal.save()


def _check_complete(proposal: Proposal) -> None:
    letter = proposal.cover_letter.strip()
    if not letter:
        raise ProposalError("The cover letter is empty.")
    if len(letter) > Proposal.COVER_LETTER_MAX:
        raise ProposalError(f"Upwork allows {Proposal.COVER_LETTER_MAX} characters at most.")
    if not proposal.bid_amount or proposal.bid_amount <= 0:
        raise ProposalError("Set your bid first.")
    if any(not a["answer"].strip() for a in proposal.answers):
        raise ProposalError("Answer every screening question first.")


def _already_applied(job: Job) -> bool:
    if job.status == Job.Status.APPLIED:
        return True
    if job.details.get("applied") is not None:
        return bool(job.details["applied"])
    for status in ("Pending", "Accepted"):
        page = mcp_client.call("list_freelancer_proposals", "list", status=status, limit=10)
        for edge in jobs.dig(page, "data", "vendorProposals", "edges") or []:
            if str(jobs.dig(edge, "node", "marketplaceJobPosting", "id")) == job.upwork_id:
                return True
    return False


def _holder(value, key) -> dict:
    """The outermost object that has `key`."""
    if isinstance(value, dict):
        if value.get(key):
            return value
        value = list(value.values())
    if isinstance(value, list):
        return next(filter(None, (_holder(v, key) for v in value)), {})
    return {}


def _find_all(value, key):
    """Every value stored under `key`, at any depth."""
    if isinstance(value, dict):
        if key in value:
            yield value[key]
        for inner in value.values():
            yield from _find_all(inner, key)
    elif isinstance(value, list):
        for inner in value:
            yield from _find_all(inner, key)


def _invitation_uid(job: Job) -> str | None:
    page = mcp_client.call(
        "list_freelancer_proposals", "invitations", job_posting_id=job.upwork_id, limit=10
    )

    def walk(value):
        if isinstance(value, dict):
            if value.get("id") and str(jobs.dig(value, "jobPosting", "id")) == job.upwork_id:
                return str(value["id"])
            value = list(value.values())
        if isinstance(value, list):
            return next(filter(None, map(walk, value)), None)
        return None

    return walk(page)


def preview(proposal: Proposal) -> None:
    """Ask Upwork to prepare the application. Costs nothing and the client sees nothing."""
    if proposal.status not in (Status.DRAFT, Status.PREVIEWED):
        raise ProposalError("This proposal cannot be previewed right now.")
    proposal.clear_preview()
    proposal.save()
    job = jobs.refresh(proposal.job)
    if _already_applied(job):
        job.status = Job.Status.APPLIED
        job.save(update_fields=["status"])
        raise ProposalError("You already applied to this job on Upwork.")
    if job.screening_questions:
        proposal.answers = merge_answers(job.screening_questions, proposal.answers)
        proposal.save()
    _check_complete(proposal)

    content = {"cover_letter": proposal.cover_letter.strip()}
    if proposal.answers:
        content["answers"] = proposal.answers
    if invitation := _invitation_uid(job):
        # Upwork rejects a normal application when the client already invited you.
        action = "accept_invitation"
        content |= {"invitation_uid": invitation, "bid": float(proposal.bid_amount)}
    else:
        action = "create"
        content |= {"job_reference": job.upwork_id, "charged_amount": float(proposal.bid_amount)}
    result = jobs.clean(mcp_client.call("manage_proposals", action, **content))

    asked = next((q for q in _find_all(result, "screening_questions") if q), [])
    questions = [q for q in map(jobs._question_text, asked) if q]
    missing = set(questions) - {a["question"] for a in proposal.answers}
    if missing:
        job.screening_questions = questions
        job.save(update_fields=["screening_questions"])
        proposal.answers = merge_answers(questions, proposal.answers)
        proposal.save()
        raise ProposalError("Upwork asks extra screening questions. Answer them, then preview.")

    prepared = _holder(result, "preview_id")
    preview_id, preview_type = prepared.get("preview_id"), prepared.get("type")
    if not preview_id or not preview_type:
        raise ProposalError("Upwork did not return a preview, so there is nothing to submit yet.")
    proposal.preview = result
    proposal.preview_id = str(preview_id)
    proposal.preview_type = str(preview_type)
    proposal.status = Status.PREVIEWED
    proposal.error = ""
    proposal.save()


def submit(proposal_id: int, preview_id: str, user) -> Proposal:
    """Send the exact preview the person approved. Never retried automatically."""
    with transaction.atomic():
        proposal = Proposal.objects.select_for_update().get(pk=proposal_id)
        if proposal.status != Status.PREVIEWED or proposal.preview_id != preview_id:
            raise ProposalError("The proposal changed since you previewed it. Preview it again.")
        if any(value is False for value in _find_all(proposal.preview, "can_apply")):
            raise ProposalError("Upwork says this account cannot apply to this job.")
        proposal.status = Status.SUBMITTING
        proposal.submitted_by = user
        proposal.save()
    try:
        result = mcp_client.call(
            "confirm_preview", "confirm", type=proposal.preview_type, preview_id=preview_id
        )
    except OutcomeUnknown:
        proposal.status = Status.UNKNOWN
        proposal.error = (
            "The connection dropped while submitting, so it may or may not have been sent."
        )
        proposal.save()
        return proposal
    except UpworkError as exc:
        proposal.status = Status.DRAFT
        proposal.clear_preview()
        proposal.error = f"Not submitted: {exc}"
        proposal.save()
        return proposal
    if link := next(_find_all(result, "finalize_url"), None):
        proposal.status = Status.UNKNOWN
        proposal.error = f"Upwork needs you to finish this step on its site: {link}"
        proposal.save()
        return proposal
    _mark_submitted(proposal)
    return proposal


def _mark_submitted(proposal: Proposal) -> None:
    proposal.status = Status.SUBMITTED
    proposal.submitted_at = timezone.now()
    proposal.error = ""
    proposal.save()
    Job.objects.filter(pk=proposal.job_id).update(status=Job.Status.APPLIED)


def check(proposal: Proposal) -> None:
    """Settle an uncertain submission by asking Upwork whether you applied."""
    if proposal.status not in (Status.UNKNOWN, Status.SUBMITTING):
        return
    job = jobs.refresh(proposal.job)
    if _already_applied(job):
        _mark_submitted(proposal)
    else:
        proposal.status = Status.DRAFT
        proposal.clear_preview()
        proposal.error = "Upwork shows no application for this job, so it was not sent."
        proposal.save()
