"""Neon Management API v2 client for per-employee project provisioning & readiness polling (Phase 34)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import time
from typing import Any
from urllib.parse import urlsplit
import uuid

import httpx

from backend.tenant_crypto import redact_connection_uris


def validate_neon_api_base_url(base_url: str) -> str:
    """Validate and normalize Neon Management API base URL, enforcing HTTPS transport."""
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("'neon_api_base_url' must be a non-empty HTTPS URL.")
    cleaned = base_url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError(
            "NEON_API_BASE_URL must use HTTPS with a valid host "
            f"(e.g. https://console.neon.tech/api/v2), got {base_url!r}."
        )
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("NEON_API_BASE_URL must not contain embedded credentials.")
    return cleaned


class NeonAPIError(RuntimeError):
    """Raised on Neon Management API failures without leaking API keys or connection credentials."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        project_id: str | None = None,
    ) -> None:
        super().__init__(redact_connection_uris(message))
        self.status_code = status_code
        self.retryable = retryable
        self.project_id = project_id


@dataclass(frozen=True)
class NeonProjectProvisionResult:
    """Provisioned or reconciled dedicated Neon project details for a single employee."""

    project_id: str
    branch_id: str | None
    endpoint_id: str | None
    database_name: str
    role_name: str | None
    connection_uri: str
    already_existed: bool = False


