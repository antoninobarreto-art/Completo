"""
Serviço central de notificações e alertas inteligentes do DOJOCHO (Sprint 3 - v2.7.0).

Agrega:
1. Eventos novos publicados e eventos próximos (nos próximos 7 dias), com status de inscrição.
2. Alertas operacionais para ADMIN / SENSEI / INSTRUCTOR estritamente filtrados pelos dojos gerenciáveis:
   - Diários de aula pendentes (`PENDENTE`) nos últimos 7 dias;
   - Alunos vinculados aptos a exame de faixa (`ready_for_exam` ou meta consolidada atingida).
"""

import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.models import (
    ClassSchedule,
    ClassSession,
    Dojo,
    Event,
    EventPresence,
    Notification,
    User,
    UserNotificationRead,
    utc_now,
)
from app.security.rbac import (
    _extract_role_and_id,
    can_manage_dojo,
    get_user_allowed_dojo_ids,
)
from app.services.training_counts import (
    COUNTED_EVENT_PRESENCE_STATUSES,
    extract_event_date_and_time,
    get_users_training_summaries,
)
from app.utils import format_date_br, get_required_attendances

STAFF_ROLES = {"ADMIN", "SENSEI", "INSTRUCTOR"}


def _get_sao_paulo_tz() -> datetime.tzinfo:
    try:
        return ZoneInfo("America/Sao_Paulo")
    except ZoneInfoNotFoundError:
        return datetime.timezone(datetime.timedelta(hours=-3))


def _today_sao_paulo() -> datetime.date:
    return datetime.datetime.now(_get_sao_paulo_tz()).date()


def _parse_iso_date(raw: str | None) -> datetime.date | None:
    if not raw or not str(raw).strip():
        return None
    try:
        return datetime.date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def publish_event_notification(
    db: Session,
    event: Event,
    created_by_user_id: int | None = None,
) -> Notification:
    """
    Cria ou atualiza a notificação persistida para um evento recém-criado ou editado,
    mantendo-a imediatamente disponível como não lida para os usuários ativos.
    """
    notif_key = f"event_new:{event.id}"
    date_label = format_date_br(event.date_time) or (event.date_time or "").strip()
    location_label = (event.location or "").strip()
    parts = [p for p in (date_label, location_label) if p]
    message = " · ".join(parts) if parts else "Confira os detalhes do evento."
    ev_status = (event.status or "UPCOMING").strip().upper()
    is_active = ev_status != "CANCELLED"

    existing = (
        db.query(Notification)
        .filter(Notification.notification_key == notif_key)
        .first()
    )
    if existing:
        existing.category = "EVENT_NEW"
        existing.title = f"Novo evento: {event.title}"
        existing.message = message
        existing.link_url = f"/events#event-{event.id}"
        existing.target_role = "ALL"
        existing.dojo_id = event.dojo_id
        existing.event_id = event.id
        existing.is_active = is_active
        if created_by_user_id is not None:
            existing.created_by_user_id = created_by_user_id
        return existing

    notif = Notification(
        notification_key=notif_key,
        category="EVENT_NEW",
        title=f"Novo evento: {event.title}",
        message=message,
        link_url=f"/events#event-{event.id}",
        target_role="ALL",
        dojo_id=event.dojo_id,
        event_id=event.id,
        created_by_user_id=created_by_user_id if created_by_user_id is not None else event.created_by_user_id,
        is_active=is_active,
    )
    db.add(notif)
    db.flush()
    return notif


def _compute_week_start_iso(target_date: datetime.date) -> str:
    monday = target_date - datetime.timedelta(days=target_date.weekday())
    return monday.isoformat()


