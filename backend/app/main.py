

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.models.asset import Asset 
from app.models.alert import Alert
from app.database.database import (
    engine,
    ensure_response_action_approval_timestamp,
    ensure_response_action_identity_snapshot,
    ensure_response_action_reconciliation_schema,
)
from app.models.user import User
from app.models.incident import Incident
from app.database.database import Base
from app.routes.auth import router as auth_router
from app.routes.users import router as users_router
from app.routes.admin import router as admin_router
from app.routes.assets import router as assets_router
from app.routes.incidents import router as incidents_router
from app.routes.alerts import router as alerts_router
from app.routes.dashboard import router as dashboard_router
from app.models.audit_log import AuditLog 
from app.routes.audit_log import router as audit_router
from app.routes.threat_intel import router as threat_router
from app.models.threat_lookup import ThreatLookup
from app.models.security_log import SecurityLog
from app.routes.security_logs import router as security_logs_router
from app.models.mitre_mapping import MitreMapping
from app.routes import mitre
from app.models.threat_lookup import ThreatLookup
from app.routes import threats
from app.models.response_playbook import ResponsePlaybook
from app.models.response_action import ResponseAction
from app.models.response_action_execution import ResponseActionExecution
from app.models.response_action_reconciliation import (
    ResponseActionReconciliation,
)
from app.models.provider_identity import ProviderIdentity
from app.routes import playbooks
from app.routes.ioc import router as ioc_router
from app.routes.websocket import router as websocket_router
from app.routes.threat_feed import router as threat_feed_router
from app.routes.analytics import router as analytics_router
from app.routes.response_actions import router as response_actions_router

# Create all database tables
Base.metadata.create_all(bind=engine)
ensure_response_action_approval_timestamp(engine)
ensure_response_action_identity_snapshot(engine)
ensure_response_action_reconciliation_schema(engine)

app = FastAPI(title="CyberShield XDR API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(users_router)
app.include_router(admin_router)
app.include_router(assets_router)
app.include_router(incidents_router) 
app.include_router(alerts_router)
app.include_router(dashboard_router)
app.include_router(audit_router) 
app.include_router(threat_router)
app.include_router(security_logs_router)
app.include_router(mitre.router)
app.include_router(threats.router)
app.include_router(playbooks.router)
app.include_router(ioc_router)
app.include_router(websocket_router)
app.include_router(threat_feed_router)
app.include_router(analytics_router)
app.include_router(response_actions_router)

@app.get("/")
def root():
    return {
        "message": "CyberShield XDR Backend Running"
    }