class NeonManagementClient:
    """Minimal server-side Neon Management API v2 client with bounded readiness polling."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://console.neon.tech/api/v2",
        org_id: str | None = None,
        region_id: str | None = None,
        pg_version: int = 17,
        timeout_seconds: float = 20.0,
        readiness_timeout_seconds: float = 30.0,
        readiness_poll_interval_seconds: float = 0.5,
        sleep_fn: Callable[[float], None] = time.sleep,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        cleaned_key = str(api_key or "").strip()
        if not cleaned_key:
            raise ValueError("NEON_API_KEY must be configured for Neon project provisioning.")
        self._api_key = cleaned_key
        self._base_url = validate_neon_api_base_url(base_url)
        self._org_id = str(org_id).strip() if org_id and str(org_id).strip() else None
        self._region_id = str(region_id).strip() if region_id and str(region_id).strip() else None
        self._pg_version = int(pg_version)
        self._timeout = float(timeout_seconds)
        self._readiness_timeout_seconds = max(0.05, float(readiness_timeout_seconds))
        self._readiness_poll_interval_seconds = max(0.01, float(readiness_poll_interval_seconds))
        self._sleep_fn = sleep_fn
        self._transport = transport

    def __repr__(self) -> str:
        return f"NeonManagementClient(base_url={self._base_url!r}, org_id={self._org_id!r}, api_key='***')"

    @staticmethod
    def deterministic_project_name(employee_id: str | uuid.UUID) -> str:
        emp_uuid = uuid.UUID(str(employee_id).strip())
        return f"warpdrive-emp-{emp_uuid.hex[:16]}"

    def _build_http_client(self) -> httpx.Client:
        kwargs: dict[str, Any] = {
            "base_url": self._base_url,
            "timeout": self._timeout,
            "headers": {
                "Authorization": f"Bearer {self._api_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def _request_json(
        self,
        client: httpx.Client,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            response = client.request(method, path, params=params, json=json_body)
        except httpx.TimeoutException as exc:
            raise NeonAPIError(
                f"Neon API timeout on {method} {path}.",
                retryable=True,
                project_id=project_id,
            ) from exc
        except httpx.HTTPError as exc:
            raise NeonAPIError(
                f"Neon API transport error: {type(exc).__name__}",
                retryable=True,
                project_id=project_id,
            ) from exc

        if response.status_code >= 400:
            retryable = response.status_code == 429 or response.status_code >= 500
            raise NeonAPIError(
                f"Neon API HTTP {response.status_code} on {method} {path}.",
                status_code=response.status_code,
                retryable=retryable,
                project_id=project_id,
            )
        try:
            payload = response.json()
        except Exception as exc:
            raise NeonAPIError(
                "Neon API returned non-JSON response.",
                status_code=response.status_code,
                project_id=project_id,
            ) from exc
        if not isinstance(payload, dict):
            raise NeonAPIError(
                "Neon API returned unexpected JSON structure.",
                status_code=response.status_code,
                project_id=project_id,
            )
        return payload

    def _fetch_connection_uri(
        self,
        client: httpx.Client,
        *,
        project_id: str,
        database_name: str,
        role_name: str,
        branch_id: str | None = None,
    ) -> str:
        params: dict[str, Any] = {"database_name": database_name, "role_name": role_name}
        if branch_id:
            params["branch_id"] = branch_id
        payload = self._request_json(
            client,
            "GET",
            f"/projects/{project_id}/connection_uri",
            params=params,
            project_id=project_id,
        )
        uri = str(payload.get("uri") or payload.get("connection_uri") or "").strip()
        if not uri:
            raise NeonAPIError(
                f"Neon project {project_id} did not return a connection URI.",
                retryable=True,
                project_id=project_id,
            )
        return uri

    @staticmethod
    def _branch_is_ready(branches: list[Any], target_branch_id: str | None) -> bool:
        selected: dict[str, Any] | None = None
        for br in branches:
            if not isinstance(br, dict):
                continue
            if target_branch_id and str(br.get("id") or "") == target_branch_id:
                selected = br
                break
            if br.get("default") or br.get("primary") or br.get("name") == "main":
                selected = br
        if selected is None and branches and isinstance(branches[0], dict):
            selected = branches[0]
        if selected is None:
            return False
        cur = str(selected.get("current_state") or "").strip().lower()
        pend = str(selected.get("pending_state") or "").strip().lower()
        if pend:
            return False
        if cur and cur != "ready":
            return False
        return True

    @staticmethod
    def _endpoint_is_ready(endpoints: list[Any], target_endpoint_id: str | None) -> bool:
        selected: dict[str, Any] | None = None
        for ep in endpoints:
            if not isinstance(ep, dict):
                continue
            if target_endpoint_id and str(ep.get("id") or "") == target_endpoint_id:
                selected = ep
                break
            if ep.get("type") == "read_write":
                selected = ep
        if selected is None and endpoints and isinstance(endpoints[0], dict):
            selected = endpoints[0]
        if selected is None:
            return False
        cur = str(selected.get("current_state") or "").strip().lower()
        pend = str(selected.get("pending_state") or "").strip().lower()
        if pend:
            return False
        if cur and cur not in {"active", "idle"}:
            return False
        return True

    def _wait_for_project_ready(
        self,
        client: httpx.Client,
        *,
        project_id: str,
        branch_id: str | None = None,
        endpoint_id: str | None = None,
        initial_operations: list[Any] | None = None,
        initial_branch: dict[str, Any] | None = None,
        initial_endpoints: list[Any] | None = None,
    ) -> tuple[str | None, str | None]:
        """Poll Neon operations, root branch, and read_write endpoint until usable within timeout."""
        deadline = time.monotonic() + self._readiness_timeout_seconds
        pending_op_ids: list[str] = []
        for op in initial_operations or []:
            if isinstance(op, dict):
                op_id = str(op.get("id") or "").strip()
                op_status = str(op.get("status") or "").strip().lower()
                if op_status in {"failed", "cancelled", "error"}:
                    raise NeonAPIError(
                        f"Neon provisioning operation {op_id} failed ({op_status}).",
                        status_code=503,
                        retryable=True,
                        project_id=project_id,
                    )
                if op_id and op_status != "finished":
                    pending_op_ids.append(op_id)

        first_iteration = True
        resolved_branch_id = branch_id
        resolved_endpoint_id = endpoint_id

        while True:
            ops_done = True
            still_pending: list[str] = []
            for op_id in pending_op_ids:
                op_payload = self._request_json(
                    client,
                    "GET",
                    f"/projects/{project_id}/operations/{op_id}",
                    project_id=project_id,
                )
                op_obj = op_payload.get("operation") if isinstance(op_payload.get("operation"), dict) else op_payload
                op_status = str(op_obj.get("status") or "").strip().lower()
                if op_status in {"failed", "cancelled", "error"}:
                    raise NeonAPIError(
                        f"Neon operation {op_id} ended in state {op_status}.",
                        status_code=503,
                        retryable=True,
                        project_id=project_id,
                    )
                if op_status != "finished":
                    ops_done = False
                    still_pending.append(op_id)
            pending_op_ids = still_pending

            if first_iteration and not pending_op_ids:
                try:
                    ops_payload = self._request_json(
                        client,
                        "GET",
                        f"/projects/{project_id}/operations",
                        params={"limit": 10},
                        project_id=project_id,
                    )
                    for op in ops_payload.get("operations") or []:
                        if not isinstance(op, dict):
                            continue
                        st = str(op.get("status") or "").strip().lower()
                        op_id = str(op.get("id") or "").strip()
                        if st in {"failed", "cancelled", "error"}:
                            raise NeonAPIError(
                                f"Neon operation {op_id} failed ({st}).",
                                status_code=503,
                                retryable=True,
                                project_id=project_id,
                            )
                        if st in {"scheduling", "running"} and op_id:
                            ops_done = False
                            pending_op_ids.append(op_id)
                except NeonAPIError as exc:
                    if exc.status_code != 404:
                        raise

            if first_iteration and initial_branch is not None and initial_endpoints is not None:
                branches = [initial_branch]
                endpoints = list(initial_endpoints)
            else:
                branches_payload = self._request_json(
                    client,
                    "GET",
                    f"/projects/{project_id}/branches",
                    project_id=project_id,
                )
                branches = list(branches_payload.get("branches") or [])
                endpoints_payload = self._request_json(
                    client,
                    "GET",
                    f"/projects/{project_id}/endpoints",
                    project_id=project_id,
                )
                endpoints = list(endpoints_payload.get("endpoints") or [])

            first_iteration = False

            for br in branches:
                if isinstance(br, dict) and (br.get("default") or br.get("primary") or br.get("name") == "main"):
                    resolved_branch_id = str(br.get("id") or resolved_branch_id or "").strip() or None
                    break
            if resolved_branch_id is None and branches and isinstance(branches[0], dict):
                resolved_branch_id = str(branches[0].get("id") or "").strip() or None

            for ep in endpoints:
                if isinstance(ep, dict) and (resolved_branch_id is None or ep.get("branch_id") == resolved_branch_id):
                    resolved_endpoint_id = str(ep.get("id") or resolved_endpoint_id or "").strip() or None
                    break
            if resolved_endpoint_id is None and endpoints and isinstance(endpoints[0], dict):
                resolved_endpoint_id = str(endpoints[0].get("id") or "").strip() or None

            branch_ready = self._branch_is_ready(branches, resolved_branch_id)
            endpoint_ready = self._endpoint_is_ready(endpoints, resolved_endpoint_id)

            if ops_done and branch_ready and endpoint_ready:
                return resolved_branch_id, resolved_endpoint_id

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NeonAPIError(
                    f"Neon project {project_id} did not become ready within {self._readiness_timeout_seconds:.1f}s.",
                    status_code=503,
                    retryable=True,
                    project_id=project_id,
                )
            self._sleep_fn(min(self._readiness_poll_interval_seconds, max(0.01, remaining)))

    def _reconcile_existing_project(
        self,
        client: httpx.Client,
        *,
        project_id: str,
    ) -> NeonProjectProvisionResult:
        proj_payload = self._request_json(
            client,
            "GET",
            f"/projects/{project_id}",
            project_id=project_id,
        )
        project = proj_payload.get("project") if isinstance(proj_payload.get("project"), dict) else proj_payload
        resolved_project_id = str(project.get("id") or project_id).strip()

        branch_id, endpoint_id = self._wait_for_project_ready(
            client,
            project_id=resolved_project_id,
        )

        database_name = "neondb"
        role_name = "neondb_owner"
        if branch_id:
            try:
                dbs_payload = self._request_json(
                    client,
                    "GET",
                    f"/projects/{resolved_project_id}/branches/{branch_id}/databases",
                    project_id=resolved_project_id,
                )
                dbs = dbs_payload.get("databases") or []
                if dbs and isinstance(dbs[0], dict):
                    database_name = str(dbs[0].get("name") or database_name).strip()
                    owner = str(dbs[0].get("owner_name") or "").strip()
                    if owner:
                        role_name = owner
            except NeonAPIError as exc:
                if exc.status_code != 404:
                    raise

        uri = self._fetch_connection_uri(
            client,
            project_id=resolved_project_id,
            database_name=database_name,
            role_name=role_name,
            branch_id=branch_id,
        )
        return NeonProjectProvisionResult(
            project_id=resolved_project_id,
            branch_id=branch_id,
            endpoint_id=endpoint_id,
            database_name=database_name,
            role_name=role_name,
            connection_uri=uri,
            already_existed=True,
        )

    def ensure_employee_project(
        self,
        *,
        employee_id: str | uuid.UUID,
        existing_project_id: str | None = None,
    ) -> NeonProjectProvisionResult:
        """Idempotently find/create a dedicated Neon project and wait until branch/endpoint are ready."""
        project_name = self.deterministic_project_name(employee_id)
        with self._build_http_client() as client:
            if existing_project_id and str(existing_project_id).strip():
                try:
                    return self._reconcile_existing_project(
                        client,
                        project_id=str(existing_project_id).strip(),
                    )
                except NeonAPIError as exc:
                    if exc.status_code != 404:
                        raise

            list_params: dict[str, Any] = {"search": project_name, "limit": 20}
            if self._org_id:
                list_params["org_id"] = self._org_id
            listed = self._request_json(client, "GET", "/projects", params=list_params)
            for item in listed.get("projects") or []:
                if isinstance(item, dict) and str(item.get("name") or "").strip() == project_name:
                    found_id = str(item.get("id") or "").strip()
                    if found_id:
                        return self._reconcile_existing_project(client, project_id=found_id)

            project_spec: dict[str, Any] = {
                "name": project_name,
                "pg_version": self._pg_version,
            }
            if self._org_id:
                project_spec["org_id"] = self._org_id
            if self._region_id:
                project_spec["region_id"] = self._region_id

            created = self._request_json(client, "POST", "/projects", json_body={"project": project_spec})
            proj = created.get("project") if isinstance(created.get("project"), dict) else {}
            project_id = str(proj.get("id") or "").strip()
            if not project_id:
                raise NeonAPIError("Neon project creation response missing project.id.", retryable=True)

            branch_obj = created.get("branch") if isinstance(created.get("branch"), dict) else {}
            initial_branch_id = str(branch_obj.get("id") or "").strip() or None

            endpoints = list(created.get("endpoints") or [])
            initial_endpoint_id = (
                str(endpoints[0].get("id") or "").strip() or None
                if endpoints and isinstance(endpoints[0], dict)
                else None
            )

            databases = created.get("databases") or []
            single_db = created.get("database") if isinstance(created.get("database"), dict) else {}
            database_name = (
                str(databases[0].get("name") or "").strip()
                if databases and isinstance(databases[0], dict)
                else str(single_db.get("name") or "").strip()
            ) or "neondb"

            roles = created.get("roles") or []
            single_role = created.get("role") if isinstance(created.get("role"), dict) else {}
            role_name = (
                str(roles[0].get("name") or "").strip()
                if roles and isinstance(roles[0], dict)
                else str(single_role.get("name") or "").strip()
            ) or "neondb_owner"

            branch_id, endpoint_id = self._wait_for_project_ready(
                client,
                project_id=project_id,
                branch_id=initial_branch_id,
                endpoint_id=initial_endpoint_id,
                initial_operations=list(created.get("operations") or []),
                initial_branch=branch_obj or None,
                initial_endpoints=endpoints or None,
            )

            connection_uris = created.get("connection_uris") or []
            uri = ""
            if connection_uris and isinstance(connection_uris[0], dict):
                uri = str(connection_uris[0].get("connection_uri") or "").strip()
            if not uri:
                uri = self._fetch_connection_uri(
                    client,
                    project_id=project_id,
                    database_name=database_name,
                    role_name=role_name,
                    branch_id=branch_id,
                )

            return NeonProjectProvisionResult(
                project_id=project_id,
                branch_id=branch_id,
                endpoint_id=endpoint_id,
                database_name=database_name,
                role_name=role_name,
                connection_uri=uri,
                already_existed=False,
            )

    def delete_project(self, project_id: str) -> bool:
        """Permanently delete a dedicated employee Neon project idempotently (treats 404 as already removed)."""
        cleaned = str(project_id or "").strip()
        if not cleaned:
            raise ValueError("Neon project_id cannot be empty.")
        with self._build_http_client() as client:
            try:
                response = client.request("DELETE", f"/projects/{cleaned}")
            except httpx.TimeoutException as exc:
                raise NeonAPIError(
                    f"Neon API timeout on DELETE /projects/{cleaned}.",
                    retryable=True,
                    project_id=cleaned,
                ) from exc
            except httpx.HTTPError as exc:
                raise NeonAPIError(
                    f"Neon API transport error: {type(exc).__name__}",
                    retryable=True,
                    project_id=cleaned,
                ) from exc

            if response.status_code == 404:
                return False
            if response.status_code >= 400:
                retryable = response.status_code == 429 or response.status_code >= 500
                raise NeonAPIError(
                    f"Neon API HTTP {response.status_code} on DELETE /projects/{cleaned}.",
                    status_code=response.status_code,
                    retryable=retryable,
                    project_id=cleaned,
                )
            return True
