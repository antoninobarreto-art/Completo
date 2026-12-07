"""Script seguro para remover dojôs fantasmas/residuais de testes do banco rioaiki.db."""

import argparse
import os
import sys

from sqlalchemy import or_

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal
from app.models import (
    Attendance,
    ClassSchedule,
    ClassSession,
    ClassSessionExternalGuest,
    Dojo,
    DojoInstructor,
    FinancialTransaction,
    User,
)

TEST_DOJO_PATTERNS = (
    "RioAiki Copacabana Test",
    "Dojo Principal %",
    "Dojo Visitante %",
    "Dojo Fin %",
)


def find_test_dojos(db) -> list[Dojo]:
    filters = [Dojo.name.like(pattern) for pattern in TEST_DOJO_PATTERNS]
    return db.query(Dojo).filter(or_(*filters)).order_by(Dojo.id).all()


def cleanup_test_dojos(execute: bool = False) -> None:
    db = SessionLocal()
    try:
        test_dojos = find_test_dojos(db)
        if not test_dojos:
            print("Nenhum dojô fantasma/de teste encontrado.")
            return

        dojo_ids = [d.id for d in test_dojos]
        print(f"Encontrados {len(test_dojos)} dojôs de teste: {[(d.id, d.name) for d in test_dojos]}")

        sched_ids = [
            s[0] for s in db.query(ClassSchedule.id).filter(ClassSchedule.dojo_id.in_(dojo_ids)).all()
        ]
        sess_ids = [
            s[0] for s in db.query(ClassSession.id).filter(ClassSession.dojo_id.in_(dojo_ids)).all()
        ]
        if sched_ids:
            extra_sess = [
                s[0]
                for s in db.query(ClassSession.id)
                .filter(ClassSession.schedule_id.in_(sched_ids))
                .all()
            ]
            sess_ids = list(set(sess_ids + extra_sess))

        fin_count = db.query(FinancialTransaction).filter(FinancialTransaction.dojo_id.in_(dojo_ids)).count()
        users_count = db.query(User).filter(User.dojo_id.in_(dojo_ids)).count()
        instr_count = db.query(DojoInstructor).filter(DojoInstructor.dojo_id.in_(dojo_ids)).count()

        print(
            f"Vínculos encontrados -> sessões: {len(sess_ids)}, horários: {len(sched_ids)}, "
            f"financeiro: {fin_count}, usuários: {users_count}, instrutores: {instr_count}"
        )

        if not execute:
            print("\n[DRY-RUN] Nenhuma alteração foi gravada. Use --execute para aplicar.")
            return

        if sess_ids:
            db.query(Attendance).filter(Attendance.session_id.in_(sess_ids)).delete(synchronize_session=False)
            db.query(ClassSessionExternalGuest).filter(
                ClassSessionExternalGuest.session_id.in_(sess_ids)
            ).delete(synchronize_session=False)
            db.query(ClassSession).filter(ClassSession.id.in_(sess_ids)).delete(synchronize_session=False)

        if sched_ids:
            db.query(ClassSchedule).filter(ClassSchedule.id.in_(sched_ids)).delete(synchronize_session=False)

        db.query(FinancialTransaction).filter(FinancialTransaction.dojo_id.in_(dojo_ids)).delete(
            synchronize_session=False
        )
        db.query(DojoInstructor).filter(DojoInstructor.dojo_id.in_(dojo_ids)).delete(synchronize_session=False)
        db.query(User).filter(User.dojo_id.in_(dojo_ids)).update({User.dojo_id: None}, synchronize_session=False)

        deleted_dojos = db.query(Dojo).filter(Dojo.id.in_(dojo_ids)).delete(synchronize_session=False)
        db.commit()
        print(f"\n[OK] {deleted_dojos} dojôs fantasmas removidos com sucesso.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Remove dojôs fantasmas de teste do rioaiki.db.")
    parser.add_argument("--execute", action="store_true", help="Executa a remoção no banco de dados.")
    args = parser.parse_args()
    cleanup_test_dojos(execute=args.execute)
