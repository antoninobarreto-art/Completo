"""Testes unitários isolados para scripts/cleanup_test_users.py (nunca toca rioaiki.db)."""

from pathlib import Path
import sys

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.database import Base
from app.models import (
    Attendance,
    ClassSchedule,
    ClassSession,
    Classified,
    Dojo,
    DojoInstructor,
    Event,
    EventPresence,
    EventTask,
    FinancialTransaction,
    GuestApproval,
    Notification,
    User,
    UserNotificationRead,
)
from scripts.cleanup_test_users import cleanup_test_users, is_test_user

PROD_DB = ROOT_DIR / "rioaiki.db"


@pytest.fixture(scope="module", autouse=True)
def _guard_prod_db_untouched():
    before = (PROD_DB.stat().st_size, PROD_DB.stat().st_mtime_ns) if PROD_DB.exists() else None
    yield
    after = (PROD_DB.stat().st_size, PROD_DB.stat().st_mtime_ns) if PROD_DB.exists() else None
    assert before == after, "rioaiki.db de produção foi modificado durante o teste unitário!"


def _setup_temp_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "test_cleanup.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionMaker()
    try:
        admin = User(id=1, name="Administrador RioAiki", email="admin@rioaiki.com.br", role="ADMIN", is_sensei=True)
        real_sensei = User(id=2, name="Antonino Barreto", email="antonino.barreto@gmail.com", role="SENSEI", is_sensei=True)
        real_instructor = User(id=3, name="Paulo Diogo", email="pdiogo@gmail.com", role="INSTRUCTOR", is_sensei=False)
        real_student = User(id=4, name="Aluno Real", email="alunoreal@temp.rioaiki.com.br", role="STUDENT")

        ghost_admin = User(id=10, name="Admin UX abc123", email="admin_ux_abc123@rioaiki.local", role="ADMIN")
        ghost_sensei = User(id=11, name="Sensei Teste XYZ", email="sensei@test.local", role="SENSEI", is_sensei=True)
        ghost_inst = User(id=12, name="Instrutor Teste 1", email="inst@example.com", role="INSTRUCTOR")
        ghost_student_plus = User(id=13, name="Joao Silva", email="joao+test@gmail.com", role="STUDENT")
        ghost_student_uat = User(id=14, name="Maria", email="uat_aluno@gmail.com", role="STUDENT")
        ghost_student_prefix = User(id=15, name="Aluno Pendente ff0011", email="sempadrao@dominio.com.br", role="STUDENT")

        db.add_all([
            admin, real_sensei, real_instructor, real_student,
            ghost_admin, ghost_sensei, ghost_inst, ghost_student_plus, ghost_student_uat, ghost_student_prefix,
        ])
        db.flush()

        # Usuário real supervisionado por sensei fantasma (deve ter supervisor_sensei_id zerado, sem excluir o aluno)
        real_student.supervisor_sensei_id = ghost_sensei.id

        dojo_real = Dojo(id=1, name="Kurama Dera", address="Rua 1", responsible_sensei_id=ghost_sensei.id)
        dojo_other = Dojo(id=2, name="Danketsu", address="Rua 2", responsible_sensei_id=real_sensei.id)
        db.add_all([dojo_real, dojo_other])
        db.flush()

        sched = ClassSchedule(
            id=1, dojo_id=1, instructor_sensei_id=ghost_inst.id,
            weekday="Segunda", start_time="19:00", end_time="20:30", title="Aikido Geral",
        )
        db.add(sched)
        db.flush()

        sess = ClassSession(id=1, schedule_id=1, dojo_id=1, date="2026-12-01", instructor_sensei_id=ghost_sensei.id)
        db.add(sess)
        db.flush()

        ev = Event(
            id=1, title="Seminário", description="Desc", date_time="2026-12-10 10:00",
            location="RJ", main_sensei_id=ghost_sensei.id, created_by_user_id=ghost_admin.id, dojo_id=1,
        )
        db.add(ev)
        db.flush()

        notif = Notification(
            id=1, notification_key="ev:1", category="EVENT_NEW", title="Novo", message="Msg",
            created_by_user_id=ghost_admin.id, event_id=1,
        )
        db.add(notif)
        db.flush()

        db.add_all([
            DojoInstructor(user_id=ghost_inst.id, dojo_id=1),
            DojoInstructor(user_id=real_instructor.id, dojo_id=2),
            Attendance(session_id=1, user_id=ghost_student_plus.id),
            Attendance(session_id=1, user_id=real_student.id),
            FinancialTransaction(user_id=ghost_student_prefix.id, dojo_id=1, description="Teste", amount=100.0, due_date="2026-12-01"),
            FinancialTransaction(user_id=real_student.id, dojo_id=1, description="Real", amount=150.0, due_date="2026-12-01"),
            Classified(author_id=ghost_student_uat.id, title="Dogi", description="Usado", category="Dogi/Kimono", price=100.0),
            EventPresence(event_id=1, user_id=ghost_student_plus.id),
            EventPresence(event_id=1, user_id=real_student.id),
            EventTask(event_id=1, assigned_user_id=ghost_inst.id, description="Tatame"),
            GuestApproval(student_id=ghost_student_plus.id, origin_dojo_id=1, target_dojo_id=2, sensei_id=real_sensei.id),
            UserNotificationRead(user_id=ghost_student_plus.id, notification_key="ev:1", notification_id=1),
        ])
        db.commit()
    finally:
        db.close()
        engine.dispose()

    return db_file


