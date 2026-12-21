from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from . import crypto


class Singleton(models.Model):
    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class FreelancerProfile(Singleton):
    """What Claude knows about you. Proposals only use facts found here."""

    name = models.CharField(max_length=120, blank=True, help_text="How you sign proposals.")
    headline = models.CharField(max_length=200, blank=True)
    skills = models.TextField(blank=True, help_text="Comma separated, strongest first.")
    experience = models.TextField(
        blank=True,
        help_text="Real projects, roles and results. The more specific this is, the better the "
        "proposals. Claude is told never to go beyond it.",
    )
    portfolio_links = models.TextField(blank=True, help_text="One per line, with a short note.")
    hourly_rate = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True, help_text="Your usual rate, USD."
    )
    minimum_fixed_budget = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, help_text="USD."
    )
    job_preferences = models.TextField(
        blank=True, help_text="What you want and what to avoid. Used to score jobs."
    )
    writing_style = models.TextField(
        blank=True, help_text="Tone, length, phrases to use or avoid, or a sample you like."
    )
    upwork_profile = models.JSONField(
        default=dict, blank=True, help_text="Imported from Upwork when you connect."
    )

    class Meta:
        verbose_name = verbose_name_plural = "My profile"

    def __str__(self):
        return self.name or "My profile"

    @property
    def is_ready(self) -> bool:
        return bool(self.experience.strip() or self.upwork_profile)


class AssistantSettings(Singleton):
    auto_scan = models.BooleanField(default=True, help_text="Look for jobs on a schedule.")
    scan_interval_hours = models.PositiveSmallIntegerField(
        default=6,
        validators=[MinValueValidator(1), MaxValueValidator(168)],
        help_text="Upwork meters job searches, so keep this to a few times a day.",
    )
    max_new_jobs_per_scan = models.PositiveSmallIntegerField(
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(50)],
        help_text="Each new job costs one Upwork lookup and one Claude call.",
    )
    auto_draft = models.BooleanField(
        default=True, help_text="Draft a proposal automatically for strong matches."
    )
    auto_draft_min_score = models.PositiveSmallIntegerField(
        default=75, validators=[MaxValueValidator(100)]
    )

    class Meta:
        verbose_name = verbose_name_plural = "Assistant settings"

    def __str__(self):
        return "Assistant settings"


class UpworkConnection(Singleton):
    account_name = models.CharField(max_length=200, blank=True, editable=False)
    role = models.CharField(max_length=20, blank=True, editable=False)
    org_uid = models.CharField(max_length=100, blank=True, editable=False)
    accounts = models.JSONField(default=list, editable=False)
    # OAuth endpoints and the dynamically registered client; no secrets a user could reuse.
    oauth = models.TextField(blank=True, editable=False)
    tokens = models.TextField(blank=True, editable=False)
    last_error = models.TextField(blank=True, editable=False)
    connected_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        verbose_name = verbose_name_plural = "Upwork connection"

    def __str__(self):
        return self.account_name or "Not connected"

    @property
    def is_signed_in(self) -> bool:
        return bool(crypto.decrypt(self.tokens).get("access_token"))

    @property
    def is_ready(self) -> bool:
        return self.is_signed_in and bool(self.org_uid)

    def select_account(self, org_uid: str) -> None:
        account = next((a for a in self.accounts if a["org_uid"] == org_uid), None)
        if account is None:
            raise ValidationError("Unknown Upwork account.")
        self.org_uid = account["org_uid"]
        self.role = account["role"]
        self.account_name = account["name"]


class SavedSearch(models.Model):
    class Mode(models.TextChoices):
        RECENT = "most_recent", "Matched to my Upwork profile, newest first"
        BEST = "best_match", "Matched to my Upwork profile, best match"
        KEYWORDS = "keywords", "Keywords"

    class JobType(models.TextChoices):
        ANY = "", "Any"
        FIXED = "fixed", "Fixed price"
        HOURLY = "hourly", "Hourly"

    class Level(models.TextChoices):
        ANY = "", "Any"
        ENTRY = "entry_level", "Entry"
        INTERMEDIATE = "intermediate", "Intermediate"
        EXPERT = "expert", "Expert"

    name = models.CharField(max_length=100)
    enabled = models.BooleanField(default=True)
    mode = models.CharField(max_length=20, choices=Mode, default=Mode.KEYWORDS)
    query = models.CharField(
        max_length=200, blank=True, help_text="For keyword searches, e.g. django react aws"
    )
    # The filters below apply to keyword searches.
    job_type = models.CharField(max_length=10, choices=JobType, blank=True)
    experience_level = models.CharField(max_length=20, choices=Level, blank=True)
    budget_min = models.PositiveIntegerField(null=True, blank=True, help_text="Fixed price, USD.")
    rate_min = models.PositiveIntegerField(null=True, blank=True, help_text="Hourly, USD.")
    proposals_max = models.PositiveIntegerField(
        null=True, blank=True, help_text="Skip jobs that already have more proposals than this."
    )
    verified_payment_only = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "saved searches"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        if self.mode == self.Mode.KEYWORDS and not self.query.strip():
            raise ValidationError({"query": "A keyword search needs keywords."})

    def to_mcp(self) -> tuple[str, dict]:
        if self.mode != self.Mode.KEYWORDS:
            return "smart_search", {"mode": self.mode, "limit": 10}
        params = {
            "query": self.query,
            "sort": "recency",
            "limit": 10,
            "job_type": self.job_type,
            "experience_level": self.experience_level,
            "budget_min": self.budget_min,
            "rate_min": self.rate_min,
            "proposals_max": self.proposals_max,
            "verified_payment_only": self.verified_payment_only or None,
        }
        return "search", {k: v for k, v in params.items() if v not in (None, "")}


