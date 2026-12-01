"""
DOJOCHO - Testes automatizados do Bloco 4 (Limpeza do Git, Cookie Seguro e Deploy).

Usa banco SQLite temporário isolado via dependency_overrides[get_db] para nunca alterar rioaiki.db.
"""

import os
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
from app.models import Dojo, User
from app.security.auth import hash_password
from app.security.rate_limiter import login_rate_limiter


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
        dojo = Dojo(id=1, name="Dojo Teste", address="Rua 1", city="Rio de Janeiro")
        db.add(dojo)
        db.flush()
        user = User(
            id=1,
            name="Admin Teste",
            email="admin@bloco4.local",
            role="ADMIN",
            dojo_id=1,
            belt_rank="3º Dan",
            is_active=True,
            password_hash=hash_password("SenhaForte123"),
        )
        db.add(user)
        db.commit()
    finally:
        db.close()

    return tmp.name, tmp_engine, TestingSessionLocal


def _make_client(SessionMaker):
    def _override_get_db():
        db = SessionMaker()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app)


def _get_set_cookie_headers(response) -> list[str]:
    if hasattr(response.headers, "get_list"):
        return response.headers.get_list("set-cookie")
    val = response.headers.get("set-cookie")
    return [val] if val else []


def test_login_cookie_secure_in_production():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    prev_env = os.environ.get("ENVIRONMENT")
    login_rate_limiter.reset("testclient")
    login_rate_limiter.reset("127.0.0.1")
    try:
        os.environ["ENVIRONMENT"] = "production"
        client = _make_client(SessionMaker)
        resp = client.post(
            "/login",
            data={"email": "admin@bloco4.local", "password": "SenhaForte123"},
            follow_redirects=False,
        )
        assert resp.status_code == 303
        cookies = _get_set_cookie_headers(resp)
        auth_cookies = [c for c in cookies if "access_token=" in c]
        assert len(auth_cookies) == 1
        cookie_lower = auth_cookies[0].lower()
        assert "httponly" in cookie_lower
        assert "samesite=lax" in cookie_lower
        assert "secure" in cookie_lower
    finally:
        if prev_env is None:
            os.environ.pop("ENVIRONMENT", None)
        else:
            os.environ["ENVIRONMENT"] = prev_env
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_login_cookie_not_secure_in_dev_and_unset():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    prev_env = os.environ.get("ENVIRONMENT")
    try:
        client = _make_client(SessionMaker)
        for env_val in ("development", None):
            login_rate_limiter.reset("testclient")
            login_rate_limiter.reset("127.0.0.1")
            if env_val is None:
                os.environ.pop("ENVIRONMENT", None)
            else:
                os.environ["ENVIRONMENT"] = env_val

            resp = client.post(
                "/login",
                data={"email": "admin@bloco4.local", "password": "SenhaForte123"},
                follow_redirects=False,
            )
            assert resp.status_code == 303
            cookies = _get_set_cookie_headers(resp)
            auth_cookies = [c for c in cookies if "access_token=" in c]
            assert len(auth_cookies) == 1
            cookie_parts = [p.strip().lower() for p in auth_cookies[0].split(";")]
            assert "httponly" in cookie_parts
            assert "samesite=lax" in cookie_parts
            assert "secure" not in cookie_parts
    finally:
        if prev_env is None:
            os.environ.pop("ENVIRONMENT", None)
        else:
            os.environ["ENVIRONMENT"] = prev_env
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_logout_delete_cookie_respects_production_secure_flag():
    prev_env = os.environ.get("ENVIRONMENT")
    try:
        os.environ["ENVIRONMENT"] = "production"
        client = TestClient(app)
        resp = client.get("/logout", follow_redirects=False)
        assert resp.status_code == 303
        cookies = _get_set_cookie_headers(resp)
        auth_cookies = [c for c in cookies if "access_token=" in c]
        assert len(auth_cookies) == 1
        cookie_parts = [p.strip().lower() for p in auth_cookies[0].split(";")]
        assert "secure" in cookie_parts
    finally:
        if prev_env is None:
            os.environ.pop("ENVIRONMENT", None)
        else:
            os.environ["ENVIRONMENT"] = prev_env


def test_systemd_service_configuration():
    service_path = ROOT_DIR / "scripts" / "dojocho.service"
    content = service_path.read_text(encoding="utf-8")
    lines = content.splitlines()
    assert lines[0].strip() == "[Unit]"
    assert "[unit]" not in content
    assert "--workers 1" in content
    assert "--host 127.0.0.1" in content
    assert "--proxy-headers" in content
    assert "ENVIRONMENT=production" in content
    assert "--workers 4" not in content
    assert "--host 0.0.0.0" not in content


def test_gitignore_and_cookies_removed_from_disk():
    gitignore_content = (ROOT_DIR / ".gitignore").read_text(encoding="utf-8")
    for pattern in ("cookies.txt", "*.xlsx", "app/static/uploads/", "*.db", "backups/"):
        assert pattern in gitignore_content, f"Padrao ausente no .gitignore: {pattern}"
    assert not (ROOT_DIR / "cookies.txt").exists()


def test_deploy_guide_hardening():
    guide_content = (ROOT_DIR / "originais" / "Roteiro_de_Deploy_Corrigido.md").read_text(encoding="utf-8")
    for required in (
        "app/static/uploads/",
        "rioaiki.db",
        "755",
        "644",
        "systemd",
        "dojocho.service",
        "chmod 600",
        "openssl rand -hex 32",
    ):
        assert required in guide_content, f"Item ausente no roteiro de deploy: {required}"
    assert "777" not in guide_content
    assert "tmux new" not in guide_content


if __name__ == "__main__":
    test_login_cookie_secure_in_production()
    print("[OK] test_login_cookie_secure_in_production")
    test_login_cookie_not_secure_in_dev_and_unset()
    print("[OK] test_login_cookie_not_secure_in_dev_and_unset")
    test_logout_delete_cookie_respects_production_secure_flag()
    print("[OK] test_logout_delete_cookie_respects_production_secure_flag")
    test_systemd_service_configuration()
    print("[OK] test_systemd_service_configuration")
    test_gitignore_and_cookies_removed_from_disk()
    print("[OK] test_gitignore_and_cookies_removed_from_disk")
    test_deploy_guide_hardening()
    print("[OK] test_deploy_guide_hardening")
    print("[SUCCESS] Todos os testes do Bloco 4 passaram com sucesso!")
