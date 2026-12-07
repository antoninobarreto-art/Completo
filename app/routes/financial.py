from fastapi import APIRouter, Request, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
import os
import datetime
from app.database import get_db
from app.models import FinancialTransaction, Dojo, User, GuestApproval, Classified
from app.security.rbac import get_sensei_allowed_dojo_ids
from app.utils import format_date_br
from app.version import VERSION

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates"))
templates.env.filters["date_br"] = format_date_br
templates.env.globals["system_version"] = VERSION

ALLOWED_TX_TYPES = {"RECEITA", "DESPESA"}
ALLOWED_TX_STATUSES = {"PAID", "PENDING", "OVERDUE"}


def _parse_optional_int(value: str | None, allow_all: bool = False) -> int | None:
    """Converte string opcional em inteiro ou None; levanta ValueError se inválida."""
    if value is None:
        return None
    cleaned = str(value).strip()
    if cleaned == "" or (allow_all and cleaned.upper() == "ALL"):
        return None
    if not cleaned.isdigit():
        raise ValueError(f"Valor numérico inválido: {value}")
    return int(cleaned)


def _get_financial_responsible_dojo_ids(db: Session, user_id: int) -> set[int]:
    """Retorna os IDs dos dojôs em que o Sensei é responsável legal."""
    return {
        d.id
        for d in db.query(Dojo.id).filter(Dojo.responsible_sensei_id == user_id).all()
    }


def can_sensei_access_transaction(tx: FinancialTransaction, allowed_dojo_ids: set, db: Session) -> bool:
    if not allowed_dojo_ids:
        return False
    if tx.dojo_id is not None:
        return tx.dojo_id in allowed_dojo_ids
    if tx.user_id is not None:
        student = db.query(User).filter(User.id == tx.user_id).first()
        return bool(student and student.dojo_id in allowed_dojo_ids)
    return False