def publish_extraordinary_class_notification(
    db: Session,
    schedule: ClassSchedule,
    created_by_user_id: int | None = None,
) -> Notification | None:
    """
    Cria, atualiza ou desativa a notificação persistida para uma aula extraordinária
    (`ClassSchedule` com `is_extraordinary=True`).
    """
    notif_key = f"extra_class:{schedule.id}"
    existing = (
        db.query(Notification)
        .filter(Notification.notification_key == notif_key)
        .first()
    )

    spec_date = _parse_iso_date(schedule.specific_date) if schedule.is_extraordinary else None
    if not schedule.is_extraordinary or spec_date is None:
        if existing:
            existing.is_active = False
        return existing

    week_start_iso = _compute_week_start_iso(spec_date)
    link_url = f"/schedule?week_start={week_start_iso}"
    dojo_name = ""
    if getattr(schedule, "dojo", None) is not None and schedule.dojo.name:
        dojo_name = schedule.dojo.name.strip()
    elif schedule.dojo_id is not None:
        dojo_name = (db.query(Dojo.name).filter(Dojo.id == schedule.dojo_id).scalar() or "").strip()

    date_br = format_date_br(schedule.specific_date) or (schedule.specific_date or "")
    time_range = ""
    if schedule.start_time and schedule.end_time:
        time_range = f"{schedule.start_time} - {schedule.end_time}"
    elif schedule.start_time:
        time_range = schedule.start_time

    desc = (schedule.description or "").strip()
    parts = [p for p in (dojo_name, date_br, time_range, desc) if p]
    message = " · ".join(parts) if parts else "Aula extraordinária agendada."
    title = f"Aula Extraordinária: {schedule.title}"

    if existing:
        existing.category = "EXTRA_CLASS"
        existing.title = title
        existing.message = message
        existing.link_url = link_url
        existing.target_role = "ALL"
        existing.dojo_id = schedule.dojo_id
        existing.event_id = None
        existing.is_active = True
        if created_by_user_id is not None:
            existing.created_by_user_id = created_by_user_id
        return existing

    notif = Notification(
        notification_key=notif_key,
        category="EXTRA_CLASS",
        title=title,
        message=message,
        link_url=link_url,
        target_role="ALL",
        dojo_id=schedule.dojo_id,
        event_id=None,
        created_by_user_id=created_by_user_id,
        is_active=True,
    )
    db.add(notif)
    db.flush()
    return notif


def remove_extraordinary_class_notification(db: Session, schedule_id: int) -> None:
    """Remove eventual notificação associada a uma aula extraordinária excluída."""
    db.query(Notification).filter(
        Notification.notification_key == f"extra_class:{schedule_id}"
    ).delete(synchronize_session=False)


