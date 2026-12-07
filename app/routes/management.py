from fastapi import APIRouter, Request, Depends, Form, File, UploadFile, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import or_, func
from sqlalchemy.exc import IntegrityError
import os
import unicodedata
import uuid

from app.database import get_db
from app.models import (
    Dojo, DojoInstructor, User, GuestApproval, Classified, Attendance,
    ClassSession, ClassSessionExternalGuest, ClassSchedule, FinancialTransaction,
    Event, EventPresence, EventTask
)
from app.security.rbac import (
    get_instructor_dojo_ids,
    get_sensei_allowed_dojo_ids,
    can_manage_dojo,
    sync_instructor_dojo_links,
)
from app.security.auth import hash_password
from app.services.training_counts import (
    COUNTED_EVENT_PRESENCE_STATUSES,
    extract_event_date_and_time,
    get_user_training_summary,
    get_users_training_summaries,
)
from app.utils import format_date_br, validate_image_upload, decode_and_validate_image, get_required_attendances, sanitize_photo_url
from app.version import VERSION

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates"))
templates.env.filters["date_br"] = format_date_br
templates.env.filters["req_attendances"] = get_required_attendances
templates.env.globals["system_version"] = VERSION

MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5 MB

def is_admin(user_dict: dict) -> bool:
    return user_dict and user_dict.get("role") == "ADMIN"

def can_manage_student(current_user_dict: dict, target_user: User, db: Session) -> bool:
    if not current_user_dict:
        return False
    role = current_user_dict.get("role")
    current_id = int(current_user_dict.get("sub"))

    if role == "ADMIN":
        return True

    if role == "INSTRUCTOR":
        # Instrutor nunca pode editar/gerenciar contas ADMIN ou SENSEI
        if target_user.role in ("ADMIN", "SENSEI"):
            return False
        if current_id == target_user.id:
            return True
        if target_user.role == "STUDENT":
            inst_dojo_ids = get_instructor_dojo_ids(db, current_id)
            return bool(target_user.dojo_id is not None and target_user.dojo_id in inst_dojo_ids)
        return False

    # Próprio usuário editando seu perfil
    if current_id == target_user.id:
        return True

    if role == "SENSEI":
        allowed = get_sensei_allowed_dojo_ids(current_user_dict, db)
        # Sensei edita/visualiza alunos sob sua supervisão ou do seu dojo
        if target_user.role == "STUDENT":
            if target_user.supervisor_sensei_id == current_id:
                return True
            if target_user.dojo_id and target_user.dojo_id in allowed:
                return True
            if target_user.dojo and target_user.dojo.responsible_sensei_id == current_id:
                return True
        elif target_user.role == "INSTRUCTOR":
            if target_user.dojo_id and target_user.dojo_id in allowed:
                return True
            inst_links = get_instructor_dojo_ids(db, target_user.id)
            return any(d_id in allowed for d_id in inst_links)
    return False

def _normalize_sort_name(name: str | None) -> str:
    raw = unicodedata.normalize("NFKD", (name or "").strip())
    without_marks = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
    return without_marks.casefold()


def _build_management_redirect_url(tab: str | None = None, dojo_id: str | int | None = None, default_tab: str = "students") -> str:
    target_tab = (tab or default_tab or "students").strip().lower()
    if target_tab not in ("dojos", "senseis", "alunos", "students"):
        target_tab = default_tab
    if target_tab == "alunos":
        target_tab = "students"
    params = [f"tab={target_tab}"]
    if dojo_id is not None and str(dojo_id).strip() and str(dojo_id).strip() != "None":
        params.append(f"dojo_id={str(dojo_id).strip()}")
    return "/management?" + "&".join(params)


