"""
DOJOCHO - Testes automatizados da Sprint 2 (v2.7.0):
- Aulas Isoladas / Extraordinárias (modelo, migração idempotente, CRUD, chamada e RBAC)
- Exibição de Eventos na grade semanal (/schedule)
- Contagem consolidada de treinos (aulas regulares + aulas isoladas + eventos confirmados)

Todos os testes usam banco SQLite temporário e isolado (`tmp_path`) com `PRAGMA foreign_keys=ON`.
O arquivo `rioaiki.db` de produção nunca é tocado (validado por guard de módulo).
"""

import html
import re
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import _ensure_sprint1_schema, _ensure_sprint2_schema, app
from app.models import (
    Attendance,
    ClassSchedule,
    ClassSession,
    Dojo,
    DojoInstructor,
    Event,
    EventPresence,
    User,
)
from app.security.auth import create_access_token, hash_password
from app.services.training_counts import get_user_training_summary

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
            "email": f"u{user_id}@sprint2.local",
            "name": name,
            "role": role,
            "dojo_id": dojo_id,
        }
    )


class Sprint2Env:
    def __init__(self, SessionMaker):
        self.SessionMaker = SessionMaker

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

    def instructor_multi(self) -> TestClient:
        return self.client("INSTRUCTOR", 4, 101, "Instrutor Multi")

    def student_alfa(self) -> TestClient:
        return self.client("STUDENT", 10, 101, "Aluno Alfa")

    def session(self):
        return self.SessionMaker()


@pytest.fixture()
def env(tmp_path):
    db_file = tmp_path / "sprint2_test.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    db = SessionMaker()
    try:
        d1 = Dojo(id=101, name="Dojo Alfa", address="Rua A, 10", city="Rio de Janeiro")
        d2 = Dojo(id=102, name="Dojo Beta", address="Rua B, 20", city="Rio de Janeiro")
        d3 = Dojo(id=103, name="Dojo Gama", address="Rua C, 30", city="Rio de Janeiro")
        db.add_all([d1, d2, d3])
        db.flush()

        users = [
            User(
                id=1, name="Admin Geral", email="admin@s2.local", role="ADMIN",
                belt_rank="5º Dan", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=2, name="Sensei Alfa", email="sensei_a@s2.local", role="SENSEI", is_sensei=True,
                dojo_id=101, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=3, name="Sensei Beta", email="sensei_b@s2.local", role="SENSEI", is_sensei=True,
                dojo_id=102, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=4, name="Instrutor Multi", email="inst@s2.local", role="INSTRUCTOR",
                dojo_id=101, belt_rank="1º Dan", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=10, name="Aluno Alfa", email="stu_a@s2.local", role="STUDENT",
                dojo_id=101, supervisor_sensei_id=2, belt_rank="5º Kyu (Amarela)",
                total_attendances=0, ready_for_exam=False, is_active=True, password_hash=_PW_HASH,
            ),
            User(
                id=11, name="Aluno Beta", email="stu_b@s2.local", role="STUDENT",
                dojo_id=102, supervisor_sensei_id=3, belt_rank="4º Kyu (Roxa)",
                total_attendances=0, ready_for_exam=False, is_active=True, password_hash=_PW_HASH,
            ),
        ]
        db.add_all(users)
        db.flush()

        d1.responsible_sensei_id = 2
        d2.responsible_sensei_id = 3
        d3.responsible_sensei_id = 1

        db.add(DojoInstructor(user_id=4, dojo_id=101))
        db.add(DojoInstructor(user_id=4, dojo_id=103))

        sched_reg = ClassSchedule(
            id=201, dojo_id=101, instructor_sensei_id=2,
            weekday="Segunda", start_time="19:30", end_time="21:00",
            title="Aikido Regular Alfa", is_extraordinary=False,
        )
        db.add(sched_reg)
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
        yield Sprint2Env(SessionMaker)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_ensure_sprint2_schema_is_idempotent_and_preserves_legacy_data(tmp_path):
    legacy_db = tmp_path / "legacy_s2.db"
    engine = create_engine(f"sqlite:///{legacy_db}", connect_args={"check_same_thread": False})
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)"))
            conn.execute(text("CREATE TABLE dojos (id INTEGER PRIMARY KEY, name TEXT)"))
            conn.execute(text("CREATE TABLE events (id INTEGER PRIMARY KEY, title TEXT)"))
            conn.execute(
                text(
                    """
                    CREATE TABLE class_schedules (
                        id INTEGER PRIMARY KEY,
                        dojo_id INTEGER NOT NULL,
                        instructor_sensei_id INTEGER,
                        weekday TEXT NOT NULL,
                        start_time TEXT NOT NULL,
                        end_time TEXT NOT NULL,
                        title TEXT NOT NULL,
                        level TEXT
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    INSERT INTO class_schedules (id, dojo_id, weekday, start_time, end_time, title, level)
                    VALUES (1, 10, 'Segunda', '19:30', '21:00', 'Aikido Legado', 'Todos os Níveis')
                    """
                )
            )

        _ensure_sprint1_schema(engine)
        _ensure_sprint2_schema(engine)
        _ensure_sprint2_schema(engine)

        with engine.connect() as conn:
            cols = {row[1] for row in conn.execute(text("PRAGMA table_info(class_schedules)")).fetchall()}
            assert {"is_extraordinary", "specific_date", "description"}.issubset(cols)

            idx_names = {row[1] for row in conn.execute(text("PRAGMA index_list(class_schedules)")).fetchall()}
            assert "ix_class_schedules_specific_date" in idx_names
            assert "ix_class_schedules_is_extraordinary" in idx_names

            row = conn.execute(
                text("SELECT title, is_extraordinary, specific_date FROM class_schedules WHERE id = 1")
            ).fetchone()
            assert row[0] == "Aikido Legado"
            assert row[1] == 0
            assert row[2] is None
    finally:
        engine.dispose()


