"""
DOJOCHO - Testes automatizados do fluxo do Sensei em Gestão (/management),
contagem de treinos sincronizada e polimento de UI.
"""

import re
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
from app.models import Attendance, ClassSchedule, ClassSession, Dojo, User
from app.security.auth import create_access_token, hash_password

_PW_HASH = hash_password("secret123")


@pytest.fixture()
def sensei_mgmt_env(tmp_path):
    db_file = tmp_path / "sensei_mgmt.db"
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
        dojo1 = Dojo(id=1, name="Dojo Matriz", address="Rua A, 1", city="Rio de Janeiro")
        dojo2 = Dojo(id=2, name="Dojo Tijuca", address="Rua B, 2", city="Rio de Janeiro")
        db.add_all([dojo1, dojo2])
        db.flush()

        sensei_a = User(
            id=2, name="Sensei Tijuca", email="sensei2@dojocho.local", role="SENSEI",
            is_sensei=True, dojo_id=2, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
        )
        sensei_b = User(
            id=3, name="Sensei Matriz", email="sensei1@dojocho.local", role="SENSEI",
            is_sensei=True, dojo_id=1, belt_rank="5º Dan", is_active=True, password_hash=_PW_HASH,
        )
        stu_tijuca = User(
            id=10, name="Zeka das Couves", email="zeka@dojocho.local", role="STUDENT",
            dojo_id=2, supervisor_sensei_id=2, belt_rank="5º Kyu", is_active=True,
            total_attendances=0, photo_url=None, password_hash=_PW_HASH,
        )
        stu_matriz = User(
            id=11, name="Aluno Matriz", email="matriz@dojocho.local", role="STUDENT",
            dojo_id=1, supervisor_sensei_id=3, belt_rank="4º Kyu", is_active=True,
            total_attendances=0, photo_url="https://example.invalid/broken.jpg", password_hash=_PW_HASH,
        )
        db.add_all([sensei_a, sensei_b, stu_tijuca, stu_matriz])
        db.flush()

        dojo1.responsible_sensei_id = 3
        dojo2.responsible_sensei_id = 2

        sched = ClassSchedule(
            id=100, dojo_id=2, instructor_sensei_id=2,
            weekday="Segunda", start_time="19:30", end_time="21:00", title="Aikido Geral",
        )
        db.add(sched)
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
    token = create_access_token({
        "sub": "2", "email": "sensei2@dojocho.local", "name": "Sensei Tijuca",
        "role": "SENSEI", "dojo_id": 2,
    })
    client.cookies.set("access_token", token)

    try:
        yield client, SessionMaker
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_sensei_management_defaults_to_students_tab_and_own_dojo(sensei_mgmt_env):
    client, _ = sensei_mgmt_env

    r = client.get("/management")
    assert r.status_code == 200
    html = r.text

    # Aba Alunos & Praticantes ativa por padrão para Sensei
    assert 'id="tab-btn-alunos"' in html
    assert re.search(r'class="subnav-tab\s+active"\s+id="tab-btn-alunos"', html)
    assert re.search(r'id="tab-pane-alunos"\s+style="display:\s*block;"', html)
    assert re.search(r'id="tab-pane-dojos"\s+style="display:\s*none;"', html)

    # Filtro Dojo de Origem pré-seleciona o dojo do Sensei (id=2) mantendo "Todos os Dojos"
    assert '<option value="all" >Todos os Dojos</option>' in html
    assert '<option value="2" selected>Dojo Tijuca</option>' in html

    # Modal "+ Cadastrar Aluno/Sensei" restringe #new-dojo-id aos dojos do Sensei e pré-seleciona dojo 2
    new_dojo_block = re.search(r'<select id="new-dojo-id".*?</select>', html, re.S)
    assert new_dojo_block is not None
    assert 'value="2"' in new_dojo_block.group(0)
    assert "selected" in new_dojo_block.group(0)
    assert 'value="1"' not in new_dojo_block.group(0)

    # UI: Fallback de iniciais, largura mínima no seletor de Colunas, grid-cols-3 sincronizado e title no nome/email
    assert "member-avatar-initials" in html
    assert ">ZE<" in html  # Iniciais de Zeka das Couves sem foto
    assert "onerror=\"this.style.display='none'; this.nextElementSibling.style.display='inline-flex';\"" in html
    assert "linear-gradient(135deg, #3b82f6, #6366f1)" in html
    assert "min-width: 145px;" in html
    assert 'class="grid-dynamic grid-cols-3" id="grid-students"' in html
    assert 'class="grid-dynamic grid-cols-3" id="grid-senseis"' in html
    assert 'class="grid-dynamic grid-cols-3" id="grid-dojos"' in html
    assert "applyGridColumns('grid-students', this)" in html
    assert 'title="Zeka das Couves"' in html
    assert 'title="zeka@dojocho.local"' in html


