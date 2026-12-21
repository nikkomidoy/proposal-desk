from django.contrib import admin, messages
from django.db.models import JSONField
from django.forms import Textarea
from django.http import HttpResponseRedirect
from django.urls import reverse

from . import tasks
from .models import (
    AssistantSettings,
    FreelancerProfile,
    Job,
    Proposal,
    SavedSearch,
    SearchRun,
    UpworkConnection,
)

admin.site.site_header = admin.site.site_title = "Proposal Desk"
admin.site.index_title = "Manage"


class SingletonAdmin(admin.ModelAdmin):
    """Skips the list page: there is only one row."""

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        row = self.model.load()
        opts = self.model._meta
        return HttpResponseRedirect(
            reverse(f"admin:{opts.app_label}_{opts.model_name}_change", args=[row.pk])
        )


@admin.register(FreelancerProfile)
class FreelancerProfileAdmin(SingletonAdmin):
    readonly_fields = ["upwork_profile"]
    fieldsets = [
        ("What proposals can say about you", {
            "fields": ["name", "headline", "skills", "experience", "portfolio_links"]}),
        ("What you want", {
            "fields": ["hourly_rate", "minimum_fixed_budget", "job_preferences"]}),
        ("How you sound", {"fields": ["writing_style"]}),
        ("Imported from Upwork", {"classes": ["collapse"], "fields": ["upwork_profile"]}),
    ]  # fmt: skip


@admin.register(AssistantSettings)
class AssistantSettingsAdmin(SingletonAdmin):
    pass


@admin.register(UpworkConnection)
class UpworkConnectionAdmin(SingletonAdmin):
    fields = readonly_fields = ["account_name", "role", "connected", "connected_at", "last_error"]

    @admin.display(boolean=True)
    def connected(self, obj):
        return obj.is_ready


@admin.register(SavedSearch)
class SavedSearchAdmin(admin.ModelAdmin):
    list_display = ["name", "enabled", "mode", "query", "job_type", "budget_min", "rate_min"]
    list_editable = ["enabled"]
    fieldsets = [
        (None, {"fields": ["name", "enabled", "mode"]}),
        ("Keyword search", {
            "description": "Ignored for searches matched to your Upwork profile.",
            "fields": ["query", "job_type", "experience_level", "budget_min", "rate_min",
                       "proposals_max", "verified_payment_only"]}),
    ]  # fmt: skip


@admin.register(SearchRun)
class SearchRunAdmin(admin.ModelAdmin):
    list_display = ["created_at", "status", "jobs_seen", "jobs_new", "message"]
    list_filter = ["status"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = [
        "title",
        "status",
        "fit_score",
        "fit_verdict",
        "budget",
        "connects_cost",
        "found_at",
    ]
    list_filter = ["status", "fit_verdict", "job_type", "found_by"]
    search_fields = ["title", "description", "upwork_id"]
    list_per_page = 50
    readonly_fields = ["upwork_id", "found_at", "details", "client"]
    filter_horizontal = ["found_by"]
    actions = ["score_again", "dismiss"]

    def has_add_permission(self, request):
        return False

    @admin.action(description="Score again with Claude")
    def score_again(self, request, queryset):
        for pk in queryset.values_list("pk", flat=True):
            tasks.evaluate_job.enqueue(pk)
        messages.info(request, "Scoring in the background.")

    @admin.action(description="Dismiss")
    def dismiss(self, request, queryset):
        queryset.exclude(status=Job.Status.APPLIED).update(status=Job.Status.DISMISSED)


@admin.register(Proposal)
class ProposalAdmin(admin.ModelAdmin):
    """A record of proposals. Editing and sending happen in the app, where previews are checked."""

    list_display = ["job", "status", "bid_amount", "submitted_by", "submitted_at", "updated_at"]
    list_filter = ["status"]
    search_fields = ["job__title", "cover_letter"]
    formfield_overrides = {JSONField: {"widget": Textarea}}

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
