from fastapi import APIRouter, Request, Depends, Form, UploadFile, File, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
import os
import uuid
from app.database import get_db
from app.models import Dojo, Event, User, EventPresence, EventTask, EventExternalParticipant, GuestApproval, Classified
from app.security.rbac import (
    can_manage_dojo,
    can_manage_event,
    can_moderate_events_and_classifieds,
    get_instructor_dojo_ids,
)
from app.services.notifications import publish_event_notification
from app.services.training_counts import sync_user_exam_readiness
from app.utils import format_date_br, validate_image_upload, decode_and_validate_image, sanitize_photo_url
from app.version import VERSION

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates"))
templates.env.filters["date_br"] = format_date_br
templates.env.globals["system_version"] = VERSION

MAX_IMAGE_SIZE = 5 * 1024 * 1024

@router.get("/events")
def events_page(request: Request, db: Session = Depends(get_db)):
    events = db.query(Event).all()
    senseis = db.query(User).filter(User.role.in_(["SENSEI", "ADMIN", "INSTRUCTOR"])).all()
    all_users = db.query(User).all()
    all_dojos = db.query(Dojo).all()
    current_user = getattr(request.state, "user", None)

    registered_event_ids: set[int] = set()
    if current_user and current_user.get("sub") and str(current_user.get("sub")).isdigit():
        uid = int(current_user.get("sub"))
        registered_event_ids = {
            p.event_id
            for p in db.query(EventPresence).filter(EventPresence.user_id == uid).all()
        }

    is_staff = can_moderate_events_and_classifieds(current_user)
    manageable_event_ids = {ev.id for ev in events if can_manage_event(db, current_user, ev)}
    if current_user and current_user.get("role") == "INSTRUCTOR":
        inst_dojo_ids = set(get_instructor_dojo_ids(db, int(current_user.get("sub"))))
        event_dojos = [d for d in all_dojos if d.id in inst_dojo_ids]
    else:
        event_dojos = all_dojos

    events_modal_data: dict[str, dict] = {}
    for ev in events:
        events_modal_data[str(ev.id)] = {
            "id": ev.id,
            "title": ev.title or "",
            "date_time": ev.date_time or "",
            "location": ev.location or "",
            "dojo_id": ev.dojo_id,
            "main_sensei_id": ev.main_sensei_id,
            "assistant_senseis": ev.assistant_senseis or "",
            "description": ev.description or "",
            "price": float(ev.price or 0.0),
            "photo_url": ev.photo_url or "",
            "can_manage": ev.id in manageable_event_ids,
            "tasks": [
                {
                    "id": t.id,
                    "description": t.description or "",
                    "due_date": t.due_date or "",
                    "assigned_user_id": t.assigned_user_id,
                    "is_completed": bool(t.is_completed),
                }
                for t in ev.tasks
            ] if is_staff else [],
            "presences": [
                {
                    "id": p.id,
                    "user_id": p.user_id,
                    "user_name": p.user.name if p.user else "Participante",
                    "user_belt": p.user.belt_rank if p.user else "",
                    "user_photo": (p.user.photo_url or "") if p.user else "",
                    "user_dojo": p.user.dojo.name if (p.user and p.user.dojo) else "",
                    "status": p.status or "CONFIRMED",
                }
                for p in ev.presences
            ] if is_staff else [],
            "external_participants": [
                {
                    "id": ep.id,
                    "name": ep.name or "",
                    "dojo": ep.dojo or "",
                    "association": ep.association or "",
                    "belt_rank": ep.belt_rank or "",
                    "is_present": bool(ep.is_present),
                }
                for ep in ev.external_participants
            ] if is_staff else [],
        }

    pending_guests_count = db.query(GuestApproval).filter(GuestApproval.status == "PENDING").count()
    pending_classifieds_count = db.query(Classified).filter(Classified.status == "PENDING_SENSEI").count()

    return templates.TemplateResponse(request=request, name="page5_events.html", context={
        "active_page": "events",
        "events": events,
        "events_modal_data": events_modal_data,
        "registered_event_ids": registered_event_ids,
        "manageable_event_ids": manageable_event_ids,
        "event_dojos": event_dojos,
        "senseis": senseis,
        "all_users": all_users,
        "pending_guests_count": pending_guests_count,
        "pending_classifieds_count": pending_classifieds_count,
        "current_user": current_user
    })

