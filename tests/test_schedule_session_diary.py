"""
DOJOCHO - Testes automatizados do Diário de Aula (/schedule e /api/sessions/create-with-attendance).

Cobre:
1. Persistência e exibição de observações da aula (`notes`) na criação e edição.
2. Upload e persistência de `photo_file` e `doc_file` sem sobrescrita acidental ao editar apenas presenças.
3. Registro, contagem e listagem de visitante externo sem cadastro (`ClassSessionExternalGuest`).
4. Ajuste de texto do título do modal ("Diário de Aula: ...").
"""

import io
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
from app.models import (
    Attendance,
    ClassSchedule,
    ClassSession,
    ClassSessionExternalGuest,
    Dojo,
    User,
)
from app.routes.schedule import _today_sao_paulo
from app.security.auth import create_access_token, hash_password

_PW_HASH = hash_password("secret123")
PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00"
    b"\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)
JPG_MIN = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
PDF_MIN = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


@pytest.fixture()
def diary_env(tmp_path):
    db_file = tmp_path / "diary_test.db"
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
        dojo = Dojo(id=101, name="Dojo Copacabana", address="Rua A, 1", city="Rio de Janeiro")
        db.add(dojo)
        db.flush()

        sensei = User(
            id=2, name="Sensei Teste", email="sensei@diary.local", role="SENSEI",
            is_sensei=True, dojo_id=101, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
        )
        stu1 = User(
            id=10, name="Aluno Um", email="a1@diary.local", role="STUDENT",
            dojo_id=101, supervisor_sensei_id=2, belt_rank="5º Kyu", is_active=True, password_hash=_PW_HASH,
        )
        stu2 = User(
            id=11, name="Aluno Dois", email="a2@diary.local", role="STUDENT",
            dojo_id=101, supervisor_sensei_id=2, belt_rank="4º Kyu", is_active=True, password_hash=_PW_HASH,
        )
        db.add_all([sensei, stu1, stu2])
        db.flush()
        dojo.responsible_sensei_id = 2

        sched = ClassSchedule(
            id=201, dojo_id=101, instructor_sensei_id=2,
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
        "sub": "2", "email": "sensei@diary.local", "name": "Sensei Teste",
        "role": "SENSEI", "dojo_id": 101,
    })
    client.cookies.set("access_token", token)

    created_uploads: list[Path] = []
    try:
        yield client, SessionMaker, created_uploads
    finally:
        for p in created_uploads:
            p.unlink(missing_ok=True)
        app.dependency_overrides.clear()
        engine.dispose()


def _extract_sessions_modal_data(html: str) -> dict:
    match = re.search(r"const SESSIONS_MODAL_DATA = (\{.*?\});", html, re.S)
    assert match is not None, "SESSIONS_MODAL_DATA nao encontrado no HTML de /schedule"
    return json.loads(match.group(1))


def test_session_notes_persistence_and_modal_prefill(diary_env):
    client, SessionMaker, _ = diary_env
    today_iso = _today_sao_paulo().isoformat()

    # 1. Cria sessão com observações (incluindo acentos, aspas e quebra de linha)
    notes_v1 = "Katatetori Ikkyo (Omote & Ura)\nFoco em 'irimi' e postura."
    r1 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "date": today_iso,
            "notes": notes_v1,
            "student_ids": ["10"],
            "single_class_guest_student_id": "",
        },
        follow_redirects=False,
    )
    assert r1.status_code == 303

    r_page1 = client.get("/schedule")
    assert r_page1.status_code == 200
    modal_data1 = _extract_sessions_modal_data(r_page1.text)
    assert "201" in modal_data1
    assert modal_data1["201"]["notes"] == notes_v1
    assert modal_data1["201"]["attended_user_ids"] == [10]
    sess_id = modal_data1["201"]["session_id"]

    # 2. Reabre e edita observações sem duplicar sessão nem contagem de presença do aluno 10
    notes_v2 = "Nikyo e Sankyo revisados."
    r2 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "notes": notes_v2,
            "student_ids": ["10", "11"],
            "single_class_guest_student_id": "",
        },
        follow_redirects=False,
    )
    assert r2.status_code == 303

    db = SessionMaker()
    try:
        sessions = db.query(ClassSession).filter(ClassSession.schedule_id == 201).all()
        assert len(sessions) == 1
        assert sessions[0].notes == notes_v2
        assert db.query(User).filter(User.id == 10).first().total_attendances == 1
        assert db.query(User).filter(User.id == 11).first().total_attendances == 1
    finally:
        db.close()

    modal_data2 = _extract_sessions_modal_data(client.get("/schedule").text)
    assert modal_data2["201"]["notes"] == notes_v2
    assert set(modal_data2["201"]["attended_user_ids"]) == {10, 11}


