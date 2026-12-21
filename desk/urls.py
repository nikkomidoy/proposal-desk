from django.urls import path

from . import api

urlpatterns = [
    path("overview", api.overview),
    path("upwork/connect", api.connect),
    path("upwork/finish", api.finish_connect),
    path("upwork/account", api.choose_account),
    path("upwork/acknowledge-policy", api.acknowledge_policy),
    path("scan", api.scan),
    path("jobs", api.job_list),
    path("jobs/<int:pk>", api.job_detail),
    path("jobs/<int:pk>/evaluate", api.job_evaluate),
    path("jobs/<int:pk>/draft", api.job_draft),
    path("proposals/<int:pk>", api.proposal_detail),
    path("proposals/<int:pk>/preview", api.proposal_preview),
    path("proposals/<int:pk>/submit", api.proposal_submit),
    path("proposals/<int:pk>/check", api.proposal_check),
]
