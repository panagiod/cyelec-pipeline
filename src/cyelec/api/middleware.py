"""Security, authentication, RBAC, rate-limiting, quota & observability HTTP middleware."""

from __future__ import annotations

import hmac
import json
import logging
import os
import time
import uuid
from collections import deque

import anyio
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cyelec.api.context import AppContext
from cyelec.api.workers import SAFE_ID_RE, env_flag, security_headers
from cyelec.saas.auth import AuthPrincipal, Role, verify_access_token

_logger = logging.getLogger("cyelec.api")
_audit_logger = logging.getLogger("cyelec.audit")
_MAX_RATE_BUCKETS = 4096

_PUBLIC_V1_PATHS = frozenset(
    {
        "/v1/auth/register",
        "/v1/auth/login",
        "/v1/auth/google",
        "/v1/auth/forgot-password",
        "/v1/auth/reset-password",
        "/v1/billing/plans",
        "/v1/billing/webhook",
    }
)

_AUTH_BRUTE_FORCE_PATHS = frozenset(
    {
        "/v1/auth/login",
        "/v1/auth/forgot-password",
        "/v1/auth/reset-password",
        "/v1/auth/register",
    }
)


def _is_privileged_tenant_mutation(method: str, path: str) -> bool:
    """Return True for owner-only tenant key, erasure, team, and billing mutations."""
    return (
        (method == "POST" and path == "/v1/tenants/me/api-key")
        or (method == "DELETE" and path == "/v1/tenants/me")
        or (method == "PUT" and path == "/v1/tenants/me")
        or (path.startswith("/v1/team/members") and method in ("POST", "PATCH", "DELETE"))
        or (method == "POST" and path in ("/v1/billing/checkout", "/v1/billing/portal"))
    )


def _is_owner_only_read(method: str, path: str) -> bool:
    """Return True for owner-only sensitive tenant reads (GDPR Art. 20 dump, team, billing)."""
    return method == "GET" and path in (
        "/v1/tenants/me/export",
        "/v1/team/members",
        "/v1/billing/subscription",
    )


def _is_agent_ai_route(method: str, path: str) -> bool:
    """Return True only for paid VLM reconstruction endpoints (excludes zero-cost /patch)."""
    return method == "POST" and path in (
        "/v1/ingest/agent/reconstruct",
        "/v1/ingest/agent/reconstruct/stream",
    )


def _is_rate_limited_route(method: str, path: str) -> bool:
    if method == "POST":
        return (
            path.startswith(
                (
                    "/v1/solve/",
                    "/v1/admin/",
                    "/v1/auth/",
                    "/v1/ingest/agent/",
                    "/v1/pdf/",
                    "/v1/billing/",
                )
            )
            or path in ("/v1/dxf/layers", "/v1/tenants/me/api-key", "/v1/uploads/init")
            or "/revisions" in path
        )
    if method == "PUT" and path.startswith("/v1/uploads/") and path.endswith("/chunk"):
        return True
    return bool(method == "GET" and path.startswith("/v1/preview/") and "/sheets/" in path)


def _is_audit_route(method: str, path: str) -> bool:
    """Return True for security, GDPR, RBAC, and billing actions requiring audit logging."""
    return (
        path.startswith(("/v1/auth/", "/v1/admin/", "/v1/team/members"))
        or path in ("/v1/tenants/me", "/v1/tenants/me/api-key", "/v1/tenants/me/export")
        or (method == "POST" and path in ("/v1/billing/checkout", "/v1/billing/portal"))
        or (method == "POST" and path == "/v1/billing/webhook")
    )


def _trusted_client_ip(request: Request) -> str:
    xff_parts = [
        part.strip()
        for part in request.headers.get("X-Forwarded-For", "").split(",")
        if part.strip()
    ]
    # Cloud Run / Google Front End appends the real client IP on the right
    return xff_parts[-1] if xff_parts else (request.client.host if request.client else "unknown")