def get_user_notifications(
    db: Session,
    current_user: dict | User | None,
    reference_date: datetime.date | None = None,
) -> dict:
    """
    Retorna alertas personalizados e contadores de leitura para o usuário autenticado.
    """
    role, user_id = _extract_role_and_id(current_user)
    if not role or user_id is None:
        return {
            "items": [],
            "unread_count": 0,
            "total_count": 0,
            "upcoming_events": [],
            "upcoming_extra_classes": [],
            "pending_diaries": [],
            "ready_for_exam_alerts": [],
        }

    today = reference_date or _today_sao_paulo()
    diary_since = today - datetime.timedelta(days=7)

    # Leituras já registradas pelo usuário
    read_rows = (
        db.query(UserNotificationRead)
        .filter(
            UserNotificationRead.user_id == user_id,
            UserNotificationRead.is_read == True,
        )
        .all()
    )
    read_map: dict[str, datetime.datetime | None] = {
        r.notification_key: r.read_at for r in read_rows
    }

    # Presenças / inscrições do usuário em eventos
    pres_rows = (
        db.query(EventPresence)
        .filter(EventPresence.user_id == user_id)
        .all()
    )
    user_presences_by_event: dict[int, str] = {
        int(p.event_id): (p.status or "CONFIRMED").strip().upper()
        for p in pres_rows
    }

    items: list[dict] = []
    seen_keys: set[str] = set()
    persisted_event_ids: set[int] = set()
    persisted_extra_schedule_ids: set[int] = set()

    # Pré-carrega aulas extraordinárias ativas (com data específica definida) e sessões canceladas
    extra_schedules = (
        db.query(ClassSchedule)
        .options(joinedload(ClassSchedule.dojo), joinedload(ClassSchedule.instructor))
        .filter(
            ClassSchedule.is_extraordinary == True,
            ClassSchedule.specific_date.isnot(None),
        )
        .all()
    )
    extra_schedule_by_id: dict[int, ClassSchedule] = {
        int(s.id): s for s in extra_schedules if s.id is not None
    }
    cancelled_extra_pairs: set[tuple[int, str]] = set()
    if extra_schedule_by_id:
        cancelled_rows = (
            db.query(ClassSession.schedule_id, ClassSession.date)
            .filter(
                ClassSession.schedule_id.in_(list(extra_schedule_by_id.keys())),
                func.upper(func.trim(ClassSession.status)) == "CANCELADO",
            )
            .all()
        )
        cancelled_extra_pairs = {
            (int(sid), str(dt).strip()[:10])
            for sid, dt in cancelled_rows
            if sid is not None and dt
        }

    # 1. Notificações persistidas (ex.: novos eventos e aulas extraordinárias)
    persisted_notifs = (
        db.query(Notification)
        .options(
            joinedload(Notification.event).joinedload(Event.dojo),
            joinedload(Notification.event).joinedload(Event.main_sensei),
        )
        .filter(Notification.is_active == True)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .all()
    )

    for notif in persisted_notifs:
        if notif.target_role == "STAFF" and role not in STAFF_ROLES:
            continue
        if notif.event_id is not None:
            ev = notif.event
            if not ev:
                continue
            ev_status = (ev.status or "UPCOMING").strip().upper()
            if ev_status in {"CANCELLED", "COMPLETED"}:
                continue
            ev_date_iso, _ = extract_event_date_and_time(ev.date_time)
            ev_date = _parse_iso_date(ev_date_iso)
            if ev_date is not None and ev_date < today:
                continue

            days_until = (ev_date - today).days if ev_date is not None else None
            is_upcoming_7d = days_until is not None and 0 <= days_until <= 7
            is_registered = user_presences_by_event.get(ev.id) in COUNTED_EVENT_PRESENCE_STATUSES
            rsvp_label = "Inscrito" if is_registered else "Confirmar presença"
            date_br = format_date_br(ev.date_time) or (ev.date_time or "")
            parts = [p for p in (date_br, (ev.location or "").strip(), rsvp_label) if p]

            persisted_event_ids.add(ev.id)
            seen_keys.add(notif.notification_key)
            items.append(
                {
                    "notification_key": notif.notification_key,
                    "notification_id": notif.id,
                    "category": "EVENT_RSVP" if (is_upcoming_7d and not is_registered) else (notif.category or "EVENT_NEW"),
                    "title": notif.title or f"Novo evento: {ev.title}",
                    "message": " · ".join(parts),
                    "link_url": notif.link_url or f"/events#event-{ev.id}",
                    "event_id": ev.id,
                    "dojo_id": ev.dojo_id,
                    "date_br": date_br,
                    "location": ev.location or "",
                    "is_upcoming_7d": is_upcoming_7d,
                    "days_until": days_until,
                    "is_registered": is_registered,
                    "rsvp_label": rsvp_label,
                    "priority": 1 if (is_upcoming_7d and not is_registered) else 2,
                }
            )
        elif notif.category == "EXTRA_CLASS" or (notif.notification_key or "").startswith("extra_class:"):
            raw_sid = (notif.notification_key or "").split(":", 1)[1] if ":" in (notif.notification_key or "") else ""
            if not raw_sid.isdigit():
                continue
            sched_id = int(raw_sid)
            sched = extra_schedule_by_id.get(sched_id)
            if not sched:
                continue
            spec_date = _parse_iso_date(sched.specific_date)
            if spec_date is None or spec_date < today:
                continue
            if (sched_id, spec_date.isoformat()) in cancelled_extra_pairs:
                continue

            days_until = (spec_date - today).days
            is_upcoming_7d = 0 <= days_until <= 7
            week_start_iso = _compute_week_start_iso(spec_date)
            dojo_name = sched.dojo.name if sched.dojo else "Dojo"
            date_br = format_date_br(sched.specific_date) or sched.specific_date
            time_range = f"{sched.start_time} - {sched.end_time}" if sched.end_time else (sched.start_time or "")
            link_url = notif.link_url or f"/schedule?week_start={week_start_iso}"
            desc = (sched.description or "").strip()
            parts = [p for p in (dojo_name, date_br, time_range, desc) if p]

            persisted_extra_schedule_ids.add(sched_id)
            seen_keys.add(notif.notification_key)
            items.append(
                {
                    "notification_key": notif.notification_key,
                    "notification_id": notif.id,
                    "category": "EXTRA_CLASS",
                    "title": notif.title or f"Aula Extraordinária: {sched.title}",
                    "message": " · ".join(parts) if parts else (notif.message or ""),
                    "link_url": link_url,
                    "event_id": None,
                    "schedule_id": sched_id,
                    "dojo_id": sched.dojo_id,
                    "dojo_name": dojo_name,
                    "date_br": date_br,
                    "time_range": time_range,
                    "is_upcoming_7d": is_upcoming_7d,
                    "days_until": days_until,
                    "is_registered": False,
                    "rsvp_label": None,
                    "priority": 1 if is_upcoming_7d else 2,
                }
            )
        else:
            if notif.target_role == "STAFF" and notif.dojo_id is not None and role in {"SENSEI", "INSTRUCTOR"} and not can_manage_dojo(db, current_user, notif.dojo_id):
                continue
            seen_keys.add(notif.notification_key)
            items.append(
                {
                    "notification_key": notif.notification_key,
                    "notification_id": notif.id,
                    "category": notif.category or "GENERAL",
                    "title": notif.title,
                    "message": notif.message,
                    "link_url": notif.link_url or "/",
                    "event_id": None,
                    "dojo_id": notif.dojo_id,
                    "is_upcoming_7d": False,
                    "days_until": None,
                    "is_registered": False,
                    "rsvp_label": None,
                    "priority": 3,
                }
            )

    # 2. Eventos ativos nos próximos 7 dias (card do painel + lembretes dinâmicos se sem Notification persistida)
    active_events = (
        db.query(Event)
        .options(joinedload(Event.dojo), joinedload(Event.main_sensei))
        .filter(
            or_(
                Event.status.is_(None),
                func.upper(func.trim(Event.status)).notin_(["CANCELLED", "COMPLETED"]),
            )
        )
        .all()
    )

    upcoming_events: list[dict] = []
    for ev in active_events:
        ev_date_iso, ev_time = extract_event_date_and_time(ev.date_time)
        ev_date = _parse_iso_date(ev_date_iso)
        if ev_date is None:
            continue
        days_until = (ev_date - today).days
        if not (0 <= days_until <= 7):
            continue

        is_registered = user_presences_by_event.get(ev.id) in COUNTED_EVENT_PRESENCE_STATUSES
        rsvp_label = "Inscrito" if is_registered else "Confirmar presença"
        date_br = format_date_br(ev.date_time) or (ev.date_time or "")
        link_url = f"/events#event-{ev.id}"

        upcoming_events.append(
            {
                "id": ev.id,
                "title": ev.title,
                "date_time": ev.date_time,
                "date_iso": ev_date_iso,
                "time_str": ev_time or "",
                "date_br": date_br,
                "location": ev.location or "",
                "dojo_name": ev.dojo.name if ev.dojo else (ev.location or "RioAiki"),
                "sensei_name": ev.main_sensei.name if ev.main_sensei else "Comissão RioAiki",
                "days_until": days_until,
                "is_registered": is_registered,
                "rsvp_label": rsvp_label,
                "link_url": link_url,
                "register_url": f"/api/events/{ev.id}/register",
            }
        )

        if ev.id not in persisted_event_ids:
            dyn_key = f"event_rsvp:{ev.id}" if not is_registered else f"event_upcoming:{ev.id}"
            if dyn_key not in seen_keys:
                seen_keys.add(dyn_key)
                parts = [p for p in (date_br, (ev.location or "").strip(), rsvp_label) if p]
                items.append(
                    {
                        "notification_key": dyn_key,
                        "notification_id": None,
                        "category": "EVENT_RSVP" if not is_registered else "EVENT_UPCOMING",
                        "title": (
                            f"Confirme sua presença: {ev.title}"
                            if not is_registered
                            else f"Evento próximo: {ev.title}"
                        ),
                        "message": " · ".join(parts),
                        "link_url": link_url,
                        "event_id": ev.id,
                        "dojo_id": ev.dojo_id,
                        "date_br": date_br,
                        "location": ev.location or "",
                        "is_upcoming_7d": True,
                        "days_until": days_until,
                        "is_registered": is_registered,
                        "rsvp_label": rsvp_label,
                        "priority": 1 if not is_registered else 2,
                    }
                )

    upcoming_events.sort(key=lambda item: (item["date_iso"] or "", item["time_str"], item["id"]))

    # 2b. Aulas Extraordinárias ativas nos próximos 7 dias (card do painel + alerta dinâmico se sem Notification persistida)
    upcoming_extra_classes: list[dict] = []
    for sched in extra_schedules:
        spec_date = _parse_iso_date(sched.specific_date)
        if spec_date is None:
            continue
        days_until = (spec_date - today).days
        if not (0 <= days_until <= 7):
            continue
        if (int(sched.id), spec_date.isoformat()) in cancelled_extra_pairs:
            continue

        week_start_iso = _compute_week_start_iso(spec_date)
        link_url = f"/schedule?week_start={week_start_iso}"
        dojo_name = sched.dojo.name if sched.dojo else "Dojo"
        instructor_name = sched.instructor.name if sched.instructor else "Sensei"
        date_br = format_date_br(sched.specific_date) or sched.specific_date
        time_range = f"{sched.start_time} - {sched.end_time}" if sched.end_time else (sched.start_time or "")
        desc = (sched.description or "").strip()

        upcoming_extra_classes.append(
            {
                "id": sched.id,
                "title": sched.title,
                "description": desc,
                "specific_date": sched.specific_date,
                "date_iso": spec_date.isoformat(),
                "date_br": date_br,
                "start_time": sched.start_time or "",
                "end_time": sched.end_time or "",
                "time_range": time_range,
                "dojo_id": sched.dojo_id,
                "dojo_name": dojo_name,
                "instructor_name": instructor_name,
                "days_until": days_until,
                "link_url": link_url,
            }
        )

        if int(sched.id) not in persisted_extra_schedule_ids:
            dyn_key = f"extra_class:{sched.id}"
            if dyn_key not in seen_keys:
                seen_keys.add(dyn_key)
                parts = [p for p in (dojo_name, date_br, time_range, desc) if p]
                items.append(
                    {
                        "notification_key": dyn_key,
                        "notification_id": None,
                        "category": "EXTRA_CLASS",
                        "title": f"Aula Extraordinária: {sched.title}",
                        "message": " · ".join(parts) if parts else "Aula extraordinária agendada.",
                        "link_url": link_url,
                        "event_id": None,
                        "schedule_id": sched.id,
                        "dojo_id": sched.dojo_id,
                        "dojo_name": dojo_name,
                        "date_br": date_br,
                        "time_range": time_range,
                        "is_upcoming_7d": True,
                        "days_until": days_until,
                        "is_registered": False,
                        "rsvp_label": None,
                        "priority": 1,
                    }
                )

    upcoming_extra_classes.sort(key=lambda item: (item["date_iso"] or "", item["start_time"], item["id"]))

    # 3. Alertas operacionais de gestão (somente ADMIN, SENSEI, INSTRUCTOR; filtrados pelos dojos gerenciáveis)
    pending_diaries: list[dict] = []
    ready_for_exam_alerts: list[dict] = []

    if role in STAFF_ROLES:
        allowed_dojo_ids = get_user_allowed_dojo_ids(db, current_user)
        if allowed_dojo_ids:
            # 3a. Diários de aula pendentes de fechamento nos últimos 7 dias
            pending_sessions = (
                db.query(ClassSession)
                .options(joinedload(ClassSession.dojo), joinedload(ClassSession.schedule))
                .filter(
                    func.upper(func.trim(ClassSession.status)) == "PENDENTE",
                    ClassSession.dojo_id.in_(allowed_dojo_ids),
                    ClassSession.date >= diary_since.isoformat(),
                    ClassSession.date <= today.isoformat(),
                )
                .order_by(ClassSession.date.desc(), ClassSession.id.desc())
                .all()
            )
            for sess in pending_sessions:
                if not can_manage_dojo(db, current_user, sess.dojo_id):
                    continue
                sess_date = _parse_iso_date(sess.date)
                week_start_iso = (
                    (sess_date - datetime.timedelta(days=sess_date.weekday())).isoformat()
                    if sess_date
                    else today.isoformat()
                )
                dojo_name = sess.dojo.name if sess.dojo else "Dojo"
                sched_title = sess.schedule.title if sess.schedule else "Treino Regular"
                date_br = format_date_br(sess.date) or sess.date
                link_url = f"/schedule?week_start={week_start_iso}"
                n_key = f"pending_diary:{sess.id}"

                pending_diaries.append(
                    {
                        "session_id": sess.id,
                        "dojo_id": sess.dojo_id,
                        "dojo_name": dojo_name,
                        "schedule_title": sched_title,
                        "date": sess.date,
                        "date_br": date_br,
                        "link_url": link_url,
                        "notification_key": n_key,
                    }
                )
                if n_key not in seen_keys:
                    seen_keys.add(n_key)
                    items.append(
                        {
                            "notification_key": n_key,
                            "notification_id": None,
                            "category": "PENDING_DIARY",
                            "title": f"Diário pendente: {sched_title}",
                            "message": f"{dojo_name} · {date_br} (aguardando fechamento)",
                            "link_url": link_url,
                            "event_id": None,
                            "dojo_id": sess.dojo_id,
                            "is_upcoming_7d": False,
                            "days_until": None,
                            "is_registered": False,
                            "rsvp_label": None,
                            "priority": 1,
                        }
                    )

            # 3b. Alunos vinculados aptos a exame de faixa (consolidado aulas + eventos)
            scope_students = (
                db.query(User)
                .options(joinedload(User.dojo))
                .filter(
                    User.role == "STUDENT",
                    User.is_active == True,
                    User.dojo_id.in_(allowed_dojo_ids),
                )
                .order_by(User.name.asc())
                .all()
            )
            summaries = get_users_training_summaries(db, scope_students)
            for st in scope_students:
                if not can_manage_dojo(db, current_user, st.dojo_id):
                    continue
                st_sum = summaries.get(st.id, {})
                total_trainings = st_sum.get("total_trainings", st.total_attendances or 0)
                req_att = get_required_attendances(st.belt_rank)
                is_ready = bool(st.ready_for_exam) or (total_trainings >= req_att)
                if not is_ready:
                    continue

                dojo_name = st.dojo.name if st.dojo else "Dojo"
                belt_label = st.belt_rank or "Sem Graduação"
                n_key = f"exam_ready:{st.id}:{belt_label}"
                ready_for_exam_alerts.append(
                    {
                        "user_id": st.id,
                        "user_name": st.name,
                        "belt_rank": belt_label,
                        "dojo_id": st.dojo_id,
                        "dojo_name": dojo_name,
                        "total_trainings": total_trainings,
                        "req_attendances": req_att,
                        "link_url": "/#aptos-exame",
                        "notification_key": n_key,
                    }
                )
                if n_key not in seen_keys:
                    seen_keys.add(n_key)
                    items.append(
                        {
                            "notification_key": n_key,
                            "notification_id": None,
                            "category": "EXAM_READY",
                            "title": f"Apto a exame: {st.name}",
                            "message": f"{dojo_name} · {belt_label} ({total_trainings}/{req_att} treinos)",
                            "link_url": "/#aptos-exame",
                            "event_id": None,
                            "dojo_id": st.dojo_id,
                            "is_upcoming_7d": False,
                            "days_until": None,
                            "is_registered": False,
                            "rsvp_label": None,
                            "priority": 2,
                        }
                    )

    for item in items:
        key = item["notification_key"]
        read_at = read_map.get(key)
        item["is_read"] = key in read_map
        item["read_at"] = read_at.isoformat() if read_at else None

    items.sort(key=lambda it: (1 if it["is_read"] else 0, it.get("priority", 5)))
    unread_count = sum(1 for it in items if not it["is_read"])

    return {
        "items": items,
        "unread_count": unread_count,
        "total_count": len(items),
        "upcoming_events": upcoming_events,
        "upcoming_extra_classes": upcoming_extra_classes,
        "pending_diaries": pending_diaries,
        "ready_for_exam_alerts": ready_for_exam_alerts,
    }


