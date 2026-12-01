# 📕 CADERNO DE AUDITORIA COMPLETA & RECOMENDAÇÕES
## Sistema RioAiki DOJOCHO — Gestão de Dojos de Aikido

| | |
|---|---|
| **Data da Auditoria** | 01 de Dezembro de 2026 (`01/12/2026`) |
| **Versão do Sistema** | `2.4.2` (commit `133bcb5`, release `2026-08-21` — *Reorganizacao dos Cards do Dashboard e Padronizacao dos KPIs*) |
| **Tipo de Auditoria** | Análise estática do código-fonte e templates + Auditoria de repositório Git + Inspeção read-only do SQLite (`rioaiki.db`) + Execução da suíte de testes existente |
| **Classificação Geral** | 🔴 **4,3 / 10** — Adequado apenas para ambiente local/homologação controlada; **não está pronto para produção** sem correções P0 obrigatórias |
| **Base Analisada (`rioaiki.db`)** | 268 usuários (62 alunos ativos, 189 inativos; 13 senseis ativos, 3 inativos; 1 admin), 11 dojos, 1.348 sessões, 3.275 presenças, 52 lançamentos financeiros |

---

## 📋 SUMÁRIO

1. [Sumário Executivo e Notas por Domínio](#1-sumário-executivo-e-notas-por-domínio)
2. [Pontos Fortes (o que manter)](#2-pontos-fortes-o-que-manter)
3. [Achados Críticos (Bloqueadores de Produção — P0)](#3-achados-críticos-bloqueadores-de-produção--p0)
4. [Achados Altos e Médios (P1 — Correção Necessária)](#4-achados-altos-e-médios-p1--correção-necessária)
5. [Arquitetura, Performance, Testes e Deploy (P1/P2)](#5-arquitetura-performance-testes-e-deploy-p1p2)
6. [Inventário do Banco de Dados e Repositório Git](#6-inventário-do-banco-de-dados-e-repositório-git)
7. [Plano de Ação Priorizado (P0 / P1 / P2)](#7-plano-de-ação-priorizado-p0--p1--p2)

---

## 1. SUMÁRIO EXECUTIVO E NOTAS POR DOMÍNIO

O **DOJOCHO v2.4.2** é uma aplicação FastAPI + SQLAlchemy/SQLite + Jinja2 funcional, rica em recursos de domínio (gestão de dojos/praticantes, exames e faixas, agenda, eventos, classificados e financeiro) e com boa evolução visual (tema claro/escuro e responsividade mobile).

Comparado à auditoria anterior ([`AUDITORIA_COMPLETA_RECOMENDACOES_25072026.md`](./AUDITORIA_COMPLETA_RECOMENDACOES_25072026.md), v2.0), houve avanços estruturais relevantes (headers de segurança básicos, `PRAGMA foreign_keys=ON`, índices em chaves estrangeiras, `lifespan`, remoção do `initReloadLogout`, automação de SemVer). Contudo, **foram introduzidas vulnerabilidades críticas e bugs graves de negócio** — destacando-se escalação trivial de `STUDENT` para `ADMIN`, endpoint público de importação com execução externa, isolamento financeiro inoperante para Senseis, receitas contabilizadas como zero por divergência `INCOME` vs `RECEITA`, 12 violações de chave estrangeira no banco e dados reais de alunos expostos em planilhas no Git.

| Dimensão | Situação | Nota (0–10) | Resumo |
|---|---|---:|---|
| **Segurança & RBAC** | 🔴 Crítico | **3,5** | Escalação `STUDENT → ADMIN`, endpoint público `/api/import/faixa-preta`, CORS `["*"]` + credenciais, IDOR em presenças, DOM XSS via `innerHTML` |
| **Banco de Dados & Integridade** | 🔴 Crítico | **4,0** | 12 violações de FK reais, `INCOME` vs `RECEITA`, `user_version=0` sem validação real, 26 usuários ativos sem senha, sem WAL/Alembic |
| **LGPD & Repositório Git** | 🔴 Crítico | **3,5** | 3 planilhas reais de alunos/senseis + `cookies.txt` (JWT ADMIN) + 87 uploads rastreados no Git; dados médicos visíveis a Senseis; rodapé afirma conformidade garantida |
| **Regras de Negócio & Funcionalidade** | 🟠 Alto risco | **5,5** | Módulo financeiro zera receitas (`INCOME`), isolamento por dojo inoperante, agenda com datas hardcoded e status permanente, upload `.doc` quebrado, histórico fabricado |
| **Arquitetura & Qualidade de Código** | 🟡 Médio | **6,0** | Estrutura limpa por rotas, mas templates monolíticos (até 1.895 linhas), código duplicado, `decorators.py` sem uso, N+1 e leitura de disco por request |
| **Testes & Documentação** | 🔴 Insuficiente | **3,0** | Apenas 4 testes de versionamento (passando); zero testes de segurança/regras; `DOCUMENTATION.md` congelada na v2.1.0 |
| **Deploy & Operação** | 🟠 Alto risco | **4,5** | `backup_db.py` é sólido, mas `dojocho.service` tem erro de sintaxe (`[unit]`) + `--workers 4` em SQLite; roteiro de deploy usa `tmux`, `chmod 777` e apaga `uploads/` |

**Classificação Geral: `4,3 / 10` — Adequado para ambiente local/homologação controlada; requer correções P0 obrigatórias antes de publicar em produção (`dojocho.com.br`).**

---

## 2. PONTOS FORTES (O QUE MANTER)

- **Base de autenticação sólida:** hashing com `bcrypt` (custo 12) e `JWT_SECRET_KEY` obrigatória via `.env`/ambiente (`app/security/auth.py` linhas 25–49), cookie `HttpOnly` + `SameSite=Lax`, rate limiting em memória no login (`app/security/rate_limiter.py`) e bloqueio de usuários inativos com mensagem genérica (`app/routes/auth_routes.py` linhas 45–69).
- **SQL Injection prevenido:** consultas 100% via SQLAlchemy ORM parametrizado; autoescape Jinja2 ativo sem uso de `| safe` nos 9 templates analisados.
- **Upload centralizado com magic bytes** para imagens (`PNG`, `JPG`, `WEBP`) e PDF/DOCX em `app/utils.py` (linhas 40–110).
- **Backup online bem estruturado:** `scripts/backup_db.py` utiliza a API nativa `sqlite3.backup()`, valida `PRAGMA quick_check` e realiza rotação automática das cópias.
- **Melhorias reais desde a v2.0:** `PRAGMA foreign_keys=ON` (`app/database.py` linhas 12–16), índices em FKs (`app/models.py`), headers `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` e `Referrer-Policy` (`app/main.py` linhas 56–62), `lifespan` no FastAPI, remoção do `initReloadLogout` e automação de SemVer (`scripts/bump_version.py`).

---

## 3. ACHADOS CRÍTICOS (BLOQUEADORES DE PRODUÇÃO — P0)

### 3.1 Segurança & Controle de Acesso

1. **Escalação de Privilégio Crítica (`STUDENT → ADMIN`)** — `app/routes/management.py` (linhas 36–37 e 436–469)
   - `can_manage_student()` permite que qualquer usuário edite o próprio cadastro (`current_id == target_user.id`).
   - Em `update_user()`, a proteção verifica apenas `if current_user.get("role") == "SENSEI" and role == "ADMIN"`. Como **`STUDENT` não entra nesse `if`**, qualquer aluno pode enviar `POST /api/users/{seu_id}/update` com `role=ADMIN` e assumir controle total do sistema (além de alterar sua própria faixa, `total_attendances`, `ready_for_exam`, `is_active` e `dojo_id`).
   - Adicionalmente, um `SENSEI` consegue promover um usuário para `SENSEI`.

2. **Endpoint Público Perigoso `/api/import/faixa-preta`** — `app/main.py` (linhas 70 e 120–144)
   - Liberado sem autenticação em `PUBLIC_PREFIXES`, aceita `GET` e `POST` (acionável por simples visita/CSRF), injeta caminho hardcoded de máquina Windows (`C:/DOJOCHO/FinanceiroAntigravity`) em `sys.path`, executa módulo externo de importação e expõe exceções brutas (`str(e)`).

3. **Configuração Insegura de CORS com Credenciais** — `app/main.py` (linhas 47–53)
   - `allow_origins=["*"]` combinado com `allow_credentials=True` e `allow_methods=["*"]` expõe a aplicação a requisições cross-origin indevidas; deve restringir explicitamente à origem de produção (`https://dojocho.com.br`).

4. **Isolamento Financeiro de Senseis Completamente Inoperante** — `app/routes/financial.py` (linhas 37, 94–102, 232–422) e `app/routes/auth_routes.py` (linhas 73–80)
   - `financial.py` tenta isolar o Sensei via `current_user.get("dojo_id")`, mas **`dojo_id` nunca é incluído no payload do JWT** durante o login.
   - Resultado: `user_dojo_id` é sempre `None`, fazendo com que **todo Sensei visualize dados financeiros de todos os dojos e alunos da organização**.
   - As rotas de mutação (`/api/financial/create`, `update`, `toggle-status`, `delete`, `generate-monthly-fees`) também não validam se o lançamento pertence ao dojo do Sensei.

5. **Exposição de Dados Pessoais e JWT de Admin no Git (LGPD)** — `cookies.txt`, `originais/Alunos Dojoweb.xlsx`, `app/arquivos/Alunos.xlsx`, `DojoSenseiResponsavel.xlsx`
   - Embora `rioaiki.db` tenha sido removido do histórico, `git ls-files` confirma que seguem versionados no repositório:
     - As 3 planilhas `.xlsx` com dados reais de praticantes e senseis;
     - `cookies.txt` contendo um token JWT real de `admin@rioaiki.com.br` (`role: ADMIN`);
     - **87 arquivos em `app/static/uploads/`** (incluindo dezenas de arquivos de teste de 22–70 bytes).

6. **IDOR em Histórico de Presenças** — `app/routes/management.py` (linhas 586–595)
   - `GET /api/users/{user_id}/attendances` exige apenas estar autenticado; qualquer `STUDENT` pode consultar nome, foto, dojo, sensei, faixa e histórico de qualquer outro usuário.

7. **DOM XSS em Templates via `innerHTML`** — `app/templates/page2_management.html` (linhas 1702–1886) e `app/templates/page5_events.html` (linhas 594–793)
   - Campos vindos do banco (`userName`, `dojo_name`, `schedule_title`, `instructor_name`, `ep.name`, `val`) são concatenados diretamente em `innerHTML` sem sanitização ou escape HTML.

### 3.2 Banco de Dados & Regras de Negócio Críticas

8. **Receitas do Dojo Zeradas por Divergência `INCOME` vs `RECEITA`** — `app/routes/financial.py` (linhas 177–193) e `rioaiki.db`
   - No banco existem **52 lançamentos**: `49` com `type = 'INCOME'` (**R$ 9.100,00 pagos** + **R$ 8.050,00 pendentes**) e `3` com `type = 'DESPESA'` (R$ 1.550,00 pagos + R$ 480,00 pendentes).
   - O código soma apenas `t.type == "RECEITA"`. Com isso, a visão financeira do Dojo exibe **R$ 0,00 de receita bruta** e **prejuízo artificial de -R$ 1.550,00**.

9. **12 Violações Ativas de Integridade Referencial no Banco** — `rioaiki.db` e `app/routes/management.py` (linhas 318–362 e 501–525)
   - `PRAGMA foreign_key_check` retornou **12 registros órfãos**:
     - `events` (IDs `1, 2, 3`) apontando para `main_sensei_id` inexistente em `users`;
     - `financial_transactions` (IDs `5, 6, 8, 26, 27, 31, 37, 56, 64`) apontando para `dojo_id` inexistente em `dojos`.
   - `delete_user()` e `delete_dojo()` não tratam todas as FKs dependentes (`financial_transactions`, `events`, `event_presences`, `event_tasks`, `guest_approvals`, `class_schedules`/`class_sessions`), provocando erro 500 por `IntegrityError` com `PRAGMA foreign_keys=ON`.

10. **26 Usuários Ativos Sem Senha + Recuperação de Senha Simulada** — `rioaiki.db` e `app/routes/auth_routes.py` (linhas 117–121)
    - Dos 268 usuários no banco, **106 não possuem `password_hash`** (sendo **26 ativos**). Como `/api/forgot-password` apenas grava o link no log (expondo o token secreto em texto puro no `logger.info`!), esses usuários não conseguem entrar no sistema em produção.

---

## 4. ACHADOS ALTOS E MÉDIOS (P1 — CORREÇÃO NECESSÁRIA)

### Segurança, Sessão & LGPD
- **Cookie sem `Secure=True` em produção e sem `HSTS`/`CSP`** (`app/routes/auth_routes.py` linhas 83–90; `app/main.py` linhas 56–62): falta parametrizar `secure=True` quando `ENVIRONMENT=production` e adicionar CSP/HSTS.
- **Rate limiter incompatível com proxy reverso e ausente no `/api/forgot-password`** (`app/routes/auth_routes.py` linhas 43 e 100): atrás do Nginx sem `--proxy-headers`, `request.client.host` será sempre `127.0.0.1` — 5 tentativas erradas de um único usuário bloquearão o login de **todos** os usuários. Além disso, `/api/forgot-password` não possui rate limit.
- **Ausência de tokens CSRF** nos formulários `POST` (mitigação apenas parcial via `SameSite=Lax`, insuficiente para ações sensíveis ou `GET /logout`).
- **JWT não revogável** (logout apenas remove o cookie do navegador, mantendo o token válido por até 8h) e **auto-seed com senhas fracas** (`admin123` / `123456`) em `app/seed.py` (linhas 553–560) acionado automaticamente se `rioaiki.db` não existir (`app/main.py` linhas 30–33).
- **RBAC incompleto em outras rotas:**
  - `POST /api/users/{id}/approve-exam` (`app/routes/management.py` linhas 557–579): qualquer Sensei pode aprovar exame e zerar presenças de alunos de outro dojo (ou até de outro Sensei/Admin).
  - `POST /api/schedules/*` (`app/routes/schedule.py` linhas 107–161): qualquer Sensei pode criar/editar horários de qualquer dojo.
  - `POST /api/classifieds/{id}/update`, `delete` e `status` (`app/routes/classifieds.py` linhas 112–232): `status` não é validado contra whitelist e qualquer Sensei pode editar/excluir anúncio de outro autor.
- **Conformidade LGPD pendente:** dados sensíveis de saúde (`blood_type`, `health_insurance`, `medical_notes`, `blood_transfusion_approved`) seguem expostos no HTML para qualquer Sensei (`app/templates/page2_management.html`), `lgpd_consent` é um booleano sem data/versão do termo, e o rodapé ainda afirma *"Conformidade LGPD Garantida"* (`app/templates/base.html` linha 166).

### Bugs Funcionais & Regras de Negócio
- **Upload de `.doc` sempre falha (typo octal):** em `app/utils.py` (linha 69), o magic byte OLE2 está escrito como `b"\xd0\xcf\11\xe0"` (`\11` em octal = `0x09`), quando o correto é `b"\xd0\xcf\x11\xe0"` (`0x11`).
- **Agenda semanal com datas hardcoded e status incorreto** (`app/routes/schedule.py` linhas 46–74): cabeçalhos fixos `"20 - Segunda"` a `"26 - Domingo"`, status "Realizado" busca qualquer sessão histórica daquele `schedule_id` (sem filtrar pela semana atual), e o percentual divide presentes pelo total de alunos ativos de **todos os dojos**.
- **Edição de evento apaga progresso de tarefas e presença externa** (`app/routes/events.py` linhas 279–329): `update_event` deleta e recria todas as `EventTask` (zerando `is_completed`) e recria `EventExternalParticipant` sempre com `is_present=True` (ignorando `present_external_ids`).
- **Fabricação silenciosa de histórico de presenças** (`app/routes/management.py` linhas 638–666): quando `total_attendances` excede os registros reais em `attendances`, a API gera registros sintéticos (terça/quinta/sábado, dojo "RioAiki Copacabana", sensei "Carlos Wagner") como se fossem reais.
- **Aniversariantes do mês perdem registros** (`app/routes/dashboard.py` linhas 223–234): o filtro `LIKE '%/MM/%'` captura apenas `DD/MM/YYYY` (211 registros) e ignora os **18 usuários** com outros formatos no banco (como `YYYY-MM-DD`, ex.: `2000-01-01`, ou `DD/MM`).
- **Gráfico do Dashboard com bugs e risco de DoS** (`app/routes/dashboard.py` linhas 21–102; `app/templates/page1_dashboard.html` linhas 612–655):
  - Falta validação de intervalo/formato de `start_date`/`end_date` (intervalo grande trava o loop de meses; formato inválido retorna HTTP 500).
  - Curva de "alunos ativos" usa o `is_active` **atual** (viés de sobrevivência) e inclui alunos sem `start_date` em todos os meses passados.
  - No frontend, o Chart.js passa `'var(--text-main)'` e `'var(--text-muted)'` no `<canvas>`, mas o Canvas 2D não resolve variáveis CSS.
- **Bugs menores no Financeiro** (`app/routes/financial.py`): `last_payment` lê `paid_txs[0]` sem ordenação; `student_summaries` ignora `dojo_filter`; `user_id` string é comparado com coluna `Integer` (quebra em PostgreSQL); valores monetários usam `Float` em vez de `Numeric`.
- **Mistura `datetime.utcnow()` vs aware UTC** em `app/routes/auth_routes.py` (linhas 114, 139 e 176).
- **`validate_db_schema_version()` placebo** (`app/version.py` linhas 28–46): `PRAGMA user_version` no banco é `0` (enquanto `DB_SCHEMA_VERSION = 1`), mas a função retorna `"valid": True` fixo.
- **`create_user()` não trata e-mail duplicado** (`app/routes/management.py` linhas 178–179) — retorna HTTP 500 em vez de 400.

---

## 5. ARQUITETURA, PERFORMANCE, TESTES E DEPLOY (P1/P2)

### Arquitetura e Performance
- **Templates monolíticos:** `app/templates/page2_management.html` possui **1.895 linhas** e `app/templates/page6_financial.html` possui **1.341 linhas**, misturando HTML, CSS inline e JS extensivo.
- **Código morto / duplicado:** `app/security/decorators.py` (`requer_permissao`) não é importado nem utilizado em nenhuma rota; `Jinja2Templates` e a gravação de uploads se repetem em todos os arquivos de rota.
- **Performance:** `GET /` lê e faz parse regex de 3 arquivos `.txt` do disco a cada requisição (`app/routes/dashboard.py` linhas 128–214); `schedule.py` faz query N+1 em `matching_session.attendances`; `management.py`, `classifieds.py` e `events.py` executam `User.query.all()` sem paginação.
- **SQLite sem WAL e sem migrations:** `PRAGMA journal_mode` está em `delete` (recomendado `WAL` + `busy_timeout`), e não há Alembic para migrações de schema.

### Testes e Documentação
- **Cobertura mínima:** existe apenas `tests/test_version.py` (4 testes básicos — executados em `01/12/2026` e aprovados, com warning de depreciação do `httpx`/`TestClient`). Não há suíte automatizada cobrindo autenticação, RBAC, financeiro, gestão, agenda, eventos ou uploads.
- **Documentação desatualizada:** `DOCUMENTATION.md` ainda declara versão `2.1.0` e documenta endpoints inexistentes (`/api/login`, `/api/sessions/create`, `/api/attendances/register`), omitindo o módulo financeiro e o sistema de versionamento.

### Infraestrutura e Deploy
- **`scripts/dojocho.service` contém dois erros críticos:**
  1. Linha 1 usa `[unit]` em minúsculas — o `systemd` exige `[Unit]` (case-sensitive).
  2. Linha 8 usa `--workers 4` sobre SQLite (sem WAL) e `InMemoryRateLimiter` — causa contenção/locks no SQLite e divide o rate limiter entre 4 processos.
- **`originais/Roteiro_de_Deploy_Corrigido.md` possui riscos operacionais sérios:**
  - Não faz backup de `app/static/uploads/` antes do `rm -rf` da pasta antiga (**perda permanente das fotos enviadas em produção**).
  - Recomenda `chmod -R 777 app/static` (permissão world-writable em CSS/JS/uploads).
  - Executa via `tmux` manual (não reinicia com a VM) e usa `--host 0.0.0.0` sem `--proxy-headers` (atrás do Nginx deve ser `--host 127.0.0.1 --proxy-headers`).
  - Cria `.env` sem `chmod 600` e sem geração criptográfica (`openssl rand -hex 32`).
- **`requirements.txt`** utiliza `>=` em vez de versões fixadas (`==`), aumentando risco de quebra em deploys futuros.

---

## 6. INVENTÁRIO DO BANCO DE DADOS E REPOSITÓRIO GIT

Snapshot observado em `01/12/2026` (leitura somente-leitura):

| Item | Valor Observado |
|---|---|
| `PRAGMA quick_check` | `ok` |
| `PRAGMA user_version` | `0` (esperado: `1`) |
| `PRAGMA journal_mode` | `delete` |
| `PRAGMA foreign_key_check` | **12 violações** (`events`: 3; `financial_transactions`: 9) |
| Usuários (`users`) | **268** (`ADMIN`: 1 ativo; `SENSEI`: 13 ativos / 3 inativos; `STUDENT`: 62 ativos / 189 inativos) |
| Usuários sem senha | **106** no total (**26 ativos**) |
| Dados médicos preenchidos | 2 usuários com informações médicas não-padrão |
| Financeiro (`financial_transactions`) | **52** (`INCOME` `PAID`: 26 / R$ 9.100,00; `INCOME` `PENDING`: 23 / R$ 8.050,00; `DESPESA` `PAID`: 2 / R$ 1.550,00; `DESPESA` `PENDING`: 1 / R$ 480,00) |
| Arquivos rastreados no Git | **152** arquivos, incluindo `cookies.txt`, 3 `.xlsx`, 1 `.doc`, 1 `.pdf` e 87 arquivos em `app/static/uploads/` |

---

## 7. PLANO DE AÇÃO PRIORIZADO (P0 / P1 / P2)

### 🔴 P0 — Obrigatório antes de publicar em produção
1. **Corrigir escalação de privilégio em `update_user`** (`app/routes/management.py`): impedir alteração de `role`, `belt_rank`, `total_attendances`, `ready_for_exam`, `is_active` e `dojo_id` por `STUDENT`, e impedir `SENSEI` de alterar `role` para `SENSEI`/`ADMIN`.
2. **Remover `/api/import/faixa-preta`** de `PUBLIC_PREFIXES` e de `app/main.py` (ou restringir estritamente a `ADMIN` sem caminho hardcoded).
3. **Corrigir módulo financeiro:**
   - Incluir `dojo_id` no JWT (ou consultar `User.dojo_id` no banco) e validar escopo do dojo em todas as leituras e mutações em `app/routes/financial.py`.
   - Normalizar `type = 'INCOME'` → `'RECEITA'` no banco e validar estritamente `{"RECEITA", "DESPESA"}`.
4. **Higienizar `rioaiki.db`:** corrigir as 12 violações de FK, definir `PRAGMA user_version = 1`, ativar `PRAGMA journal_mode = WAL`, e definir fluxo seguro de senha inicial para os 26 usuários ativos sem senha (removendo auto-seed com `admin123` em produção).
5. **Limpar dados sensíveis do Git:** remover `cookies.txt`, as 3 planilhas `.xlsx` e `app/static/uploads/` do controle de versão (atualizar `.gitignore`, purgar histórico se necessário e rotacionar `JWT_SECRET_KEY`).
6. **Corrigir CORS** (`app/main.py`), **IDOR** em `/api/users/{id}/attendances` e **DOM XSS** nos `innerHTML` dos templates.
7. **Corrigir deploy:** ajustar `[Unit]` e `--workers 1 --host 127.0.0.1 --proxy-headers` em `scripts/dojocho.service`, atualizar `originais/Roteiro_de_Deploy_Corrigido.md` para preservar `app/static/uploads/`, remover `chmod 777` e habilitar `Secure=True` no cookie sob HTTPS.

### 🟠 P1 — Curto prazo (estabilidade, LGPD e confiabilidade)
1. **Corrigir bugs funcionais:** magic byte `.doc` (`\x11`), datas dinâmicas e escopo semanal na Agenda, preservação de `is_completed`/`is_present` na edição de eventos, filtro normalizado de `birth_date`, validação de datas no `/api/dashboard/chart-data`, cores resolvidas no Chart.js e limpeza de FKs ao excluir usuário/dojo.
2. **Segurança & LGPD:** rate limit em `/api/forgot-password`, envio real de e-mail SMTP (removendo o link do log), proteção CSRF, restrição de dados médicos (Art. 11 LGPD) e remoção da frase *"Conformidade LGPD Garantida"* do rodapé.
3. **Suíte de testes `pytest`:** cobrir autenticação, matriz RBAC (incluindo tentativas de escalação e IDOR), financeiro, uploads e integridade de banco.

### 🟡 P2 — Evolução e manutenibilidade
1. Adotar `requer_permissao` (`app/security/decorators.py`) uniformemente e centralizar `Jinja2Templates` + helper de salvamento de uploads.
2. Modularizar os templates monolíticos (`page2_management.html`, `page6_financial.html`), fazer cache em memória dos arquivos `.txt` de faixas e eliminar queries N+1.
3. Adotar **Alembic** para migrations, `Numeric` para valores monetários, fixar versões no `requirements.txt` e atualizar `DOCUMENTATION.md` para a v2.4.2.
