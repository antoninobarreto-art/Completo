"""
DOJOCHO - Testes automatizados do Bloco 2 (Financeiro, Integridade do DB e Auto-Seed Seguro).

Usa banco SQLite temporário isolado via dependency_overrides[get_db] para nunca alterar rioaiki.db.
"""

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db, engine as app_engine
from app.main import app
from app.models import Dojo, User, FinancialTransaction
from app.security.auth import hash_password, create_access_token, decode_access_token
from app.version import validate_db_schema_version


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


def _seed_test_fixture(SessionMaker):
    db = SessionMaker()
    try:
        pw_hash = hash_password("secret123")

        d1 = Dojo(id=101, name="Dojo Alfa", address="Rua A, 1", city="Rio de Janeiro")
        d2 = Dojo(id=102, name="Dojo Beta", address="Rua B, 2", city="Rio de Janeiro")
        d3 = Dojo(id=103, name="Dojo Gama", address="Rua C, 3", city="Rio de Janeiro")
        db.add_all([d1, d2, d3])
        db.flush()

        admin = User(
            id=1, name="Admin Teste", email="admin@test.local", role="ADMIN",
            belt_rank="2º Dan", is_active=True, password_hash=pw_hash
        )
        sensei1 = User(
            id=2, name="Sensei Um", email="sensei1@test.local", role="SENSEI",
            is_sensei=True, dojo_id=101, belt_rank="4º Dan", is_active=True, password_hash=pw_hash
        )
        # Sensei responsável por 2 dojos (101 e 103), mas sem User.dojo_id direto
        sensei_multi = User(
            id=3, name="Sensei Multi", email="senseimulti@test.local", role="SENSEI",
            is_sensei=True, dojo_id=None, belt_rank="5º Dan", is_active=True, password_hash=pw_hash
        )
        sensei_orphan = User(
            id=4, name="Sensei Sem Dojo", email="senseiorphan@test.local", role="SENSEI",
            is_sensei=True, dojo_id=None, belt_rank="3º Dan", is_active=True, password_hash=pw_hash
        )
        stu1 = User(
            id=10, name="Aluno Alfa", email="aluno1@test.local", role="STUDENT",
            dojo_id=101, belt_rank="5º Kyu", is_active=True, password_hash=pw_hash
        )
        stu2 = User(
            id=11, name="Aluno Beta", email="aluno2@test.local", role="STUDENT",
            dojo_id=102, belt_rank="4º Kyu", is_active=True, password_hash=pw_hash
        )
        stu3 = User(
            id=12, name="Aluno Gama", email="aluno3@test.local", role="STUDENT",
            dojo_id=103, belt_rank="3º Kyu", is_active=True, password_hash=pw_hash
        )
        db.add_all([admin, sensei1, sensei_multi, sensei_orphan, stu1, stu2, stu3])
        db.flush()

        d1.responsible_sensei_id = sensei_multi.id
        d3.responsible_sensei_id = sensei_multi.id
        d2.responsible_sensei_id = admin.id

        tx1 = FinancialTransaction(
            id=1001, description="Mensalidade Alfa", amount=250.0, type="RECEITA",
            category="Mensalidade", dojo_id=101, user_id=10, due_date="2026-12-10", status="PENDING"
        )
        tx2 = FinancialTransaction(
            id=1002, description="Mensalidade Beta", amount=300.0, type="RECEITA",
            category="Mensalidade", dojo_id=102, user_id=11, due_date="2026-12-10", status="PAID",
            payment_date="2026-12-01"
        )
        tx_global = FinancialTransaction(
            id=1003, description="Despesa Global Sem Dojo", amount=500.0, type="DESPESA",
            category="Outros", dojo_id=None, user_id=None, due_date="2026-12-15", status="PENDING"
        )
        db.add_all([tx1, tx2, tx_global])
        db.commit()
    finally:
        db.close()


