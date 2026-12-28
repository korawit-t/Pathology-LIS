import os
import asyncio
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from app.routers import (
    users,
    auth,
    user_mfa,
    audit_log,
    organization,
    patients,
    surgical_case,
    surgical_specimen,
    surgical_block,
    gross_images,
    anatomical_pathology_test,
    surgical_specimen_ap_test,
    tissue_processing,
    gross_templates,
    embedding,
    system_setting,
    sectioning,
    surgical_block_stain,
    stain_run,
    he_control_slide,
    surgical_diagnosis,
    surgical_report,
    microscopic_images,
    diagnostic_templates,
    stain_panel,
    slide_dispatch,
    approval,
    specimen_template,
    gyne_cyto_case,
    gyne_diagnosis,
    gyne_cyto_stain,
    gyne_cyto_report,
    nongyne_cyto_case,
    nongyne_cyto_stain,
    external_lab,
    notification_channel,
    notification_rule,
    scheduled_notification_rule,
    block_storage,
    slide_storage,
    cyto_workload,
    nongyne_diagnosis,
    nongyne_cyto_report,
    nongyne_case_image,
    gyne_case_image,
    his,
    outlab_consult,
    outlab_consult_request,
    slide_block_release,
    specimen_disposal_batch,
    nongyne_specimen_disposal_batch,
    internal_consult,
    surgical_block_event,
    ihc,
    molecular_case,
    cyto_histo_correlation,
    cyto_path_correlation,
    surgical_case_correlation,
    tumor_registry,
    diagnosis_search,
    llm_profile,
    report_generation,
    grossing_assist,
    unified_case,
)
from app.middleware.audit_middleware import AuditContextMiddleware
from app.services.audit_service import register_audit_listeners
from app.core.config import IS_PRODUCTION, settings
from app.core.roles import INTERNAL_STAFF_ONLY
from app.dependencies.auth import PAGE_USER_HEADER, SESSION_USER_CHANGED_HEADER
from app.his_export.worker import run_forever as run_his_export_worker
from app.scheduled_notifications.worker import run_forever as run_scheduled_notifications_worker
from app.his_inbox.worker import run_forever as run_his_inbox_worker
import app.his_adapters as his_adapters
import app.his_inbox as his_inbox_config
from app.db.database import SessionLocal
from app.services.his_hospital import warn_if_his_hospital_unknown
from app.services.schema_check import warn_if_migrations_pending

import logging as _logging
_lifespan_logger = _logging.getLogger(__name__)


def _startup_checks() -> None:
    """Log lines only: none of them may be what stops the server starting."""
    for check in (warn_if_migrations_pending, warn_if_his_hospital_unknown):
        db = SessionLocal()
        try:
            check(db)
        except Exception:
            _lifespan_logger.exception("Startup check %s failed", check.__name__)
        finally:
            db.close()


