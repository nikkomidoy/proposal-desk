"""Sign in to Upwork's MCP server (OAuth 2.1, PKCE, dynamic client registration).

The MCP SDK's own provider keeps one coroutine alive from redirect to callback. That does not
work across gunicorn workers, so the flow is split in two requests here and reuses the SDK's
discovery helpers and models.
"""

import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx2
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    issuers_match,
)

from .. import crypto
from ..models import UpworkConnection
from .errors import NotConnected, UpworkError

REFRESH_MARGIN = 60  # seconds


# Upwork only registers callback addresses on the user's own computer (checked 2026-12-21: any
# public domain gets invalid_redirect_uri). A hosted install therefore sends the browser to this
# address, where nothing listens, and the person pastes the resulting link into the app.
PASTE_REDIRECT_URI = "http://localhost:53682/upwork-callback"


def needs_paste() -> bool:
    return urlsplit(settings.SITE_URL).hostname not in ("localhost", "127.0.0.1")


def redirect_uri() -> str:
    return PASTE_REDIRECT_URI if needs_paste() else f"{settings.SITE_URL}/oauth/upwork/callback"


def _first_json(http: httpx2.Client, urls: list[str]) -> dict:
    for url in urls:
        response = http.get(url)
        if response.status_code == 200:
            return response.json()
    return {}


def _discover(http: httpx2.Client) -> dict:
    server = settings.UPWORK_MCP_URL
    resource = _first_json(http, build_protected_resource_metadata_discovery_urls(None, server))
    issuer = next(iter(resource.get("authorization_servers") or []), None)
    metadata = _first_json(
        http, build_oauth_authorization_server_metadata_discovery_urls(issuer, server)
    )
    if not metadata.get("authorization_endpoint") or not metadata.get("token_endpoint"):
        raise UpworkError("Upwork's sign-in configuration could not be read. Try again later.")
    if issuer and not issuers_match(metadata.get("issuer", ""), issuer):
        raise UpworkError("Upwork's sign-in configuration is inconsistent, so it was not used.")
    return {
        "issuer": metadata.get("issuer", ""),
        "iss_required": bool(metadata.get("authorization_response_iss_parameter_supported")),
        "authorization_endpoint": metadata["authorization_endpoint"],
        "token_endpoint": metadata["token_endpoint"],
        "registration_endpoint": metadata.get("registration_endpoint"),
        "scope": " ".join(resource.get("scopes_supported") or []),
        "resource": resource.get("resource") or server,
    }


