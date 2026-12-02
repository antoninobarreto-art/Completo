"""
DOJOCHO - Testes automatizados da visão do Aluno (STUDENT) vs Gerencial (ADMIN/SENSEI) no Painel Geral (/).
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
from app.models import Attendance, ClassSchedule, ClassSession, Dojo, User
from app.security.auth import create_access_token, hash_password

_PW_HASH = hash_password("secret123")


@pytest.fixture()
def student_dash_env(tmp_path):
    db_file = tmp_path / "dash_student.db"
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
        d1 = Dojo(id=1, name="Dojo Copacabana", address="Rua A", city="Rio de Janeiro")
        d2 = Dojo(id=2, name="Dojo Botafogo", address="Rua B", city="Rio de Janeiro")
        db.add_all([d1, d2])
        db.flush()

        admin = User(
            id=1, name="Admin Geral", email="admin@dash.local", role="ADMIN",
            belt_rank="5º Dan", is_active=True, password_hash=_PW_HASH, photo_url="",
        )
        sensei = User(
            id=2, name="Sensei Silva", email="sensei@dash.local", role="SENSEI",
            is_sensei=True, dojo_id=1, belt_rank="4º Dan", is_active=True, password_hash=_PW_HASH,
        )
        stu1 = User(
            id=10, name="Aluno Logado", email="stu1@dash.local", role="STUDENT",
            dojo_id=1, supervisor_sensei_id=2, belt_rank="5º Kyu (Amarela)",
            total_attendances=15, ready_for_exam=False, is_active=True,
            password_hash=_PW_HASH, photo_url=None,
        )
        stu2 = User(
            id=11, name="Outro Aluno Apto", email="stu2@dash.local", role="STUDENT",
            dojo_id=2, supervisor_sensei_id=2, belt_rank="1º Kyu (Marrom)",
            total_attendances=120, ready_for_exam=True, is_active=True,
            password_hash=_PW_HASH,
        )
        stu3 = User(
            id=12, name="Aluno Sem Aulas", email="stu3@dash.local", role="STUDENT",
            dojo_id=1, supervisor_sensei_id=2, belt_rank="Mukyu",
            total_attendances=0, ready_for_exam=False, is_active=True,
            password_hash=_PW_HASH, photo_url=None,
        )
        stu4 = User(
            id=13, name="Aluno Cache Zerado", email="stu4@dash.local", role="STUDENT",
            dojo_id=1, supervisor_sensei_id=2, belt_rank="5º Kyu (Amarela)",
            total_attendances=0, ready_for_exam=False, is_active=True,
            password_hash=_PW_HASH, photo_url=None,
        )
        db.add_all([admin, sensei, stu1, stu2, stu3, stu4])
        db.flush()

        sched1 = ClassSchedule(
            id=101, dojo_id=1, instructor_sensei_id=2, weekday="Segunda",
            start_time="19:30", end_time="21:00", title="Aikido Fundamentos",
        )
        sched2 = ClassSchedule(
            id=102, dojo_id=2, instructor_sensei_id=2, weekday="Quarta",
            start_time="20:00", end_time="21:30", title="Treino de Armas",
        )
        db.add_all([sched1, sched2])
        db.flush()

        sess_dates = [
            ("2026-11-01", "Aula Mais Antiga 1", 101, 1, False),
            ("2026-11-03", "Aula Mais Antiga 2", 101, 1, False),
            ("2026-11-05", "Aula Recente 3", 101, 1, False),
            ("2026-11-08", "Aula Recente 4", 101, 1, False),
            ("2026-11-10", "Ikkyo Omote", 101, 1, False),
            ("2026-11-15", "Aula Recente 6", 101, 1, False),
            ("2026-11-20", "Aula Recente 7", 101, 1, False),
            ("2026-11-25", "Jo Suburi", 102, 2, True),
        ]
        for idx, (dt, note, sched_id, dojo_id, is_guest) in enumerate(sess_dates, start=201):
            sess = ClassSession(
                id=idx, schedule_id=sched_id, dojo_id=dojo_id, date=dt,
                instructor_sensei_id=2, notes=note,
            )
            db.add(sess)
            db.flush()
            db.add(Attendance(session_id=idx, user_id=10, is_guest=is_guest, guest_approved=True))
            db.add(Attendance(session_id=idx, user_id=13, is_guest=is_guest, guest_approved=True))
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


def _login_cookie(user_id: int, role: str, name: str, belt_rank: str, dojo_id=None, photo_url=None) -> str:
    return create_access_token({
        "sub": str(user_id),
        "email": f"u{user_id}@dash.local",
        "name": name,
        "role": role,
        "belt_rank": belt_rank,
        "dojo_id": dojo_id,
        "photo_url": photo_url,
    })


def test_student_sees_evolution_and_attendance_history_without_leaking_others(student_dash_env):
    client = student_dash_env
    client.cookies.set(
        "access_token",
        _login_cookie(10, "STUDENT", "Aluno Logado", "5º Kyu (Amarela)", dojo_id=1, photo_url=None),
    )
    r = client.get("/")
    assert r.status_code == 200
    html = r.text

    # 1. Card focado no aluno (com ancora #aptos-exame) e sem tabela coletiva / dados de outros alunos
    assert 'id="aptos-exame"' in html
    assert "Minha Evolução &amp; Histórico de Aulas" in html or "Minha Evolução & Histórico de Aulas" in html
    assert "Alunos Autorizados &amp; Aptos a Prestar Exame" not in html
    assert "Alunos Autorizados & Aptos a Prestar Exame" not in html
    assert "Outro Aluno Apto" not in html
    assert "stu2@dash.local" not in html

    # 2. Evolução / Graduação
    assert "5º Kyu (Amarela)" in html
    assert "4º Kyu (Roxa)" in html  # próxima graduação na trilha
    assert "15 / 40 treinos" in html
    assert "Em Evolução" in html

    # 3. Histórico completo renderizado no contêiner rolável (sem cortar na 6ª aula), ordenado do mais recente ao mais antigo
    assert "Histórico de Aulas Frequentadas" in html
    assert "(Últimas 6)" not in html
    assert "max-height: 290px; overflow-y: auto;" in html
    assert "position: sticky; top: 0;" in html
    assert "25/11/2026" in html
    assert "10/11/2026" in html
    assert "05/11/2026" in html
    assert "03/11/2026" in html
    assert "01/11/2026" in html
    assert "Aula Mais Antiga 1" in html
    assert "Aula Mais Antiga 2" in html
    assert "Treino de Armas" in html
    assert "Aikido Fundamentos" in html
    assert "Jo Suburi" in html
    assert "Ikkyo Omote" in html
    assert "Inter-Dojo" in html
    assert html.index("25/11/2026") < html.index("10/11/2026") < html.index("01/11/2026")

    # 4. Card 'Estatísticas do Dojo' completamente oculto para STUDENT
    assert "Estatísticas do Dojo" not in html
    assert '<canvas id="activeStudentsChart">' not in html

    # 5. Ajustes de UI: subtítulo de aluno, rótulo traduzido 'Aluno' e avatar fallback sem <img> quebrada
    assert "Acompanhe sua evolução, graduação, frequência nos treinos e eventos do grupo." in html
    assert "Aluno (5º Kyu (Amarela))" in html
    assert "STUDENT (" not in html
    assert "unsplash.com/photo-1534528741775" not in html


def test_student_with_zero_cached_attendances_uses_real_attendance_count(student_dash_env):
    client = student_dash_env
    client.cookies.set(
        "access_token",
        _login_cookie(13, "STUDENT", "Aluno Cache Zerado", "5º Kyu (Amarela)", dojo_id=1),
    )
    r = client.get("/")
    assert r.status_code == 200
    html = r.text
    # total_attendances=0 no User, mas 8 registros reais em Attendance -> 8 / 40 treinos (20%)
    assert "8 / 40 treinos" in html
    assert "<strong>20%</strong>" in html
    assert "0 / 40 treinos" not in html
    assert "Aula Mais Antiga 1" in html
    assert "Jo Suburi" in html


def test_student_without_attendances_sees_empty_state(student_dash_env):
    client = student_dash_env
    client.cookies.set(
        "access_token",
        _login_cookie(12, "STUDENT", "Aluno Sem Aulas", "Mukyu", dojo_id=1, photo_url=""),
    )
    r = client.get("/")
    assert r.status_code == 200
    assert "Nenhuma aula registrada ainda." in r.text


def test_admin_and_sensei_keep_collective_exam_table_and_translated_roles(student_dash_env):
    client = student_dash_env

    for uid, role, name, belt, expected_label in (
        (1, "ADMIN", "Admin Geral", "5º Dan", "Administrador (5º Dan)"),
        (2, "SENSEI", "Sensei Silva", "4º Dan", "Sensei (4º Dan)"),
    ):
        client.cookies.set("access_token", _login_cookie(uid, role, name, belt, dojo_id=1))
        r = client.get("/")
        assert r.status_code == 200
        html = r.text
        assert "Alunos Autorizados &amp; Aptos a Prestar Exame" in html or "Alunos Autorizados & Aptos a Prestar Exame" in html
        assert "Estatísticas do Dojo" in html
        assert '<canvas id="activeStudentsChart">' in html
        assert "Outro Aluno Apto" in html
        assert "Acompanhamento consolidado do grupo, alunos aptos a exame, alertas de aprovação e eventos." in html
        assert expected_label in html
