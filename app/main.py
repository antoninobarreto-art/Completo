import os
import re
import hmac
import secrets
import logging
from urllib.parse import parse_qs, urlsplit
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Depends
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import text
from app.database import engine, Base, get_db
# seed_data é importado sob demanda apenas em desenvolvimento ou execução manual
from app.security.auth import decode_access_token

from app.routes.auth_routes import router as auth_router
from app.routes.dashboard import router as dashboard_router
from app.routes.management import router as management_router
from app.routes.schedule import router as schedule_router
from app.routes.classifieds import router as classifieds_router
from app.routes.events import router as events_router
from app.routes.financial import router as financial_router

from app.version import VERSION, get_version_info, validate_db_schema_version, SYSTEM_NAME

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("dojocho")

def _ensure_class_session_status_column():
    """Garante a coluna status em class_sessions para bancos SQLite legados."""
    with engine.begin() as conn:
        cols = [row[1] for row in conn.execute(text("PRAGMA table_info(class_sessions)")).fetchall()]
        if cols and "status" not in cols:
            conn.execute(text("ALTER TABLE class_sessions ADD COLUMN status TEXT NOT NULL DEFAULT 'REALIZADO'"))


def _ensure_sprint1_schema(target_engine=None):
    """Migração segura e idempotente da Sprint 1 (v2.7.0) sem apagar dados existentes."""
    bind_engine = target_engine or engine
    with bind_engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS dojo_instructors (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    dojo_id INTEGER NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, dojo_id),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY (dojo_id) REFERENCES dojos(id) ON DELETE CASCADE
                )
                """
            )
        )
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_dojo_instructors_user_id ON dojo_instructors (user_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_dojo_instructors_dojo_id ON dojo_instructors (dojo_id)"))

        event_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(events)")).fetchall()]
        if event_cols:
            if "created_by_user_id" not in event_cols:
                conn.execute(
                    text("ALTER TABLE events ADD COLUMN created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL")
                )
            if "dojo_id" not in event_cols:
                conn.execute(
                    text("ALTER TABLE events ADD COLUMN dojo_id INTEGER REFERENCES dojos(id) ON DELETE SET NULL")
                )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_events_created_by_user_id ON events (created_by_user_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_events_dojo_id ON events (dojo_id)"))


def _ensure_sprint2_schema(target_engine=None):
    """Migração segura e idempotente da Sprint 2 (v2.7.0) para aulas isoladas/extraordinárias."""
    bind_engine = target_engine or engine
    with bind_engine.begin() as conn:
        sched_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(class_schedules)")).fetchall()]
        if sched_cols:
            if "is_extraordinary" not in sched_cols:
                conn.execute(text("ALTER TABLE class_schedules ADD COLUMN is_extraordinary BOOLEAN NOT NULL DEFAULT 0"))
            if "specific_date" not in sched_cols:
                conn.execute(text("ALTER TABLE class_schedules ADD COLUMN specific_date TEXT"))
            if "description" not in sched_cols:
                conn.execute(text("ALTER TABLE class_schedules ADD COLUMN description TEXT"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_class_schedules_specific_date ON class_schedules (specific_date)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_class_schedules_is_extraordinary ON class_schedules (is_extraordinary)"))


def _ensure_sprint3_schema(target_engine=None):
    """Migração segura e idempotente da Sprint 3 (v2.7.0) para notificações e controle de leitura."""
    bind_engine = target_engine or engine
    with bind_engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    notification_key TEXT NOT NULL UNIQUE,
                    category TEXT NOT NULL DEFAULT 'EVENT_NEW',
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    link_url TEXT,
                    target_role TEXT,
                    dojo_id INTEGER REFERENCES dojos(id) ON DELETE SET NULL,
                    event_id INTEGER REFERENCES events(id) ON DELETE CASCADE,
                    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    is_active BOOLEAN NOT NULL DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
        )
        notif_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(notifications)")).fetchall()]
        if notif_cols:
            if "category" not in notif_cols:
                conn.execute(text("ALTER TABLE notifications ADD COLUMN category TEXT NOT NULL DEFAULT 'EVENT_NEW'"))
            if "link_url" not in notif_cols:
                conn.execute(text("ALTER TABLE notifications ADD COLUMN link_url TEXT"))
            if "target_role" not in notif_cols:
                conn.execute(text("ALTER TABLE notifications ADD COLUMN target_role TEXT"))
            if "dojo_id" not in notif_cols:
                conn.execute(text("ALTER TABLE notifications ADD COLUMN dojo_id INTEGER REFERENCES dojos(id) ON DELETE SET NULL"))
            if "event_id" not in notif_cols:
                conn.execute(text("ALTER TABLE notifications ADD COLUMN event_id INTEGER REFERENCES events(id) ON DELETE CASCADE"))
            if "created_by_user_id" not in notif_cols:
                conn.execute(text("ALTER TABLE notifications ADD COLUMN created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL"))
            if "is_active" not in notif_cols:
                conn.execute(text("ALTER TABLE notifications ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1"))
            if "created_at" not in notif_cols:
                conn.execute(text("ALTER TABLE notifications ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP"))

        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS notification_reads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    notification_key TEXT NOT NULL,
                    notification_id INTEGER REFERENCES notifications(id) ON DELETE CASCADE,
                    is_read BOOLEAN NOT NULL DEFAULT 1,
                    read_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, notification_key)
                )
                """
            )
        )
        read_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(notification_reads)")).fetchall()]
        if read_cols:
            if "notification_id" not in read_cols:
                conn.execute(text("ALTER TABLE notification_reads ADD COLUMN notification_id INTEGER REFERENCES notifications(id) ON DELETE CASCADE"))
            if "is_read" not in read_cols:
                conn.execute(text("ALTER TABLE notification_reads ADD COLUMN is_read BOOLEAN NOT NULL DEFAULT 1"))
            if "read_at" not in read_cols:
                conn.execute(text("ALTER TABLE notification_reads ADD COLUMN read_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP"))

        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_notification_key ON notifications (notification_key)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_category ON notifications (category)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_event_id ON notifications (event_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_dojo_id ON notifications (dojo_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_is_active ON notifications (is_active)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notifications_created_at ON notifications (created_at)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_reads_user_id ON notification_reads (user_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_reads_notification_key ON notification_reads (notification_key)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_reads_notification_id ON notification_reads (notification_id)"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"Iniciando {SYSTEM_NAME} - Versão: v{VERSION}")
    db_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "rioaiki.db")
    if not os.path.exists(db_file):
        env = os.getenv("ENVIRONMENT", "production").strip().lower()
        allow_auto_seed = os.getenv("ALLOW_AUTO_SEED", "false").strip().lower() in ("1", "true", "yes")
        is_dev_seed_allowed = env in ("development", "dev", "local") or allow_auto_seed
        if is_dev_seed_allowed:
            logger.warning("Database rioaiki.db not found in development mode. Initializing and seeding...")
            from app.seed import init_db, seed_data
            init_db()
            seed_data()
        else:
            logger.warning(
                "Database rioaiki.db not found. Auto-seed com senhas padrão desabilitado fora de "
                "desenvolvimento (ENVIRONMENT=%s). Criando apenas tabelas vazias; execute "
                "'python -m app.seed' manualmente se desejar popular dados iniciais.",
                env,
            )
            Base.metadata.create_all(bind=engine)
    else:
        logger.info("Database rioaiki.db found. Ensuring tables...")
        Base.metadata.create_all(bind=engine)
    _ensure_class_session_status_column()
    _ensure_sprint1_schema(engine)
    _ensure_sprint2_schema(engine)
    _ensure_sprint3_schema(engine)
    yield

app = FastAPI(
    title=SYSTEM_NAME,
    version=VERSION,
    description="Sistema de Gerenciamento de Dojos, Praticantes, Frequência, Graduação e Financeiro do Grupo RioAiki",
    lifespan=lifespan
)

# CORS Middleware configuration (origens explícitas)
ALLOWED_ORIGINS = [
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "https://dojocho.com.br",
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

def _is_production_env() -> bool:
    return os.getenv("ENVIRONMENT", "").strip().lower() == "production"


def _extract_origin(header_value: str | None) -> str | None:
    if not header_value:
        return None
    parts = urlsplit(header_value.strip())
    if parts.scheme and parts.netloc:
        return f"{parts.scheme.lower()}://{parts.netloc.lower()}"
    return None


def _extract_csrf_from_body(content_type: str, body: bytes) -> str | None:
    if not body:
        return None
    ct = content_type.lower()
    if "application/x-www-form-urlencoded" in ct:
        try:
            parsed = parse_qs(body.decode("utf-8", errors="ignore"), keep_blank_values=False)
            vals = parsed.get("csrf_token")
            if vals:
                return vals[0].strip()
        except Exception:
            return None
    elif "multipart/form-data" in ct:
        match = re.search(rb'name="csrf_token"(?:;[^\r\n]*)?\r\n\r\n([^\r\n]+)', body)
        if match:
            return match.group(1).decode("utf-8", errors="ignore").strip()
    return None


# Security Headers Middleware
@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
        "font-src 'self' data: https://cdnjs.cloudflare.com https://fonts.gstatic.com; "
        "img-src 'self' data: blob: https:; "
        "connect-src 'self' https://cdn.jsdelivr.net; "
        "frame-src 'self' https://www.youtube.com https://www.youtube-nocookie.com; "
        "frame-ancestors 'none'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    proto = request.headers.get("x-forwarded-proto", "").strip().lower()
    if _is_production_env() or request.url.scheme == "https" or proto == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# CSRF Middleware (Origin/Referer + Double-Submit Cookie)
@app.middleware("http")
async def csrf_middleware(request: Request, call_next):
    method = request.method.upper()
    if method in ("GET", "HEAD", "OPTIONS"):
        response = await call_next(request)
        content_type = (response.headers.get("content-type") or "").lower()
        if "text/html" in content_type and not request.cookies.get("csrf_token"):
            response.set_cookie(
                key="csrf_token",
                value=secrets.token_urlsafe(32),
                httponly=False,
                secure=_is_production_env(),
                samesite="lax",
                path="/",
            )
        return response

    if method in ("POST", "PUT", "PATCH", "DELETE"):
        auth_hdr = request.headers.get("authorization", "")
        if auth_hdr.startswith("Bearer "):
            return await call_next(request)

        # 1. Validação Origin / Referer (sempre ativa quando o header estiver presente)
        expected_origins = {o.lower() for o in ALLOWED_ORIGINS}
        expected_origins.add(f"{request.url.scheme.lower()}://{request.url.netloc.lower()}")
        host_hdr = request.headers.get("host", "").strip().lower()
        if host_hdr:
            fwd_proto = request.headers.get("x-forwarded-proto", "").strip().lower() or request.url.scheme.lower()
            expected_origins.add(f"{fwd_proto}://{host_hdr}")
            expected_origins.add(f"http://{host_hdr}")
            expected_origins.add(f"https://{host_hdr}")

        origin_hdr = request.headers.get("origin")
        referer_hdr = request.headers.get("referer")
        req_origin = _extract_origin(origin_hdr) or _extract_origin(referer_hdr)
        if req_origin and req_origin not in expected_origins:
            return JSONResponse({"detail": "Origem inválida (proteção CSRF)."}, status_code=403)

        # 2. Validação Double-Submit Cookie (csrf_token)
        csrf_cookie = request.cookies.get("csrf_token")
        provided_token = request.headers.get("x-csrf-token")
        if not provided_token:
            ct = request.headers.get("content-type", "")
            if "application/x-www-form-urlencoded" in ct.lower() or "multipart/form-data" in ct.lower():
                body = await request.body()
                provided_token = _extract_csrf_from_body(ct, body)

        if provided_token:
            if not csrf_cookie or not hmac.compare_digest(provided_token, csrf_cookie):
                return JSONResponse({"detail": "Token CSRF inválido."}, status_code=403)

        csrf_enforced = _is_production_env() or os.getenv("CSRF_ENFORCE", "").strip().lower() in ("1", "true", "yes")
        if csrf_enforced and request.cookies.get("access_token"):
            if not csrf_cookie or not provided_token or not hmac.compare_digest(provided_token, csrf_cookie):
                return JSONResponse({"detail": "Token CSRF ausente ou inválido."}, status_code=403)

    return await call_next(request)

# Mount Static Files
static_dir = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=static_dir), name="static")

# Rotas públicas: apenas estas NÃO exigem autenticação (negar por padrão)
PUBLIC_PATHS = ["/login", "/logout", "/favicon.ico", "/reset-password", "/api/version"]
PUBLIC_PREFIXES = ("/static", "/api/forgot-password", "/api/reset-password", "/api/version")

# Middleware Global de Autenticação
@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path

    # Libera somente rotas explicitamente públicas
    if path in PUBLIC_PATHS or any(path.startswith(p) for p in PUBLIC_PREFIXES):
        return await call_next(request)

    token = request.cookies.get("access_token")
    if not token and request.headers.get("authorization"):
        auth_hdr = request.headers.get("authorization", "")
        if auth_hdr.startswith("Bearer "):
            token = auth_hdr.split(" ")[1]

    user = decode_access_token(token) if token else None

    # Negar por padrão: APIs recebem 401 JSON; páginas HTML redirecionam para /login
    if not user:
        if path.startswith("/api"):
            return JSONResponse({"detail": "Não autenticado."}, status_code=401)
        response = RedirectResponse(url="/login", status_code=303)
        if token:
            response.delete_cookie(
                "access_token",
                path="/",
                httponly=True,
                secure=_is_production_env(),
                samesite="lax",
            )
        return response

    if user.get("role") == "SENSEI":
        from app.database import SessionLocal
        from app.models import Dojo
        db_check = SessionLocal()
        try:
            user["has_responsible_dojos"] = (
                db_check.query(Dojo.id)
                .filter(Dojo.responsible_sensei_id == int(user["sub"]))
                .first()
                is not None
            )
        finally:
            db_check.close()

    request.state.user = user
    response = await call_next(request)
    return response

# Include Routers
app.include_router(auth_router)
app.include_router(dashboard_router)
app.include_router(management_router)
app.include_router(schedule_router)
app.include_router(classifieds_router)
app.include_router(events_router)
app.include_router(financial_router)

@app.get("/api/version", tags=["Sistema"])
async def get_system_version(db: Session = Depends(get_db)):
    """
    Retorna as informações completas da versão atual do DOJOCHO e integridade do banco.
    """
    info = get_version_info()
    info["db_status"] = validate_db_schema_version(db)
    return JSONResponse(content=info, status_code=200)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)