def test_session_attachments_persist_and_are_preserved_on_edit(diary_env):
    client, SessionMaker, created_uploads = diary_env
    today_iso = _today_sao_paulo().isoformat()

    # 1. Upload inicial de foto PNG + documento PDF
    r1 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "date": today_iso,
            "notes": "Aula com anexos",
            "student_ids": ["10"],
            "single_class_guest_student_id": "",
        },
        files={
            "photo_file": ("treino.png", io.BytesIO(PNG_1X1), "image/png"),
            "doc_file": ("plano.pdf", io.BytesIO(PDF_MIN), "application/pdf"),
        },
        follow_redirects=False,
    )
    assert r1.status_code == 303

    modal_data1 = _extract_sessions_modal_data(client.get("/schedule").text)
    photo_url_1 = modal_data1["201"]["photo_url"]
    doc_url_1 = modal_data1["201"]["document_url"]
    assert photo_url_1.startswith("/static/uploads/sessions/photo_") and photo_url_1.endswith(".png")
    assert doc_url_1.startswith("/static/uploads/sessions/doc_") and doc_url_1.endswith(".pdf")

    photo_path_1 = ROOT_DIR / "app" / photo_url_1.lstrip("/")
    doc_path_1 = ROOT_DIR / "app" / doc_url_1.lstrip("/")
    created_uploads.extend([photo_path_1, doc_path_1])
    assert photo_path_1.exists()
    assert doc_path_1.exists()

    # 2. Edita apenas a lista de presença sem enviar novos arquivos -> anexos preservados!
    sess_id = modal_data1["201"]["session_id"]
    r2 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "notes": "Aula com anexos",
            "student_ids": ["10", "11"],
        },
        follow_redirects=False,
    )
    assert r2.status_code == 303

    modal_data2 = _extract_sessions_modal_data(client.get("/schedule").text)
    assert modal_data2["201"]["photo_url"] == photo_url_1
    assert modal_data2["201"]["document_url"] == doc_url_1

    # 3. Substitui apenas a foto por um JPG -> foto muda, documento permanece
    r3 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "notes": "Foto substituída",
            "student_ids": ["10", "11"],
        },
        files={"photo_file": ("nova.jpg", io.BytesIO(JPG_MIN), "image/jpeg")},
        follow_redirects=False,
    )
    assert r3.status_code == 303

    modal_data3 = _extract_sessions_modal_data(client.get("/schedule").text)
    photo_url_3 = modal_data3["201"]["photo_url"]
    assert photo_url_3 != photo_url_1 and photo_url_3.endswith(".jpg")
    assert modal_data3["201"]["document_url"] == doc_url_1
    created_uploads.append(ROOT_DIR / "app" / photo_url_3.lstrip("/"))


def test_external_guest_persisted_listed_and_counted(diary_env):
    client, SessionMaker, _ = diary_env
    today_iso = _today_sao_paulo().isoformat()

    # 1. Registra aula com 1 aluno cadastrado + 1 visitante externo sem cadastro
    r1 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "date": today_iso,
            "notes": "Treino aberto",
            "student_ids": ["10"],
            "single_class_guest_student_id": "",
            "single_class_guest_name": "Marcos Souza (Visitante SP)",
            "external_guests_submitted": "1",
        },
        follow_redirects=False,
    )
    assert r1.status_code == 303

    r_page1 = client.get("/schedule")
    assert r_page1.status_code == 200
    # 1 aluno + 1 visitante externo = 2 presentes sobre 2 alunos ativos do dojo -> 2/2 (100%)
    assert "2/2 (100%)" in r_page1.text

    modal_data1 = _extract_sessions_modal_data(r_page1.text)
    assert modal_data1["201"]["notes"] == "Treino aberto"  # notes limpo, sem tag artificial
    ext_guests = modal_data1["201"]["external_guests"]
    assert len(ext_guests) == 1
    assert ext_guests[0]["name"] == "Marcos Souza (Visitante SP)"
    guest_id_1 = ext_guests[0]["id"]
    sess_id = modal_data1["201"]["session_id"]

    # 2. Reabre e adiciona um segundo visitante externo mantendo o primeiro
    r2 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "notes": "Treino aberto",
            "student_ids": ["10"],
            "external_guests_submitted": "1",
            "keep_external_guest_ids": [str(guest_id_1)],
            "single_class_guest_name": "Ana Lima (Visitante RJ)",
        },
        follow_redirects=False,
    )
    assert r2.status_code == 303

    modal_data2 = _extract_sessions_modal_data(client.get("/schedule").text)
    names2 = [g["name"] for g in modal_data2["201"]["external_guests"]]
    assert names2 == ["Marcos Souza (Visitante SP)", "Ana Lima (Visitante RJ)"]

    # 3. Remove o primeiro visitante mantendo o segundo
    guest_id_2 = modal_data2["201"]["external_guests"][1]["id"]
    r3 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "notes": "Treino aberto",
            "student_ids": ["10"],
            "external_guests_submitted": "1",
            "keep_external_guest_ids": [str(guest_id_2)],
        },
        follow_redirects=False,
    )
    assert r3.status_code == 303

    db = SessionMaker()
    try:
        remaining = db.query(ClassSessionExternalGuest).filter(ClassSessionExternalGuest.session_id == sess_id).all()
        assert [g.name for g in remaining] == ["Ana Lima (Visitante RJ)"]
    finally:
        db.close()


