"""
DOJOCHO - Testes automatizados da Sprint 1 (v2.7.0):
Perfil de Instrutor nos Dojos (`INSTRUCTOR`) e RBAC granular por dojo.

Todos os testes usam banco SQLite temporário e isolado (`tmp_path`) com `PRAGMA foreign_keys=ON`.
O arquivo `rioaiki.db` de produção nunca é tocado (validado por guard de módulo).
"""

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
from app.main import _ensure_sprint1_schema, app
from app.models import (
    Attendance,
    Classified,
    ClassSchedule,
    ClassSession,
    Dojo,
    DojoInstructor,
    Event,
    EventPresence,
    User,
)
from app.security.auth import create_access_token, hash_password
from app.security.rbac import (
    can_manage_dojo,
    can_moderate_events_and_classifieds,
    get_instructor_dojo_ids,
)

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
            "email": f"u{user_id}@inst.local",
            "name": name,
            "role": role,
            "dojo_id": dojo_id,
        }
    )


class RbacEnv:
    def __init__(self, SessionMaker):
        self.SessionMaker = SessionMaker

    def client(self, role: str, user_id: int, dojo_id=None, name: str = "Teste") -> TestClient:
        c = TestClient(app, raise_server_exceptions=False)
        c.cookies.set("access_token", _make_token(user_id, role, dojo_id, name=name))
        return c

    def admin(self) -> TestClient:
        return self.client("ADMIN", 1, None, "Admin")

    def sensei_alfa(self) -> TestClient:
        return self.client("SENSEI", 2, 101, "Sensei Alfa")

    def sensei_beta(self) -> TestClient:
        return self.client("SENSEI", 3, 102, "Sensei Beta")

    def instructor_multi(self) -> TestClient:
        # Instrutor vinculado aos dojos 101 (Alfa) e 103 (Gama), NÃO ao 102 (Beta)
        return self.client("INSTRUCTOR", 4, 101, "Instrutor Multi")

    def instructor_unlinked(self) -> TestClient:
        return self.client("INSTRUCTOR", 5, None, "Instrutor Sem Dojo")

    def student_alfa(self) -> TestClient:
        return self.client("STUDENT", 10, 101, "Aluno Alfa")

    def session(self):
        return self.SessionMaker()