def test_extraordinary_class_lifecycle_and_week_isolation(env):
    c_sensei = env.sensei_alfa()

    # Validação: aula extraordinária sem data específica -> 400
    r_bad = c_sensei.post(
        "/api/schedules/create",
        data={
            "dojo_id": "101",
            "is_extraordinary": "true",
            "specific_date": "",
            "start_time": "10:00",
            "end_time": "12:00",
            "title": "Aulão Sem Data",
        },
        follow_redirects=False,
    )
    assert r_bad.status_code == 400

    # Criar aula extraordinária na quarta-feira 2026-12-09 (semana 2026-12-07..2026-12-13)
    r_create = c_sensei.post(
        "/api/schedules/create",
        data={
            "dojo_id": "101",
            "instructor_sensei_id": "2",
            "is_extraordinary": "true",
            "specific_date": "2026-12-09",
            "start_time": "18:00",
            "end_time": "19:30",
            "title": "Treino Especial de Bukiwaza",
            "description": "Jo e Bokken preparatório",
        },
        follow_redirects=False,
    )
    assert r_create.status_code == 303
    assert "week_start=2026-12-07" in r_create.headers["location"]

    # Aparece na semana de 2026-12-07
    r_week_target = c_sensei.get("/schedule?week_start=2026-12-07")
    assert r_week_target.status_code == 200
    assert "Treino Especial de Bukiwaza" in r_week_target.text
    assert "Aula Extraordinária" in r_week_target.text
    assert "Jo e Bokken preparatório" in r_week_target.text

    # NÃO aparece na semana anterior nem na próxima semana
    assert "Treino Especial de Bukiwaza" not in c_sensei.get("/schedule?week_start=2026-11-30").text
    assert "Treino Especial de Bukiwaza" not in c_sensei.get("/schedule?week_start=2026-12-14").text

    s = env.session()
    try:
        extra_sched = s.query(ClassSchedule).filter(ClassSchedule.title == "Treino Especial de Bukiwaza").first()
        assert extra_sched is not None
        assert extra_sched.is_extraordinary is True
        assert extra_sched.specific_date == "2026-12-09"
        assert extra_sched.weekday == "Quarta"
        extra_id = extra_sched.id
    finally:
        s.close()

    # Registrar chamada na aula extraordinária
    r_att = c_sensei.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": str(extra_id),
            "date": "2026-12-09",
            "notes": "Prática intensa de armas",
            "student_ids": ["10"],
        },
        follow_redirects=False,
    )
    assert r_att.status_code == 303

    r_after_att = c_sensei.get("/schedule?week_start=2026-12-07")
    assert "1/1 (100%)" in r_after_att.text

    # Editar aula extraordinária movendo para sexta-feira 2026-12-11
    r_upd = c_sensei.post(
        f"/api/schedules/{extra_id}/update",
        data={
            "dojo_id": "101",
            "instructor_sensei_id": "2",
            "is_extraordinary": "true",
            "specific_date": "2026-12-11",
            "start_time": "18:30",
            "end_time": "20:00",
            "title": "Aulão de Bukiwaza Revisado",
            "description": "Revisão de kata",
        },
        follow_redirects=False,
    )
    assert r_upd.status_code == 303

    s = env.session()
    try:
        extra_sched = s.query(ClassSchedule).filter(ClassSchedule.id == extra_id).first()
        assert extra_sched.weekday == "Sexta"
        assert extra_sched.specific_date == "2026-12-11"
        sess = s.query(ClassSession).filter(ClassSession.schedule_id == extra_id).first()
        assert sess is not None
        assert sess.date == "2026-12-11"
    finally:
        s.close()

    # Excluir aula extraordinária preserva histórico da sessão com schedule_id=None
    r_del = c_sensei.post(f"/api/schedules/{extra_id}/delete", follow_redirects=False)
    assert r_del.status_code == 303

    s = env.session()
    try:
        assert s.query(ClassSchedule).filter(ClassSchedule.id == extra_id).first() is None
        orphaned = s.query(ClassSession).filter(ClassSession.notes == "Prática intensa de armas").first()
        assert orphaned is not None
        assert orphaned.schedule_id is None
    finally:
        s.close()


