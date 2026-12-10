from fastapi import APIRouter
from app.api.v1.endpoints import health, auth, managers, workers, items, distributions, payments, analytics, company, platform_auth, platform_admin, platform_telemetry, platform_incidents

api_router = APIRouter()
api_router.include_router(health.router, tags=["Health & Diagnostics"])
api_router.include_router(auth.router, prefix="/auth", tags=["Authentication & Session"])
api_router.include_router(platform_auth.router, prefix="/platform/auth", tags=["Platform Authentication & Mandatory MFA"])
api_router.include_router(platform_admin.router, prefix="/platform", tags=["Platform Administration & Telemetry"])
api_router.include_router(platform_telemetry.router, prefix="/platform/telemetry", tags=["Platform Developer Dashboard Telemetry"])
api_router.include_router(platform_incidents.router, prefix="/platform", tags=["Platform Alerts, Incidents & Notifications"])
api_router.include_router(company.router, prefix="/company", tags=["Company Settings & Admin Authorization"])
api_router.include_router(managers.router, prefix="/managers", tags=["Manager Access Control & Security"])
api_router.include_router(workers.router, prefix="/workers", tags=["Worker & Artisan Management"])
api_router.include_router(items.router, prefix="/items", tags=["Item Catalogue & Price Management"])
api_router.include_router(distributions.router, prefix="/distributions", tags=["Work Distribution & Material Management"])
api_router.include_router(payments.router, prefix="/payments", tags=["Wages, Advances & Money Ledger"])
api_router.include_router(analytics.router, prefix="/analytics", tags=["Dashboard Analytics & Reports"])