@pytest.fixture()
def env(tmp_path):
    db_file = tmp_path / "instructor_rbac.db"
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
            User(id=1, name="Admin Master", email="admin@inst.local", role="ADMIN", is_sensei=True, belt_rank="6º Dan", is_active=True, password_hash=_PW_HASH),
            User(id=2, name="Sensei Alfa", email="sensei_a@inst.local", role="SENSEI", is_sensei=True, dojo_id=101, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH),
            User(id=3, name="Sensei Beta", email="sensei_b@inst.local", role="SENSEI", is_sensei=True, dojo_id=102, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH),
            User(id=4, name="Instrutor Multi", email="inst_multi@inst.local", role="INSTRUCTOR", dojo_id=101, belt_rank="2º Dan", is_active=True, password_hash=_PW_HASH),
            User(id=5, name="Instrutor Sem Dojo", email="inst_zero@inst.local", role="INSTRUCTOR", dojo_id=None, belt_rank="1º Dan", is_active=True, password_hash=_PW_HASH),
            User(id=10, name="Aluno Alfa Um", email="aluno_a1@inst.local", role="STUDENT", dojo_id=101, supervisor_sensei_id=2, belt_rank="5º Kyu", is_active=True, password_hash=_PW_HASH),
            User(id=11, name="Aluno Beta Um", email="aluno_b1@inst.local", role="STUDENT", dojo_id=102, supervisor_sensei_id=3, belt_rank="4º Kyu", is_active=True, password_hash=_PW_HASH),
            User(id=12, name="Aluno Gama Um", email="aluno_g1@inst.local", role="STUDENT", dojo_id=103, supervisor_sensei_id=2, belt_rank="3º Kyu", is_active=True, password_hash=_PW_HASH),
        ]
        db.add_all(users)
        db.flush()

        d1.responsible_sensei_id = 2
        d2.responsible_sensei_id = 3
        d3.responsible_sensei_id = 2

        db.add_all([
            DojoInstructor(user_id=4, dojo_id=101),
            DojoInstructor(user_id=4, dojo_id=103),
        ])

        db.add_all([
            ClassSchedule(id=201, dojo_id=101, instructor_sensei_id=4, weekday="Segunda", start_time="19:30", end_time="21:00", title="Aikido Alfa"),
            ClassSchedule(id=202, dojo_id=102, instructor_sensei_id=3, weekday="Quarta", start_time="19:30", end_time="21:00", title="Aikido Beta"),
            ClassSchedule(id=203, dojo_id=103, instructor_sensei_id=4, weekday="Sexta", start_time="19:30", end_time="21:00", title="Aikido Gama"),
        ])

        db.add_all([
            Event(id=301, title="Seminário Dojo Beta", description="Evento exclusivo Beta", date_time="2026-12-20 10:00", location="Dojo Beta", main_sensei_id=3, created_by_user_id=3, dojo_id=102),
            Event(id=302, title="Treinão Dojo Alfa", description="Evento no Dojo Alfa", date_time="2026-12-22 10:00", location="Dojo Alfa", main_sensei_id=2, created_by_user_id=2, dojo_id=101),
        ])
        db.flush()

        db.add(EventPresence(id=401, event_id=302, user_id=10, status="CONFIRMED"))
        db.add(EventPresence(id=402, event_id=301, user_id=11, status="CONFIRMED"))

        db.add(Classified(
            id=501,
            author_id=10,
            title="Kimono Seminovo",
            description="Dogi A2 em ótimo estado",
            category="Dogi/Kimono",
            price=180.0,
            status="PENDING_SENSEI",
        ))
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
        yield RbacEnv(SessionMaker)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


# ===========================================================================
# 1. MIGRACAO IDEMPOTENTE & HELPERS RBAC
# ===========================================================================
class TestMigracaoEHelpers:
    def test_migracao_sprint1_idempotente_preserva_dados(self, tmp_path):
        legacy_db = tmp_path / "legacy_prod.db"
        eng = create_engine(f"sqlite:///{legacy_db}", connect_args={"check_same_thread": False})

        with eng.begin() as conn:
            conn.execute(text("CREATE TABLE dojos (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, address TEXT NOT NULL, city TEXT NOT NULL)"))
            conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, role TEXT NOT NULL)"))
            conn.execute(text("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, description TEXT NOT NULL, date_time TEXT NOT NULL, location TEXT NOT NULL)"))
            conn.execute(text("INSERT INTO dojos (id, name, address, city) VALUES (1, 'Dojo Antigo', 'Rua X', 'Rio')"))
            conn.execute(text("INSERT INTO users (id, name, email, role) VALUES (1, 'Usuario Real', 'real@rioaiki.org', 'STUDENT')"))
            conn.execute(text("INSERT INTO events (id, title, description, date_time, location) VALUES (1, 'Evento Legado', 'Desc', '2026-12-10 10:00', 'Dojo Antigo')"))

        # Executa migração duas vezes para garantir idempotência total
        _ensure_sprint1_schema(eng)
        _ensure_sprint1_schema(eng)

        with eng.connect() as conn:
            tables = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
            assert "dojo_instructors" in tables

            ev_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(events)")).fetchall()}
            assert "created_by_user_id" in ev_cols
            assert "dojo_id" in ev_cols

            assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar() == 1
            assert conn.execute(text("SELECT COUNT(*) FROM dojos")).scalar() == 1
            assert conn.execute(text("SELECT COUNT(*) FROM events")).scalar() == 1
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
        eng.dispose()

    def test_helpers_rbac(self, env):
        s = env.session()
        try:
            assert get_instructor_dojo_ids(s, 4) == [101, 103]
            assert get_instructor_dojo_ids(s, 5) == []

            assert can_manage_dojo(s, {"sub": "1", "role": "ADMIN"}, 102) is True
            assert can_manage_dojo(s, {"sub": "2", "role": "SENSEI", "dojo_id": 101}, 101) is True
            assert can_manage_dojo(s, {"sub": "4", "role": "INSTRUCTOR"}, 101) is True
            assert can_manage_dojo(s, {"sub": "4", "role": "INSTRUCTOR"}, 103) is True
            assert can_manage_dojo(s, {"sub": "4", "role": "INSTRUCTOR"}, 102) is False
            assert can_manage_dojo(s, {"sub": "10", "role": "STUDENT"}, 101) is False

            assert can_moderate_events_and_classifieds({"sub": "1", "role": "ADMIN"}) is True
            assert can_moderate_events_and_classifieds({"sub": "2", "role": "SENSEI"}) is True
            assert can_moderate_events_and_classifieds({"sub": "4", "role": "INSTRUCTOR"}) is True
            assert can_moderate_events_and_classifieds({"sub": "10", "role": "STUDENT"}) is False
            assert can_moderate_events_and_classifieds(None) is False
        finally:
            s.close()