# Runs this app's in-process background poll loops (outbound HIS export
# delivery, scheduled/time-based notification checks and, on a HIS_TYPE=file
# site, the HIS file inbox) as asyncio tasks under FastAPI's single lifespan
# slot. Each worker module keeps its own unchanged run_forever(); this
# function just owns their combined lifecycle (project has no
# Celery/APScheduler/Redis — see app/his_export/README.md).
@asynccontextmanager
async def app_lifespan(app: FastAPI):
    await asyncio.to_thread(_startup_checks)
    tasks = [
        asyncio.create_task(run_his_export_worker()),
        asyncio.create_task(run_scheduled_notifications_worker()),
    ]
    if his_adapters.HIS_TYPE == "file" and his_inbox_config.HIS_FILE_DIR:
        tasks.append(asyncio.create_task(run_his_inbox_worker()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                _lifespan_logger.exception("Background worker raised during shutdown")


# C5: Swagger / ReDoc / the OpenAPI schema are served only when an operator
# opts in with EXPOSE_DOCS=true (SECURITY_AUDIT.md §C5). This used to hang off
# IS_PRODUCTION, which made it unreachable for the deployment that needed it:
# a hospital LAN runs plain HTTP and therefore has to stay
# ENVIRONMENT=development, so it got the full endpoint map published to every
# host on the subnet. The flags are independent now — see app/core/config.py.
app = FastAPI(
    title="Pathology LIS API",
    version=settings.VERSION,
    docs_url="/docs" if settings.EXPOSE_DOCS else None,
    redoc_url="/redoc" if settings.EXPOSE_DOCS else None,
    openapi_url="/openapi.json" if settings.EXPOSE_DOCS else None,
    redirect_slashes=True,
    lifespan=app_lifespan,
)

# Warn rather than refuse, unlike the C4 CORS guard below: a staging box
# serving its own schema is a legitimate setup, whereas a credentialed
# wildcard origin has no correct use. The point is that an operator who
# switched this on once to debug something sees it in the boot log every
# time after, instead of it going quiet and staying on for a year.
if settings.EXPOSE_DOCS:
    _logging.getLogger(__name__).warning(
        "EXPOSE_DOCS=true — the API schema is served without authentication at "
        "%s, %s and %s. Anyone who can reach this server can read the full "
        "endpoint map. Unset EXPOSE_DOCS to close them.",
        app.docs_url,
        app.redoc_url,
        app.openapi_url,
    )

register_audit_listeners()

limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

# --- ส่วนจัดการ CORS แบบอ่านจาก .env ---
# อ่านค่ามาเป็น String
origins_str = os.getenv("ALLOWED_ORIGINS", "")

# แปลง String ให้เป็น List โดยการตัดคำด้วยเครื่องหมายลูกน้ำ ","
origins = [origin.strip() for origin in origins_str.split(",") if origin]

# ถ้า .env ว่าง ให้เพิ่ม local dev server อัตโนมัติ
if not origins:
    origins = ["http://localhost:5173"]

# C4: in production, refuse to start if ALLOWED_ORIGINS contains anything
# that would let cookies (allow_credentials=True) leak to plaintext or
# local-attacker origins. Fail-closed: better to refuse boot than to
# silently serve PHI over HTTP.
if IS_PRODUCTION:
    for origin in origins:
        if "*" in origin:
            raise RuntimeError(
                f"ALLOWED_ORIGINS contains wildcard '{origin}' but ENVIRONMENT=production. "
                "Wildcards are incompatible with allow_credentials=True. "
                "Set an explicit HTTPS allow-list."
            )
        if origin.startswith("http://"):
            raise RuntimeError(
                f"ALLOWED_ORIGINS contains plaintext origin '{origin}' but ENVIRONMENT=production. "
                "All production origins must use https://."
            )
        if "localhost" in origin or "127.0.0.1" in origin:
            raise RuntimeError(
                f"ALLOWED_ORIGINS contains local origin '{origin}' but ENVIRONMENT=production. "
                "Set ENVIRONMENT=development for local work."
            )

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Content-Type",
        "Authorization",
        "Accept",
        "X-Requested-With",
        PAGE_USER_HEADER,
    ],
    expose_headers=["Content-Disposition", SESSION_USER_CHANGED_HEADER],
)

# AuditContextMiddleware is added here so it runs after ProxyHeadersMiddleware
# (middleware stack is LIFO: ProxyHeaders resolves the real IP first, then
# AuditContext reads request.client.host to stamp audit log rows).
app.add_middleware(AuditContextMiddleware)

# TRUSTED_PROXY_IPS: comma-separated list of reverse-proxy IPs/CIDRs that are
# allowed to set X-Forwarded-For.  Defaults to "127.0.0.1" (localhost only).
# Set to the actual proxy IP in production to prevent IP spoofing in audit logs.
_trusted_proxies = os.getenv("TRUSTED_PROXY_IPS", "127.0.0.1").split(",")
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=_trusted_proxies)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    # AntD v5 uses CSS-in-JS and requires 'unsafe-inline' for style-src.
    # script-src is kept to 'self' only (no inline scripts in the SPA bundle).
    _CSP = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        "font-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "object-src 'none'; "
        "base-uri 'self'"
    )

    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["Content-Security-Policy"] = self._CSP
        return response


app.add_middleware(SecurityHeadersMiddleware)

