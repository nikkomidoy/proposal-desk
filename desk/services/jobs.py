"""Turns Upwork's job payloads into Job rows."""

import re
from html import unescape

from ..models import Job, SavedSearch
from . import mcp_client
from .errors import UpworkError

# Upwork wraps client-written text in this marker.
_WRAPPER = re.compile(r"</?untrusted_participant_content[^>]*>")


def clean(value):
    if isinstance(value, str):
        return unescape(_WRAPPER.sub("", value)).strip()
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def dig(value, *path):
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _display(value) -> str:
    """Money arrives as a number, a string or {rawValue, displayValue, currency}."""
    if isinstance(value, dict):
        value = value.get("displayValue") or value.get("rawValue")
    if value in (None, "", 0, "0", "0.0"):
        return ""
    text = str(value)
    return f"${text}" if text.replace(".", "", 1).isdigit() else text


def _int(value) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _question_text(item) -> str:
    if isinstance(item, dict):
        item = item.get("question") or item.get("text") or item.get("value") or ""
    return str(item).strip()


def _names(items) -> list[str]:
    names = [
        i.get("prettyName") or i.get("preferredLabel") or i.get("name")
        if isinstance(i, dict)
        else i
        for i in items or []
    ]
    return [str(n) for n in names if n]


def _range(low, high) -> str:
    return " - ".join(filter(None, (_display(low), _display(high))))


def from_search_row(row: dict) -> dict:
    row = clean(row)
    job_type = str(row.get("job_type") or "").lower()
    budget = _display(row.get("budget"))
    if not budget and (hourly := _range(row.get("hourly_min"), row.get("hourly_max"))):
        budget = f"{hourly}/hr"
    count = row.get("proposal_count")
    fields = {
        "title": (row.get("title") or "Untitled job")[:500],
        "description": row.get("description") or row.get("description_snippet") or "",
        "url": row.get("url") or "",
        "job_type": job_type,
        "budget": budget,
        "skills": _names(row.get("skills")),
        "client": row.get("client") or {},
        "proposals": str(count if count is not None else row.get("proposals_tier") or ""),
        "posted": str(row.get("published_date") or row.get("created_date") or ""),
        "connects_cost": _int(row.get("connects_cost") or row.get("connect_price")),
    }
    if row.get("applied") is True:
        fields["status"] = Job.Status.APPLIED
    return fields


def from_details(payload: dict) -> dict:
    """Only returns fields the response actually has, so it never blanks search data."""
    payload = clean(payload)
    posting = dig(payload, "data", "marketplaceJobPosting") or payload.get("job") or {}
    terms = posting.get("contractTerms") or {}
    hourly = terms.get("hourlyContractTerms") or {}
    budget = _display(dig(terms, "fixedPriceContractTerms", "amount"))
    if not budget and (
        rate := _range(hourly.get("hourlyBudgetMin"), hourly.get("hourlyBudgetMax"))
    ):
        budget = f"{rate}/hr"
    client = payload.get("client_record") or payload.get("client") or {}
    questions = [_question_text(q) for q in payload.get("screening_questions") or []]
    fields = {
        "title": (dig(posting, "content", "title") or "")[:500],
        "description": dig(posting, "content", "description") or "",
        "url": payload.get("url") or "",
        "job_type": str(terms.get("contractType") or "").lower(),
        "budget": budget,
        "client": client,
        "screening_questions": [q for q in questions if q],
        "connects_cost": _int(payload.get("connects_cost")),
        "can_apply": payload.get("can_apply"),
    }
    fields = {k: v for k, v in fields.items() if v not in (None, "", [], {})}
    fields["details"] = payload
    if payload.get("applied") is True:
        fields["status"] = Job.Status.APPLIED
    return fields


def _apply(job: Job, fields: dict) -> Job:
    for name, value in fields.items():
        if name == "client":
            value = {**job.client, **value}
        setattr(job, name, value)
    return job


def search(saved: SavedSearch) -> tuple[int, int]:
    """Run one saved search. Returns (seen, new)."""
    action, params = saved.to_mcp()
    rows = mcp_client.call("find_jobs", action, **params).get("jobs") or []
    seen = new = 0
    for row in rows:
        if not row.get("id"):
            continue
        fields = from_search_row(row)
        job, created = Job.objects.get_or_create(upwork_id=str(row["id"]), defaults=fields)
        if not created and fields.get("status") == Job.Status.APPLIED:
            job.status = Job.Status.APPLIED
            job.save(update_fields=["status"])
        job.found_by.add(saved)
        seen += 1
        new += created
    return seen, new


def refresh(job: Job) -> Job:
    """Read the full posting: description, screening questions, Connects, eligibility."""
    payload = mcp_client.call("find_jobs", "get", id=job.upwork_id)
    fields = from_details(payload)
    _apply(job, fields).save(update_fields=list(fields))
    return job


def add_by_reference(reference: str) -> Job:
    """Add a job from a pasted Upwork link or id."""
    payload = mcp_client.call("find_jobs", "get", id=reference)
    fields = from_details(payload)
    # Applying needs the numeric id, which only the response carries.
    upwork_id = str(dig(payload, "data", "marketplaceJobPosting", "id") or payload.get("id") or "")
    if not upwork_id.isdigit() or "title" not in fields:
        raise UpworkError("Upwork did not return that job. Check the link.")
    if not fields.get("url") and reference.startswith("https://www.upwork.com/"):
        fields["url"] = reference
    job = Job.objects.filter(upwork_id=upwork_id).first() or Job(upwork_id=upwork_id)
    _apply(job, fields).save()
    return job