# ===========================================================================
# 2. AULAS (GRADE SEMANAL & DIARIO DE AULAS)
# ===========================================================================
class TestAulasInstructor:
    def test_instrutor_cria_edita_e_registra_presenca_no_dojo_vinculado(self, env):
        c = env.instructor_multi()

        # Criar aula no Dojo Alfa (101) -> 303
        r_create = c.post(
            "/api/schedules/create",
            data={
                "dojo_id": "101",
                "instructor_sensei_id": "4",
                "weekday": "Terça",
                "start_time": "20:00",
                "end_time": "21:30",
                "title": "Bukiwaza",
            },
            follow_redirects=False,
        )
        assert r_create.status_code == 303

        # Editar aula 203 (Dojo Gama 103, também vinculado) -> 303
        r_update = c.post(
            "/api/schedules/203/update",
            data={
                "dojo_id": "103",
                "instructor_sensei_id": "4",
                "weekday": "Sexta",
                "start_time": "19:00",
                "end_time": "20:30",
                "title": "Aikido Gama Atualizado",
            },
            follow_redirects=False,
        )
        assert r_update.status_code == 303

        # Registrar sessão e presença na aula 201 (Dojo Alfa 101) -> 303
        r_sess = c.post(
            "/api/sessions/create-with-attendance",
            data={
                "schedule_id": "201",
                "date": "2026-12-07",
                "notes": "Treino de Ikkyo e Kaiten-nage",
                "status": "REALIZADO",
                "student_ids": ["10"],
            },
            follow_redirects=False,
        )
        assert r_sess.status_code == 303

        s = env.session()
        try:
            assert s.query(ClassSchedule).filter(ClassSchedule.title == "Bukiwaza", ClassSchedule.dojo_id == 101).first() is not None
            assert s.query(ClassSchedule).filter(ClassSchedule.id == 203).first().title == "Aikido Gama Atualizado"
            sess = s.query(ClassSession).filter(ClassSession.schedule_id == 201, ClassSession.date == "2026-12-07").first()
            assert sess is not None
            assert s.query(Attendance).filter(Attendance.session_id == sess.id, Attendance.user_id == 10).first() is not None
            assert s.query(User).filter(User.id == 10).first().total_attendances == 1
        finally:
            s.close()

    def test_instrutor_bloqueado_em_aula_de_dojo_nao_vinculado(self, env):
        c = env.instructor_multi()

        # Criar aula no Dojo Beta (102) -> 403
        r_create = c.post(
            "/api/schedules/create",
            data={
                "dojo_id": "102",
                "instructor_sensei_id": "4",
                "weekday": "Quinta",
                "start_time": "19:00",
                "end_time": "20:00",
                "title": "Invasão Beta",
            },
            follow_redirects=False,
        )
        assert r_create.status_code == 403

        # Editar aula 202 (Dojo Beta 102) -> 403
        r_update = c.post(
            "/api/schedules/202/update",
            data={
                "dojo_id": "102",
                "instructor_sensei_id": "3",
                "weekday": "Quarta",
                "start_time": "18:00",
                "end_time": "19:00",
                "title": "Hack Beta",
            },
            follow_redirects=False,
        )
        assert r_update.status_code == 403

        # Mover aula 201 (Dojo Alfa) para Dojo Beta -> 403
        r_move = c.post(
            "/api/schedules/201/update",
            data={
                "dojo_id": "102",
                "instructor_sensei_id": "4",
                "weekday": "Segunda",
                "start_time": "19:30",
                "end_time": "21:00",
                "title": "Tentativa Move",
            },
            follow_redirects=False,
        )
        assert r_move.status_code == 403

        # Excluir aula 202 (Dojo Beta) -> 403
        assert c.post("/api/schedules/202/delete", follow_redirects=False).status_code == 403

        # Registrar presença na aula 202 (Dojo Beta) -> 403
        r_sess = c.post(
            "/api/sessions/create-with-attendance",
            data={
                "schedule_id": "202",
                "date": "2026-12-09",
                "status": "REALIZADO",
                "student_ids": ["11"],
            },
            follow_redirects=False,
        )
        assert r_sess.status_code == 403


