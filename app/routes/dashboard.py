from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session, joinedload
import os
import re
import datetime

from app.database import get_db
from app.models import Dojo, User, GuestApproval, Classified, Event, EventPresence
from app.security.rbac import get_instructor_dojo_ids
from app.services.notifications import get_user_notifications, mark_notifications_read
from app.services.training_counts import (
    COUNTED_EVENT_PRESENCE_STATUSES,
    extract_event_date_and_time,
    get_user_training_summary,
    get_users_training_summaries,
)

from app.utils import format_date_br, get_required_attendances
from app.routes.management import get_next_belt_rank
from app.version import VERSION
from app.models import ClassSession, Attendance
from sqlalchemy import func, or_

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates"))
templates.env.filters["req_attendances"] = get_required_attendances
templates.env.filters["date_br"] = format_date_br
templates.env.globals["system_version"] = VERSION


def _extract_birth_day_month(birth_date: str | None) -> tuple[int, int] | None:
    """Extrai (dia, mes) de birth_date aceitando formatos DD/MM/YYYY, YYYY-MM-DD, DD/MM e DD-MM-YYYY."""
    if not birth_date:
        return None
    raw = str(birth_date).strip()
    if not raw or raw.lower() == "none":
        return None
    date_part = raw.replace("T", " ").split(" ")[0]
    if "/" in date_part:
        parts = date_part.split("/")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            day, month = int(parts[0]), int(parts[1])
            if 1 <= month <= 12 and 1 <= day <= 31:
                return day, month
    elif "-" in date_part:
        parts = date_part.split("-")
        if len(parts) == 3 and all(p.isdigit() for p in parts):
            if len(parts[0]) == 4:
                month, day = int(parts[1]), int(parts[2])
            else:
                day, month = int(parts[0]), int(parts[1])
            if 1 <= month <= 12 and 1 <= day <= 31:
                return day, month
    return None

_CHART_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