def test_extraordinary_class_rbac_and_global_readonly_lock(env):
    s = env.session()
    try:
        extra_beta = ClassSchedule(
            id=299,
            dojo_id=102,
            instructor_sensei_id=3,
            weekday="Quinta",
            start_time="19:00",
            end_time="20:30",
            title="Extraordinária Dojo Beta",
            is_extraordinary=True,
            specific_date="2026-12-10",
            description="Somente Beta",
        )
        db_extra = s
        db_extra.add(extra_beta)
        db_extra.commit()
    finally:
        s.close()

    for client_fn in (env.instructor_multi, env.sensei_alfa):
        c = client_fn()

        # Pode criar aula extraordinária no Dojo Alfa (101)
        r_ok = c.post(
            "/api/schedules/create",
            data={
                "dojo_id": "101",
                "is_extraordinary": "true",
                "specific_date": "2026-12-08",
                "start_time": "08:00",
                "end_time": "09:30",
                "title": "Extraordinária Alfa Permitida",
            },
            follow_redirects=False,
        )
        assert r_ok.status_code == 303

        # Bloqueio RBAC (403) no Dojo Beta (102) para criação, edição, exclusão e chamada
        assert c.post(
            "/api/schedules/create",
            data={
                "dojo_id": "102",
                "is_extraordinary": "true",
                "specific_date": "2026-12-10",
                "start_time": "09:00",
                "end_time": "10:30",
                "title": "Invasão Beta",
            },
            follow_redirects=False,
        ).status_code == 403

        assert c.post(
            "/api/schedules/299/update",
            data={
                "dojo_id": "102",
                "is_extraordinary": "true",
                "specific_date": "2026-12-10",
                "start_time": "19:00",
                "end_time": "20:30",
                "title": "Hack Beta",
            },
            follow_redirects=False,
        ).status_code == 403

        assert c.post("/api/schedules/299/delete", follow_redirects=False).status_code == 403

        assert c.post(
            "/api/sessions/create-with-attendance",
            data={"schedule_id": "299", "date": "2026-12-10", "student_ids": ["11"]},
            follow_redirects=False,
        ).status_code == 403

        # Grade semanal mostra a aula extraordinária de Beta com cadeado somente leitura
        r_page = c.get("/schedule?week_start=2026-12-07")
        assert r_page.status_code == 200
        assert "Extraordinária Dojo Beta" in r_page.text
        assert "fa-lock" in r_page.text
        assert "openSessionModal(299," not in r_page.text
        assert "openEditScheduleModal(299," not in r_page.text