def _emit_structured_http_log(
    *,
    method: str,
    path: str,
    status: int,
    latency_ms: float,
    req_id: str,
    tenant_id: str | None,
    auth_method: str | None,
    client_ip: str,
) -> None:
    """Emit Cloud Logging compatible JSON access and security/GDPR audit records."""
    if path == "/health" and status < 400:
        return
    severity = "ERROR" if status >= 500 else ("WARNING" if status >= 400 else "INFO")
    record = {
        "severity": severity,
        "event": "http_request",
        "req_id": req_id,
        "tenant_id": tenant_id or "anonymous",
        "method": method,
        "path": path,
        "status": status,
        "latency_ms": round(latency_ms, 1),
    }
    level = logging.ERROR if status >= 500 else (logging.WARNING if status >= 400 else logging.INFO)
    _logger.log(level, json.dumps(record, separators=(",", ":")))

    if _is_audit_route(method, path) or status in (401, 403, 429):
        audit_record = {
            **record,
            "event": "security_audit",
            "auth_method": auth_method or "none",
            "client_ip": client_ip,
        }
        _audit_logger.log(level, json.dumps(audit_record, separators=(",", ":")))


def _error_response(
    status_code: int,
    detail: str,
    req_id: str,
    *,
    is_https: bool,
    extra: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail},
        headers=security_headers(req_id, is_https=is_https, extra=extra),
    )


async def _resolve_principal(
    ctx: AppContext, request: Request
) -> tuple[AuthPrincipal | None, str | None, str]:
    """Authenticate caller via Bearer JWT or per-tenant X-API-Key."""
    principal: AuthPrincipal | None = None
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        jwt_principal = verify_access_token(auth_header[7:].strip())
        if jwt_principal is not None and jwt_principal.user_id:
            live_user = await anyio.to_thread.run_sync(
                ctx.store.get_user,
                jwt_principal.tenant_id,
                jwt_principal.user_id,
            )
            if live_user is not None:
                pw_revoked = (
                    live_user.password_updated_at_ms is not None
                    and jwt_principal.jwt_iat_ms is not None
                    and jwt_principal.jwt_iat_ms < live_user.password_updated_at_ms
                )
                if not pw_revoked:
                    principal = jwt_principal.model_copy(
                        update={"role": live_user.role, "email": live_user.email}
                    )
                    request.state.auth_tenant_id = principal.tenant_id
                    request.state.principal = principal

    supplied = request.headers.get("X-API-Key", "").strip()
    auth_tenant: str | None = principal.tenant_id if principal is not None else None
    if principal is None and supplied:
        resolved_tid = await ctx.resolve_api_key_nonblocking(supplied)
        if resolved_tid is not None:
            auth_tenant = resolved_tid
            principal = AuthPrincipal(
                tenant_id=resolved_tid,
                role=Role.OWNER,
                auth_method="api_key",
            )
            request.state.auth_tenant_id = resolved_tid
            request.state.principal = principal
    return principal, auth_tenant, supplied


def _check_access_control(
    request: Request,
    path: str,
    principal: AuthPrincipal | None,
    supplied_api_key: str,
    req_id: str,
    *,
    is_https: bool,
) -> JSONResponse | None:
    """Enforce admin keys, API/JWT auth, RBAC roles, and staging demo mutation lock."""
    admin_key = os.environ.get("CYELEC_ADMIN_KEY", "").strip()
    supplied_admin = request.headers.get("X-Admin-Key", "").strip()
    admin_ok = bool(admin_key) and hmac.compare_digest(supplied_admin, admin_key)

    if path.startswith("/v1/admin/"):
        if not admin_key:
            return _error_response(
                503,
                "Admin provisioning disabled (CYELEC_ADMIN_KEY not set).",
                req_id,
                is_https=is_https,
            )
        if not admin_ok:
            return _error_response(
                401, "Invalid or missing X-Admin-Key.", req_id, is_https=is_https
            )
        return None

    if not path.startswith("/v1/") or path in _PUBLIC_V1_PATHS:
        return None

    expected_key = os.environ.get("CYELEC_API_KEY", "").strip()
    auth_required = env_flag("CYELEC_AUTH_REQUIRED")
    global_ok = bool(expected_key) and hmac.compare_digest(supplied_api_key, expected_key)
    if global_ok and principal is None:
        hdr_tid = request.headers.get("X-Tenant-ID", "anonymous").strip() or "anonymous"
        principal = AuthPrincipal(tenant_id=hdr_tid, role=Role.OWNER, auth_method="global_key")
        request.state.principal = principal

    if (expected_key or auth_required) and not (global_ok or principal is not None):
        return _error_response(
            401, "Invalid or missing X-API-Key or Bearer token.", req_id, is_https=is_https
        )

    if (
        _is_agent_ai_route(request.method, path)
        and env_flag("CYELEC_AGENT_REQUIRE_AUTH")
        and not (global_ok or principal is not None or admin_ok)
    ):
        return _error_response(
            401,
            "AI Plan Reconstruction requires an authenticated X-API-Key or Bearer token.",
            req_id,
            is_https=is_https,
        )

    if principal is not None and principal.auth_method == "jwt":
        if (
            principal.role == Role.VIEWER
            and path != "/v1/auth/change-password"
            and request.method in ("POST", "PUT", "PATCH", "DELETE")
        ):
            return _error_response(
                403,
                "Insufficient role: 'viewer' accounts are read-only.",
                req_id,
                is_https=is_https,
            )
        if principal.role != Role.OWNER and (
            _is_privileged_tenant_mutation(request.method, path)
            or _is_owner_only_read(request.method, path)
        ):
            return _error_response(
                403,
                "Insufficient role: 'owner' privileges required.",
                req_id,
                is_https=is_https,
            )

    demo_lock = env_flag("CYELEC_DEMO_LOCK_TENANT_MUTATIONS")
    if (
        demo_lock
        and not auth_required
        and _is_privileged_tenant_mutation(request.method, path)
        and not (principal is not None or global_ok or admin_ok)
    ):
        return _error_response(
            403,
            (
                "Tenant key issuance, team/billing mutations, and erasure require an "
                "authenticated X-API-Key, Bearer JWT, or X-Admin-Key in demo mode."
            ),
            req_id,
            is_https=is_https,
        )
    return None