@router.post("/api/events/create")
async def create_event(
    request: Request,
    title: str = Form(...),
    date_time: str = Form(...),
    location: str = Form(...),
    dojo_id: str = Form(None),
    main_sensei_id: str = Form(None),
    assistant_senseis: str = Form(None),
    description: str = Form(...),
    price: str = Form("0.0"),
    photo_url: str = Form(None),
    photo_file: UploadFile = File(None),
    photo_base64: str = Form(None),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not can_moderate_events_and_classifieds(current_user):
        raise HTTPException(status_code=403, detail="Apenas Senseis, Instrutores e Administradores podem criar eventos.")

    current_user_id = int(current_user.get("sub"))
    current_role = current_user.get("role")
    parsed_dojo_id = int(dojo_id) if dojo_id and str(dojo_id).isdigit() else None
    if parsed_dojo_id is not None:
        if not db.query(Dojo.id).filter(Dojo.id == parsed_dojo_id).first():
            raise HTTPException(status_code=404, detail="Dojo não encontrado.")
        if current_role == "INSTRUCTOR" and not can_manage_dojo(db, current_user, parsed_dojo_id):
            raise HTTPException(status_code=403, detail="Instrutores só podem vincular eventos aos seus próprios dojos.")

    parsed_sensei_id = int(main_sensei_id) if main_sensei_id and str(main_sensei_id).isdigit() else None
    if current_role == "INSTRUCTOR" and parsed_sensei_id is None:
        parsed_sensei_id = current_user_id
    try:
        parsed_price = float(price) if price else 0.0
    except ValueError:
        parsed_price = 0.0

    final_photo_url = sanitize_photo_url(photo_url)
    upload_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "uploads", "events")
    os.makedirs(upload_dir, exist_ok=True)

    if photo_base64:
        raw, ext = decode_and_validate_image(photo_base64, MAX_IMAGE_SIZE)
        if raw and ext:
            unique_filename = f"event_{uuid.uuid4().hex[:8]}{ext}"
            file_path = os.path.join(upload_dir, unique_filename)
            with open(file_path, "wb") as f:
                f.write(raw)
            final_photo_url = f"/static/uploads/events/{unique_filename}"
    elif photo_file and photo_file.filename:
        content = await photo_file.read()
        ext = validate_image_upload(photo_file.filename, content, MAX_IMAGE_SIZE)
        if ext:
            unique_filename = f"event_{uuid.uuid4().hex[:8]}{ext}"
            file_path = os.path.join(upload_dir, unique_filename)
            with open(file_path, "wb") as f:
                f.write(content)
            final_photo_url = f"/static/uploads/events/{unique_filename}"

    # Process multiple assistant senseis selection
    form_data = await request.form()
    assistants_list = form_data.getlist("assistant_senseis")
    if assistants_list:
        final_assistant_senseis = ", ".join([a for a in assistants_list if a and a.strip()])
    else:
        final_assistant_senseis = assistant_senseis or ""

    new_event = Event(
        title=title,
        date_time=date_time,
        location=location,
        dojo_id=parsed_dojo_id,
        created_by_user_id=current_user_id,
        main_sensei_id=parsed_sensei_id,
        assistant_senseis=final_assistant_senseis,
        description=description,
        price=parsed_price,
        photo_url=final_photo_url or "https://images.unsplash.com/photo-1518611012118-696072aa579a?w=800",
        status="UPCOMING"
    )
    db.add(new_event)
    db.commit()
    db.refresh(new_event)
    publish_event_notification(db, new_event, created_by_user_id=current_user_id)

    # Process Tasks from Form
    form_data = await request.form()
    task_descriptions = form_data.getlist("task_descriptions")
    task_dates = form_data.getlist("task_dates")
    task_assigned_ids = form_data.getlist("task_assigned_ids")

    for i, desc in enumerate(task_descriptions):
        if desc and desc.strip():
            due = task_dates[i] if i < len(task_dates) else None
            assigned_raw = task_assigned_ids[i] if i < len(task_assigned_ids) else None
            parsed_assigned_id = int(assigned_raw) if assigned_raw and str(assigned_raw).isdigit() else None

            task = EventTask(
                event_id=new_event.id,
                assigned_user_id=parsed_assigned_id,
                description=desc.strip(),
                due_date=due.strip() if due else None
            )
            db.add(task)

    # Process External Participants from Form
    external_names = form_data.getlist("external_names")
    external_dojos = form_data.getlist("external_dojos")
    external_associations = form_data.getlist("external_associations")
    external_ranks = form_data.getlist("external_ranks")

    for i, ext_name in enumerate(external_names):
        if ext_name and ext_name.strip():
            ext_dojo = external_dojos[i] if i < len(external_dojos) else None
            ext_assoc = external_associations[i] if i < len(external_associations) else None
            ext_rank = external_ranks[i] if i < len(external_ranks) else None

            ext_p = EventExternalParticipant(
                event_id=new_event.id,
                name=ext_name.strip(),
                dojo=ext_dojo.strip() if ext_dojo else None,
                association=ext_assoc.strip() if ext_assoc else None,
                belt_rank=ext_rank.strip() if ext_rank else None
            )
            db.add(ext_p)

    db.commit()

    return RedirectResponse(url="/events", status_code=303)