def test_events_rendered_in_correct_weekday_column_on_schedule(env):
    s = env.session()
    try:
        ev_sat = Event(
            id=501,
            title="Seminário de Sábado",
            description="Exame e seminário técnico",
            date_time="2026-12-12 10:00",
            location="Dojo Alfa",
            dojo_id=101,
            main_sensei_id=2,
            status="UPCOMING",
        )
        ev_cancelled = Event(
            id=502,
            title="Evento Cancelado",
            description="Não deve aparecer",
            date_time="2026-12-10 18:00",
            location="Dojo Alfa",
            dojo_id=101,
            main_sensei_id=2,
            status="CANCELLED",
        )
        ev_next_week = Event(
            id=503,
            title="Seminário Semana Seguinte",
            description="Semana seguinte",
            date_time="2026-12-19 09:00",
            location="Dojo Beta",
            dojo_id=102,
            main_sensei_id=3,
            status="UPCOMING",
        )
        s.add_all([ev_sat, ev_cancelled, ev_next_week])
        s.flush()
        s.add(EventPresence(event_id=501, user_id=10, status="CONFIRMED"))
        s.commit()
    finally:
        s.close()

    c = env.sensei_alfa()
    r = c.get("/schedule?week_start=2026-12-07")
    assert r.status_code == 200
    html = r.text

    assert "Seminário de Sábado" in html
    assert "EVENTO" in html
    assert "/events#event-501" in html
    assert "1 confirmado(s)" in html
    assert "Evento Cancelado" not in html
    assert "Seminário Semana Seguinte" not in html

    # Confirma posicionamento exato dentro da coluna 12 - Sábado (antes de 13 - Domingo)
    idx_sat = html.index("12 - Sábado")
    idx_sun = html.index("13 - Domingo")
    idx_ev = html.index("Seminário de Sábado")
    assert idx_sat < idx_ev < idx_sun

    # Semana seguinte exibe apenas o evento da semana seguinte
    r_next = c.get("/schedule?week_start=2026-12-14")
    assert r_next.status_code == 200
    assert "Seminário Semana Seguinte" in r_next.text
    assert "Seminário de Sábado" not in r_next.text


