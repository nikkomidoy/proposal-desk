"""Finish signing in to Upwork, whichever way the browser's answer reached us."""

from .models import UpworkConnection
from .services import mcp_client, oauth
from .services.errors import UpworkError
from .tasks import import_profile

FREELANCER_ROLES = ("TALENT", "FL_AGENCY")


def complete(session, params) -> None:
    try:
        oauth.finish(session, params)
        rows = mcp_client.call("list_accounts", account=False)
        _save_accounts(rows.get("accounts") or rows.get("items") or [])
    except UpworkError as exc:
        UpworkConnection.objects.filter(pk=1).update(last_error=str(exc))
        raise


def _save_accounts(rows) -> None:
    connection = UpworkConnection.load()
    connection.accounts = [
        {
            "org_uid": str(a["org_uid"]),
            "name": a.get("name") or "Upwork account",
            "role": a["role"],
            "role_label": a.get("role_label") or a["role"],
        }
        for a in rows
        if a.get("role") in FREELANCER_ROLES and not a.get("suspended")
    ]
    previous, connection.org_uid = connection.org_uid, ""
    connection.account_name = connection.role = ""
    known = {a["org_uid"] for a in connection.accounts}
    if len(known) == 1 or previous in known:
        connection.select_account(previous if previous in known else known.pop())
    connection.last_error = (
        "" if connection.accounts else "No active freelancer account was found on this login."
    )
    connection.save()
    if connection.org_uid:
        import_profile.enqueue()
