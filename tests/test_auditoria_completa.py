"""
DOJOCHO - Bateria completa de testes de auditoria (P0/P1, seguranca, RBAC e CRUD).

Todos os testes usam um banco SQLite TEMPORARIO e ISOLADO (tmp_path) com PRAGMA foreign_keys=ON,
injetado via dependency_overrides[get_db]. O rioaiki.db de producao NUNCA e usado
(um guard de modulo confere que seu tamanho/mtime nao mudaram durante a execucao).

Execucao: python -m pytest tests/test_auditoria_completa.py -v
"""

import datetime
import os
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.models import (
    Attendance,
    Classified,
    ClassSchedule,
    ClassSession,
    Dojo,
    Event,
    EventExternalParticipant,
    EventPresence,
    EventTask,
    FinancialTransaction,
    GuestApproval,
    User,
)
from app.routes import schedule as schedule_module
from app.security.auth import create_access_token, hash_password

PROD_DB = ROOT_DIR / "rioaiki.db"
# Hash unico reutilizado (bcrypt com custo 12 e lento): evita hash por usuario em cada fixture
_PW_HASH = hash_password("secret123")

SECRET_A = "ALERGIA-ALFA-VISIVEL"
SECRET_B = "ALERGIA-BETA-SECRETA"
SECRET_SENSEI_B = "SENSEI-BETA-SECRETO"


# ---------------------------------------------------------------------------
# Guard: nunca tocar o banco de producao
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module", autouse=True)
def _guard_prod_db_untouched():
    before = (PROD_DB.stat().st_size, PROD_DB.stat().st_mtime_ns) if PROD_DB.exists() else None
    yield
    after = (PROD_DB.stat().st_size, PROD_DB.stat().st_mtime_ns) if PROD_DB.exists() else None
    assert before == after, "rioaiki.db de producao foi modificado pela suite de testes!"


# ---------------------------------------------------------------------------
# Fixture: banco isolado + clientes por perfil
# ---------------------------------------------------------------------------
def _token(user_id: int, role: str, dojo_id=None) -> str:
    return create_access_token(
        {
            "sub": str(user_id),
            "email": f"u{user_id}@test.local",
            "name": f"User {user_id}",
            "role": role,
            "dojo_id": dojo_id,
        }
    )


def _seed(SessionMaker):
    db = SessionMaker()
    try:
        d1 = Dojo(id=101, name="Dojo Alfa", address="Rua A, 1", city="Rio de Janeiro")
        d2 = Dojo(id=102, name="Dojo Beta", address="Rua B, 2", city="Rio de Janeiro")
        d3 = Dojo(id=103, name="Dojo Vazio", address="Rua C, 3", city="Rio de Janeiro")
        db.add_all([d1, d2, d3])
        db.flush()

        def mk(uid, name, role, dojo, **kw):
            return User(
                id=uid, name=name, email=f"{kw.pop('email_prefix', name.lower().replace(' ', ''))}@test.local",
                role=role, dojo_id=dojo, belt_rank=kw.pop("belt_rank", "5º Kyu"),
                is_active=kw.pop("is_active", True), password_hash=_PW_HASH, **kw
            )

        users = [
            mk(1, "Admin", "ADMIN", None, belt_rank="3º Dan"),
            mk(2, "Sensei Alfa", "SENSEI", 101, belt_rank="4º Dan", is_sensei=True),
            mk(3, "Sensei Beta", "SENSEI", 102, belt_rank="4º Dan", is_sensei=True,
               medical_notes=SECRET_SENSEI_B),
            mk(10, "Aluno A1", "STUDENT", 101, supervisor_sensei_id=2, medical_notes=SECRET_A),
            mk(11, "Aluno A2", "STUDENT", 101, supervisor_sensei_id=2),
            mk(12, "Aluno A Inativo", "STUDENT", 101, supervisor_sensei_id=2, is_active=False),
            mk(13, "Aluno B1", "STUDENT", 102, supervisor_sensei_id=3, medical_notes=SECRET_B),
            mk(14, "Aluno B2", "STUDENT", 102, supervisor_sensei_id=3),
            mk(15, "Aluno B3", "STUDENT", 102, supervisor_sensei_id=3),
        ]
        db.add_all(users)
        db.flush()

        d1.responsible_sensei_id = 2
        d2.responsible_sensei_id = 3
        d3.responsible_sensei_id = 1

        db.add_all(
            [
                ClassSchedule(id=201, dojo_id=101, instructor_sensei_id=2, weekday="Segunda",
                              start_time="19:30", end_time="21:00", title="Aikido Alfa"),
                ClassSchedule(id=202, dojo_id=102, instructor_sensei_id=3, weekday="Quarta",
                              start_time="18:00", end_time="19:00", title="Aikido Beta"),
                ClassSchedule(id=203, dojo_id=103, instructor_sensei_id=1, weekday="Sexta",
                              start_time="18:00", end_time="19:00", title="Aikido Vazio"),
            ]
        )
        db.add_all(
            [
                FinancialTransaction(id=1001, description="TX-ALFA-UNICA", amount=100.0, type="RECEITA",
                                     category="Mensalidade", dojo_id=101, user_id=10,
                                     due_date="2026-12-10", status="PENDING"),
                FinancialTransaction(id=1002, description="TX-BETA-UNICA", amount=200.0, type="RECEITA",
                                     category="Mensalidade", dojo_id=102, user_id=13,
                                     due_date="2026-12-10", status="PENDING"),
                FinancialTransaction(id=1003, description="TX-BETA-DESPESA", amount=50.0, type="DESPESA",
                                     category="Aluguel", dojo_id=102, user_id=None,
                                     due_date="2026-12-05", status="PAID"),
            ]
        )
        db.commit()
    finally:
        db.close()


