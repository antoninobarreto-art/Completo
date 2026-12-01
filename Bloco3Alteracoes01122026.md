# Alterações do Bloco 3 — Agenda `/schedule` e Correções de CRUD

- **Data:** 01/12/2026
- **Escopo:** Agenda semanal dinâmica em `America/Sao_Paulo`, status por semana exibida, taxa de presença por dojo, RBAC em `/api/schedules/*`, tratamento de e-mail duplicado e chaves estrangeiras em usuários/dojos, e preservação de tarefas/presenças externas na edição de eventos.

---

## 1. Arquivos Alterados e Criados

| Arquivo | Tipo | Resumo das Alterações |
|---|---|---|
| `app/routes/schedule.py` | Modificado | Cálculo dinâmico da semana (segunda a domingo) no fuso `America/Sao_Paulo` (com fallback `-03:00` caso `tzdata` não esteja disponível), query param `week_start`, filtro de `ClassSession` por semana exibida (com `joinedload`), taxa de presença calculada pelos alunos ativos do dojo da turma, restrição de `create`/`update` e nova rota `POST /api/schedules/{schedule_id}/delete` isolando `SENSEI` aos próprios dojos e mantendo `ADMIN` com acesso total. |
| `app/templates/page3_schedule.html` | Modificado | Remoção de todas as datas hardcoded (`20 - Segunda`..`26 - Domingo`, `27/07/2026 até 02/08/2026`, `2026-07-23`, `new Date(2026, 6, 27)`), navegação real entre semanas (`?week_start=YYYY-MM-DD`) com atalho `Hoje`, exibição da taxa de presença nos cards realizados, controle de UI de edição por dojo permitido e botão de exclusão de horário no modal de edição. |
| `app/routes/management.py` | Modificado | Validação prévia case-insensitive de e-mail duplicado e captura de `IntegrityError` em `create_user()`/`update_user()` retornando HTTP `400`; bloqueio explicativo (`400`) em `delete_user()` e `delete_dojo()` quando houver histórico em `financial_transactions`; limpeza/desvinculação transacional de todas as FKs dependentes (`users`, `dojos`, `class_schedules`, `class_sessions`, `attendances`, `guest_approvals`, `classifieds`, `events`, `event_presences`, `event_tasks`) sob `PRAGMA foreign_keys=ON`. |
| `app/routes/events.py` | Modificado | Reconciliação in-place em `update_event()` para `EventTask` (preservando `id` e `is_completed` das tarefas mantidas/editadas) e `EventExternalParticipant` (preservando `id` e `is_present` ou atualizando via `present_external_ids` quando submetido pelo formulário), evitando deleção e recriação destrutiva. |
| `app/templates/page5_events.html` | Modificado | Inclusão de `is_present` no payload de `openEditEventModal()`, campos ocultos `task_ids`, `external_ids` e `presences_submitted`, e renderização condicional do checkbox de participante externo com `${ep.is_present ? 'checked' : ''}` em vez de `checked` fixo. |
| `tests/test_bloco3_schedule_crud.py` | Criado | Suíte automatizada de 6 testes em banco SQLite temporário isolado (sem alterar `rioaiki.db`) cobrindo agenda dinâmica, escopo semanal de status, taxa de presença por dojo, RBAC de horários, e-mail duplicado (HTTP 400), exclusão segura com `PRAGMA foreign_keys=ON` e preservação de `is_completed`/`is_present` em eventos. |

---

## 2. Detalhamento Técnico por Frente

### 2.1 Agenda Semanal Dinâmica e RBAC (`app/routes/schedule.py`, `app/templates/page3_schedule.html`)
- **Semana dinâmica (`America/Sao_Paulo`):**
  - `_get_sao_paulo_tz()` usa `ZoneInfo("America/Sao_Paulo")` (com fallback `timezone(timedelta(hours=-3))` se `tzdata` estiver ausente no ambiente).
  - `_resolve_week_bounds(week_start)` calcula segunda a domingo dinamicamente; `GET /schedule` aceita `?week_start=YYYY-MM-DD` (retornando à semana atual caso ausente ou inválido).
  - As 7 colunas são montadas dinamicamente (`{dia:02d} - {Segunda..Domingo}`) e o input do modal de chamada inicia com `today_iso` (ou a data da coluna clicada).
