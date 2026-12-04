# 📕 CADERNO DE AUDITORIA COMPLETA & RECOMENDAÇÕES
## Sistema RioAiki DOJOCHO — Gestão de Dojos de Aikido

| | |
|---|---|
| **Data da Auditoria** | 04 de Dezembro de 2026 (`04/12/2026`) |
| **Versão do Sistema** | `2.7.0` (commit `02bb1bf`, release `2026-12-04` — *Perfil Instrutor Multi-Dojo, Aulas Extraordinarias, Contagem Consolidada e Notificacoes Inteligentes*) |
| **Tipo de Auditoria** | Análise estática integral do código-fonte e templates + Auditoria de segurança, RBAC e LGPD + Auditoria de repositório Git, deploy e documentação + Inspeção read-only do SQLite (`rioaiki.db`) + Execução completa da suíte de testes (`pytest`) |
| **Classificação Geral** | 🟡 **6,1 / 10** *(evolução de `+1,8` desde `4,3 / 10` em `01/12/2026`)* — Apto para **piloto / homologação controlada**; **exige correção obrigatória dos bloqueadores P0 remanescentes e reintroduzidos** antes de liberar produção aberta (`dojocho.com.br`) |
| **Base Analisada (`rioaiki.db`)** | 277 usuários (68 alunos ativos, 191 inativos; 13 senseis ativos, 3 inativos; 1 instrutor ativo; 1 admin), 11 dojos, 1 vínculo `dojo_instructors`, 5 horários (3 regulares / 2 extraordinárias), 1.353 sessões, 3.285 presenças, 4 eventos, 1 classificado, 3 aprovações de visitante, 52 lançamentos financeiros, 1 notificação persistida |

---

## 📋 SUMÁRIO