def test_consolidated_training_count_and_exam_readiness_without_duplication(env):
    s = env.session()
    try:
        stu = s.query(User).filter(User.id == 10).first()
        sensei = s.query(User).filter(User.id == 2).first()
        # Simula 37 treinos legados de aula; meta da 5º Kyu (Amarela) = 40
        stu.total_attendances = 37
        stu.ready_for_exam = False

        sched_extra = ClassSchedule(
            id=305, dojo_id=101, instructor_sensei_id=2,
            weekday="Quarta", start_time="18:00", end_time="19:30",
            title="Aula Isolada Extra", is_extraordinary=True, specific_date="2026-12-09",
        )
        s.add(sched_extra)
        s.flush()

        # 1 aula regular REALIZADO
        sess_reg = ClassSession(
            id=401, schedule_id=201, dojo_id=101, date="2026-12-07",
            instructor_sensei_id=2, status="REALIZADO",
        )
        # 1 aula extraordinária REALIZADO
        sess_ext = ClassSession(
            id=402, schedule_id=305, dojo_id=101, date="2026-12-09",
            instructor_sensei_id=2, status="REALIZADO",
        )
        # 1 aula CANCELADO (não deve somar)
        sess_can = ClassSession(
            id=403, schedule_id=201, dojo_id=101, date="2026-12-14",
            instructor_sensei_id=2, status="CANCELADO",
        )
        s.add_all([sess_reg, sess_ext, sess_can])
        s.flush()

        # Presenças do aluno (somando +2 aulas às 37 -> 39 aulas) e do sensei (+1 aula)
        s.add_all([
            Attendance(session_id=401, user_id=10),
            Attendance(session_id=402, user_id=10),
            Attendance(session_id=403, user_id=10),
            Attendance(session_id=401, user_id=2),
        ])
        stu.total_attendances = 39  # 37 anteriores + 2 novas sessões gravadas

        # Eventos: 1 confirmado (soma +1 -> total 40), 1 pendente (não soma), 1 cancelado (não soma)
        ev_ok = Event(
            id=601, title="Seminário Nacional", description="S1",
            date_time="2026-12-12 09:00", location="Dojo Alfa", dojo_id=101, status="UPCOMING",
        )
        ev_pend = Event(
            id=602, title="Treino Pendente", description="S2",
            date_time="2026-12-13 09:00", location="Dojo Alfa", dojo_id=101, status="UPCOMING",
        )
        ev_canc = Event(
            id=603, title="Seminário Cancelado", description="S3",
            date_time="2026-12-15 09:00", location="Dojo Alfa", dojo_id=101, status="CANCELLED",
        )
        s.add_all([ev_ok, ev_pend, ev_canc])
        s.flush()

        s.add_all([
            EventPresence(event_id=601, user_id=10, status="CONFIRMED"),
            EventPresence(event_id=602, user_id=10, status="PENDING"),
            EventPresence(event_id=603, user_id=10, status="ATTENDED"),
            EventPresence(event_id=601, user_id=2, status="ATTENDED"),
        ])
        s.commit()

        stu_sum = get_user_training_summary(s, stu)
        assert stu_sum["classes_total"] == 39
        assert stu_sum["regular_classes_count"] == 1
        assert stu_sum["extraordinary_classes_count"] == 1
        assert stu_sum["events_count"] == 1
        assert stu_sum["total_trainings"] == 40

        sensei_sum = get_user_training_summary(s, sensei)
        assert sensei_sum["classes_total"] == 1
        assert sensei_sum["events_count"] == 1
        assert sensei_sum["total_trainings"] == 2
    finally:
        s.close()

    # 1. Dashboard do Aluno mostra 40 / 40 treinos, detalhe (39 aulas + 1 evento) e aptidão
    c_stu = env.student_alfa()
    r_stu_dash = c_stu.get("/")
    assert r_stu_dash.status_code == 200
    assert "40 / 40 treinos" in r_stu_dash.text
    assert "39 aulas + 1 evento" in r_stu_dash.text
    assert "Apto / Autorizado para Exame" in r_stu_dash.text
    assert "Seminário Nacional" in r_stu_dash.text
    assert "Aula Isolada Extra" in r_stu_dash.text

    # 2. Dashboard do Sensei mostra aluno na tabela de aptos com 40 treinos (39 aulas + 1 evento)
    c_sensei = env.sensei_alfa()
    r_sen_dash = c_sensei.get("/")
    assert r_sen_dash.status_code == 200
    assert "Aluno Alfa" in r_sen_dash.text
    assert "39 aulas + 1 evento" in r_sen_dash.text

    # 3. Gráfico inclui presenças de eventos no mês 2026-12
    r_chart = c_sensei.get("/api/dashboard/chart-data?start_date=2026-12&end_date=2026-12&dojo_id=101")
    assert r_chart.status_code == 200
    # 2 presenças do aluno (sess 401, 402) + 1 presença do sensei (sess 401) + 2 presenças no evento 601 = 5
    assert r_chart.json()["attendances"] == [5]

    # 4. Gestão (/management) mostra total consolidado de Aluno (40) e Sensei (2)
    r_mgmt = c_sensei.get("/management?tab=alunos")
    assert r_mgmt.status_code == 200
    assert "39 aulas + 1 evento" in r_mgmt.text
    assert "1 aulas + 1 evento" in r_mgmt.text
    # Modal de edição deve receber apenas classes_total (39) para não duplicar eventos
    assert '"total_attendances": 39' in html.unescape(r_mgmt.text)

    # 5. API de histórico /api/users/10/attendances retorna soma consolidada e evento
    r_att = c_sensei.get("/api/users/10/attendances")
    assert r_att.status_code == 200
    att_json = r_att.json()
    assert att_json["total_attendances"] == 40
    assert att_json["classes_count"] == 39
    assert att_json["events_count"] == 1
    assert any(item["type"] == "Evento" and item["schedule_title"] == "Seminário Nacional" for item in att_json["attendances"])
    assert any(item["type"] == "Aula Extraordinária" for item in att_json["attendances"])

    # 6. Editar o aluno preservando total_attendances=39 não duplica contagem
    r_upd = c_sensei.post(
        "/api/users/10/update",
        data={
            "name": "Aluno Alfa",
            "email": "stu_a@s2.local",
            "role": "STUDENT",
            "belt_rank": "5º Kyu (Amarela)",
            "dojo_id": "101",
            "total_attendances": "39",
            "ready_for_exam": "false",
            "is_active": "true",
        },
        follow_redirects=False,
    )
    assert r_upd.status_code == 303
    assert c_sensei.get("/api/users/10/attendances").json()["total_attendances"] == 40
