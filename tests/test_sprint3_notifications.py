"""
DOJOCHO - Testes automatizados da Sprint 3 (v2.7.0):
- Migração idempotente `_ensure_sprint3_schema` preservando dados legados
- Geração imediata de notificação ao criar evento e status de inscrição ("Inscrito" vs "Confirmar presença")
- Alertas de eventos próximos (7 dias) e marcação de leitura individual/em massa (`mark_all=True`) por usuário
- Alertas operacionais de diário PENDENTE (últimos 7 dias) e alunos aptos a exame filtrados por dojo para SENSEI/INSTRUCTOR
- Renderização do sino/dropdown global e card do Dashboard sem vazar dados operacionais para STUDENT

Todos os testes usam banco SQLite temporário isolado (`tmp_path`) com `PRAGMA foreign_keys=ON`.
O arquivo `rioaiki.db` de produção nunca é tocado (validado por guard de módulo).
"""

import datetime
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import _ensure_sprint3_schema, app
from app.models import (
    Attendance,
    ClassSchedule,
    ClassSession,
    Dojo,
    DojoInstructor,
    Event,
    EventPresence,
    Notification,
    User,
    UserNotificationRead,
)
from app.security.auth import create_access_token, hash_password
from app.services.notifications import _today_sao_paulo

PROD_DB = ROOT_DIR / "rioaiki.db"
_PW_HASH = hash_password("secret123")


@pytest.fixture(scope="module", autouse=True)
def _guard_prod_db_untouched():
    before = (PROD_DB.stat().st_size, PROD_DB.stat().st_mtime_ns) if PROD_DB.exists() else None
    yield
    after = (PROD_DB.stat().st_size, PROD_DB.stat().st_mtime_ns) if PROD_DB.exists() else None
    assert before == after, "rioaiki.db de produção foi modificado pela suíte de testes!"


def _make_token(user_id: int, role: str, dojo_id=None, name: str = "Teste") -> str:
    return create_access_token(
        {
            "sub": str(user_id),
            "email": f"u{user_id}@sprint3.local",
            "name": name,
            "role": role,
            "belt_rank": "4º Dan" if role in ("ADMIN", "SENSEI") else "5º Kyu",
            "dojo_id": dojo_id,
        }
    )


class Sprint3Env:
    def __init__(self, SessionMaker, today: datetime.date):
        self.SessionMaker = SessionMaker
        self.today = today

    def client(self, role: str, user_id: int, dojo_id=None, name: str = "Teste") -> TestClient:
        c = TestClient(app, raise_server_exceptions=False)
        c.cookies.set("access_token", _make_token(user_id, role, dojo_id, name=name))
        return c

    def admin(self) -> TestClient:
        return self.client("ADMIN", 1, None, "Admin Geral")

    def sensei_alfa(self) -> TestClient:
        return self.client("SENSEI", 2, 101, "Sensei Alfa")

    def sensei_beta(self) -> TestClient:
        return self.client("SENSEI", 3, 102, "Sensei Beta")

    def instructor_alfa_gama(self) -> TestClient:
        return self.client("INSTRUCTOR", 4, 101, "Instrutor Alfa Gama")

    def student_alfa(self) -> TestClient:
        return self.client("STUDENT", 10, 101, "Aluno Alfa")

    def student_beta(self) -> TestClient:
        return self.client("STUDENT", 11, 102, "Aluno Beta")

    def session(self):
        return self.SessionMaker()


