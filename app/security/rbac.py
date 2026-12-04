"""
Módulo central de autorização RBAC do DOJOCHO (v2.7.0).

Centraliza a resolução de vínculos de instrutores por dojo (`dojo_instructors`)
e as checagens de permissão para dojos, eventos e classificados.
"""

from typing import Any
from sqlalchemy.orm import Session

from app.models import Dojo, DojoInstructor, Event, User


def _extract_role_and_id(user: dict | User | None) -> tuple[str | None, int | None]:
    """Extrai `(role, user_id)` a partir de um payload JWT (`dict`) ou instância `User`."""
    if not user:
        return None, None
    if isinstance(user, dict):
        raw_role = user.get("role")
        raw_id = user.get("sub")
    else:
        raw_role = getattr(user, "role", None)
        raw_id = getattr(user, "id", None)

    role = str(raw_role).strip().upper() if raw_role else None
    if raw_id is not None and str(raw_id).strip().isdigit():
        return role, int(str(raw_id).strip())
    return role, None


def get_instructor_dojo_ids(db: Session, user_id: int) -> list[int]:
    """Retorna os IDs dos dojos vinculados ao instrutor (`dojo_instructors` e `users.dojo_id`)."""
    if user_id is None:
        return []
    uid = int(user_id)
    rows = (
        db.query(DojoInstructor.dojo_id)
        .filter(DojoInstructor.user_id == uid)
        .all()
    )
    dojo_ids = {int(dojo_id) for (dojo_id,) in rows}

    db_user = db.query(User).filter(User.id == uid).first()
    if db_user and db_user.role == "INSTRUCTOR" and db_user.dojo_id is not None:
        dojo_ids.add(int(db_user.dojo_id))

    return sorted(dojo_ids)


def get_sensei_allowed_dojo_ids(user: dict | User | None, db: Session) -> set[int]:
    """Retorna todos os IDs de dojos sob responsabilidade ou vínculo do Sensei."""
    role, user_id = _extract_role_and_id(user)
    if user_id is None:
        return set()

    allowed: set[int] = set()
    if isinstance(user, dict):
        jwt_dojo_id = user.get("dojo_id")
        if jwt_dojo_id is not None and str(jwt_dojo_id).isdigit():
            allowed.add(int(jwt_dojo_id))

    db_user = db.query(User).filter(User.id == user_id).first()
    if db_user and db_user.dojo_id is not None:
        allowed.add(int(db_user.dojo_id))

    linked_dojos = db.query(DojoInstructor.dojo_id).filter(DojoInstructor.user_id == user_id).all()
    for (d_id,) in linked_dojos:
        allowed.add(int(d_id))

    if role == "SENSEI" or (db_user and db_user.role == "SENSEI"):
        managed_dojos = db.query(Dojo.id).filter(Dojo.responsible_sensei_id == user_id).all()
        for (d_id,) in managed_dojos:
            allowed.add(int(d_id))

    return allowed


def get_user_allowed_dojo_ids(db: Session, user: dict | User | None) -> set[int]:
    """Retorna o conjunto de IDs de dojos que o usuário autenticado pode gerenciar."""
    role, user_id = _extract_role_and_id(user)
    if not role:
        return set()
    if role == "ADMIN":
        return {int(d_id) for (d_id,) in db.query(Dojo.id).all()}
    if role == "SENSEI" and user_id is not None:
        return get_sensei_allowed_dojo_ids(user, db)
    if role == "INSTRUCTOR" and user_id is not None:
        return set(get_instructor_dojo_ids(db, user_id))
    return set()


def can_manage_dojo(db: Session, user: dict | User | None, dojo_id: int | None) -> bool:
    """Retorna True para ADMIN/SENSEI (autorizado) ou INSTRUCTOR vinculado ao `dojo_id`."""
    if dojo_id is None or not str(dojo_id).isdigit():
        return False
    target_dojo_id = int(dojo_id)
    role, user_id = _extract_role_and_id(user)
    if not role:
        return False
    if role == "ADMIN":
        return True
    if role == "SENSEI" and user_id is not None:
        return target_dojo_id in get_sensei_allowed_dojo_ids(user, db)
    if role == "INSTRUCTOR" and user_id is not None:
        return target_dojo_id in get_instructor_dojo_ids(db, user_id)
    return False


def can_moderate_events_and_classifieds(user: dict | User | None) -> bool:
    """Retorna True para ADMIN, SENSEI e INSTRUCTOR."""
    role, _ = _extract_role_and_id(user)
    return role in ("ADMIN", "SENSEI", "INSTRUCTOR")


def can_manage_event(db: Session, user: dict | User | None, event: Event | None) -> bool:
    """Verifica se o usuário pode editar, excluir ou gerenciar presenças/tarefas de um evento."""
    if not event:
        return False
    role, user_id = _extract_role_and_id(user)
    if not role or user_id is None:
        return False
    if role == "ADMIN":
        return True
    if role == "SENSEI":
        return event.main_sensei_id == user_id or event.created_by_user_id == user_id
    if role == "INSTRUCTOR":
        if event.created_by_user_id == user_id or event.main_sensei_id == user_id:
            return True
        inst_dojo_ids = get_instructor_dojo_ids(db, user_id)
        if not inst_dojo_ids:
            return False
        if event.dojo_id is not None:
            return int(event.dojo_id) in inst_dojo_ids
        if event.location:
            loc_lower = event.location.strip().lower()
            linked_dojos = db.query(Dojo.name).filter(Dojo.id.in_(inst_dojo_ids)).all()
            for (dojo_name,) in linked_dojos:
                if dojo_name and dojo_name.strip().lower() in loc_lower:
                    return True
        return False
    return False


def sync_instructor_dojo_links(
    db: Session,
    user: User,
    dojo_ids: list[int] | set[int] | tuple[int, ...] | None,
) -> list[int]:
    """
    Sincroniza os vínculos na tabela `dojo_instructors` para um usuário e mantém
    `users.dojo_id` compatível com os dojos vinculados.
    """
    if user.role != "INSTRUCTOR":
        db.query(DojoInstructor).filter(DojoInstructor.user_id == user.id).delete(synchronize_session=False)
        return []

    requested = sorted({int(d) for d in (dojo_ids or []) if d is not None and str(d).isdigit()})
    if requested:
        valid_ids = sorted(
            int(d_id) for (d_id,) in db.query(Dojo.id).filter(Dojo.id.in_(requested)).all()
        )
    else:
        valid_ids = []

    db.query(DojoInstructor).filter(DojoInstructor.user_id == user.id).delete(synchronize_session=False)
    for d_id in valid_ids:
        db.add(DojoInstructor(user_id=user.id, dojo_id=d_id))

    if valid_ids:
        if user.dojo_id not in valid_ids:
            user.dojo_id = valid_ids[0]
    else:
        user.dojo_id = None

    return valid_ids