@router.get("/api/dashboard/chart-data")
def get_chart_data(request: Request, start_date: str = None, end_date: str = None, dojo_id: int = None, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if current_user and current_user.get("role") == "STUDENT":
        raise HTTPException(status_code=403, detail="Acesso negado aos indicadores gerenciais.")

    inst_dojo_ids: list[int] | None = None
    if current_user and current_user.get("role") == "INSTRUCTOR":
        inst_dojo_ids = get_instructor_dojo_ids(db, int(current_user.get("sub")))
        if dojo_id is not None and dojo_id not in inst_dojo_ids:
            raise HTTPException(status_code=403, detail="Acesso negado aos indicadores deste dojo.")

    # Default to last 6 months if no dates provided
    if not end_date:
        end_date = datetime.date.today().strftime("%Y-%m")
    if not start_date:
        start_date_obj = datetime.date.today().replace(day=1)
        for _ in range(5):
            start_date_obj = (start_date_obj - datetime.timedelta(days=1)).replace(day=1)
        start_date = start_date_obj.strftime("%Y-%m")

    if not _CHART_MONTH_RE.match(start_date.strip()) or not _CHART_MONTH_RE.match(end_date.strip()):
        raise HTTPException(status_code=400, detail="Formato de data inválido. Use YYYY-MM.")

    start_date = start_date.strip()
    end_date = end_date.strip()
    current_date = datetime.datetime.strptime(f"{start_date}-01", "%Y-%m-%d").date()
    end_date_obj = datetime.datetime.strptime(f"{end_date}-01", "%Y-%m-%d").date()

    if current_date > end_date_obj:
        raise HTTPException(status_code=400, detail="A data inicial não pode ser posterior à data final.")

    total_months = (end_date_obj.year - current_date.year) * 12 + (end_date_obj.month - current_date.month) + 1
    if total_months > 60:
        raise HTTPException(status_code=400, detail="O intervalo máximo permitido para o gráfico é de 60 meses.")
        
    # We will fetch all attendances joined with realized sessions in the date range
    query = db.query(ClassSession.date, Attendance.user_id)\
              .join(Attendance, ClassSession.id == Attendance.session_id)\
              .filter(ClassSession.status == "REALIZADO")\
              .filter(ClassSession.date >= f"{start_date}-01")\
              .filter(ClassSession.date <= f"{end_date}-31")
              
    if dojo_id:
        query = query.filter(ClassSession.dojo_id == dojo_id)
    elif inst_dojo_ids is not None:
        if inst_dojo_ids:
            query = query.filter(ClassSession.dojo_id.in_(inst_dojo_ids))
        else:
            query = query.filter(ClassSession.id == -1)
        
    records = query.all()
    
    # Group by YYYY-MM for attendances
    data_by_month = {}
    for r in records:
        month_str = r[0][:7] # Extract YYYY-MM
        if month_str not in data_by_month:
            data_by_month[month_str] = {"attendances": 0}
        data_by_month[month_str]["attendances"] += 1

    # Sum confirmed event presences within [start_date, end_date]
    ev_query = (
        db.query(Event.date_time, EventPresence.user_id, EventPresence.event_id)
        .join(EventPresence, Event.id == EventPresence.event_id)
        .filter(
            func.upper(func.trim(EventPresence.status)).in_(COUNTED_EVENT_PRESENCE_STATUSES),
            or_(Event.status.is_(None), func.upper(func.trim(Event.status)) != "CANCELLED"),
        )
    )
    if dojo_id:
        ev_query = ev_query.filter(Event.dojo_id == dojo_id)
    elif inst_dojo_ids is not None:
        if inst_dojo_ids:
            ev_query = ev_query.filter(Event.dojo_id.in_(inst_dojo_ids))
        else:
            ev_query = ev_query.filter(Event.id == -1)

    start_bound = f"{start_date}-01"
    end_bound = f"{end_date}-31"
    seen_ev_pairs: set[tuple[int, int]] = set()
    for ev_dt, ev_uid, ev_id in ev_query.all():
        pair = (int(ev_uid), int(ev_id))
        if pair in seen_ev_pairs:
            continue
        ev_date_iso, _ = extract_event_date_and_time(ev_dt)
        if ev_date_iso and start_bound <= ev_date_iso <= end_bound:
            seen_ev_pairs.add(pair)
            m_str = ev_date_iso[:7]
            if m_str not in data_by_month:
                data_by_month[m_str] = {"attendances": 0}
            data_by_month[m_str]["attendances"] += 1
        
    # Fetch all active students to calculate historical active count
    user_query = db.query(User.start_date).filter(User.role == "STUDENT", User.is_active == True)
    if dojo_id:
        user_query = user_query.filter(User.dojo_id == dojo_id)
    elif inst_dojo_ids is not None:
        if inst_dojo_ids:
            user_query = user_query.filter(User.dojo_id.in_(inst_dojo_ids))
        else:
            user_query = user_query.filter(User.id == -1)
    all_active_users = user_query.all()
        
    # Generate labels from start_date to end_date
    labels = []
    attendances_values = []
    active_users_values = []
    
    while current_date <= end_date_obj:
        month_str = current_date.strftime("%Y-%m")
        
        # Format label (e.g., "Jan/2023")
        months_pt = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]
        label = f"{months_pt[current_date.month - 1]}/{current_date.year}"
        labels.append(label)
        
        # Calculate attendances for the month
        if month_str in data_by_month:
            attendances_values.append(data_by_month[month_str]["attendances"])
        else:
            attendances_values.append(0)
            
        # Determine the last day of the current month
        if current_date.month == 12:
            next_month = current_date.replace(year=current_date.year + 1, month=1)
        else:
            next_month = current_date.replace(month=current_date.month + 1)
        last_day = next_month - datetime.timedelta(days=1)
        last_day_str = last_day.strftime("%Y-%m-%d")
        
        # Calculate active users up to this month
        active_count = 0
        for u in all_active_users:
            if not u.start_date or u.start_date <= last_day_str:
                active_count += 1
        active_users_values.append(active_count)
            
        # Increment month
        current_date = next_month
            
    return {
        "labels": labels,
        "attendances": attendances_values,
        "active_users": active_users_values
    }