class Env:
    def __init__(self, SessionMaker):
        self.SessionMaker = SessionMaker
        self._clients = []

    def client(self, role=None, user_id=None, dojo_id=None) -> TestClient:
        c = TestClient(app, raise_server_exceptions=False)
        if role:
            c.cookies.set("access_token", _token(user_id, role, dojo_id))
        self._clients.append(c)
        return c

    # perfis prontos
    def anon(self):
        return self.client()

    def admin(self):
        return self.client("ADMIN", 1)

    def sensei_a(self):
        return self.client("SENSEI", 2, 101)

    def sensei_b(self):
        return self.client("SENSEI", 3, 102)

    def student_a(self):
        return self.client("STUDENT", 10, 101)

    def student_b(self):
        return self.client("STUDENT", 13, 102)

    def session(self):
        return self.SessionMaker()


@pytest.fixture()
def env(tmp_path):
    db_file = tmp_path / "isolado_auditoria.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    _seed(SessionMaker)

    def _override_get_db():
        s = SessionMaker()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db

    # Garante que o PRAGMA foreign_keys esta realmente ativo no banco de teste
    chk = SessionMaker()
    try:
        assert chk.execute(text("PRAGMA foreign_keys")).scalar() == 1
    finally:
        chk.close()

    try:
        yield Env(SessionMaker)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _fk_violations(env: Env):
    s = env.session()
    try:
        return s.execute(text("PRAGMA foreign_key_check")).fetchall()
    finally:
        s.close()


def _user_form(name="Novo Aluno", email="novo@test.local", role="STUDENT", dojo_id=None, **extra):
    data = {"name": name, "email": email, "role": role}
    if dojo_id is not None:
        data["dojo_id"] = str(dojo_id)
    data.update(extra)
    return data


def _update_form(user: dict, **override):
    data = {"name": user["name"], "email": user["email"], "role": user["role"], "belt_rank": user.get("belt", "5º Kyu")}
    data.update(override)
    return data


# ===========================================================================
# 1. SEGURANCA & RBAC (P0)
# ===========================================================================
class TestEscalacaoDePrivilegio:
    @pytest.mark.parametrize("novo_role", ["ADMIN", "SENSEI"])
    def test_student_nao_altera_proprio_role(self, env, novo_role):
        c = env.student_a()
        r = c.post(
            "/api/users/10/update",
            data=_update_form({"name": "Aluno A1", "email": "alunoa1@test.local", "role": "STUDENT"}, role=novo_role),
            follow_redirects=False,
        )
        assert r.status_code == 403
        s = env.session()
        try:
            assert s.query(User).filter(User.id == 10).first().role == "STUDENT"
        finally:
            s.close()

    def test_student_edita_proprio_perfil_sem_alterar_campos_administrativos(self, env):
        c = env.student_a()
        r = c.post(
            "/api/users/10/update",
            data=_update_form(
                {"name": "Aluno A1 Renomeado", "email": "alunoa1@test.local", "role": "STUDENT"},
                belt_rank="3º Dan", dojo_id="102", total_attendances="9999", is_active="false",
            ),
            follow_redirects=False,
        )
        assert r.status_code == 303
        s = env.session()
        try:
            u = s.query(User).filter(User.id == 10).first()
            assert u.name == "Aluno A1 Renomeado"
            assert u.role == "STUDENT"
            assert u.belt_rank == "5º Kyu"
            assert u.dojo_id == 101
            assert (u.total_attendances or 0) == 0
            assert u.is_active is True
        finally:
            s.close()

    def test_student_nao_edita_outro_usuario(self, env):
        r = env.student_a().post(
            "/api/users/13/update",
            data=_update_form({"name": "Hack", "email": "b1@test.local", "role": "STUDENT"}),
            follow_redirects=False,
        )
        assert r.status_code == 403

    @pytest.mark.parametrize(
        "method,url",
        [
            ("post", "/api/users/create"),
            ("post", "/api/dojos/create"),
            ("post", "/api/financial/create"),
            ("post", "/api/schedules/create"),
            ("post", "/api/users/11/approve-exam"),
            ("post", "/api/financial/1001/delete"),
            ("post", "/api/financial/generate-monthly-fees"),
        ],
    )
    def test_student_bloqueado_em_endpoints_privilegiados(self, env, method, url):
        data = {
            "/api/users/create": {"name": "X", "email": "x@x.com"},
            "/api/dojos/create": {"name": "X", "address": "Rua"},
            "/api/financial/create": {"description": "X", "amount": "1", "due_date": "2026-12-10", "dojo_id": "101"},
            "/api/schedules/create": {"dojo_id": "101", "instructor_sensei_id": "2", "weekday": "Terça",
                                      "start_time": "19:00", "end_time": "20:00", "title": "X"},
        }.get(url, {})
        r = getattr(env.student_a(), method)(url, data=data, follow_redirects=False)
        assert r.status_code == 403

    def test_sensei_nao_promove_nem_cria_privilegiados(self, env):
        c = env.sensei_a()
        # Criar ADMIN/SENSEI -> 403
        for role in ("ADMIN", "SENSEI"):
            r = c.post("/api/users/create", data=_user_form(email=f"{role}@x.com", role=role, dojo_id=101),
                       follow_redirects=False)
            assert r.status_code == 403
        # Promover aluno do proprio dojo: role permanece STUDENT
        r = c.post(
            "/api/users/11/update",
            data=_update_form({"name": "Aluno A2", "email": "alunoa2@test.local", "role": "STUDENT"}, role="ADMIN"),
            follow_redirects=False,
        )
        assert r.status_code in (303, 403)
        s = env.session()
        try:
            assert s.query(User).filter(User.id == 11).first().role == "STUDENT"
        finally:
            s.close()