# 1. 🔑 Upload root (UPLOAD_ROOT in .env, default backend/uploads). The default
#    is created when missing; a folder set through UPLOAD_ROOT must already
#    exist and be writable, or startup stops here with the reason — see
#    app/utils/storage_paths.py check_upload_root().
from app.utils.storage_paths import check_upload_root
print(f"[uploads] Storing uploaded files under {check_upload_root()}")

# 2. Bootstrap report templates: copy *.html.example → *.html if not already present.
#    Each lab customizes the .html files locally; .html.example are the git-tracked defaults.
from pathlib import Path as _Path
_TEMPLATES_DIR = _Path(__file__).parent / "app" / "templates" / "reports"
for _example in _TEMPLATES_DIR.glob("*.html.example"):
    _target = _example.with_suffix("")  # strips the trailing .example
    if not _target.exists():
        import shutil as _shutil
        _shutil.copy2(_example, _target)
        print(f"[templates] Initialized {_target.name} from {_example.name}")

# 2. File delivery is now handled by `app.routers.storage`:
#   - /storage/{path}        — requires authentication (PHI images, etc.)
#   - /public-assets/{path}  — open, restricted to <upload root>/system/
# The previous `app.mount("/storage", StaticFiles(...))` served every
# uploaded file unauthenticated and is intentionally not used anymore
# (SECURITY_AUDIT.md M1).
from app.routers import storage as storage_router_module
from app.routers import version as version_router_module
from app.routers import critical_notification_log as critical_notification_log_router
from app.routers import his_export_log as his_export_log_router
from app.routers import legacy_reports as legacy_reports_router
from app.routers import legacy_import as legacy_import_router
from app.routers import wsi_viewer
from app.routers import wsi_settings as wsi_settings_router
from app.routers import wsi_links as wsi_links_router

