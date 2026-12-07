import datetime
import os
import tempfile
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.models import ClassSchedule, ClassSession, ClassSessionExternalGuest, Dojo, User
from app.security.auth import create_access_token


def _build_temp_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return path, engine, SessionMaker


def _auth_cookies(user: User) -> dict[str, str]:
    token = create_access_token({"sub": str(user.id), "role": user.role, "name": user.name})
    return {"access_token": token}


def test_csp_connect_src_allows_jsdelivr():
    with TestClient(app) as client:
        resp = client.get("/api/version")
        assert resp.status_code == 200
        csp = resp.headers.get("Content-Security-Policy", "")
        assert "connect-src 'self' https://cdn.jsdelivr.net;" in csp


def test_financial_access_restricted_to_responsible_sensei():
    db_file, engine, SessionMaker = _build_temp_db()
    db = SessionMaker()
    try:
        dojo_a = Dojo(name="Dojo Responsavel", address="Rua A")
        dojo_b = Dojo(name="Dojo Outro", address="Rua B")
        db.add_all([dojo_a, dojo_b])
        db.flush()

        sensei_resp = User(
            name="Sensei Responsavel",
            email="sensei.resp@rioaiki.test",
            password_hash="hash",
            role="SENSEI",
            dojo_id=dojo_a.id,
            is_active=True,
        )
        sensei_no_dojo = User(
            name="Sensei Sem Responsabilidade",
            email="sensei.sem@rioaiki.test",
            password_hash="hash",
            role="SENSEI",
            dojo_id=dojo_a.id,
            is_active=True,
        )
        db.add_all([sensei_resp, sensei_no_dojo])
        db.flush()

        dojo_a.responsible_sensei_id = sensei_resp.id
        db.commit()

        def override_get_db():
            s = SessionMaker()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = override_get_db
        with TestClient(app) as client:
            resp_denied = client.get("/financial", cookies=_auth_cookies(sensei_no_dojo))
            assert resp_denied.status_code == 403

            resp_allowed = client.get("/financial", cookies=_auth_cookies(sensei_resp))
            assert resp_allowed.status_code == 200
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()
        if os.path.exists(db_file):
            os.remove(db_file)


def test_schedule_external_guest_and_batch_attendance_with_csrf():
    db_file, engine, SessionMaker = _build_temp_db()
    db = SessionMaker()
    try:
        dojo = Dojo(name="Dojo Tatame", address="Rua T")
        db.add(dojo)
        db.flush()

        sensei = User(
            name="Sensei Tatame",
            email="sensei.tatame@rioaiki.test",
            password_hash="hash",
            role="SENSEI",
            dojo_id=dojo.id,
            is_active=True,
        )
        s1 = User(
            name="Aluno Um",
            email="aluno1@rioaiki.test",
            password_hash="hash",
            role="STUDENT",
            dojo_id=dojo.id,
            is_active=True,
        )
        s2 = User(
            name="Aluno Dois",
            email="aluno2@rioaiki.test",
            password_hash="hash",
            role="STUDENT",
            dojo_id=dojo.id,
            is_active=True,
        )
        db.add_all([sensei, s1, s2])
        db.flush()
        dojo.responsible_sensei_id = sensei.id

        sched = ClassSchedule(
            dojo_id=dojo.id,
            weekday=datetime.date.today().weekday(),
            start_time="19:00",
            end_time="20:30",
            title="Treino Geral",
        )
        db.add(sched)
        db.commit()

        def override_get_db():
            s = SessionMaker()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = override_get_db
        today_iso = datetime.date.today().isoformat()
        with TestClient(app) as client:
            get_resp = client.get("/schedule", cookies=_auth_cookies(sensei))
            assert get_resp.status_code == 200
            csrf_token = client.cookies.get("csrf_token", "")

            post_resp = client.post(
                "/api/sessions/create-with-attendance",
                data={
                    "schedule_id": str(sched.id),
                    "date": today_iso,
                    "status": "REALIZADO",
                    "student_ids": [str(s1.id), str(s2.id)],
                    "single_class_guest_name": "Visitante Externo SP",
                    "external_guests_submitted": "1",
                },
                headers={"X-CSRF-Token": csrf_token} if csrf_token else {},
                cookies=_auth_cookies(sensei),
                follow_redirects=False,
            )
            assert post_resp.status_code == 303

        db.expire_all()
        sess = db.query(ClassSession).filter(ClassSession.schedule_id == sched.id).first()
        assert sess is not None
        assert len(sess.attendances) == 2
        guests = db.query(ClassSessionExternalGuest).filter(ClassSessionExternalGuest.session_id == sess.id).all()
        assert len(guests) == 1
        assert guests[0].name == "Visitante Externo SP"
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()
        if os.path.exists(db_file):
            os.remove(db_file)
