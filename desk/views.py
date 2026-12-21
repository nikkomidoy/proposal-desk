from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db import connection as db
from django.http import HttpResponse
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie

from . import connect
from .services.errors import UpworkError


def healthz(request):
    return HttpResponse("ok", content_type="text/plain")


def readyz(request):
    with db.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok", content_type="text/plain")


@staff_member_required
@ensure_csrf_cookie
@never_cache
def app(request):
    index = settings.FRONTEND_DIST / "index.html"
    if not index.exists():
        return HttpResponse(
            "The frontend is not built. Run `npm run build` in frontend/, "
            "or use `npm run dev` and open http://localhost:5173.",
            status=503,
            content_type="text/plain",
        )
    return HttpResponse(index.read_text())


@staff_member_required
@never_cache
def upwork_callback(request):
    try:
        connect.complete(request.session, request.GET)
    except UpworkError as exc:
        messages.error(request, str(exc))
    return redirect("app")