def test_sensei_create_edit_delete_student_redirects_to_students_tab_preserving_dojo(sensei_mgmt_env):
    client, SessionMaker = sensei_mgmt_env

    # 1. Criar aluno -> redireciona para /management?tab=students&dojo_id=2
    r_create = client.post(
        "/api/users/create",
        data={
            "name": "Novo Aluno Tijuca",
            "email": "novo.tijuca@dojocho.local",
            "role": "STUDENT",
            "belt_rank": "Mukyu (Iniciante)",
            "dojo_id": "2",
            "supervisor_sensei_id": "2",
            "return_tab": "students",
            "return_dojo_id": "2",
        },
        follow_redirects=False,
    )
    assert r_create.status_code == 303
    assert r_create.headers["location"] == "/management?tab=students&dojo_id=2"

    db = SessionMaker()
    try:
        created = db.query(User).filter(User.email == "novo.tijuca@dojocho.local").first()
        assert created is not None
        new_id = created.id
    finally:
        db.close()

    # 2. Editar aluno -> redireciona para /management?tab=students&dojo_id=2
    r_update = client.post(
        f"/api/users/{new_id}/update",
        data={
            "name": "Novo Aluno Tijuca Editado",
            "email": "novo.tijuca@dojocho.local",
            "role": "STUDENT",
            "belt_rank": "5º Kyu - Amarela",
            "dojo_id": "2",
            "supervisor_sensei_id": "2",
            "total_attendances": "3",
            "return_tab": "students",
            "return_dojo_id": "2",
        },
        follow_redirects=False,
    )
    assert r_update.status_code == 303
    assert r_update.headers["location"] == "/management?tab=students&dojo_id=2"

    # 3. Excluir aluno via form -> redireciona para /management?tab=students&dojo_id=2
    r_delete = client.post(
        f"/api/users/{new_id}/delete?tab=students&dojo_id=2",
        follow_redirects=False,
    )
    assert r_delete.status_code == 303
    assert r_delete.headers["location"] == "/management?tab=students&dojo_id=2"


def test_management_student_attendance_count_syncs_with_realized_and_excludes_cancelled(sensei_mgmt_env):
    client, SessionMaker = sensei_mgmt_env

    db = SessionMaker()
    try:
        # 2 sessões REALIZADO (1 regular + 1 convidado) e 1 sessão CANCELADO
        s1 = ClassSession(schedule_id=100, dojo_id=2, date="2026-11-20", instructor_sensei_id=2, status="REALIZADO")
        s2 = ClassSession(schedule_id=100, dojo_id=1, date="2026-11-22", instructor_sensei_id=3, status="REALIZADO")
        s3 = ClassSession(schedule_id=100, dojo_id=2, date="2026-11-25", instructor_sensei_id=2, status="CANCELADO", notes="Sem treino")
        db.add_all([s1, s2, s3])
        db.flush()

        db.add_all([
            Attendance(session_id=s1.id, user_id=10, is_guest=False, guest_approved=True),
            Attendance(session_id=s2.id, user_id=10, is_guest=True, guest_approved=True),
            Attendance(session_id=s3.id, user_id=10, is_guest=False, guest_approved=True),
        ])
        db.commit()
    finally:
        db.close()

    # Card em /management deve exibir Total de Treinos = 2 (mesmo com user.total_attendances=0 e 1 sessão CANCELADO)
    r_mgmt = client.get("/management")
    assert r_mgmt.status_code == 200
    assert "Zeka das Couves" in r_mgmt.text
    assert 'Total de Treinos: <strong style="color: var(--accent-emerald); font-size: 0.95rem;">2</strong>' in r_mgmt.text

    # Endpoint (Ver aulas) deve retornar exatamente os mesmos 2 registros válidos
    r_att = client.get("/api/users/10/attendances")
    assert r_att.status_code == 200
    data = r_att.json()
    assert data["total_attendances"] == 2
    assert data["records_count"] == 2
    assert {rec["date_raw"] for rec in data["attendances"]} == {"2026-11-20", "2026-11-22"}