@router.get("/financial")
@router.get("/financial/students")
@router.get("/financial/dojo")
@router.get("/financial/my-tuition")
def financial_page(
    request: Request,
    view: str = "students",
    status_filter: str = None,
    type_filter: str = None,
    dojo_filter: str = None,
    category_filter: str = None,
    payment_method_filter: str = None,
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    user_role = current_user.get("role")
    user_id = int(current_user.get("sub"))

    path = request.url.path

    # Visão de Aluno (STUDENT)
    if user_role == "STUDENT" or "/financial/my-tuition" in path or view == "my_tuition":
        active_view = "my_tuition"
        db_user = db.query(User).filter(User.id == user_id).first()
        my_txs = db.query(FinancialTransaction).filter(FinancialTransaction.user_id == user_id).order_by(FinancialTransaction.created_at.desc()).all()
        
        pending_txs = [t for t in my_txs if t.status in ["PENDING", "OVERDUE"]]
        paid_txs = [t for t in my_txs if t.status == "PAID"]
        
        has_overdue = any(t.status == "OVERDUE" for t in my_txs)
        has_pending = any(t.status == "PENDING" for t in my_txs)
        
        if has_overdue:
            my_status = "OVERDUE"
        elif has_pending:
            my_status = "PENDING"
        else:
            my_status = "PAID"
            
        pending_amount = sum(t.amount for t in pending_txs)
        total_paid = sum(t.amount for t in paid_txs)

        pending_guests_count = db.query(GuestApproval).filter(GuestApproval.status == "PENDING").count()
        pending_classifieds_count = db.query(Classified).filter(Classified.status == "PENDING_SENSEI").count()

        return templates.TemplateResponse(request=request, name="page6_financial.html", context={
            "active_page": "financial",
            "active_view": "my_tuition",
            "db_user": db_user,
            "my_txs": my_txs,
            "pending_txs": pending_txs,
            "paid_txs": paid_txs,
            "my_status": my_status,
            "pending_amount": pending_amount,
            "total_paid": total_paid,
            "dojos": db.query(Dojo).all(),
            "students": [db_user],
            "pending_guests_count": pending_guests_count,
            "pending_classifieds_count": pending_classifieds_count,
            "current_user": current_user
        })

    # Permissão restrita a ADMIN e SENSEI para visões gerais
    if user_role not in ["ADMIN", "SENSEI"]:
        return RedirectResponse(url="/", status_code=303)

    # Determinar a visão ativa para Admin / Sensei
    if "/financial/dojo" in path or view == "dojo":
        active_view = "dojo"
    else:
        active_view = "students"

    # Sensei visualiza APENAS os dojos em que é responsável legal
    if user_role == "SENSEI":
        allowed_dojo_ids = _get_financial_responsible_dojo_ids(db, user_id)
        if not allowed_dojo_ids:
            raise HTTPException(
                status_code=403,
                detail="Acesso restrito a administradores ou Senseis responsáveis por um dojo."
            )
        dojos = db.query(Dojo).filter(Dojo.id.in_(allowed_dojo_ids)).all()
        students_query = db.query(User).filter(User.role == "STUDENT", User.is_active == True, User.dojo_id.in_(allowed_dojo_ids))
        tx_query = db.query(FinancialTransaction).filter(FinancialTransaction.dojo_id.in_(allowed_dojo_ids))
    else:
        dojos = db.query(Dojo).all()
        students_query = db.query(User).filter(User.role == "STUDENT", User.is_active == True)
        tx_query = db.query(FinancialTransaction)

    parsed_dojo_filter = int(dojo_filter) if (dojo_filter and dojo_filter != "ALL" and str(dojo_filter).isdigit()) else None
    if parsed_dojo_filter is not None:
        students_query = students_query.filter(User.dojo_id == parsed_dojo_filter)

    students = students_query.all()
    all_txs = tx_query.all()

    # -------------------------------------------------------------
    # 1. DADOS DA VISÃO ALUNOS (Informações Financeiras dos Alunos)
    # -------------------------------------------------------------
    student_txs = [t for t in all_txs if t.user_id is not None or t.category == "Mensalidade"]
    
    if status_filter and status_filter != "ALL":
        if status_filter in ["PENDING", "OVERDUE"]:
            student_txs = [t for t in student_txs if t.status in ["PENDING", "OVERDUE"]]
        else:
            student_txs = [t for t in student_txs if t.status == status_filter]
    if parsed_dojo_filter is not None:
        student_txs = [t for t in student_txs if t.dojo_id == parsed_dojo_filter]
    if category_filter and category_filter != "ALL":
        student_txs = [t for t in student_txs if t.category == category_filter]
    if payment_method_filter and payment_method_filter != "ALL":
        student_txs = [t for t in student_txs if t.payment_method == payment_method_filter]

    # Construção do resumo financeiro por Aluno
    student_summaries = []
    total_mensalidades_pagas = 0.0
    total_mensalidades_pendentes = 0.0
    adimplentes_count = 0
    inadimplentes_count = 0

    for student in students:
        # Transações do aluno
        u_txs = [t for t in all_txs if t.user_id == student.id]
        pending_txs = [t for t in u_txs if t.status in ["PENDING", "OVERDUE"]]
        paid_txs = [t for t in u_txs if t.status == "PAID"]
        
        has_overdue = any(t.status == "OVERDUE" for t in u_txs)
        has_pending = any(t.status == "PENDING" for t in u_txs)

        if has_overdue or has_pending:
            fin_status = "OVERDUE" if has_overdue else "PENDING"
            inadimplentes_count += 1
        else:
            fin_status = "PAID"
            adimplentes_count += 1

        last_payment = max((t.payment_date for t in paid_txs if t.payment_date), default="Nenhum registro")
        total_paid_user = sum(t.amount for t in paid_txs)
        total_pending_user = sum(t.amount for t in pending_txs)

        total_mensalidades_pagas += total_paid_user
        total_mensalidades_pendentes += total_pending_user

        student_summaries.append({
            "user": student,
            "financial_status": fin_status,
            "pending_amount": total_pending_user,
            "total_paid": total_paid_user,
            "last_payment_date": last_payment,
            "transactions": u_txs
        })

    if status_filter and status_filter != "ALL":
        if status_filter in ["PENDING", "OVERDUE"]:
            student_summaries = [s for s in student_summaries if s["financial_status"] in ["PENDING", "OVERDUE"]]
        else:
            student_summaries = [s for s in student_summaries if s["financial_status"] == status_filter]

    # -------------------------------------------------------------
    # 2. DADOS DA VISÃO DOJO (Gestão Financeira & Custos do Dojo)
    # -------------------------------------------------------------
    dojo_txs = all_txs
    if status_filter and status_filter != "ALL":
        dojo_txs = [t for t in dojo_txs if t.status == status_filter]
    if type_filter and type_filter != "ALL":
        dojo_txs = [t for t in dojo_txs if t.type == type_filter]
    if parsed_dojo_filter is not None:
        dojo_txs = [t for t in dojo_txs if t.dojo_id == parsed_dojo_filter]
    if category_filter and category_filter != "ALL":
        dojo_txs = [t for t in dojo_txs if t.category == category_filter]
    if payment_method_filter and payment_method_filter != "ALL":
        dojo_txs = [t for t in dojo_txs if t.payment_method == payment_method_filter]

    receita_bruta_dojo = sum(t.amount for t in all_txs if t.type == "RECEITA" and t.status == "PAID")
    despesas_operacionais_dojo = sum(t.amount for t in all_txs if t.type == "DESPESA" and t.status == "PAID")
    lucro_liquido_dojo = receita_bruta_dojo - despesas_operacionais_dojo
    despesas_pendentes_dojo = sum(t.amount for t in all_txs if t.type == "DESPESA" and t.status in ["PENDING", "OVERDUE"])

    # Demostrativo por Dojo
    dojo_financial_breakdown = []
    for d in dojos:
        d_txs = [t for t in all_txs if t.dojo_id == d.id and t.status == "PAID"]
        d_rec = sum(t.amount for t in d_txs if t.type == "RECEITA")
        d_desp = sum(t.amount for t in d_txs if t.type == "DESPESA")
        dojo_financial_breakdown.append({
            "dojo": d,
            "receitas": d_rec,
            "despesas": d_desp,
            "saldo": d_rec - d_desp
        })

    pending_guests_count = db.query(GuestApproval).filter(GuestApproval.status == "PENDING").count()
    pending_classifieds_count = db.query(Classified).filter(Classified.status == "PENDING_SENSEI").count()

    return templates.TemplateResponse(request=request, name="page6_financial.html", context={
        "active_page": "financial",
        "active_view": active_view,
        
        # Dados da visão Alunos
        "student_summaries": student_summaries,
        "student_txs": student_txs,
        "total_mensalidades_pagas": total_mensalidades_pagas,
        "total_mensalidades_pendentes": total_mensalidades_pendentes,
        "adimplentes_count": adimplentes_count,
        "inadimplentes_count": inadimplentes_count,
        "total_alunos_count": len(students),
        
        # Dados da visão Dojo
        "dojo_txs": dojo_txs,
        "receita_bruta_dojo": receita_bruta_dojo,
        "despesas_operacionais_dojo": despesas_operacionais_dojo,
        "lucro_liquido_dojo": lucro_liquido_dojo,
        "despesas_pendentes_dojo": despesas_pendentes_dojo,
        "dojo_financial_breakdown": dojo_financial_breakdown,
        
        "dojos": dojos,
        "students": students,
        "status_filter": status_filter or "ALL",
        "type_filter": type_filter or "ALL",
        "dojo_filter": dojo_filter or "ALL",
        "category_filter": category_filter or "ALL",
        "payment_method_filter": payment_method_filter or "ALL",
        "pending_guests_count": pending_guests_count,
        "pending_classifieds_count": pending_classifieds_count,
        "current_user": current_user
    })


@router.post("/api/financial/create")
async def create_transaction(
    request: Request,
    description: str = Form(...),
    amount: float = Form(...),
    type: str = Form("RECEITA"),
    category: str = Form("Mensalidade"),
    dojo_id: str = Form(None),
    user_id: str = Form(None),
    due_date: str = Form(...),
    status: str = Form("PENDING"),
    payment_method: str = Form(None),
    notes: str = Form(None),
    redirect_view: str = Form("students"),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI"]:
        return JSONResponse({"detail": "Permissão negada."}, status_code=403)

    tx_type = (type or "").strip().upper()
    if tx_type not in ALLOWED_TX_TYPES:
        return JSONResponse({"detail": "Tipo inválido. Use RECEITA ou DESPESA."}, status_code=400)

    tx_status = (status or "").strip().upper()
    if tx_status not in ALLOWED_TX_STATUSES:
        return JSONResponse({"detail": "Status inválido. Use PAID, PENDING ou OVERDUE."}, status_code=400)

    if amount < 0:
        return JSONResponse({"detail": "O valor não pode ser negativo."}, status_code=400)

    payment_date = datetime.date.today().strftime("%Y-%m-%d") if tx_status == "PAID" else None

    try:
        d_id = _parse_optional_int(dojo_id)
        u_id = _parse_optional_int(user_id)
    except ValueError:
        return JSONResponse({"detail": "Identificador de dojo ou aluno inválido."}, status_code=400)

    target_student = None
    if u_id is not None:
        target_student = db.query(User).filter(User.id == u_id).first()
        if not target_student:
            return JSONResponse({"detail": "Aluno não encontrado."}, status_code=404)
        if d_id is None and target_student.dojo_id is not None:
            d_id = target_student.dojo_id

    if current_user.get("role") == "SENSEI":
        allowed_dojo_ids = _get_financial_responsible_dojo_ids(db, int(current_user.get("sub")))
        if not allowed_dojo_ids:
            return JSONResponse({"detail": "Permissão negada. Nenhum dojo associado ao seu perfil."}, status_code=403)
        if target_student is not None and target_student.dojo_id not in allowed_dojo_ids:
            return JSONResponse({"detail": "Permissão negada. O aluno não pertence aos seus dojos."}, status_code=403)
        if d_id is None or d_id not in allowed_dojo_ids:
            return JSONResponse({"detail": "Permissão negada. Você só pode lançar movimentações nos seus próprios dojos."}, status_code=403)

    if d_id is not None and not db.query(Dojo.id).filter(Dojo.id == d_id).first():
        return JSONResponse({"detail": "Dojo não encontrado."}, status_code=400)

    transaction = FinancialTransaction(
        description=description,
        amount=amount,
        type=tx_type,
        category=category,
        dojo_id=d_id,
        user_id=u_id,
        due_date=due_date,
        payment_date=payment_date,
        status=tx_status,
        payment_method=payment_method if payment_method != "" else None,
        notes=notes if notes != "" else None
    )

    db.add(transaction)
    db.commit()
    return RedirectResponse(url=f"/financial?view={redirect_view}", status_code=303)


@router.post("/api/financial/{id}/toggle-status")
async def toggle_financial_status(
    id: int,
    request: Request,
    redirect_view: str = "students",
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI"]:
        return JSONResponse({"detail": "Permissão negada."}, status_code=403)

    tx = db.query(FinancialTransaction).filter(FinancialTransaction.id == id).first()
    if not tx:
        return JSONResponse({"detail": "Lançamento não encontrado."}, status_code=404)

    if current_user.get("role") == "SENSEI":
        allowed_dojo_ids = _get_financial_responsible_dojo_ids(db, int(current_user.get("sub")))
        if not can_sensei_access_transaction(tx, allowed_dojo_ids, db):
            return JSONResponse({"detail": "Permissão negada. Lançamento fora dos seus dojos."}, status_code=403)

    if tx.status == "PAID":
        tx.status = "PENDING"
        tx.payment_date = None
    else:
        tx.status = "PAID"
        tx.payment_date = datetime.date.today().strftime("%Y-%m-%d")

    db.commit()
    return RedirectResponse(url=f"/financial?view={redirect_view}", status_code=303)


@router.post("/api/financial/{id}/delete")
async def delete_transaction(
    id: int,
    request: Request,
    redirect_view: str = Form(None),
    view: str = None,
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI"]:
        return JSONResponse({"detail": "Permissão negada."}, status_code=403)

    tx = db.query(FinancialTransaction).filter(FinancialTransaction.id == id).first()
    if not tx:
        return JSONResponse({"detail": "Lançamento não encontrado."}, status_code=404)

    if current_user.get("role") == "SENSEI":
        allowed_dojo_ids = _get_financial_responsible_dojo_ids(db, int(current_user.get("sub")))
        if not can_sensei_access_transaction(tx, allowed_dojo_ids, db):
            return JSONResponse({"detail": "Permissão negada. Lançamento fora dos seus dojos."}, status_code=403)

    db.delete(tx)
    db.commit()
    target_view = (redirect_view or view or "students").strip() or "students"
    return RedirectResponse(url=f"/financial?view={target_view}", status_code=303)


@router.post("/api/financial/generate-monthly-fees")
async def generate_monthly_fees(
    request: Request,
    month_year: str = Form(None),
    amount: float = Form(250.0),
    dojo_id: str = Form(None),
    due_day: str = Form("10"),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI"]:
        return JSONResponse({"detail": "Permissão negada."}, status_code=403)

    if amount < 0:
        return JSONResponse({"detail": "O valor não pode ser negativo."}, status_code=400)

    today = datetime.date.today()
    target_date_str = month_year or today.strftime("%m/%Y")
    
    # Formatação da data de vencimento: YYYY-MM-DD
    try:
        m, y = target_date_str.split("/")
        day_padded = str(due_day).zfill(2)
        due_date_str = f"{y}-{m}-{day_padded}"
    except Exception:
        due_date_str = today.strftime("%Y-%m-10")

    query_students = db.query(User).filter(User.role == "STUDENT", User.is_active == True)
    try:
        parsed_dojo_id = _parse_optional_int(dojo_id, allow_all=True)
    except ValueError:
        return JSONResponse({"detail": "Identificador de dojo inválido."}, status_code=400)

    if current_user.get("role") == "SENSEI":
        allowed_dojo_ids = _get_financial_responsible_dojo_ids(db, int(current_user.get("sub")))
        if not allowed_dojo_ids:
            return JSONResponse({"detail": "Permissão negada. Nenhum dojo associado ao seu perfil."}, status_code=403)
        if parsed_dojo_id is not None:
            if parsed_dojo_id not in allowed_dojo_ids:
                return JSONResponse({"detail": "Permissão negada. Você só pode gerar mensalidades para os seus dojos."}, status_code=403)
            query_students = query_students.filter(User.dojo_id == parsed_dojo_id)
        else:
            query_students = query_students.filter(User.dojo_id.in_(allowed_dojo_ids))
    elif parsed_dojo_id is not None:
        query_students = query_students.filter(User.dojo_id == parsed_dojo_id)

    students = query_students.all()

    created_count = 0
    for student in students:
        desc = f"Mensalidade {target_date_str} - {student.name}"
        
        existing = db.query(FinancialTransaction).filter(
            FinancialTransaction.user_id == student.id,
            FinancialTransaction.description == desc
        ).first()

        if not existing:
            tx = FinancialTransaction(
                description=desc,
                amount=amount,
                type="RECEITA",
                category="Mensalidade",
                dojo_id=student.dojo_id,
                user_id=student.id,
                due_date=due_date_str,
                status="PENDING",
                notes=f"Mensalidade gerada em lote para o ciclo {target_date_str}."
            )
            db.add(tx)
            created_count += 1

    db.commit()
    return RedirectResponse(url="/financial?view=students", status_code=303)


@router.post("/api/financial/{id}/update")
async def update_transaction(
    id: int,
    request: Request,
    description: str = Form(...),
    amount: float = Form(...),
    type: str = Form("RECEITA"),
    category: str = Form("Mensalidade"),
    dojo_id: str = Form(None),
    user_id: str = Form(None),
    due_date: str = Form(...),
    status: str = Form("PENDING"),
    payment_method: str = Form(None),
    notes: str = Form(None),
    redirect_view: str = Form("students"),
    db: Session = Depends(get_db)
):
    current_user = getattr(request.state, "user", None)
    if not current_user or current_user.get("role") not in ["ADMIN", "SENSEI"]:
        return JSONResponse({"detail": "Permissão negada."}, status_code=403)

    tx = db.query(FinancialTransaction).filter(FinancialTransaction.id == id).first()
    if not tx:
        return JSONResponse({"detail": "Lançamento não encontrado."}, status_code=404)

    tx_type = (type or "").strip().upper()
    if tx_type not in ALLOWED_TX_TYPES:
        return JSONResponse({"detail": "Tipo inválido. Use RECEITA ou DESPESA."}, status_code=400)

    tx_status = (status or "").strip().upper()
    if tx_status not in ALLOWED_TX_STATUSES:
        return JSONResponse({"detail": "Status inválido. Use PAID, PENDING ou OVERDUE."}, status_code=400)

    if amount < 0:
        return JSONResponse({"detail": "O valor não pode ser negativo."}, status_code=400)

    try:
        new_dojo_id = _parse_optional_int(dojo_id)
        new_user_id = _parse_optional_int(user_id)
    except ValueError:
        return JSONResponse({"detail": "Identificador de dojo ou aluno inválido."}, status_code=400)

    target_stu = None
    if new_user_id is not None:
        target_stu = db.query(User).filter(User.id == new_user_id).first()
        if not target_stu:
            return JSONResponse({"detail": "Aluno não encontrado."}, status_code=404)
        if new_dojo_id is None and target_stu.dojo_id is not None:
            new_dojo_id = target_stu.dojo_id

    if current_user.get("role") == "SENSEI":
        allowed_dojo_ids = _get_financial_responsible_dojo_ids(db, int(current_user.get("sub")))
        if not can_sensei_access_transaction(tx, allowed_dojo_ids, db):
            return JSONResponse({"detail": "Permissão negada. Lançamento fora dos seus dojos."}, status_code=403)
        if target_stu is not None and target_stu.dojo_id not in allowed_dojo_ids:
            return JSONResponse({"detail": "Permissão negada. O aluno não pertence aos seus dojos."}, status_code=403)
        if new_dojo_id is None or new_dojo_id not in allowed_dojo_ids:
            return JSONResponse({"detail": "Permissão negada. Dojo de destino fora dos seus dojos."}, status_code=403)

    if new_dojo_id is not None and not db.query(Dojo.id).filter(Dojo.id == new_dojo_id).first():
        return JSONResponse({"detail": "Dojo não encontrado."}, status_code=400)

    tx.description = description
    tx.amount = amount
    tx.type = tx_type
    tx.category = category
    tx.dojo_id = new_dojo_id
    tx.user_id = new_user_id
    tx.due_date = due_date
    tx.status = tx_status
    if tx_status == "PAID" and not tx.payment_date:
        tx.payment_date = datetime.date.today().strftime("%Y-%m-%d")
    elif tx_status != "PAID":
        tx.payment_date = None
    tx.payment_method = payment_method if payment_method != "" else None
    tx.notes = notes if notes != "" else None

    db.commit()
    return RedirectResponse(url=f"/financial?view={redirect_view}", status_code=303)