def test_modal_title_ui_copy_is_diario_de_aula(diary_env):
    client, _, _ = diary_env
    html = client.get("/schedule").text
    assert "Diário de Aula: ' + title + ' (' + dojoName + ')'" in html
    assert "' Chamada: ' + title" not in html
    assert "id=\"modal-photo-preview\"" in html
    assert "id=\"modal-doc-preview\"" in html
    assert "id=\"modal-external-guests-box\"" in html
    assert "id=\"modal-remove-photo\"" in html
    assert "id=\"modal-remove-document\"" in html
    assert "markRemoveSessionAttachment('photo')" in html
    assert "markRemoveSessionAttachment('document')" in html


def test_session_individual_attachment_removal(diary_env):
    client, SessionMaker, created_uploads = diary_env
    today_iso = _today_sao_paulo().isoformat()

    # 1. Cria sessão com foto PNG e documento PDF
    r1 = client.post(
        "/api/sessions/create-with-attendance",
        data={"schedule_id": "201", "date": today_iso, "notes": "Com anexos", "student_ids": ["10"]},
        files={
            "photo_file": ("treino.png", io.BytesIO(PNG_1X1), "image/png"),
            "doc_file": ("plano.pdf", io.BytesIO(PDF_MIN), "application/pdf"),
        },
        follow_redirects=False,
    )
    assert r1.status_code == 303

    data1 = _extract_sessions_modal_data(client.get("/schedule").text)["201"]
    sess_id = data1["session_id"]
    photo_url = data1["photo_url"]
    doc_url = data1["document_url"]
    photo_path = ROOT_DIR / "app" / photo_url.lstrip("/")
    doc_path = ROOT_DIR / "app" / doc_url.lstrip("/")
    created_uploads.extend([photo_path, doc_path])
    assert photo_path.exists() and doc_path.exists()

    # 2. Remove apenas a foto (remove_photo=1, remove_document=0)
    r2 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "notes": "Sem foto, com doc",
            "student_ids": ["10"],
            "remove_photo": "1",
            "remove_document": "0",
        },
        follow_redirects=False,
    )
    assert r2.status_code == 303

    db = SessionMaker()
    try:
        sess = db.query(ClassSession).filter(ClassSession.id == sess_id).first()
        assert sess.photo_url is None
        assert sess.document_url == doc_url
    finally:
        db.close()
    assert not photo_path.exists()
    assert doc_path.exists()

    # 3. Remove o documento (remove_document=1)
    r3 = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "notes": "Sem anexos",
            "student_ids": ["10"],
            "remove_photo": "0",
            "remove_document": "1",
        },
        follow_redirects=False,
    )
    assert r3.status_code == 303

    db = SessionMaker()
    try:
        sess = db.query(ClassSession).filter(ClassSession.id == sess_id).first()
        assert sess.photo_url is None
        assert sess.document_url is None
    finally:
        db.close()
    assert not doc_path.exists()

    data_final = _extract_sessions_modal_data(client.get("/schedule").text)["201"]
    assert data_final["photo_url"] == ""
    assert data_final["document_url"] == ""