def test_management_alphabetical_sorting_with_accents(sensei_mgmt_env):
    client, SessionMaker = sensei_mgmt_env

    db = SessionMaker()
    try:
        db.add_all([
            User(
                name="Érica Silva", email="erica@dojocho.local", role="STUDENT",
                dojo_id=2, supervisor_sensei_id=2, belt_rank="5º Kyu", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                name="Álvaro Souza", email="alvaro@dojocho.local", role="STUDENT",
                dojo_id=2, supervisor_sensei_id=2, belt_rank="4º Kyu", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                name="Bruno Costa", email="bruno@dojocho.local", role="STUDENT",
                dojo_id=2, supervisor_sensei_id=2, belt_rank="3º Kyu", is_active=True, password_hash=_PW_HASH,
            ),
            User(
                name="Ícaro Mendes", email="icaro@dojocho.local", role="STUDENT",
                dojo_id=2, supervisor_sensei_id=2, belt_rank="2º Kyu", is_active=True, password_hash=_PW_HASH,
            ),
        ])
        db.commit()
    finally:
        db.close()

    r = client.get("/management?tab=students&dojo_id=2")
    assert r.status_code == 200
    html = r.text

    expected_order = ["Álvaro Souza", "Bruno Costa", "Érica Silva", "Ícaro Mendes", "Zeka das Couves"]
    positions = [html.index(f'title="{name}"') for name in expected_order]
    assert positions == sorted(positions)


def test_management_default_status_filter_is_active(sensei_mgmt_env):
    client, SessionMaker = sensei_mgmt_env

    db = SessionMaker()
    try:
        db.add(User(
            name="Aluno Inativo Teste", email="inativo@dojocho.local", role="STUDENT",
            dojo_id=2, supervisor_sensei_id=2, belt_rank="5º Kyu", is_active=False, password_hash=_PW_HASH,
        ))
        db.commit()
    finally:
        db.close()

    # Sem query param status -> inicia em Alunos Ativos (active selected) e oculta inativos
    r_default = client.get("/management")
    assert r_default.status_code == 200
    assert '<option value="active" selected>Alunos Ativos</option>' in r_default.text
    assert 'data-status="inactive"' in r_default.text  # presente no DOM para troca dinâmica
    assert 'style="min-width: 0; width: 100%; box-sizing: border-box; overflow: hidden; display: none;"' in r_default.text

    # Com status=ALL -> Todos os Status selecionado
    r_all = client.get("/management?tab=students&dojo_id=2&status=ALL")
    assert r_all.status_code == 200
    assert '<option value="all" selected>Todos os Status</option>' in r_all.text

    # Com status=INACTIVE -> Alunos Inativos selecionado
    r_inact = client.get("/management?tab=students&dojo_id=2&status=INACTIVE")
    assert r_inact.status_code == 200
    assert '<option value="inactive" selected>Alunos Inativos</option>' in r_inact.text


def test_delete_sensei_preserves_senseis_tab_redirect(sensei_mgmt_env):
    client, SessionMaker = sensei_mgmt_env

    db = SessionMaker()
    try:
        admin_user = User(
            name="Admin Teste",
            email="admin.teste@dojocho.local",
            role="ADMIN",
            is_sensei=True,
            belt_rank="4º Dan",
            is_active=True,
            password_hash=_PW_HASH,
        )
        sensei_extra = User(
            name="Sensei Extra",
            email="sensei.extra@dojocho.local",
            role="SENSEI",
            is_sensei=True,
            dojo_id=2,
            belt_rank="2º Dan",
            is_active=True,
            password_hash=_PW_HASH,
        )
        db.add_all([admin_user, sensei_extra])
        db.commit()
        db.refresh(admin_user)
        db.refresh(sensei_extra)
        admin_user_id = admin_user.id
        sensei_id = sensei_extra.id
    finally:
        db.close()

    token = create_access_token(
        data={
            "sub": str(admin_user_id),
            "email": "admin.teste@dojocho.local",
            "role": "ADMIN",
            "name": "Admin Teste",
        }
    )
    client.cookies.set("access_token", token)

    # Exclusão via form/redirect sem tab explícito deve usar fallback senseis pelo role
    r_del = client.post(
        f"/api/users/{sensei_id}/delete",
        data={"return_tab": "senseis"},
        follow_redirects=False,
    )
    assert r_del.status_code == 303
    assert r_del.headers["location"] == "/management?tab=senseis"

    # Carregamento com ?tab=senseis ou ?view=senseis ativa a aba Senseis & Instrutores
    r_page = client.get("/management?tab=senseis")
    assert r_page.status_code == 200
    assert re.search(r'class="subnav-tab\s+active"\s+id="tab-btn-senseis"', r_page.text)