class SearchRun(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued"
        RUNNING = "running"
        DONE = "done"
        FAILED = "failed"

    status = models.CharField(max_length=10, choices=Status, default=Status.QUEUED)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    jobs_seen = models.PositiveIntegerField(default=0)
    jobs_new = models.PositiveIntegerField(default=0)
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} ({self.status})"


class Job(models.Model):
    class Status(models.TextChoices):
        NEW = "new"
        SHORTLISTED = "shortlisted"
        DISMISSED = "dismissed"
        APPLIED = "applied"

    class Verdict(models.TextChoices):
        APPLY = "apply"
        MAYBE = "maybe"
        SKIP = "skip"

    upwork_id = models.CharField(max_length=40, unique=True)
    status = models.CharField(max_length=12, choices=Status, default=Status.NEW, db_index=True)
    title = models.CharField(max_length=500)
    description = models.TextField(blank=True)
    url = models.URLField(max_length=500, blank=True)
    job_type = models.CharField(max_length=20, blank=True)
    budget = models.CharField(max_length=100, blank=True)
    skills = models.JSONField(default=list, blank=True)
    client = models.JSONField(default=dict, blank=True)
    screening_questions = models.JSONField(default=list, blank=True)
    proposals = models.CharField(max_length=40, blank=True, help_text="Competing proposals.")
    connects_cost = models.PositiveIntegerField(null=True, blank=True)
    can_apply = models.BooleanField(null=True, blank=True)
    posted = models.CharField(max_length=60, blank=True)
    details = models.JSONField(default=dict, blank=True, help_text="Full response from Upwork.")
    found_by = models.ManyToManyField(SavedSearch, blank=True, related_name="jobs")
    found_at = models.DateTimeField(auto_now_add=True)

    fit_score = models.PositiveSmallIntegerField(null=True, blank=True)
    fit_verdict = models.CharField(max_length=10, choices=Verdict, blank=True)
    fit_summary = models.TextField(blank=True)
    fit_strengths = models.JSONField(default=list, blank=True)
    fit_concerns = models.JSONField(default=list, blank=True)
    fit_error = models.TextField(blank=True)

    class Meta:
        ordering = [models.F("fit_score").desc(nulls_last=True), "-found_at"]

    def __str__(self):
        return self.title


class Proposal(models.Model):
    """One proposal per job. Nothing reaches a client until a person submits a preview."""

    class Status(models.TextChoices):
        DRAFTING = "drafting"
        DRAFT = "draft"
        PREVIEWED = "previewed"
        SUBMITTING = "submitting"
        SUBMITTED = "submitted"
        UNKNOWN = "unknown", "Unknown: check Upwork"

    COVER_LETTER_MAX = 5000  # enforced by Upwork

    job = models.OneToOneField(Job, on_delete=models.CASCADE, related_name="proposal")
    status = models.CharField(max_length=12, choices=Status, default=Status.DRAFT)
    cover_letter = models.TextField(blank=True)
    answers = models.JSONField(default=list, blank=True, help_text="[{question, answer}]")
    bid_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    bid_rationale = models.TextField(blank=True)
    review_notes = models.JSONField(
        default=list, blank=True, help_text="Things Claude wants you to check."
    )
    preview = models.JSONField(default=dict, blank=True)
    preview_id = models.CharField(max_length=200, blank=True)
    preview_type = models.CharField(max_length=60, blank=True)
    error = models.TextField(blank=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Proposal for {self.job}"

    def clear_preview(self) -> None:
        self.preview, self.preview_id, self.preview_type = {}, "", ""
        if self.status == self.Status.PREVIEWED:
            self.status = self.Status.DRAFT
