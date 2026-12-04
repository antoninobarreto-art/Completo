"""
DOJOCHO - Testes automatizados do bloco de prioridade alta (Auditoria 04/12/2026).

Usa banco SQLite temporário isolado via dependency_overrides[get_db] para nunca alterar rioaiki.db.
"""

import datetime
import logging
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.models import (
    Attendance,
    ClassSchedule,
    ClassSession,
    Dojo,
    Event,
    EventPresence,
    User,
)
from app.security.auth import create_access_token, hash_password
from app.security.rate_limiter import password_reset_rate_limiter
from app.services.training_counts import get_user_training_summary
from app.utils import validate_doc_upload


def _build_temp_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    tmp_engine = create_engine(f"sqlite:///{tmp.name}", connect_args={"check_same_thread": False})

    @event.listens_for(tmp_engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=tmp_engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=tmp_engine)

    db = TestingSessionLocal()
    try:
        dojo = Dojo(id=1, name="Dojo Central", address="Rua 1", city="Rio de Janeiro")
        db.add(dojo)
        db.flush()

        admin = User(
            id=1,
            name="Admin Teste",
            email="admin@prio.local",
            role="ADMIN",
            dojo_id=1,
            belt_rank="3º Dan",
            is_active=True,
            password_hash=hash_password("SenhaForte123"),
        )
        sensei = User(
            id=2,
            name="Sensei Teste",
            email="sensei@prio.local",
            role="SENSEI",
            dojo_id=1,
            belt_rank="2º Dan",
            is_active=True,
            password_hash=hash_password("SenhaForte123"),
        )
        student = User(
            id=10,
            name="Aluno Exame",
            email="aluno@prio.local",
            role="STUDENT",
            dojo_id=1,
            supervisor_sensei_id=2,
            belt_rank="5º Kyu (Amarela)",
            total_attendances=40,
            ready_for_exam=True,
            is_active=True,
            password_hash=hash_password("SenhaForte123"),
        )
        db.add_all([admin, sensei, student])
        db.flush()
        dojo.responsible_sensei_id = 2
        db.commit()
    finally:
        db.close()

    return tmp.name, tmp_engine, TestingSessionLocal


def _make_client(SessionMaker, user: User | None = None):
    def _override_get_db():
        db = SessionMaker()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app)
    if user is not None:
        token = create_access_token(
            {
                "sub": str(user.id),
                "email": user.email,
                "name": user.name,
                "role": user.role,
                "dojo_id": user.dojo_id,
            }
        )
        client.cookies.set("access_token", token)
    return client


def test_post_exam_training_count_resets_and_counts_only_after_last_exam_date():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    try:
        today = datetime.date.today()
        old_date = (today - datetime.timedelta(days=10)).isoformat()
        new_date = (today + datetime.timedelta(days=1)).isoformat()

        db = SessionMaker()
        try:
            sched = ClassSchedule(
                id=1,
                dojo_id=1,
                instructor_sensei_id=2,
                weekday="Segunda",
                start_time="19:00",
                end_time="20:30",
                title="Treino Geral",
            )
            db.add(sched)
            db.flush()

            sess_old = ClassSession(
                id=1,
                schedule_id=1,
                dojo_id=1,
                date=old_date,
                instructor_sensei_id=2,
                status="REALIZADO",
            )
            sess_new = ClassSession(
                id=2,
                schedule_id=1,
                dojo_id=1,
                date=new_date,
                instructor_sensei_id=2,
                status="REALIZADO",
            )
            db.add_all([sess_old, sess_new])
            db.flush()

            db.add(Attendance(session_id=1, user_id=10))
            ev_old = Event(
                id=1,
                title="Seminário Antigo",
                description="Desc",
                date_time=f"{old_date} 10:00",
                location="Dojo Central",
                dojo_id=1,
                status="COMPLETED",
            )
            ev_new = Event(
                id=2,
                title="Seminário Novo",
                description="Desc",
                date_time=f"{new_date} 10:00",
                location="Dojo Central",
                dojo_id=1,
                status="UPCOMING",
            )
            db.add_all([ev_old, ev_new])
            db.flush()

            db.add(EventPresence(event_id=1, user_id=10, status="CONFIRMED"))
            db.commit()

            sensei = db.query(User).filter(User.id == 2).first()
            client = _make_client(SessionMaker, sensei)
            resp = client.post("/api/users/10/approve-exam")
            assert resp.status_code == 200

            db.expire_all()
            student = db.query(User).filter(User.id == 10).first()
            assert student.last_exam_date == today.isoformat()
            assert student.ready_for_exam is False

            summary_after_exam = get_user_training_summary(db, student)
            assert summary_after_exam["classes_total"] == 0
            assert summary_after_exam["events_count"] == 0
            assert summary_after_exam["total_trainings"] == 0

            # Adiciona presença e evento posteriores ao exame
            db.add(Attendance(session_id=2, user_id=10))
            db.add(EventPresence(event_id=2, user_id=10, status="CONFIRMED"))
            db.commit()

            summary_with_new = get_user_training_summary(db, student)
            assert summary_with_new["classes_total"] == 1
            assert summary_with_new["events_count"] == 1
            assert summary_with_new["total_trainings"] == 2
        finally:
            db.close()
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_deploy_sh_and_gitignore_hardening():
    deploy_content = (ROOT_DIR / "deploy.sh").read_text(encoding="utf-8")
    assert "scripts/backup_db.py" in deploy_content
    assert "cp rioaiki.db" not in deploy_content
    assert 'TARGET_ENV="${ENVIRONMENT:-production}"' in deploy_content
    assert "export ENVIRONMENT='$TARGET_ENV'" in deploy_content
    assert "curl -fsS" in deploy_content
    assert "curl -fsSI" in deploy_content

    gitignore_content = (ROOT_DIR / ".gitignore").read_text(encoding="utf-8")
    for pattern in ("*.db-wal", "*.db-shm", ".venv/"):
        assert pattern in gitignore_content