def test_is_test_user_preserves_admin_and_real_users():
    assert is_test_user(User(name="Administrador RioAiki", email="admin@rioaiki.com.br", role="ADMIN")) is False
    assert is_test_user(User(name="Admin UX Teste", email="admin@rioaiki.com.br", role="ADMIN")) is False
    assert is_test_user(User(name="Paulo Alves Diogo", email="pdiogo51.pad@gmail.com", role="INSTRUCTOR")) is False
    assert is_test_user(User(name="Aluno Real", email="aluno@temp.rioaiki.com.br", role="STUDENT")) is False
    assert is_test_user(User(name="Admin UX 123", email="admin_ux_123@rioaiki.local", role="ADMIN")) is True
    assert is_test_user(User(name="Teste Silva", email="fulano@gmail.com", role="STUDENT")) is True
    assert is_test_user(User(name="Fulano", email="fulano+test@gmail.com", role="STUDENT")) is True


def test_cleanup_dry_run_execute_and_idempotency(tmp_path: Path):
    db_file = _setup_temp_db(tmp_path)
    backup_dir = tmp_path / "backups"

    dry = cleanup_test_users(db_path=db_file, dry_run=True, backup_dir=backup_dir)
    assert dry["found"] == 6
    assert dry["deleted"] == 0
    assert dry["remaining_users"] == 10
    assert dry["remaining_staff"] == 3
    assert not backup_dir.exists()

    res = cleanup_test_users(db_path=db_file, dry_run=False, backup_dir=backup_dir)
    assert res["found"] == 6
    assert res["deleted"] == 6
    assert res["remaining_users"] == 4
    assert res["remaining_staff"] == 3
    assert len(list(backup_dir.glob("rioaiki_backup_*.db"))) == 1

    # Idempotência: segunda execução não remove nada nem falha
    res2 = cleanup_test_users(db_path=db_file, dry_run=False, backup_dir=backup_dir)
    assert res2["found"] == 0
    assert res2["deleted"] == 0
    assert res2["remaining_users"] == 4

    # Verifica integridade dos registros preservados e desvinculações
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    SessionMaker = sessionmaker(bind=engine)
    db = SessionMaker()
    try:
        remaining_ids = {u.id for u in db.query(User).all()}
        assert remaining_ids == {1, 2, 3, 4}
        real_stu = db.query(User).filter(User.id == 4).first()
        assert real_stu.supervisor_sensei_id is None
        dojo1 = db.query(Dojo).filter(Dojo.id == 1).first()
        assert dojo1.responsible_sensei_id is None
        sched1 = db.query(ClassSchedule).filter(ClassSchedule.id == 1).first()
        assert sched1.instructor_sensei_id is None
        assert db.query(FinancialTransaction).count() == 1
        assert db.query(Attendance).count() == 1
        assert db.query(EventPresence).count() == 1
        assert db.query(DojoInstructor).count() == 1
        assert db.query(Classified).count() == 0
        assert db.query(GuestApproval).count() == 0
        assert db.query(UserNotificationRead).count() == 0
    finally:
        db.close()
        engine.dispose()
