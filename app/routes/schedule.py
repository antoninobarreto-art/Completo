from fastapi import APIRouter, Request, Depends, Form, UploadFile, File, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import or_
from typing import List
import datetime
import os
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.database import get_db
from app.models import Dojo, User, ClassSchedule, ClassSession, ClassSessionExternalGuest, Attendance, GuestApproval, Classified
from app.security.rbac import can_manage_dojo, get_instructor_dojo_ids, get_sensei_allowed_dojo_ids
from app.utils import format_date_br, validate_image_upload, validate_doc_upload, get_required_attendances
from app.version import VERSION

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates"))
templates.env.filters["date_br"] = format_date_br
templates.env.globals["system_version"] = VERSION

# Boas Práticas de Mercado para Limites de Upload
MAX_IMAGE_SIZE = 5 * 1024 * 1024   # 5 MB para imagens (JPG, PNG, WEBP)
MAX_DOC_SIZE = 10 * 1024 * 1024    # 10 MB para documentos (PDF, TXT, DOCX)

WEEKDAY_NAMES = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
ALLOWED_SESSION_STATUSES = {"PENDENTE", "REALIZADO", "CANCELADO"}


def _get_sao_paulo_tz() -> datetime.tzinfo:
    try:
        return ZoneInfo("America/Sao_Paulo")
    except ZoneInfoNotFoundError:
        return datetime.timezone(datetime.timedelta(hours=-3))


def _today_sao_paulo() -> datetime.date:
    return datetime.datetime.now(_get_sao_paulo_tz()).date()


def _resolve_week_bounds(week_start: str | None) -> tuple[datetime.date, datetime.date]:
    ref_date = _today_sao_paulo()
    if week_start and week_start.strip():
        try:
            ref_date = datetime.date.fromisoformat(week_start.strip())
        except ValueError:
            pass
    monday = ref_date - datetime.timedelta(days=ref_date.weekday())
    sunday = monday + datetime.timedelta(days=6)
    return monday, sunday


def _get_sensei_allowed_dojo_ids(current_user: dict, db: Session) -> set[int]:
    """Wrapper de compatibilidade para resolução de dojos do Sensei."""
    return get_sensei_allowed_dojo_ids(current_user, db)