1. [Sumário Executivo, Evolução (v2.4.2 a v2.7.0) e Notas por Dimensão](#1-sumário-executivo-evolução-v242-a-v270-e-notas-por-dimensão)
2. [Pontos Fortes, Avanços Consolidados e Matriz de Acompanhamento](#2-pontos-fortes-avanços-consolidados-e-matriz-de-acompanhamento)
3. [Achados Críticos (Bloqueadores de Produção — P0)](#3-achados-críticos-bloqueadores-de-produção--p0)
4. [Achados Altos (P1 — Correção Necessária)](#4-achados-altos-p1--correção-necessária)
5. [Arquitetura, Performance, Testes, Documentação e P2](#5-arquitetura-performance-testes-documentação-e-p2)
6. [Inventário do Banco de Dados (rioaiki.db) e Repositório Git](#6-inventário-do-banco-de-dados-rioaikidb-e-repositório-git)
7. [Plano de Ação Priorizado (P0 / P1 / P2)](#7-plano-de-ação-priorizado-p0--p1--p2)

---

## 1. SUMÁRIO EXECUTIVO, EVOLUÇÃO (v2.4.2 A v2.7.0) E NOTAS POR DIMENSÃO

Entre `01/12/2026` ([`AUDITORIA_COMPLETA_RECOMENDACOES_01122026.md`](./AUDITORIA_COMPLETA_RECOMENDACOES_01122026.md), `v2.4.2`) e `04/12/2026` (`v2.7.0`), o **DOJOCHO** atravessou cinco releases (`v2.5.0`, `v2.5.1`, `v2.5.2`, `v2.6.0` e `v2.7.0`) com evolução concreta em segurança base, integridade relacional, cobertura de testes e funcionalidades de negócio (perfil `INSTRUCTOR` multi-dojo, diário de aula, aulas extraordinárias, eventos na grade semanal, contagem consolidada e notificações inteligentes).

Os bloqueadores mais severos da auditoria de `01/12/2026` foram eliminados: a escalação direta `STUDENT → ADMIN`, o endpoint público `/api/import/faixa-preta`, o CORS aberto com credenciais, o vazamento financeiro entre dojos, o IDOR em `/api/users/{id}/attendances`, as 12 violações de chave estrangeira, o bug `INCOME` vs `RECEITA` que zerava o faturamento do dojo, o auto-seed em produção e a presença de planilhas `.xlsx`, `cookies.txt` e uploads no HEAD do Git. A suíte automatizada saltou de **4** para **162 testes aprovados** (`162/162`).

Apesar desse salto (`+1,8` pontos na média geral), **o sistema ainda não deve ser exposto em produção aberta sem sanear quatro bloqueadores P0** — um remanescente de XSS e três riscos operacionais/LGPD introduzidos ou potencializados entre a `v2.5.0` e a `v2.7.0`:
1. **Stored XSS explorável em atributos inline `onclick="..."`** (permite a um `STUDENT` escalar indiretamente para `ADMIN` quando um `ADMIN`/`SENSEI` clica em cards ou botões contaminados, agravado pela ausência de CSRF e CSP);
2. **Backup inconsistente de SQLite em modo WAL no `deploy.sh`** (`cp rioaiki.db` com Uvicorn ainda ativo, ignorando `-wal`/`-shm` e sem chamar `scripts/backup_db.py`);
3. **Execução de produção via `deploy.sh` sem `ENVIRONMENT=production`** (rebaixando silenciosamente o cookie `access_token` para `Secure=False` em HTTPS quando a variável não está no `.env`);
4. **Risco de commit/push acidental de dados pessoais em `*.db-wal`/`*.db-shm`** (`.gitignore` omite arquivos WAL/SHM enquanto `scripts/bump_version.py` e `README.md` instruem `git add .`).

Além dos P0, merece atenção imediata em nível **P1** o novo bug da `v2.7.0` na **contagem consolidada pós-exame** (`app/services/training_counts.py`), que ignora `last_exam_date` e anula o zeramento feito por `approve_user_exam()` — com impacto já mensurado sobre **51 alunos ativos** no `rioaiki.db`.

| Dimensão | Situação (04/12) | Nota Anterior (`01/12`) | Nota Atual (`04/12`) | Delta | Resumo Executivo |
|---|---|---:|---:|---:|---|
| **Segurança & RBAC** | 🟡 Médio | 3,5 | **6,0** | **+2,5** | Escalação direta, `/api/import/faixa-preta`, CORS aberto, vazamento financeiro, IDOR e auto-seed resolvidos; RBAC multi-dojo sólido. Nota contida por **Stored XSS P0 em `onclick`**, ausência de CSRF/CSP/HSTS, reset de senha simulado/log/4 chars, bypass de `new_password` por `INSTRUCTOR`, `chart-data` aberto a `STUDENT` e JWT não revogável. |
| **Banco de Dados & Integridade** | 🟢 Bom | 4,0 | **7,0** | **+3,0** | Salto expressivo: `foreign_key_check=[]` (12 → 0), `INCOME → RECEITA` normalizado, `WAL` + `busy_timeout=5000`, `user_version=1` validado e exclusões seguras sem 500. Faltam Alembic (`DB_SCHEMA_VERSION` congelado em `1` após 3 sprints), índices em `class_sessions`, `UniqueConstraint`, `Numeric(10, 2)` e eliminação de contas sem `password_hash`. |
| **LGPD & Repositório Git** | 🟠 Atenção | 3,5 | **5,5** | **+2,0** | `cookies.txt`, 3 `.xlsx` e 87 uploads removidos do HEAD (`152 → 89` arquivos) e `can_view_health()` criado. Ainda insuficiente: `*.db-wal`/`*.db-shm` expostos a `git add .`, `blood_transfusion_approved` fora de `can_view_health`, dados médicos em claro no DOM sem auditoria, `lgpd_consent` booleano `default=True`, `birth_date`/`ALL_USERS` expostos a `STUDENT` e rodapé mantendo *"Conformidade LGPD Garantida."*. |
| **Regras de Negócio & Funcionalidade** | 🟡 Médio | 5,5 | **6,5** | **+1,0** | Financeiro, agenda semanal dinâmica, aulas extraordinárias, diário de aula, preservação em edição de eventos, aniversariantes multi-formato e notificações evoluíram muito. Contido pelo bug P1 da v2.7.0 na contagem consolidada (ignora `last_exam_date`, afetando 51 alunos ativos), histórico sintético (3.205 linhas), bugs em `chart-data`/Chart.js, typo octal `.doc` e KPIs financeiros sem `dojo_filter`. |
| **Arquitetura & Qualidade de Código** | 🟠 Atenção | 6,0 | **5,5** | **-0,5** | Criação de `app/services/` e `app/security/rbac.py` é avanço positivo, mas superado pelo crescimento acelerado dos monolitos (`page2_management.html` com 2.215 linhas; 5 templates >1.000 linhas; `management.py` com 1.184 linhas; `get_user_notifications` com ~495 linhas), novos gargalos N+1, I/O de 3 `.txt` por `GET /`, falta de paginação e código morto/duplicado. |
| **Testes & Documentação** | 🟡 Médio | 3,0 | **6,5** | **+3,5** | Evolução marcante nos testes (**162/162 aprovados** em 15 arquivos cobrindo segurança, RBAC, financeiro, agenda/diário, eventos e notificações). Limitada por documentação congelada (`DOCUMENTATION.md` v2.1.0, `USER_MANUAL.md` v2.0, `README.md` citando `v2.6.0`), drift crítico (`.venv` sem `pytest`/`httpx` e versões divergentes do sistema) e 58 warnings. |
| **Deploy & Operação** | 🟠 Atenção | 4,5 | **5,5** | **+1,0** | `scripts/dojocho.service`, `originais/Roteiro_de_Deploy_Corrigido.md` e `scripts/backup_db.py` amadureceram, mas `deploy.sh` reintroduziu P0s (`cp rioaiki.db` quente em WAL, `tmux` sem `ENVIRONMENT=production` conflitando com `systemd`, `curl` sem `-f` e falha em `.venv` limpa). Persistem `requirements.txt` com `>=`, `.gitignore` sem `.venv/`/`-wal`/`-shm` e `Roteiro de Deploy Dojocho V2.md` inseguro na raiz. |
| **MÉDIA GERAL (7 dimensões)** | 🟡 **Piloto / Homologação** | **4,3** | **6,1** | **+1,8** | Média aritmética exata: `42,5 / 7 = 6,07 → 6,1 / 10` (em `01/12`: `30,0 / 7 = 4,29 → 4,3 / 10`). **Apto para piloto/homologação controlada; requer correção dos P0 antes de produção aberta.** |

---

## 2. PONTOS FORTES, AVANÇOS CONSOLIDADOS E MATRIZ DE ACOMPANHAMENTO

### 2.1 Pontos Fortes e Avanços Consolidados (`v2.5.0 → v2.7.0`)

- **Endurecimento de Segurança e RBAC Centralizado:**
  - Hashing com `bcrypt` (custo 12), `JWT_SECRET_KEY` obrigatória via ambiente (`app/security/auth.py`), `dojo_id` incluído no payload do JWT (`app/routes/auth_routes.py:88`), cookie `HttpOnly` + `SameSite=Lax` e auto-seed bloqueado fora de ambientes de desenvolvimento (`app/main.py:169-185`).
  - Criação do módulo central `app/security/rbac.py` implementando o papel `INSTRUCTOR` multi-dojo (`dojo_instructors`), escopo por dojo (`get_user_allowed_dojo_ids`, `can_manage_dojo`), eventos (`can_manage_event`) e moderação (`can_moderate_events_and_classifieds`).
  - Consultas 100% via SQLAlchemy ORM parametrizado (sem SQL Injection), upload validado por magic bytes para imagens (`PNG`, `JPG`, `WEBP`), `PDF` e `DOCX` (`app/utils.py`), e renderização segura do sino de notificações via `createElement`/`textContent` (`app/static/js/app.js:370-439`).
- **Integridade do Banco de Dados e Regras de Negócio:**
  - Saneamento completo das 12 violações de FK (`PRAGMA foreign_key_check = []`), ativação de `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL` e `PRAGMA busy_timeout=5000` por conexão (`app/database.py:15-17`), além de validação real de `PRAGMA user_version == DB_SCHEMA_VERSION` (`app/version.py:28-39`).
  - Normalização `INCOME → RECEITA` aplicada no banco (`scripts/migrate_bloco2_db.py`) e validada no código (`app/routes/financial.py:18, 288-290, 503-505`), restabelecendo o faturamento real do dojo (**R$ 9.100,00** pagos + **R$ 8.050,00** pendentes; saldo realizado **+R$ 7.550,00**) com isolamento estrito por dojo para `SENSEI` e bloqueio para `INSTRUCTOR`.
  - Exclusões seguras em `delete_dojo()` (`app/routes/management.py:624-675`) e `delete_user()` (`app/routes/management.py:923-962`), impedindo erro 500 sob `foreign_keys=ON` e preservando histórico financeiro.
  - Agenda semanal dinâmica em `America/Sao_Paulo` com navegação real, aulas extraordinárias, diário de aula (`notes`, mídia, visitantes externos avulsos) e eventos na grade (`app/routes/schedule.py`); preservação de `is_completed`/`is_present` ao editar eventos (`app/routes/events.py:489-541, 557-628`); parser multi-formato de aniversariantes (`app/routes/dashboard.py:32-55, 515-532`); tratamento de e-mail duplicado retornando HTTP `400` (`app/routes/management.py:328-330, 421-423`).
- **Qualidade de Testes, Higiene Git e Infraestrutura Base:**
  - Suíte automatizada de **162 casos** em 15 arquivos (`tests/`), 100% aprovados em banco temporário isolado, com `pytest.ini` isolando `scratch/`.
  - Redução de `152` para `89` arquivos rastreados no Git, com **zero** ocorrências de `.env`, `cookies.txt`, `*.db`, `*.xlsx`, `backups/` ou `app/static/uploads/` no HEAD.
  - Backup online consistente disponível em `scripts/backup_db.py` (`sqlite3.backup()`, `PRAGMA quick_check` e rotação), serviço `scripts/dojocho.service` corrigido (`[Unit]`, `ENVIRONMENT=production`, `EnvironmentFile`, `--workers 1 --host 127.0.0.1 --proxy-headers`, `Restart=always`) e roteiro endurecido em `originais/Roteiro_de_Deploy_Corrigido.md`.

### 2.2 Matriz de Acompanhamento dos Achados de `01/12/2026` (`v2.4.2 → v2.7.0`)

| Sev. (`01/12`) | Achado Registrado em `01/12/2026` | Status (`04/12`) | Evidência Atual (`arquivo:linha`) e Observações |
|---|---|---|---|
| **P0** | Escalação `STUDENT → ADMIN` e promoção por `SENSEI` | ✅ **Resolvido** | `app/routes/management.py:319-322, 758-778, 809-815` (`update_user` retorna `403` para alteração de `role` por `STUDENT`/`INSTRUCTOR` e preserva campos sensíveis; `SENSEI` restrito a `STUDENT`/`INSTRUCTOR` nos seus dojos). |
| **P0** | Endpoint público `/api/import/faixa-preta` | ✅ **Resolvido** | `app/main.py:230-231` (rota e caminho hardcoded Windows removidos; `PUBLIC_PATHS`/`PUBLIC_PREFIXES` limpos). |
| **P0** | CORS `allow_origins=["*"]` + `allow_credentials=True` | ✅ **Resolvido** | `app/main.py:203-214` (origens e métodos explícitos; melhoria P2 para parametrizar por ambiente e restringir `allow_headers`). |
| **P0** | Isolamento financeiro de Senseis inoperante | ✅ **Resolvido** | `app/routes/auth_routes.py:88`, `app/security/rbac.py:50-75`, `app/routes/financial.py:34-42, 110-130, 315-322, 361-364, 392-395, 435-444, 528-535` (leitura e 5 mutações isoladas; `INSTRUCTOR` bloqueado em `:110-111`). |
| **P0** | Dados pessoais e JWT de Admin no Git (LGPD) | ✅ **Resolvido (HEAD)** | `git ls-files` confirma remoção de `cookies.txt`, das 3 planilhas `.xlsx` e dos 87 uploads no HEAD (pendente confirmar purga de histórico Git e rotação da `JWT_SECRET_KEY`; novo risco P0 em `*.db-wal`/`*.db-shm`). |
| **P0** | IDOR em `GET /api/users/{id}/attendances` | ✅ **Resolvido** | `app/routes/management.py:1032-1043` (valida `can_manage_student(current_user, target_user, db)`). |
| **P0** | DOM XSS em templates via `innerHTML` | 🟡 **Parcial** | `innerHTML` originais mitigados com `escapeHtml()`/`safeImageUrl()` em `page2_management.html:1371-1388, 1412-1526, 1987-2206` e `page5_events.html:524-541, 619-663, 705-734, 760-861, 930-985`, mas **permanece Stored XSS P0 via `onclick="..."`** e `innerHTML` sem escape em `page1_dashboard.html:970, 1040-1052`. |
| **P0** | Receitas zeradas (`INCOME` vs `RECEITA`) | ✅ **Resolvido** | `scripts/migrate_bloco2_db.py`, `rioaiki.db` (`49 RECEITA` + `3 DESPESA`) e `app/routes/financial.py:18, 288-290, 503-505`. |
| **P0** | 12 violações de FK e `IntegrityError` 500 em exclusões | ✅ **Resolvido** | `PRAGMA foreign_key_check = []`; `delete_dojo()` (`app/routes/management.py:624-675`) e `delete_user()` (`:923-962`) limpam dependentes e bloqueiam exclusão com financeiro. |
| **P0** | 26 usuários ativos sem senha + reset simulado em log | 🟡 **Parcial** | Reduzido para **2 alunos ativos** sem `password_hash` (IDs `376`, `377`), mas `create_user()` (`management.py:394-414`) segue criando sem senha e `/api/forgot-password` (`auth_routes.py:135-138`) continua simulado em log. |
| **P1** | Cookie `Secure=True` em produção | 🟡 **Parcial** | `app/routes/auth_routes.py:18-20, 41, 98, 112` parametriza `secure=_is_secure_cookie()`, porém com default `""` (fail-open para `False`) e `deploy.sh:77-83` não exporta `ENVIRONMENT=production`; `app/main.py:256` faz `delete_cookie` sem flags. |
| **P1** | Headers de segurança (`CSP` / `HSTS`) | 🔴 **Aberto** | `app/main.py:217-223` envia apenas `X-Content-Type-Options`, `X-Frame-Options` e `Referrer-Policy`. |
| **P1** | Rate limit em `/login` (proxy) e `/api/forgot-password` | 🔴 **Aberto** | `app/routes/auth_routes.py:53-61` segue usando `request.client.host`; `:118-144` (`/api/forgot-password`) e `:171-211` (`/api/reset-password`) seguem sem rate limit. |
| **P1** | Ausência de tokens CSRF (e `GET /logout`) | 🔴 **Aberto** | Nenhum token CSRF em rotas `POST`/JS; `GET /logout` (`app/routes/auth_routes.py:105-115`) altera estado via `GET`. |
| **P1** | JWT não revogável | 🔴 **Aberto** | `app/security/auth.py:51-75`, `app/main.py:242-259`, `app/routes/auth_routes.py:105-115`: válido por até 8h sem checar `is_active`/`role` no banco. |
| **P1** | Auto-seed com senhas fracas em produção | ✅ **Resolvido** | `app/main.py:169-185` desabilita auto-seed fora de `development`/`dev`/`local` (salvo `ALLOW_AUTO_SEED=true`). |
| **P1** | RBAC em `approve-exam` e `schedules/*` | ✅ **Resolvido** | `app/routes/management.py:1003-1015` (escopo + bloqueio auto-aprovação e `INSTRUCTOR`); `app/routes/schedule.py:332, 405, 467, 531, 607` (`can_manage_dojo`). |
| **P1** | RBAC e validação em `classifieds/*` | 🟡 **Parcial** | Whitelist de `status` resolvida (`app/routes/classifieds.py:221-232`), mas `update` (`:166-167`), `delete` (`:260-261`) e `author_id` (`:94-96`) seguem abertos a mutação cross-autor por `SENSEI`/`INSTRUCTOR`. |
| **P1** | LGPD: dados médicos e frase *"Conformidade LGPD Garantida."* | 🟡 **Parcial** | `can_view_health()` implementado em `management.py:176-215`, mas `blood_transfusion_approved` vazou fora da checagem (`page2_management.html:144, 333, 491`), `lgpd_consent` segue booleano `default=True` (`models.py:46`) e a frase continua em `app/templates/base.html:201`. |
| **P1** | Typo octal no magic byte `.doc` | 🔴 **Aberto** | `app/utils.py:69` mantém `b"\xd0\xcf\11\xe0"` (`0x09` em vez de `\x11`). |
| **P1** | Agenda semanal hardcoded, status permanente e denominador global | ✅ **Resolvido** | `app/routes/schedule.py:67-76, 116-133, 181-184, 198-260`. |
| **P1** | Edição de evento zerando `is_completed` e `is_present` | ✅ **Resolvido** | `app/routes/events.py:489-541, 557-628`. |
| **P1** | Fabricação silenciosa de histórico sintético de presenças | 🔴 **Aberto** | `app/routes/management.py:1097-1126` (3.205 registros sintéticos em 135 usuários; 9 alunos ativos). |
| **P1** | Aniversariantes ignorando `YYYY-MM-DD` / `DD/MM` | ✅ **Resolvido** | `app/routes/dashboard.py:32-55, 515-532`. |
| **P1** | Gráfico `/api/dashboard/chart-data` (DoS/500, viés, Chart.js `var(--...)`) | 🔴 **Aberto** | `app/routes/dashboard.py:57-80, 133-183` e `app/templates/page1_dashboard.html:871, 893, 913` (além de acesso indevido por `STUDENT`). |
| **P1** | Bugs menores Financeiro (`last_payment`, `dojo_filter` em `student_summaries`, `user_id` int) | ✅ **Resolvido** | `app/routes/financial.py:22-31, 135-138, 179` (novo ponto P2: KPIs da visão Dojo em `:213-229` ignoram `parsed_dojo_filter`). |
| **P1** | `datetime.utcnow()` vs aware UTC em `auth_routes.py` | 🔴 **Aberto** | `app/routes/auth_routes.py:132` (aware UTC) vs `:157, 194` (`datetime.datetime.utcnow()`). |
| **P1** | `validate_db_schema_version()` placebo e SQLite sem WAL | ✅ **Resolvido** | `app/version.py:28-39`, `app/database.py:15-17` (`WAL`, `busy_timeout=5000`, `user_version=1`). |
| **P1** | `create_user()` sem tratar e-mail duplicado | ✅ **Resolvido** | `app/routes/management.py:328-330, 421-423` (retorna HTTP `400`). |
| **P1** | `scripts/dojocho.service` (`[unit]`, `--workers 4`) e `Roteiro_de_Deploy_Corrigido.md` | 🟡 **Parcial / Regressão** | `scripts/dojocho.service:1-16` e `originais/Roteiro_de_Deploy_Corrigido.md:1-177` foram corrigidos, mas `deploy.sh` (v2.6.0) voltou para `tmux` + `cp rioaiki.db` sem `ENVIRONMENT=production` e `Roteiro de Deploy Dojocho V2.md` inseguro permanece na raiz. |
| **P2** | Templates monolíticos, N+1, I/O `.txt` por request, `decorators.py`, Alembic, `Float`, `requirements.txt`, `DOCUMENTATION.md` | 🔴 **Aberto** | Todos permanecem em aberto (com piora no porte dos templates e novos N+1 em `notifications.py`/`events.py`). |

### 2.3 Avaliação das Novas Superfícies da `v2.7.0`

- **Perfil `INSTRUCTOR` multi-dojo (`dojo_instructors`, `app/security/rbac.py`):** Isolamento bem construído na maioria dos fluxos (`create_user`/`update_user` de alunos vinculados, bloqueio de `delete_user`, `delete_dojo`, `approve_exam`, gestão financeira em `financial.py:110` e bloqueio de `ADMIN`/`SENSEI`). **Falha P1 identificada:** `update_user` (`app/routes/management.py:832-833`) permite redefinição de `new_password` pelo `INSTRUCTOR` via POST direto.
- **Contagem consolidada (`app/services/training_counts.py`):** Boa centralização entre Dashboard, Gestão e Histórico, porém afetada por **falha P1 de regra de negócio** ao ignorar `users.last_exam_date` após aprovação de exame.
- **Aulas Extraordinárias (`app/routes/schedule.py:309-481`):** RBAC (`can_manage_dojo` na origem e no destino) e validação de `specific_date` bem implementados em criação, edição e exclusão. **Pendências P2:** ausência de validação estrita `HH:MM` e 2 aulas extraordinárias futuras no banco sem linha persistida em `notifications`.
- **Notificações (`/api/notifications` e `/api/notifications/mark-read`):** Escopo RBAC bem aplicado para leitura (`app/services/notifications.py:292, 382, 553-674`), sem IDOR horizontal no `mark-read` (`user_id` sempre do JWT) e renderização segura no DOM (`app/static/js/app.js:370-439`). **Ressalvas P2:** `mark-read` grava chaves arbitrárias sem validação/limite (`:713-745`), filtro `target_role` testa apenas `"STAFF"` (`:292`, fail-open para papéis futuros) e `get_user_notifications` gera queries N+1 e retrabalho de `get_users_training_summaries()`.
- **Eventos (`app/routes/events.py` + `app/security/rbac.py:115-141`):** Mutações bem protegidas por `can_manage_event`; `register`/`cancel` ignoram `user_id` vindo do cliente. **Ressalvas P2:** heurística por substring `Dojo.name in event.location` (`rbac.py:134-140`) e exposição de `window.ALL_USERS` completo (inclusive inativos) para qualquer `STUDENT` (`page5_events.html:518-522`).

---

## 3. ACHADOS CRÍTICOS (BLOQUEADORES DE PRODUÇÃO — P0)

### 3.1 Segurança & Controle de Acesso

1. **Stored XSS em atributos inline `onclick="..."` com escalação indireta `STUDENT → ADMIN`**
   - **Localização:** `app/templates/page1_dashboard.html:378` (`'{{ student.name }}'`); `app/templates/page2_management.html:113, 146, 194, 335, 493` (`photo_url`/`dojo.name` sem escape de aspas) e `:95-143, 285, 314-332, 340, 441, 472-490`; `app/templates/page4_classifieds.html:74-78, 129-133, 169, 219-223`; `app/templates/page3_schedule.html:89`; `app/templates/page6_financial.html:137, 193, 420, 524, 540`; potencializado pela falta de validação de `photo_url` em `app/routes/management.py:881`, `app/routes/classifieds.py:106, 204` e `app/routes/events.py:154, 487` (além de `innerHTML` sem `escapeHtml` em `app/templates/page1_dashboard.html:970, 1040-1052`).
   - **Explicação técnica:** Nos atributos HTML `onclick="..."`, o parser HTML decodifica entidades como `&#39;` **antes** de entregar a string ao interpretador JavaScript. Campos interpolados diretamente sem escape JS — ou sanitizados apenas com `|replace("'", "\\'")`, trivialmente burlável por uma barra invertida seguida de apóstrofo (`\'` vira `\\'`, escapando a barra e fechando a string JS) — permitem injeção arbitrária de código JavaScript.
   - **Impacto prático:** Um `STUDENT` autenticado consegue alterar o próprio `name` ou `photo_url` (`app/routes/management.py:835, 881`) ou publicar um anúncio com `title` malicioso (`app/routes/classifieds.py:130`). No momento em que um `ADMIN` ou `SENSEI` clica no botão `"APROVADO"`, no card do aluno/dojo ou em `"Reprovar"`, o payload JavaScript executa na sessão privilegiada e — na ausência de proteção CSRF e de `Content-Security-Policy` — dispara `POST /api/users/{student_id}/update` promovendo o atacante a `ADMIN` ou exfiltrando dados sensíveis/financeiros.

### 3.2 Operação, Banco de Dados & LGPD em Deploy

2. **Backup inconsistente de SQLite em modo WAL no `deploy.sh` (risco de corrupção/truncamento)**
   - **Localização:** `deploy.sh:24-26` (cópia) vs `deploy.sh:68-75` (parada do Uvicorn), `app/database.py:16` (`PRAGMA journal_mode=WAL`) e `scripts/backup_db.py:51-75`.
   - **Explicação técnica:** O banco opera em modo `WAL`, no qual transações recentes permanecem no arquivo `rioaiki.db-wal` (coordenado por `rioaiki.db-shm`) até o checkpoint. O `deploy.sh` executa `cp rioaiki.db "$BACKUP_FILE"` **enquanto o processo Uvicorn ainda está ativo e aceitando requisições**, ignorando `-wal` e `-shm` e deixando de usar o utilitário já existente `scripts/backup_db.py` (que emprega a API online `sqlite3.backup()`, valida `PRAGMA quick_check` e aplica rotação).
   - **Impacto prático:** Em produção ativa, a cópia gerada antes do deploy pode ficar logicamente truncada (sem transações recentes) ou fisicamente corrompida, comprometendo justamente o ponto de restauração de emergência antes de migrações e atualizações.

3. **Produção iniciada via `deploy.sh` sem `ENVIRONMENT=production`**
   - **Localização:** `deploy.sh:77-83` vs `app/routes/auth_routes.py:18-20, 41, 98, 112` e `app/main.py:170`.
   - **Explicação técnica:** O comando que inicia o Uvicorn dentro do `tmux` no `deploy.sh` não exporta `ENVIRONMENT=production`. Em `app/routes/auth_routes.py:18-20`, `_is_secure_cookie()` usa default `""` (`False` — comportamento *fail-open*), divergindo do default `"production"` adotado em `app/main.py:170`.
   - **Impacto prático:** Caso `ENVIRONMENT=production` não esteja declarada explicitamente dentro do `.env` da VM, o cookie de sessão `access_token` perde a flag `Secure=True` em produção HTTPS (podendo trafegar em texto claro em downgrade/requisições HTTP) e cria divergência de comportamento de ambiente entre módulos críticos da aplicação.

4. **Risco de commit e push acidental de páginas vivas do banco (`*.db-wal` / `*.db-shm`) no Git (LGPD)**
   - **Localização:** `.gitignore:12`, `scripts/bump_version.py:117` e `README.md:36`.
   - **Explicação técnica:** `.gitignore` ignora apenas `*.db`, omitindo `*.db-wal` e `*.db-shm`. Com o SQLite em modo WAL, `git status --short` já exibe `?? rioaiki.db-shm` e `?? rioaiki.db-wal` como arquivos não rastreados no working tree. Entretanto, `scripts/bump_version.py:117` executa `git add .` seguido de `git commit` e `git push` (e `README.md:36` instrui o mesmo `git add .`).
   - **Impacto prático:** Qualquer release executada enquanto houver arquivos WAL/SHM no diretório pode publicar páginas vivas do SQLite — contendo dados pessoais, informações médicas (Art. 11 LGPD) e hashes/tokens — diretamente no repositório remoto `origin/main`.

---

## 4. ACHADOS ALTOS (P1 — CORREÇÃO NECESSÁRIA)

### 4.1 Regras de Negócio & Integridade Funcional

1. **[NOVO v2.7.0] Contagem consolidada pós-exame ignora `last_exam_date` (anula reset de `approve_user_exam` e impacta 51 alunos ativos)**
   - **Onde:** `app/routes/management.py:1017-1024`, `app/services/training_counts.py:82-132, 165-174`, `app/routes/dashboard.py:375-383, 401-409` e `app/services/notifications.py:628-636`.
   - **Detalhes:** `approve_user_exam()` promove `belt_rank`, define `ready_for_exam = False`, zera `total_attendances = 0` (`:1021`) e grava `last_exam_date = today` (`:1023`), preservando as linhas históricas em `attendances` e `event_presences`. Porém, `get_users_training_summaries()` (`training_counts.py:82-116`) soma **todo o histórico** de `ClassSession` (`REALIZADO`) e `EventPresence` **sem filtrar `ClassSession.date > user.last_exam_date`** (nem data de evento `> last_exam_date`), e ainda aplica `classes_total = max(int(u_obj.total_attendances or 0), classes_db)` (`:123`).
   - **Impacto:** Imediatamente após aprovar o exame, `max(0, classes_db) + events_count` devolve todos os treinos da faixa anterior. O Dashboard, o sino de alertas de exames (`notifications.py:628-636`) e `sync_user_exam_readiness()` recolocam o aluno recém-graduado como **apto a novo exame**. No `rioaiki.db` atual, `0` alunos têm `last_exam_date` preenchido (apenas `id=4` `ADMIN`), e **51 alunos ativos** já apresentam `classes_db > total_attendances` (ex.: ID `321` com `total_attendances=0` e `73` presenças reais; ID `290` com `4` e `78` reais).

2. **Fabricação silenciosa de histórico sintético de presenças**
   - **Onde:** `app/routes/management.py:1097-1126`.
   - **Detalhes:** Sempre que `class_records_count < summary["classes_total"]`, `get_user_attendances()` sintetiza registros fictícios (IDs `900000+`, ter/qui/sáb, dojo padrão `"RioAiki Copacabana"`, sensei `"Carlos Wagner"`, `type: "Aula Regular"`, `status: "CONFIRMED"`) sem indicador `is_synthetic`, exibindo-os ao usuário como presenças reais. No banco atual, afeta **135 usuários** (**3.205 registros fabricados**; **9 alunos ativos** totalizando 205 registros sintéticos).

3. **Bypass de escopo, risco de HTTP 500/DoS, viés de sobrevivência e Chart.js quebrado em `/api/dashboard/chart-data`**
   - **Onde:** `app/routes/dashboard.py:57-80, 133-183` e `app/templates/page1_dashboard.html:871, 893, 913`.
   - **Detalhes:**
     - **Controle de acesso:** A rota bloqueia apenas `INSTRUCTOR` fora de seu dojo; qualquer `STUDENT` consegue consultar indicadores gerenciais globais de todos os dojos.
     - **Validação / DoS:** `start_date` e `end_date` entram direto em `strptime()` (`dashboard.py:149-150`) sem tratamento de formato (HTTP `500`) e sem teto de janela temporal — um intervalo como `1000-01` a `9999-12` executa >107 mil iterações × lista de alunos, travando o único worker Uvicorn.
     - **Precisão analítica:** A curva de "Alunos Ativos" filtra pelo `User.is_active == True` **atual** (`:133`, viés de sobrevivência) e contabiliza alunos sem `start_date` (`:177`, 6 alunos ativos) em todos os meses passados.
     - **Renderização:** `legend.labels.color` (`page1_dashboard.html:871`) e `scales.y/x.ticks.color` (`:893, :913`) passam strings CSS literais (`'var(--text-main)'`, `'var(--text-muted)'`) para o `<canvas>`, que não resolve variáveis CSS.

4. **Upload de arquivos `.doc` sempre falha por typo octal nos magic bytes**
   - **Onde:** `app/utils.py:69`.
   - **Detalhes:** A assinatura OLE2 está escrita como `b"\xd0\xcf\11\xe0"` (`\11` em octal = `0x09`) em vez de `b"\xd0\xcf\x11\xe0"` (`0x11`), rejeitando qualquer documento `.doc` legítimo.

5. **Criação contínua de contas ativas sem `password_hash` sem fluxo funcional de primeiro acesso**
   - **Onde:** `app/routes/management.py:394-414` e `app/routes/auth_routes.py:135-138`.
   - **Detalhes:** Embora o passivo de 26 usuários ativos sem senha (`01/12`) tenha caído para **2 alunos ativos** (IDs `376`, `377` criados em `03/12/2026`), `create_user()` continua criando contas com `password_hash=None` sem definir senha temporária ou disparo real de convite/e-mail, travando o primeiro acesso autônomo em produção.

### 4.2 Segurança, Autenticação, RBAC & LGPD

6. **Alteração de `new_password` em `update_user` permitida para `INSTRUCTOR`, sem senha atual e sem tamanho mínimo**
   - **Onde:** `app/routes/management.py:831-833` vs `app/templates/page2_management.html:1068`.
   - **Detalhes:** Embora o campo esteja oculto na interface para `INSTRUCTOR`, o backend aceita `new_password` via POST direto, permitindo que um `INSTRUCTOR` redefina senhas de alunos vinculados. Adicionalmente, um `STUDENT` altera sua própria senha sem comprovar a senha atual e sem exigir comprimento mínimo.

7. **Fluxo de recuperação de senha simulado, vazamento de token em log, Host Header Injection, sem rate limit, mínimo de 4 caracteres e `utcnow()`**
   - **Onde:** `app/routes/auth_routes.py:118-211`.
   - **Detalhes:** `/api/forgot-password` simula envio SMTP gravando o `reset_token` em texto puro no `logger.info` (`:138`) e monta o link a partir de `request.base_url` (`:135`, suscetível a *Host Header Injection*); tanto `/api/forgot-password` (`:118-144`) quanto `/api/reset-password` (`:171-211`) não possuem rate limit; a nova senha aceita apenas 4 caracteres (`:186-191`); e há mistura de `datetime.now(timezone.utc)` (`:132`) com `datetime.datetime.utcnow()` naive depreciado (`:157, 194`), que só não quebra no SQLite porque o driver descarta `tzinfo`.

8. **Ausência de proteção CSRF e alteração de estado via `GET /logout`**
   - **Onde:** Todas as rotas `POST` (formulários e `fetch`) + `app/routes/auth_routes.py:105-115`.
   - **Detalhes:** Não há token CSRF nem verificação de origem em ações críticas (financeiro, promoções, exclusões, reset de senha); a mitigação depende exclusivamente de `SameSite=Lax`, insuficiente diante de XSS ou requisições cross-site de navegação (`GET /logout`).

9. **Ausência de cabeçalhos de segurança `CSP`, `HSTS` e `Permissions-Policy`**
   - **Onde:** `app/main.py:217-223`.
   - **Detalhes:** O middleware envia apenas `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` e `Referrer-Policy`. A ausência de `Content-Security-Policy` amplifica severamente o risco do P0 de Stored XSS, e a falta de `Strict-Transport-Security` permite ataques de downgrade HTTP.

10. **JWT não revogável e sem revalidação de `is_active`/`role` no banco**
    - **Onde:** `app/security/auth.py:51-75`, `app/main.py:242-259`, `app/routes/auth_routes.py:105-115` e `app/security/rbac.py:57-60`.
    - **Detalhes:** O logout apenas remove o cookie do navegador, mantendo o token válido por até 8h. `auth_middleware` não revalida `User.is_active` nem `role` no banco — uma conta inativada, rebaixada ou desvinculada de um dojo preserva acesso até a expiração do token. Além disso, `app/main.py:256` chama `delete_cookie` sem flags de segurança.

11. **Rate limiter de `/login` dependente de `--proxy-headers`**
    - **Onde:** `app/routes/auth_routes.py:53-61`.
    - **Detalhes:** Continua indexando tentativas por `request.client.host`. Atrás do Nginx sem `--proxy-headers` (ou em configuração divergente), todo tráfego chega como `127.0.0.1`, fazendo com que 5 erros de um único usuário bloqueiem o login de toda a organização.

12. **Cookie `Secure=False` por padrão (*fail-open*)**
    - **Onde:** `app/routes/auth_routes.py:18-20, 41, 98, 112` vs `app/main.py:170`.
    - **Detalhes:** `_is_secure_cookie()` exige `ENVIRONMENT=production` explícita (default `""` → `False`), ao contrário do `app/main.py:170` cujo default já é `"production"`. Deve operar em modo *fail-closed* (`Secure=True` por padrão, desativado apenas em `development`/`dev`/`local`).

13. **Classificados: edição/exclusão cross-autor e `author_id` forjável**
    - **Onde:** `app/routes/classifieds.py:94-96, 166-167, 260-261`.
    - **Detalhes:** Embora a whitelist de `status` tenha sido corrigida (`:221-232`), `update` (`:166-167`) e `delete` (`:260-261`) bloqueiam apenas `STUDENT` — qualquer `SENSEI` ou `INSTRUCTOR` edita ou exclui anúncios de terceiros (inclusive de `ADMIN`) e pode forjar `author_id` na criação (`:94-96`).

14. **Falta de escopo por Sensei/Dojo em `POST /api/guest-approvals/{id}/status`**
    - **Onde:** `app/routes/schedule.py:760-775`.
    - **Detalhes:** Qualquer `SENSEI` consegue aprovar ou rejeitar solicitações de visita de alunos vinculados a outros Senseis ou Dojos.

15. **Conformidade LGPD incompleta e declaração indevida no rodapé**
    - **Onde:** `app/templates/page2_management.html:144, 333, 491`, `app/models.py:46`, `app/templates/page1_dashboard.html:487` e `app/templates/base.html:201`.
    - **Detalhes:**
      - `blood_transfusion_approved` (dado sensível de saúde/convicção, Art. 11 LGPD) vazou fora da guarda `can_view_health` nos cards e formulários de `page2_management.html:144, 333, 491`;
      - Dados médicos seguem renderizados em claro no DOM de `/management` sem trilha de auditoria de leitura;
      - `lgpd_consent` (`app/models.py:46`) permanece um booleano com `default=True` sem registro de data, versão do termo ou ação explícita do titular;
      - `birth_date` completo (incluindo ano de nascimento) é exposto a qualquer `STUDENT` em `app/templates/page1_dashboard.html:487`;
      - Inexiste fluxo para direitos do titular (Art. 18 LGPD: exportação/correção/anonimização);
      - O rodapé (`app/templates/base.html:201`) ainda afirma *"Conformidade LGPD Garantida."*;
      - Permanece pendente a confirmação operacional de purga do histórico Git (dos arquivos sensíveis removidos do HEAD) e rotação da `JWT_SECRET_KEY`.

### 4.3 Infraestrutura, Deploy, Dependências e Higiene Git

16. **Divergência operacional `tmux` vs `systemd` com risco de conflito de processo e porta**
    - **Onde:** `deploy.sh:12, 68-83` e `README.md:10, 47-69` vs `scripts/dojocho.service:1-16` e `originais/Roteiro_de_Deploy_Corrigido.md:1-177`.
    - **Detalhes:** O Bloco 4 padronizou corretamente o serviço via `systemd` (`Restart=always`, `ENVIRONMENT=production`, `--workers 1 --host 127.0.0.1 --proxy-headers`), mas o `deploy.sh` da `v2.6.0` reintroduziu gerenciamento manual via `tmux` (que não reinicia automaticamente após reboot da VM) e executa `pkill -f "uvicorn app.main:app"` (`deploy.sh:74`), causando disputa de porta/reinício caso o `systemd` esteja habilitado na VM.

17. **Dependências não fixadas (`>=`), drift `.venv` vs sistema e `deploy.sh` quebrado em `.venv` limpa**
    - **Onde:** `requirements.txt:1-8`, `deploy.sh:51, 61` e `README.md:15-18`.
    - **Detalhes:** Todas as 8 dependências usam `>=` sem lockfile, resultando em drift real de versões (`SQLAlchemy 2.1.9` / `fastapi 0.165.0` na `.venv` Python `3.14.7` vs `SQLAlchemy 2.0.51` / `fastapi 0.139.2` no sistema Python `3.14.6`). Além disso, não há `requirements-dev.txt` declarando `pytest` e `httpx`: a `.venv` atual **não possui `pytest` (`No module named pytest`) nem `httpx`**, fazendo `deploy.sh` abortar na etapa `[4/5]` (`python3 -m pytest`) em qualquer `.venv` recém-criada.

18. **Healthcheck falso-positivo e ausência de backup de mídia/rotação no `deploy.sh`**
    - **Onde:** `deploy.sh:21-30, 88` e `scripts/backup_db.py:81`.
    - **Detalhes:** `curl -s -o /dev/null` (`deploy.sh:88`) omite `-f` (aceitando respostas HTTP `500` como sucesso e ignorando o JSON `db_status.valid`); o script também não faz backup de `app/static/uploads/` e grava cópias sob o padrão `rioaiki_YYYYMMDD_HHMMSS.db`, que não é rotacionado por `scripts/backup_db.py:81` (`rioaiki_backup_*.db`).

19. **Roteiro de deploy inseguro legado mantido na raiz do repositório**
    - **Onde:** `Roteiro de Deploy Dojocho V2.md:22, 38, 43, 46`.
    - **Detalhes:** Permanece na raiz instruindo `sudo rm -rf` sem backup prévio, `chmod -R 777 app/static`, execução via `tmux` e `--host 0.0.0.0 --port 8501` sem `--proxy-headers`, `.env` ou `ENVIRONMENT=production`.

20. **`.gitignore` omite `.venv/` (além de `*.db-wal` e `*.db-shm`)**
    - **Onde:** `.gitignore:7-9, 12`.
    - **Detalhes:** Lista apenas `env/`, `venv/` e `ENV/`, deixando `.venv/` desprotegido caso seja recriado em versões anteriores do Python ou sem `.venv/.gitignore` interno.

---

## 5. ARQUITETURA, PERFORMANCE, TESTES, DOCUMENTAÇÃO E P2

### 5.1 Métricas de Código e Gargalos Arquiteturais / Performance

O diretório `app/` totaliza **14.743 linhas** distribuídas em **6.931 linhas Python** (21 arquivos) e **7.812 linhas HTML/CSS/JS** (9 templates):

| Categoria | Arquivos e Porte (linhas) |
|---|---|
| **Maiores módulos Python** | `app/routes/management.py` (**1.184**), `app/routes/schedule.py` (**775**), `app/services/notifications.py` (**755** — `get_user_notifications` concentra ~495 linhas, `:198-692`), `app/routes/events.py` (**680**), `app/seed.py` (**567**), `app/routes/dashboard.py` (**566**), `app/routes/financial.py` (**557**), `app/models.py` (**328**), `app/main.py` (**285**). |
| **Templates monolíticos (5 > 1.000 linhas)** | `page2_management.html` (**2.215**, `+320` desde `01/12`), `page6_financial.html` (**1.356**), `page1_dashboard.html` (**1.124**), `page3_schedule.html` (**1.050**), `page5_events.html` (**1.002**), `page4_classifieds.html` (473), `base.html` (372), `login.html` (125), `reset_password.html` (95). |

**Gargalos arquiteturais e de performance identificados:**
1. **I/O síncrono + regex a cada `GET /`:** `app/routes/dashboard.py:419-507` lê e faz parse do disco para `graduação.txt`, `Exames de Faixa Seimeikan.txt` e `cores da faixa.txt` em toda requisição do Painel, sem cache em memória (`@lru_cache`).
2. **Migrações manuais ad-hoc sem Alembic:** `app/main.py:27-163, 189-192` acumula 4 funções `_ensure_*_schema` (~137 linhas de `ALTER TABLE`/`CREATE TABLE` executadas no `lifespan`), sem histórico versionado, sem downgrade, sem incrementar `DB_SCHEMA_VERSION = 1` (`app/version.py:12`) e sem aplicar índices em tabelas pré-existentes (`class_sessions` no `rioaiki.db` possui **apenas `ix_class_sessions_id`**, sem índices em `schedule_id`, `dojo_id`, `date` ou `status`, pois `create_all()` não altera tabelas legadas).
3. **Queries N+1 e ausência total de paginação:**
   - `app/routes/events.py:29-98, 305-335`: carrega todos os `Event` e `User.query.all()` (`:31`) sem `joinedload`; loop acessa `ev.tasks`, `ev.presences`, `p.user`, `p.user.dojo`, `ev.external_participants` e executa `can_manage_event()` por evento.
   - `app/routes/management.py:110-161`: executa 3 queries redundantes em `users` (`all_users` `:111`, `all_senseis` `:135`, `all_students` `:139`) sem paginação nem `joinedload` de `dojo`/`supervisor_sensei`.
   - `app/routes/dashboard.py:273, 374/400, 512, 539`: lazy-load de `event.main_sensei` (`page1_dashboard.html:703`) e `dojo.members` (`:730`, 11 queries extras); `get_user_notifications()` (`:539`) recalcula `get_users_training_summaries()` já executado no mesmo request e invoca `can_manage_dojo()` dentro de loops (`app/services/notifications.py:570, 630` — N+1).
   - `app/services/notifications.py:717-745`: `mark_notifications_read()` executa 2 queries por item no loop e chama `get_user_notifications()` duas vezes (`:711, :748`).
   - `app/routes/classifieds.py:60`: `db.query(User).all()` sem filtro ou paginação em todo `GET /classifieds` (inclusive para `STUDENT`).
   - `app/routes/schedule.py:659-679` e `app/routes/financial.py:139-140, 454-457`: `all_txs = tx_query.all()` sem paginação e queries individuais em loops de gravação.
4. **Código morto e duplicação:** `app/security/decorators.py` (`requer_permissao`, 71 linhas) segue 100% sem uso; variável morta `chart_data` hardcoded em `app/routes/dashboard.py:534-537`; `Jinja2Templates(...)` instanciado 7 vezes (uma por rota); lógica de upload/gravação de imagem duplicada em 9 endpoints; helpers `_get_sao_paulo_tz`, `_today_sao_paulo` e `_parse_iso_date` duplicados entre `app/routes/schedule.py:56-98` e `app/services/notifications.py:42-59`.

### 5.2 Inventário Completo da Suíte `pytest` (162/162) e Ambiente

- **Resultado real (`python -m pytest -q` no Python do sistema `3.14.6`):** **`162 passed, 58 warnings in 90.89s (0:01:30)`** (0 falhas, 0 erros; `pytest.ini` isola `scratch/`).
- **Detalhamento dos 58 warnings:**
  - `56` × `DeprecationWarning` em `starlette/testclient.py:454` (passagem de `cookies=` por requisição: **29** em `tests/test_bloco2_financial_db.py` e **27** em `tests/test_bloco3_schedule_crud.py`);
  - `1` × `StarletteDeprecationWarning` (`httpx` → `httpx2`);
  - `1` × `PytestRemovedIn10Warning` (`anyio/pytest_plugin.py:14`, `CallSpec2`).
- **Divergência de ambiente (`.venv` vs sistema):**

| Pacote / Runtime | Python do Sistema (onde `pytest` roda) | `.venv` Local |
|---|---|---|
| Python | `3.14.6` | `3.14.7` |
| `fastapi` | `0.139.2` | `0.165.0` |
| `SQLAlchemy` | `2.0.51` | `2.1.9` |
| `uvicorn` | `0.51.0` | `0.55.0` |
| `pydantic` | `2.13.4` | `2.14.4` |
| `bcrypt` / `PyJWT` | `5.0.0` / `2.13.0` | `5.1.0` / `2.15.1` |
| `pytest` / `httpx` | `9.2.0` / `0.28.1` | **Ausentes (`No module named pytest`)** |

- **Inventário dos 15 arquivos de teste (`tests/`):**

| # | Arquivo | Casos | Linhas | Escopo Coberto |
|---|---|---:|---:|---|
| 1 | `tests/test_auditoria_completa.py` | 92 | 975 | Segurança P0/P1, RBAC, isolamento entre dojos, financeiro, agenda dinâmica, CRUD sem 500, Git/produção |
| 2 | `tests/test_instructor_rbac.py` | 12 | 798 | Sprint 1 — perfil `INSTRUCTOR`, `dojo_instructors`, RBAC multi-dojo, `_ensure_sprint1_schema` |
| 3 | `tests/test_bloco2_financial_db.py` | 6 | 391 | Financeiro, `dojo_id` no JWT, `INCOME → RECEITA`, WAL, auto-seed seguro |
| 4 | `tests/test_bloco3_schedule_crud.py` | 6 | 608 | Agenda semanal dinâmica, CRUD sob `foreign_keys=ON`, preservação em edição de eventos |
| 5 | `tests/test_bloco4_security_deploy.py` | 6 | 219 | Cookie `Secure`, `scripts/dojocho.service`, `.gitignore`, `originais/Roteiro_de_Deploy_Corrigido.md` |
| 6 | `tests/test_schedule_session_diary.py` | 6 | 559 | Diário de aula (`notes`, uploads foto/doc, `ClassSessionExternalGuest`, status de sessão) |
| 7 | `tests/test_sprint3_notifications.py` | 6 | 565 | Sprint 3 — notificações de eventos, lembretes 7d, leitura individual/em massa, alertas operacionais por dojo, isolamento `STUDENT` |
| 8 | `tests/test_management_sensei_flow.py` | 5 | 299 | Fluxo do Sensei em `/management` e sincronia de treinos |
| 9 | `tests/test_sprint2_schedule_events.py` | 5 | 634 | Sprint 2 — aulas extraordinárias, eventos na grade `/schedule`, contagem consolidada |
| 10 | `tests/test_dashboard_student_view.py` | 4 | 240 | Visão `STUDENT` vs visão gerencial em `/` |
| 11 | `tests/test_events_tasks_visibility.py` | 4 | 274 | Tarefas de eventos e ocultação de `CONFIRMADOS` para `STUDENT` |
| 12 | `tests/test_version.py` | 4 | 64 | Versão, `validate_db_schema_version` *(usa `SessionLocal()` no `rioaiki.db` real em leitura, linhas 25–32)*, `/api/version`, `bump_version.py --dry-run` |
| 13 | `tests/test_ui_contrast_and_copy.py` | 3 | 122 | Contraste e textos em Classificados, Eventos e Financeiro |
| 14 | `tests/test_classifieds_visibility.py` | 2 | 156 | Visibilidade e cards em `/classifieds` |
| 15 | `tests/test_dashboard_birthdays.py` | 1 | 129 | Card Aniversariantes do Mês em `/` |
| | **Total** | **162** | **6.033** | **162/162 aprovados (0 falhas, 58 warnings)** |

### 5.3 Defasagens de Documentação e Governança

- **`DOCUMENTATION.md` obsoleta (`v2.1.0`)** (`DOCUMENTATION.md:4, 36-71, 93-102, 113-143`): 6 releases atrasada; lista a pasta `TesteAplicacao/` e endpoints inexistentes (`POST /api/login`, `POST /api/sessions/create`, `POST /api/attendances/register`), omitindo o módulo financeiro, `INSTRUCTOR`, `app/services/`, notificações, aulas extraordinárias, `tests/`, `scripts/` e `deploy.sh`.
- **`USER_MANUAL.md` obsoleto (`v2.0`)** (`USER_MANUAL.md:4, 29-107`): omite Financeiro, perfil `INSTRUCTOR`, aulas extraordinárias, diário de aula, visitantes externos, notificações/sino global e alternância de tema.
- **`README.md` defasado e contraditório** (`README.md:1, 10, 15-18, 26-45, 47-69`): exibe `v2.7.0` no título, mas a seção de release ainda instrui tag `v2.6.0` (branch `feature/schedule-session-status` em `:40` e `git add .` em `:36`); o fluxo local `.venv` + `pytest` (`:15-18`) falha sem `requirements-dev.txt`; e a produção documenta `tmux` em conflito com `scripts/dojocho.service`.
- **`CHANGELOG.md`** (`CHANGELOG.md:128-165`): contém 3 seções vazias (`2.3.1`–`2.3.3`) e mistura formatos de data (`04/12/2026` vs `2026-12-03`).
- **`AGENTS.md` e `scripts/bump_version.py`**: `AGENTS.md` referencia `Controle de versão.md` (inexistente no repositório) e `bump_version.py` sem o prefixo `scripts/`; `scripts/bump_version.py:75` gera datas em `YYYY-MM-DD` (divergindo do padrão `DD/MM/AAAA` do `AGENTS.md`) e `:117-138` executa `git add .`, commit e push sem verificar branch limpa nem rodar `pytest`.

### 5.4 Demais Achados Médios (P2 — Defesa em Profundidade, Integridade & Higiene)

- **Segurança & Defesa em Profundidade:**
  1. **Escrita arbitrária em `notification_reads`** (`app/routes/dashboard.py:206-251`, `app/services/notifications.py:713-745`): qualquer usuário pode gravar chaves arbitrárias sem validação de existência nem limite de tamanho.
  2. **Heurística frágil por substring em `can_manage_event`** (`app/security/rbac.py:134-140`): verificar `Dojo.name in event.location` pode liberar indevidamente edição/exclusão de um evento geral a um `INSTRUCTOR`.
  3. **Filtro `target_role` *fail-open* em notificações** (`app/services/notifications.py:292`): testa apenas `== "STAFF"`, não restringindo notificações futuras exclusivas de `"ADMIN"` ou `"SENSEI"`.
  4. **Minimização de dados em `/events`** (`app/routes/events.py:31`, `app/templates/page5_events.html:518-522`): `window.ALL_USERS` expõe nomes e faixas de todos os usuários (inclusive inativos) a qualquer `STUDENT`.
  5. **Auto-alteração de `start_date`/`last_exam_date` e `toggle-status` por `STUDENT`** (`app/routes/management.py:679-701, 842-843`).
  6. **CORS com `localhost` hardcoded e `allow_headers=["*"]`** (`app/main.py:203-214`): deve ser parametrizado via variável de ambiente.
  7. **`innerHTML` sem `escapeHtml` em `page1_dashboard.html:970, 1040-1052`** e ausência de validação de esquema (`http://`, `https://`, `/`) em `photo_url` (`management.py:368, 449, 598, 881`; `classifieds.py:106, 204`; `events.py:154, 487`).
  8. **Falta de validação de existência de FKs opcionais** (`responsible_sensei_id` em `management.py:530-534`, `instructor_sensei_id` em `schedule.py:353, 441-442`, `target_dojo_id` em `schedule.py:749`), gerando HTTP `500` por `IntegrityError`.
- **Banco de Dados & Negócio:**
  9. **`Float` em campos monetários** (`app/models.py:188` `Classified.price`, `:208` `Event.price`, `:269` `FinancialTransaction.amount`) em vez de `Numeric(10, 2)`.
  10. **Ausência de `UniqueConstraint`** em `attendances(session_id, user_id)` e `event_presences(event_id, user_id)` (`app/models.py:148-159, 222-231`).
  11. **KPIs da visão Dojo no Financeiro ignorando `parsed_dojo_filter`** (`app/routes/financial.py:213-229`): `receita_bruta_dojo`, `despesas_operacionais_dojo` e `dojo_financial_breakdown` somam `all_txs`, divergindo da tabela filtrada `dojo_txs`.
  12. **Horários sem validação `HH:MM`** (`app/routes/schedule.py:318-319, 388-389`): `class_schedules` já armazena `"08"/"10"`, `"0930"/"1200"` e `"0800"/"1000"`.
  13. **Notificações/status pendentes em dados atuais:** 2 aulas extraordinárias futuras (`id=4, 5`) sem linha persistida em `notifications` (a de `2026-12-12`, a 8 dias, fica invisível no sino até entrar na janela dinâmica de 7 dias); 3 eventos de out–nov/2026 permanecem como `UPCOMING`.
- **Higiene do Repositório e Testes:**
  14. **Binários legados e artefatos acumulados:** `app/arquivos/Exames de Faixa Seimeikan.doc` e `originais/Roteiro de Deploy Dojocho.pdf` seguem rastreados no Git, e documentos `.md` históricos acumulam-se na raiz; 56 warnings evitáveis de `cookies=` por requisição em `test_bloco2_financial_db.py` e `test_bloco3_schedule_crud.py`.

---

## 6. INVENTÁRIO DO BANCO DE DADOS (rioaiki.db) E REPOSITÓRIO GIT

### 6.1 Comparativo do Banco SQLite (`rioaiki.db` — Inspeção Read-Only)

| Métrica / Tabela | `01/12/2026` (`v2.4.2`) | `04/12/2026` (`v2.7.0`) | Variação / Observação |
|---|---|---|---|
| Tamanho do arquivo (`rioaiki.db`) | — | **991.232 bytes** (~968 KB) | Arquivos `-wal` e `-shm` presentes no disco |
| `PRAGMA quick_check` | `ok` | **`ok`** | Íntegro |
| `PRAGMA journal_mode` | `delete` | **`wal`** | Ativado (`app/database.py:16`, `busy_timeout=5000` em `:17`) |
| `PRAGMA user_version` | `0` (esperado `1`) | **`1`** (esperado `1`) | Validação ativa (`app/version.py:28-39`), porém congelada em `1` após 3 sprints de DDL |
| `PRAGMA foreign_key_check` | **12 violações** (`events`: 3; `financial`: 9) | **0 violações (`[]`)** | 100% saneado; `PRAGMA foreign_keys=ON` por conexão (`app/database.py:15`) |
| Usuários (`users`) — Total | **268** | **277** (+9) | `ADMIN`: 1/0 · `SENSEI`: 13/3 · `INSTRUCTOR`: 1/0 · `STUDENT`: 68/191 (ativos/inativos) |
| Usuários sem `password_hash` | **106** total (**26 ativos**) | **2** total (**2 ativos**) | Ambos `STUDENT` ativos criados em `03/12/2026` (IDs `376`, `377`) |
| Dados médicos preenchidos (não-padrão) | 2 | **3** | `blood_type` / `health_insurance` / `medical_notes` |
| `birth_date` preenchidos | 229 (211 `DD/MM/YYYY` + 18 outros) | **236** (207 `DD/MM/YYYY` + 29 `YYYY-MM-DD`; 74 ativos) | Parser multi-formato agora cobre todos |
| `users.last_exam_date` preenchido | — | **1** usuário (`id=4`, `ADMIN`, `2023-06-12`, 0 `attendances`) | **0 alunos** têm `last_exam_date`, mas **51 alunos ativos** já têm `classes_db > total_attendances` |
| `dojos` | 11 | **11** | Sem alteração |
| `dojo_instructors` | N/A | **1** | `user_id=346` (`INSTRUCTOR`) → `dojo_id=8` (Dojo Ilha) |
| `class_schedules` | — | **5** (**3 regulares** / **2 extraordinárias**) | Extraordinárias: `2026-12-05` (ID `5`) e `2026-12-12` (ID `4`); horários fora de `HH:MM` (`"08"`, `"0930"`, `"0800"`) |
| `class_sessions` | 1.348 | **1.353** (+5) | **1.352 `REALIZADO`**, **1 `CANCELADO`**, 0 `PENDENTE`; apenas índice `ix_class_sessions_id` |
| `class_session_external_guests` | — | **1** | Visitante externo avulso |
| `attendances` | 3.275 | **3.285** (+10) | 135 usuários (9 alunos ativos) com `total_attendances > real` (3.205 registros sintéticos) |
| `events` | 3 | **4** (+1) | Todos `UPCOMING` (`event_presences=1`, `event_tasks=0`, `event_external_participants=0`); 3 eventos de out–nov/2026 seguem `UPCOMING` |
| `classifieds` | — | **1** (`APPROVED`) | 0 pendentes |
| `guest_approvals` | — | **3** (todos `APPROVED`) | 0 pendentes |
| `financial_transactions` — Total | **52** (`49 INCOME` + `3 DESPESA`) | **52** (`49 RECEITA` + `3 DESPESA`) | `INCOME → RECEITA` normalizado (`scripts/migrate_bloco2_db.py`) |
| ↳ `RECEITA` / `PAID` | 26 (como `INCOME`) — R$ 9.100,00 | **26 — R$ 9.100,00** | Somadas corretamente na v2.7.0 |
| ↳ `RECEITA` / `PENDING` | 23 (como `INCOME`) — R$ 8.050,00 | **23 — R$ 8.050,00** | Total receitas: **R$ 17.150,00** |
| ↳ `DESPESA` / `PAID` | 2 — R$ 1.550,00 | **2 — R$ 1.550,00** | Saldo realizado: **+R$ 7.550,00** |
| ↳ `DESPESA` / `PENDING` | 1 — R$ 480,00 | **1 — R$ 480,00** | Total despesas: **R$ 2.030,00** |
| `notifications` / `notification_reads` | N/A | **1** (`event_new:4`, `EVENT_NEW`, ativa) / **0** | 2 aulas extraordinárias futuras sem linha persistida em `notifications` |

### 6.2 Comparativo do Repositório Git

| Item do Repositório | `01/12/2026` (`v2.4.2`) | `04/12/2026` (`v2.7.0`) | Situação / Observação |
|---|---|---|---|
| Branch / HEAD auditado | `main` (`133bcb5`) | `main...origin/main` (`02bb1bf`) | 10 tags presentes (`v2.1.0` até `v2.7.0`) |
| Arquivos rastreados (`git ls-files`) | **152** | **89** (`-63`) | Limpeza expressiva de artefatos sensíveis e uploads |
| Arquivos sensíveis no HEAD (`.env`, `cookies.txt`, `*.db`, `*.xlsx`, `backups/`, `app/static/uploads/`) | `cookies.txt` (JWT ADMIN), 3 `.xlsx` reais, 87 arquivos em `uploads/` | **0 no HEAD** | Confirmar purga do histórico Git e rotação da `JWT_SECRET_KEY` |
| Working tree (`git status --short`) | Limpo no snapshot | `?? rioaiki.db-shm` e `?? rioaiki.db-wal` | Expostos por falta de `*.db-wal`/`*.db-shm` no `.gitignore` (risco P0 com `git add .`) |
| Binários legados rastreados | `.doc`, `.pdf`, 3 `.xlsx`, 87 uploads | 2 (`app/arquivos/Exames de Faixa Seimeikan.doc`, `originais/Roteiro de Deploy Dojocho.pdf`) | Avaliar remoção ou documentação explícita de uso |

---

## 7. PLANO DE AÇÃO PRIORIZADO (P0 / P1 / P2)

Executar estritamente em branches de trabalho (`fix/...` ou `feature/...` a partir da `main`), finalizando e validando cada bloco com `pytest` antes de iniciar o próximo (conforme `AGENTS.md`).

### 🔴 Bloco A — P0 (Bloqueadores Obrigatórios Antes de Produção Aberta)
1. **Eliminar Stored XSS em atributos `onclick="..."` e `innerHTML` remanescentes:**
   - Substituir todos os handlers inline `onclick="fn('{{ ... }}')"` em `page1_dashboard.html`, `page2_management.html`, `page3_schedule.html`, `page4_classifieds.html` e `page6_financial.html` por atributos `data-*` com *event delegation* (`addEventListener`) e `JSON`/escape seguro; aplicar `escapeHtml()` em `page1_dashboard.html:970, 1040-1052`; validar protocolo de `photo_url` (`/` ou `https://`) no backend (`management.py`, `classifieds.py`, `events.py`).
2. **Corrigir `deploy.sh` e unificar operação em `systemd`:**
   - Substituir `cp rioaiki.db` por execução de `scripts/backup_db.py` (backup online `sqlite3.backup()` + `PRAGMA quick_check` + rotação) e incluir backup de `app/static/uploads/`;
   - Migrar o restart no `deploy.sh` de `tmux` + `pkill` para `sudo systemctl restart dojocho` (com `scripts/dojocho.service` garantindo `ENVIRONMENT=production`, `--workers 1 --host 127.0.0.1 --proxy-headers`);
   - Corrigir o healthcheck para `curl -fsS` validando `db_status.valid == true`.
3. **Blindar `.gitignore` e `scripts/bump_version.py` contra vazamento WAL/SHM:**
   - Adicionar `*.db-wal`, `*.db-shm` e `.venv/` em `.gitignore`;
   - Substituir `git add .` em `scripts/bump_version.py:117` por staging explícito (`app/version.py`, `CHANGELOG.md` e arquivos declarados), adicionando verificação de branch, ausência de arquivos sensíveis e execução prévia de `pytest`.
4. **Validação operacional LGPD pós-higienização:**
   - Confirmar purga do histórico Git de `cookies.txt` e das 3 planilhas `.xlsx` e rotacionar `JWT_SECRET_KEY` no `.env` de produção.
   - *Critério de aceite do Bloco A:* novos testes `pytest` cobrindo payloads XSS (`'`, `\'`, `"><img ...>`) em `name`/`title`/`photo_url`, `git status` limpo com WAL ativo, e `deploy.sh` validado sem `cp` quente nem `tmux`.

### 🟠 Bloco B — P1 (Regras de Negócio, RBAC & Autenticação)
1. **Corrigir contagem consolidada pós-exame (`app/services/training_counts.py`):**
   - Filtrar `ClassSession.date > user.last_exam_date` e data de evento `> user.last_exam_date` quando `last_exam_date` existir (e revisar a regra `max(total_attendances, classes_db)`), definindo migração/saneamento de `last_exam_date` para os 51 alunos ativos afetados; adicionar testes de regressão cobrindo `approve_user_exam()` → contagem zerada.
2. **Sinalizar ou descontinuar histórico sintético de presenças (`app/routes/management.py:1097-1126`):**
   - Não misturar registros fabricados com presenças reais: expor contador de "saldo histórico migrado" separado (ou flag explícita `is_synthetic: true` distinta visualmente na UI).
3. **Corrigir `/api/dashboard/chart-data` e Chart.js:**
   - Restringir rota a perfis gerenciais (bloquear `STUDENT` ou restringir ao próprio escopo); validar formato `YYYY-MM` e janela máxima (retornando HTTP `400`); corrigir viés de sobrevivência e alunos sem `start_date`; resolver cores via `getComputedStyle(document.documentElement)` antes de instanciar o Chart.js.
4. **Fechar lacunas de RBAC e senha:**
   - Bloquear alteração de `new_password` por `INSTRUCTOR` em `update_user()` (`management.py:831-833`), exigir senha atual na auto-alteração e impor política mínima (`>= 8` caracteres);
   - Restringir `update`/`delete` e `author_id` em `app/routes/classifieds.py` ao autor ou `ADMIN` (mantendo moderação apenas em `/status`);
   - Validar escopo do dojo/sensei em `POST /api/guest-approvals/{id}/status` (`app/routes/schedule.py:760-775`);
   - Corrigir magic byte `.doc` em `app/utils.py:69` (`b"\xd0\xcf\x11\xe0"`).
5. **Endurecer recuperação de senha e primeiro acesso:**
   - Integrar envio real via SMTP (removendo `reset_token` do `logger.info` e usando `APP_BASE_URL` fixa em vez de `request.base_url`); aplicar rate limit em `/api/forgot-password` e `/api/reset-password`; exigir senha mínima `>= 8` chars; padronizar UTC aware removendo `datetime.utcnow()`; definir fluxo seguro de primeiro acesso para os 2 alunos ativos sem `password_hash` e novas contas.

### 🟠 Bloco C — P1 (Hardening Web, Sessão, LGPD & Empacotamento)
1. **Proteção Web e Sessão:**
   - Implementar proteção CSRF (double-submit cookie ou token sincronizado) nos formulários/requisições `POST` e migrar `/logout` para `POST`;
   - Adicionar cabeçalhos `Content-Security-Policy`, `Strict-Transport-Security` (sob HTTPS) e `Permissions-Policy` em `app/main.py`;
   - Tornar `_is_secure_cookie()` *fail-closed* (`True` fora de `development`/`dev`/`local`) e padronizar flags em `delete_cookie` (`app/main.py:256`);
   - Adicionar revogação/revalidação de sessão (`token_version` ou checagem de `User.is_active`/`role` no `auth_middleware`).
2. **Adequação LGPD:**
   - Colocar `blood_transfusion_approved` sob `can_view_health` (`page2_management.html:144, 333, 491`);
   - Substituir a frase *"Conformidade LGPD Garantida."* em `app/templates/base.html:201` por aviso factual de privacidade;
   - Evoluir `lgpd_consent` para consentimento versionado com timestamp (`lgpd_consent_at`, `lgpd_term_version`), ocultar ano de nascimento em `birth_date` na visão `STUDENT` e filtrar `window.ALL_USERS` em `/events` por perfil; criar trilha mínima de auditoria de leitura de dados de saúde.
3. **Empacotamento e Limpeza de Deploy:**
   - Fixar versões em `requirements.txt` (`==`) e criar `requirements-dev.txt` (`pytest`, `httpx`), recriando/alinhando a `.venv` local para eliminar o drift com o Python do sistema;
   - Remover ou arquivar com aviso explícito o arquivo obsoleto `Roteiro de Deploy Dojocho V2.md`.

### 🟡 Bloco D — P2 (Arquitetura, Performance, Banco & Documentação)
1. **Banco e Migrações:** Adotar **Alembic** substituindo `_ensure_*_schema` em `app/main.py`, incrementar `DB_SCHEMA_VERSION`, criar índices ausentes em `class_sessions`, adicionar `UniqueConstraint` em `attendances`/`event_presences`, migrar colunas monetárias para `Numeric(10, 2)`, validar `HH:MM` em horários e validar FKs opcionais antes de persistir.
2. **Performance e Refatoração:** Aplicar `@lru_cache` na leitura dos 3 `.txt` do Dashboard; eliminar queries N+1 (`events.py`, `management.py`, `dashboard.py`, `notifications.py`) com `joinedload`/paginação; centralizar `Jinja2Templates`, helper de upload e helpers de data/fuso; remover código morto (`app/security/decorators.py` ou adotá-lo de fato; variável `chart_data` em `dashboard.py:534-537`); modularizar templates acima de 1.000 linhas em parciais Jinja2 e arquivos `.js` dedicados; corrigir `parsed_dojo_filter` nos KPIs financeiros (`financial.py:213-229`) e endurecer `notification_reads`, `target_role` e `can_manage_event`.
3. **Documentação e Higiene de Testes:** Atualizar `DOCUMENTATION.md`, `USER_MANUAL.md`, `README.md`, `CHANGELOG.md` e `AGENTS.md` para a `v2.7.0` (alinhando padrão `DD/MM/AAAA` em `scripts/bump_version.py`); eliminar os 56 warnings de `cookies=` em `test_bloco2_financial_db.py` e `test_bloco3_schedule_crud.py` e isolar `tests/test_version.py` do `rioaiki.db` real.
