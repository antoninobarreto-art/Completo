"""
DOJOCHO - Testes automatizados de segurança P0/P1 (Stored XSS, photo_url, new_password, CSP/HSTS e CSRF).

Usa banco SQLite temporário isolado via dependency_overrides[get_db] para nunca alterar rioaiki.db.
"""

import json
import os
import sys
import tempfile
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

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
    Classified,
    Dojo,
    DojoInstructor,
    FinancialTransaction,
    User,
)
from app.security.auth import create_access_token, hash_password, verify_password
from app.utils import sanitize_photo_url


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
        dojo = Dojo(id=1, name="Dojo Segurança", address="Rua 1", city="Rio de Janeiro")
        db.add(dojo)
        db.flush()

        admin = User(
            id=1,
            name="Admin Sec",
            email="admin@sec.local",
            role="ADMIN",
            dojo_id=1,
            belt_rank="3º Dan",
            is_active=True,
            password_hash=hash_password("SenhaForte123"),
        )
        instructor = User(
            id=2,
            name="Instrutor Sec",
            email="inst@sec.local",
            role="INSTRUCTOR",
            dojo_id=1,
            belt_rank="1º Dan",
            is_active=True,
            password_hash=hash_password("SenhaForte123"),
        )
        student = User(
            id=10,
            name="Aluno\\' + alert(1)//",
            email="aluno@sec.local",
            role="STUDENT",
            dojo_id=1,
            belt_rank="5º Kyu (Amarela)",
            ready_for_exam=True,
            is_active=True,
            password_hash=hash_password("SenhaAluno123"),
        )
        db.add_all([admin, instructor, student])
        db.flush()

        db.add(DojoInstructor(user_id=2, dojo_id=1))
        db.add(
            Classified(
                id=1,
                author_id=10,
                title="Kimono\\');alert(1);//",
                description="Descrição teste",
                category="Dogi/Kimono",
                price=150.0,
                status="PENDING_SENSEI",
            )
        )
        db.commit()
    finally:
        db.close()

    return tmp.name, tmp_engine, TestingSessionLocal


def _make_client(SessionMaker, user: User | None = None):
    def _override_get_db():
        db = SessionMaker()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app)
    if user is not None:
        token = create_access_token(
            {
                "sub": str(user.id),
                "email": user.email,
                "name": user.name,
                "role": user.role,
                "dojo_id": user.dojo_id,
            }
        )
        client.cookies.set("access_token", token)
    return client


