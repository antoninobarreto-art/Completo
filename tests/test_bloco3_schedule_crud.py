"""
DOJOCHO - Testes automatizados do Bloco 3 (Agenda /schedule e Correções de CRUD).

Usa banco SQLite temporário isolado via dependency_overrides[get_db] para nunca alterar rioaiki.db.
"""

import datetime
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.models import (
    Dojo,
    User,
    ClassSchedule,
    ClassSession,
    Attendance,
    GuestApproval,
    Classified,
    Event,
    EventPresence,
    EventTask,
    EventExternalParticipant,
    FinancialTransaction,
)
from app.routes.schedule import _today_sao_paulo
from app.security.auth import hash_password, create_access_token


def _build_temp_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db_url = f"sqlite:///{tmp.name}"
    tmp_engine = create_engine(db_url, connect_args={"check_same_thread": False})

    @event.listens_for(tmp_engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    Base.metadata.create_all(bind=tmp_engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=tmp_engine)
    return tmp.name, tmp_engine, TestingSessionLocal


def _make_auth_cookie(user_id: int, role: str, dojo_id=None) -> str:
    payload = {
        "sub": str(user_id),
        "email": f"u{user_id}@test.local",
        "name": f"User {user_id}",
        "role": role,
        "dojo_id": dojo_id,
    }
    return create_access_token(payload)


def _seed_base_fixture(SessionMaker):
    db = SessionMaker()
    try:
        pw_hash = hash_password("secret123")
        d1 = Dojo(id=101, name="Dojo Alfa", address="Rua A, 1", city="Rio de Janeiro")
        d2 = Dojo(id=102, name="Dojo Beta", address="Rua B, 2", city="Rio de Janeiro")
        d3 = Dojo(id=103, name="Dojo Vazio", address="Rua C, 3", city="Rio de Janeiro")
        db.add_all([d1, d2, d3])
        db.flush()

        admin = User(
            id=1, name="Admin Teste", email="admin@test.local", role="ADMIN",
            belt_rank="3º Dan", is_active=True, password_hash=pw_hash
        )
        sensei1 = User(
            id=2, name="Sensei Alfa", email="sensei1@test.local", role="SENSEI",
            is_sensei=True, dojo_id=101, belt_rank="4º Dan", is_active=True, password_hash=pw_hash
        )
        sensei2 = User(
            id=3, name="Sensei Beta", email="sensei2@test.local", role="SENSEI",
            is_sensei=True, dojo_id=102, belt_rank="4º Dan", is_active=True, password_hash=pw_hash
        )
        # 2 alunos ativos no Dojo Alfa (101) e 3 alunos ativos no Dojo Beta (102) + 1 inativo em Alfa
        stu1 = User(
            id=10, name="Aluno A1", email="a1@test.local", role="STUDENT",
            dojo_id=101, supervisor_sensei_id=2, belt_rank="5º Kyu", is_active=True, password_hash=pw_hash
        )
        stu2 = User(
            id=11, name="Aluno A2", email="a2@test.local", role="STUDENT",
            dojo_id=101, supervisor_sensei_id=2, belt_rank="4º Kyu", is_active=True, password_hash=pw_hash
        )
        stu_inactive = User(
            id=12, name="Aluno Inativo", email="inativo@test.local", role="STUDENT",
            dojo_id=101, supervisor_sensei_id=2, belt_rank="5º Kyu", is_active=False, password_hash=pw_hash
        )
        stu3 = User(
            id=13, name="Aluno B1", email="b1@test.local", role="STUDENT",
            dojo_id=102, supervisor_sensei_id=3, belt_rank="3º Kyu", is_active=True, password_hash=pw_hash
        )
        stu4 = User(
            id=14, name="Aluno B2", email="b2@test.local", role="STUDENT",
            dojo_id=102, supervisor_sensei_id=3, belt_rank="2º Kyu", is_active=True, password_hash=pw_hash
        )
        stu5 = User(
            id=15, name="Aluno B3", email="b3@test.local", role="STUDENT",
            dojo_id=102, supervisor_sensei_id=3, belt_rank="1º Kyu", is_active=True, password_hash=pw_hash
        )
        db.add_all([admin, sensei1, sensei2, stu1, stu2, stu_inactive, stu3, stu4, stu5])
        db.flush()

        d1.responsible_sensei_id = sensei1.id
        d2.responsible_sensei_id = sensei2.id
        d3.responsible_sensei_id = admin.id

        sched_alfa = ClassSchedule(
            id=201, dojo_id=101, instructor_sensei_id=2,
            weekday="Segunda", start_time="19:30", end_time="21:00", title="Aikido Geral Alfa"
        )
        sched_vazio = ClassSchedule(
            id=202, dojo_id=103, instructor_sensei_id=1,
            weekday="Quarta", start_time="18:00", end_time="19:00", title="Aikido Vazio"
        )
        db.add_all([sched_alfa, sched_vazio])
        db.commit()
    finally:
        db.close()


def test_schedule_dynamic_week_and_navigation():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    _seed_base_fixture(SessionMaker)

    def override_get_db():
        db = SessionMaker()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        cookies = {"access_token": _make_auth_cookie(1, "ADMIN")}

        today_sp = _today_sao_paulo()
        monday = today_sp - datetime.timedelta(days=today_sp.weekday())
        sunday = monday + datetime.timedelta(days=6)
        expected_range = f"{monday.strftime('%d/%m/%Y')} até {sunday.strftime('%d/%m/%Y')}"

        r = client.get("/schedule", cookies=cookies)
        assert r.status_code == 200
        assert expected_range in r.text
        assert f"{monday.day:02d} - Segunda" in r.text
        assert f"{sunday.day:02d} - Domingo" in r.text
        # Nenhuma data hardcoded antiga deve permanecer
        assert "27/07/2026 até 02/08/2026" not in r.text
        assert 'value="2026-07-23"' not in r.text
        assert "new Date(2026, 6, 27)" not in r.text

        # Navegação para semana anterior e próxima via ?week_start=
        prev_monday = monday - datetime.timedelta(days=7)
        prev_sunday = prev_monday + datetime.timedelta(days=6)
        r_prev = client.get(f"/schedule?week_start={prev_monday.isoformat()}", cookies=cookies)
        assert r_prev.status_code == 200
        assert f"{prev_monday.strftime('%d/%m/%Y')} até {prev_sunday.strftime('%d/%m/%Y')}" in r_prev.text
        assert f"{prev_monday.day:02d} - Segunda" in r_prev.text

        next_monday = monday + datetime.timedelta(days=7)
        next_sunday = next_monday + datetime.timedelta(days=6)
        r_next = client.get(f"/schedule?week_start={next_monday.isoformat()}", cookies=cookies)
        assert r_next.status_code == 200
        assert f"{next_monday.strftime('%d/%m/%Y')} até {next_sunday.strftime('%d/%m/%Y')}" in r_next.text

        # week_start inválido cai com segurança para semana atual
        r_bad = client.get("/schedule?week_start=invalida", cookies=cookies)
        assert r_bad.status_code == 200
        assert expected_range in r_bad.text
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_schedule_status_scoped_to_displayed_week_and_dojo_ratio():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    _seed_base_fixture(SessionMaker)

    today_sp = _today_sao_paulo()
    current_monday = today_sp - datetime.timedelta(days=today_sp.weekday())
    past_monday = current_monday - datetime.timedelta(days=14)
    past_wednesday = past_monday + datetime.timedelta(days=2)

    db = SessionMaker()
    try:
        # Sessão histórica há 2 semanas para sched_alfa (dojo 101 com 2 alunos ativos -> 1/2 = 50%)
        sess_past = ClassSession(
            id=301, schedule_id=201, dojo_id=101,
            date=past_monday.isoformat(), instructor_sensei_id=2
        )
        # Sessão histórica para dojo vazio (dojo 103 com 0 alunos ativos)
        sess_vazio = ClassSession(
            id=302, schedule_id=202, dojo_id=103,
            date=past_wednesday.isoformat(), instructor_sensei_id=1
        )
        db.add_all([sess_past, sess_vazio])
        db.flush()
        db.add(Attendance(session_id=301, user_id=10, is_guest=False, guest_approved=True))
        db.commit()
    finally:
        db.close()

    def override_get_db():
        db_s = SessionMaker()
        try:
            yield db_s
        finally:
            db_s.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        cookies = {"access_token": _make_auth_cookie(1, "ADMIN")}

        # Na semana atual NÃO há sessões -> ambos devem estar Pendente (não Realizado)
        r_cur = client.get("/schedule", cookies=cookies)
        assert r_cur.status_code == 200
        assert 'data-status="Pendente"' in r_cur.text
        assert 'data-status="Realizado"' not in r_cur.text

        # Na semana passada (de 14 dias atrás), ambos devem estar Realizado e com taxa por dojo
        r_past = client.get(f"/schedule?week_start={past_monday.isoformat()}", cookies=cookies)
        assert r_past.status_code == 200
        assert 'data-status="Realizado"' in r_past.text
        assert "1/2 (50%)" in r_past.text
        assert "1/5" not in r_past.text
        assert "0/0 (0%)" in r_past.text
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_schedule_rbac_sensei_vs_admin():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    _seed_base_fixture(SessionMaker)

    db = SessionMaker()
    try:
        # Sessão vinculada ao horário 201 para testar preservação ao excluir o horário
        db.add(ClassSession(id=401, schedule_id=201, dojo_id=101, date="2026-11-30", instructor_sensei_id=2))
        db.commit()
    finally:
        db.close()

    def override_get_db():
        db_s = SessionMaker()
        try:
            yield db_s
        finally:
            db_s.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        sensei1_cookies = {"access_token": _make_auth_cookie(2, "SENSEI", dojo_id=101)}
        admin_cookies = {"access_token": _make_auth_cookie(1, "ADMIN")}
        student_cookies = {"access_token": _make_auth_cookie(10, "STUDENT", dojo_id=101)}

        # STUDENT bloqueado em create/update/delete
        assert client.post("/api/schedules/create", cookies=student_cookies, follow_redirects=False, data={
            "dojo_id": "101", "instructor_sensei_id": "2", "weekday": "Terça",
            "start_time": "19:00", "end_time": "20:00", "title": "Hack"
        }).status_code == 403
        assert client.post("/api/schedules/201/update", cookies=student_cookies, follow_redirects=False, data={
            "dojo_id": "101", "instructor_sensei_id": "2", "weekday": "Terça",
            "start_time": "19:00", "end_time": "20:00", "title": "Hack"
        }).status_code == 403
        assert client.post("/api/schedules/201/delete", cookies=student_cookies, follow_redirects=False).status_code == 403

        # SENSEI 1 bloqueado ao criar/editar/excluir horário de outro dojo (102/103)
        assert client.post("/api/schedules/create", cookies=sensei1_cookies, follow_redirects=False, data={
            "dojo_id": "102", "instructor_sensei_id": "3", "weekday": "Terça",
            "start_time": "19:00", "end_time": "20:00", "title": "Invasão Beta"
        }).status_code == 403
        assert client.post("/api/schedules/202/update", cookies=sensei1_cookies, follow_redirects=False, data={
            "dojo_id": "103", "instructor_sensei_id": "2", "weekday": "Quarta",
            "start_time": "18:00", "end_time": "19:00", "title": "Invasão Vazio"
        }).status_code == 403
        # Sensei 1 não pode mover seu horário (201) para o dojo 102
        assert client.post("/api/schedules/201/update", cookies=sensei1_cookies, follow_redirects=False, data={
            "dojo_id": "102", "instructor_sensei_id": "2", "weekday": "Segunda",
            "start_time": "19:30", "end_time": "21:00", "title": "Mover para Beta"
        }).status_code == 403
        assert client.post("/api/schedules/202/delete", cookies=sensei1_cookies, follow_redirects=False).status_code == 403

        # SENSEI 1 pode criar e editar no próprio dojo (101)
        assert client.post("/api/schedules/create", cookies=sensei1_cookies, follow_redirects=False, data={
            "dojo_id": "101", "instructor_sensei_id": "2", "weekday": "Sexta",
            "start_time": "19:00", "end_time": "20:30", "title": "Armas Alfa"
        }).status_code == 303
        assert client.post("/api/schedules/201/update", cookies=sensei1_cookies, follow_redirects=False, data={
            "dojo_id": "101", "instructor_sensei_id": "2", "weekday": "Segunda",
            "start_time": "19:00", "end_time": "20:30", "title": "Aikido Alfa Editado"
        }).status_code == 303

        # SENSEI 1 pode excluir seu próprio horário preservando ClassSession histórica (schedule_id=None)
        assert client.post("/api/schedules/201/delete", cookies=sensei1_cookies, follow_redirects=False).status_code == 303

        db_check = SessionMaker()
        try:
            sess_after = db_check.query(ClassSession).filter(ClassSession.id == 401).first()
            assert sess_after is not None
            assert sess_after.schedule_id is None
        finally:
            db_check.close()

        # ADMIN tem acesso total em qualquer dojo
        assert client.post("/api/schedules/create", cookies=admin_cookies, follow_redirects=False, data={
            "dojo_id": "102", "instructor_sensei_id": "3", "weekday": "Quinta",
            "start_time": "20:00", "end_time": "21:30", "title": "Admin Beta"
        }).status_code == 303
        assert client.post("/api/schedules/202/delete", cookies=admin_cookies, follow_redirects=False).status_code == 303
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_create_user_duplicate_email_returns_400():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    _seed_base_fixture(SessionMaker)

    def override_get_db():
        db_s = SessionMaker()
        try:
            yield db_s
        finally:
            db_s.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        admin_cookies = {"access_token": _make_auth_cookie(1, "ADMIN")}

        # Duplicado exato
        r1 = client.post("/api/users/create", cookies=admin_cookies, follow_redirects=False, data={
            "name": "Outro Nome", "email": "a1@test.local", "role": "STUDENT", "dojo_id": "101"
        })
        assert r1.status_code == 400
        assert "e-mail" in r1.json()["error"].lower()

        # Duplicado case-insensitive com espaços
        r2 = client.post("/api/users/create", cookies=admin_cookies, follow_redirects=False, data={
            "name": "Outro Nome", "email": "  A1@TEST.LOCAL  ", "role": "STUDENT", "dojo_id": "101"
        })
        assert r2.status_code == 400
        assert "e-mail" in r2.json()["error"].lower()
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_delete_user_and_dojo_fk_safety():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    _seed_base_fixture(SessionMaker)

    db = SessionMaker()
    try:
        # Usuário 14 (Aluno B2) e Dojo 102 com histórico financeiro -> devem bloquear com 400
        db.add(FinancialTransaction(
            id=701, description="Mensalidade B2", amount=350.0, type="RECEITA",
            category="Mensalidade", dojo_id=102, user_id=14, due_date="2026-12-10", status="PAID"
        ))

        # Usuário 2 (Sensei Alfa) ligado a todas as FKs possíveis (sem financeiro)
        ev = Event(
            id=801, title="Seminário Teste", description="Desc", date_time="2026-12-20 09:00",
            location="Dojo Alfa", main_sensei_id=2
        )
        db.add(ev)
        db.flush()

        db.add(EventTask(id=811, event_id=801, assigned_user_id=2, description="Arrumar Tatame"))
        db.add(EventPresence(id=821, event_id=801, user_id=2, status="CONFIRMED"))
        db.add(Classified(id=831, author_id=2, title="Bokken", description="Novo", category="Armas", price=120.0))
        db.add(GuestApproval(id=841, student_id=10, origin_dojo_id=101, target_dojo_id=103, sensei_id=2, status="PENDING"))
        db.add(GuestApproval(id=842, student_id=2, origin_dojo_id=101, target_dojo_id=103, sensei_id=1, status="APPROVED"))
        db.add(ClassSession(id=851, schedule_id=201, dojo_id=101, date="2026-11-23", instructor_sensei_id=2))
        # Sessão sem schedule_id no dojo 103 com presença (para validar delete_dojo em sessões órfãs de schedule)
        db.add(ClassSession(id=852, schedule_id=None, dojo_id=103, date="2026-11-24", instructor_sensei_id=1))
        db.flush()
        db.add(Attendance(id=861, session_id=851, user_id=2, is_guest=False, guest_approved=True))
        db.add(Attendance(id=862, session_id=852, user_id=10, is_guest=True, guest_approved=True))
        db.commit()
    finally:
        db.close()

    def override_get_db():
        db_s = SessionMaker()
        try:
            yield db_s
        finally:
            db_s.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        admin_cookies = {"access_token": _make_auth_cookie(1, "ADMIN")}
        headers = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}

        # 1. Bloqueio financeiro (400) ao excluir usuário ou dojo com FinancialTransaction
        r_fin_user = client.post("/api/users/14/delete", cookies=admin_cookies, headers=headers)
        assert r_fin_user.status_code == 400
        assert "financeiro" in r_fin_user.json()["error"].lower()

        r_fin_dojo = client.post("/api/dojos/102/delete", cookies=admin_cookies, headers=headers)
        assert r_fin_dojo.status_code == 400
        assert "financeiro" in r_fin_dojo.json()["error"].lower()

        # 2. Exclusão de usuário com múltiplas FKs (sem financeiro) -> 200, sem erro 500
        r_del_user = client.post("/api/users/2/delete", cookies=admin_cookies, headers=headers)
        assert r_del_user.status_code == 200
        assert r_del_user.json()["status"] == "success"

        # 3. Exclusão de dojo com sessões (inclusive schedule_id=None), presenças e GuestApprovals -> 200
        r_del_dojo = client.post("/api/dojos/103/delete", cookies=admin_cookies, headers=headers)
        assert r_del_dojo.status_code == 200
        assert r_del_dojo.json()["status"] == "success"

        # 4. Verificar integridade referencial no banco e preservação de registros desvinculados
        db_check = SessionMaker()
        try:
            fk_violations = db_check.execute(text("PRAGMA foreign_key_check")).fetchall()
            assert fk_violations == []
            assert db_check.query(User).filter(User.id == 2).first() is None
            assert db_check.query(Dojo).filter(Dojo.id == 103).first() is None

            # Evento e tarefa permanecem com main_sensei_id / assigned_user_id = None
            ev_after = db_check.query(Event).filter(Event.id == 801).first()
            task_after = db_check.query(EventTask).filter(EventTask.id == 811).first()
            assert ev_after is not None and ev_after.main_sensei_id is None
            assert task_after is not None and task_after.assigned_user_id is None

            # Dojo 101 e aluno 10 preservados com referências desvinculadas
            d1_after = db_check.query(Dojo).filter(Dojo.id == 101).first()
            stu1_after = db_check.query(User).filter(User.id == 10).first()
            assert d1_after is not None and d1_after.responsible_sensei_id is None
            assert stu1_after is not None and stu1_after.supervisor_sensei_id is None
        finally:
            db_check.close()
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_update_event_preserves_tasks_and_external_participants():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    _seed_base_fixture(SessionMaker)

    db = SessionMaker()
    try:
        ev = Event(
            id=901, title="Gasshuku Teste", description="Desc inicial",
            date_time="2026-12-20T09:00", location="Dojo Alfa", main_sensei_id=2, price=50.0
        )
        db.add(ev)
        db.flush()

        # Tarefa 1 concluída (deve preservar is_completed=True) e Tarefa 2 a ser removida
        t1 = EventTask(id=911, event_id=901, assigned_user_id=2, description="Reservar Tatames", due_date="2026-12-18T10:00", is_completed=True)
        t2 = EventTask(id=912, event_id=901, assigned_user_id=2, description="Tarefa Removida", is_completed=False)
        # Externo 1 ausente (is_present=False) e Externo 2 presente (is_present=True)
        ep1 = EventExternalParticipant(id=921, event_id=901, name="Visitante Um", dojo="Dojo Sul", association="ABK", belt_rank="1º Dan", is_present=False)
        ep2 = EventExternalParticipant(id=922, event_id=901, name="Visitante Dois", dojo="Dojo Norte", association="ABK", belt_rank="2º Kyu", is_present=True)
        db.add_all([t1, t2, ep1, ep2])
        db.commit()
    finally:
        db.close()

    def override_get_db():
        db_s = SessionMaker()
        try:
            yield db_s
        finally:
            db_s.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        admin_cookies = {"access_token": _make_auth_cookie(1, "ADMIN")}

        # 1. GET /events deve serializar is_present corretamente no payload do modal
        r_page = client.get("/events", cookies=admin_cookies)
        assert r_page.status_code == 200
        assert '"is_present": false' in r_page.text
        assert '"is_present": true' in r_page.text
        assert "${ep.is_present ? 'checked' : ''}" in r_page.text

        # 2. Edição de evento SEM campos de presença (chamada API parcial) deve preservar is_completed e is_present
        r_upd1 = client.post(
            "/api/events/901/update",
            cookies=admin_cookies,
            follow_redirects=False,
            data={
                "title": "Gasshuku Atualizado",
                "date_time": "2026-12-20T10:00",
                "location": "Dojo Alfa",
                "main_sensei_id": "2",
                "description": "Desc atualizada",
                "price": "60.0",
                "task_ids": ["911", ""],
                "task_descriptions": ["Reservar Tatames VIP", "Nova Tarefa"],
                "task_dates": ["2026-12-18T11:00", ""],
                "task_assigned_ids": ["2", "1"],
                "external_ids": ["921", "922"],
                "external_names": ["Visitante Um", "Visitante Dois Editado"],
                "external_dojos": ["Dojo Sul", "Dojo Norte"],
                "external_associations": ["ABK", "ABK"],
                "external_ranks": ["1º Dan", "1º Kyu"],
            },
        )
        assert r_upd1.status_code == 303

        db_check = SessionMaker()
        try:
            tasks = db_check.query(EventTask).filter(EventTask.event_id == 901).order_by(EventTask.id.asc()).all()
            assert len(tasks) == 2
            assert tasks[0].id == 911
            assert tasks[0].description == "Reservar Tatames VIP"
            assert tasks[0].is_completed is True  # Preservado!
            assert tasks[1].description == "Nova Tarefa"
            assert tasks[1].is_completed is False

            exts = db_check.query(EventExternalParticipant).filter(EventExternalParticipant.event_id == 901).order_by(EventExternalParticipant.id.asc()).all()
            assert len(exts) == 2
            assert exts[0].id == 921 and exts[0].is_present is False  # Preservado!
            assert exts[1].id == 922 and exts[1].is_present is True   # Preservado!
            assert exts[1].name == "Visitante Dois Editado"
        finally:
            db_check.close()

        # 3. Edição via formulário com presences_submitted=1 invertendo presença externa (921 marcado, 922 desmarcado)
        r_upd2 = client.post(
            "/api/events/901/update",
            cookies=admin_cookies,
            follow_redirects=False,
            data={
                "title": "Gasshuku Atualizado",
                "date_time": "2026-12-20T10:00",
                "location": "Dojo Alfa",
                "main_sensei_id": "2",
                "description": "Desc atualizada",
                "price": "60.0",
                "presences_submitted": "1",
                "present_external_ids": ["921"],
                "task_ids": ["911"],
                "task_descriptions": ["Reservar Tatames VIP"],
                "task_dates": ["2026-12-18T11:00"],
                "task_assigned_ids": ["2"],
                "external_ids": ["921", "922"],
                "external_names": ["Visitante Um", "Visitante Dois Editado"],
                "external_dojos": ["Dojo Sul", "Dojo Norte"],
                "external_associations": ["ABK", "ABK"],
                "external_ranks": ["1º Dan", "1º Kyu"],
            },
        )
        assert r_upd2.status_code == 303

        db_check2 = SessionMaker()
        try:
            ep1_after = db_check2.query(EventExternalParticipant).filter(EventExternalParticipant.id == 921).first()
            ep2_after = db_check2.query(EventExternalParticipant).filter(EventExternalParticipant.id == 922).first()
            t1_after = db_check2.query(EventTask).filter(EventTask.id == 911).first()
            assert ep1_after.is_present is True
            assert ep2_after.is_present is False
            assert t1_after.is_completed is True
        finally:
            db_check2.close()
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


if __name__ == "__main__":
    test_schedule_dynamic_week_and_navigation()
    print("[OK] test_schedule_dynamic_week_and_navigation")
    test_schedule_status_scoped_to_displayed_week_and_dojo_ratio()
    print("[OK] test_schedule_status_scoped_to_displayed_week_and_dojo_ratio")
    test_schedule_rbac_sensei_vs_admin()
    print("[OK] test_schedule_rbac_sensei_vs_admin")
    test_create_user_duplicate_email_returns_400()
    print("[OK] test_create_user_duplicate_email_returns_400")
    test_delete_user_and_dojo_fk_safety()
    print("[OK] test_delete_user_and_dojo_fk_safety")
    test_update_event_preserves_tasks_and_external_participants()
    print("[OK] test_update_event_preserves_tasks_and_external_participants")
    print("[SUCCESS] Todos os testes do Bloco 3 passaram com sucesso!")