@router.get("/api/notifications")
def list_user_notifications(request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user or not current_user.get("sub"):
        raise HTTPException(status_code=401, detail="Não autenticado.")

    summary = get_user_notifications(db, current_user)
    return {
        "notifications": summary["items"],
        "items": summary["items"],
        "unread_count": summary["unread_count"],
        "total_count": summary["total_count"],
    }


@router.post("/api/notifications/mark-read")
async def mark_user_notifications_read(request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user or not current_user.get("sub"):
        raise HTTPException(status_code=401, detail="Não autenticado.")

    notification_key: str | None = request.query_params.get("notification_key")
    mark_all_raw = request.query_params.get("mark_all")

    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        try:
            payload = await request.json()
            if isinstance(payload, dict):
                if payload.get("notification_key") is not None:
                    notification_key = str(payload.get("notification_key"))
                if payload.get("mark_all") is not None:
                    mark_all_raw = payload.get("mark_all")
        except Exception:
            pass
    elif "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        form_data = await request.form()
        if form_data.get("notification_key") is not None:
            notification_key = str(form_data.get("notification_key"))
        if form_data.get("mark_all") is not None:
            mark_all_raw = form_data.get("mark_all")

    if isinstance(mark_all_raw, bool):
        mark_all = mark_all_raw
    else:
        mark_all = str(mark_all_raw or "").strip().lower() in ("1", "true", "on", "yes", "sim")

    clean_key = notification_key.strip() if notification_key else None
    if not mark_all and not clean_key:
        raise HTTPException(
            status_code=400,
            detail="Informe 'notification_key' ou 'mark_all=true' para marcar leitura.",
        )

    result = mark_notifications_read(
        db,
        current_user,
        notification_key=clean_key,
        mark_all=mark_all,
    )
    return result

@router.get("/")
def dashboard_page(request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    user_role = current_user.get("role") if current_user else None
    is_student = user_role == "STUDENT"
    is_instructor = user_role == "INSTRUCTOR"
    user_id = int(current_user.get("sub")) if current_user and current_user.get("sub") else None

    if is_instructor and user_id:
        inst_dojo_ids = get_instructor_dojo_ids(db, user_id)
        if inst_dojo_ids:
            dojos = db.query(Dojo).filter(Dojo.id.in_(inst_dojo_ids)).all()
            active_students_count = db.query(User).filter(User.role == "STUDENT", User.is_active == True, User.dojo_id.in_(inst_dojo_ids)).count()
            inactive_students_count = db.query(User).filter(User.role == "STUDENT", User.is_active == False, User.dojo_id.in_(inst_dojo_ids)).count()
        else:
            dojos = []
            active_students_count = 0
            inactive_students_count = 0
    else:
        inst_dojo_ids = None
        dojos = db.query(Dojo).all()
        active_students_count = db.query(User).filter(User.role == "STUDENT", User.is_active == True).count()
        inactive_students_count = db.query(User).filter(User.role == "STUDENT", User.is_active == False).count()
    
    student_evolution = None
    student_attendance_history = []

    if is_student and user_id:
        # Para ALUNOS: filtra apenas as suas próprias informações
        ready_for_exam = db.query(User).filter(User.id == user_id, User.ready_for_exam == True, User.is_active == True).all()
        pending_guests = db.query(GuestApproval).filter(GuestApproval.student_id == user_id, GuestApproval.status == "PENDING").all()
        pending_classifieds = db.query(Classified).filter(Classified.author_id == user_id, Classified.status == "PENDING_SENSEI").all()
        student_obj = db.query(User).options(joinedload(User.dojo)).filter(User.id == user_id).first()

        if student_obj:
            summary = get_user_training_summary(db, student_obj)
            att_rows = (
                db.query(Attendance)
                .join(ClassSession, Attendance.session_id == ClassSession.id)
                .options(
                    joinedload(Attendance.session).joinedload(ClassSession.dojo),
                    joinedload(Attendance.session).joinedload(ClassSession.schedule),
                )
                .filter(Attendance.user_id == user_id, ClassSession.status == "REALIZADO")
                .order_by(ClassSession.date.desc(), Attendance.id.desc())
                .all()
            )
            for att in att_rows:
                sess = att.session
                if not sess:
                    continue
                is_inter_dojo = bool(
                    att.is_guest or (student_obj.dojo_id is not None and sess.dojo_id != student_obj.dojo_id)
                )
                is_extraordinary = bool(sess.schedule and sess.schedule.is_extraordinary)
                student_attendance_history.append({
                    "date": sess.date,
                    "schedule_title": sess.schedule.title if sess.schedule else "Treino Regular",
                    "dojo_name": sess.dojo.name if sess.dojo else "RioAiki Dojo",
                    "is_inter_dojo": is_inter_dojo,
                    "is_extraordinary": is_extraordinary,
                    "is_event": False,
                    "notes": (sess.notes or "").strip(),
                })

            ev_pres_rows = (
                db.query(EventPresence)
                .join(Event, EventPresence.event_id == Event.id)
                .options(joinedload(EventPresence.event).joinedload(Event.dojo))
                .filter(
                    EventPresence.user_id == user_id,
                    func.upper(func.trim(EventPresence.status)).in_(COUNTED_EVENT_PRESENCE_STATUSES),
                    or_(Event.status.is_(None), func.upper(func.trim(Event.status)) != "CANCELLED"),
                )
                .all()
            )
            seen_ev_ids: set[int] = set()
            for ep in ev_pres_rows:
                ev = ep.event
                if not ev or ev.id in seen_ev_ids:
                    continue
                seen_ev_ids.add(ev.id)
                ev_date_iso, ev_time = extract_event_date_and_time(ev.date_time)
                student_attendance_history.append({
                    "date": ev_date_iso or (ev.date_time or "")[:10],
                    "schedule_title": ev.title or "Evento RioAiki",
                    "dojo_name": ev.dojo.name if ev.dojo else (ev.location or "Evento RioAiki"),
                    "is_inter_dojo": False,
                    "is_extraordinary": False,
                    "is_event": True,
                    "notes": f"Evento ({ev_time})" if ev_time else "Evento / Seminário",
                })

            student_attendance_history.sort(key=lambda item: item.get("date") or "", reverse=True)

            current_rank = student_obj.belt_rank or "Mukyu"
            req_att = get_required_attendances(current_rank)
            total_att = summary["total_trainings"]
            progress_pct = min(100, int((total_att / req_att) * 100)) if req_att > 0 else 100
            is_ready = bool(student_obj.ready_for_exam) or (total_att >= req_att)
            student_evolution = {
                "current_rank": current_rank,
                "next_rank": get_next_belt_rank(current_rank),
                "total_attendances": total_att,
                "classes_count": summary["classes_total"],
                "events_count": summary["events_count"],
                "req_attendances": req_att,
                "progress_pct": progress_pct,
                "ready_for_exam": is_ready,
            }
    elif is_instructor and user_id:
        # Para INSTRUTOR: visão gerencial filtrada aos dojos vinculados + moderação de classificados
        if inst_dojo_ids:
            scope_users = (
                db.query(User)
                .options(joinedload(User.dojo), joinedload(User.supervisor_sensei))
                .filter(User.is_active == True, User.dojo_id.in_(inst_dojo_ids))
                .all()
            )
        else:
            scope_users = []
        scope_summaries = get_users_training_summaries(db, scope_users)
        ready_for_exam = [
            u
            for u in scope_users
            if u.ready_for_exam
            or (
                u.role == "STUDENT"
                and scope_summaries[u.id]["total_trainings"] >= get_required_attendances(u.belt_rank)
            )
        ]
        for st in ready_for_exam:
            st_sum = scope_summaries.get(st.id, {})
            setattr(st, "consolidated_attendances", st_sum.get("total_trainings", st.total_attendances or 0))
            setattr(st, "classes_attendances", st_sum.get("classes_total", st.total_attendances or 0))
            setattr(st, "events_attendances", st_sum.get("events_count", 0))
        pending_guests = []
        pending_classifieds = db.query(Classified).filter(Classified.status == "PENDING_SENSEI").all()
        student_obj = None
    else:
        # Para SENSEI e ADMIN: visão gerencial completa
        scope_users = (
            db.query(User)
            .options(joinedload(User.dojo), joinedload(User.supervisor_sensei))
            .filter(User.is_active == True)
            .all()
        )
        scope_summaries = get_users_training_summaries(db, scope_users)
        ready_for_exam = [
            u
            for u in scope_users
            if u.ready_for_exam
            or (
                u.role == "STUDENT"
                and scope_summaries[u.id]["total_trainings"] >= get_required_attendances(u.belt_rank)
            )
        ]
        for st in ready_for_exam:
            st_sum = scope_summaries.get(st.id, {})
            setattr(st, "consolidated_attendances", st_sum.get("total_trainings", st.total_attendances or 0))
            setattr(st, "classes_attendances", st_sum.get("classes_total", st.total_attendances or 0))
            setattr(st, "events_attendances", st_sum.get("events_count", 0))
        pending_guests = db.query(GuestApproval).filter(GuestApproval.status == "PENDING").all()
        pending_classifieds = db.query(Classified).filter(Classified.status == "PENDING_SENSEI").all()
        student_obj = None

    # Read graduacao.txt for class requirements per rank
    grad_requirements = {}
    grad_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "arquivos", "graduação.txt")
    if os.path.exists(grad_file):
        with open(grad_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and "-" in line:
                    parts = re.split(r'\s*-\s*', line)
                    if len(parts) >= 2:
                        req_val = parts[-1].strip()
                        rank_key = " - ".join(parts[:-1]).strip().lower()
                        grad_requirements[rank_key] = req_val

    def get_req_for_rank(rank_str):
        if not rank_str:
            return None
        r_lower = rank_str.lower().replace("º", "").replace("°", "")
        for k, v in grad_requirements.items():
            k_clean = k.replace("º", "").replace("°", "")
            if k_clean in r_lower or r_lower in k_clean:
                return v
        for term in ['5 kyu', '4 kyu', '3 kyu', '2 kyu', '1 kyu', '6 kyu', 'shodan', 'nidan', 'sandan', 'yondan', 'godan', 'rokudan', '1 dan', '2 dan', '3 dan', '4 dan', '5 dan', '6 dan']:
            if term in r_lower:
                for k, v in grad_requirements.items():
                    k_clean = k.replace("º", "").replace("°", "")
                    if term in k_clean:
                        return v
        return None

    # Read Exames de Faixa Seimeikan.txt for detailed exam technique syllabus per rank
    syllabus_dict = {}
    exam_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "arquivos", "Exames de Faixa Seimeikan.txt")
    if os.path.exists(exam_file):
        with open(exam_file, encoding="utf-8", errors="ignore") as f:
            text = f.read()
        header_regex = re.compile(r'^(\d+\s*(?:Kyu|Dan).*)', re.IGNORECASE | re.MULTILINE)
        matches = list(header_regex.finditer(text))
        for i in range(len(matches)):
            start_pos = matches[i].end()
            end_pos = matches[i+1].start() if i + 1 < len(matches) else len(text)
            header_text = matches[i].group(1).strip()
            body_text = text[start_pos:end_pos].strip()
            syllabus_dict[header_text.lower()] = body_text

    def get_syllabus_for_rank(rank_str):
        r_lower = rank_str.lower()
        for k, v in syllabus_dict.items():
            if r_lower in k or k in r_lower:
                return v
            for term in ['5 kyu', '5º kyu', '4 kyu', '4º kyu', '3 kyu', '3º kyu', '2 kyu', '2º kyu', '1 kyu', '1º kyu', '1 dan', '1º dan', '2 dan', '2º dan', '3 dan', '3º dan', '4 dan', '4º dan']:
                term_clean = term.replace('º', '')
                r_clean = r_lower.replace('º', '')
                if term_clean in r_clean and term_clean in k.replace('º', ''):
                    return v
        return ""

    BELT_VIDEOS = {
        "amarela": "https://youtu.be/9WzlyxkNfGk?si=0hdtoFr1fzoQ76FL",
        "roxa": "https://youtu.be/vhFXjsgAYAM?si=Rw9zlGSbiNH5tiCg",
        "verde": "https://youtu.be/PaAW_EuTaNA?si=fWuRtH2kyrTJ38JT",
        "azul": "https://youtu.be/e8et5X3L5fw?si=JdOGdTkRjJEnBmob",
        "marrom": "https://youtu.be/dM2VWw1WQpI?si=wfntqdtgSgHlj4Bl"
    }

    def get_video_for_rank(color_str):
        c_lower = color_str.lower()
        for k, v in BELT_VIDEOS.items():
            if k in c_lower:
                return v
        return ""

    # Read cores da faixa.txt
    belt_colors_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "arquivos", "cores da faixa.txt")
    belt_colors_list = []
    if os.path.exists(belt_colors_file):
        with open(belt_colors_file, encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]
            for line in lines[1:]:  # Skip header line
                if "-" in line:
                    parts = re.split(r'\s*-\s*', line, maxsplit=1)
                    if len(parts) == 2:
                        rank = parts[0].strip()
                        color = parts[1].strip()
                        req = get_req_for_rank(rank)
                        syll = get_syllabus_for_rank(rank)
                        vid = get_video_for_rank(color)
                        belt_colors_list.append({"rank": rank, "color": color, "requirements": req, "syllabus": syll, "video_url": vid})

    for student in ready_for_exam:
        req_num = get_required_attendances(student.belt_rank)
        setattr(student, "req_attendances", req_num)

    events = db.query(Event).all()

    # Aniversariantes do mês (todos os membros ativos: alunos, senseis e administradores, ordenados pelo dia)
    mes_atual_num = datetime.date.today().month
    active_users_with_birth = (
        db.query(User)
        .options(joinedload(User.dojo))
        .filter(
            User.birth_date.isnot(None),
            User.birth_date != "",
            User.is_active == True,
        )
        .all()
    )
    birthday_entries = []
    for member in active_users_with_birth:
        parsed_dm = _extract_birth_day_month(member.birth_date)
        if parsed_dm and parsed_dm[1] == mes_atual_num:
            birthday_entries.append((parsed_dm[0], (member.name or "").lower(), member))
    birthday_entries.sort(key=lambda item: (item[0], item[1]))
    aniversariantes = [item[2] for item in birthday_entries]

    chart_data = {
        "labels": ["Março", "Abril", "Maio", "Junho", "Julho", "Agosto"],
        "values": [72, 77, 68, 67, 70, active_students_count]
    }

    notifications_summary = get_user_notifications(db, current_user)

    return templates.TemplateResponse(request=request, name="page1_dashboard.html", context={
        "active_page": "dashboard",
        "dojos_count": len(dojos),
        "active_students_count": active_students_count,
        "inactive_students_count": inactive_students_count,
        "ready_for_exam": ready_for_exam,
        "pending_guests": pending_guests,
        "pending_classifieds": pending_classifieds,
        "pending_guests_count": len(pending_guests),
        "pending_classifieds_count": len(pending_classifieds),
        "events": events,
        "dojos": dojos,
        "belt_colors_list": belt_colors_list,
        "student_obj": student_obj,
        "student_evolution": student_evolution,
        "student_attendance_history": student_attendance_history,
        "aniversariantes": aniversariantes,
        "notifications_summary": notifications_summary,
        "upcoming_events_7d": notifications_summary["upcoming_events"],
        "upcoming_extra_classes_7d": notifications_summary["upcoming_extra_classes"],
        "pending_diaries_7d": notifications_summary["pending_diaries"],
        "ready_for_exam_alerts": notifications_summary["ready_for_exam_alerts"],
        "unread_notifications_count": notifications_summary["unread_count"],
        "current_user": getattr(request.state, "user", None),
        "chart_data": chart_data
    })