def test_stored_xss_onclick_eliminated_and_photo_url_sanitized():
    assert sanitize_photo_url("javascript:alert(1)") is None
    assert sanitize_photo_url("data:text/html,<script>alert(1)</script>") is None
    assert sanitize_photo_url("//evil.example/x.png") is None
    assert sanitize_photo_url("/static/uploads/photos/a.png") == "/static/uploads/photos/a.png"
    assert sanitize_photo_url("https://example.com/foto.jpg") == "https://example.com/foto.jpg"

    db_file, tmp_engine, SessionMaker = _build_temp_db()
    try:
        db = SessionMaker()
        try:
            admin = db.query(User).filter(User.id == 1).first()
            student = db.query(User).filter(User.id == 10).first()
        finally:
            db.close()

        c_admin = _make_client(SessionMaker, admin)

        # Dashboard: approveStudentExam usa data-student-name em vez de interpolação direta no onclick
        r_dash = c_admin.get("/")
        assert r_dash.status_code == 200
        assert "approveStudentExam(10, this.dataset.studentName)" in r_dash.text
        assert "approveStudentExam(10, 'Aluno" not in r_dash.text

        # Gestão: payloads isolados em data-*-payload / data-user-name
        r_mgmt = c_admin.get("/management?tab=students")
        assert r_mgmt.status_code == 200
        assert "openEditStudentModal(JSON.parse(this.dataset.userPayload))" in r_mgmt.text
        assert "openStudentAttendancesModal(10, this.dataset.userName)" in r_mgmt.text

        # Classificados: título malicioso isolado em data-classified-title / data-classified-payload
        r_cls = c_admin.get("/classifieds")
        assert r_cls.status_code == 200
        assert "openRejectClassifiedModal(1, this.dataset.classifiedTitle)" in r_cls.text

        c_student = _make_client(SessionMaker, student)
        r_cls_student = c_student.get("/classifieds")
        assert r_cls_student.status_code == 200
        assert "openEditClassifiedModal(JSON.parse(this.dataset.classifiedPayload))" in r_cls_student.text

        # Student tentando salvar photo_url javascript: não persiste
        r_upd = c_student.post(
            "/api/users/10/update",
            data={
                "name": "Aluno Teste",
                "email": "aluno@sec.local",
                "photo_url": "javascript:alert(document.cookie)",
            },
            follow_redirects=False,
        )
        assert r_upd.status_code == 303
        db = SessionMaker()
        try:
            st_after = db.query(User).filter(User.id == 10).first()
            assert st_after.photo_url is None
        finally:
            db.close()
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_instructor_cannot_reset_student_password_and_min_length_enforced():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    try:
        db = SessionMaker()
        try:
            admin = db.query(User).filter(User.id == 1).first()
            instructor = db.query(User).filter(User.id == 2).first()
        finally:
            db.close()

        c_inst = _make_client(SessionMaker, instructor)
        r_forbidden = c_inst.post(
            "/api/users/10/update",
            data={
                "name": "Aluno",
                "email": "aluno@sec.local",
                "role": "STUDENT",
                "dojo_id": "1",
                "new_password": "NovaSenha123",
            },
        )
        assert r_forbidden.status_code == 403

        db = SessionMaker()
        try:
            st = db.query(User).filter(User.id == 10).first()
            assert verify_password("SenhaAluno123", st.password_hash)
        finally:
            db.close()

        c_admin = _make_client(SessionMaker, admin)
        r_short = c_admin.post(
            "/api/users/10/update",
            data={
                "name": "Aluno",
                "email": "aluno@sec.local",
                "role": "STUDENT",
                "dojo_id": "1",
                "new_password": "1234567",
            },
        )
        assert r_short.status_code == 400

        r_ok = c_admin.post(
            "/api/users/10/update",
            data={
                "name": "Aluno",
                "email": "aluno@sec.local",
                "role": "STUDENT",
                "dojo_id": "1",
                "new_password": "SenhaNova8",
            },
            follow_redirects=False,
        )
        assert r_ok.status_code == 303
        db = SessionMaker()
        try:
            st_ok = db.query(User).filter(User.id == 10).first()
            assert verify_password("SenhaNova8", st_ok.password_hash)
        finally:
            db.close()
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_security_headers_csp_hsts_and_permissions_policy():
    client = TestClient(app)
    r_dev = client.get("/login")
    assert r_dev.status_code == 200
    csp = r_dev.headers.get("content-security-policy", "")
    assert "frame-src 'self' https://www.youtube.com https://www.youtube-nocookie.com" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp
    assert r_dev.headers.get("permissions-policy") == "geolocation=(), microphone=()"
    assert "strict-transport-security" not in {k.lower() for k in r_dev.headers.keys()}

    prev_env = os.environ.get("ENVIRONMENT")
    try:
        os.environ["ENVIRONMENT"] = "production"
        r_prod = client.get("/login")
        assert r_prod.status_code == 200
        assert "max-age=31536000" in r_prod.headers.get("strict-transport-security", "")
    finally:
        if prev_env is None:
            os.environ.pop("ENVIRONMENT", None)
        else:
            os.environ["ENVIRONMENT"] = prev_env