def _trusted_client_bucket_key(request: Request, auth_tenant: str | None) -> str:
    return auth_tenant or _trusted_client_ip(request)


def _check_sliding_bucket(
    buckets: dict[str, deque[float]],
    bucket_key: str,
    limit: int,
    window_s: float,
) -> int | None:
    """Record a hit if under ``limit`` in ``window_s``; return Retry-After seconds if exceeded."""
    now_mono = time.monotonic()
    if len(buckets) >= _MAX_RATE_BUCKETS and bucket_key not in buckets:
        stale = [k for k, dq in buckets.items() if not dq or (now_mono - dq[-1]) > window_s]
        for k in stale:
            del buckets[k]
        if len(buckets) >= _MAX_RATE_BUCKETS:
            oldest_key = min(buckets, key=lambda k: buckets[k][-1])
            del buckets[oldest_key]
    q = buckets[bucket_key]
    while q and (now_mono - q[0]) > window_s:
        q.popleft()
    if len(q) >= limit:
        return max(1, int(window_s - (now_mono - q[0])))
    q.append(now_mono)
    return None


def _check_auth_brute_force_limit(
    ctx: AppContext,
    request: Request,
    path: str,
    req_id: str,
    *,
    is_https: bool,
) -> JSONResponse | None:
    """Enforce tight per-IP sliding cap on login/reset endpoints (default 20/min when RL active)."""
    if request.method != "POST" or path not in _AUTH_BRUTE_FORCE_PATHS:
        return None
    auth_raw = os.environ.get("CYELEC_AUTH_RATE_LIMIT_RPM", "").strip()
    if auth_raw.isdigit():
        auth_limit = int(auth_raw)
    else:
        rpm_raw = os.environ.get("CYELEC_RATE_LIMIT_RPM", "0").strip()
        rpm_limit = int(rpm_raw) if rpm_raw.isdigit() else 0
        auth_limit = min(20, rpm_limit) if rpm_limit > 0 else 0
    if auth_limit <= 0:
        return None

    client_ip = _trusted_client_ip(request)
    retry_after = _check_sliding_bucket(ctx.auth_rate_buckets, client_ip, auth_limit, 60.0)
    if retry_after is not None:
        return _error_response(
            429,
            f"Too many authentication attempts ({auth_limit}/min). Retry shortly.",
            req_id,
            is_https=is_https,
            extra={"Retry-After": str(retry_after)},
        )
    return None


def _check_rate_limit(
    ctx: AppContext,
    request: Request,
    path: str,
    auth_tenant: str | None,
    req_id: str,
    *,
    is_https: bool,
) -> JSONResponse | None:
    """Apply bounded sliding-window per-minute rate limiting on compute & auth routes."""
    rpm_raw = os.environ.get("CYELEC_RATE_LIMIT_RPM", "0").strip()
    rpm_limit = int(rpm_raw) if rpm_raw.isdigit() else 0
    if rpm_limit <= 0 or not _is_rate_limited_route(request.method, path):
        return None

    bucket_key = _trusted_client_bucket_key(request, auth_tenant)
    retry_after = _check_sliding_bucket(ctx.rate_buckets, bucket_key, rpm_limit, 60.0)
    if retry_after is not None:
        return _error_response(
            429,
            f"Rate limit exceeded ({rpm_limit} requests/min). Retry shortly.",
            req_id,
            is_https=is_https,
            extra={"Retry-After": "60"},
        )
    return None