def mark_notifications_read(
    db: Session,
    current_user: dict | User,
    notification_key: str | None = None,
    mark_all: bool = False,
    reference_date: datetime.date | None = None,
) -> dict:
    """
    Persiste a marcação de leitura individual ou em massa (`mark_all=True`) para o usuário.
    """
    _, user_id = _extract_role_and_id(current_user)
    if user_id is None:
        raise ValueError("Usuário não autenticado.")

    keys_to_mark: list[str] = []
    if mark_all:
        current = get_user_notifications(db, current_user, reference_date=reference_date)
        keys_to_mark = [item["notification_key"] for item in current["items"]]
    elif notification_key and str(notification_key).strip():
        keys_to_mark = [str(notification_key).strip()]

    now = utc_now()
    for key in keys_to_mark:
        existing = (
            db.query(UserNotificationRead)
            .filter(
                UserNotificationRead.user_id == user_id,
                UserNotificationRead.notification_key == key,
            )
            .first()
        )
        notif_id = (
            db.query(Notification.id)
            .filter(Notification.notification_key == key)
            .scalar()
        )
        if existing:
            existing.is_read = True
            existing.read_at = now
            if notif_id is not None and existing.notification_id is None:
                existing.notification_id = notif_id
        else:
            db.add(
                UserNotificationRead(
                    user_id=user_id,
                    notification_key=key,
                    notification_id=notif_id,
                    is_read=True,
                    read_at=now,
                )
            )

    db.commit()
    updated = get_user_notifications(db, current_user, reference_date=reference_date)
    return {
        "status": "ok",
        "marked_count": len(keys_to_mark),
        "unread_count": updated["unread_count"],
        "total_count": updated["total_count"],
        "items": updated["items"],
    }