@pytest.fixture()
def env(tmp_path):
    db_file = tmp_path / "sprint3_test.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    today = _today_sao_paulo()
    db = SessionMaker()
    try:
        d1 = Dojo(id=101, name="Dojo Alfa", address="Rua A, 10", city="Rio de Janeiro")
        d2 = Dojo(id=102, name="Dojo Beta", address="Rua B, 20", city="Rio de Janeiro")
        d3 = Dojo(id=103, name="Dojo Gama", address="Rua C, 30", city="Rio de Janeiro")
        db.add_all([d1, d2, d3])
        db.flush()

        users = [
            User(
                id=1, name="Admin Geral", email="admin@s3.local", role="ADMIN",
                belt_rank="5º Dan", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=2, name="Sensei Alfa", email="sensei_a@s3.local", role="SENSEI", is_sensei=True,
                dojo_id=101, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=3, name="Sensei Beta", email="sensei_b@s3.local", role="SENSEI", is_sensei=True,
                dojo_id=102, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=4, name="Instrutor Alfa Gama", email="inst@s3.local", role="INSTRUCTOR",
                dojo_id=101, belt_rank="2º Dan", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=10, name="Aluno Alfa", email="stu_a@s3.local", role="STUDENT",
                dojo_id=101, supervisor_sensei_id=2, belt_rank="5º Kyu (Amarela)",
                total_attendances=10, ready_for_exam=False, is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=11, name="Aluno Beta Apto", email="stu_b@s3.local", role="STUDENT",
                dojo_id=102, supervisor_sensei_id=3, belt_rank="5º Kyu (Amarela)",
                total_attendances=45, ready_for_exam=True, is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=12, name="Aluno Gama Consolidado", email="stu_g@s3.local", role="STUDENT",
                dojo_id=103, supervisor_sensei_id=2, belt_rank="5º Kyu (Amarela)",
                total_attendances=39, ready_for_exam=False, is_active=True, password_hash=_PW_HASH,
            ),
        ]
        db.add_all(users)
        db.flush()

        d1.responsible_sensei_id = 2
        d2.responsible_sensei_id = 3
        d3.responsible_sensei_id = 1

        db.add(DojoInstructor(user_id=4, dojo_id=101))
        db.add(DojoInstructor(user_id=4, dojo_id=103))

        sched_a = ClassSchedule(
            id=201, dojo_id=101, instructor_sensei_id=2,
            weekday="Segunda", start_time="19:30", end_time="21:00", title="Treino Alfa",
        )
        sched_b = ClassSchedule(
            id=202, dojo_id=102, instructor_sensei_id=3,
            weekday="Terça", start_time="19:30", end_time="21:00", title="Treino Beta",
        )
        sched_g = ClassSchedule(
            id=203, dojo_id=103, instructor_sensei_id=4,
            weekday="Quarta", start_time="19:30", end_time="21:00", title="Treino Gama",
        )
        db.add_all([sched_a, sched_b, sched_g])
        db.flush()

        # Evento passado para contar presença consolidada (39 aulas + 1 evento = 40 -> apto!)
        past_ev = Event(
            id=300, title="Seminário Passado", description="Já realizado",
            date_time=(today - datetime.timedelta(days=20)).isoformat() + " 10:00",
            location="Dojo Gama", dojo_id=103, main_sensei_id=1, status="COMPLETED",
        )
        db.add(past_ev)
        db.flush()
        db.add(EventPresence(event_id=300, user_id=12, status="CONFIRMED"))

        db.commit()
    finally:
        db.close()

    def _override_get_db():
        s = SessionMaker()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield Sprint3Env(SessionMaker, today)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_ensure_sprint3_schema_is_idempotent_and_preserves_legacy_data(tmp_path):
    legacy_db = tmp_path / "legacy_s3.db"
    engine = create_engine(f"sqlite:///{legacy_db}", connect_args={"check_same_thread": False})
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)"))
            conn.execute(text("CREATE TABLE dojos (id INTEGER PRIMARY KEY, name TEXT)"))
            conn.execute(text("CREATE TABLE events (id INTEGER PRIMARY KEY, title TEXT)"))
            conn.execute(text("INSERT INTO users (id, name) VALUES (1, 'Sensei Legado')"))
            conn.execute(text("INSERT INTO dojos (id, name) VALUES (10, 'Dojo Legado')"))
            conn.execute(text("INSERT INTO events (id, title) VALUES (20, 'Evento Legado')"))

        # Executa duas vezes para garantir idempotência total
        _ensure_sprint3_schema(engine)
        _ensure_sprint3_schema(engine)

        with engine.connect() as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).fetchall()
            }
            assert "notifications" in tables
            assert "notification_reads" in tables

            notif_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(notifications)")).fetchall()}
            read_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(notification_reads)")).fetchall()}
            assert {"id", "notification_key", "category", "title", "message", "link_url", "event_id", "is_active"}.issubset(notif_cols)
            assert {"id", "user_id", "notification_key", "notification_id", "is_read", "read_at"}.issubset(read_cols)

            assert conn.execute(text("SELECT name FROM users WHERE id = 1")).scalar() == "Sensei Legado"
            assert conn.execute(text("SELECT name FROM dojos WHERE id = 10")).scalar() == "Dojo Legado"
            assert conn.execute(text("SELECT title FROM events WHERE id = 20")).scalar() == "Evento Legado"
    finally:
        engine.dispose()