# ===========================================================================
# 3. ALUNOS, DOJOS E PREVENCAO DE ESCALONAMENTO DE PRIVILEGIO
# ===========================================================================
class TestAlunosESegurancaInstructor:
    def test_instrutor_cadastra_e_edita_aluno_no_dojo_vinculado(self, env):
        c = env.instructor_multi()

        r_create = c.post(
            "/api/users/create",
            data={
                "name": "Novo Aluno Gama",
                "email": "novogama@inst.local",
                "role": "STUDENT",
                "belt_rank": "5º Kyu - Amarela",
                "dojo_id": "103",
            },
            follow_redirects=False,
        )
        assert r_create.status_code == 303

        r_edit = c.post(
            "/api/users/10/update",
            data={
                "name": "Aluno Alfa Editado",
                "email": "aluno_a1@inst.local",
                "role": "STUDENT",
                "belt_rank": "4º Kyu - Roxa",
                "dojo_id": "101",
                "total_attendances": "25",
                "is_active": "true",
            },
            follow_redirects=False,
        )
        assert r_edit.status_code == 303

        r_toggle = c.post("/api/users/10/toggle-status?is_active=false", follow_redirects=False)
        assert r_toggle.status_code == 200

        s = env.session()
        try:
            created = s.query(User).filter(User.email == "novogama@inst.local").first()
            assert created is not None
            assert created.role == "STUDENT"
            assert created.dojo_id == 103

            edited = s.query(User).filter(User.id == 10).first()
            assert edited.name == "Aluno Alfa Editado"
            assert edited.belt_rank == "4º Kyu - Roxa"
            assert edited.is_active is False
        finally:
            s.close()

    def test_instrutor_bloqueado_outro_dojo_e_contas_privilegiadas(self, env):
        c = env.instructor_multi()

        # Editar aluno de outro dojo (Dojo Beta, id 11) -> 403
        r_other_stu = c.post(
            "/api/users/11/update",
            data={
                "name": "Hack Beta",
                "email": "aluno_b1@inst.local",
                "role": "STUDENT",
                "belt_rank": "1º Dan",
                "dojo_id": "102",
            },
            follow_redirects=False,
        )
        assert r_other_stu.status_code == 403

        # Cadastrar aluno em dojo não vinculado (102) -> 403
        r_create_other = c.post(
            "/api/users/create",
            data={"name": "Invasor", "email": "inv@inst.local", "role": "STUDENT", "dojo_id": "102"},
            follow_redirects=False,
        )
        assert r_create_other.status_code == 403

        # Mover aluno próprio (10) para dojo não vinculado (102) -> 403
        r_move_stu = c.post(
            "/api/users/10/update",
            data={"name": "Aluno Alfa", "email": "aluno_a1@inst.local", "role": "STUDENT", "dojo_id": "102"},
            follow_redirects=False,
        )
        assert r_move_stu.status_code == 403

        # Editar dados ou senha de ADMIN (1) ou SENSEI (2, 3) -> 403
        for uid, em, target_role in [(1, "admin@inst.local", "ADMIN"), (2, "sensei_a@inst.local", "SENSEI"), (3, "sensei_b@inst.local", "SENSEI")]:
            r_priv = c.post(
                f"/api/users/{uid}/update",
                data={"name": "Hackeado", "email": em, "role": target_role, "new_password": "hacked_password"},
                follow_redirects=False,
            )
            assert r_priv.status_code == 403

        # Escalonamento: promover a si mesmo ou aluno para ADMIN / SENSEI -> 403
        for promo in ("ADMIN", "SENSEI"):
            assert c.post(
                "/api/users/4/update",
                data={"name": "Instrutor Multi", "email": "inst_multi@inst.local", "role": promo},
                follow_redirects=False,
            ).status_code == 403
            assert c.post(
                "/api/users/10/update",
                data={"name": "Aluno Alfa", "email": "aluno_a1@inst.local", "role": promo, "dojo_id": "101"},
                follow_redirects=False,
            ).status_code == 403
            assert c.post(
                "/api/users/create",
                data={"name": "Novo", "email": f"{promo.lower()}@inst.local", "role": promo, "dojo_id": "101"},
                follow_redirects=False,
            ).status_code == 403

        # Excluir usuários ou dojos, ou criar dojo -> 403
        assert c.post("/api/users/10/delete", follow_redirects=False).status_code == 403
        assert c.post("/api/users/2/delete", follow_redirects=False).status_code == 403
        assert c.post("/api/dojos/create", data={"name": "Novo", "address": "Rua X"}, follow_redirects=False).status_code == 403
        assert c.post("/api/dojos/101/delete", follow_redirects=False).status_code == 403
        assert c.post("/api/dojos/102/update", data={"name": "Hack", "address": "Rua X", "city": "Rio"}, follow_redirects=False).status_code == 403

        # Editar dojo vinculado (101) é permitido -> 200 JSON
        r_dojo_ok = c.post(
            "/api/dojos/101/update",
            data={"name": "Dojo Alfa", "address": "Rua A, 10", "city": "Rio de Janeiro", "description": "Tatame novo"},
            headers={"Accept": "application/json"},
            follow_redirects=False,
        )
        assert r_dojo_ok.status_code == 200

        # Confirma integridade dos usuários privilegiados no banco
        s = env.session()
        try:
            assert s.query(User).filter(User.id == 1).first().name == "Admin Master"
            assert s.query(User).filter(User.id == 2).first().name == "Sensei Alfa"
            assert s.query(User).filter(User.id == 4).first().role == "INSTRUCTOR"
            assert s.query(User).filter(User.id == 10).first().role == "STUDENT"
        finally:
            s.close()


