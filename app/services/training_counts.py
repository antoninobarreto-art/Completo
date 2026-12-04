"""
Serviço unificado de contagem de treinos (aulas regulares, aulas extraordinárias e eventos).
"""

import datetime
import re
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models import Attendance, ClassSchedule, ClassSession, Event, EventPresence, User
from app.utils import get_required_attendances

COUNTED_EVENT_PRESENCE_STATUSES = {"CONFIRMED", "ATTENDED", "PRESENT", "PRESENTE"}

_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T\s]+(\d{1,2}:\d{2}))?")
_BR_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:[T\s]+(\d{1,2}:\d{2}))?")


def extract_event_date_and_time(date_time_str: str | None) -> tuple[str | None, str | None]:
    """Extrai `(YYYY-MM-DD, HH:MM)` de strings de data/hora de eventos."""
    if not date_time_str:
        return None, None
    raw = str(date_time_str).strip()
    if not raw:
        return None, None

    match_iso = _ISO_DATE_RE.match(raw)
    if match_iso:
        year, month, day, time_part = match_iso.groups()
        try:
            dt = datetime.date(int(year), int(month), int(day))
            hhmm = f"{int(time_part.split(':')[0]):02d}:{int(time_part.split(':')[1]):02d}" if time_part else None
            return dt.isoformat(), hhmm
        except ValueError:
            return None, None

    match_br = _BR_DATE_RE.match(raw)
    if match_br:
        day, month, year, time_part = match_br.groups()
        try:
            dt = datetime.date(int(year), int(month), int(day))
            hhmm = f"{int(time_part.split(':')[0]):02d}:{int(time_part.split(':')[1]):02d}" if time_part else None
            return dt.isoformat(), hhmm
        except ValueError:
            return None, None

    return None, None


def _normalize_iso_date(raw: str | None) -> str | None:
    """Normaliza datas em YYYY-MM-DD ou DD/MM/YYYY para YYYY-MM-DD."""
    date_iso, _ = extract_event_date_and_time(raw)
    return date_iso


def get_users_training_summaries(
    db: Session,
    users: list[User] | None = None,
    user_ids: list[int] | None = None,
) -> dict[int, dict]:
    """
    Calcula em lote o resumo consolidado de treinos para uma lista de usuários:
    - Aulas regulares (`ClassSession` REALIZADO sem `is_extraordinary`)
    - Aulas isoladas/extraordinárias (`ClassSession` REALIZADO com `is_extraordinary=True`)
    - Eventos confirmados (`EventPresence` com status confirmado/presente em eventos não cancelados)

    Preserva compatibilidade com o legado `User.total_attendances` (apenas para aulas),
    somando `events_count` sem duplicidade.
    """
    users_by_id: dict[int, User] = {}
    if users is not None:
        for u in users:
            if u and u.id is not None:
                users_by_id[int(u.id)] = u
    if user_ids is not None:
        missing_ids = [int(uid) for uid in user_ids if uid is not None and int(uid) not in users_by_id]
        if missing_ids:
            for u in db.query(User).filter(User.id.in_(missing_ids)).all():
                users_by_id[int(u.id)] = u

    target_ids = sorted(users_by_id.keys())
    if not target_ids:
        return {}

    last_exam_iso_by_uid: dict[int, str | None] = {
        uid: _normalize_iso_date(u_obj.last_exam_date)
        for uid, u_obj in users_by_id.items()
    }

    regular_sessions_by_uid: dict[int, set[int]] = {uid: set() for uid in target_ids}
    extraordinary_sessions_by_uid: dict[int, set[int]] = {uid: set() for uid in target_ids}

    att_rows = (
        db.query(Attendance.user_id, ClassSession.id, ClassSchedule.is_extraordinary, ClassSession.date)
        .join(ClassSession, Attendance.session_id == ClassSession.id)
        .outerjoin(ClassSchedule, ClassSession.schedule_id == ClassSchedule.id)
        .filter(
            Attendance.user_id.in_(target_ids),
            ClassSession.status == "REALIZADO",
        )
        .distinct()
        .all()
    )

    for uid, sess_id, is_extraordinary, sess_date in att_rows:
        uid_int = int(uid)
        last_exam_iso = last_exam_iso_by_uid.get(uid_int)
        if last_exam_iso:
            sess_iso = _normalize_iso_date(sess_date)
            if sess_iso is None or sess_iso <= last_exam_iso:
                continue
        sess_int = int(sess_id)
        if bool(is_extraordinary):
            extraordinary_sessions_by_uid[uid_int].add(sess_int)
        else:
            regular_sessions_by_uid[uid_int].add(sess_int)

    events_by_uid: dict[int, set[int]] = {uid: set() for uid in target_ids}
    ev_rows = (
        db.query(EventPresence.user_id, EventPresence.event_id, Event.date_time)
        .join(Event, EventPresence.event_id == Event.id)
        .filter(
            EventPresence.user_id.in_(target_ids),
            func.upper(func.trim(EventPresence.status)).in_(COUNTED_EVENT_PRESENCE_STATUSES),
            or_(Event.status.is_(None), func.upper(func.trim(Event.status)) != "CANCELLED"),
        )
        .distinct()
        .all()
    )
    for uid, ev_id, ev_dt in ev_rows:
        uid_int = int(uid)
        last_exam_iso = last_exam_iso_by_uid.get(uid_int)
        if last_exam_iso:
            ev_iso, _ = extract_event_date_and_time(ev_dt)
            if ev_iso is None or ev_iso <= last_exam_iso:
                continue
        events_by_uid[uid_int].add(int(ev_id))

    summaries: dict[int, dict] = {}
    for uid in target_ids:
        u_obj = users_by_id[uid]
        reg_set = regular_sessions_by_uid[uid]
        ext_set = extraordinary_sessions_by_uid[uid]
        classes_db = len(reg_set | ext_set)
        classes_total = max(int(u_obj.total_attendances or 0), classes_db)
        events_count = len(events_by_uid[uid])
        summaries[uid] = {
            "user_id": uid,
            "classes_total": classes_total,
            "regular_classes_count": len(reg_set),
            "extraordinary_classes_count": len(ext_set),
            "events_count": events_count,
            "total_trainings": classes_total + events_count,
        }
    return summaries


def get_user_training_summary(db: Session, user: User | int) -> dict:
    """Retorna o resumo consolidado de treinos para um único usuário."""
    if isinstance(user, int):
        summaries = get_users_training_summaries(db, user_ids=[user])
        return summaries.get(
            user,
            {
                "user_id": user,
                "classes_total": 0,
                "regular_classes_count": 0,
                "extraordinary_classes_count": 0,
                "events_count": 0,
                "total_trainings": 0,
            },
        )
    summaries = get_users_training_summaries(db, users=[user])
    return summaries.get(
        int(user.id),
        {
            "user_id": int(user.id) if user.id is not None else 0,
            "classes_total": int(user.total_attendances or 0),
            "regular_classes_count": 0,
            "extraordinary_classes_count": 0,
            "events_count": 0,
            "total_trainings": int(user.total_attendances or 0),
        },
    )


def sync_user_exam_readiness(db: Session, user: User) -> dict:
    """
    Atualiza `user.ready_for_exam` caso o total consolidado de treinos (aulas + eventos)
    atinja o mínimo exigido pela faixa atual. Não desmarca quem já foi autorizado.
    """
    summary = get_user_training_summary(db, user)
    req_att = get_required_attendances(user.belt_rank)
    if summary["total_trainings"] >= req_att:
        user.ready_for_exam = True
    return summary