def test_event_creation_generates_unread_notification_and_rsvp_updates_status(env: Sprint3Env):
    student = env.student_alfa()
    before_resp = student.get("/api/notifications")
    assert before_resp.status_code == 200
    assert before_resp.json()["unread_count"] == 0

    event_date = (env.today + datetime.timedelta(days=3)).isoformat()
    sensei = env.sensei_alfa()
    create_resp = sensei.post(
        "/api/events/create",
        data={
            "title": "Seminário Técnico RioAiki",
            "date_time": f"{event_date} 10:00",
            "location": "Dojo Alfa",
            "dojo_id": "101",
            "description": "Treino especial de ukemi e armas",
            "price": "0",
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 303

    after_resp = student.get("/api/notifications")
    assert after_resp.status_code == 200
    payload = after_resp.json()
    assert payload["unread_count"] == 1
    assert len(payload["items"]) == 1

    item = payload["items"][0]
    assert "Seminário Técnico RioAiki" in item["title"]
    assert item["is_read"] is False
    assert item["is_upcoming_7d"] is True
    assert item["rsvp_label"] == "Confirmar presença"
    assert item["link_url"].startswith("/events#event-")

    ev_id = item["event_id"]
    reg_resp = student.post(f"/api/events/{ev_id}/register", follow_redirects=False)
    assert reg_resp.status_code == 303

    after_reg = student.get("/api/notifications").json()
    assert after_reg["items"][0]["is_registered"] is True
    assert after_reg["items"][0]["rsvp_label"] == "Inscrito"


def test_upcoming_event_reminder_and_mark_read_per_user(env: Sprint3Env):
    # Evento nos próximos 7 dias criado diretamente no banco (sem registro prévio em `notifications`)
    ev_date = (env.today + datetime.timedelta(days=2)).isoformat()
    ev_far_date = (env.today + datetime.timedelta(days=20)).isoformat()
    db = env.session()
    try:
        ev_near = Event(
            id=401,
            title="Treinão de Sábado",
            description="Aberto a todos",
            date_time=f"{ev_date} 09:30",
            location="Dojo Alfa",
            dojo_id=101,
            main_sensei_id=2,
            status="UPCOMING",
        )
        ev_far = Event(
            id=402,
            title="Seminário Distante",
            description="Mais de 7 dias",
            date_time=f"{ev_far_date} 09:30",
            location="Dojo Beta",
            dojo_id=102,
            main_sensei_id=3,
            status="UPCOMING",
        )
        db.add_all([ev_near, ev_far])
        db.commit()
    finally:
        db.close()

    stu_a = env.student_alfa()
    stu_b = env.student_beta()

    res_a = stu_a.get("/api/notifications").json()
    assert res_a["unread_count"] == 1
    assert len(res_a["items"]) == 1
    assert "Treinão de Sábado" in res_a["items"][0]["title"]
    assert res_a["items"][0]["rsvp_label"] == "Confirmar presença"
    notif_key = res_a["items"][0]["notification_key"]

    # Leitura individual zera unread_count do Aluno Alfa sem afetar o Aluno Beta
    mark_one = stu_a.post("/api/notifications/mark-read", json={"notification_key": notif_key})
    assert mark_one.status_code == 200
    assert mark_one.json()["unread_count"] == 0

    assert stu_a.get("/api/notifications").json()["unread_count"] == 0
    assert stu_b.get("/api/notifications").json()["unread_count"] == 1

    # Cria outro evento e testa mark_all=True no Aluno Beta
    db = env.session()
    try:
        ev2 = Event(
            id=403,
            title="Workshop Jo",
            description="Armas",
            date_time=f"{(env.today + datetime.timedelta(days=5)).isoformat()} 14:00",
            location="Dojo Beta",
            dojo_id=102,
            main_sensei_id=3,
            status="UPCOMING",
        )
        db.add(ev2)
        db.flush()
        db.add(
            Notification(
                notification_key="event_new:403",
                category="EVENT_NEW",
                title="Novo evento: Workshop Jo",
                message="Dojo Beta",
                link_url="/events#event-403",
                event_id=403,
                dojo_id=102,
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()

    assert stu_b.get("/api/notifications").json()["unread_count"] == 2
    mark_all = stu_b.post("/api/notifications/mark-read", json={"mark_all": True})
    assert mark_all.status_code == 200
    assert mark_all.json()["unread_count"] == 0
    assert all(it["is_read"] is True for it in mark_all.json()["items"])
    assert stu_b.get("/api/notifications").json()["unread_count"] == 0


def test_operational_alerts_are_strictly_scoped_by_dojo_and_role(env: Sprint3Env):
    recent_date = (env.today - datetime.timedelta(days=2)).isoformat()
    old_date = (env.today - datetime.timedelta(days=12)).isoformat()

    db = env.session()
    try:
        # Diários PENDENTE recentes nos dojos 101 (Alfa), 102 (Beta) e 103 (Gama)
        # + 1 diário PENDENTE antigo (> 7 dias) e 1 REALIZADO no dojo 101 (não devem alertar)
        db.add_all(
            [
                ClassSession(id=501, schedule_id=201, dojo_id=101, date=recent_date, instructor_sensei_id=2, status="PENDENTE"),
                ClassSession(id=502, schedule_id=202, dojo_id=102, date=recent_date, instructor_sensei_id=3, status="PENDENTE"),
                ClassSession(id=503, schedule_id=203, dojo_id=103, date=recent_date, instructor_sensei_id=4, status="PENDENTE"),
                ClassSession(id=504, schedule_id=201, dojo_id=101, date=old_date, instructor_sensei_id=2, status="PENDENTE"),
                ClassSession(id=505, schedule_id=201, dojo_id=101, date=recent_date, instructor_sensei_id=2, status="REALIZADO"),
            ]
        )
        db.commit()
    finally:
        db.close()

    # Sensei Alfa (dojo 101 apenas): vê somente diário 501 (Alfa), NÃO vê Beta (502/Aluno Beta Apto) nem Gama (503/Aluno Gama Consolidado)
    sensei_a_items = env.sensei_alfa().get("/api/notifications").json()["items"]
    sensei_a_keys = {it["notification_key"] for it in sensei_a_items}
    assert "pending_diary:501" in sensei_a_keys
    assert "pending_diary:502" not in sensei_a_keys
    assert "pending_diary:503" not in sensei_a_keys
    assert "pending_diary:504" not in sensei_a_keys
    assert "pending_diary:505" not in sensei_a_keys
    assert "exam_ready:11:5º Kyu (Amarela)" not in sensei_a_keys
    assert "exam_ready:12:5º Kyu (Amarela)" not in sensei_a_keys

    # Sensei Beta (dojo 102 apenas): vê diário 502 (Beta) e Aluno Beta Apto (11), NÃO vê Alfa nem Gama
    sensei_b_items = env.sensei_beta().get("/api/notifications").json()["items"]
    sensei_b_keys = {it["notification_key"] for it in sensei_b_items}
    assert "pending_diary:502" in sensei_b_keys
    assert "exam_ready:11:5º Kyu (Amarela)" in sensei_b_keys
    assert "pending_diary:501" not in sensei_b_keys
    assert "pending_diary:503" not in sensei_b_keys
    assert "exam_ready:12:5º Kyu (Amarela)" not in sensei_b_keys

    # Instrutor Alfa+Gama (dojos 101 e 103): vê diários 501 e 503 + Aluno Gama Consolidado (39 aulas + 1 evento = 40!), NÃO vê Beta
    inst_items = env.instructor_alfa_gama().get("/api/notifications").json()["items"]
    inst_keys = {it["notification_key"] for it in inst_items}
    assert "pending_diary:501" in inst_keys
    assert "pending_diary:503" in inst_keys
    assert "exam_ready:12:5º Kyu (Amarela)" in inst_keys
    assert "pending_diary:502" not in inst_keys
    assert "exam_ready:11:5º Kyu (Amarela)" not in inst_keys

    # Admin vê todos os alertas operacionais de todos os dojos
    admin_keys = {it["notification_key"] for it in env.admin().get("/api/notifications").json()["items"]}
    assert {"pending_diary:501", "pending_diary:502", "pending_diary:503", "exam_ready:11:5º Kyu (Amarela)", "exam_ready:12:5º Kyu (Amarela)"}.issubset(admin_keys)

    # Aluno não recebe nenhum alerta operacional
    student_items = env.student_alfa().get("/api/notifications").json()["items"]
    assert all(it["category"] not in ("PENDING_DIARY", "EXAM_READY") for it in student_items)


def test_dashboard_and_header_render_notifications_safely_and_require_auth(env: Sprint3Env):
    # Sem autenticação -> 401 nas APIs de notificação
    anon = TestClient(app, raise_server_exceptions=False)
    assert anon.get("/api/notifications").status_code == 401
    assert anon.post("/api/notifications/mark-read", json={"mark_all": True}).status_code == 401

    recent_date = (env.today - datetime.timedelta(days=1)).isoformat()
    ev_date = (env.today + datetime.timedelta(days=1)).isoformat()
    db = env.session()
    try:
        db.add(ClassSession(id=601, schedule_id=202, dojo_id=102, date=recent_date, instructor_sensei_id=3, status="PENDENTE"))
        db.add(
            Event(
                id=602, title="Exame Especial", description="Avaliação",
                date_time=f"{ev_date} 18:00", location="Dojo Alfa", dojo_id=101, status="UPCOMING",
            )
        )
        db.commit()
    finally:
        db.close()

    # Sensei Beta vê sino + card Alertas & Próximos Eventos + seus alertas operacionais
    dash_beta = env.sensei_beta().get("/")
    assert dash_beta.status_code == 200
    html_beta = dash_beta.text
    assert 'id="notif-bell-btn"' in html_beta
    assert 'id="notif-dropdown"' in html_beta
    assert "Marcar todas como lidas" in html_beta
    assert 'id="alertas-proximos-eventos"' in html_beta
    assert "Exame Especial" in html_beta
    assert "Confirmar presença" in html_beta
    assert "Diários de Aula Pendentes" in html_beta
    assert "Aluno Beta Apto" in html_beta

    # Aluno Alfa vê sino + card de próximos eventos, mas ZERO alertas operacionais de terceiros
    dash_stu = env.student_alfa().get("/")
    assert dash_stu.status_code == 200
    html_stu = dash_stu.text
    assert 'id="notif-bell-btn"' in html_stu
    assert 'id="alertas-proximos-eventos"' in html_stu
    assert "Exame Especial" in html_stu
    assert "Alertas Operacionais dos Seus Dojos" not in html_stu
    assert "Diários de Aula Pendentes" not in html_stu
    assert "Aluno Beta Apto" not in html_stu


def test_extraordinary_class_generates_notification_and_dashboard_card(env: Sprint3Env):
    student_a = env.student_alfa()
    sensei_b = env.sensei_beta()
    instructor = env.instructor_alfa_gama()

    assert student_a.get("/api/notifications").json()["unread_count"] == 0

    extra_date = env.today + datetime.timedelta(days=2)
    extra_date_iso = extra_date.isoformat()
    expected_week_start = (extra_date - datetime.timedelta(days=extra_date.weekday())).isoformat()
    expected_link = f"/schedule?week_start={expected_week_start}"

    # Sensei Alfa cria uma aula extraordinária no Dojo 101 para daqui a 2 dias
    create_resp = env.sensei_alfa().post(
        "/api/schedules/create",
        data={
            "dojo_id": "101",
            "is_extraordinary": "true",
            "specific_date": extra_date_iso,
            "start_time": "10:00",
            "end_time": "12:00",
            "title": "Aulão de Armas Extra",
            "description": "Bokken e Jo para todos os níveis",
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 303

    # Aluno, Instrutor e até Sensei de outro dojo recebem a notificação (visibilidade igual a Evento)
    for client in (student_a, instructor, sensei_b):
        payload = client.get("/api/notifications").json()
        assert payload["unread_count"] >= 1
        extra_items = [it for it in payload["items"] if it["category"] == "EXTRA_CLASS"]
        assert len(extra_items) == 1
        it = extra_items[0]
        assert "Aulão de Armas Extra" in it["title"]
        assert "Dojo Alfa" in it["message"]
        assert "10:00 - 12:00" in it["message"]
        assert it["link_url"] == expected_link
        assert it["is_upcoming_7d"] is True
        assert it["is_read"] is False

    assert student_a.get("/api/notifications").json()["unread_count"] == 1

    # Dashboard exibe a aula extraordinária no bloco "Próximos 7 Dias" com badge e link para /schedule
    for client in (student_a, env.sensei_alfa()):
        dash_html = client.get("/").text
        assert "Aula Extraordinária" in dash_html
        assert "Aulão de Armas Extra" in dash_html
        assert expected_link in dash_html

    # Edição da aula extraordinária atualiza a notificação existente
    sched_id = student_a.get("/api/notifications").json()["items"][0]["schedule_id"]
    upd_resp = env.sensei_alfa().post(
        f"/api/schedules/{sched_id}/update",
        data={
            "dojo_id": "101",
            "is_extraordinary": "true",
            "specific_date": extra_date_iso,
            "start_time": "11:00",
            "end_time": "13:00",
            "title": "Aulão de Armas Atualizado",
            "description": "Foco em Kumijo",
        },
        follow_redirects=False,
    )
    assert upd_resp.status_code == 303

    updated_payload = student_a.get("/api/notifications").json()
    assert updated_payload["unread_count"] == 1
    assert "Aulão de Armas Atualizado" in updated_payload["items"][0]["title"]
    assert "11:00 - 13:00" in updated_payload["items"][0]["message"]

    # Marcar como lida zera unread_count do aluno
    mark_resp = student_a.post(
        "/api/notifications/mark-read",
        json={"notification_key": f"extra_class:{sched_id}"},
    )
    assert mark_resp.status_code == 200
    assert mark_resp.json()["unread_count"] == 0