def _check_agent_hourly_rate_limit(
    ctx: AppContext,
    request: Request,
    path: str,
    auth_tenant: str | None,
    req_id: str,
    *,
    is_https: bool,
) -> JSONResponse | None:
    """Enforce tight per-caller hourly cap (CYELEC_AGENT_MAX_RPH) on paid AI routes."""
    rph_raw = os.environ.get("CYELEC_AGENT_MAX_RPH", "0").strip()
    rph_limit = int(rph_raw) if rph_raw.isdigit() else 0
    if rph_limit <= 0 or not _is_agent_ai_route(request.method, path):
        return None

    bucket_key = _trusted_client_bucket_key(request, auth_tenant)
    retry_after = _check_sliding_bucket(ctx.agent_rate_buckets, bucket_key, rph_limit, 3600.0)
    if retry_after is not None:
        return _error_response(
            429,
            f"AI reconstruction hourly limit exceeded ({rph_limit} runs/hour). Retry later.",
            req_id,
            is_https=is_https,
            extra={"Retry-After": str(retry_after)},
        )
    return None


_BLOCKED_SUBSCRIPTION_STATUSES = frozenset({"past_due", "unpaid", "canceled", "incomplete_expired"})


async def _check_solve_quota(
    ctx: AppContext,
    request: Request,
    path: str,
    auth_tenant: str | None,
    req_id: str,
    *,
    is_https: bool,
) -> tuple[bool, str | None, dict[str, str], JSONResponse | None]:
    """Check per-tenant subscription status & monthly solve quota before dispatch."""
    is_solve_route = (
        request.method == "POST" and (path.startswith("/v1/solve/") or "/revisions" in path)
    ) or _is_agent_ai_route(request.method, path)
    if not is_solve_route:
        return False, None, {}, None

    raw_hdr_tid = request.headers.get("X-Tenant-ID", "anonymous").strip() or "anonymous"
    cand_tid = auth_tenant or raw_hdr_tid
    if not (SAFE_ID_RE.match(cand_tid) and ".." not in cand_tid):
        return True, None, {}, None

    enforce = env_flag("CYELEC_ENFORCE_QUOTAS", default=True)
    tenant = await anyio.to_thread.run_sync(ctx.store.get_or_create_tenant, cand_tid)
    sub_status = (tenant.subscription_status or "active").strip().lower()
    if enforce and tenant.plan != "free" and sub_status in _BLOCKED_SUBSCRIPTION_STATUSES:
        err = _error_response(
            402,
            (
                f"Subscription status is '{sub_status}' on plan '{tenant.plan}'. "
                "Update your billing payment method or plan to continue solving."
            ),
            req_id,
            is_https=is_https,
            extra={"X-Plan-Tier": tenant.plan, "X-Subscription-Status": sub_status},
        )
        return True, cand_tid, {}, err

    q_status = await anyio.to_thread.run_sync(ctx.store.get_quota_status, cand_tid)
    quota_hdrs = {
        "X-Plan-Tier": q_status.plan_id,
        "X-Quota-Limit": str(q_status.solves_limit),
        "X-Quota-Used": str(q_status.solves_used),
        "X-Quota-Remaining": str(q_status.solves_remaining),
    }
    if enforce and q_status.exceeded:
        err = _error_response(
            429,
            (
                f"Monthly solve quota exceeded ({q_status.solves_used}/"
                f"{q_status.solves_limit} on plan '{q_status.plan_id}' for "
                f"{q_status.month_key}). Upgrade plan or contact support."
            ),
            req_id,
            is_https=is_https,
            extra=quota_hdrs,
        )
        return True, cand_tid, quota_hdrs, err
    return True, cand_tid, quota_hdrs, None