class TestEndpointsPublicosEImportacao:
    def test_nenhuma_rota_de_importacao_ou_seed_registrada(self):
        paths = [getattr(r, "path", "") for r in app.routes]
        offenders = [p for p in paths if "import" in p.lower() or "seed" in p.lower()]
        assert offenders == []

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_importacao_sem_autenticacao_retorna_401(self, env, method):
        r = getattr(env.anon(), method)("/api/import/faixa-preta", follow_redirects=False)
        assert r.status_code == 401

    @pytest.mark.parametrize("perfil", ["student_a", "sensei_a"])
    @pytest.mark.parametrize("method", ["get", "post"])
    def test_importacao_com_student_ou_sensei_bloqueada(self, env, perfil, method):
        r = getattr(getattr(env, perfil)(), method)("/api/import/faixa-preta", follow_redirects=False)
        assert r.status_code in (401, 403, 404)

    @pytest.mark.parametrize(
        "method,url",
        [
            ("post", "/api/users/create"),
            ("post", "/api/users/10/update"),
            ("post", "/api/users/10/delete"),
            ("post", "/api/users/10/approve-exam"),
            ("get", "/api/users/10/attendances"),
            ("post", "/api/dojos/create"),
            ("post", "/api/dojos/101/delete"),
            ("post", "/api/schedules/create"),
            ("post", "/api/schedules/201/delete"),
            ("post", "/api/financial/create"),
            ("post", "/api/financial/1001/delete"),
            ("post", "/api/financial/generate-monthly-fees"),
            ("post", "/api/events/create"),
            ("post", "/api/classifieds/create"),
            ("get", "/api/dashboard/chart-data"),
        ],
    )
    def test_apis_sem_autenticacao_retornam_401(self, env, method, url):
        r = getattr(env.anon(), method)(url, follow_redirects=False)
        assert r.status_code == 401

    @pytest.mark.parametrize("url", ["/", "/management", "/schedule", "/financial", "/events", "/classifieds"])
    def test_paginas_sem_autenticacao_redirecionam_para_login(self, env, url):
        r = env.anon().get(url, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"].endswith("/login")


class TestIDORPresencas:
    def test_matriz_de_acesso_ao_historico_de_presencas(self, env):
        # student ve apenas a si mesmo
        assert env.student_a().get("/api/users/10/attendances").status_code == 200
        assert env.student_a().get("/api/users/13/attendances").status_code == 403
        assert env.student_a().get("/api/users/11/attendances").status_code == 403
        # sensei ve apenas alunos do proprio dojo
        assert env.sensei_a().get("/api/users/10/attendances").status_code == 200
        assert env.sensei_a().get("/api/users/13/attendances").status_code == 403
        assert env.sensei_b().get("/api/users/10/attendances").status_code == 403
        # admin ve todos
        assert env.admin().get("/api/users/10/attendances").status_code == 200
        assert env.admin().get("/api/users/13/attendances").status_code == 200


# ===========================================================================
# 2. ISOLAMENTO ENTRE DOJOS (SENSEI A x DOJO B)
# ===========================================================================
class TestIsolamentoEntreDojos:
    def test_sensei_nao_cria_usuario_em_outro_dojo(self, env):
        c = env.sensei_a()
        r = c.post("/api/users/create", data=_user_form(email="invasor@test.local", dojo_id=102),
                   follow_redirects=False)
        assert r.status_code == 403
        r_ok = c.post("/api/users/create", data=_user_form(email="legitimo@test.local", dojo_id=101),
                      follow_redirects=False)
        assert r_ok.status_code == 303
        s = env.session()
        try:
            assert s.query(User).filter(User.email == "invasor@test.local").first() is None
            assert s.query(User).filter(User.email == "legitimo@test.local").first() is not None
        finally:
            s.close()

    def test_sensei_nao_edita_nem_move_aluno_para_outro_dojo(self, env):
        c = env.sensei_a()
        # editar aluno do Dojo B
        r = c.post("/api/users/13/update",
                   data=_update_form({"name": "Aluno B1 Hack", "email": "b1@test.local", "role": "STUDENT"}),
                   follow_redirects=False)
        assert r.status_code == 403
        # mover aluno proprio (10) para Dojo B
        r2 = c.post("/api/users/10/update",
                    data=_update_form({"name": "Aluno A1", "email": "alunoa1@test.local", "role": "STUDENT"},
                                      dojo_id="102"),
                    follow_redirects=False)
        assert r2.status_code == 403
        s = env.session()
        try:
            assert s.query(User).filter(User.id == 13).first().name == "Aluno B1"
            assert s.query(User).filter(User.id == 10).first().dojo_id == 101
        finally:
            s.close()

    def test_sensei_nao_exclui_nem_inativa_aluno_de_outro_dojo(self, env):
        c = env.sensei_a()
        assert c.post("/api/users/14/delete", follow_redirects=False).status_code == 403
        assert c.post("/api/users/14/toggle-status", data={"is_active": "false"}).status_code == 403
        s = env.session()
        try:
            u = s.query(User).filter(User.id == 14).first()
            assert u is not None and u.is_active is True
        finally:
            s.close()

    def test_sensei_nao_aprova_exame_de_aluno_de_outro_dojo_nem_de_si_mesmo(self, env):
        c = env.sensei_a()
        assert c.post("/api/users/13/approve-exam").status_code == 403
        assert c.post("/api/users/2/approve-exam").status_code == 403  # auto-aprovacao
        assert c.post("/api/users/11/approve-exam").status_code == 200  # aluno proprio
        s = env.session()
        try:
            assert s.query(User).filter(User.id == 13).first().belt_rank == "5º Kyu"
        finally:
            s.close()
        assert env.admin().post("/api/users/13/approve-exam").status_code == 200

    def test_sensei_nao_edita_nem_exclui_dojo_de_outro(self, env):
        c = env.sensei_a()
        r = c.post("/api/dojos/102/update", data={"name": "Hack", "address": "Rua X"}, follow_redirects=False)
        assert r.status_code == 403
        assert c.post("/api/dojos/102/delete").status_code == 403
        s = env.session()
        try:
            assert s.query(Dojo).filter(Dojo.id == 102).first().name == "Dojo Beta"
        finally:
            s.close()
        # No proprio dojo pode editar
        r_ok = c.post("/api/dojos/101/update", data={"name": "Dojo Alfa 2", "address": "Rua A, 1"},
                      follow_redirects=False)
        assert r_ok.status_code in (200, 303)

    def test_sensei_nao_gerencia_horarios_de_outro_dojo(self, env):
        c = env.sensei_a()
        base = {"instructor_sensei_id": "3", "weekday": "Terça", "start_time": "19:00", "end_time": "20:00",
                "title": "Invasao"}
        assert c.post("/api/schedules/create", data={**base, "dojo_id": "102"}, follow_redirects=False).status_code == 403
        assert c.post("/api/schedules/202/update", data={**base, "dojo_id": "102"}, follow_redirects=False).status_code == 403
        # nao pode mover o proprio horario para o dojo B
        assert c.post("/api/schedules/201/update", data={**base, "dojo_id": "102", "instructor_sensei_id": "2"},
                      follow_redirects=False).status_code == 403
        assert c.post("/api/schedules/202/delete", follow_redirects=False).status_code == 403
        # no proprio dojo pode
        assert c.post("/api/schedules/create", data={**base, "dojo_id": "101", "instructor_sensei_id": "2"},
                      follow_redirects=False).status_code == 303
        # admin pode em qualquer dojo
        assert env.admin().post("/api/schedules/create", data={**base, "dojo_id": "102"},
                                follow_redirects=False).status_code == 303

    def test_sensei_nao_registra_aula_em_horario_de_outro_dojo(self, env):
        c = env.sensei_a()
        today = datetime.date.today().isoformat()
        r = c.post("/api/sessions/create-with-attendance",
                   data={"schedule_id": "202", "date": today, "student_ids": ["13"]}, follow_redirects=False)
        assert r.status_code == 403
        s = env.session()
        try:
            assert s.query(ClassSession).filter(ClassSession.schedule_id == 202).count() == 0
            assert s.query(User).filter(User.id == 13).first().total_attendances in (0, None)
        finally:
            s.close()
        r_ok = c.post("/api/sessions/create-with-attendance",
                      data={"schedule_id": "201", "date": today, "student_ids": ["10"]}, follow_redirects=False)
        assert r_ok.status_code == 303

    def test_pagina_de_gestao_nao_vaza_dados_de_saude_de_outro_dojo(self, env):
        page_a = env.sensei_a().get("/management")
        assert page_a.status_code == 200
        assert SECRET_A in page_a.text           # aluno do proprio dojo
        assert SECRET_B not in page_a.text       # aluno do Dojo B
        assert SECRET_SENSEI_B not in page_a.text  # outro sensei
        page_admin = env.admin().get("/management")
        assert SECRET_A in page_admin.text and SECRET_B in page_admin.text and SECRET_SENSEI_B in page_admin.text

    def test_student_e_redirecionado_da_gestao(self, env):
        r = env.student_a().get("/management", follow_redirects=False)
        assert r.status_code == 303


# ===========================================================================
# 3. FINANCEIRO & INTEGRIDADE (P0/P1)
# ===========================================================================
class TestFinanceiro:
    @pytest.mark.parametrize("path", ["/financial?view=students", "/financial?view=dojo"])
    def test_leitura_isolada_por_dojo(self, env, path):
        t_a = env.sensei_a().get(path).text
        assert "TX-ALFA-UNICA" in t_a
        assert "TX-BETA-UNICA" not in t_a and "TX-BETA-DESPESA" not in t_a
        t_b = env.sensei_b().get(path).text
        assert "TX-BETA-UNICA" in t_b and "TX-ALFA-UNICA" not in t_b
        t_admin = env.admin().get(path).text
        assert "TX-ALFA-UNICA" in t_admin and "TX-BETA-UNICA" in t_admin

    def test_student_ve_apenas_a_propria_mensalidade(self, env):
        t = env.student_a().get("/financial").text
        assert "TX-ALFA-UNICA" in t
        assert "TX-BETA-UNICA" not in t

    def test_lancamentos_do_sensei_restritos_ao_proprio_dojo(self, env):
        c = env.sensei_a()
        base = {"description": "Novo", "amount": "10", "due_date": "2026-12-20", "type": "RECEITA"}
        assert c.post("/api/financial/create", data={**base, "dojo_id": "102"}, follow_redirects=False).status_code == 403
        assert c.post("/api/financial/create", data={**base, "user_id": "13"}, follow_redirects=False).status_code == 403
        assert c.post("/api/financial/create", data=base, follow_redirects=False).status_code == 403  # sem dojo
        assert c.post("/api/financial/create", data={**base, "dojo_id": "101"}, follow_redirects=False).status_code == 303
        assert c.post("/api/financial/1002/toggle-status", follow_redirects=False).status_code == 403
        assert c.post("/api/financial/1002/delete", follow_redirects=False).status_code == 403
        upd = {**base, "dojo_id": "102"}
        assert c.post("/api/financial/1002/update", data=upd, follow_redirects=False).status_code == 403
        # mover lancamento proprio para o dojo B tambem e proibido
        assert c.post("/api/financial/1001/update", data={**base, "dojo_id": "102"},
                      follow_redirects=False).status_code == 403
        assert c.post("/api/financial/generate-monthly-fees", data={"dojo_id": "102"},
                      follow_redirects=False).status_code == 403
        # admin pode tudo
        assert env.admin().post("/api/financial/create", data={**base, "dojo_id": "102"},
                                follow_redirects=False).status_code == 303
        s = env.session()
        try:
            assert s.query(FinancialTransaction).filter(FinancialTransaction.id == 1002).first() is not None
        finally:
            s.close()

    @pytest.mark.parametrize(
        "overrides,esperado",
        [
            ({"type": "INCOME"}, 400),
            ({"status": "QUALQUER"}, 400),
            ({"amount": "-1"}, 400),
            ({"dojo_id": "abc"}, 400),
            ({"user_id": "abc"}, 400),
            ({"user_id": "99999"}, 404),
            ({"dojo_id": "99999"}, 400),
            ({"amount": "abc"}, 422),
        ],
    )
    def test_lancamentos_invalidos_nao_geram_500(self, env, overrides, esperado):
        data = {"description": "Invalido", "amount": "10", "due_date": "2026-12-20", "type": "RECEITA",
                "status": "PENDING", "dojo_id": "101"}
        data.update(overrides)
        r = env.admin().post("/api/financial/create", data=data, follow_redirects=False)
        assert r.status_code == esperado
        s = env.session()
        try:
            assert s.query(FinancialTransaction).filter(FinancialTransaction.description == "Invalido").count() == 0
        finally:
            s.close()
        assert _fk_violations(env) == []

    def test_campos_obrigatorios_ausentes_retornam_422(self, env):
        r = env.admin().post("/api/financial/create", data={"description": "Sem valor"}, follow_redirects=False)
        assert r.status_code == 422

    def test_atualizacao_invalida_nao_gera_500_e_preserva_registro(self, env):
        base = {"description": "Alterado", "amount": "5", "due_date": "2026-12-20", "dojo_id": "101"}
        for bad in ({"type": "INCOME"}, {"status": "X"}, {"amount": "-5"}, {"dojo_id": "x"}):
            r = env.admin().post("/api/financial/1001/update", data={**base, "type": "RECEITA", **bad},
                                 follow_redirects=False)
            assert r.status_code == 400
        assert env.admin().post("/api/financial/987654/update", data={**base, "type": "RECEITA"},
                                follow_redirects=False).status_code == 404
        s = env.session()
        try:
            assert s.query(FinancialTransaction).filter(FinancialTransaction.id == 1001).first().description == "TX-ALFA-UNICA"
        finally:
            s.close()

    def test_geracao_mensal_duplicada_e_idempotente(self, env):
        c = env.admin()
        data = {"month_year": "12/2026", "amount": "300", "dojo_id": "101", "due_day": "10"}
        assert c.post("/api/financial/generate-monthly-fees", data=data, follow_redirects=False).status_code == 303
        s = env.session()
        try:
            first = s.query(FinancialTransaction).filter(FinancialTransaction.description.like("Mensalidade 12/2026%")).count()
        finally:
            s.close()
        assert first == 2  # alunos ativos do dojo 101 (10 e 11); o inativo (12) e ignorado
        assert c.post("/api/financial/generate-monthly-fees", data=data, follow_redirects=False).status_code == 303
        s = env.session()
        try:
            second = s.query(FinancialTransaction).filter(FinancialTransaction.description.like("Mensalidade 12/2026%")).count()
        finally:
            s.close()
        assert second == first
        # entradas malformadas nao devem estourar 500
        assert c.post("/api/financial/generate-monthly-fees", data={"month_year": "lixo", "due_day": "x"},
                      follow_redirects=False).status_code in (303, 400)
        assert c.post("/api/financial/generate-monthly-fees", data={"dojo_id": "abc"},
                      follow_redirects=False).status_code == 400
        assert c.post("/api/financial/generate-monthly-fees", data={"amount": "-3"},
                      follow_redirects=False).status_code == 400
        assert _fk_violations(env) == []

    def test_toggle_e_delete_inexistentes_retornam_404(self, env):
        assert env.admin().post("/api/financial/424242/toggle-status", follow_redirects=False).status_code == 404
        assert env.admin().post("/api/financial/424242/delete", follow_redirects=False).status_code == 404

    def test_receita_do_dojo_contabilizada_corretamente(self, env):
        s = env.session()
        try:
            s.add(FinancialTransaction(id=1100, description="Receita paga", amount=500.0, type="RECEITA",
                                       category="Mensalidade", dojo_id=101, due_date="2026-12-01", status="PAID"))
            s.commit()
        finally:
            s.close()
        t = env.sensei_a().get("/financial?view=dojo").text
        assert "500" in t


# ===========================================================================
# 4. AGENDA SEMANAL
# ===========================================================================
SP_TZ_OFFSET = datetime.timedelta(hours=-3)


def _today_sp() -> datetime.date:
    return schedule_module._today_sao_paulo()


class TestAgendaSemanal:
    def test_fuso_america_sao_paulo(self):
        tz = schedule_module._get_sao_paulo_tz()
        assert datetime.datetime(2026, 12, 1, 12, 0, tzinfo=tz).utcoffset() == SP_TZ_OFFSET

    @pytest.mark.parametrize(
        "ref,segunda,domingo",
        [
            ("2026-12-02", "2026-11-30", "2026-12-06"),  # quarta
            ("2026-11-30", "2026-11-30", "2026-12-06"),  # segunda
            ("2026-12-06", "2026-11-30", "2026-12-06"),  # domingo
            ("2026-12-07", "2026-12-07", "2026-12-13"),  # segunda seguinte
            ("2028-02-29", "2028-02-28", "2028-03-05"),  # ano bissexto
        ],
    )
    def test_calculo_segunda_a_domingo(self, ref, segunda, domingo):
        mon, sun = schedule_module._resolve_week_bounds(ref)
        assert mon.isoformat() == segunda and sun.isoformat() == domingo
        assert mon.weekday() == 0 and sun.weekday() == 6

    def test_semana_padrao_usa_data_atual_sem_hardcode(self, env, monkeypatch):
        monkeypatch.setattr(schedule_module, "_today_sao_paulo", lambda: datetime.date(2026, 12, 6))  # domingo
        t = env.admin().get("/schedule").text
        assert "30/11/2026 até 06/12/2026" in t
        assert "30 - Segunda" in t and "06 - Domingo" in t
        monkeypatch.setattr(schedule_module, "_today_sao_paulo", lambda: datetime.date(2030, 3, 13))
        t2 = env.admin().get("/schedule").text
        assert "11/03/2030 até 17/03/2030" in t2
        assert "30/11/2026" not in t2

    def test_template_e_rota_sem_datas_hardcoded(self):
        tpl = (ROOT_DIR / "app" / "templates" / "page3_schedule.html").read_text(encoding="utf-8")
        src = (ROOT_DIR / "app" / "routes" / "schedule.py").read_text(encoding="utf-8")
        for legado in ("27/07/2026 até 02/08/2026", "2026-07-23", "new Date(2026, 6, 27)", "20 - Segunda", "26 - Domingo"):
            assert legado not in tpl
            assert legado not in src

    def test_navegacao_entre_semanas_e_parametro_invalido(self, env):
        c = env.admin()
        hoje = _today_sp()
        seg = hoje - datetime.timedelta(days=hoje.weekday())
        esperado = f"{seg.strftime('%d/%m/%Y')} até {(seg + datetime.timedelta(days=6)).strftime('%d/%m/%Y')}"
        assert esperado in c.get("/schedule").text
        assert esperado in c.get("/schedule?week_start=invalida").text
        prox = seg + datetime.timedelta(days=7)
        assert f"{prox.strftime('%d/%m/%Y')} até" in c.get(f"/schedule?week_start={prox.isoformat()}").text

    def test_status_realizado_considera_apenas_sessoes_da_semana_consultada(self, env):
        hoje = _today_sp()
        seg_atual = hoje - datetime.timedelta(days=hoje.weekday())
        seg_passada = seg_atual - datetime.timedelta(days=14)
        s = env.session()
        try:
            s.add(ClassSession(id=301, schedule_id=201, dojo_id=101, date=seg_passada.isoformat(),
                               instructor_sensei_id=2))
            s.commit()
        finally:
            s.close()
        c = env.admin()
        atual = c.get("/schedule").text
        assert 'data-status="Pendente"' in atual
        assert 'data-status="Realizado"' not in atual  # sessao antiga NAO conta na semana atual
        passada = c.get(f"/schedule?week_start={seg_passada.isoformat()}").text
        assert 'data-status="Realizado"' in passada
        # semana sem sessoes continua Pendente
        outra = c.get(f"/schedule?week_start={(seg_passada - datetime.timedelta(days=7)).isoformat()}").text
        assert 'data-status="Realizado"' not in outra

    def test_taxa_de_presenca_usa_apenas_alunos_ativos_do_dojo_da_turma(self, env):
        hoje = _today_sp()
        seg_passada = hoje - datetime.timedelta(days=hoje.weekday()) - datetime.timedelta(days=14)
        quarta = seg_passada + datetime.timedelta(days=2)
        s = env.session()
        try:
            s.add_all([
                ClassSession(id=311, schedule_id=201, dojo_id=101, date=seg_passada.isoformat(), instructor_sensei_id=2),
                ClassSession(id=312, schedule_id=202, dojo_id=102, date=quarta.isoformat(), instructor_sensei_id=3),
            ])
            s.flush()
            s.add(Attendance(session_id=311, user_id=10, is_guest=False, guest_approved=True))
            for uid in (13, 14, 15):
                s.add(Attendance(session_id=312, user_id=uid, is_guest=False, guest_approved=True))
            s.commit()
        finally:
            s.close()
        t = env.admin().get(f"/schedule?week_start={seg_passada.isoformat()}").text
        assert "1/2 (50%)" in t      # dojo Alfa: 2 ativos (o inativo nao conta)
        assert "3/3 (100%)" in t     # dojo Beta: 3 ativos
        assert "1/5" not in t and "3/5" not in t  # nunca sobre os 5 alunos da organizacao

    def test_horarios_do_dojo_de_outro_sensei_nao_podem_ser_editados_via_ui_api(self, env):
        r = env.student_a().post("/api/schedules/201/delete", follow_redirects=False)
        assert r.status_code == 403


# ===========================================================================
# 5. CRUD de USUARIOS, DOJOS E EVENTOS (sem erro 500)
# ===========================================================================
class TestCrudSem500:
    def test_cadastro_com_email_duplicado_retorna_400(self, env):
        c = env.admin()
        for email in ("alunoa1@test.local", "  ALUNOA1@TEST.LOCAL  "):
            r = c.post("/api/users/create", data=_user_form(email=email, dojo_id=101), follow_redirects=False)
            assert r.status_code == 400
            assert "e-mail" in r.json()["error"].lower()
        # sensei tambem
        r = env.sensei_a().post("/api/users/create", data=_user_form(email="alunoa2@test.local", dojo_id=101),
                                follow_redirects=False)
        assert r.status_code == 400

    def test_email_vazio_ou_duplicado_na_edicao_retorna_400(self, env):
        c = env.admin()
        r = c.post("/api/users/11/update", data=_update_form({"name": "A2", "email": "alunoa1@test.local",
                                                              "role": "STUDENT"}), follow_redirects=False)
        assert r.status_code == 400
        r2 = c.post("/api/users/11/update", data=_update_form({"name": "A2", "email": "   ", "role": "STUDENT"}),
                    follow_redirects=False)
        assert r2.status_code == 400

    def test_operacoes_em_inexistentes_retornam_404(self, env):
        c = env.admin()
        assert c.post("/api/users/99999/delete", follow_redirects=False).status_code == 404
        assert c.post("/api/dojos/99999/delete", follow_redirects=False).status_code == 404
        assert c.post("/api/users/99999/update", data=_update_form({"name": "x", "email": "x@x.com",
                                                                    "role": "STUDENT"}),
                      follow_redirects=False).status_code == 404

    def test_admin_nao_exclui_a_propria_conta(self, env):
        assert env.admin().post("/api/users/1/delete", follow_redirects=False).status_code == 400

    def test_exclusao_bloqueada_com_historico_financeiro(self, env):
        c = env.admin()
        r_user = c.post("/api/users/13/delete", follow_redirects=False)
        r_dojo = c.post("/api/dojos/102/delete", follow_redirects=False)
        assert r_user.status_code == 400 and "financeiro" in r_user.json()["error"].lower()
        assert r_dojo.status_code == 400 and "financeiro" in r_dojo.json()["error"].lower()
        s = env.session()
        try:
            assert s.query(User).filter(User.id == 13).first() is not None
            assert s.query(Dojo).filter(Dojo.id == 102).first() is not None
        finally:
            s.close()
        assert _fk_violations(env) == []

    def _link_everything(self, env):
        s = env.session()
        try:
            s.add(Event(id=801, title="Seminario", description="d", date_time="2026-12-20T09:00",
                        location="Alfa", main_sensei_id=2))
            s.flush()
            s.add(EventTask(id=811, event_id=801, assigned_user_id=2, description="Tatame"))
            s.add(EventPresence(id=821, event_id=801, user_id=2, status="CONFIRMED"))
            s.add(EventPresence(id=822, event_id=801, user_id=11, status="CONFIRMED"))
            s.add(Classified(id=831, author_id=2, title="Bokken", description="Novo", category="Armas", price=120.0))
            s.add(GuestApproval(id=841, student_id=11, origin_dojo_id=101, target_dojo_id=103, sensei_id=2, status="PENDING"))
            s.add(GuestApproval(id=842, student_id=2, origin_dojo_id=101, target_dojo_id=103, sensei_id=1, status="APPROVED"))
            s.add(ClassSession(id=851, schedule_id=201, dojo_id=101, date="2026-11-23", instructor_sensei_id=2))
            s.add(ClassSession(id=852, schedule_id=None, dojo_id=103, date="2026-11-24", instructor_sensei_id=1))
            s.flush()
            s.add(Attendance(id=861, session_id=851, user_id=2, is_guest=False, guest_approved=True))
            s.add(Attendance(id=862, session_id=852, user_id=11, is_guest=True, guest_approved=True))
            s.commit()
        finally:
            s.close()

    def test_exclusao_de_usuario_com_todos_os_vinculos_de_fk(self, env):
        self._link_everything(env)
        r = env.admin().post("/api/users/2/delete", headers={"Accept": "application/json"})
        assert r.status_code == 200 and r.json()["status"] == "success"
        assert _fk_violations(env) == []
        s = env.session()
        try:
            assert s.query(User).filter(User.id == 2).first() is None
            ev = s.query(Event).filter(Event.id == 801).first()
            assert ev is not None and ev.main_sensei_id is None
            assert s.query(EventTask).filter(EventTask.id == 811).first().assigned_user_id is None
            assert s.query(EventPresence).filter(EventPresence.user_id == 2).count() == 0
            assert s.query(Dojo).filter(Dojo.id == 101).first().responsible_sensei_id is None
            assert s.query(User).filter(User.id == 10).first().supervisor_sensei_id is None
            assert s.query(ClassSession).filter(ClassSession.id == 851).first().instructor_sensei_id is None
        finally:
            s.close()

    def test_exclusao_de_dojo_com_horarios_sessoes_presencas_e_convidados(self, env):
        self._link_everything(env)
        r = env.admin().post("/api/dojos/103/delete")
        assert r.status_code == 200 and r.json()["status"] == "success"
        assert _fk_violations(env) == []
        s = env.session()
        try:
            assert s.query(Dojo).filter(Dojo.id == 103).first() is None
            assert s.query(ClassSchedule).filter(ClassSchedule.dojo_id == 103).count() == 0
            assert s.query(ClassSession).filter(ClassSession.dojo_id == 103).count() == 0
            assert s.query(GuestApproval).filter(GuestApproval.target_dojo_id == 103).count() == 0
            assert s.query(Attendance).filter(Attendance.id == 862).first() is None
        finally:
            s.close()

    def test_exclusao_de_dojo_com_alunos_e_sessoes_desvincula_alunos(self, env):
        s = env.session()
        try:
            s.add(ClassSession(id=870, schedule_id=201, dojo_id=101, date="2026-11-23", instructor_sensei_id=2))
            s.flush()
            s.add(Attendance(id=871, session_id=870, user_id=10, is_guest=False, guest_approved=True))
            s.commit()
        finally:
            s.close()
        # Dojo Alfa nao tem financeiro? tem (1001) -> deve bloquear com 400, nunca 500
        r = env.admin().post("/api/dojos/101/delete")
        assert r.status_code == 400
        # remove o financeiro e tenta de novo
        s = env.session()
        try:
            s.query(FinancialTransaction).filter(FinancialTransaction.dojo_id == 101).delete()
            s.commit()
        finally:
            s.close()
        r2 = env.admin().post("/api/dojos/101/delete")
        assert r2.status_code == 200
        assert _fk_violations(env) == []
        s = env.session()
        try:
            assert s.query(User).filter(User.id == 10).first().dojo_id is None
        finally:
            s.close()

    def test_edicao_de_evento_preserva_tarefas_e_presenca_externa(self, env):
        s = env.session()
        try:
            s.add(Event(id=901, title="Gasshuku", description="d", date_time="2026-12-20T09:00",
                        location="Alfa", main_sensei_id=2, price=50.0))
            s.flush()
            s.add_all([
                EventTask(id=911, event_id=901, assigned_user_id=2, description="Reservar Tatames",
                          due_date="2026-12-18T10:00", is_completed=True),
                EventTask(id=912, event_id=901, assigned_user_id=2, description="Removida", is_completed=False),
                EventExternalParticipant(id=921, event_id=901, name="Visitante Um", dojo="Sul", association="ABK",
                                         belt_rank="1º Dan", is_present=False),
                EventExternalParticipant(id=922, event_id=901, name="Visitante Dois", dojo="Norte", association="ABK",
                                         belt_rank="2º Kyu", is_present=True),
            ])
            s.commit()
        finally:
            s.close()

        def payload(**extra):
            d = {
                "title": "Gasshuku Editado", "date_time": "2026-12-20T10:00", "location": "Alfa",
                "main_sensei_id": "2", "description": "nova", "price": "60.0",
                "task_ids": ["911"], "task_descriptions": ["Reservar Tatames VIP"], "task_dates": ["2026-12-18T11:00"],
                "task_assigned_ids": ["2"],
                "external_ids": ["921", "922"], "external_names": ["Visitante Um", "Visitante Dois Editado"],
                "external_dojos": ["Sul", "Norte"], "external_associations": ["ABK", "ABK"],
                "external_ranks": ["1º Dan", "1º Kyu"],
            }
            d.update(extra)
            return d

        c = env.admin()
        r = c.post("/api/events/901/update", data=payload(), follow_redirects=False)
        assert r.status_code == 303
        s = env.session()
        try:
            t1 = s.query(EventTask).filter(EventTask.id == 911).first()
            assert t1.is_completed is True and t1.description == "Reservar Tatames VIP"
            assert s.query(EventTask).filter(EventTask.id == 912).first() is None  # removida de fato
            e1 = s.query(EventExternalParticipant).filter(EventExternalParticipant.id == 921).first()
            e2 = s.query(EventExternalParticipant).filter(EventExternalParticipant.id == 922).first()
            assert e1.is_present is False and e2.is_present is True
            assert e2.name == "Visitante Dois Editado"
        finally:
            s.close()

        r2 = c.post("/api/events/901/update",
                    data=payload(presences_submitted="1", present_external_ids=["921"]), follow_redirects=False)
        assert r2.status_code == 303
        s = env.session()
        try:
            assert s.query(EventExternalParticipant).filter(EventExternalParticipant.id == 921).first().is_present is True
            assert s.query(EventExternalParticipant).filter(EventExternalParticipant.id == 922).first().is_present is False
            assert s.query(EventTask).filter(EventTask.id == 911).first().is_completed is True
        finally:
            s.close()
        assert _fk_violations(env) == []


# ===========================================================================
# 6. CONFIGURACAO DE PRODUCAO & GIT (Bloco 4)
# ===========================================================================
class TestProducaoEGit:
    def test_cookies_txt_nao_existe(self):
        assert not (ROOT_DIR / "cookies.txt").exists()

    def test_gitignore_bloqueia_arquivos_sensiveis(self):
        linhas = {l.strip() for l in (ROOT_DIR / ".gitignore").read_text(encoding="utf-8").splitlines()}
        for padrao in ("*.db", "*.xlsx", "cookies.txt", "app/static/uploads/", "backups/", ".env"):
            assert padrao in linhas, f"{padrao} ausente do .gitignore"

    def test_dojocho_service_valido(self):
        conteudo = (ROOT_DIR / "scripts" / "dojocho.service").read_text(encoding="utf-8")
        assert conteudo.splitlines()[0].strip() == "[Unit]"
        assert "[unit]" not in conteudo
        assert "[Service]" in conteudo and "[Install]" in conteudo
        assert "--workers 1" in conteudo
        assert "--workers 4" not in conteudo
        assert "--host 127.0.0.1" in conteudo and "--proxy-headers" in conteudo

    def test_cookie_de_sessao_secure_apenas_em_producao(self, env, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "production")
        r = env.anon().post("/login", data={"email": "admin@test.local", "password": "secret123"},
                            follow_redirects=False)
        assert r.status_code == 303
        cookie = r.headers.get("set-cookie", "").lower()
        assert "httponly" in cookie and "secure" in [p.strip() for p in cookie.split(";")]
        monkeypatch.setenv("ENVIRONMENT", "development")
        r2 = env.anon().post("/login", data={"email": "admin@test.local", "password": "secret123"},
                             follow_redirects=False)
        assert "secure" not in [p.strip() for p in r2.headers.get("set-cookie", "").lower().split(";")]