def _register(http: httpx2.Client, oauth: dict) -> dict:
    if not oauth["registration_endpoint"]:
        raise UpworkError("Upwork's server does not accept new app registrations.")
    body = {
        "client_name": "Proposal Desk",
        "redirect_uris": [redirect_uri()],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    if oauth["scope"]:
        body["scope"] = oauth["scope"]
    response = http.post(oauth["registration_endpoint"], json=body)
    if response.status_code not in (200, 201):
        raise UpworkError(
            f"Upwork refused to register this app for {redirect_uri()} "
            f"(HTTP {response.status_code}): {response.text[:300]}"
        )
    return response.json()


def start(session) -> str:
    """Return the Upwork URL to send the browser to."""
    connection = UpworkConnection.load()
    try:
        with httpx2.Client(timeout=20) as http:
            oauth = _discover(http)
            previous = crypto.decrypt(connection.oauth)
            if (
                previous.get("issuer") == oauth["issuer"]
                and previous.get("redirect_uri") == redirect_uri()
            ):
                oauth["client"] = previous["client"]
            else:
                oauth["client"] = _register(http, oauth)
    except httpx2.HTTPError as exc:
        raise UpworkError(f"Could not reach Upwork: {exc}") from exc
    oauth["redirect_uri"] = redirect_uri()
    connection.oauth = crypto.encrypt(oauth)
    connection.save(update_fields=["oauth"])

    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
    session["upwork_oauth"] = {"verifier": verifier, "state": state}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    query = {
        "response_type": "code",
        "client_id": oauth["client"]["client_id"],
        "redirect_uri": oauth["redirect_uri"],
        "state": state,
        "code_challenge": challenge.rstrip(b"=").decode(),
        "code_challenge_method": "S256",
        "resource": oauth["resource"],
    }
    if oauth["scope"]:
        query["scope"] = oauth["scope"]
    separator = "&" if "?" in oauth["authorization_endpoint"] else "?"
    return f"{oauth['authorization_endpoint']}{separator}{urlencode(query)}"


def _token_request(oauth: dict, data: dict) -> dict:
    client = oauth["client"]
    body = {**data, "client_id": client["client_id"], "resource": oauth["resource"]}
    auth = None
    if secret := client.get("client_secret"):
        if client.get("token_endpoint_auth_method") == "client_secret_basic":
            auth = (client["client_id"], secret)
        else:
            body["client_secret"] = secret
    try:
        response = httpx2.post(oauth["token_endpoint"], data=body, auth=auth, timeout=20)
    except httpx2.HTTPError as exc:
        raise UpworkError(f"Could not reach Upwork: {exc}") from exc
    if response.status_code >= 500:
        raise UpworkError("Upwork's sign-in service is unavailable. Try again later.")
    if response.status_code != 200:
        raise NotConnected("Upwork no longer accepts the saved sign-in. Reconnect Upwork.")
    token = response.json()
    token["expires_at"] = time.time() + int(token.get("expires_in") or 3600)
    return token


def finish(session, params) -> None:
    """Handle the redirect back from Upwork."""
    pending = session.pop("upwork_oauth", None)
    if not pending or not secrets.compare_digest(pending["state"], params.get("state", "")):
        raise UpworkError("That sign-in link expired. Start again.")
    connection = UpworkConnection.load()
    oauth = crypto.decrypt(connection.oauth)
    iss = params.get("iss")
    if (iss or oauth.get("iss_required")) and not issuers_match(iss or "", oauth["issuer"]):
        raise UpworkError("The sign-in response did not come from Upwork, so it was ignored.")
    if "code" not in params:
        raise UpworkError(f"Upwork sign-in was not completed ({params.get('error', 'no code')}).")
    token = _token_request(
        oauth,
        {
            "grant_type": "authorization_code",
            "code": params["code"],
            "redirect_uri": oauth["redirect_uri"],
            "code_verifier": pending["verifier"],
        },
    )
    connection.tokens = crypto.encrypt(token)
    connection.connected_at = timezone.now()
    connection.last_error = ""
    connection.save()


def access_token(rejected: str | None = None) -> str:
    """A valid access token. Pass the token Upwork just rejected to force a refresh.

    The row lock matters: refresh tokens can be single-use, and the web and worker processes
    would otherwise race to spend the same one.
    """
    failure = None
    with transaction.atomic():
        connection = UpworkConnection.objects.select_for_update().filter(pk=1).first()
        token = crypto.decrypt(connection.tokens) if connection else {}
        if not token.get("access_token"):
            raise NotConnected("Connect your Upwork account first.")
        fresh = token["expires_at"] - REFRESH_MARGIN > time.time()
        if fresh and token["access_token"] != rejected:
            return token["access_token"]
        try:
            if not token.get("refresh_token"):
                raise NotConnected("Your Upwork sign-in expired. Reconnect Upwork.")
            renewed = _token_request(
                crypto.decrypt(connection.oauth),
                {"grant_type": "refresh_token", "refresh_token": token["refresh_token"]},
            )
            renewed.setdefault("refresh_token", token["refresh_token"])
            connection.tokens = crypto.encrypt(renewed)
            connection.save(update_fields=["tokens"])
            return renewed["access_token"]
        except NotConnected as exc:
            connection.tokens = ""
            connection.last_error = str(exc)
            connection.save(update_fields=["tokens", "last_error"])
            failure = exc
    raise failure  # after the block, so clearing the tokens is committed