class SecurityObservabilityMiddleware:
    """Pure ASGI security/RBAC/rate-limit/quota/timing middleware (P2-R9).

    Unlike ``BaseHTTPMiddleware`` it never buffers or re-wraps the response body: headers are
    injected into the ``http.response.start`` message, so streaming/``FileResponse`` bodies
    pass straight through while 200/304/4xx/429/500 responses all keep the security headers.
    """

    def __init__(self, app: ASGIApp, ctx: AppContext) -> None:
        self.app = app
        self.ctx = ctx

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        ctx = self.ctx
        request = Request(scope, receive)
        raw_req_id = request.headers.get("X-Request-ID", "").strip()
        req_id = (
            raw_req_id
            if (SAFE_ID_RE.fullmatch(raw_req_id) and len(raw_req_id) <= 64)
            else str(uuid.uuid4())
        )
        t0 = time.perf_counter()
        raw_proto = (
            request.headers.get("x-forwarded-proto", request.url.scheme)
            .split(",")[0]
            .strip()
            .lower()
        )
        is_https = raw_proto == "https"
        path = request.url.path
        client_ip = _trusted_client_ip(request)

        principal, auth_tenant, supplied_key = await _resolve_principal(ctx, request)
        auth_method = principal.auth_method if principal is not None else None
        early = (
            _check_access_control(request, path, principal, supplied_key, req_id, is_https=is_https)
            or _check_auth_brute_force_limit(ctx, request, path, req_id, is_https=is_https)
            or _check_rate_limit(ctx, request, path, auth_tenant, req_id, is_https=is_https)
            or _check_agent_hourly_rate_limit(
                ctx, request, path, auth_tenant, req_id, is_https=is_https
            )
        )
        if early is not None:
            _emit_structured_http_log(
                method=request.method,
                path=path,
                status=early.status_code,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                req_id=req_id,
                tenant_id=auth_tenant,
                auth_method=auth_method,
                client_ip=client_ip,
            )
            await early(scope, receive, send)
            return

        is_solve_route, quota_tid, quota_hdrs, quota_err = await _check_solve_quota(
            ctx, request, path, auth_tenant, req_id, is_https=is_https
        )
        if quota_err is not None:
            _emit_structured_http_log(
                method=request.method,
                path=path,
                status=quota_err.status_code,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                req_id=req_id,
                tenant_id=quota_tid or auth_tenant,
                auth_method=auth_method,
                client_ip=client_ip,
            )
            await quota_err(scope, receive, send)
            return

        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                status = int(message["status"])
                if is_solve_route and quota_tid is not None and 200 <= status < 300:
                    new_used = await anyio.to_thread.run_sync(
                        ctx.store.increment_monthly_solve_count, quota_tid
                    )
                    limit_val = int(quota_hdrs.get("X-Quota-Limit", "500"))
                    quota_hdrs["X-Quota-Used"] = str(new_used)
                    quota_hdrs["X-Quota-Remaining"] = str(max(0, limit_val - new_used))
                headers = MutableHeaders(scope=message)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                sec_hdrs = security_headers(
                    req_id,
                    is_html="text/html" in headers.get("content-type", "").lower(),
                    is_https=is_https,
                    extra={"X-Process-Time-Ms": f"{elapsed_ms:.1f}", **quota_hdrs},
                )
                for hk, hv in sec_hdrs.items():
                    headers[hk] = hv
                _emit_structured_http_log(
                    method=request.method,
                    path=path,
                    status=status,
                    latency_ms=elapsed_ms,
                    req_id=req_id,
                    tenant_id=auth_tenant or quota_tid,
                    auth_method=auth_method,
                    client_ip=client_ip,
                )
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception as exc:
            if started:
                raise
            _emit_structured_http_log(
                method=request.method,
                path=path,
                status=500,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                req_id=req_id,
                tenant_id=auth_tenant or quota_tid,
                auth_method=auth_method,
                client_ip=client_ip,
            )
            _logger.exception(
                "Unhandled exception on %s %s [req_id=%s]: %s",
                request.method,
                path,
                req_id,
                exc,
            )
            err = _error_response(
                500,
                (
                    f"Server error ({type(exc).__name__}) while processing "
                    f"{path} [ref: {req_id[:8]}]. Please verify the uploaded file format/units "
                    "or try exporting as AutoCAD R2018 ASCII .dxf."
                ),
                req_id,
                is_https=is_https,
            )
            await err(scope, receive, send)


def register_security_middleware(api: FastAPI, ctx: AppContext) -> None:
    """Attach the pure-ASGI security, RBAC, rate-limit, quota, and timing middleware."""
    api.add_middleware(SecurityObservabilityMiddleware, ctx=ctx)
