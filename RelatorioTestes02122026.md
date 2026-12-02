# Relatório de Testes Automatizados e Correções — DOJOCHO

- **Data:** 02/12/2026
- **Comando Executado:** `python -m pytest -v` (`pytest 9.2.0`, `Python 3.14.6`, `configfile: pytest.ini`)
- **Resultado Final:** **114/114 aprovados** (0 falhas, 70,97s)
- **Isolamento de Banco:** Toda a bateria rodou sobre bancos SQLite temporários isolados (`tmp_path`) com `PRAGMA foreign_keys=ON`. A fixture `_guard_prod_db_untouched` confirmou que `rioaiki.db` não sofreu alterações.

---

## 1. Cobertura da Suíte (`tests/`)

| Arquivo de Teste | Casos | Status | Escopo Validado |
|---|---:|---|---|
| `tests/test_auditoria_completa.py` | 92 | 92/92 PASSED | Segurança & RBAC (escalação de privilégio, endpoints públicos/importação/seed, IDOR de presenças), isolamento entre dojos (`SENSEI` A × Dojo B e LGPD de saúde), financeiro & integridade sem HTTP 500, agenda semanal dinâmica (`America/Sao_Paulo`), CRUD de usuários/dojos/eventos com FKs, e configuração de produção/Git. |
| `tests/test_bloco2_financial_db.py` | 6 | 6/6 PASSED | Payload JWT com `dojo_id`, isolamento financeiro de Senseis, validação estrita `RECEITA`/`DESPESA`, `validate_db_schema_version()`, pragmas SQLite (`WAL`/`foreign_keys`) e auto-seed seguro. |
| `tests/test_bloco3_schedule_crud.py` | 6 | 6/6 PASSED | Navegação semanal dinâmica, status `Realizado`/`Pendente` por semana, taxa de presença por dojo, RBAC de horários, e-mail duplicado (`400`), exclusão segura com FKs e preservação de `EventTask`/`EventExternalParticipant`. |
| `tests/test_bloco4_security_deploy.py` | 6 | 6/6 PASSED | Flag `Secure` no cookie de login/logout (`production` vs `development`/unset), `scripts/dojocho.service`, `.gitignore`/`cookies.txt` e hardening de `originais/Roteiro_de_Deploy_Corrigido.md`. |
| `tests/test_version.py` | 4 | 4/4 PASSED | Estrutura de `get_version_info()`, `validate_db_schema_version()`, endpoint `/api/version` e dry-run de `scripts/bump_version.py`. |

---

## 2. Correções Aplicadas Após a 1ª Rodada

Durante a validação da suíte `tests/test_auditoria_completa.py`, foram identificadas e corrigidas as seguintes falhas de isolamento e ambiente:

1. **Bloqueio explícito de escalação de privilégio (`app/routes/management.py` — `update_user`):**
   - Quando um usuário sem perfil `ADMIN`/`SENSEI` envia `role` diferente do atual (ex.: `STUDENT` tentando alterar para `ADMIN` ou `SENSEI`), a rota agora retorna HTTP `403` imediatamente em vez de apenas ignorar o campo com `303`.
2. **Isolamento estrito entre Dojos para `SENSEI` (`app/routes/management.py` e `app/routes/schedule.py`):**
   - `create_user()`: impede `SENSEI` de cadastrar usuário em `dojo_id` fora de `get_sensei_allowed_dojo_ids()` (HTTP `403`).
   - `update_user()`: impede `SENSEI` de mover aluno para `dojo_id` fora dos seus dojos (HTTP `403`).
   - `approve_user_exam()`: impede `SENSEI` de aprovar o próprio exame ou de alunos fora de `can_manage_student()` (HTTP `403`).
   - `create_session_attendance()` (`app/routes/schedule.py`): impede `SENSEI` de registrar chamada/sessão em `ClassSchedule` de outro dojo (HTTP `403`).
3. **Proteção de dados sensíveis de saúde por Dojo no HTML (`app/routes/management.py` e `app/templates/page2_management.html`):**
   - Adicionado o helper `can_view_health(target)` em `management_page()` e aplicado nos 15 pontos de renderização de `blood_type`, `health_insurance`, `medical_notes`, `emergency_contact_name` e `emergency_contact_phone` em `page2_management.html`, evitando exposição de dados médicos de outros dojos/senseis para um `SENSEI`.
4. **Isolamento da coleta do `pytest` (`pytest.ini`):**
   - Criado `pytest.ini` com `testpaths = tests` e `norecursedirs = scratch backups .venv venv .git node_modules app`, impedindo que scripts legados em `scratch/` sejam coletados e executados no import contra o banco de produção.
5. **Estabilidade de subprocesso no Windows (`tests/test_version.py`):**
   - Adicionado `stdin=subprocess.DEVNULL` em `test_bump_version_script_dry_run()` para evitar erro `OSError: [WinError 50]` ao duplicar o handle de `stdin` sob `pytest`.

---

## 3. Arquivos Alterados/Criados (Pendentes de Revisão)

- Modificados: `app/routes/management.py`, `app/routes/schedule.py`, `app/templates/page2_management.html`, `tests/test_version.py`
- Criados: `tests/test_auditoria_completa.py`, `pytest.ini`, `RelatorioTestes02122026.md`

> **Observação:** Nenhuma alteração foi commitada e nenhum bump de versão foi executado, aguardando revisão final.