def test_validate_doc_upload_ole2_magic_bytes():
    valid_doc = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 32
    invalid_doc = b"MZ\x90\x00" + b"\x00" * 32
    assert validate_doc_upload("plano.doc", valid_doc, 1024 * 1024) == ".doc"
    assert validate_doc_upload("plano.doc", invalid_doc, 1024 * 1024) is None


def test_chart_data_rbac_validation_and_chartjs_colors():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    try:
        db = SessionMaker()
        try:
            student = db.query(User).filter(User.id == 10).first()
            admin = db.query(User).filter(User.id == 1).first()
        finally:
            db.close()

        c_student = _make_client(SessionMaker, student)
        r_forbidden = c_student.get("/api/dashboard/chart-data?start_date=2026-01&end_date=2026-06")
        assert r_forbidden.status_code == 403

        c_admin = _make_client(SessionMaker, admin)
        assert c_admin.get("/api/dashboard/chart-data?start_date=2026-13&end_date=2026-12").status_code == 400
        assert c_admin.get("/api/dashboard/chart-data?start_date=invalido&end_date=2026-12").status_code == 400
        assert c_admin.get("/api/dashboard/chart-data?start_date=2026-06&end_date=2026-01").status_code == 400
        assert c_admin.get("/api/dashboard/chart-data?start_date=2020-01&end_date=2026-12").status_code == 400

        r_ok = c_admin.get("/api/dashboard/chart-data?start_date=2026-01&end_date=2026-06")
        assert r_ok.status_code == 200
        assert len(r_ok.json()["labels"]) == 6

        dashboard_html = (ROOT_DIR / "app" / "templates" / "page1_dashboard.html").read_text(encoding="utf-8")
        assert "'var(--text-main)'" not in dashboard_html
        assert "'var(--text-muted)'" not in dashboard_html
        assert "getComputedStyle(document.documentElement)" in dashboard_html
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_password_reset_hardening_rate_limit_logs_min_length_and_expiry(caplog):
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    password_reset_rate_limiter.reset("testclient")
    password_reset_rate_limiter.reset("127.0.0.1")
    try:
        client = _make_client(SessionMaker)

        # 1. Solicitação de reset não vaza token no log
        with caplog.at_level(logging.INFO):
            r_forgot = client.post("/api/forgot-password", data={"email": "aluno@prio.local"})
        assert r_forgot.status_code == 200

        db = SessionMaker()
        try:
            student = db.query(User).filter(User.id == 10).first()
            token = student.reset_token
            assert token
        finally:
            db.close()

        assert token not in caplog.text
        assert "reset-password?token=" not in caplog.text

        # 2. Rejeita senha < 8 caracteres e aceita >= 8
        r_short = client.post(
            "/api/reset-password",
            data={"token": token, "new_password": "1234567", "confirm_password": "1234567"},
        )
        assert r_short.status_code == 200
        assert "no mínimo 8 caracteres" in r_short.text

        r_valid = client.post(
            "/api/reset-password",
            data={"token": token, "new_password": "NovaSenha8", "confirm_password": "NovaSenha8"},
        )
        assert r_valid.status_code == 200
        assert "alterada com sucesso" in r_valid.text

        # 3. Token expirado é rejeitado sem depender de utcnow()
        db = SessionMaker()
        try:
            student = db.query(User).filter(User.id == 10).first()
            student.reset_token = "expired-tok-123"
            student.reset_token_expires = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)
            db.commit()
        finally:
            db.close()

        r_exp = client.get("/reset-password?token=expired-tok-123")
        assert r_exp.status_code == 200
        assert "inválido ou já expirou" in r_exp.text

        # 4. Rate limit (429) após 5 chamadas em /api/forgot-password e /api/reset-password
        password_reset_rate_limiter.reset("testclient")
        password_reset_rate_limiter.reset("127.0.0.1")
        for _ in range(5):
            assert client.post("/api/forgot-password", data={"email": "naoexiste@prio.local"}).status_code == 200
        assert client.post("/api/forgot-password", data={"email": "naoexiste@prio.local"}).status_code == 429

        password_reset_rate_limiter.reset("testclient")
        password_reset_rate_limiter.reset("127.0.0.1")
        for _ in range(5):
            assert (
                client.post(
                    "/api/reset-password",
                    data={"token": "x", "new_password": "NovaSenha8", "confirm_password": "NovaSenha8"},
                ).status_code
                == 200
            )
        assert (
            client.post(
                "/api/reset-password",
                data={"token": "x", "new_password": "NovaSenha8", "confirm_password": "NovaSenha8"},
            ).status_code
            == 429
        )
    finally:
        password_reset_rate_limiter.reset("testclient")
        password_reset_rate_limiter.reset("127.0.0.1")
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)
