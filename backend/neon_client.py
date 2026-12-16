"""Neon Management API v2 client for per-employee project provisioning (Phase 34)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import uuid

import httpx

from backend.tenant_crypto import redact_connection_uris


class NeonAPIError(RuntimeError):
    """Raised on Neon Management API failures without leaking API keys or connection credentials."""

    def __init__(self, message: str, *, status_code: int | None = None, retryable: bool = False) -> None:
        super().__init__(redact_connection_uris(message))
        self.status_code = status_code
        self.retryable = retryable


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
    """Minimal server-side Neon Management API v2 client for dedicated employee projects."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://console.neon.tech/api/v2",
        org_id: str | None = None,
        region_id: str | None = None,
        pg_version: int = 17,
        timeout_seconds: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        cleaned_key = str(api_key or "").strip()
        if not cleaned_key:
            raise ValueError("NEON_API_KEY must be configured for Neon project provisioning.")
        self._api_key = cleaned_key
        self._base_url = str(base_url or "https://console.neon.tech/api/v2").rstrip("/")
        self._org_id = str(org_id).strip() if org_id and str(org_id).strip() else None
        self._region_id = str(region_id).strip() if region_id and str(region_id).strip() else None
        self._pg_version = int(pg_version)
        self._timeout = float(timeout_seconds)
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
    ) -> dict[str, Any]:
        try:
            response = client.request(method, path, params=params, json=json_body)
        except httpx.TimeoutException as exc:
            raise NeonAPIError(f"Neon API timeout on {method} {path}.", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise NeonAPIError(f"Neon API transport error: {type(exc).__name__}", retryable=True) from exc

        if response.status_code >= 400:
            retryable = response.status_code == 429 or response.status_code >= 500
            raise NeonAPIError(
                f"Neon API HTTP {response.status_code} on {method} {path}.",
                status_code=response.status_code,
                retryable=retryable,
            )
        try:
            payload = response.json()
        except Exception as exc:
            raise NeonAPIError("Neon API returned non-JSON response.", status_code=response.status_code) from exc
        if not isinstance(payload, dict):
            raise NeonAPIError("Neon API returned unexpected JSON structure.", status_code=response.status_code)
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
        payload = self._request_json(client, "GET", f"/projects/{project_id}/connection_uri", params=params)
        uri = str(payload.get("uri") or payload.get("connection_uri") or "").strip()
        if not uri:
            raise NeonAPIError(f"Neon project {project_id} did not return a connection URI.", retryable=True)
        return uri

    def _reconcile_existing_project(
        self,
        client: httpx.Client,
        *,
        project_id: str,
    ) -> NeonProjectProvisionResult:
        proj_payload = self._request_json(client, "GET", f"/projects/{project_id}")
        project = proj_payload.get("project") if isinstance(proj_payload.get("project"), dict) else proj_payload
        resolved_project_id = str(project.get("id") or project_id).strip()

        branches_payload = self._request_json(client, "GET", f"/projects/{resolved_project_id}/branches")
        branches = branches_payload.get("branches") or []
        branch_id: str | None = None
        for br in branches:
            if isinstance(br, dict):
                if br.get("default") or br.get("primary") or br.get("name") == "main":
                    branch_id = str(br.get("id") or "").strip() or None
                    break
        if branch_id is None and branches and isinstance(branches[0], dict):
            branch_id = str(branches[0].get("id") or "").strip() or None

        endpoints_payload = self._request_json(client, "GET", f"/projects/{resolved_project_id}/endpoints")
        endpoints = endpoints_payload.get("endpoints") or []
        endpoint_id: str | None = None
        for ep in endpoints:
            if isinstance(ep, dict):
                if branch_id is None or ep.get("branch_id") == branch_id:
                    endpoint_id = str(ep.get("id") or "").strip() or None
                    break
        if endpoint_id is None and endpoints and isinstance(endpoints[0], dict):
            endpoint_id = str(endpoints[0].get("id") or "").strip() or None

        database_name = "neondb"
        role_name = "neondb_owner"
        if branch_id:
            try:
                dbs_payload = self._request_json(
                    client, "GET", f"/projects/{resolved_project_id}/branches/{branch_id}/databases"
                )
                dbs = dbs_payload.get("databases") or []
                if dbs and isinstance(dbs[0], dict):
                    database_name = str(dbs[0].get("name") or database_name).strip()
                    owner = str(dbs[0].get("owner_name") or "").strip()
                    if owner:
                        role_name = owner
            except NeonAPIError as exc:
                if exc.status_code not in {404}:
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
        """Idempotently find or create a dedicated Neon project for a single authenticated employee."""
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
            branch_id = str(branch_obj.get("id") or "").strip() or None

            endpoints = created.get("endpoints") or []
            endpoint_id = (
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
