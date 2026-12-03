"""
DOJOCHO - Testes automatizados da seção Tarefas da Organização e grid em Eventos (/events).
"""

import json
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
from app.models import Dojo, Event, EventTask, User
from app.security.auth import create_access_token, hash_password

_PW_HASH = hash_password("secret123")


@pytest.fixture()
def events_vis_env(tmp_path):
    db_file = tmp_path / "events_vis.db"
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
        dojo = Dojo(id=1, name="Dojo Matriz", address="Rua A, 1", city="Rio de Janeiro")
        db.add(dojo)
        db.flush()

        admin = User(
            id=1, name="Admin Teste", email="admin@ev.local", role="ADMIN",
            is_sensei=True, dojo_id=1, belt_rank="6º Dan", is_active=True, password_hash=_PW_HASH,
        )
        sensei = User(
            id=2, name="Sensei Teste", email="sensei@ev.local", role="SENSEI",
            is_sensei=True, dojo_id=1, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
        )
        student = User(
            id=10, name="LEONARDO MANGUEIRA PONTES", email="leo@ev.local", role="STUDENT",
            dojo_id=1, supervisor_sensei_id=2, belt_rank="3º Kyu", is_active=True, password_hash=_PW_HASH,
        )
        db.add_all([admin, sensei, student])
        db.flush()

        ev = Event(
            id=50,
            title="Seminário RioAiki",
            description="Treino especial",
            date_time="2026-12-10 19:00",
            location="Dojo Matriz",
            main_sensei_id=2,
            price=0.0,
            status="UPCOMING",
        )
        db.add(ev)
        db.flush()

        task = EventTask(
            id=70,
            event_id=50,
            assigned_user_id=10,
            description="Organizar tatames e recepção",
            due_date="2026-12-09",
            is_completed=False,
        )
        db.add(task)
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

    try:
        yield client
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _set_role_cookie(client: TestClient, sub: str, role: str, name: str):
    token = create_access_token({"sub": sub, "email": f"{role.lower()}@ev.local", "name": name, "role": role, "dojo_id": 1})
    client.cookies.set("access_token", token)


def test_events_tasks_hidden_for_student_and_visible_for_admin_sensei(events_vis_env):
    client = events_vis_env

    # 1. STUDENT não vê a seção "Tarefas da Organização" nos cards nem tarefas no HTML
    _set_role_cookie(client, "10", "STUDENT", "LEONARDO MANGUEIRA PONTES")
    r_stu = client.get("/events")
    assert r_stu.status_code == 200
    assert "Tarefas da Organização (" not in r_stu.text
    assert "Organizar tatames e recepção" not in r_stu.text
    assert 'class="grid-dynamic grid-cols-3" id="grid-events"' in r_stu.text

    # STUDENT recebe 403 ao tentar alternar ou excluir tarefa (mesmo sendo assigned_user_id)
    r_toggle_stu = client.post("/api/events/50/tasks/70/toggle", follow_redirects=False)
    assert r_toggle_stu.status_code == 403
    r_del_stu = client.post("/api/events/50/tasks/70/delete", follow_redirects=False)
    assert r_del_stu.status_code == 403

    # 2. SENSEI vê "Tarefas da Organização"
    _set_role_cookie(client, "2", "SENSEI", "Sensei Teste")
    r_sensei = client.get("/events")
    assert r_sensei.status_code == 200
    assert "Tarefas da Organização" in r_sensei.text
    assert "Organizar tatames e recepção" in r_sensei.text

    # 3. ADMIN vê "Tarefas da Organização"
    _set_role_cookie(client, "1", "ADMIN", "Admin Teste")
    r_admin = client.get("/events")
    assert r_admin.status_code == 200
    assert "Tarefas da Organização" in r_admin.text
    assert "Organizar tatames e recepção" in r_admin.text