def test_session_status_transitions_pendente_cancelado_reabrir_realizado(diary_env):
    client, SessionMaker, _ = diary_env
    today_iso = _today_sao_paulo().isoformat()

    # 0. Estado inicial da grade: PENDENTE (sem sessão criada)
    r_init = client.get("/schedule")
    assert r_init.status_code == 200
    assert 'data-status="Pendente"' in r_init.text
    assert ">PENDENTE<" in r_init.text
    assert 'id="btn-cancel-session"' in r_init.text
    assert 'id="btn-reopen-session"' in r_init.text

    # 1. Marcar como CANCELADO com observação (mesmo que student_ids seja enviado, não contabiliza presença)
    cancel_reason = "Feriado municipal / manutenção do tatame"
    r_cancel = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "date": today_iso,
            "status": "CANCELADO",
            "notes": cancel_reason,
            "student_ids": ["10", "11"],
            "single_class_guest_name": "Visitante Ignorado",
        },
        follow_redirects=False,
    )
    assert r_cancel.status_code == 303

    r_after_cancel = client.get("/schedule")
    assert r_after_cancel.status_code == 200
    assert 'data-status="Cancelado"' in r_after_cancel.text
    assert ">CANCELADO<" in r_after_cancel.text
    assert "Sem treino" in r_after_cancel.text

    modal_cancel = _extract_sessions_modal_data(r_after_cancel.text)["201"]
    assert modal_cancel["status"] == "CANCELADO"
    assert modal_cancel["notes"] == cancel_reason
    assert modal_cancel["attended_user_ids"] == []
    assert modal_cancel["external_guests"] == []
    sess_id = modal_cancel["session_id"]

    db = SessionMaker()
    try:
        sess = db.query(ClassSession).filter(ClassSession.id == sess_id).first()
        assert sess.status == "CANCELADO"
        assert db.query(Attendance).filter(Attendance.session_id == sess_id).count() == 0
        assert db.query(ClassSessionExternalGuest).filter(ClassSessionExternalGuest.session_id == sess_id).count() == 0
        assert db.query(User).filter(User.id == 10).first().total_attendances == 0
        assert db.query(User).filter(User.id == 11).first().total_attendances == 0
    finally:
        db.close()

    # 2. Reabrir aula (voltar para PENDENTE)
    r_reopen = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "status": "PENDENTE",
            "notes": "",
        },
        follow_redirects=False,
    )
    assert r_reopen.status_code == 303

    r_after_reopen = client.get("/schedule")
    assert r_after_reopen.status_code == 200
    assert 'data-status="Pendente"' in r_after_reopen.text
    assert ">PENDENTE<" in r_after_reopen.text
    modal_reopen = _extract_sessions_modal_data(r_after_reopen.text)["201"]
    assert modal_reopen["status"] == "PENDENTE"
    assert modal_reopen["attended_user_ids"] == []

    # 3. Concluir chamada como REALIZADO com presença do aluno 10
    r_done = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "status": "REALIZADO",
            "notes": "Treino realizado após reabertura",
            "student_ids": ["10"],
        },
        follow_redirects=False,
    )
    assert r_done.status_code == 303

    r_after_done = client.get("/schedule")
    assert r_after_done.status_code == 200
    assert 'data-status="Realizado"' in r_after_done.text
    assert ">REALIZADO<" in r_after_done.text
    assert "1/2 (50%)" in r_after_done.text

    db = SessionMaker()
    try:
        sess = db.query(ClassSession).filter(ClassSession.id == sess_id).first()
        assert sess.status == "REALIZADO"
        assert db.query(Attendance).filter(Attendance.session_id == sess_id).count() == 1
        assert db.query(User).filter(User.id == 10).first().total_attendances == 1
        assert db.query(User).filter(User.id == 11).first().total_attendances == 0
    finally:
        db.close()

    # 4. Cancelar aula que já estava REALIZADO limpa presenças anteriores e zera total_attendances
    r_cancel_again = client.post(
        "/api/sessions/create-with-attendance",
        data={
            "schedule_id": "201",
            "session_id": str(sess_id),
            "date": today_iso,
            "status": "CANCELADO",
            "notes": "Cancelada após chamada",
            "student_ids": ["10"],
        },
        follow_redirects=False,
    )
    assert r_cancel_again.status_code == 303

    db = SessionMaker()
    try:
        sess = db.query(ClassSession).filter(ClassSession.id == sess_id).first()
        assert sess.status == "CANCELADO"
        assert db.query(Attendance).filter(Attendance.session_id == sess_id).count() == 0
        assert db.query(User).filter(User.id == 10).first().total_attendances == 0
    finally:
        db.close()