def _make_auth_cookie(user_id: int, role: str, dojo_id=None, include_dojo_claim: bool = True) -> str:
    payload = {"sub": str(user_id), "email": f"u{user_id}@test.local", "name": f"User {user_id}", "role": role}
    if include_dojo_claim:
        payload["dojo_id"] = dojo_id
    return create_access_token(payload)


def test_login_jwt_contains_dojo_id():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    _seed_test_fixture(SessionMaker)

    def override_get_db():
        db = SessionMaker()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        resp = client.post(
            "/login",
            data={"email": "sensei1@test.local", "password": "secret123"},
            follow_redirects=False,
        )
        assert resp.status_code == 303
        token = resp.cookies.get("access_token")
        assert token
        claims = decode_access_token(token)
        assert claims["dojo_id"] == 101
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_sensei_financial_isolation_reads_and_mutations():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    _seed_test_fixture(SessionMaker)

    def override_get_db():
        db = SessionMaker()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)

        # 1. Leitura com token legado SEM claim dojo_id (fallback no banco deve isolar!)
        sensei1_legacy_token = _make_auth_cookie(2, "SENSEI", include_dojo_claim=False)
        r = client.get("/financial?view=students", cookies={"access_token": sensei1_legacy_token})
        assert r.status_code == 200
        assert "Mensalidade Alfa" in r.text
        assert "Mensalidade Beta" not in r.text
        assert "Despesa Global Sem Dojo" not in r.text

        r_dojo = client.get("/financial?view=dojo", cookies={"access_token": sensei1_legacy_token})
        assert r_dojo.status_code == 200
        assert "Dojo Alfa" in r_dojo.text
        assert "Dojo Beta" not in r_dojo.text
        assert "Despesa Global Sem Dojo" not in r_dojo.text

        # 2. Sensei sem dojo (fail-closed: vê zero registros)
        orphan_token = _make_auth_cookie(4, "SENSEI", dojo_id=None)
        r_orphan = client.get("/financial?view=dojo", cookies={"access_token": orphan_token})
        assert r_orphan.status_code == 200
        assert "Mensalidade Alfa" not in r_orphan.text
        assert "Mensalidade Beta" not in r_orphan.text
        assert "Despesa Global Sem Dojo" not in r_orphan.text

        # 3. Sensei multi-dojo (101 e 103 via responsible_sensei_id) vê 101 e não vê 102
        multi_token = _make_auth_cookie(3, "SENSEI", dojo_id=None)
        r_multi = client.get("/financial?view=dojo", cookies={"access_token": multi_token})
        assert r_multi.status_code == 200
        assert "Dojo Alfa" in r_multi.text
        assert "Dojo Gama" in r_multi.text
        assert "Dojo Beta" not in r_multi.text

        # 4. Mutações bloqueadas (403) para Sensei 1 tentando acessar Dojo Beta (102) ou global (None)
        s1_token = _make_auth_cookie(2, "SENSEI", dojo_id=101)
        cookies = {"access_token": s1_token}

        # create em outro dojo
        res = client.post("/api/financial/create", cookies=cookies, follow_redirects=False, data={
            "description": "Invasao Beta", "amount": "100", "type": "RECEITA",
            "category": "Outros", "dojo_id": "102", "due_date": "2026-12-20", "status": "PENDING"
        })
        assert res.status_code == 403

        # create global sem dojo_id
        res = client.post("/api/financial/create", cookies=cookies, follow_redirects=False, data={
            "description": "Invasao Global", "amount": "100", "type": "DESPESA",
            "category": "Outros", "dojo_id": "", "due_date": "2026-12-20", "status": "PENDING"
        })
        assert res.status_code == 403

        # create para aluno de outro dojo
        res = client.post("/api/financial/create", cookies=cookies, follow_redirects=False, data={
            "description": "Invasao Aluno Beta", "amount": "100", "type": "RECEITA",
            "category": "Mensalidade", "user_id": "11", "due_date": "2026-12-20", "status": "PENDING"
        })
        assert res.status_code == 403

        # create válido no próprio dojo (inferindo dojo_id do aluno 10)
        res = client.post("/api/financial/create", cookies=cookies, follow_redirects=False, data={
            "description": "Taxa Exame Alfa", "amount": "150", "type": "RECEITA",
            "category": "Exame de Faixa", "user_id": "10", "due_date": "2026-12-20", "status": "PENDING"
        })
        assert res.status_code == 303

        # toggle-status em outro dojo e no global -> 403; no próprio dojo -> 303
        assert client.post("/api/financial/1002/toggle-status", cookies=cookies, follow_redirects=False).status_code == 403
        assert client.post("/api/financial/1003/toggle-status", cookies=cookies, follow_redirects=False).status_code == 403
        assert client.post("/api/financial/1001/toggle-status", cookies=cookies, follow_redirects=False).status_code == 303

        # update em outro dojo -> 403; mover próprio lançamento para outro dojo -> 403; próprio -> 303
        assert client.post("/api/financial/1002/update", cookies=cookies, follow_redirects=False, data={
            "description": "Hack", "amount": "1", "type": "RECEITA", "category": "Outros",
            "dojo_id": "102", "due_date": "2026-12-10", "status": "PENDING"
        }).status_code == 403
        assert client.post("/api/financial/1001/update", cookies=cookies, follow_redirects=False, data={
            "description": "Mover", "amount": "250", "type": "RECEITA", "category": "Mensalidade",
            "dojo_id": "102", "due_date": "2026-12-10", "status": "PENDING"
        }).status_code == 403
        assert client.post("/api/financial/1001/update", cookies=cookies, follow_redirects=False, data={
            "description": "Mensalidade Alfa Editada", "amount": "260", "type": "RECEITA", "category": "Mensalidade",
            "dojo_id": "101", "user_id": "10", "due_date": "2026-12-10", "status": "PAID"
        }).status_code == 303

        # generate-monthly-fees em outro dojo -> 403; ALL -> gera só para 101
        assert client.post("/api/financial/generate-monthly-fees", cookies=cookies, follow_redirects=False, data={
            "month_year": "12/2026", "amount": "250", "dojo_id": "102", "due_day": "10"
        }).status_code == 403
        assert client.post("/api/financial/generate-monthly-fees", cookies=cookies, follow_redirects=False, data={
            "month_year": "12/2026", "amount": "250", "dojo_id": "ALL", "due_day": "10"
        }).status_code == 303

        db = SessionMaker()
        try:
            gen_beta = db.query(FinancialTransaction).filter(
                FinancialTransaction.user_id == 11,
                FinancialTransaction.description.like("Mensalidade 12/2026%"),
            ).first()
            gen_alfa = db.query(FinancialTransaction).filter(
                FinancialTransaction.user_id == 10,
                FinancialTransaction.description.like("Mensalidade 12/2026%"),
            ).first()
            assert gen_beta is None
            assert gen_alfa is not None
        finally:
            db.close()

        # delete em outro dojo e no global -> 403; no próprio dojo -> 303
        assert client.post("/api/financial/1002/delete", cookies=cookies, follow_redirects=False).status_code == 403
        assert client.post("/api/financial/1003/delete", cookies=cookies, follow_redirects=False).status_code == 403
        assert client.post("/api/financial/1001/delete", cookies=cookies, follow_redirects=False).status_code == 303
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_strict_transaction_type_validation():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    _seed_test_fixture(SessionMaker)

    def override_get_db():
        db = SessionMaker()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        admin_cookies = {"access_token": _make_auth_cookie(1, "ADMIN", dojo_id=101)}

        for bad_type in ("INCOME", "EXPENSE", "INVALIDO", "   "):
            res_create = client.post("/api/financial/create", cookies=admin_cookies, follow_redirects=False, data={
                "description": "Teste tipo", "amount": "100", "type": bad_type,
                "category": "Outros", "dojo_id": "101", "due_date": "2026-12-20", "status": "PENDING"
            })
            assert res_create.status_code == 400

            res_update = client.post("/api/financial/1001/update", cookies=admin_cookies, follow_redirects=False, data={
                "description": "Teste tipo", "amount": "100", "type": bad_type,
                "category": "Outros", "dojo_id": "101", "due_date": "2026-12-20", "status": "PENDING"
            })
            assert res_update.status_code == 400

        for ok_type in ("RECEITA", "DESPESA"):
            res_ok = client.post("/api/financial/create", cookies=admin_cookies, follow_redirects=False, data={
                "description": f"OK {ok_type}", "amount": "100", "type": ok_type,
                "category": "Outros", "dojo_id": "101", "due_date": "2026-12-20", "status": "PENDING"
            })
            assert res_ok.status_code == 303
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_validate_db_schema_version_real():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    db = SessionMaker()
    try:
        db.execute(text("PRAGMA user_version = 0"))
        res0 = validate_db_schema_version(db)
        assert res0["valid"] is False
        assert res0["db_schema_version"] == 0

        db.execute(text("PRAGMA user_version = 1"))
        res1 = validate_db_schema_version(db)
        assert res1["valid"] is True
        assert res1["db_schema_version"] == 1
    finally:
        db.close()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_database_engine_pragmas():
    with app_engine.connect() as conn:
        fk = conn.execute(text("PRAGMA foreign_keys")).scalar()
        jm = conn.execute(text("PRAGMA journal_mode")).scalar()
        bt = conn.execute(text("PRAGMA busy_timeout")).scalar()
        assert fk == 1
        assert str(jm).lower() == "wal"
        assert bt == 5000


