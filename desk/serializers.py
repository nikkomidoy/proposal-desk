from rest_framework import serializers

from .models import Job, Proposal


class AnswerSerializer(serializers.Serializer):
    question = serializers.CharField()
    answer = serializers.CharField(allow_blank=True)


class ProposalSerializer(serializers.ModelSerializer):
    answers = AnswerSerializer(many=True, required=False)

    class Meta:
        model = Proposal
        fields = [
            "id", "status", "cover_letter", "answers", "bid_amount", "bid_rationale",
            "review_notes", "preview", "preview_id", "error", "submitted_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = [f for f in fields if f not in ("cover_letter", "answers", "bid_amount")]
        extra_kwargs = {
            "cover_letter": {"max_length": Proposal.COVER_LETTER_MAX, "trim_whitespace": False},
            "bid_amount": {"min_value": 0},
        }


class JobListSerializer(serializers.ModelSerializer):
    proposal_status = serializers.CharField(source="proposal.status", default=None)

    class Meta:
        model = Job
        fields = [
            "id", "status", "title", "url", "job_type", "budget", "skills", "proposals",
            "connects_cost", "can_apply", "posted", "found_at", "fit_score", "fit_verdict",
            "fit_summary", "fit_error", "proposal_status",
        ]  # fmt: skip


class JobSerializer(JobListSerializer):
    proposal = ProposalSerializer(read_only=True, default=None)

    class Meta(JobListSerializer.Meta):
        fields = [
            *JobListSerializer.Meta.fields, "description", "client", "screening_questions",
            "fit_strengths", "fit_concerns", "proposal",
        ]  # fmt: skip
        read_only_fields = [f for f in fields if f != "status"]
        extra_kwargs = {
            # "applied" comes from Upwork, not from a click here.
            "status": {"choices": [Job.Status.NEW, Job.Status.SHORTLISTED, Job.Status.DISMISSED]}
        }