@router.get("/management")
def management_page(request: Request, tab: str = None, view: str = None, dojo_id: str = None, status: str = None, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI", "INSTRUCTOR"]:
        return RedirectResponse(url="/", status_code=303)

    current_role = current_user.get("role")
    all_dojos = db.query(Dojo).all()
    all_users = db.query(User).all()
    users_by_id = {u.id: u for u in all_users}

    instructor_links = db.query(DojoInstructor).all()
    instructor_dojos_map: dict[int, list[int]] = {}
    dojo_instructors_map: dict[int, list[int]] = {}
    for link in instructor_links:
        instructor_dojos_map.setdefault(link.user_id, []).append(link.dojo_id)
        dojo_instructors_map.setdefault(link.dojo_id, []).append(link.user_id)

    dojos_by_id = {d.id: d for d in all_dojos}
    dojo_linked_instructors_map: dict[int, list[User]] = {}
    for d_id, uids in dojo_instructors_map.items():
        linked_users = [users_by_id[uid] for uid in uids if uid in users_by_id]
        linked_users.sort(key=lambda u: (_normalize_sort_name(u.name), u.id or 0))
        dojo_linked_instructors_map[d_id] = linked_users

    instructor_linked_dojo_names_map: dict[int, list[str]] = {}
    for uid, d_ids in instructor_dojos_map.items():
        names = [dojos_by_id[d_id].name for d_id in d_ids if d_id in dojos_by_id]
        names.sort(key=_normalize_sort_name)
        instructor_linked_dojo_names_map[uid] = names

    all_senseis = sorted(
        db.query(User).filter(or_(User.role.in_(["SENSEI", "ADMIN", "INSTRUCTOR"]), User.is_sensei == True)).all(),
        key=lambda u: (_normalize_sort_name(u.name), u.id or 0),
    )
    all_students = sorted(
        db.query(User).filter(User.role == "STUDENT", User.is_sensei != True).all(),
        key=lambda u: (_normalize_sort_name(u.name), u.id or 0),
    )
    all_instructors = sorted(
        [u for u in all_users if u.role == "INSTRUCTOR"],
        key=lambda u: (_normalize_sort_name(u.name), u.id or 0),
    )

    if current_role == "INSTRUCTOR":
        cur_id = int(current_user.get("sub"))
        inst_dojo_ids = set(get_instructor_dojo_ids(db, cur_id))
        dojos = [d for d in all_dojos if d.id in inst_dojo_ids]
        students = [s for s in all_students if s.dojo_id in inst_dojo_ids]
        resp_sensei_ids = {d.responsible_sensei_id for d in dojos if d.responsible_sensei_id}
        linked_inst_ids = {uid for d in dojos for uid in dojo_instructors_map.get(d.id, [])} | {cur_id}
        senseis = [u for u in all_senseis if u.id in resp_sensei_ids or u.id in linked_inst_ids]
        users = all_users
    else:
        dojos = all_dojos
        students = all_students
        senseis = all_senseis
        users = all_users

    pending_guests_count = db.query(GuestApproval).filter(GuestApproval.status == "PENDING").count()
    pending_classifieds_count = db.query(Classified).filter(Classified.status == "PENDING_SENSEI").count()

    # Contagem consolidada unificada por usuário: aulas regulares + extraordinárias + eventos confirmados
    user_training_summaries = get_users_training_summaries(db, users)
    student_attendance_counts = {
        u.id: user_training_summaries[u.id]["total_trainings"]
        for u in users
    }

    sensei_managed_dojos = dojos
    default_sensei_dojo_id = None
    sensei_allowed_dojo_ids: set[int] = {d.id for d in dojos}

    if is_admin(current_user):
        def can_view_health(target) -> bool:
            return True
    elif current_role == "INSTRUCTOR":
        cur_id = int(current_user.get("sub"))
        sensei_allowed_dojo_ids = set(get_instructor_dojo_ids(db, cur_id))
        sensei_managed_dojos = [d for d in dojos if d.id in sensei_allowed_dojo_ids]
        if sensei_managed_dojos:
            default_sensei_dojo_id = sensei_managed_dojos[0].id

        def can_view_health(target) -> bool:
            if target.id == cur_id:
                return True
            if target.role != "STUDENT":
                return False
            return bool(target.dojo_id is not None and target.dojo_id in sensei_allowed_dojo_ids)
    else:
        cur_id = int(current_user.get("sub"))
        sensei_db = db.query(User).filter(User.id == cur_id).first()
        own_dojo_id = sensei_db.dojo_id if sensei_db else None
        managed_ids = {d.id for d in dojos if d.responsible_sensei_id == cur_id}
        sensei_allowed_dojo_ids = get_sensei_allowed_dojo_ids(current_user, db)

        responsible_dojos = [d for d in dojos if d.responsible_sensei_id == cur_id]
        if responsible_dojos:
            sensei_managed_dojos = responsible_dojos
        else:
            sensei_managed_dojos = [d for d in dojos if d.id in sensei_allowed_dojo_ids] or dojos
        if sensei_managed_dojos:
            default_sensei_dojo_id = sensei_managed_dojos[0].id

        def can_view_health(target) -> bool:
            if target.id == cur_id:
                return True
            if target.role != "STUDENT":
                return False
            if target.supervisor_sensei_id == cur_id:
                return True
            return bool(target.dojo_id and (target.dojo_id == own_dojo_id or target.dojo_id in managed_ids))

    # Aba inicial e filtro de dojo de origem padrao
    clean_tab = (tab or view or "").strip().lower()
    if clean_tab in ("students", "alunos"):
        initial_tab = "alunos"
    elif clean_tab == "senseis":
        initial_tab = "senseis"
    elif clean_tab == "dojos":
        initial_tab = "dojos"
    else:
        initial_tab = "alunos" if current_role in ("SENSEI", "INSTRUCTOR") else "dojos"

    if dojo_id is not None and dojo_id.strip():
        selected_student_dojo_id = dojo_id.strip()
    elif current_role in ("SENSEI", "INSTRUCTOR") and default_sensei_dojo_id is not None:
        selected_student_dojo_id = str(default_sensei_dojo_id)
    else:
        selected_student_dojo_id = "all"

    clean_status = (status or "").strip().upper()
    if clean_status in ("ALL", "TODOS"):
        selected_student_status = "all"
    elif clean_status in ("INACTIVE", "INATIVO", "INATIVOS"):
        selected_student_status = "inactive"
    else:
        selected_student_status = "active"

    active_students_count = sum(1 for s in students if s.is_active)
    inactive_students_count = sum(1 for s in students if not s.is_active)
    active_senseis_count = sum(1 for s in senseis if s.is_active)
    inactive_senseis_count = sum(1 for s in senseis if not s.is_active)

    return templates.TemplateResponse(request=request, name="page2_management.html", context={
        "active_page": "management",
        "dojos": dojos,
        "all_dojos": all_dojos,
        "users": users,
        "senseis": senseis,
        "all_instructors": all_instructors,
        "students": students,
        "student_attendance_counts": student_attendance_counts,
        "user_training_summaries": user_training_summaries,
        "instructor_dojos_map": instructor_dojos_map,
        "instructor_linked_dojo_names_map": instructor_linked_dojo_names_map,
        "dojo_instructors_map": dojo_instructors_map,
        "dojo_linked_instructors_map": dojo_linked_instructors_map,
        "sensei_managed_dojos": sensei_managed_dojos,
        "sensei_allowed_dojo_ids": sensei_allowed_dojo_ids,
        "default_sensei_dojo_id": default_sensei_dojo_id,
        "initial_tab": initial_tab,
        "selected_student_dojo_id": selected_student_dojo_id,
        "selected_student_status": selected_student_status,
        "active_students_count": active_students_count,
        "inactive_students_count": inactive_students_count,
        "active_senseis_count": active_senseis_count,
        "inactive_senseis_count": inactive_senseis_count,
        "pending_guests_count": pending_guests_count,
        "pending_classifieds_count": pending_classifieds_count,
        "current_user": current_user,
        "can_view_health": can_view_health
    })

@router.post("/api/users/create")
async def create_user(
    request: Request,
    name: str = Form(...),
    email: str = Form(...),
    role: str = Form("STUDENT"),
    belt_rank: str = Form("Mukyu"),
    dojo_id: str = Form(None),
    supervisor_sensei_id: str = Form(None),
    cpf: str = Form(None),
    birth_date: str = Form(None),
    start_date: str = Form(None),
    last_exam_date: str = Form(None),
    blood_type: str = Form("Não Informado"),
    health_insurance: str = Form(None),
    medical_notes: str = Form(None),
    emergency_contact_name: str = Form(None),
    emergency_contact_phone: str = Form(None),
    blood_transfusion_approved: str = Form("true"),
    photo_url: str = Form(None),
    photo_file: UploadFile = File(None),
    photo_base64: str = Form(None),
    lgpd_consent: str = Form("true"),
    return_tab: str = Form(None),
    return_dojo_id: str = Form(None),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI", "INSTRUCTOR"]:
        raise HTTPException(status_code=403, detail="Acesso negado.")

    current_role = current_user.get("role")
    current_id = int(current_user.get("sub"))
    role = (role or "STUDENT").strip().upper()
    if role == "ALUNO":
        role = "STUDENT"
    if role not in {"ADMIN", "SENSEI", "INSTRUCTOR", "STUDENT"}:
        return JSONResponse({"error": "Perfil de acesso inválido."}, status_code=400)

    form_data = await request.form()
    raw_inst_dojos = [int(x) for x in form_data.getlist("instructor_dojo_ids") if str(x).strip().isdigit()]

    if current_role == "INSTRUCTOR" and role != "STUDENT":
        raise HTTPException(status_code=403, detail="Instrutores só podem cadastrar Alunos.")
    if current_role == "SENSEI" and role not in ("STUDENT", "INSTRUCTOR"):
        raise HTTPException(status_code=403, detail="Senseis só podem cadastrar Alunos ou Instrutores.")

    clean_email = (email or "").strip()
    if not clean_email:
        return JSONResponse({"error": "E-mail é obrigatório."}, status_code=400)

    existing_user = db.query(User).filter(func.lower(User.email) == clean_email.lower()).first()
    if existing_user:
        return JSONResponse({"error": "Este e-mail já está cadastrado para outro usuário."}, status_code=400)

    parsed_dojo_id = int(dojo_id) if dojo_id and str(dojo_id).isdigit() else None
    parsed_supervisor_id = int(supervisor_sensei_id) if supervisor_sensei_id and str(supervisor_sensei_id).isdigit() else None

    if current_role == "INSTRUCTOR":
        inst_dojos = get_instructor_dojo_ids(db, current_id)
        if parsed_dojo_id is None or parsed_dojo_id not in inst_dojos:
            raise HTTPException(status_code=403, detail="Instrutores só podem cadastrar alunos nos dojos vinculados.")
    elif current_role == "SENSEI":
        sensei_allowed = get_sensei_allowed_dojo_ids(current_user, db)
        if parsed_dojo_id is not None and parsed_dojo_id not in sensei_allowed:
            raise HTTPException(status_code=403, detail="Senseis só podem cadastrar alunos nos seus próprios dojos.")
        if role == "INSTRUCTOR":
            if any(d not in sensei_allowed for d in raw_inst_dojos):
                raise HTTPException(status_code=403, detail="Senseis só podem vincular instrutores aos seus próprios dojos.")
            if not raw_inst_dojos and parsed_dojo_id is not None:
                raw_inst_dojos = [parsed_dojo_id]
    elif current_role == "ADMIN" and role == "INSTRUCTOR":
        if not raw_inst_dojos and parsed_dojo_id is not None:
            raw_inst_dojos = [parsed_dojo_id]

    if role == "INSTRUCTOR" and raw_inst_dojos and (parsed_dojo_id is None or parsed_dojo_id not in raw_inst_dojos):
        parsed_dojo_id = raw_inst_dojos[0]

    if parsed_dojo_id and not parsed_supervisor_id:
        target_dojo = db.query(Dojo).filter(Dojo.id == parsed_dojo_id).first()
        if target_dojo and target_dojo.responsible_sensei_id:
            parsed_supervisor_id = target_dojo.responsible_sensei_id
    parsed_blood_transfusion = str(blood_transfusion_approved).lower() in ["true", "on", "1"]
    parsed_lgpd = str(lgpd_consent).lower() in ["true", "on", "1"]

    cpf_masked = "***.***.***-**"
    if cpf and len(cpf) >= 11:
        clean_cpf = "".join(filter(str.isdigit, cpf))
        if len(clean_cpf) == 11:
            cpf_masked = f"***.{clean_cpf[3:6]}.{clean_cpf[6:9]}-**"

    final_photo_url = sanitize_photo_url(photo_url)
    upload_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "uploads", "photos")
    os.makedirs(upload_dir, exist_ok=True)

    if photo_file and photo_file.filename:
        content = await photo_file.read()
        ext = validate_image_upload(photo_file.filename, content, MAX_IMAGE_SIZE)
        if ext:
            filename = f"avatar_{uuid.uuid4().hex[:8]}{ext}"
            filepath = os.path.join(upload_dir, filename)
            with open(filepath, "wb") as f:
                f.write(content)
            final_photo_url = f"/static/uploads/photos/{filename}"

    elif photo_base64:
        raw, ext = decode_and_validate_image(photo_base64, MAX_IMAGE_SIZE)
        if raw and ext:
            filename = f"avatar_{uuid.uuid4().hex[:8]}{ext}"
            filepath = os.path.join(upload_dir, filename)
            with open(filepath, "wb") as f:
                f.write(raw)
            final_photo_url = f"/static/uploads/photos/{filename}"

    if not final_photo_url or not final_photo_url.strip():
        final_photo_url = None

    new_user = User(
        name=name,
        email=clean_email,
        role=role,
        belt_rank=belt_rank,
        dojo_id=parsed_dojo_id,
        supervisor_sensei_id=parsed_supervisor_id,
        is_active=True,
        cpf_masked=cpf_masked,
        birth_date=birth_date,
        start_date=start_date,
        last_exam_date=last_exam_date,
        blood_type=blood_type or "Não Informado",
        health_insurance=health_insurance,
        medical_notes=medical_notes,
        emergency_contact_name=emergency_contact_name,
        emergency_contact_phone=emergency_contact_phone,
        blood_transfusion_approved=parsed_blood_transfusion,
        lgpd_consent=parsed_lgpd,
        photo_url=final_photo_url
    )
    try:
        db.add(new_user)
        db.flush()
        if role == "INSTRUCTOR":
            sync_instructor_dojo_links(db, new_user, raw_inst_dojos)
        db.commit()
    except IntegrityError:
        db.rollback()
        return JSONResponse({"error": "Este e-mail já está cadastrado para outro usuário."}, status_code=400)
    default_tab = "students" if role == "STUDENT" else "senseis"
    redirect_dojo = return_dojo_id if return_dojo_id is not None else (parsed_dojo_id if role == "STUDENT" else None)
    return RedirectResponse(
        url=_build_management_redirect_url(return_tab, redirect_dojo, default_tab=default_tab),
        status_code=303,
    )

@router.post("/api/dojos/create")
async def create_dojo(
    request: Request,
    name: str = Form(...),
    academy: str = Form(None),
    address: str = Form(...),
    city: str = Form("Rio de Janeiro"),
    responsible_sensei_id: str = Form(None),
    photo_url: str = Form(None),
    photo_file: UploadFile = File(None),
    photo_base64: str = Form(None),
    description: str = Form(None),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") != "ADMIN":
        raise HTTPException(status_code=403, detail="Apenas Administradores podem cadastrar dojos.")

    final_photo_url = sanitize_photo_url(photo_url)
    upload_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "uploads", "photos")
    os.makedirs(upload_dir, exist_ok=True)

    if photo_file and photo_file.filename:
        content = await photo_file.read()
        ext = validate_image_upload(photo_file.filename, content, MAX_IMAGE_SIZE)
        if ext:
            filename = f"dojo_{uuid.uuid4().hex[:8]}{ext}"
            filepath = os.path.join(upload_dir, filename)
            with open(filepath, "wb") as f:
                f.write(content)
            final_photo_url = f"/static/uploads/photos/{filename}"

    elif photo_base64:
        raw, ext = decode_and_validate_image(photo_base64, MAX_IMAGE_SIZE)
        if raw and ext:
            filename = f"dojo_{uuid.uuid4().hex[:8]}{ext}"
            filepath = os.path.join(upload_dir, filename)
            with open(filepath, "wb") as f:
                f.write(raw)
            final_photo_url = f"/static/uploads/photos/{filename}"

    parsed_sensei_id = int(responsible_sensei_id) if responsible_sensei_id and str(responsible_sensei_id).isdigit() else None

    new_dojo = Dojo(
        name=name,
        academy=academy,
        address=address,
        city=city,
        photo_url=final_photo_url or "https://images.unsplash.com/photo-1518611012118-696072aa579a?w=600",
        description=description,
        responsible_sensei_id=parsed_sensei_id
    )
    db.add(new_dojo)
    db.commit()
    return RedirectResponse(url="/management", status_code=303)

@router.post("/api/dojos/{dojo_id}/update")
async def update_dojo(
    dojo_id: int,
    request: Request,
    name: str = Form(...),
    academy: str = Form(None),
    address: str = Form(...),
    city: str = Form("Rio de Janeiro"),
    responsible_sensei_id: str = Form(None),
    description: str = Form(None),
    photo_url: str = Form(None),
    photo_file: UploadFile = File(None),
    photo_base64: str = Form(None),
    return_tab: str = Form(None),
    return_dojo_id: str = Form(None),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI", "INSTRUCTOR"]:
        raise HTTPException(status_code=403, detail="Acesso negado para editar dojo.")

    dojo = db.query(Dojo).filter(Dojo.id == dojo_id).first()
    if not dojo:
        return JSONResponse({"error": "Dojo não encontrado"}, status_code=404)

    current_role = current_user.get("role")
    current_id = int(current_user.get("sub"))
    if current_role == "SENSEI":
        if dojo.responsible_sensei_id != current_id:
            raise HTTPException(status_code=403, detail="Acesso negado. Você só pode editar o seu próprio Dojo.")
    elif current_role == "INSTRUCTOR":
        if not can_manage_dojo(db, current_user, dojo_id):
            raise HTTPException(status_code=403, detail="Acesso negado. Você só pode gerenciar dojos vinculados ao seu perfil.")

    dojo.name = name
    dojo.academy = academy
    dojo.address = address
    dojo.city = city
    if description is not None:
        dojo.description = description

    if current_role in ("ADMIN", "SENSEI"):
        if responsible_sensei_id is not None:
            raw_resp = str(responsible_sensei_id).strip()
            if raw_resp.isdigit():
                dojo.responsible_sensei_id = int(raw_resp)
            elif raw_resp in ["", "none", "null"]:
                dojo.responsible_sensei_id = None

        form_data = await request.form()
        if form_data.get("instructor_links_submitted") == "1" or "instructor_user_ids" in form_data:
            selected_inst_ids = {
                int(x) for x in form_data.getlist("instructor_user_ids") if str(x).strip().isdigit()
            }
            valid_instructors = (
                db.query(User)
                .filter(User.id.in_(selected_inst_ids), User.role == "INSTRUCTOR")
                .all()
                if selected_inst_ids
                else []
            )
            valid_inst_ids = {u.id for u in valid_instructors}

            existing_links = db.query(DojoInstructor).filter(DojoInstructor.dojo_id == dojo_id).all()
            existing_inst_ids = {lnk.user_id for lnk in existing_links}

            for lnk in existing_links:
                if lnk.user_id not in valid_inst_ids:
                    db.delete(lnk)
            db.flush()

            for uid in sorted(valid_inst_ids - existing_inst_ids):
                db.add(DojoInstructor(user_id=uid, dojo_id=dojo_id))

            for inst_user in valid_instructors:
                if inst_user.dojo_id is None:
                    inst_user.dojo_id = dojo_id

            for removed_uid in (existing_inst_ids - valid_inst_ids):
                removed_user = db.query(User).filter(User.id == removed_uid).first()
                if removed_user and removed_user.dojo_id == dojo_id:
                    remaining = get_instructor_dojo_ids(db, removed_uid)
                    removed_user.dojo_id = remaining[0] if remaining else None

    if dojo.responsible_sensei_id:
        db.query(User).filter(User.dojo_id == dojo.id, User.role == "STUDENT").update(
            {User.supervisor_sensei_id: dojo.responsible_sensei_id},
            synchronize_session=False
        )

    upload_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "uploads", "photos")
    os.makedirs(upload_dir, exist_ok=True)

    if photo_file and photo_file.filename:
        content = await photo_file.read()
        ext = validate_image_upload(photo_file.filename, content, MAX_IMAGE_SIZE)
        if ext:
            filename = f"dojo_{uuid.uuid4().hex[:8]}{ext}"
            filepath = os.path.join(upload_dir, filename)
            with open(filepath, "wb") as f:
                f.write(content)
            dojo.photo_url = f"/static/uploads/photos/{filename}"
    elif photo_base64:
        raw, ext = decode_and_validate_image(photo_base64, MAX_IMAGE_SIZE)
        if raw and ext:
            filename = f"dojo_{uuid.uuid4().hex[:8]}{ext}"
            filepath = os.path.join(upload_dir, filename)
            with open(filepath, "wb") as f:
                f.write(raw)
            dojo.photo_url = f"/static/uploads/photos/{filename}"
    elif photo_url and photo_url.strip():
        safe_url = sanitize_photo_url(photo_url)
        if safe_url:
            dojo.photo_url = safe_url

    db.commit()
    db.refresh(dojo)

    accept_header = request.headers.get("accept", "")
    if "application/json" in accept_header or request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JSONResponse({"status": "success", "message": "Dojo atualizado com sucesso!"})

    return RedirectResponse(url="/management", status_code=303)

@router.post("/api/dojos/{dojo_id}/delete")
def delete_dojo(dojo_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI"]:
        return JSONResponse({"error": "Acesso negado para excluir dojo."}, status_code=403)

    dojo = db.query(Dojo).filter(Dojo.id == dojo_id).first()
    if not dojo:
        return JSONResponse({"error": "Dojo não encontrado"}, status_code=404)

    if current_user.get("role") == "SENSEI":
        current_id = int(current_user.get("sub"))
        if dojo.responsible_sensei_id != current_id:
            return JSONResponse({"error": "Acesso negado. Você só pode excluir o seu próprio Dojo."}, status_code=403)

    fin_count = db.query(FinancialTransaction).filter(FinancialTransaction.dojo_id == dojo_id).count()
    if fin_count > 0:
        return JSONResponse(
            {
                "error": (
                    f"Não é possível excluir este dojo pois existem {fin_count} lançamento(s) financeiro(s) "
                    "vinculado(s) no histórico. Reatribua ou remova os lançamentos antes de excluir o dojo."
                )
            },
            status_code=400,
        )

    try:
        # 1. Desvincular membros e eventos do dojo antes da exclusão
        db.query(User).filter(User.dojo_id == dojo_id).update({User.dojo_id: None}, synchronize_session=False)
        db.query(Event).filter(Event.dojo_id == dojo_id).update({Event.dojo_id: None}, synchronize_session=False)
        db.query(DojoInstructor).filter(DojoInstructor.dojo_id == dojo_id).delete(synchronize_session=False)

        # 2. Remover solicitações de visitantes ligadas a este dojo (como destino ou origem)
        db.query(GuestApproval).filter(
            (GuestApproval.target_dojo_id == dojo_id) | (GuestApproval.origin_dojo_id == dojo_id)
        ).delete(synchronize_session=False)

        # 3. Limpar presenças, sessões (com ou sem schedule_id) e horários ligados ao dojo
        sched_ids = [row[0] for row in db.query(ClassSchedule.id).filter(ClassSchedule.dojo_id == dojo_id).all()]
        if sched_ids:
            sess_rows = db.query(ClassSession.id).filter(
                (ClassSession.dojo_id == dojo_id) | (ClassSession.schedule_id.in_(sched_ids))
            ).all()
        else:
            sess_rows = db.query(ClassSession.id).filter(ClassSession.dojo_id == dojo_id).all()
        sess_ids = [row[0] for row in sess_rows]

        if sess_ids:
            db.query(Attendance).filter(Attendance.session_id.in_(sess_ids)).delete(synchronize_session=False)
            db.query(ClassSessionExternalGuest).filter(ClassSessionExternalGuest.session_id.in_(sess_ids)).delete(synchronize_session=False)
            db.query(ClassSession).filter(ClassSession.id.in_(sess_ids)).delete(synchronize_session=False)

        if sched_ids:
            db.query(ClassSchedule).filter(ClassSchedule.id.in_(sched_ids)).delete(synchronize_session=False)

        # 4. Deletar o dojo com segurança
        db.query(Dojo).filter(Dojo.id == dojo_id).delete(synchronize_session=False)
        db.commit()
        return JSONResponse({"status": "success", "message": "Dojo excluído com sucesso!"})

    except IntegrityError:
        db.rollback()
        return JSONResponse(
            {"error": "Não foi possível excluir o dojo devido a vínculos ativos no banco de dados."},
            status_code=400,
        )



@router.post("/api/users/{user_id}/toggle-status")
def toggle_user_status(user_id: int, request: Request, is_active: str = Form(None), db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        return JSONResponse({"error": "Usuário não encontrado"}, status_code=404)

    if not can_manage_student(current_user, target_user, db):
        return JSONResponse({"error": "Acesso negado."}, status_code=403)

    if current_user and current_user.get("role") == "INSTRUCTOR":
        if target_user.role != "STUDENT" or str(target_user.id) == str(current_user.get("sub")):
            return JSONResponse({"error": "Instrutores só podem ativar ou inativar alunos dos seus dojos."}, status_code=403)

    if is_active is None:
        raw = request.query_params.get("is_active")
        parsed_active = raw.lower() == "true" if raw else not target_user.is_active
    else:
        parsed_active = str(is_active).lower() == "true"

    target_user.is_active = parsed_active
    db.commit()
    return JSONResponse({"status": "success", "is_active": target_user.is_active})

@router.post("/api/users/{user_id}/update")
async def update_user(
    user_id: int,
    request: Request,
    name: str = Form(...),
    email: str = Form(...),
    role: str = Form("STUDENT"),
    belt_rank: str = Form("Mukyu"),
    dojo_id: str = Form(None),
    supervisor_sensei_id: str = Form(None),
    cpf: str = Form(None),
    birth_date: str = Form(None),
    start_date: str = Form(None),
    last_exam_date: str = Form(None),
    total_attendances: str = Form("0"),
    ready_for_exam: str = Form("false"),
    is_active: str = Form("true"),
    blood_type: str = Form("Não Informado"),
    health_insurance: str = Form(None),
    medical_notes: str = Form(None),
    emergency_contact_name: str = Form(None),
    emergency_contact_phone: str = Form(None),
    blood_transfusion_approved: str = Form("true"),
    lgpd_consent: str = Form("true"),
    new_password: str = Form(None),
    photo_url: str = Form(None),
    photo_file: UploadFile = File(None),
    photo_base64: str = Form(None),
    return_tab: str = Form(None),
    return_dojo_id: str = Form(None),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        return JSONResponse({"error": "Usuário não encontrado"}, status_code=404)

    if not can_manage_student(current_user, target_user, db):
        return JSONResponse({"error": "Acesso negado. Você não possui autorização para editar este cadastro."}, status_code=403)

    ALLOWED_ROLES = {"ADMIN", "SENSEI", "INSTRUCTOR", "STUDENT"}
    current_role = current_user.get("role")
    current_id = int(current_user.get("sub"))

    role = (role or target_user.role or "STUDENT").strip().upper()
    if role == "ALUNO":
        role = "STUDENT"

    form_data = await request.form()
    raw_inst_dojos = [int(x) for x in form_data.getlist("instructor_dojo_ids") if str(x).strip().isdigit()]
    instructor_links_submitted = form_data.get("instructor_links_submitted") == "1"

    parsed_blood_transfusion = str(blood_transfusion_approved).lower() in ["true", "on", "1"]
    parsed_lgpd = str(lgpd_consent).lower() in ["true", "on", "1"]

    if current_role not in ("ADMIN", "SENSEI", "INSTRUCTOR") or (current_role == "INSTRUCTOR" and current_id == target_user.id):
        # Tentativa explícita de escalação de privilégio (ex.: STUDENT/INSTRUCTOR alterando próprio role) -> 403
        if role != target_user.role:
            raise HTTPException(status_code=403, detail="Acesso negado. Você não pode alterar o seu perfil de acesso.")
        # Perfil não pode alterar próprios campos administrativos/graduação/presenças
        role = target_user.role
        belt_rank = target_user.belt_rank
        parsed_dojo_id = target_user.dojo_id
        parsed_supervisor_id = target_user.supervisor_sensei_id
        parsed_attendances = target_user.total_attendances
        parsed_active = target_user.is_active
        final_ready_for_exam = target_user.ready_for_exam
    elif current_role == "INSTRUCTOR":
        if target_user.role != "STUDENT":
            return JSONResponse({"error": "Acesso negado. Instrutores só podem editar alunos vinculados."}, status_code=403)
        if role != "STUDENT":
            raise HTTPException(status_code=403, detail="Instrutores não podem promover alunos ou alterar perfis de acesso.")
        inst_dojos = get_instructor_dojo_ids(db, current_id)
        parsed_dojo_id = int(dojo_id) if dojo_id and str(dojo_id).isdigit() else target_user.dojo_id
        if parsed_dojo_id is None or parsed_dojo_id not in inst_dojos:
            return JSONResponse({"error": "Acesso negado. Você só pode vincular alunos aos seus próprios dojos."}, status_code=403)
        parsed_supervisor_id = int(supervisor_sensei_id) if supervisor_sensei_id and str(supervisor_sensei_id).isdigit() else target_user.supervisor_sensei_id
        if parsed_dojo_id and not parsed_supervisor_id:
            target_dojo = db.query(Dojo).filter(Dojo.id == parsed_dojo_id).first()
            if target_dojo and target_dojo.responsible_sensei_id:
                parsed_supervisor_id = target_dojo.responsible_sensei_id
        parsed_attendances = int(total_attendances) if total_attendances and str(total_attendances).isdigit() else target_user.total_attendances
        parsed_ready = str(ready_for_exam).lower() == "true"
        parsed_active = str(is_active).lower() == "true"
        role = "STUDENT"
        req_att = get_required_attendances(belt_rank or target_user.belt_rank)
        ev_count = get_user_training_summary(db, target_user)["events_count"]
        final_ready_for_exam = parsed_ready or (((parsed_attendances or 0) + ev_count) >= req_att)
    else:
        if current_role == "SENSEI" and target_user.role in ("ADMIN", "SENSEI") and target_user.id != current_id:
            return JSONResponse({"error": "Acesso negado. Senseis não podem editar outros Senseis ou Administradores."}, status_code=403)
        parsed_dojo_id = int(dojo_id) if dojo_id and str(dojo_id).isdigit() else target_user.dojo_id
        parsed_supervisor_id = int(supervisor_sensei_id) if supervisor_sensei_id and str(supervisor_sensei_id).isdigit() else target_user.supervisor_sensei_id
        # Sensei não pode mover usuário para um dojo fora do seu escopo
        sensei_allowed = get_sensei_allowed_dojo_ids(current_user, db) if current_role == "SENSEI" else set()
        if current_role == "SENSEI" and parsed_dojo_id != target_user.dojo_id and parsed_dojo_id is not None:
            if parsed_dojo_id not in sensei_allowed:
                return JSONResponse({"error": "Acesso negado. Você só pode vincular alunos aos seus próprios dojos."}, status_code=403)
        if parsed_dojo_id and not parsed_supervisor_id:
            target_dojo = db.query(Dojo).filter(Dojo.id == parsed_dojo_id).first()
            if target_dojo and target_dojo.responsible_sensei_id:
                parsed_supervisor_id = target_dojo.responsible_sensei_id
        parsed_attendances = int(total_attendances) if total_attendances and str(total_attendances).isdigit() else target_user.total_attendances
        parsed_ready = str(ready_for_exam).lower() == "true"
        parsed_active = str(is_active).lower() == "true"

        if current_role == "SENSEI":
            # Sensei não pode promover alguém para SENSEI/ADMIN nem alterar role de contas privilegiadas
            if role in ("SENSEI", "ADMIN") or target_user.role in ("SENSEI", "ADMIN") or role not in ALLOWED_ROLES:
                role = target_user.role
            if role == "INSTRUCTOR" and raw_inst_dojos:
                if any(d not in sensei_allowed for d in raw_inst_dojos):
                    return JSONResponse({"error": "Acesso negado. Você só pode vincular instrutores aos seus próprios dojos."}, status_code=403)
        elif role not in ALLOWED_ROLES:
            role = target_user.role

        req_att = get_required_attendances(belt_rank or target_user.belt_rank)
        ev_count = get_user_training_summary(db, target_user)["events_count"]
        final_ready_for_exam = parsed_ready or (((parsed_attendances or 0) + ev_count) >= req_att)

    clean_email = (email or "").strip()
    if not clean_email:
        return JSONResponse({"error": "E-mail é obrigatório."}, status_code=400)

    existing_email_user = db.query(User).filter(func.lower(User.email) == clean_email.lower(), User.id != user_id).first()
    if existing_email_user:
        return JSONResponse({"error": "Este e-mail já está sendo utilizado por outro usuário."}, status_code=400)

    # Redefinição de Senha por ADMIN ou Sensei Responsável (ou próprio usuário)
    if new_password and new_password.strip():
        if current_role == "INSTRUCTOR" and target_user.id != current_id:
            raise HTTPException(
                status_code=403,
                detail="Instrutores não têm permissão para redefinir a senha de outros usuários.",
            )
        clean_new_pwd = new_password.strip()
        if len(clean_new_pwd) < 8:
            return JSONResponse(
                {"error": "A nova senha deve ter no mínimo 8 caracteres."},
                status_code=400,
            )
        target_user.password_hash = hash_password(clean_new_pwd)

    target_user.name = name
    target_user.email = clean_email
    target_user.role = role
    target_user.belt_rank = belt_rank
    target_user.dojo_id = parsed_dojo_id
    target_user.supervisor_sensei_id = parsed_supervisor_id
    target_user.birth_date = birth_date
    target_user.start_date = start_date
    target_user.last_exam_date = last_exam_date
    target_user.total_attendances = parsed_attendances
    target_user.ready_for_exam = final_ready_for_exam
    target_user.is_active = parsed_active
    target_user.blood_type = blood_type or "Não Informado"
    target_user.health_insurance = health_insurance
    target_user.medical_notes = medical_notes
    target_user.emergency_contact_name = emergency_contact_name
    target_user.emergency_contact_phone = emergency_contact_phone
    target_user.blood_transfusion_approved = parsed_blood_transfusion
    target_user.lgpd_consent = parsed_lgpd

    if cpf and cpf.strip() and "*" not in cpf:
        clean_cpf = "".join(filter(str.isdigit, cpf))
        if len(clean_cpf) == 11:
            target_user.cpf_masked = f"***.{clean_cpf[3:6]}.{clean_cpf[6:9]}-**"

    upload_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "uploads", "photos")
    os.makedirs(upload_dir, exist_ok=True)

    if photo_file and photo_file.filename:
        content = await photo_file.read()
        ext = validate_image_upload(photo_file.filename, content, MAX_IMAGE_SIZE)
        if ext:
            filename = f"avatar_{uuid.uuid4().hex[:8]}{ext}"
            filepath = os.path.join(upload_dir, filename)
            with open(filepath, "wb") as f:
                f.write(content)
            target_user.photo_url = f"/static/uploads/photos/{filename}"
    elif photo_base64:
        raw, ext = decode_and_validate_image(photo_base64, MAX_IMAGE_SIZE)
        if raw and ext:
            filename = f"avatar_{uuid.uuid4().hex[:8]}{ext}"
            filepath = os.path.join(upload_dir, filename)
            with open(filepath, "wb") as f:
                f.write(raw)
            target_user.photo_url = f"/static/uploads/photos/{filename}"
    elif photo_url and photo_url.strip():
        safe_url = sanitize_photo_url(photo_url)
        if safe_url:
            target_user.photo_url = safe_url

    try:
        if current_role in ("ADMIN", "SENSEI"):
            if target_user.role == "INSTRUCTOR":
                if instructor_links_submitted or raw_inst_dojos:
                    sync_instructor_dojo_links(db, target_user, raw_inst_dojos)
                elif parsed_dojo_id is not None and not get_instructor_dojo_ids(db, target_user.id):
                    sync_instructor_dojo_links(db, target_user, [parsed_dojo_id])
            else:
                sync_instructor_dojo_links(db, target_user, [])
        db.commit()
    except IntegrityError:
        db.rollback()
        return JSONResponse({"error": "Este e-mail já está sendo utilizado por outro usuário."}, status_code=400)
    default_tab = "students" if target_user.role == "STUDENT" else "senseis"
    redirect_dojo = return_dojo_id if return_dojo_id is not None else (parsed_dojo_id if target_user.role == "STUDENT" else None)
    return RedirectResponse(
        url=_build_management_redirect_url(return_tab, redirect_dojo, default_tab=default_tab),
        status_code=303,
    )

@router.post("/api/users/{user_id}/delete")
def delete_user(
    user_id: int,
    request: Request,
    tab: str = None,
    return_tab: str = Form(None),
    dojo_id: str = None,
    db: Session = Depends(get_db),
):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        return JSONResponse({"error": "Sessão expirada ou não autenticado."}, status_code=401)
    if current_user.get("role") == "INSTRUCTOR":
        return JSONResponse({"error": "Instrutores não têm permissão para excluir usuários."}, status_code=403)

    logged_user_id = int(current_user.get("sub")) if current_user.get("sub") and str(current_user.get("sub")).isdigit() else None
    if logged_user_id == user_id:
        return JSONResponse({"error": "Você não pode excluir a sua própria conta conectada no momento."}, status_code=400)

    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        return JSONResponse({"error": "Usuário não encontrado"}, status_code=404)

    if not can_manage_student(current_user, target_user, db):
        return JSONResponse({"error": "Acesso negado para excluir este usuário."}, status_code=403)

    target_role = target_user.role
    fin_count = db.query(FinancialTransaction).filter(FinancialTransaction.user_id == user_id).count()
    if fin_count > 0:
        return JSONResponse(
            {
                "error": (
                    f"Não é possível excluir este usuário pois existem {fin_count} lançamento(s) financeiro(s) "
                    "vinculado(s) no histórico. Inative o usuário ou regularize os lançamentos antes de excluir."
                )
            },
            status_code=400,
        )

    try:
        # 1. Desvincular FKs anuláveis apontando para este usuário
        db.query(User).filter(User.supervisor_sensei_id == user_id).update({User.supervisor_sensei_id: None}, synchronize_session=False)
        db.query(Dojo).filter(Dojo.responsible_sensei_id == user_id).update({Dojo.responsible_sensei_id: None}, synchronize_session=False)
        db.query(ClassSchedule).filter(ClassSchedule.instructor_sensei_id == user_id).update({ClassSchedule.instructor_sensei_id: None}, synchronize_session=False)
        db.query(ClassSession).filter(ClassSession.instructor_sensei_id == user_id).update({ClassSession.instructor_sensei_id: None}, synchronize_session=False)
        db.query(Event).filter(Event.main_sensei_id == user_id).update({Event.main_sensei_id: None}, synchronize_session=False)
        db.query(Event).filter(Event.created_by_user_id == user_id).update({Event.created_by_user_id: None}, synchronize_session=False)
        db.query(EventTask).filter(EventTask.assigned_user_id == user_id).update({EventTask.assigned_user_id: None}, synchronize_session=False)

        # 2. Remover registros dependentes com FK obrigatória (NOT NULL)
        db.query(DojoInstructor).filter(DojoInstructor.user_id == user_id).delete(synchronize_session=False)
        db.query(Attendance).filter(Attendance.user_id == user_id).delete(synchronize_session=False)
        db.query(Classified).filter(Classified.author_id == user_id).delete(synchronize_session=False)
        db.query(EventPresence).filter(EventPresence.user_id == user_id).delete(synchronize_session=False)
        db.query(GuestApproval).filter(
            (GuestApproval.student_id == user_id) | (GuestApproval.sensei_id == user_id)
        ).delete(synchronize_session=False)

        # 3. Excluir o usuário em segurança
        db.query(User).filter(User.id == user_id).delete(synchronize_session=False)
        db.commit()
    except IntegrityError:
        db.rollback()
        return JSONResponse(
            {"error": "Não foi possível excluir o usuário devido a vínculos ativos no banco de dados."},
            status_code=400,
        )

    default_tab = "students" if target_role == "STUDENT" else "senseis"
    resolved_tab = return_tab or tab
    redirect_url = _build_management_redirect_url(resolved_tab, dojo_id, default_tab=default_tab)

    accept_header = request.headers.get("accept", "")
    if "application/json" in accept_header or request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JSONResponse({"status": "success", "message": "Usuário excluído com sucesso!", "redirect_url": redirect_url})

    return RedirectResponse(url=redirect_url, status_code=303)

NEXT_BELT_RANK_MAP = {
    "mukyu": "5º Kyu (Amarela)",
    "6º kyu": "5º Kyu (Amarela)",
    "5º kyu": "4º Kyu (Roxa)",
    "4º kyu": "3º Kyu (Verde)",
    "3º kyu": "2º Kyu (Azul)",
    "2º kyu": "1º Kyu (Marrom)",
    "1º kyu": "1º Dan (Shodan)",
    "1º dan": "2º Dan (Nidan)",
    "shodan": "2º Dan (Nidan)",
    "2º dan": "3º Dan (Sandan)",
    "nidan": "3º Dan (Sandan)",
    "3º dan": "4º Dan (Yondan)",
    "sandan": "4º Dan (Yondan)",
}

def get_next_belt_rank(current_rank: str) -> str:
    if not current_rank:
        return "5º Kyu (Amarela)"
    r_lower = current_rank.lower()
    for key, next_rank in NEXT_BELT_RANK_MAP.items():
        if key in r_lower:
            return next_rank
    return "Graduação Superior"

@router.post("/api/users/{user_id}/approve-exam")
async def approve_user_exam(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI"]:
        raise HTTPException(status_code=403, detail="Apenas Senseis e Administradores podem aprovar exames.")

    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")

    if current_user.get("role") != "ADMIN":
        # Sensei não aprova o próprio exame nem de alunos fora do seu escopo (dojo/supervisão)
        if str(current_user.get("sub")) == str(target_user.id):
            raise HTTPException(status_code=403, detail="Você não pode aprovar o seu próprio exame.")
        if not can_manage_student(current_user, target_user, db):
            raise HTTPException(status_code=403, detail="Acesso negado. O aluno não pertence aos seus dojos.")

    old_rank = target_user.belt_rank
    new_rank = get_next_belt_rank(old_rank)
    target_user.belt_rank = new_rank
    target_user.ready_for_exam = False
    target_user.total_attendances = 0
    import datetime
    target_user.last_exam_date = datetime.date.today().strftime('%Y-%m-%d')
    db.commit()

    return JSONResponse({
        "success": True,
        "message": f"Aluno {target_user.name} aprovado no exame com sucesso! Promovido de {old_rank} para {new_rank}.",
        "new_rank": new_rank
    })

@router.get("/api/users/{user_id}/attendances")
def get_user_attendances(user_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        raise HTTPException(status_code=401, detail="Não autenticado.")
    
    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")

    if not can_manage_student(current_user, target_user, db):
        raise HTTPException(status_code=403, detail="Acesso negado ao histórico de presenças deste usuário.")
    
    summary = get_user_training_summary(db, target_user)

    # Query attendances stored in DB (somente sessoes REALIZADO; exclui CANCELADO/PENDENTE)
    db_atts = (
        db.query(Attendance)
        .join(ClassSession, Attendance.session_id == ClassSession.id)
        .options(
            joinedload(Attendance.session).joinedload(ClassSession.dojo),
            joinedload(Attendance.session).joinedload(ClassSession.schedule),
            joinedload(Attendance.session).joinedload(ClassSession.instructor),
        )
        .filter(Attendance.user_id == user_id, ClassSession.status == "REALIZADO")
        .all()
    )

    records = []
    seen_dates = set()
    class_records_count = 0
    for a in db_atts:
        if a.session:
            s = a.session
            seen_dates.add(s.date)
            class_records_count += 1
            dojo_name = s.dojo.name if s.dojo else (target_user.dojo.name if target_user.dojo else "RioAiki Dojo")
            instructor_name = s.instructor.name if s.instructor else (target_user.supervisor_sensei.name if target_user.supervisor_sensei else "Sensei Responsável")
            schedule_title = s.schedule.title if s.schedule else "Treino Regular de Aikido"
            time_str = f"{s.schedule.start_time} - {s.schedule.end_time}" if (s.schedule and s.schedule.start_time) else "19:30 - 21:00"
            is_extraordinary = bool(s.schedule and s.schedule.is_extraordinary)
            if is_extraordinary:
                att_type = "Aula Extraordinária"
            elif a.is_guest:
                att_type = "Visitante Convidado"
            else:
                att_type = "Aula Regular"

            date_br = format_date_br(s.date) or s.date

            records.append({
                "id": a.id,
                "date": date_br,
                "date_raw": s.date,
                "dojo_name": dojo_name,
                "schedule_title": schedule_title,
                "time": time_str,
                "instructor_name": instructor_name,
                "is_guest": a.is_guest,
                "is_extraordinary": is_extraordinary,
                "is_event": False,
                "type": att_type,
                "status": "CONFIRMED"
            })

    # If total_attendances (legacy aulas) is greater than stored class records, fill historical class rows
    classes_target_count = summary["classes_total"]
    if class_records_count < classes_target_count:
        import datetime
        cur_date = datetime.date.today()
        user_dojo = target_user.dojo.name if target_user.dojo else "RioAiki Copacabana"
        user_sensei = target_user.supervisor_sensei.name if target_user.supervisor_sensei else "Carlos Wagner"

        while class_records_count < classes_target_count:
            cur_date -= datetime.timedelta(days=1)
            if cur_date.weekday() in [1, 3, 5]:
                date_iso = cur_date.strftime("%Y-%m-%d")
                if date_iso not in seen_dates:
                    seen_dates.add(date_iso)
                    date_br = cur_date.strftime("%d/%m/%Y")
                    class_records_count += 1
                    records.append({
                        "id": 900000 + len(records),
                        "date": date_br,
                        "date_raw": date_iso,
                        "dojo_name": user_dojo,
                        "schedule_title": "Treino Regular de Aikido",
                        "time": "19:30 - 21:00" if cur_date.weekday() != 5 else "10:00 - 11:30",
                        "instructor_name": user_sensei,
                        "is_guest": False,
                        "is_extraordinary": False,
                        "is_event": False,
                        "type": "Aula Regular",
                        "status": "CONFIRMED"
                    })

    # Add confirmed/attended events (deduplicated by event_id)
    ev_pres_rows = (
        db.query(EventPresence)
        .join(Event, EventPresence.event_id == Event.id)
        .options(
            joinedload(EventPresence.event).joinedload(Event.dojo),
            joinedload(EventPresence.event).joinedload(Event.main_sensei),
        )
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
        date_raw = ev_date_iso or (ev.date_time or "")[:10]
        records.append({
            "id": 800000 + ep.id,
            "date": format_date_br(date_raw) or date_raw,
            "date_raw": date_raw,
            "dojo_name": ev.dojo.name if ev.dojo else (ev.location or "Evento RioAiki"),
            "schedule_title": ev.title or "Evento RioAiki",
            "time": ev_time or "Evento",
            "instructor_name": ev.main_sensei.name if ev.main_sensei else "Comissão RioAiki",
            "is_guest": False,
            "is_extraordinary": False,
            "is_event": True,
            "type": "Evento",
            "status": (ep.status or "CONFIRMED").strip().upper(),
        })

    # Ensure final list is sorted by date_raw descending
    records.sort(key=lambda x: x["date_raw"] or "", reverse=True)

    target_count = summary["total_trainings"]

    return JSONResponse({
        "user_id": target_user.id,
        "user_name": target_user.name,
        "user_photo": target_user.photo_url or "https://images.unsplash.com/photo-1535713875002-d1d0cf377fde?w=200",
        "user_dojo": target_user.dojo.name if target_user.dojo else "RioAiki Dojo",
        "user_sensei": target_user.supervisor_sensei.name if target_user.supervisor_sensei else "Sensei Geral",
        "belt_rank": target_user.belt_rank,
        "total_attendances": target_count,
        "classes_count": summary["classes_total"],
        "events_count": summary["events_count"],
        "records_count": len(records),
        "attendances": records
    })