@router.post("/api/events/{event_id}/register")
def register_event(event_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        raise HTTPException(status_code=401, detail="Não autenticado.")

    # Inscrição é sempre do usuário autenticado (qualquer user_id enviado pelo cliente é ignorado)
    user_id = int(current_user.get("sub"))

    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Evento não encontrado")

    existing = db.query(EventPresence).filter(
        EventPresence.event_id == event_id,
        EventPresence.user_id == user_id
    ).first()

    if not existing:
        presence = EventPresence(event_id=event_id, user_id=user_id, status="CONFIRMED")
        db.add(presence)
        db.flush()
        user_obj = db.query(User).filter(User.id == user_id).first()
        if user_obj:
            sync_user_exam_readiness(db, user_obj)
        db.commit()

    return RedirectResponse(url="/events", status_code=303)


@router.post("/api/events/{event_id}/cancel")
def cancel_event_registration(event_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        raise HTTPException(status_code=401, detail="Não autenticado.")

    user_id = int(current_user.get("sub"))
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Evento não encontrado")

    db.query(EventPresence).filter(
        EventPresence.event_id == event_id,
        EventPresence.user_id == user_id
    ).delete(synchronize_session=False)
    db.commit()

    return RedirectResponse(url="/events", status_code=303)


@router.get("/api/events/{event_id}/attendees")
def get_event_attendees(event_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        raise HTTPException(status_code=401, detail="Não autenticado.")
    if not can_moderate_events_and_classifieds(current_user):
        raise HTTPException(status_code=403, detail="Acesso negado. Apenas Senseis, Instrutores e Administradores podem visualizar a lista de inscritos.")

    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Evento não encontrado.")

    return JSONResponse({
        "event_id": event.id,
        "title": event.title,
        "presences": [
            {
                "id": p.id,
                "user_id": p.user_id,
                "user_name": p.user.name if p.user else "Participante",
                "user_belt": p.user.belt_rank if p.user else "",
                "user_photo": (p.user.photo_url or "") if p.user else "",
                "user_dojo": p.user.dojo.name if (p.user and p.user.dojo) else "",
                "status": p.status or "CONFIRMED",
            }
            for p in event.presences
        ],
        "external_participants": [
            {
                "id": ep.id,
                "name": ep.name or "",
                "dojo": ep.dojo or "",
                "association": ep.association or "",
                "belt_rank": ep.belt_rank or "",
                "is_present": bool(ep.is_present),
            }
            for ep in event.external_participants
        ],
    })


@router.post("/api/events/{event_id}/presences/{presence_id}/remove")
def remove_event_presence(event_id: int, presence_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        raise HTTPException(status_code=401, detail="Não autenticado.")

    user_role = current_user.get("role")
    user_id = int(current_user.get("sub"))
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Evento não encontrado.")

    if not can_manage_event(db, current_user, event):
        raise HTTPException(status_code=403, detail="Acesso negado para remover inscritos deste evento.")

    db.query(EventPresence).filter(
        EventPresence.id == presence_id,
        EventPresence.event_id == event_id
    ).delete(synchronize_session=False)
    db.commit()
    return RedirectResponse(url=f"/events#event-{event_id}", status_code=303)


@router.post("/api/events/{event_id}/external-participants/{ext_id}/remove")
def remove_event_external_participant(event_id: int, ext_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        raise HTTPException(status_code=401, detail="Não autenticado.")

    user_role = current_user.get("role")
    user_id = int(current_user.get("sub"))
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Evento não encontrado.")

    if not can_manage_event(db, current_user, event):
        raise HTTPException(status_code=403, detail="Acesso negado para remover participantes deste evento.")

    db.query(EventExternalParticipant).filter(
        EventExternalParticipant.id == ext_id,
        EventExternalParticipant.event_id == event_id
    ).delete(synchronize_session=False)
    db.commit()
    return RedirectResponse(url=f"/events#event-{event_id}", status_code=303)

@router.post("/api/events/{event_id}/delete")
def delete_event(event_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    user_role = current_user.get("role")
    user_id = int(current_user.get("sub"))

    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        return RedirectResponse(url="/events", status_code=303)

    if not can_manage_event(db, current_user, event):
        raise HTTPException(status_code=403, detail="Acesso negado para excluir este evento.")

    db.delete(event)
    db.commit()
    return RedirectResponse(url="/events", status_code=303)

@router.post("/api/events/{event_id}/update")
async def update_event(
    event_id: int,
    request: Request,
    title: str = Form(...),
    date_time: str = Form(...),
    location: str = Form(...),
    dojo_id: str = Form(None),
    main_sensei_id: str = Form(None),
    assistant_senseis: str = Form(None),
    description: str = Form(...),
    price: str = Form("0.0"),
    photo_url: str = Form(None),
    photo_file: UploadFile = File(None),
    photo_base64: str = Form(None),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    user_role = current_user.get("role")

    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Evento não encontrado")

    if not can_manage_event(db, current_user, event):
        raise HTTPException(status_code=403, detail="Acesso negado para editar este evento.")

    if dojo_id is not None:
        raw_dojo = str(dojo_id).strip()
        if raw_dojo.isdigit():
            new_dojo_id = int(raw_dojo)
            if not db.query(Dojo.id).filter(Dojo.id == new_dojo_id).first():
                raise HTTPException(status_code=404, detail="Dojo não encontrado.")
            if user_role == "INSTRUCTOR" and not can_manage_dojo(db, current_user, new_dojo_id):
                raise HTTPException(status_code=403, detail="Instrutores só podem vincular eventos aos seus próprios dojos.")
            event.dojo_id = new_dojo_id
        elif raw_dojo in ("", "none", "null"):
            event.dojo_id = None

    parsed_sensei_id = int(main_sensei_id) if main_sensei_id and str(main_sensei_id).isdigit() else event.main_sensei_id
    try:
        parsed_price = float(price) if price else event.price
    except ValueError:
        parsed_price = event.price

    form_data = await request.form()
    assistants_list = form_data.getlist("assistant_senseis")
    if assistants_list:
        final_assistant_senseis = ", ".join([a for a in assistants_list if a and a.strip()])
    else:
        final_assistant_senseis = assistant_senseis or ""

    event.title = title
    event.date_time = date_time
    event.location = location
    event.main_sensei_id = parsed_sensei_id
    event.assistant_senseis = final_assistant_senseis
    event.description = description
    event.price = parsed_price

    upload_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "uploads", "events")
    os.makedirs(upload_dir, exist_ok=True)

    if photo_base64:
        raw, ext = decode_and_validate_image(photo_base64, MAX_IMAGE_SIZE)
        if raw and ext:
            unique_filename = f"event_{uuid.uuid4().hex[:8]}{ext}"
            file_path = os.path.join(upload_dir, unique_filename)
            with open(file_path, "wb") as f:
                f.write(raw)
            event.photo_url = f"/static/uploads/events/{unique_filename}"
    elif photo_file and photo_file.filename:
        content = await photo_file.read()
        ext = validate_image_upload(photo_file.filename, content, MAX_IMAGE_SIZE)
        if ext:
            unique_filename = f"event_{uuid.uuid4().hex[:8]}{ext}"
            file_path = os.path.join(upload_dir, unique_filename)
            with open(file_path, "wb") as f:
                f.write(content)
            event.photo_url = f"/static/uploads/events/{unique_filename}"
    elif photo_url and photo_url.strip():
        safe_url = sanitize_photo_url(photo_url)
        if safe_url:
            event.photo_url = safe_url

    # Process Tasks on Update (preserva is_completed das tarefas existentes)
    task_ids_raw = form_data.getlist("task_ids")
    task_descriptions = form_data.getlist("task_descriptions")
    task_dates = form_data.getlist("task_dates")
    task_assigned_ids = form_data.getlist("task_assigned_ids")

    existing_tasks = db.query(EventTask).filter(EventTask.event_id == event.id).all()
    existing_tasks_by_id = {t.id: t for t in existing_tasks}
    tasks_by_desc: dict[str, list[EventTask]] = {}
    for t in existing_tasks:
        key = (t.description or "").strip().lower()
        tasks_by_desc.setdefault(key, []).append(t)

    kept_task_ids: set[int] = set()
    for i, desc in enumerate(task_descriptions):
        if not desc or not desc.strip():
            continue
        clean_desc = desc.strip()
        due = task_dates[i] if i < len(task_dates) else None
        clean_due = due.strip() if due and due.strip() else None
        assigned_raw = task_assigned_ids[i] if i < len(task_assigned_ids) else None
        parsed_assigned_id = int(assigned_raw) if assigned_raw and str(assigned_raw).isdigit() else None

        matched_task = None
        if i < len(task_ids_raw) and str(task_ids_raw[i]).strip().isdigit():
            tid = int(str(task_ids_raw[i]).strip())
            cand = existing_tasks_by_id.get(tid)
            if cand and cand.id not in kept_task_ids:
                matched_task = cand
        elif not task_ids_raw:
            for cand in tasks_by_desc.get(clean_desc.lower(), []):
                if cand.id not in kept_task_ids:
                    matched_task = cand
                    break

        if matched_task is not None:
            matched_task.description = clean_desc
            matched_task.due_date = clean_due
            matched_task.assigned_user_id = parsed_assigned_id
            kept_task_ids.add(matched_task.id)
        else:
            task = EventTask(
                event_id=event.id,
                assigned_user_id=parsed_assigned_id,
                description=clean_desc,
                due_date=clean_due,
                is_completed=False,
            )
            db.add(task)

    for existing_task in existing_tasks:
        if existing_task.id not in kept_task_ids:
            db.delete(existing_task)

    # Process Presences / Attendance confirmation
    has_presence_update = ("presences_submitted" in form_data) or ("present_user_ids" in form_data) or ("present_external_ids" in form_data)
    if ("presences_submitted" in form_data) or ("present_user_ids" in form_data):
        present_user_ids_raw = form_data.getlist("present_user_ids")
        present_ids = {int(x) for x in present_user_ids_raw if str(x).isdigit()}

        existing_presences = db.query(EventPresence).filter(EventPresence.event_id == event.id).all()
        for p in existing_presences:
            p.status = "ATTENDED" if p.user_id in present_ids else "PENDING"
        db.flush()
        for p in existing_presences:
            if p.status == "ATTENDED" and p.user:
                sync_user_exam_readiness(db, p.user)

    # Process External Participants on Update (preserva/atualiza is_present sem apagar participantes)
    external_ids_raw = form_data.getlist("external_ids")
    external_names = form_data.getlist("external_names")
    external_dojos = form_data.getlist("external_dojos")
    external_associations = form_data.getlist("external_associations")
    external_ranks = form_data.getlist("external_ranks")
    present_external_ids_raw = form_data.getlist("present_external_ids")
    present_external_ids = {int(x) for x in present_external_ids_raw if str(x).isdigit()}

    existing_externals = db.query(EventExternalParticipant).filter(EventExternalParticipant.event_id == event.id).all()
    existing_ext_by_id = {ep.id: ep for ep in existing_externals}
    ext_by_name_dojo: dict[tuple[str, str], list[EventExternalParticipant]] = {}
    ext_by_name: dict[str, list[EventExternalParticipant]] = {}
    for ep in existing_externals:
        n_key = (ep.name or "").strip().lower()
        d_key = (ep.dojo or "").strip().lower()
        ext_by_name_dojo.setdefault((n_key, d_key), []).append(ep)
        ext_by_name.setdefault(n_key, []).append(ep)

    kept_external_ids: set[int] = set()
    for i, ext_name in enumerate(external_names):
        if not ext_name or not ext_name.strip():
            continue
        clean_name = ext_name.strip()
        ext_dojo = external_dojos[i] if i < len(external_dojos) else None
        ext_assoc = external_associations[i] if i < len(external_associations) else None
        ext_rank = external_ranks[i] if i < len(external_ranks) else None
        clean_dojo = ext_dojo.strip() if ext_dojo and ext_dojo.strip() else None
        clean_assoc = ext_assoc.strip() if ext_assoc and ext_assoc.strip() else None
        clean_rank = ext_rank.strip() if ext_rank and ext_rank.strip() else None

        matched_ext = None
        if i < len(external_ids_raw) and str(external_ids_raw[i]).strip().isdigit():
            eid = int(str(external_ids_raw[i]).strip())
            cand = existing_ext_by_id.get(eid)
            if cand and cand.id not in kept_external_ids:
                matched_ext = cand
        elif not external_ids_raw:
            n_key = clean_name.lower()
            d_key = (clean_dojo or "").lower()
            for cand in ext_by_name_dojo.get((n_key, d_key), []):
                if cand.id not in kept_external_ids:
                    matched_ext = cand
                    break
            if matched_ext is None:
                for cand in ext_by_name.get(n_key, []):
                    if cand.id not in kept_external_ids:
                        matched_ext = cand
                        break

        if matched_ext is not None:
            matched_ext.name = clean_name
            matched_ext.dojo = clean_dojo
            matched_ext.association = clean_assoc
            matched_ext.belt_rank = clean_rank
            if has_presence_update:
                matched_ext.is_present = matched_ext.id in present_external_ids
            kept_external_ids.add(matched_ext.id)
        else:
            ext_p = EventExternalParticipant(
                event_id=event.id,
                name=clean_name,
                dojo=clean_dojo,
                association=clean_assoc,
                belt_rank=clean_rank,
                is_present=True,
            )
            db.add(ext_p)

    for existing_ext in existing_externals:
        if existing_ext.id not in kept_external_ids:
            db.delete(existing_ext)

    publish_event_notification(db, event, created_by_user_id=event.created_by_user_id)
    db.commit()
    return RedirectResponse(url="/events", status_code=303)

@router.post("/api/events/{event_id}/tasks/{task_id}/toggle")
def toggle_event_task(event_id: int, task_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        raise HTTPException(status_code=401, detail="Não autenticado.")
    if not can_moderate_events_and_classifieds(current_user):
        raise HTTPException(status_code=403, detail="Acesso negado. Alunos não podem alterar tarefas da organização.")

    task = db.query(EventTask).filter(EventTask.id == task_id, EventTask.event_id == event_id).first()
    if not task:
        return RedirectResponse(url=f"/events#event-{event_id}", status_code=303)

    # Apenas ADMIN, responsável/criador do evento (ou instrutor do dojo do evento) ou responsável pela tarefa
    event = db.query(Event).filter(Event.id == event_id).first()
    user_id = int(current_user.get("sub"))
    allowed = (
        can_manage_event(db, current_user, event) or
        task.assigned_user_id == user_id
    )
    if not allowed:
        raise HTTPException(status_code=403, detail="Acesso negado para alterar esta tarefa.")

    task.is_completed = not task.is_completed
    db.commit()
    return RedirectResponse(url=f"/events#event-{event_id}", status_code=303)

@router.post("/api/events/{event_id}/tasks/{task_id}/delete")
def delete_event_task(event_id: int, task_id: int, request: Request, db: Session = Depends(get_db)):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        raise HTTPException(status_code=401, detail="Não autenticado.")
    if not can_moderate_events_and_classifieds(current_user):
        raise HTTPException(status_code=403, detail="Acesso negado. Alunos não podem excluir tarefas da organização.")

    task = db.query(EventTask).filter(EventTask.id == task_id, EventTask.event_id == event_id).first()
    if not task:
        return RedirectResponse(url=f"/events#event-{event_id}", status_code=303)

    # Exclusão apenas por ADMIN, responsável/criador do evento ou instrutor do dojo do evento
    event = db.query(Event).filter(Event.id == event_id).first()
    allowed = can_manage_event(db, current_user, event)
    if not allowed:
        raise HTTPException(status_code=403, detail="Apenas o Sensei responsável pelo evento ou Administradores podem excluir tarefas.")

    db.delete(task)
    db.commit()
    return RedirectResponse(url=f"/events#event-{event_id}", status_code=303)
