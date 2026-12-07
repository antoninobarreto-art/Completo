"""
DOJOCHO - Testes de UI, contraste e textos nas telas de Classificados, Eventos e Financeiro.
"""

import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.models import Classified, Dojo, Event, User
from app.security.auth import create_access_token, hash_password

_PW_HASH = hash_password("secret123")


@pytest.fixture()
def ui_env(tmp_path):
    db_file = tmp_path / "ui_copy.db"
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
        dojo = Dojo(id=1, name="Dojo Copacabana", address="Rua A", city="Rio de Janeiro")
        db.add(dojo)
        db.flush()

        sensei = User(
            id=2, name="Sensei Teste", email="sensei@ui.local", role="SENSEI",
            is_sensei=True, dojo_id=1, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
        )
        stu = User(
            id=10, name="Aluno Teste", email="stu@ui.local", role="STUDENT",
            dojo_id=1, supervisor_sensei_id=2, belt_rank="5º Kyu", is_active=True, password_hash=_PW_HASH,
        )
        db.add_all([sensei, stu])
        db.flush()
        dojo.responsible_sensei_id = sensei.id

        db.add(Classified(
            id=1, author_id=2, title="Faixa Preta", category="Acessórios",
            price=60.0, description="Nova", status="APPROVED",
        ))
        db.add(Event(
            id=1, title="Seminário Sem Capa", description="Desc",
            date_time="2026-12-20T09:00", location="Copacabana",
            main_sensei_id=2, price=0.0, photo_url=None,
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
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _cookie(uid: int, role: str) -> str:
    return create_access_token({
        "sub": str(uid), "email": f"u{uid}@ui.local", "name": f"User {uid}",
        "role": role, "belt_rank": "5º Kyu", "dojo_id": 1,
    })


def test_classifieds_price_badge_high_contrast(ui_env):
    client = ui_env
    client.cookies.set("access_token", _cookie(10, "STUDENT"))
    html = client.get("/classifieds").text
    assert "rgba(15, 23, 42, 0.92)" in html
    assert "#34d399" in html
    assert "R$ 60.00" in html


def test_events_fallback_banner_contrast_and_columns_width(ui_env):
    client = ui_env
    client.cookies.set("access_token", _cookie(10, "STUDENT"))
    html = client.get("/events").text
    assert 'class="event-cover-fallback"' in html
    assert "EVENTO RIOAIKI" in html
    assert "color: #f8fafc" in html
    assert "min-width: 135px" in html
    assert "unsplash.com/photo-1518611012118" not in html


def test_financial_titles_student_vs_sensei(ui_env):
    client = ui_env
    client.cookies.set("access_token", _cookie(10, "STUDENT"))
    html_stu = client.get("/financial/my-tuition").text
    assert "Minha Mensalidade &amp; Histórico Financeiro" in html_stu or "Minha Mensalidade & Histórico Financeiro" in html_stu
    assert "Acompanhe sua situação financeira, mensalidades e taxas de exames." in html_stu
    assert "Informações Financeiras dos Alunos" not in html_stu

    client.cookies.set("access_token", _cookie(2, "SENSEI"))
    html_sen = client.get("/financial?view=students").text
    assert "Informações Financeiras dos Alunos" in html_sen
    assert "Minha Mensalidade &amp; Histórico Financeiro" not in html_sen
