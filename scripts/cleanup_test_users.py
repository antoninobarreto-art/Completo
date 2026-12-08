#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Script seguro e idempotente para remover usuários fantasmas de testes do rioaiki.db.

Regras de segurança:
- Executa backup online obrigatório (scripts/backup_db.py) antes de qualquer DELETE/UPDATE;
- Preserva admin@rioaiki.com.br e usuários reais do Grupo RioAiki;
- Desvincula FKs anuláveis e remove registros dependentes exclusivamente ligados aos IDs de teste;
- Suporta --dry-run para pré-visualização segura sem gravação no banco.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Iterable

from sqlalchemy import create_engine, event, or_
from sqlalchemy.orm import Session, sessionmaker

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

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

DEFAULT_DB_PATH = Path(os.environ.get("RIOAIKI_DB_PATH", str(ROOT_DIR / "rioaiki.db")))
BACKUP_SCRIPT = ROOT_DIR / "scripts" / "backup_db.py"

PROTECTED_EMAILS = frozenset({"admin@rioaiki.com.br"})

TEST_EMAIL_SUFFIXES = (
    "@rioaiki.local",
    "@test.local",
    "@example.com",
)

TEST_EMAIL_SUBSTRINGS = (
    "+test",
    "ux_",
    "uat_",
)

TEST_NAME_PREFIXES = (
    "admin ux ",
    "sensei ux ",
    "sensei teste",
    "instrutor teste",
    "aluno teste",
    "aluno pendente ",
    "aluno atrasado ",
    "aluno emdia ",
    "user test",
    "teste ",
)

SQLITE_CHUNK_SIZE = 400


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def _chunks(items: list[int], size: int = SQLITE_CHUNK_SIZE) -> Iterable[list[int]]:
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


def is_test_user(user: User) -> bool:
    """Identifica se o usuário corresponde aos critérios conservadores de teste automatizado."""
    email_norm = (user.email or "").strip().lower()
    name_norm = (user.name or "").strip().lower()

    if email_norm in PROTECTED_EMAILS:
        return False

    if email_norm.endswith(TEST_EMAIL_SUFFIXES):
        return True

    if any(marker in email_norm for marker in TEST_EMAIL_SUBSTRINGS):
        return True

    if name_norm.startswith(TEST_NAME_PREFIXES):
        return True

    return False


