"""
DOJOCHO - Testes automatizados do card 'Aniversariantes do Mês' no Dashboard (/).
"""

import datetime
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
from app.models import Dojo, User
from app.security.auth import create_access_token, hash_password

_PW_HASH = hash_password("secret123")


@pytest.fixture()
def dash_env(tmp_path):
    db_file = tmp_path / "dash_birthdays.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    today = datetime.date.today()
    mm = f"{today.month:02d}"
    other_mm = f"{(today.month % 12) + 1:02d}"

    db = SessionMaker()
    try:
        d1 = Dojo(id=1, name="Dojo Copacabana", address="Rua A", city="Rio de Janeiro")
        d2 = Dojo(id=2, name="Dojo Ipanema", address="Rua B", city="Rio de Janeiro")
        db.add_all([d1, d2])
        db.flush()

        members = [
            # Sensei com formato ISO YYYY-MM-DD no dia 19
            User(
                id=1, name="Antonino Sensei", email="antonino@test.local", role="SENSEI",
                is_sensei=True, dojo_id=1, belt_rank="3º Dan", is_active=True,
                birth_date=f"1964-{mm}-19", password_hash=_PW_HASH,
            ),
            # Aluno no dia 03 (DD/MM/YYYY)
            User(
                id=2, name="Aluno Dia 03", email="a03@test.local", role="STUDENT",
                dojo_id=2, belt_rank="5º Kyu", is_active=True,
                birth_date=f"03/{mm}/1995", password_hash=_PW_HASH,
            ),
            # Admin no dia 25 (DD/MM) sem dojo vinculado
            User(
                id=3, name="Admin Dia 25", email="adm25@test.local", role="ADMIN",
                dojo_id=None, belt_rank="5º Dan", is_active=True,
                birth_date=f"25/{mm}", password_hash=_PW_HASH,
            ),
            # Inativo no mês atual -> NÃO deve aparecer
            User(
                id=4, name="Aluno Inativo", email="inativo@test.local", role="STUDENT",
                dojo_id=1, belt_rank="4º Kyu", is_active=False,
                birth_date=f"10/{mm}/1990", password_hash=_PW_HASH,
            ),
            # Outro mês -> NÃO deve aparecer
            User(
                id=5, name="Outro Mes", email="outro@test.local", role="SENSEI",
                is_sensei=True, dojo_id=1, belt_rank="2º Dan", is_active=True,
                birth_date=f"1980-{other_mm}-15", password_hash=_PW_HASH,
            ),
        ]
        db.add_all(members)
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
    client = TestClient(app)
    token = create_access_token({"sub": "1", "email": "antonino@test.local", "name": "Antonino Sensei", "role": "SENSEI", "dojo_id": 1})
    client.cookies.set("access_token", token)
    try:
        yield client, mm
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_dashboard_birthdays_include_sensei_and_admin_sorted_by_day(dash_env):
    client, mm = dash_env
    r = client.get("/")
    assert r.status_code == 200
    html = r.text

    assert "Aluno Dia 03" in html
    assert "Antonino Sensei" in html
    assert "Admin Dia 25" in html
    assert "Aluno Inativo" not in html
    assert "Outro Mes" not in html

    # Formatação DD/MM/AAAA para ISO e subtítulos com cargo/graduação/dojo
    assert f"19/{mm}/1964" in html
    assert "Sensei · 3º Dan · Dojo Copacabana" in html
    assert "Administrador · 5º Dan · Grupo RioAiki" in html
    assert "5º Kyu · Dojo Ipanema" in html

    # Ordenação crescente pelo dia do mês dentro do card #aniversariantes: 03 -> 19 -> 25
    card_html = html[html.index('id="aniversariantes"'):]
    pos_03 = card_html.index("Aluno Dia 03")
    pos_19 = card_html.index("Antonino Sensei")
    pos_25 = card_html.index("Admin Dia 25")
    assert pos_03 < pos_19 < pos_25