def test_event_edit_modal_safe_json_and_rsvp_register_cancel_flow(events_vis_env):
    client = events_vis_env

    # 1. SENSEI edita evento com descrição multilinha, aspas e parênteses
    _set_role_cookie(client, "2", "SENSEI", "Sensei Teste")
    multiline_desc = "Seminário 'Especial' (Sábado)\nTrazer bokken e jo.\n\"Pontualidade\"!"
    r_upd = client.post(
        "/api/events/50/update",
        data={
            "title": "Seminário RioAiki (Atualizado)",
            "date_time": "2026-12-10T19:00",
            "location": "Dojo Matriz",
            "main_sensei_id": "2",
            "description": multiline_desc,
            "price": "50.0",
        },
        follow_redirects=False,
    )
    assert r_upd.status_code == 303

    r_page = client.get("/events")
    assert r_page.status_code == 200
    assert 'onclick="openEditEventModalById(50)"' in r_page.text
    assert 'onclick="openEventAttendeesModal(50)"' in r_page.text

    m = re.search(r'<script id="events-modal-data" type="application/json">(.*?)</script>', r_page.text, re.S)
    assert m is not None
    modal_data = json.loads(m.group(1))
    assert modal_data["50"]["title"] == "Seminário RioAiki (Atualizado)"
    assert modal_data["50"]["description"] == multiline_desc

    # 2. STUDENT inscreve-se -> botão vira "Inscrito (Cancelar)", mas CONFIRMADOS e lista de inscritos ficam ocultos para STUDENT
    _set_role_cookie(client, "10", "STUDENT", "LEONARDO MANGUEIRA PONTES")
    r_before = client.get("/events")
    assert "0 Confirmados" not in r_before.text
    assert 'id="modal-event-attendees"' not in r_before.text
    assert 'onclick="openEventAttendeesModal(' not in r_before.text
    assert "Inscrever-se" in r_before.text

    r_reg = client.post("/api/events/50/register", follow_redirects=False)
    assert r_reg.status_code == 303

    r_after_reg = client.get("/events")
    assert "1 Confirmados" not in r_after_reg.text
    assert "Inscrito (Cancelar)" in r_after_reg.text
    assert 'action="/api/events/50/cancel"' in r_after_reg.text

    m2 = re.search(r'<script id="events-modal-data" type="application/json">(.*?)</script>', r_after_reg.text, re.S)
    modal_data2 = json.loads(m2.group(1))
    assert modal_data2["50"]["presences"] == []  # Não exposto para STUDENT

    # STUDENT recebe HTTP 403 ao tentar acessar diretamente a lista de inscritos
    r_att_stu = client.get("/api/events/50/attendees")
    assert r_att_stu.status_code == 403

    # Para SENSEI, o contador "1 Confirmados", o endpoint /attendees e o fallback de iniciais aparecem normalmente
    _set_role_cookie(client, "2", "SENSEI", "Sensei Teste")
    r_sensei_reg = client.get("/events")
    assert "1 Confirmados" in r_sensei_reg.text
    assert 'onclick="openEventAttendeesModal(50)"' in r_sensei_reg.text
    assert "participant-avatar-initials" in r_sensei_reg.text
    assert "linear-gradient(135deg, #3b82f6, #6366f1)" in r_sensei_reg.text

    r_att_sensei = client.get("/api/events/50/attendees")
    assert r_att_sensei.status_code == 200
    att_json = r_att_sensei.json()
    assert len(att_json["presences"]) == 1
    assert att_json["presences"][0]["user_name"] == "LEONARDO MANGUEIRA PONTES"
    assert att_json["presences"][0]["user_dojo"] == "Dojo Matriz"

    # 3. STUDENT cancela inscrição -> volta para "Inscrever-se" e contador para SENSEI volta a 0 Confirmados
    _set_role_cookie(client, "10", "STUDENT", "LEONARDO MANGUEIRA PONTES")
    r_cancel = client.post("/api/events/50/cancel", follow_redirects=False)
    assert r_cancel.status_code == 303

    r_after_cancel = client.get("/events")
    assert "Inscrito (Cancelar)" not in r_after_cancel.text
    assert "Inscrever-se" in r_after_cancel.text

    _set_role_cookie(client, "2", "SENSEI", "Sensei Teste")
    assert "0 Confirmados" in client.get("/events").text

    # 4. Reinscreve e valida remoção por SENSEI (e bloqueio 403 se STUDENT tentar remover outro)
    _set_role_cookie(client, "10", "STUDENT", "LEONARDO MANGUEIRA PONTES")
    client.post("/api/events/50/register", follow_redirects=False)

    _set_role_cookie(client, "2", "SENSEI", "Sensei Teste")
    r_after_reg2 = client.get("/events")
    m3 = re.search(r'<script id="events-modal-data" type="application/json">(.*?)</script>', r_after_reg2.text, re.S)
    presence_id = json.loads(m3.group(1))["50"]["presences"][0]["id"]

    _set_role_cookie(client, "10", "STUDENT", "LEONARDO MANGUEIRA PONTES")
    r_rm_stu = client.post(f"/api/events/50/presences/{presence_id}/remove", follow_redirects=False)
    assert r_rm_stu.status_code == 403

    _set_role_cookie(client, "2", "SENSEI", "Sensei Teste")
    r_rm_sensei = client.post(f"/api/events/50/presences/{presence_id}/remove", follow_redirects=False)
    assert r_rm_sensei.status_code == 303
    assert "0 Confirmados" in client.get("/events").text


def test_global_dojocho_confirm_modal_replaces_native_dialogs(events_vis_env):
    client = events_vis_env
    _set_role_cookie(client, "1", "ADMIN", "Admin Teste")
    html = client.get("/events").text

    assert 'id="dojocho-confirm-modal"' in html
    assert "RioAiki DOJOCHO" in html
    assert "window.dojochoConfirm" in html
    assert "window.dojochoAlert" in html
    assert 'data-confirm="Excluir este evento?"' in html

    # Nenhum confirm(...) ou alert(...) nativo remanescente nos templates ou app.js
    for p in list((ROOT_DIR / "app" / "templates").glob("*.html")) + list((ROOT_DIR / "app" / "static" / "js").glob("*.js")):
        content = p.read_text(encoding="utf-8")
        assert re.search(r"\b(?:confirm|alert)\s*\(", content) is None, f"Diálogo nativo encontrado em {p}"


def test_all_dynamic_grids_synced_with_columns_select_on_initial_load(events_vis_env):
    client = events_vis_env
    _set_role_cookie(client, "1", "ADMIN", "Admin Teste")

    for path, grid_ids in [
        ("/events", ["grid-events"]),
        ("/classifieds", ["grid-classifieds"]),
        ("/management", ["grid-dojos", "grid-senseis", "grid-students"]),
    ]:
        html = client.get(path).text
        assert "window.syncAllDynamicGrids" in html
        for gid in grid_ids:
            assert f'data-target-grid="{gid}"' in html
            assert f'class="grid-dynamic grid-cols-3" id="{gid}"' in html
            assert "grid-template-columns: repeat(3, minmax(0, 1fr))" in html
