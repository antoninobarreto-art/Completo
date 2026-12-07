import datetime
import uuid

from fastapi.testclient import TestClient

from app.main import app
from app.database import SessionLocal
from app.models import (
    Dojo,
    User,
    ClassSchedule,
    ClassSession,
    Attendance,
    FinancialTransaction,
)
from app.security.auth import hash_password as get_password_hash


def _login_admin(client: TestClient, db) -> tuple[User, str]:
    suffix = uuid.uuid4().hex[:6]
    admin = User(
        name=f"Admin UX {suffix}",
        email=f"admin_ux_{suffix}@rioaiki.local",
        password_hash=get_password_hash("Admin123!"),
        role="ADMIN",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)

    resp = client.post(
        "/login",
        data={"email": admin.email, "password": "Admin123!"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 303)
    csrf_token = client.cookies.get("csrf_token", "")
    return admin, csrf_token


def test_schedule_single_class_guest_multiple_students():
    client = TestClient(app)
    db = SessionLocal()
    try:
        _, csrf_token = _login_admin(client, db)
        suffix = uuid.uuid4().hex[:6]

        dojo_main = Dojo(name=f"Dojo Principal {suffix}", address="Rua A")
        dojo_other = Dojo(name=f"Dojo Visitante {suffix}", address="Rua B")
        db.add_all([dojo_main, dojo_other])
        db.commit()
        db.refresh(dojo_main)
        db.refresh(dojo_other)

        s1 = User(
            name=f"Convidado Um {suffix}",
            email=f"conv1_{suffix}@rioaiki.local",
            password_hash=get_password_hash("Pass123!"),
            role="STUDENT",
            dojo_id=dojo_other.id,
            belt_rank="5º Kyu",
            is_active=True,
        )
        s2 = User(
            name=f"Convidado Dois {suffix}",
            email=f"conv2_{suffix}@rioaiki.local",
            password_hash=get_password_hash("Pass123!"),
            role="STUDENT",
            dojo_id=dojo_other.id,
            belt_rank="4º Kyu",
            is_active=True,
        )
        db.add_all([s1, s2])
        db.commit()
        db.refresh(s1)
        db.refresh(s2)

        sched = ClassSchedule(
            dojo_id=dojo_main.id,
            weekday="Terça",
            title=f"Aula Teste {suffix}",
            start_time="19:00",
            end_time="20:30",
        )
        db.add(sched)
        db.commit()
        db.refresh(sched)

        # Verifica UI da página /schedule
        page_resp = client.get("/schedule")
        assert page_resp.status_code == 200
        assert 'id="single-class-guest-search"' in page_resp.text
        assert 'id="single-class-guest-select"' in page_resp.text
        assert 'multiple' in page_resp.text
        assert 'id="student-checklist-search"' not in page_resp.text

        # Envia múltiplos alunos convidados do RioAiki em lote
        today_iso = datetime.date.today().isoformat()
        post_resp = client.post(
            "/api/sessions/create-with-attendance",
            data={
                "schedule_id": str(sched.id),
                "date": today_iso,
                "status": "REALIZADO",
                "single_class_guest_student_ids": [str(s1.id), str(s2.id)],
            },
            headers={"X-CSRF-Token": csrf_token},
            follow_redirects=False,
        )
        assert post_resp.status_code in (302, 303)

        session_obj = (
            db.query(ClassSession)
            .filter(ClassSession.schedule_id == sched.id, ClassSession.date == today_iso)
            .first()
        )
        assert session_obj is not None
        attended_ids = {
            a.user_id
            for a in db.query(Attendance).filter(Attendance.session_id == session_obj.id).all()
        }
        assert s1.id in attended_ids
        assert s2.id in attended_ids
    finally:
        db.close()


def test_financial_inadimplente_filter_and_badge():
    client = TestClient(app)
    db = SessionLocal()
    try:
        _login_admin(client, db)
        suffix = uuid.uuid4().hex[:6]

        dojo = Dojo(name=f"Dojo Fin {suffix}", address="Rua F")
        db.add(dojo)
        db.commit()
        db.refresh(dojo)

        st_pending = User(
            name=f"Aluno Pendente {suffix}",
            email=f"fin_pend_{suffix}@rioaiki.local",
            password_hash=get_password_hash("Pass123!"),
            role="STUDENT",
            dojo_id=dojo.id,
            is_active=True,
        )
        st_overdue = User(
            name=f"Aluno Atrasado {suffix}",
            email=f"fin_over_{suffix}@rioaiki.local",
            password_hash=get_password_hash("Pass123!"),
            role="STUDENT",
            dojo_id=dojo.id,
            is_active=True,
        )
        st_paid = User(
            name=f"Aluno EmDia {suffix}",
            email=f"fin_paid_{suffix}@rioaiki.local",
            password_hash=get_password_hash("Pass123!"),
            role="STUDENT",
            dojo_id=dojo.id,
            is_active=True,
        )
        db.add_all([st_pending, st_overdue, st_paid])
        db.commit()
        db.refresh(st_pending)
        db.refresh(st_overdue)
        db.refresh(st_paid)

        db.add_all([
            FinancialTransaction(
                user_id=st_pending.id,
                dojo_id=dojo.id,
                type="RECEITA",
                category="Mensalidade",
                description="Mensalidade Pendente",
                amount=150.0,
                status="PENDING",
                due_date="2026-12-01",
            ),
            FinancialTransaction(
                user_id=st_overdue.id,
                dojo_id=dojo.id,
                type="RECEITA",
                category="Mensalidade",
                description="Mensalidade Atrasada",
                amount=150.0,
                status="OVERDUE",
                due_date="2026-11-01",
            ),
            FinancialTransaction(
                user_id=st_paid.id,
                dojo_id=dojo.id,
                type="RECEITA",
                category="Mensalidade",
                description="Mensalidade Paga",
                amount=150.0,
                status="PAID",
                due_date="2026-12-01",
                payment_date="2026-12-01",
            ),
        ])
        db.commit()

        resp = client.get("/financial?view=students&status_filter=PENDING")
        assert resp.status_code == 200
        table_section = resp.text.split("Situação Financeira", 1)[1].split("</tbody>", 1)[0]
        assert st_pending.name in table_section
        assert st_overdue.name in table_section
        assert st_paid.name not in table_section
        assert "INADIMPLENTE" in table_section
        status_select = resp.text.split("applyUrlFilter('status', this.value)", 1)[1].split("</select>", 1)[0]
        assert ">Todas as Situações</option>" in status_select
        assert ">Em Dia (Adimplente)</option>" in status_select
        assert ">Atrasado (Inadimplente)</option>" in status_select
        assert ">Pendente</option>" not in status_select
    finally:
        db.close()


def test_financial_delete_modal_and_actions_label(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.database import Base, get_db
    from app.security.auth import create_access_token

    db_file = tmp_path / "fin_delete.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        s = TestSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    db = TestSession()
    try:
        admin = User(
            name="Admin Fin Delete",
            email="admin_fin_del@rioaiki.local",
            password_hash=get_password_hash("Admin123!"),
            role="ADMIN",
            is_active=True,
        )
        dojo = Dojo(name="Dojo Fin Del", address="Rua Teste")
        db.add_all([admin, dojo])
        db.commit()
        db.refresh(admin)
        db.refresh(dojo)

        student = User(
            name="Aluno Fin Del",
            email="aluno_fin_del@rioaiki.local",
            password_hash=get_password_hash("Pass123!"),
            role="STUDENT",
            dojo_id=dojo.id,
            is_active=True,
        )
        db.add(student)
        db.commit()
        db.refresh(student)

        tx_student = FinancialTransaction(
            user_id=student.id,
            dojo_id=dojo.id,
            type="RECEITA",
            category="Mensalidade",
            description="Mensalidade Teste Delete",
            amount=120.0,
            status="PENDING",
            due_date="2026-12-10",
        )
        tx_dojo = FinancialTransaction(
            dojo_id=dojo.id,
            type="DESPESA",
            category="Aluguel",
            description="Aluguel Teste Delete",
            amount=500.0,
            status="PENDING",
            due_date="2026-12-10",
        )
        db.add_all([tx_student, tx_dojo])
        db.commit()
        db.refresh(tx_student)
        db.refresh(tx_dojo)

        token = create_access_token(
            data={"sub": str(admin.id), "email": admin.email, "role": "ADMIN", "name": admin.name}
        )
        client.cookies.set("access_token", token)

        page = client.get("/financial?view=students")
        assert page.status_code == 200
        assert "Ações CRUD" not in page.text
        assert "if (modal.id === 'dojocho-confirm-modal') return;" in page.text
        assert "modal.style.display = 'flex';" in page.text

        r_del_student = client.post(
            f"/api/financial/{tx_student.id}/delete",
            data={"redirect_view": "students"},
            follow_redirects=False,
        )
        assert r_del_student.status_code == 303
        assert r_del_student.headers["location"] == "/financial?view=students"
        assert db.query(FinancialTransaction).filter(FinancialTransaction.id == tx_student.id).first() is None

        r_del_dojo = client.post(
            f"/api/financial/{tx_dojo.id}/delete",
            data={"redirect_view": "dojo"},
            follow_redirects=False,
        )
        assert r_del_dojo.status_code == 303
        assert r_del_dojo.headers["location"] == "/financial?view=dojo"
        assert db.query(FinancialTransaction).filter(FinancialTransaction.id == tx_dojo.id).first() is None
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()