def _create_db_session_factory(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, session_factory


def run_online_backup(db_path: Path, backup_dir: Path | None = None) -> None:
    """Executa scripts/backup_db.py garantindo cópia íntegra em modo WAL antes de alterações."""
    if not BACKUP_SCRIPT.exists():
        raise RuntimeError(f"Script de backup obrigatório não encontrado: {BACKUP_SCRIPT}")

    env = os.environ.copy()
    env["RIOAIKI_DB_PATH"] = str(db_path)
    if backup_dir is not None:
        env["RIOAIKI_BACKUP_DIR"] = str(backup_dir)

    print(f"[BACKUP] Executando backup online seguro via {BACKUP_SCRIPT.name}...")
    result = subprocess.run(
        [sys.executable, str(BACKUP_SCRIPT)],
        cwd=str(ROOT_DIR),
        env=env,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Backup online falhou (código {result.returncode}). Exclusão abortada por segurança."
        )


def _count_dependencies(db: Session, ghost_ids: list[int]) -> dict[str, int]:
    counts = {
        "financial_transactions": 0,
        "attendances": 0,
        "notification_reads": 0,
        "classifieds": 0,
        "event_presences": 0,
        "dojo_instructors": 0,
        "guest_approvals": 0,
        "supervisor_links": 0,
        "dojos_responsible": 0,
        "schedules_instructor": 0,
        "sessions_instructor": 0,
        "events_main_sensei": 0,
        "events_created_by": 0,
        "event_tasks_assigned": 0,
        "notifications_created_by": 0,
    }
    ghost_set = set(ghost_ids)
    for batch in _chunks(ghost_ids):
        counts["financial_transactions"] += db.query(FinancialTransaction).filter(FinancialTransaction.user_id.in_(batch)).count()
        counts["attendances"] += db.query(Attendance).filter(Attendance.user_id.in_(batch)).count()
        counts["notification_reads"] += db.query(UserNotificationRead).filter(UserNotificationRead.user_id.in_(batch)).count()
        counts["classifieds"] += db.query(Classified).filter(Classified.author_id.in_(batch)).count()
        counts["event_presences"] += db.query(EventPresence).filter(EventPresence.user_id.in_(batch)).count()
        counts["dojo_instructors"] += db.query(DojoInstructor).filter(DojoInstructor.user_id.in_(batch)).count()
        counts["guest_approvals"] += db.query(GuestApproval).filter(
            or_(GuestApproval.student_id.in_(batch), GuestApproval.sensei_id.in_(batch))
        ).count()
        counts["supervisor_links"] += (
            db.query(User)
            .filter(User.supervisor_sensei_id.in_(batch), ~User.id.in_(ghost_set))
            .count()
        )
        counts["dojos_responsible"] += db.query(Dojo).filter(Dojo.responsible_sensei_id.in_(batch)).count()
        counts["schedules_instructor"] += db.query(ClassSchedule).filter(ClassSchedule.instructor_sensei_id.in_(batch)).count()
        counts["sessions_instructor"] += db.query(ClassSession).filter(ClassSession.instructor_sensei_id.in_(batch)).count()
        counts["events_main_sensei"] += db.query(Event).filter(Event.main_sensei_id.in_(batch)).count()
        counts["events_created_by"] += db.query(Event).filter(Event.created_by_user_id.in_(batch)).count()
        counts["event_tasks_assigned"] += db.query(EventTask).filter(EventTask.assigned_user_id.in_(batch)).count()
        counts["notifications_created_by"] += db.query(Notification).filter(Notification.created_by_user_id.in_(batch)).count()
    return counts


def _apply_cascade_cleanup(db: Session, ghost_ids: list[int]) -> dict[str, int]:
    removed = {
        "supervisor_links_cleared": 0,
        "dojos_responsible_cleared": 0,
        "schedules_instructor_cleared": 0,
        "sessions_instructor_cleared": 0,
        "events_main_sensei_cleared": 0,
        "events_created_by_cleared": 0,
        "event_tasks_assigned_cleared": 0,
        "notifications_created_by_cleared": 0,
        "financial_transactions_deleted": 0,
        "attendances_deleted": 0,
        "notification_reads_deleted": 0,
        "classifieds_deleted": 0,
        "event_presences_deleted": 0,
        "dojo_instructors_deleted": 0,
        "guest_approvals_deleted": 0,
        "users_deleted": 0,
    }

    for batch in _chunks(ghost_ids):
        # 1. Desvincular FKs anuláveis apontando para usuários fantasmas
        removed["supervisor_links_cleared"] += db.query(User).filter(User.supervisor_sensei_id.in_(batch)).update(
            {User.supervisor_sensei_id: None}, synchronize_session=False
        )
        removed["dojos_responsible_cleared"] += db.query(Dojo).filter(Dojo.responsible_sensei_id.in_(batch)).update(
            {Dojo.responsible_sensei_id: None}, synchronize_session=False
        )
        removed["schedules_instructor_cleared"] += db.query(ClassSchedule).filter(
            ClassSchedule.instructor_sensei_id.in_(batch)
        ).update({ClassSchedule.instructor_sensei_id: None}, synchronize_session=False)
        removed["sessions_instructor_cleared"] += db.query(ClassSession).filter(
            ClassSession.instructor_sensei_id.in_(batch)
        ).update({ClassSession.instructor_sensei_id: None}, synchronize_session=False)
        removed["events_main_sensei_cleared"] += db.query(Event).filter(Event.main_sensei_id.in_(batch)).update(
            {Event.main_sensei_id: None}, synchronize_session=False
        )
        removed["events_created_by_cleared"] += db.query(Event).filter(Event.created_by_user_id.in_(batch)).update(
            {Event.created_by_user_id: None}, synchronize_session=False
        )
        removed["event_tasks_assigned_cleared"] += db.query(EventTask).filter(
            EventTask.assigned_user_id.in_(batch)
        ).update({EventTask.assigned_user_id: None}, synchronize_session=False)
        removed["notifications_created_by_cleared"] += db.query(Notification).filter(
            Notification.created_by_user_id.in_(batch)
        ).update({Notification.created_by_user_id: None}, synchronize_session=False)

        # 2. Excluir registros dependentes vinculados exclusivamente aos IDs de teste
        removed["financial_transactions_deleted"] += db.query(FinancialTransaction).filter(
            FinancialTransaction.user_id.in_(batch)
        ).delete(synchronize_session=False)
        removed["attendances_deleted"] += db.query(Attendance).filter(Attendance.user_id.in_(batch)).delete(
            synchronize_session=False
        )
        removed["notification_reads_deleted"] += db.query(UserNotificationRead).filter(
            UserNotificationRead.user_id.in_(batch)
        ).delete(synchronize_session=False)
        removed["classifieds_deleted"] += db.query(Classified).filter(Classified.author_id.in_(batch)).delete(
            synchronize_session=False
        )
        removed["event_presences_deleted"] += db.query(EventPresence).filter(EventPresence.user_id.in_(batch)).delete(
            synchronize_session=False
        )
        removed["dojo_instructors_deleted"] += db.query(DojoInstructor).filter(DojoInstructor.user_id.in_(batch)).delete(
            synchronize_session=False
        )
        removed["guest_approvals_deleted"] += db.query(GuestApproval).filter(
            or_(GuestApproval.student_id.in_(batch), GuestApproval.sensei_id.in_(batch))
        ).delete(synchronize_session=False)

    # 3. Excluir usuários fantasmas em segurança
    for batch in _chunks(ghost_ids):
        removed["users_deleted"] += db.query(User).filter(User.id.in_(batch)).delete(synchronize_session=False)

    return removed


def _print_remaining_staff(
    db: Session,
    exclude_ids: set[int] | None = None,
    dry_run: bool = False,
) -> list[User]:
    query = db.query(User).filter(
        or_(User.role.in_(["ADMIN", "SENSEI", "INSTRUCTOR"]), User.is_sensei == True)
    )
    if exclude_ids:
        query = query.filter(~User.id.in_(exclude_ids))
    staff = query.order_by(User.role, User.name, User.id).all()
    header = (
        f"Senseis / Instrutores / Admins que permaneceriam após limpeza ({len(staff)})"
        if dry_run
        else f"Senseis / Instrutores / Admins restantes ({len(staff)})"
    )
    print(f"\n=== {header} ===")
    for u in staff:
        status_label = "ATIVO" if u.is_active else "INATIVO"
        print(
            f"  ID={u.id:<4} | Role={u.role:<10} | is_sensei={int(bool(u.is_sensei))} "
            f"| {status_label:<7} | {u.name} <{u.email}>"
        )
    return staff


def cleanup_test_users(
    db_path: Path = DEFAULT_DB_PATH,
    dry_run: bool = False,
    backup_dir: Path | None = None,
) -> dict:
    """Localiza e remove usuários fantasmas de testes automatizados com backup e cascata segura."""
    resolved_db = Path(db_path).resolve()
    if not resolved_db.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {resolved_db}")

    engine, SessionFactory = _create_db_session_factory(resolved_db)
    db = SessionFactory()
    try:
        all_users = db.query(User).order_by(User.id).all()
        ghost_users = [u for u in all_users if is_test_user(u)]

        print(f"Banco alvo: {resolved_db}")
        print(f"Total de usuários analisados: {len(all_users)}")
        print(f"Usuários fantasmas identificados: {len(ghost_users)}")

        if not ghost_users:
            print("\n[OK] Nenhum usuário fantasma de teste encontrado. Nenhuma alteração necessária.")
            staff = _print_remaining_staff(db)
            return {
                "found": 0,
                "deleted": 0,
                "dry_run": dry_run,
                "remaining_users": len(all_users),
                "remaining_staff": len(staff),
            }

        print("\n=== Usuários fantasmas encontrados ===")
        for u in ghost_users:
            print(f"  ID={u.id:<4} | Role={u.role:<10} | Nome={u.name} | E-mail={u.email}")

        ghost_ids = [u.id for u in ghost_users]
        dep_counts = _count_dependencies(db, ghost_ids)
        print("\n=== Vínculos dependentes detectados ===")
        for key, value in dep_counts.items():
            if value:
                print(f"  - {key}: {value}")
        if not any(dep_counts.values()):
            print("  (nenhum vínculo dependente encontrado)")

        if dry_run:
            print("\n[DRY-RUN] Nenhuma alteração foi gravada no banco de dados.")
            staff = _print_remaining_staff(db, exclude_ids=set(ghost_ids), dry_run=True)
            return {
                "found": len(ghost_users),
                "deleted": 0,
                "dry_run": True,
                "dependencies": dep_counts,
                "remaining_users": len(all_users),
                "remaining_staff": len(staff),
            }

        # Fecha sessão de leitura antes do backup online e reabre para transação de limpeza
        db.close()
        run_online_backup(resolved_db, backup_dir=backup_dir)

        db = SessionFactory()
        try:
            summary = _apply_cascade_cleanup(db, ghost_ids)
            db.commit()
        except Exception:
            db.rollback()
            raise

        remaining_total = db.query(User).count()
        print("\n=== Resumo da limpeza executada ===")
        print(f"  - Usuários fantasmas removidos: {summary['users_deleted']}")
        for key, value in summary.items():
            if key != "users_deleted" and value:
                print(f"  - {key}: {value}")
        print(f"  - Total de usuários preservados no banco: {remaining_total}")

        staff = _print_remaining_staff(db)
        return {
            "found": len(ghost_users),
            "deleted": summary["users_deleted"],
            "dry_run": False,
            "summary": summary,
            "remaining_users": remaining_total,
            "remaining_staff": len(staff),
        }
    finally:
        db.close()
        engine.dispose()


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Remove com segurança usuários fantasmas criados por testes automatizados no rioaiki.db."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Lista os usuários fantasmas e vínculos encontrados sem alterar o banco.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Caminho opcional para o arquivo SQLite (padrão: RIOAIKI_DB_PATH ou ./rioaiki.db).",
    )
    args = parser.parse_args()

    try:
        cleanup_test_users(db_path=args.db, dry_run=args.dry_run)
        return 0
    except Exception as exc:
        print(f"\n[ERRO] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
