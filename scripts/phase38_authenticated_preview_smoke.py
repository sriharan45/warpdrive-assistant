"""Authenticated, synthetic-user smoke test for the isolated Phase 38 Preview API.

Requires PREVIEW_ALICE_PASSWORD and PREVIEW_BOB_PASSWORD from the GitHub
Environment named phase38-preview. Never prints credentials or access tokens.
All created memory records are deleted in a finally block.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener
import uuid


BASE_URL = os.environ.get(
    "PREVIEW_API_BASE_URL",
    "https://warpdrive-assistant-preview.onrender.com",
).rstrip("/")
ORIGIN = os.environ.get(
    "PREVIEW_FRONTEND_ORIGIN",
    "https://warpdrive-assistant-frontend-git-feature-phas-f6c19e-sriharan45.vercel.app",
).rstrip("/")

ACCOUNTS = {
    "alice": {
        "email": "alice.preview@warpdrive.invalid",
        "password": os.environ.get("PREVIEW_ALICE_PASSWORD", ""),
    },
    "bob": {
        "email": "bob.preview@warpdrive.invalid",
        "password": os.environ.get("PREVIEW_BOB_PASSWORD", ""),
    },
}


class PreviewApi:
    def __init__(self) -> None:
        self.cookies = http.cookiejar.CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.cookies))
        self.access_token: str | None = None

    def call(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: dict | None = None,
        authenticated: bool = True,
    ) -> tuple[int, dict | None]:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "Origin": ORIGIN,
            "X-Requested-With": "WarpDrive",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        if authenticated and self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"

        request = Request(
            f"{BASE_URL}{path}",
            data=body,
            headers=headers,
            method=method,
        )
        try:
            response = self.opener.open(request, timeout=25)
        except HTTPError as error:
            response = error
        except URLError as error:
            raise AssertionError(f"{method} {path}: preview backend connection failed") from error

        raw = response.read().decode("utf-8", errors="replace")
        content_type = response.headers.get("content-type", "")
        if raw and "json" not in content_type.lower():
            raise AssertionError(f"{method} {path}: expected JSON response, received {content_type}")
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError as error:
            raise AssertionError(f"{method} {path}: malformed JSON response") from error
        return response.status, parsed if isinstance(parsed, dict) else None

    def login(self, account_name: str) -> None:
        account = ACCOUNTS[account_name]
        status_code, result = self.call(
            "/api/auth/employee/check-email",
            method="POST",
            payload={"email": account["email"]},
            authenticated=False,
        )
        assert status_code == 200 and result and result.get("status") == "activated", (
            f"{account_name}: preview employee is not active"
        )

        status_code, result = self.call(
            "/api/auth/login",
            method="POST",
            payload={"email": account["email"], "password": account["password"]},
            authenticated=False,
        )
        assert status_code == 200 and result, f"{account_name}: login failed (HTTP {status_code})"
        assert "refresh_token" not in result, "login returned a refresh token in JSON"
        assert any(cookie.name == "warpdrive_refresh_token" for cookie in self.cookies), (
            "login did not set the HttpOnly refresh cookie"
        )
        token = result.get("access_token")
        assert isinstance(token, str) and token, f"{account_name}: access token missing"
        self.access_token = token

        status_code, profile = self.call("/api/auth/me")
        assert status_code == 200 and profile, f"{account_name}: authenticated profile check failed"
        assert profile.get("email") == account["email"], f"{account_name}: profile identity mismatch"
        assert profile.get("role") == "employee", f"{account_name}: expected employee role"
        print(f"PASS: {account_name} authenticated as the expected synthetic employee")

    def logout(self, account_name: str) -> None:
        if not any(cookie.name == "warpdrive_refresh_token" for cookie in self.cookies):
            return
        status_code, result = self.call(
            "/api/auth/logout",
            method="POST",
            payload={},
            authenticated=False,
        )
        assert status_code == 200 and result and result.get("logged_out") is True, (
            f"{account_name}: logout failed (HTTP {status_code})"
        )
        self.cookies.clear()
        self.access_token = None
        print(f"PASS: {account_name} logged out and refresh cookie revoked")


def expect_status(api: PreviewApi, method: str, path: str, expected: int, payload: dict | None = None):
    status_code, result = api.call(path, method=method, payload=payload)
    assert status_code == expected, f"{method} {path}: expected HTTP {expected}, got {status_code}"
    return result


def run() -> None:
    missing = [name for name, account in ACCOUNTS.items() if not account["password"]]
    if missing:
        raise SystemExit(
            "Missing GitHub Environment secrets: PREVIEW_ALICE_PASSWORD and/or PREVIEW_BOB_PASSWORD. "
            "Add them to the phase38-preview environment before manually running this workflow."
        )

    alice = PreviewApi()
    bob = PreviewApi()
    marker = uuid.uuid4().hex
    alice_permanent_id: str | None = None
    alice_temporary_id: str | None = None
    bob_permanent_id: str | None = None
    bob_temporary_id: str | None = None

    try:
        alice.login("alice")
        alice_status, alice_list = alice.call("/api/memories?category=all&limit=100")
        assert alice_status == 200 and alice_list is not None, "Alice memory list failed"
        print("PASS: Alice first authenticated memory access initialized her isolated tenant schema")

        permanent_text = f"Phase 38 authenticated preview test fact {marker}"
        created = expect_status(
            alice,
            "POST",
            "/api/memories",
            201,
            {"category": "permanent", "content": permanent_text},
        )
        assert created and created.get("category") == "permanent"
        alice_permanent_id = str(created["id"])

        temporary_text = f"Phase 38 authenticated preview temporary task {marker}"
        created = expect_status(
            alice,
            "POST",
            "/api/memories",
            201,
            {
                "category": "temporary",
                "content": temporary_text,
                "memory_type": "task",
                "duration_days": 1,
            },
        )
        assert created and created.get("category") == "temporary"
        alice_temporary_id = str(created["id"])
        print("PASS: Alice created permanent and temporary memories in her tenant DB")

        status_code, listing = alice.call("/api/memories?category=all&limit=100")
        assert status_code == 200 and listing is not None
        ids = {str(item.get("id")) for item in listing.get("memories", [])}
        assert alice_permanent_id in ids and alice_temporary_id in ids
        print("PASS: Alice can read back both created memory records")

        updated = expect_status(
            alice,
            "PATCH",
            f"/api/memories/{alice_permanent_id}?category=permanent",
            200,
            {"content": f"Updated Phase 38 preview fact {marker}"},
        )
        assert updated and updated.get("content") == f"Updated Phase 38 preview fact {marker}"

        updated = expect_status(
            alice,
            "PATCH",
            f"/api/memories/{alice_temporary_id}?category=temporary",
            200,
            {"status": "completed"},
        )
        assert updated and updated.get("status") == "completed"
        print("PASS: Alice updated permanent content and temporary task status")

        bob.login("bob")
        status_code, bob_list = bob.call("/api/memories?category=all&limit=100")
        assert status_code == 200 and bob_list is not None, "Bob memory list failed"
        bob_ids = {str(item.get("id")) for item in bob_list.get("memories", [])}
        assert alice_permanent_id not in bob_ids and alice_temporary_id not in bob_ids

        for memory_id, category, payload in (
            (alice_permanent_id, "permanent", {"content": f"Cross-tenant attempt {marker}"}),
            (alice_temporary_id, "temporary", {"status": "completed"}),
        ):
            status_code, _ = bob.call(
                f"/api/memories/{memory_id}?category={category}",
                method="PATCH",
                payload=payload,
            )
            assert status_code == 404, (
                f"Bob update against Alice {category} record should be hidden (404), got {status_code}"
            )
            status_code, _ = bob.call(
                f"/api/memories/{memory_id}?category={category}",
                method="DELETE",
            )
            assert status_code == 404, (
                f"Bob delete against Alice {category} record should be hidden (404), got {status_code}"
            )
        print("PASS: Bob cannot list, update, or delete Alice's memory records")

        bob_created = expect_status(
            bob,
            "POST",
            "/api/memories",
            201,
            {"category": "temporary", "content": f"Bob isolated smoke record {marker}", "memory_type": "task"},
        )
        assert bob_created and bob_created.get("category") == "temporary"
        bob_temporary_id = str(bob_created["id"])
        print("PASS: Bob can create a record in his independent tenant DB")
    finally:
        if bob_temporary_id:
            try:
                bob.call(f"/api/memories/{bob_temporary_id}?category=temporary", method="DELETE")
            except Exception:
                pass
        if alice_permanent_id:
            try:
                alice.call(f"/api/memories/{alice_permanent_id}?category=permanent", method="DELETE")
            except Exception:
                pass
        if alice_temporary_id:
            try:
                alice.call(f"/api/memories/{alice_temporary_id}?category=temporary", method="DELETE")
            except Exception:
                pass
        try:
            bob.logout("bob")
        except Exception:
            pass
        try:
            alice.logout("alice")
        except Exception:
            pass

    # Final verification uses fresh logins so cleanup is checked from persisted state.
    for name in ("alice", "bob"):
        verifier = PreviewApi()
        try:
            verifier.login(name)
            status_code, listing = verifier.call("/api/memories?category=all&limit=100")
            assert status_code == 200 and listing is not None
            leftovers = [
                item for item in listing.get("memories", [])
                if marker in str(item.get("content", ""))
            ]
            assert not leftovers, f"{name}: smoke-test memory records remain after cleanup"
            print(f"PASS: {name} memory cleanup verified after a fresh login")
        finally:
            try:
                verifier.logout(name)
            except Exception:
                pass

    print("Authenticated Preview CRUD, tenant isolation, logout, and cleanup checks passed.")


if __name__ == "__main__":
    run()
