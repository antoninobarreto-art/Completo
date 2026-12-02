"""
DOJOCHO - Testes automatizados de visibilidade, badge e cards do Mural de Classificados (/classifieds).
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
from app.models import Classified, Dojo, User
from app.security.auth import create_access_token, hash_password

_PW_HASH = hash_password("secret123")


@pytest.fixture()
def class_env(tmp_path):
    db_file = tmp_path / "classifieds_test.db"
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
            id=2, name="Sensei Moderador", email="sensei@class.local", role="SENSEI",
            is_sensei=True, dojo_id=1, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
        )
        stu1 = User(
            id=10, name="Aluno Autor", email="autor@class.local", role="STUDENT",
            dojo_id=1, supervisor_sensei_id=2, belt_rank="5º Kyu", is_active=True, password_hash=_PW_HASH,
        )
        stu2 = User(
            id=11, name="Aluno Visitante", email="visitante@class.local", role="STUDENT",
            dojo_id=1, supervisor_sensei_id=2, belt_rank="4º Kyu", is_active=True, password_hash=_PW_HASH,
        )
        db.add_all([sensei, stu1, stu2])
        db.flush()

        # Anúncio criado pelo aluno 10 ainda pendente de moderação
        ad = Classified(
            id=501,
            author_id=10,
            title="Dogi Trançado A2 Semi-Novo",
            category="Dogi/Kimono",
            price=280.0,
            description="Dogi branco reforçado, usado apenas 3 vezes em treino, sem manchas.",
            status="PENDING_SENSEI",
        )
        db.add(ad)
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


def _cookie(uid: int, role: str, name: str) -> str:
    return create_access_token({
        "sub": str(uid), "email": f"u{uid}@class.local", "name": name,
        "role": role, "belt_rank": "5º Kyu", "dojo_id": 1,
    })


def test_student_does_not_see_moderation_badge_and_author_sees_pending_section(class_env):
    client = class_env

    # 1. Outro aluno (não autor) vê 0 anúncios publicados e NENHUM badge vermelho de moderação
    client.cookies.set("access_token", _cookie(11, "STUDENT", "Aluno Visitante"))
    r_other = client.get("/classifieds")
    assert r_other.status_code == 200
    html_other = r_other.text
    assert "Nenhum anúncio publicado no momento." in html_other
    assert 'class="nav-badge"' not in html_other
    assert "Meus Anúncios em Análise" not in html_other
    assert "Dogi Trançado A2 Semi-Novo" not in html_other
    assert "min-width: 135px" in html_other

    # Também na Home (/) não deve exibir badge de moderação para STUDENT
    assert 'class="nav-badge"' not in client.get("/").text

    # 2. Aluno autor vê seu anúncio na seção própria "Meus Anúncios em Análise" com status e descrição
    client.cookies.set("access_token", _cookie(10, "STUDENT", "Aluno Autor"))
    r_author = client.get("/classifieds")
    assert r_author.status_code == 200
    html_author = r_author.text
    assert 'class="nav-badge"' not in html_author
    assert "Meus Anúncios em Análise (1)" in html_author
    assert "Aguardando Aprovação" in html_author
    assert "Dogi Trançado A2 Semi-Novo" in html_author
    assert "Dogi branco reforçado, usado apenas 3 vezes em treino, sem manchas." in html_author


def test_sensei_sees_badge_and_approved_ad_appears_in_active_cards(class_env):
    client = class_env

    # 1. Sensei vê badge (1) e painel de moderação
    client.cookies.set("access_token", _cookie(2, "SENSEI", "Sensei Moderador"))
    r_sensei = client.get("/classifieds")
    assert r_sensei.status_code == 200
    assert 'class="nav-badge"' in r_sensei.text
    assert "Anúncios de Alunos Aguardando sua Aprovação (1)" in r_sensei.text

    # 2. Sensei aprova o anúncio
    r_approve = client.post("/api/classifieds/501/status?status=APPROVED")
    assert r_approve.status_code == 200

    # 3. Após aprovação, anúncio aparece em Anúncios Ativos para qualquer aluno com descrição completa, autor e dojo
    client.cookies.set("access_token", _cookie(11, "STUDENT", "Aluno Visitante"))
    r_student_after = client.get("/classifieds")
    assert r_student_after.status_code == 200
    html_after = r_student_after.text
    assert "Nenhum anúncio publicado no momento." not in html_after
    assert "Dogi Trançado A2 Semi-Novo" in html_after
    assert "Dogi branco reforçado, usado apenas 3 vezes em treino, sem manchas." in html_after
    assert "R$ 280.00" in html_after
    assert "Dogi/Kimono" in html_after
    assert "Aluno Autor" in html_after
    assert "Dojo Copacabana" in html_after
    assert 'class="nav-badge"' not in html_after

    # 4. Badge de moderação do Sensei zera após aprovação
    client.cookies.set("access_token", _cookie(2, "SENSEI", "Sensei Moderador"))
    assert 'class="nav-badge"' not in client.get("/classifieds").text