def test_safe_auto_seed_behavior():
    import app.seed as seed_mod

    # 1. Ambiente omitido ou production -> NÃO chama seed_data quando DB não existe
    for env_val in (None, "production"):
        env_patch = {} if env_val is None else {"ENVIRONMENT": env_val}
        with patch.dict(os.environ, env_patch, clear=False):
            if env_val is None:
                os.environ.pop("ENVIRONMENT", None)
            os.environ.pop("ALLOW_AUTO_SEED", None)
            with patch("os.path.exists", return_value=False), \
                 patch.object(Base.metadata, "create_all") as mock_create_all, \
                 patch.object(seed_mod, "init_db") as mock_init, \
                 patch.object(seed_mod, "seed_data") as mock_seed:
                with TestClient(app):
                    pass
                mock_init.assert_not_called()
                mock_seed.assert_not_called()
                mock_create_all.assert_called_once()

    # 2. Ambiente development -> chama init_db e seed_data quando DB não existe
    with patch.dict(os.environ, {"ENVIRONMENT": "development"}, clear=False):
        with patch("os.path.exists", return_value=False), \
             patch.object(seed_mod, "init_db") as mock_init, \
             patch.object(seed_mod, "seed_data") as mock_seed:
            with TestClient(app):
                pass
            mock_init.assert_called_once()
            mock_seed.assert_called_once()


if __name__ == "__main__":
    test_login_jwt_contains_dojo_id()
    print("[OK] test_login_jwt_contains_dojo_id")
    test_sensei_financial_isolation_reads_and_mutations()
    print("[OK] test_sensei_financial_isolation_reads_and_mutations")
    test_strict_transaction_type_validation()
    print("[OK] test_strict_transaction_type_validation")
    test_validate_db_schema_version_real()
    print("[OK] test_validate_db_schema_version_real")
    test_database_engine_pragmas()
    print("[OK] test_database_engine_pragmas")
    test_safe_auto_seed_behavior()
    print("[OK] test_safe_auto_seed_behavior")
    print("[SUCCESS] Todos os testes do Bloco 2 passaram com sucesso!")