# ===========================================================================
# 4. EVENTOS, CLASSIFICADOS & BLOQUEIO FINANCEIRO
# ===========================================================================
class TestEventosClassificadosFinanceiro:
    def test_instrutor_cria_edita_evento_e_gerencia_presencas(self, env):
        c = env.instructor_multi()

        # Criar evento -> 303
        r_ev = c.post(
            "/api/events/create",
            data={
                "title": "Workshop Ukemi",
                "date_time": "2026-12-28T19:00",
                "location": "Dojo Alfa",
                "dojo_id": "101",
                "description": "Prática de quedas",
                "price": "0",
            },
            follow_redirects=False,
        )
        assert r_ev.status_code == 303

        s = env.session()
        try:
            ev = s.query(Event).filter(Event.title == "Workshop Ukemi").first()
            assert ev is not None
            assert ev.created_by_user_id == 4
            assert ev.dojo_id == 101
            ev_id = ev.id
        finally:
            s.close()

        # Editar evento criado por ele + aprovar/confirmar presença -> 303
        r_upd = c.post(
            f"/api/events/{ev_id}/update",
            data={
                "title": "Workshop Ukemi Avançado",
                "date_time": "2026-12-28T19:30",
                "location": "Dojo Alfa",
                "dojo_id": "101",
                "description": "Prática intensa",
                "price": "20.0",
                "presences_submitted": "1",
                "present_user_ids": ["10"],
            },
            follow_redirects=False,
        )
        assert r_upd.status_code == 303

        # Ver inscritos confirmados -> 200 OK
        assert c.get(f"/api/events/{ev_id}/attendees").status_code == 200

        # Gerenciar presenças do evento 302 (vinculado ao Dojo Alfa 101) -> 303
        r_rm_ok = c.post("/api/events/302/presences/401/remove", follow_redirects=False)
        assert r_rm_ok.status_code == 303

        # Tentar editar/excluir ou remover presença do evento 301 (Dojo Beta 102, não vinculado) -> 403
        assert c.post(
            "/api/events/301/update",
            data={"title": "Hack", "date_time": "2026-12-20T10:00", "location": "Dojo Beta", "description": "X"},
            follow_redirects=False,
        ).status_code == 403
        assert c.post("/api/events/301/delete", follow_redirects=False).status_code == 403
        assert c.post("/api/events/301/presences/402/remove", follow_redirects=False).status_code == 403

    def test_instrutor_cria_anuncio_e_modera_classificado_pendente(self, env):
        c = env.instructor_multi()

        # Criar anúncio como instrutor (publica direto como APPROVED) -> 303
        r_create = c.post(
            "/api/classifieds/create",
            data={
                "title": "Bokken Carvalho Branco",
                "category": "Armas (Bokken/Jo/Tanto)",
                "price": "120.0",
                "description": "Novo, nunca usado",
            },
            follow_redirects=False,
        )
        assert r_create.status_code == 303

        # Aprovar classificado pendente 501 -> 200 OK
        r_approve = c.post("/api/classifieds/501/status", data={"status": "APPROVED"}, follow_redirects=False)
        assert r_approve.status_code == 200
        assert r_approve.json()["classified_status"] == "APPROVED"

        # Reprovar com justificativa -> 200 OK
        r_reject = c.post(
            "/api/classifieds/501/status",
            data={"status": "REJECTED", "rejection_reason": "Faltou informar o tamanho."},
            follow_redirects=False,
        )
        assert r_reject.status_code == 200
        assert r_reject.json()["classified_status"] == "REJECTED"

        s = env.session()
        try:
            created = s.query(Classified).filter(Classified.title == "Bokken Carvalho Branco").first()
            assert created is not None
            assert created.status == "APPROVED"
        finally:
            s.close()

    def test_instrutor_bloqueado_no_financeiro(self, env):
        c = env.instructor_multi()
        r_page = c.get("/financial", follow_redirects=False)
        assert r_page.status_code == 303
        r_api = c.post(
            "/api/financial/create",
            data={"description": "Teste", "amount": "100", "due_date": "2026-12-10", "dojo_id": "101"},
            follow_redirects=False,
        )
        assert r_api.status_code == 403


