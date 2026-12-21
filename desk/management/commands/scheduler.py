"""Queues scans when they are due, plus nightly housekeeping. Run exactly one of these."""

import logging
import time
from datetime import date, timedelta

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from desk.models import AssistantSettings, SearchRun, UpworkConnection
from desk.tasks import queue_scan

log = logging.getLogger(__name__)


def scan_is_due() -> bool:
    options = AssistantSettings.load()
    if not options.auto_scan or not UpworkConnection.load().is_ready:
        return False
    last = SearchRun.objects.first()
    interval = timedelta(hours=options.scan_interval_hours)
    return last is None or last.created_at + interval <= timezone.now()


def nightly() -> None:
    call_command("prune_db_task_results")
    call_command("clearsessions")
    if "dbbackup" in settings.INSTALLED_APPS:
        call_command("dbbackup", clean=True, interactive=False)


class Command(BaseCommand):
    help = __doc__

    def handle(self, *args, **options):
        last_night: date | None = None
        while True:
            close_old_connections()
            try:
                if scan_is_due():
                    queue_scan()
                now = timezone.localtime()
                if now.hour == 3 and last_night != now.date():
                    last_night = now.date()
                    nightly()
            except Exception:
                log.exception("Scheduler step failed; trying again in a minute")
            time.sleep(60)