@router.get("/schedule")
def schedule_page(request: Request, week_start: str = None, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if current_user and current_user.get("role") == "STUDENT":
        return RedirectResponse(url="/", status_code=303)

    current_role = current_user.get("role") if current_user else None
    all_dojos = db.query(Dojo).all()
    all_schedules = db.query(ClassSchedule).all()
    senseis = db.query(User).filter(or_(User.role.in_(["SENSEI", "ADMIN", "INSTRUCTOR"]), User.is_sensei == True)).all()
    all_students = db.query(User).filter(User.role == "STUDENT", User.is_active == True).all()

    today_sp = _today_sao_paulo()
    monday, sunday = _resolve_week_bounds(week_start)
    week_start_iso = monday.isoformat()
    week_end_iso = sunday.isoformat()
    prev_week_start = (monday - datetime.timedelta(days=7)).isoformat()
    next_week_start = (monday + datetime.timedelta(days=7)).isoformat()
    today_iso = today_sp.isoformat()
    current_week_start_iso = (today_sp - datetime.timedelta(days=today_sp.weekday())).isoformat()
    week_range_label = f"{monday.strftime('%d/%m/%Y')} até {sunday.strftime('%d/%m/%Y')}"

    if current_role == "INSTRUCTOR":
        allowed_dojo_ids = set(get_instructor_dojo_ids(db, int(current_user.get("sub"))))
        dojos = [d for d in all_dojos if d.id in allowed_dojo_ids]
        manageable_dojos = dojos
        schedules = [s for s in all_schedules if s.dojo_id in allowed_dojo_ids]
        approved_guest_student_ids = {
            row[0]
            for row in db.query(GuestApproval.student_id)
            .filter(GuestApproval.status == "APPROVED", GuestApproval.target_dojo_id.in_(allowed_dojo_ids))
            .all()
        } if allowed_dojo_ids else set()
        students = [
            st for st in all_students
            if (st.dojo_id in allowed_dojo_ids) or (st.id in approved_guest_student_ids)
        ]
        week_sessions = (
            db.query(ClassSession)
            .options(joinedload(ClassSession.attendances), joinedload(ClassSession.external_guests))
            .filter(
                ClassSession.date >= week_start_iso,
                ClassSession.date <= week_end_iso,
                ClassSession.dojo_id.in_(allowed_dojo_ids),
            )
            .order_by(ClassSession.id.desc())
            .all()
            if allowed_dojo_ids
            else []
        )
    else:
        dojos = all_dojos
        schedules = all_schedules
        students = all_students
        week_sessions = (
            db.query(ClassSession)
            .options(joinedload(ClassSession.attendances), joinedload(ClassSession.external_guests))
            .filter(ClassSession.date >= week_start_iso, ClassSession.date <= week_end_iso)
            .order_by(ClassSession.id.desc())
            .all()
        )
        if current_role == "SENSEI":
            allowed_dojo_ids = _get_sensei_allowed_dojo_ids(current_user, db)
            manageable_dojos = [d for d in dojos if d.id in allowed_dojo_ids]
        else:
            allowed_dojo_ids = {d.id for d in dojos}
            manageable_dojos = dojos

    active_students_by_dojo: dict[int, int] = {}
    for st in all_students:
        if st.dojo_id is not None:
            active_students_by_dojo[st.dojo_id] = active_students_by_dojo.get(st.dojo_id, 0) + 1

    # Map color stripes per dojo ID to replicate image model
    color_map = {
        1: "stripe-green",
        2: "stripe-red",
        3: "stripe-yellow",
        4: "stripe-blue",
        5: "stripe-purple"
    }

    weekly_columns = []
    sessions_modal_data: dict[str, dict] = {}

    for i, day_code in enumerate(WEEKDAY_NAMES):
        col_date = monday + datetime.timedelta(days=i)
        col_date_iso = col_date.isoformat()
        col_label = f"{col_date.day:02d} - {day_code}"

        day_schedules = [s for s in schedules if s.weekday == day_code]
        cards = []
        for sched in day_schedules:
            # Verifica apenas sessões ocorridas dentro da semana exibida
            matching_session = next(
                (sess for sess in week_sessions if sess.schedule_id == sched.id and sess.date == col_date_iso),
                None,
            )
            if not matching_session:
                matching_session = next(
                    (sess for sess in week_sessions if sess.schedule_id == sched.id),
                    None,
                )

            if matching_session:
                sess_status = (matching_session.status or "REALIZADO").strip().upper()
                if sess_status not in ALLOWED_SESSION_STATUSES:
                    sess_status = "REALIZADO"

                if sess_status == "CANCELADO":
                    status = "Cancelado"
                    ratio_str = None
                elif sess_status == "PENDENTE":
                    status = "Pendente"
                    ratio_str = None
                else:
                    att_count = len(matching_session.attendances) + len(matching_session.external_guests)
                    dojo_total = active_students_by_dojo.get(sched.dojo_id, 0)
                    if dojo_total > 0:
                        ratio_pct = int((att_count / dojo_total) * 100)
                        ratio_str = f"{att_count}/{dojo_total} ({ratio_pct}%)"
                    else:
                        ratio_str = f"{att_count}/0 (0%)"
                    status = "Realizado"

                sessions_modal_data[str(sched.id)] = {
                    "session_id": matching_session.id,
                    "date": matching_session.date,
                    "status": sess_status,
                    "notes": matching_session.notes or "",
                    "photo_url": matching_session.photo_url or "",
                    "document_url": matching_session.document_url or "",
                    "attended_user_ids": [att.user_id for att in matching_session.attendances] if sess_status == "REALIZADO" else [],
                    "external_guests": [
                        {"id": eg.id, "name": eg.name}
                        for eg in sorted(matching_session.external_guests, key=lambda x: x.id)
                    ] if sess_status == "REALIZADO" else [],
                }
            else:
                status = "Pendente"
                ratio_str = None

            stripe = color_map.get(sched.dojo_id, "stripe-blue")

            cards.append({
                "schedule": sched,
                "session": matching_session,
                "status": status,
                "ratio_str": ratio_str,
                "stripe": stripe
            })

        weekly_columns.append({
            "label": col_label,
            "code": day_code,
            "date_iso": col_date_iso,
            "cards": cards
        })

    pending_guests_count = db.query(GuestApproval).filter(GuestApproval.status == "PENDING").count()
    pending_classifieds_count = db.query(Classified).filter(Classified.status == "PENDING_SENSEI").count()

    return templates.TemplateResponse(request=request, name="page3_schedule.html", context={
        "active_page": "schedule",
        "dojos": dojos,
        "manageable_dojos": manageable_dojos,
        "allowed_dojo_ids": allowed_dojo_ids,
        "weekly_columns": weekly_columns,
        "schedules": schedules,
        "sessions": week_sessions,
        "sessions_modal_data": sessions_modal_data,
        "senseis": senseis,
        "students": students,
        "week_start_iso": week_start_iso,
        "week_end_iso": week_end_iso,
        "prev_week_start": prev_week_start,
        "next_week_start": next_week_start,
        "today_iso": today_iso,
        "current_week_start_iso": current_week_start_iso,
        "week_range_label": week_range_label,
        "pending_guests_count": pending_guests_count,
        "pending_classifieds_count": pending_classifieds_count,
        "current_user": current_user
    })

@router.post("/api/schedules/create")
def create_schedule(
    request: Request,
    dojo_id: int = Form(...),
    instructor_sensei_id: int = Form(None),
    weekday: str = Form(...),
    start_time: str = Form(...),
    end_time: str = Form(...),
    title: str = Form(...),
    level: str = Form("Todos os Níveis"),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI", "INSTRUCTOR"]:
        raise HTTPException(status_code=403, detail="Apenas Senseis, Instrutores e Administradores podem cadastrar turmas e horários.")

    dojo = db.query(Dojo).filter(Dojo.id == dojo_id).first()
    if not dojo:
        raise HTTPException(status_code=404, detail="Dojo não encontrado.")

    if not can_manage_dojo(db, current_user, dojo_id):
        raise HTTPException(status_code=403, detail="Você só pode criar horários para os dojos vinculados ao seu perfil.")

    resolved_instructor_id = instructor_sensei_id or dojo.responsible_sensei_id or int(current_user.get("sub"))

    new_schedule = ClassSchedule(
        dojo_id=dojo_id,
        instructor_sensei_id=resolved_instructor_id,
        weekday=weekday,
        start_time=start_time,
        end_time=end_time,
        title=title,
        level=level
    )
    db.add(new_schedule)
    db.commit()
    return RedirectResponse(url="/schedule", status_code=303)

@router.post("/api/schedules/{schedule_id}/update")
def update_schedule(
    schedule_id: int,
    request: Request,
    dojo_id: int = Form(...),
    instructor_sensei_id: int = Form(None),
    weekday: str = Form(...),
    start_time: str = Form(...),
    end_time: str = Form(...),
    title: str = Form(...),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI", "INSTRUCTOR"]:
        raise HTTPException(status_code=403, detail="Apenas Senseis, Instrutores e Administradores podem alterar horários da grade.")

    schedule = db.query(ClassSchedule).filter(ClassSchedule.id == schedule_id).first()
    if not schedule:
        raise HTTPException(status_code=404, detail="Horário não encontrado.")

    target_dojo = db.query(Dojo).filter(Dojo.id == dojo_id).first()
    if not target_dojo:
        raise HTTPException(status_code=404, detail="Dojo não encontrado.")

    if not can_manage_dojo(db, current_user, schedule.dojo_id) or not can_manage_dojo(db, current_user, dojo_id):
        raise HTTPException(status_code=403, detail="Você só pode editar horários dos dojos vinculados ao seu perfil.")

    schedule.dojo_id = dojo_id
    if instructor_sensei_id is not None:
        schedule.instructor_sensei_id = instructor_sensei_id
    schedule.weekday = weekday
    schedule.start_time = start_time
    schedule.end_time = end_time
    schedule.title = title
    db.commit()
    return RedirectResponse(url="/schedule", status_code=303)


@router.post("/api/schedules/{schedule_id}/delete")
def delete_schedule(schedule_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI", "INSTRUCTOR"]:
        raise HTTPException(status_code=403, detail="Apenas Senseis, Instrutores e Administradores podem excluir horários da grade.")

    schedule = db.query(ClassSchedule).filter(ClassSchedule.id == schedule_id).first()
    if not schedule:
        raise HTTPException(status_code=404, detail="Horário não encontrado.")

    if not can_manage_dojo(db, current_user, schedule.dojo_id):
        raise HTTPException(status_code=403, detail="Você só pode excluir horários dos dojos vinculados ao seu perfil.")

    # Preserva sessões históricas desvinculando schedule_id antes de remover o horário
    db.query(ClassSession).filter(ClassSession.schedule_id == schedule_id).update(
        {ClassSession.schedule_id: None}, synchronize_session=False
    )
    db.query(ClassSchedule).filter(ClassSchedule.id == schedule_id).delete(synchronize_session=False)
    db.commit()

    accept_header = request.headers.get("accept", "")
    if "application/json" in accept_header or request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JSONResponse({"status": "success", "message": "Horário excluído com sucesso!"})
    return RedirectResponse(url="/schedule", status_code=303)

def _remove_session_file_if_unused(file_url: str | None, column_attr, current_session_id: int, upload_dir: str, db: Session) -> None:
    """Remove arquivo de sessão em static/uploads/sessions se não estiver referenciado por outra sessão."""
    if not file_url or not file_url.startswith("/static/uploads/sessions/"):
        return
    in_other_session = (
        db.query(ClassSession.id)
        .filter(column_attr == file_url, ClassSession.id != current_session_id)
        .first()
    )
    if in_other_session:
        return
    filename = os.path.basename(file_url)
    candidate = os.path.realpath(os.path.join(upload_dir, filename))
    base_dir = os.path.realpath(upload_dir)
    if candidate.startswith(base_dir + os.sep) and os.path.isfile(candidate):
        try:
            os.remove(candidate)
        except OSError:
            pass


@router.post("/api/sessions/create-with-attendance")
async def create_session_attendance(
    request: Request,
    schedule_id: int = Form(...),
    session_id: str = Form(None),
    date: str = Form(...),
    notes: str = Form(None),
    status: str = Form("REALIZADO"),
    student_ids: List[int] = Form([]),
    single_class_guest_student_id: str = Form(None),
    single_class_guest_name: str = Form(None),
    external_guests_submitted: str = Form(None),
    keep_external_guest_ids: List[int] = Form([]),
    remove_photo: str = Form("0"),
    remove_document: str = Form("0"),
    photo_file: UploadFile = File(None),
    doc_file: UploadFile = File(None),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI", "INSTRUCTOR"]:
        raise HTTPException(status_code=403, detail="Apenas Senseis, Instrutores e Administradores podem registrar aulas e presenças.")

    schedule = db.query(ClassSchedule).filter(ClassSchedule.id == schedule_id).first()
    if not schedule:
        return RedirectResponse(url="/schedule", status_code=303)

    if not can_manage_dojo(db, current_user, schedule.dojo_id):
        raise HTTPException(status_code=403, detail="Acesso negado. Você só pode registrar aulas nos horários dos seus dojos.")

    target_status = (status or "REALIZADO").strip().upper()
    if target_status not in ALLOWED_SESSION_STATUSES:
        raise HTTPException(status_code=400, detail="Status de aula inválido. Use PENDENTE, REALIZADO ou CANCELADO.")

    upload_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "uploads", "sessions")
    os.makedirs(upload_dir, exist_ok=True)

    new_photo_url = None
    new_doc_url = None

    # Processing Photo Upload (Max 5MB)
    if photo_file and photo_file.filename:
        content = await photo_file.read()
        ext = validate_image_upload(photo_file.filename, content, MAX_IMAGE_SIZE)
        if ext:
            unique_filename = f"photo_{uuid.uuid4().hex[:8]}{ext}"
            file_path = os.path.join(upload_dir, unique_filename)
            with open(file_path, "wb") as f:
                f.write(content)
            new_photo_url = f"/static/uploads/sessions/{unique_filename}"

    # Processing Document Upload (Max 10MB)
    if doc_file and doc_file.filename:
        content = await doc_file.read()
        ext = validate_doc_upload(doc_file.filename, content, MAX_DOC_SIZE)
        if ext:
            unique_filename = f"doc_{uuid.uuid4().hex[:8]}{ext}"
            file_path = os.path.join(upload_dir, unique_filename)
            with open(file_path, "wb") as f:
                f.write(content)
            new_doc_url = f"/static/uploads/sessions/{unique_filename}"

    parsed_guest_student_id = (
        int(single_class_guest_student_id.strip())
        if single_class_guest_student_id and str(single_class_guest_student_id).strip().isdigit()
        else None
    )

    target_student_ids = list(dict.fromkeys(student_ids)) if target_status == "REALIZADO" else []
    if target_status == "REALIZADO" and parsed_guest_student_id and parsed_guest_student_id not in target_student_ids:
        target_student_ids.append(parsed_guest_student_id)

    clean_notes = notes.strip() if notes and notes.strip() else None

    parsed_session_id = (
        int(session_id.strip())
        if session_id and str(session_id).strip().isdigit()
        else None
    )

    session = None
    if parsed_session_id:
        session = (
            db.query(ClassSession)
            .filter(ClassSession.id == parsed_session_id, ClassSession.schedule_id == schedule.id)
            .first()
        )
    if not session:
        session = (
            db.query(ClassSession)
            .filter(ClassSession.schedule_id == schedule.id, ClassSession.date == date)
            .order_by(ClassSession.id.desc())
            .first()
        )

    is_editing = session is not None
    wants_remove_photo = str(remove_photo).strip().lower() in ("1", "true", "on", "yes")
    wants_remove_doc = str(remove_document).strip().lower() in ("1", "true", "on", "yes")

    if is_editing:
        session.date = date
        session.status = target_status
        session.notes = clean_notes
        if new_photo_url is not None:
            old_photo = session.photo_url
            session.photo_url = new_photo_url
            if old_photo and old_photo != new_photo_url:
                _remove_session_file_if_unused(old_photo, ClassSession.photo_url, session.id, upload_dir, db)
        elif wants_remove_photo and session.photo_url:
            old_photo = session.photo_url
            session.photo_url = None
            _remove_session_file_if_unused(old_photo, ClassSession.photo_url, session.id, upload_dir, db)

        if new_doc_url is not None:
            old_doc = session.document_url
            session.document_url = new_doc_url
            if old_doc and old_doc != new_doc_url:
                _remove_session_file_if_unused(old_doc, ClassSession.document_url, session.id, upload_dir, db)
        elif wants_remove_doc and session.document_url:
            old_doc = session.document_url
            session.document_url = None
            _remove_session_file_if_unused(old_doc, ClassSession.document_url, session.id, upload_dir, db)
        db.flush()
    else:
        session = ClassSession(
            schedule_id=schedule.id,
            dojo_id=schedule.dojo_id,
            date=date,
            instructor_sensei_id=schedule.instructor_sensei_id,
            notes=clean_notes,
            status=target_status,
            photo_url=new_photo_url,
            document_url=new_doc_url,
        )
        db.add(session)
        db.flush()

    # Reconciliar presenças de alunos cadastrados sem duplicar contagem em edições
    existing_att_by_uid = {
        a.user_id: a
        for a in db.query(Attendance).filter(Attendance.session_id == session.id).all()
    }
    target_uid_set = set(target_student_ids)

    for uid, att in existing_att_by_uid.items():
        if uid not in target_uid_set:
            st = db.query(User).filter(User.id == uid).first()
            if st and (st.total_attendances or 0) > 0:
                st.total_attendances -= 1
            db.delete(att)

    for st_id in target_student_ids:
        if st_id in existing_att_by_uid:
            continue
        st = db.query(User).filter(User.id == st_id).first()
        if st:
            is_guest = (st.dojo_id != schedule.dojo_id) or (st_id == parsed_guest_student_id)
            att = Attendance(
                session_id=session.id,
                user_id=st.id,
                is_guest=is_guest,
                guest_approved=True,
            )
            db.add(att)
            st.total_attendances = (st.total_attendances or 0) + 1
            req_att = get_required_attendances(st.belt_rank)
            if st.total_attendances >= req_att:
                st.ready_for_exam = True

    # Reconciliar visitantes externos (sem cadastro no sistema)
    if target_status != "REALIZADO":
        db.query(ClassSessionExternalGuest).filter(
            ClassSessionExternalGuest.session_id == session.id
        ).delete(synchronize_session=False)
    else:
        if is_editing and external_guests_submitted == "1":
            keep_set = set(keep_external_guest_ids)
            existing_guests = db.query(ClassSessionExternalGuest).filter(
                ClassSessionExternalGuest.session_id == session.id
            ).all()
            for eg in existing_guests:
                if eg.id not in keep_set:
                    db.delete(eg)
            db.flush()

        if single_class_guest_name and single_class_guest_name.strip():
            clean_guest_name = single_class_guest_name.strip()
            existing_names = {
                eg.name.strip().lower()
                for eg in db.query(ClassSessionExternalGuest).filter(
                    ClassSessionExternalGuest.session_id == session.id
                ).all()
            }
            if clean_guest_name.lower() not in existing_names:
                db.add(ClassSessionExternalGuest(session_id=session.id, name=clean_guest_name))

    db.commit()
    redirect_url = "/schedule"
    if date and date.strip():
        try:
            sess_date = datetime.date.fromisoformat(date.strip())
            sess_monday = sess_date - datetime.timedelta(days=sess_date.weekday())
            redirect_url = f"/schedule?week_start={sess_monday.isoformat()}"
        except ValueError:
            pass
    return RedirectResponse(url=redirect_url, status_code=303)

@router.post("/api/guest-approvals/create")
def create_guest_approval(
    request: Request,
    student_id: int = Form(...),
    target_dojo_id: int = Form(...),
    notes: str = Form(None),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        raise HTTPException(status_code=401, detail="Não autenticado.")

    # Aluno só pode solicitar para si mesmo; Sensei/Admin podem solicitar para qualquer aluno
    if current_user.get("role") == "STUDENT":
        student_id = int(current_user.get("sub"))

    student = db.query(User).filter(User.id == student_id).first()
    if not student:
        return RedirectResponse(url="/schedule", status_code=303)

    # Find student's supervisor sensei
    supervisor_id = student.supervisor_sensei_id
    if not supervisor_id:
        # Fallback to any sensei if not set
        first_sensei = db.query(User).filter(User.role == "SENSEI").first()
        supervisor_id = first_sensei.id if first_sensei else student_id

    approval = GuestApproval(
        student_id=student.id,
        origin_dojo_id=student.dojo_id or target_dojo_id,
        target_dojo_id=target_dojo_id,
        sensei_id=supervisor_id,
        status="PENDING",
        notes=notes
    )
    db.add(approval)
    db.commit()
    return RedirectResponse(url="/schedule", status_code=303)

ALLOWED_APPROVAL_STATUSES = {"PENDING", "APPROVED", "REJECTED"}

@router.post("/api/guest-approvals/{approval_id}/status")
def update_guest_approval_status(approval_id: int, request: Request, status: str, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI"]:
        raise HTTPException(status_code=403, detail="Apenas Senseis e Administradores podem aprovar ou rejeitar solicitações de convidados.")

    status = (status or "").strip().upper()
    if status not in ALLOWED_APPROVAL_STATUSES:
        return JSONResponse({"error": "Status inválido. Use PENDING, APPROVED ou REJECTED."}, status_code=400)

    approval = db.query(GuestApproval).filter(GuestApproval.id == approval_id).first()
    if approval:
        approval.status = status
        db.commit()
        return JSONResponse({"status": "success", "approval_status": approval.status})
    return JSONResponse({"error": "Approval not found"}, status_code=404)