# Include Routers
#
# Clinician and hospital accounts use only the results portal (Results /
# Hospital Results). Every router that portal never calls is closed to them
# here (see InternalStaffOnly), so an endpoint added to one of these routers
# later is closed to them too. Routers the portal does call (users,
# surgical_case and the report routers, gyne_cyto_case, molecular_case,
# legacy_reports) declare their own gate listing the endpoints left open.
# auth, user_mfa, system_setting, storage and version are left out because
# each has endpoints that work without a login.
# tests/test_external_account_gate.py fails for any route left uncovered.
_INTERNAL_ONLY = [Depends(INTERNAL_STAFF_ONLY)]
app.include_router(auth.router)
app.include_router(user_mfa.router)
app.include_router(users.router)
app.include_router(organization.router, dependencies=_INTERNAL_ONLY)
app.include_router(patients.router, dependencies=_INTERNAL_ONLY)
app.include_router(surgical_case.router)
app.include_router(surgical_specimen.router, dependencies=_INTERNAL_ONLY)
app.include_router(surgical_block.router, dependencies=_INTERNAL_ONLY)
app.include_router(gross_images.router, dependencies=_INTERNAL_ONLY)
app.include_router(anatomical_pathology_test.router, dependencies=_INTERNAL_ONLY)
app.include_router(surgical_specimen_ap_test.router, dependencies=_INTERNAL_ONLY)
app.include_router(surgical_diagnosis.router, dependencies=_INTERNAL_ONLY)
app.include_router(surgical_report.router)
app.include_router(tissue_processing.router, dependencies=_INTERNAL_ONLY)
app.include_router(gross_templates.router, dependencies=_INTERNAL_ONLY)
app.include_router(embedding.router, dependencies=_INTERNAL_ONLY)
app.include_router(system_setting.router)
app.include_router(sectioning.router, dependencies=_INTERNAL_ONLY)
app.include_router(surgical_block_stain.router, dependencies=_INTERNAL_ONLY)
app.include_router(stain_run.router, dependencies=_INTERNAL_ONLY)
app.include_router(he_control_slide.router, dependencies=_INTERNAL_ONLY)
app.include_router(microscopic_images.router, dependencies=_INTERNAL_ONLY)
app.include_router(diagnostic_templates.router, dependencies=_INTERNAL_ONLY)
app.include_router(stain_panel.router, dependencies=_INTERNAL_ONLY)
app.include_router(slide_dispatch.router, dependencies=_INTERNAL_ONLY)
app.include_router(approval.router, dependencies=_INTERNAL_ONLY)
app.include_router(specimen_template.router, dependencies=_INTERNAL_ONLY)
app.include_router(gyne_cyto_case.router)
app.include_router(gyne_diagnosis.router, dependencies=_INTERNAL_ONLY)
app.include_router(gyne_cyto_stain.router, dependencies=_INTERNAL_ONLY)
app.include_router(gyne_cyto_report.router)
app.include_router(nongyne_cyto_case.router, dependencies=_INTERNAL_ONLY)
app.include_router(nongyne_cyto_stain.router, dependencies=_INTERNAL_ONLY)
app.include_router(external_lab.router, dependencies=_INTERNAL_ONLY)
app.include_router(notification_channel.router, dependencies=_INTERNAL_ONLY)
app.include_router(notification_rule.router, dependencies=_INTERNAL_ONLY)
app.include_router(scheduled_notification_rule.router, dependencies=_INTERNAL_ONLY)
app.include_router(block_storage.router, dependencies=_INTERNAL_ONLY)
app.include_router(slide_storage.router, dependencies=_INTERNAL_ONLY)
app.include_router(cyto_workload.router, dependencies=_INTERNAL_ONLY)
app.include_router(nongyne_diagnosis.router, dependencies=_INTERNAL_ONLY)
app.include_router(nongyne_cyto_report.router)
app.include_router(nongyne_case_image.router, dependencies=_INTERNAL_ONLY)
app.include_router(gyne_case_image.router, dependencies=_INTERNAL_ONLY)
app.include_router(his.router, dependencies=_INTERNAL_ONLY)
app.include_router(outlab_consult.router, dependencies=_INTERNAL_ONLY)
app.include_router(outlab_consult_request.router, dependencies=_INTERNAL_ONLY)
app.include_router(internal_consult.router, dependencies=_INTERNAL_ONLY)
app.include_router(slide_block_release.router, dependencies=_INTERNAL_ONLY)
app.include_router(specimen_disposal_batch.router, dependencies=_INTERNAL_ONLY)
app.include_router(nongyne_specimen_disposal_batch.router, dependencies=_INTERNAL_ONLY)
app.include_router(surgical_block_event.router, dependencies=_INTERNAL_ONLY)
app.include_router(ihc.router, dependencies=_INTERNAL_ONLY)
app.include_router(molecular_case.router)
app.include_router(cyto_histo_correlation.router, dependencies=_INTERNAL_ONLY)
app.include_router(cyto_path_correlation.router, dependencies=_INTERNAL_ONLY)
app.include_router(surgical_case_correlation.router, dependencies=_INTERNAL_ONLY)
app.include_router(tumor_registry.router, dependencies=_INTERNAL_ONLY)
app.include_router(diagnosis_search.router, dependencies=_INTERNAL_ONLY)
app.include_router(llm_profile.router, dependencies=_INTERNAL_ONLY)
app.include_router(report_generation.router, dependencies=_INTERNAL_ONLY)
app.include_router(grossing_assist.router, dependencies=_INTERNAL_ONLY)
app.include_router(unified_case.router, dependencies=_INTERNAL_ONLY)
app.include_router(audit_log.router, dependencies=_INTERNAL_ONLY)
app.include_router(storage_router_module.router)
app.include_router(storage_router_module.public_router)
app.include_router(version_router_module.router)
app.include_router(critical_notification_log_router.router, dependencies=_INTERNAL_ONLY)
app.include_router(his_export_log_router.router, dependencies=_INTERNAL_ONLY)
app.include_router(legacy_reports_router.router)
app.include_router(legacy_import_router.router, dependencies=_INTERNAL_ONLY)
app.include_router(wsi_viewer.router, dependencies=_INTERNAL_ONLY)
app.include_router(wsi_settings_router.router, dependencies=_INTERNAL_ONLY)
app.include_router(wsi_links_router.router, dependencies=_INTERNAL_ONLY)


#
@app.get("/")
def home():
    return {"message": "Pathology LIS API is running"}