- **Status semanal e taxa por dojo:**
  - `week_sessions` filtra `ClassSession.date` estritamente dentro de `[week_start_iso, week_end_iso]`, evitando que sessões históricas de outras semanas marquem horários da semana exibida como `Realizado`.
  - `active_students_by_dojo` agrupa alunos com `role == "STUDENT"` e `is_active == True` por `dojo_id`, calculando `att_count / dojo_total` exclusivamente sobre o dojo daquela turma.
- **RBAC em `/api/schedules/*`:**
  - `_get_sensei_allowed_dojo_ids()` consolida `dojo_id` do JWT, `User.dojo_id` e `Dojo.responsible_sensei_id == user_id`.
  - `POST /api/schedules/create`, `POST /api/schedules/{schedule_id}/update` e `POST /api/schedules/{schedule_id}/delete` bloqueiam com HTTP `403` quando um `SENSEI` tenta atuar fora dos seus dojos (mantendo `ADMIN` com acesso irrestrito). Na exclusão de horário, sessões históricas têm `schedule_id` ajustado para `NULL` para preservar presenças.

### 2.2 CRUD de Usuários e Dojos sem Erro 500 (`app/routes/management.py`)
- **`create_user()` e `update_user()`:** normalizam e validam unicidade do e-mail via `func.lower(User.email)` antes da inserção/atualização e capturam `IntegrityError` no `db.commit()`, retornando HTTP `400` com mensagem clara em JSON.
- **`delete_user()`:**
  - Verifica se existem `FinancialTransaction` vinculadas (`user_id == user_id`); havendo histórico financeiro, retorna HTTP `400` explicativo orientando inativação ou regularização.
  - Caso contrário, dentro de transação segura: desvincula (`NULL`) referências em `User.supervisor_sensei_id`, `Dojo.responsible_sensei_id`, `ClassSchedule.instructor_sensei_id`, `ClassSession.instructor_sensei_id`, `Event.main_sensei_id` e `EventTask.assigned_user_id`; remove registros dependentes em `Attendance`, `Classified`, `EventPresence` e `GuestApproval`; e exclui o usuário com captura de `IntegrityError` (HTTP `400`).
- **`delete_dojo()`:**
  - Verifica se existem `FinancialTransaction` vinculadas (`dojo_id == dojo_id`); havendo histórico, bloqueia com HTTP `400`.
  - Desvincula `User.dojo_id = None`, remove `GuestApproval` (origem e destino), coleta todas as sessões ligadas ao dojo (`ClassSession.dojo_id == dojo_id` ou `ClassSession.schedule_id.in_(sched_ids)`), remove suas `Attendance` antes das `ClassSession`, remove `ClassSchedule` e por fim remove o `Dojo`, capturando `IntegrityError` (HTTP `400`).

### 2.3 Preservação de Progresso na Edição de Eventos (`app/routes/events.py`, `app/templates/page5_events.html`)
- **`EventTask`:** `update_event()` reconcilia tarefas por `task_ids` (com fallback por descrição quando `task_ids` não for enviado), atualizando descrição, data e responsável *in-place* para manter `id` e `is_completed` intactos; apenas tarefas removidas são excluídas e novas tarefas iniciam com `is_completed=False`.
- **`EventExternalParticipant`:** `update_event()` reconcilia participantes externos por `external_ids` (com fallback por nome/dojo), atualizando dados cadastrais *in-place*. Quando o formulário submete `presences_submitted=1` (ou `present_external_ids`), `is_present` reflete os checkboxes marcados; em chamadas sem campos de presença, o `is_present` existente é preservado. Novos participantes externos entram com `is_present=True`.
- **Frontend (`page5_events.html`):** o modal de edição agora recebe `ep.is_present`, renderiza `${ep.is_present ? 'checked' : ''}` nos checkboxes e envia `task_ids`, `external_ids` e `presences_submitted=1`.

---

## 3. Testes Executados e Aprovados

1. `python tests/test_bloco3_schedule_crud.py` — **6/6 aprovados**:
   - `test_schedule_dynamic_week_and_navigation`
   - `test_schedule_status_scoped_to_displayed_week_and_dojo_ratio`
   - `test_schedule_rbac_sensei_vs_admin`
   - `test_create_user_duplicate_email_returns_400`
   - `test_delete_user_and_dojo_fk_safety`
   - `test_update_event_preserves_tasks_and_external_participants`

2. `python tests/test_bloco2_financial_db.py` — **6/6 aprovados** (regressão).

3. `python tests/test_version.py` — **4/4 aprovados** (regressão).