def test_csrf_protection_origin_referer_and_double_submit_cookie():
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    prev_env = os.environ.get("ENVIRONMENT")
    try:
        db = SessionMaker()
        try:
            admin = db.query(User).filter(User.id == 1).first()
        finally:
            db.close()

        c_admin = _make_client(SessionMaker, admin)

        # 1. Origin e Referer cruzados são sempre bloqueados
        r_bad_origin = c_admin.post(
            "/api/classifieds/1/status",
            data={"status": "APPROVED"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_bad_origin.status_code == 403

        r_bad_ref = c_admin.post(
            "/api/classifieds/1/status",
            data={"status": "APPROVED"},
            headers={"Referer": "https://evil.example/attack.html"},
        )
        assert r_bad_ref.status_code == 403

        # 2. Em produção (HTTPS), sessão autenticada por cookie exige double-submit válido
        os.environ["ENVIRONMENT"] = "production"
        c_https = TestClient(app, base_url="https://testserver")
        c_https.cookies.set(
            "access_token",
            create_access_token(
                {
                    "sub": str(admin.id),
                    "email": admin.email,
                    "name": admin.name,
                    "role": admin.role,
                    "dojo_id": admin.dojo_id,
                }
            ),
        )
        r_get = c_https.get("/classifieds")
        assert r_get.status_code == 200
        csrf_tok = c_https.cookies.get("csrf_token")
        assert csrf_tok

        # Sem token -> 403
        r_missing = c_https.post("/api/classifieds/1/status", data={"status": "APPROVED"})
        assert r_missing.status_code == 403

        # Token divergente -> 403
        r_wrong = c_https.post(
            "/api/classifieds/1/status",
            data={"status": "APPROVED"},
            headers={"X-CSRF-Token": "token-errado"},
        )
        assert r_wrong.status_code == 403

        # Via header X-CSRF-Token válido -> 200
        r_hdr_ok = c_https.post(
            "/api/classifieds/1/status",
            data={"status": "APPROVED"},
            headers={"X-CSRF-Token": csrf_tok},
        )
        assert r_hdr_ok.status_code == 200

        # Via formulário urlencoded com csrf_token -> 200
        r_form_ok = c_https.post(
            "/api/classifieds/1/status",
            data={"status": "APPROVED", "csrf_token": csrf_tok},
        )
        assert r_form_ok.status_code == 200

        # Via multipart/form-data com csrf_token -> 303
        r_multi_ok = c_https.post(
            "/api/classifieds/create",
            data={
                "title": "Faixa Branca",
                "category": "Outros",
                "price": "50.0",
                "description": "Nova",
                "csrf_token": csrf_tok,
            },
            files={"photo_file": ("", b"", "application/octet-stream")},
            follow_redirects=False,
        )
        assert r_multi_ok.status_code == 303
    finally:
        if prev_env is None:
            os.environ.pop("ENVIRONMENT", None)
        else:
            os.environ["ENVIRONMENT"] = prev_env
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


class _DataPayloadHTMLParser(HTMLParser):
    """Extrai todos os atributos data-*-payload e data-attendee-ids do HTML renderizado."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.payload_attrs: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name == "data-attendee-ids" or (name.startswith("data-") and name.endswith("-payload")):
                self.payload_attrs.append((name, value if value is not None else ""))


def _extract_and_parse_payloads(html_text: str) -> dict[str, list]:
    parser = _DataPayloadHTMLParser()
    parser.feed(html_text)
    parsed: dict[str, list] = {}
    for attr_name, raw_val in parser.payload_attrs:
        assert raw_val.strip() != "", f"Atributo {attr_name} vazio ou truncado"
        obj = json.loads(raw_val)
        parsed.setdefault(attr_name, []).append(obj)
    return parsed


def test_modal_json_data_attributes_escaped_and_parseable():
    """Garante que | tojson | forceescape evita truncamento em atributos HTML com aspas e barras."""
    db_file, tmp_engine, SessionMaker = _build_temp_db()
    tricky_dojo_name = 'Dojo "RioAiki" O\'Neill \\ Central'
    tricky_student_name = 'Aluno "Teste" D\'Angelo \\ 100%'
    tricky_sched_title = 'Aula "Bukiwaza" O\'Sensei \\ Avançada'
    tricky_classified_title = 'Hakama "Preto" D\'Ávila \\ Tam. G'
    tricky_tx_desc = 'Mensalidade "Abril" O\'Neill \\ PIX'

    try:
        db = SessionMaker()
        try:
            dojo = db.query(Dojo).filter(Dojo.id == 1).first()
            dojo.name = tricky_dojo_name
            dojo.address = 'Rua "das Flores", 10 \\ Bloco \'B\''

            student = db.query(User).filter(User.id == 10).first()
            student.name = tricky_student_name
            student.medical_notes = 'Alergia a "dipirona" / \'penicilina\' \\ obs'

            today = date.today()
            weekday_names = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
            today_weekday = weekday_names[today.weekday()]

            sched = ClassSchedule(
                id=1,
                dojo_id=1,
                instructor_sensei_id=2,
                weekday=today_weekday,
                start_time="19:00",
                end_time="20:30",
                title=tricky_sched_title,
                description='Descrição com "aspas duplas", \'simples\' e \\ barra',
            )
            db.add(sched)
            db.flush()

            session = ClassSession(
                id=1,
                schedule_id=1,
                dojo_id=1,
                date=today.strftime("%Y-%m-%d"),
                instructor_sensei_id=2,
                status="REALIZADO",
            )
            db.add(session)
            db.flush()
            db.add(Attendance(session_id=1, user_id=10, is_guest=False, guest_approved=True))

            db.add(
                Classified(
                    id=2,
                    author_id=10,
                    title=tricky_classified_title,
                    description='Estado "novo", sem \'rasgos\' \\ original',
                    category="Dogi/Kimono",
                    price=280.0,
                    status="APPROVED",
                )
            )
            db.add(
                Classified(
                    id=3,
                    author_id=10,
                    title='Bokken "Carvalho" \\ \'Reprovado\'',
                    description='Com "detalhe" \\ \'teste\'',
                    category="Armas",
                    price=120.0,
                    status="REJECTED",
                    rejection_reason="Foto escura",
                )
            )

            db.add(
                FinancialTransaction(
                    id=1,
                    description=tricky_tx_desc,
                    amount=250.0,
                    type="RECEITA",
                    category="Mensalidade",
                    dojo_id=1,
                    user_id=10,
                    due_date=today.strftime("%Y-%m-%d"),
                    status="PENDING",
                    payment_method="PIX",
                    notes='Obs "especial" \'teste\' \\ ok',
                )
            )
            db.commit()

            admin = db.query(User).filter(User.id == 1).first()
            student = db.query(User).filter(User.id == 10).first()
        finally:
            db.close()

        c_admin = _make_client(SessionMaker, admin)
        c_student = _make_client(SessionMaker, student)

        # 1. /management (dojos, senseis, students)
        r_dojos = c_admin.get("/management?tab=dojos")
        assert r_dojos.status_code == 200
        dojos_payloads = _extract_and_parse_payloads(r_dojos.text)
        assert "data-dojo-payload" in dojos_payloads
        assert any(p.get("name") == tricky_dojo_name for p in dojos_payloads["data-dojo-payload"])

        r_senseis = c_admin.get("/management?tab=senseis")
        assert r_senseis.status_code == 200
        senseis_payloads = _extract_and_parse_payloads(r_senseis.text)
        assert "data-user-payload" in senseis_payloads
        assert len(senseis_payloads["data-user-payload"]) >= 1

        r_students = c_admin.get("/management?tab=students")
        assert r_students.status_code == 200
        students_payloads = _extract_and_parse_payloads(r_students.text)
        assert "data-user-payload" in students_payloads
        assert any(p.get("name") == tricky_student_name for p in students_payloads["data-user-payload"])

        # 2. /schedule
        r_sched = c_admin.get("/schedule")
        assert r_sched.status_code == 200
        sched_payloads = _extract_and_parse_payloads(r_sched.text)
        assert "data-schedule-payload" in sched_payloads
        assert "data-attendee-ids" in sched_payloads
        assert any(p.get("title") == tricky_sched_title for p in sched_payloads["data-schedule-payload"])
        assert any(isinstance(ids, list) and 10 in ids for ids in sched_payloads["data-attendee-ids"])

        # 3. /classifieds (admin vê aprovados; student vê pendentes, aprovados e reprovados)
        r_cls_admin = c_admin.get("/classifieds")
        assert r_cls_admin.status_code == 200
        cls_admin_payloads = _extract_and_parse_payloads(r_cls_admin.text)
        assert "data-classified-payload" in cls_admin_payloads
        assert any(p.get("title") == tricky_classified_title for p in cls_admin_payloads["data-classified-payload"])

        r_cls_student = c_student.get("/classifieds")
        assert r_cls_student.status_code == 200
        cls_student_payloads = _extract_and_parse_payloads(r_cls_student.text)
        assert "data-classified-payload" in cls_student_payloads
        assert len(cls_student_payloads["data-classified-payload"]) >= 3

        # 4. /financial
        r_fin = c_admin.get("/financial?view=students")
        assert r_fin.status_code == 200
        fin_payloads = _extract_and_parse_payloads(r_fin.text)
        assert "data-tx-payload" in fin_payloads
        assert any(p.get("description") == tricky_tx_desc for p in fin_payloads["data-tx-payload"])
    finally:
        app.dependency_overrides.clear()
        tmp_engine.dispose()
        Path(db_file).unlink(missing_ok=True)


def test_dashboard_chart_light_theme_colors_sync():
    """Garante que o gráfico do dashboard lê CSS vars de document.body e atualiza ao alternar tema."""
    dash_tpl = (ROOT_DIR / "app" / "templates" / "page1_dashboard.html").read_text(encoding="utf-8")
    app_js = (ROOT_DIR / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")

    assert "getComputedStyle(document.body)" in dash_tpl
    assert "getComputedStyle(document.documentElement)" not in dash_tpl
    assert "window.updateChartThemeColors = function()" in dash_tpl
    assert "myChart.options.plugins.legend.labels.color" in dash_tpl
    assert "myChart.options.scales.y.ticks.color" in dash_tpl
    assert "myChart.options.scales.x.ticks.color" in dash_tpl
    assert "myChart.update()" in dash_tpl

    assert "window.updateChartThemeColors" in app_js