# ===========================================================================
# 5. GESTAO DE VINCULOS & INTERFACE FILTRADA
# ===========================================================================
class TestGestaoVinculosEUI:
    def test_admin_e_sensei_gerenciam_vinculos_multiplos_de_instrutor(self, env):
        admin = env.admin()

        # Admin promove Aluno Gama (12) para INSTRUCTOR vinculado aos dojos 101 e 103
        r_promo = admin.post(
            "/api/users/12/update",
            data={
                "name": "Aluno Gama Promovido",
                "email": "aluno_g1@inst.local",
                "role": "INSTRUCTOR",
                "belt_rank": "1º Dan - Preta",
                "dojo_id": "103",
                "instructor_links_submitted": "1",
                "instructor_dojo_ids": ["101", "103"],
            },
            follow_redirects=False,
        )
        assert r_promo.status_code == 303

        s = env.session()
        try:
            assert get_instructor_dojo_ids(s, 12) == [101, 103]
            u12 = s.query(User).filter(User.id == 12).first()
            assert u12.role == "INSTRUCTOR"
            assert u12.dojo_id in (101, 103)
        finally:
            s.close()

        # Sensei Alfa (responsável pelo 101) vincula Instrutor Sem Dojo (5) ao Dojo Alfa (101)
        sensei_a = env.sensei_alfa()
        r_dojo_upd = sensei_a.post(
            "/api/dojos/101/update",
            data={
                "name": "Dojo Alfa",
                "address": "Rua A, 10",
                "city": "Rio de Janeiro",
                "responsible_sensei_id": "2",
                "instructor_links_submitted": "1",
                "instructor_user_ids": ["4", "5"],
            },
            headers={"Accept": "application/json"},
            follow_redirects=False,
        )
        assert r_dojo_upd.status_code == 200

        s = env.session()
        try:
            assert 101 in get_instructor_dojo_ids(s, 5)
            assert s.query(User).filter(User.id == 5).first().dojo_id == 101
        finally:
            s.close()

    def test_interface_instrutor_filtra_dojos_alunos_e_menus(self, env):
        c = env.instructor_multi()

        r_mgmt = c.get("/management")
        assert r_mgmt.status_code == 200
        html_mgmt = r_mgmt.text
        assert "Dojo Alfa" in html_mgmt
        assert "Dojo Gama" in html_mgmt
        assert "Dojo Beta" not in html_mgmt
        assert "Aluno Alfa Um" in html_mgmt
        assert "Aluno Gama Um" in html_mgmt
        assert "Aluno Beta Um" not in html_mgmt
        assert "Criar Dojo" not in html_mgmt
        assert "Financeiro" not in html_mgmt

        r_sched = c.get("/schedule")
        assert r_sched.status_code == 200
        html_sched = r_sched.text
        # Visualização global: todas as aulas de todos os dojos ficam visíveis na grade
        assert "Aikido Alfa" in html_sched
        assert "Aikido Gama" in html_sched
        assert "Aikido Beta" in html_sched

        # Apenas cards dos dojos vinculados (201/101 e 203/103) possuem chamada e edição; card 202 (102) é somente leitura
        assert "openSessionModal(201," in html_sched
        assert "openEditScheduleModal(201," in html_sched
        assert "openSessionModal(203," in html_sched
        assert "openEditScheduleModal(203," in html_sched
        assert "openSessionModal(202," not in html_sched
        assert "openEditScheduleModal(202," not in html_sched

        # Seletor de dojo do modal "+ Novo Horário" exibe apenas dojos vinculados (101 e 103, sem 102)
        select_match = re.search(r'<select[^>]*id="new-schedule-dojo-select"[^>]*>(.*?)</select>', html_sched, re.S)
        assert select_match is not None
        select_html = select_match.group(1)
        assert 'value="101"' in select_html
        assert 'value="103"' in select_html
        assert 'value="102"' not in select_html

    def test_grade_e_diario_visualizacao_global_e_escrita_restrita_sensei_e_instrutor(self, env):
        # 1. SENSEI Beta (vinculado apenas ao Dojo Beta 102) vê todas as aulas de todos os dojos
        sensei_b = env.sensei_beta()
        r_sb = sensei_b.get("/schedule")
        assert r_sb.status_code == 200
        html_sb = r_sb.text
        assert "Aikido Alfa" in html_sb
        assert "Aikido Beta" in html_sb
        assert "Aikido Gama" in html_sb

        # Para SENSEI Beta, apenas card 202 (Dojo 102) tem edição/chamada; 201 (101) e 203 (103) são somente leitura
        assert "openSessionModal(202," in html_sb
        assert "openEditScheduleModal(202," in html_sb
        assert "openSessionModal(201," not in html_sb
        assert "openEditScheduleModal(201," not in html_sb
        assert "openSessionModal(203," not in html_sb
        assert "openEditScheduleModal(203," not in html_sb

        select_sb = re.search(r'<select[^>]*id="new-schedule-dojo-select"[^>]*>(.*?)</select>', html_sb, re.S)
        assert select_sb is not None
        assert 'value="102"' in select_sb.group(1)
        assert 'value="101"' not in select_sb.group(1)
        assert 'value="103"' not in select_sb.group(1)

        # SENSEI Beta consegue lançar chamada e editar horário no Dojo Beta (102) -> 200 (após redirect)
        r_sb_ok = sensei_b.post(
            "/api/sessions/create-with-attendance",
            data={"schedule_id": "202", "date": "2026-12-09", "notes": "Treino Beta", "status": "REALIZADO", "student_ids": ["11"]},
            follow_redirects=True,
        )
        assert r_sb_ok.status_code == 200

        # SENSEI Beta recebe 403 Forbidden ao tentar criar, editar, excluir ou lançar chamada em dojo não vinculado (101)
        assert sensei_b.post(
            "/api/schedules/create",
            data={"dojo_id": "101", "instructor_sensei_id": "3", "weekday": "Terça", "start_time": "19:00", "end_time": "20:00", "title": "Invasão"},
            follow_redirects=False,
        ).status_code == 403
        assert sensei_b.post(
            "/api/schedules/201/update",
            data={"dojo_id": "101", "instructor_sensei_id": "3", "weekday": "Segunda", "start_time": "19:30", "end_time": "21:00", "title": "Hack"},
            follow_redirects=False,
        ).status_code == 403
        assert sensei_b.post("/api/schedules/201/delete", follow_redirects=False).status_code == 403
        assert sensei_b.post(
            "/api/sessions/create-with-attendance",
            data={"schedule_id": "201", "date": "2026-12-07", "status": "REALIZADO", "student_ids": ["10"]},
            follow_redirects=False,
        ).status_code == 403

        # 2. INSTRUCTOR (vinculado a 101 e 103) recebe 200 (após redirect) no dojo vinculado e 403 no 102
        inst = env.instructor_multi()
        r_inst_sched = inst.get("/schedule")
        assert r_inst_sched.status_code == 200
        assert "const SCHEDULE_IS_ADMIN = false;" in r_inst_sched.text
        assert "const ALLOWED_DOJO_IDS = new Set(" in r_inst_sched.text
        assert "if (!SCHEDULE_IS_ADMIN && !ALLOWED_DOJO_IDS.has(String(dojoId)))" in r_inst_sched.text

        assert inst.post(
            "/api/sessions/create-with-attendance",
            data={"schedule_id": "201", "date": "2026-12-08", "notes": "Treino Alfa", "status": "REALIZADO", "student_ids": ["10"]},
            follow_redirects=True,
        ).status_code == 200
        for forbidden_status in ("REALIZADO", "CANCELADO", "PENDENTE"):
            assert inst.post(
                "/api/sessions/create-with-attendance",
                data={"schedule_id": "202", "date": "2026-12-09", "status": forbidden_status, "student_ids": ["11"]},
                follow_redirects=False,
            ).status_code == 403

        # 3. ADMIN vê e pode editar/lançar chamada em todos os dojos
        admin = env.admin()
        r_adm = admin.get("/schedule")
        assert r_adm.status_code == 200
        assert "openSessionModal(201," in r_adm.text
        assert "openSessionModal(202," in r_adm.text
        assert "openSessionModal(203," in r_adm.text
        assert admin.post(
            "/api/sessions/create-with-attendance",
            data={"schedule_id": "202", "date": "2026-12-10", "status": "REALIZADO", "student_ids": ["11"]},
            follow_redirects=True,
        ).status_code == 200
