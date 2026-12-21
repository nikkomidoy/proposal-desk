"""Calls Upwork's official MCP server.

Conventions come from https://github.com/upwork/upwork-agent-plugin: every tool takes
{action, org_uid, params}, failures are flagged with isError, and the payload is JSON text.
"""

import json

import httpx2
from asgiref.sync import async_to_sync
from django.conf import settings
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from ..models import UpworkConnection
from . import oauth
from .errors import OutcomeUnknown, UpworkError

TIMEOUT = 60


class _Unauthorized(Exception):
    pass


async def _call(token: str, tool: str, arguments: dict, role: str):
    seen_401 = False

    async def note_status(response):
        nonlocal seen_401
        seen_401 = seen_401 or response.status_code == 401

    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=TIMEOUT,
        event_hooks={"response": [note_status]},
    ) as http:
        try:
            transport = streamable_http_client(settings.UPWORK_MCP_URL, http_client=http)
            async with Client(transport, read_timeout_seconds=TIMEOUT) as client:
                # Names may be namespaced ("upwork__find_jobs"), and an account in compact mode
                # only registers a generic "execute_tool".
                names = {t.name.split("__")[-1]: t.name for t in (await client.list_tools()).tools}
                if tool in names:
                    return await client.call_tool(names[tool], arguments)
                if "execute_tool" in names:
                    return await client.call_tool(
                        names["execute_tool"], {"tool_name": tool, "role": role, **arguments}
                    )
        except Exception as exc:
            if seen_401:
                raise _Unauthorized from exc
            raise
    raise UpworkError(f"This Upwork account does not offer the '{tool}' tool.")


def _find_upwork_error(exc: BaseException) -> UpworkError | None:
    if isinstance(exc, UpworkError):
        return exc
    for inner in getattr(exc, "exceptions", ()):
        if found := _find_upwork_error(inner):
            return found
    return None


def _payload(result) -> dict:
    text = next((c.text for c in result.content if getattr(c, "text", None)), "")
    try:
        data = json.loads(text)
    except ValueError:
        data = result.structured_content or {"message": text}
    if not isinstance(data, dict):
        data = {"items": data}
    if result.is_error or data.get("status") in ("error", "needs_details"):
        reason = data.get("reason") or data.get("message") or data.get("error") or text[:500]
        trace = f" (Upwork trace {data['trace_id']})" if data.get("trace_id") else ""
        raise UpworkError(
            f"{reason or 'Upwork rejected the request.'}{trace}",
            code=str(data.get("error_code") or ""),
            retry_after=data.get("retry_after_seconds"),
        )
    return data


def call(tool: str, action: str | None = None, *, account: bool = True, **params) -> dict:
    connection = UpworkConnection.load()
    arguments: dict = {}
    if action:
        arguments["action"] = action
    if account:
        if not connection.org_uid:
            raise UpworkError("Choose which Upwork account to use first.")
        arguments["org_uid"] = connection.org_uid
    if params:
        arguments["params"] = params

    token = oauth.access_token()
    for attempt in range(2):
        try:
            result = async_to_sync(_call)(token, tool, arguments, connection.role)
        except _Unauthorized:
            # A 401 means nothing ran, so repeating the call is safe, writes included.
            if attempt:
                raise UpworkError("Upwork rejected the sign-in. Reconnect Upwork.") from None
            token = oauth.access_token(rejected=token)
        except Exception as exc:
            if known := _find_upwork_error(exc):
                raise known from exc
            raise OutcomeUnknown("Lost contact with Upwork during the request.") from exc
        else:
            return _payload(result)
    raise AssertionError("unreachable")
