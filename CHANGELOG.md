# 📜 Changelog - DOJOCHO

Todas as alterações notáveis neste projeto serão documentadas neste arquivo.

O formato é baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.0.0/),
e este projeto adere ao [Semantic Versioning](https://semver.org/lang/pt-BR/).

## [2.7.5] - 07/12/2026

### Adicionado / Corrigido
- **Gestão (`/management`)**: Preservada a aba de origem (`senseis`, `students` ou `dojos`) ao excluir usuários, com suporte a `return_tab`/`tab`/`view` no backend (`app/routes/management.py`) e leitura automática do parâmetro na carga da página (`app/templates/page2_management.html`).
- **Scripts Operacionais**: Adicionado script idempotente `scripts/import_official_schedules.py` para importação da grade oficial semanal de horários regulares e `scripts/cleanup_test_dojos.py` para limpeza segura de dojôs residuais de teste.
- **Testes**: Adicionado `test_delete_sensei_preserves_senseis_tab_redirect` em `tests/test_management_sensei_flow.py`.

---

## [2.7.4] - 07/12/2026

### Melhorado / Corrigido
- **Chamada (`/schedule`)**: Removida a barra de busca e os botões em lote da lista principal de alunos do dojô (`Selecione os Alunos Presentes:`). Movida a busca rápida e adicionada a seleção múltipla (`<select multiple size="8">`) dentro do painel **"Adicionar Aluno Somente Nesta Aula"**, com suporte no backend (`single_class_guest_student_ids`) para inclusão de vários alunos convidados do RioAiki em lote.
- **Financeiro (`/financial`)**: Unificado o filtro `Situação:` para apenas 3 opções (`Todas as Situações`, `Em Dia (Adimplente)` e `Atrasado (Inadimplente)`), alinhado o backend (`status_filter=PENDING`) para retornar todos os alunos inadimplentes (`PENDING` e `OVERDUE`) e atualizado o badge da tabela de `PENDENTE` para **`INADIMPLENTE`**.
- **Testes**: Adicionada suíte `tests/test_ux_schedule_financial_v274.py` cobrindo seleção múltipla de convidados do RioAiki em `/schedule` e filtro/badge `INADIMPLENTE` em `/financial?view=students`.

---

## [2.7.3] - 07/12/2026

### Correções e Melhorias (UAT VM Linux)
- **Financeiro (`/financial`)**: Restrito o acesso à página e rotas de gestão financeira apenas a `ADMIN` e `SENSEI` responsável legal por pelo menos um dojô (`Dojo.responsible_sensei_id == user.id`), retornando `403` e ocultando a aba no menu para Senseis sem dojô sob responsabilidade.
- **Chamada (`/schedule`)**: Adicionado filtro de busca rápida e botões de seleção em lote (`Selecionar Visíveis` / `Limpar`) na lista de alunos do modal de aula, além do ajuste de rótulo para `-- Aluno do RioAiki --`.
- **Segurança (CSP)**: Adicionado `https://cdn.jsdelivr.net` à diretiva `connect-src` em `app/main.py` para permitir o carregamento de source maps do Chart.js.
- **Deploy (`deploy.sh`)**: Substituído `curl -fsSI` por `curl -fsS` no healthcheck final de `/api/version`.
- **Testes**: Adicionada suíte `tests/test_uat_vm_05122026.py` cobrindo CSP, restrição de acesso financeiro, visitante externo avulso e chamada em lote com CSRF.

---

## [2.7.2] - 04/12/2026

### Adicionado
- **Testes de Regressão de Parsing HTML/JSON, CSP YouTube e Tema Claro (`tests/test_security_xss_csrf_csp.py`)**: Adicionados testes automatizados com `HTMLParser` + `json.loads()` validando todos os atributos `data-*-payload` e `data-attendee-ids` renderizados em `/management`, `/schedule`, `/classifieds` e `/financial`, além de verificação de `frame-src` YouTube no CSP e atualização de cores do Chart.js no tema claro.

### Alterado / Refatorado
- **Atualização de Versão**: Versão oficial atualizada de `v2.7.1` para `v2.7.2` via `scripts/bump_version.py` (`app/version.py`), fallback em `app/templates/base.html`, `README.md` e `CHANGELOG.md`.

### Corrigido
- **Escape HTML em Atributos `data-*` com JSON (`page2_management.html`, `page3_schedule.html`, `page4_classifieds.html`, `page6_financial.html`)**: Aplicado `| tojson | forceescape` em todos os 9 atributos HTML `data-*-payload` e `data-attendee-ids`, eliminando o truncamento em `"{"` e restaurando a abertura de todos os modais de detalhes e edição.
- **CSP para Vídeos YouTube no Modal de Faixa (`app/main.py`)**: Adicionada diretiva `frame-src 'self' https://www.youtube.com https://www.youtube-nocookie.com;` na `Content-Security-Policy` para permitir a incorporação dos vídeos de programa de técnicas.
- **Contraste da Legenda do Chart.js no Tema Claro (`app/templates/page1_dashboard.html`, `app/static/js/app.js`)**: Leitura dinâmica das variáveis CSS em `document.body` (`getChartThemeColors()`) e atualização imediata do gráfico via `window.updateChartThemeColors()` ao alternar entre tema escuro e claro.

---

## [2.7.1] - 04/12/2026

### Adicionado
- **Caderno de Auditoria Completa (`AUDITORIA_COMPLETA_RECOMENDACOES_04122026.md`)**: Documentação consolidada da auditoria de segurança, operação, banco de dados e regras de negócio realizada sobre a `v2.7.0`.
- **Proteção CSRF, CSP e HSTS (`app/main.py`)**: Adicionados middleware/validação CSRF, cabeçalhos de segurança `Content-Security-Policy` e `Strict-Transport-Security` (em produção), e sanitização de URLs de fotos (`sanitize_photo_url` em `app/utils.py`).
- **Suítes de Testes de Auditoria e Segurança (`tests/test_prioridade_alta_auditoria.py`, `tests/test_security_xss_csrf_csp.py`)**: Adicionados 9 novos testes automatizados (totalizando 171 testes aprovados) cobrindo contagem pós-exame, hardening de recuperação de senha, deploy WAL, eliminação de Stored XSS, CSRF, CSP/HSTS e restrição de `new_password`.

### Alterado / Refatorado
- **Deploy Seguro com SQLite WAL (`deploy.sh`, `.gitignore`)**: Aprimorado o script de comissionamento `deploy.sh` para backup seguro compatível com SQLite em modo WAL e atualizadas as regras do `.gitignore` para ignorar artefatos auxiliares (`*.db-wal`, `*.db-shm`).
- **Atualização de Versão e Documentação**: Versão oficial atualizada de `v2.7.0` para `v2.7.1` via `scripts/bump_version.py` (`app/version.py`), fallback de templates em `app/templates/base.html`, `README.md` e `CHANGELOG.md`.

### Corrigido
- **Eliminação de Stored XSS em Templates (`app/static/js/app.js`, `page1_dashboard.html`, `page2_management.html`, `page3_schedule.html`, `page4_classifieds.html`, `page6_financial.html`)**: Substituídos handlers `onclick` com interpolação direta por atributos `data-*`, delegação de eventos e `createTextNode`, e aplicada sanitização de URLs de mídia em rotas de gestão, eventos e classificados.
- **Restrição de Redefinição de Senha e Rate Limiting (`app/routes/management.py`, `app/routes/auth_routes.py`, `app/templates/reset_password.html`, `app/security/rate_limiter.py`)**: Restringido o uso do campo `new_password` em atualizações administrativas e reforçado o fluxo de recuperação de senha com proteção contra abuso.
- **Contagem de Treinos Pós-Exame, Gráfico Chart.js e Magic Bytes (`app/services/training_counts.py`, `app/routes/dashboard.py`, `app/templates/page1_dashboard.html`, `app/utils.py`)**: Corrigida a apuração de treinos contabilizados após exame de graduação, resolvidas cores dinâmicas do gráfico no Painel e ajustada a detecção de assinatura binária de arquivos `.doc`.

---

## [2.7.0] - 04/12/2026

### Adicionado
- **Sprint 1 — Perfil Instrutor Multi-Dojo & RBAC Granular (`app/security/rbac.py`, `dojo_instructors`)**: Adicionado o papel `INSTRUCTOR` com vínculo multi-dojo via tabela `dojo_instructors`, controle centralizado de permissões (`can_manage_dojo`, `can_manage_event`, `can_moderate_events_and_classifieds`), colunas `created_by_user_id` e `dojo_id` em `events`, migração idempotente `_ensure_sprint1_schema` e suíte `tests/test_instructor_rbac.py`.
- **Sprint 2 — Aulas Extraordinárias, Eventos na Grade & Contagem Consolidada (`app/services/training_counts.py`, `/schedule`)**: Adicionado suporte a aulas isoladas/extraordinárias (`is_extraordinary`, `specific_date`, `description`) com migração idempotente `_ensure_sprint2_schema`, exibição integrada de eventos ativos na grade semanal `/schedule`, cálculo consolidado de treinos (aulas regulares + aulas extraordinárias + eventos confirmados) sincronizado em `/`, `/management` e `/api/users/{id}/attendances`, além da suíte `tests/test_sprint2_schedule_events.py`.
- **Sprint 3 — Notificações de Eventos & Alertas Inteligentes (`app/services/notifications.py`, `notifications`, `notification_reads`)**: Implementadas tabelas de notificações e controle individual de leitura por usuário (`_ensure_sprint3_schema`), geração imediata de alertas ao publicar eventos, lembretes de eventos nos próximos 7 dias com status `"Inscrito"` vs `"Confirmar presença"`, alertas operacionais filtrados por dojo para `ADMIN`/`SENSEI`/`INSTRUCTOR` (diários `PENDENTE` dos últimos 7 dias e alunos aptos a exame), endpoints `GET /api/notifications` e `POST /api/notifications/mark-read`, sino global no cabeçalho (`app/templates/base.html`), card **Alertas & Próximos Eventos** no Painel (`app/templates/page1_dashboard.html`) e suíte `tests/test_sprint3_notifications.py`.

### Alterado / Refatorado
- **Atualização de Versão e Documentação**: Versão oficial atualizada de `v2.6.0` para `v2.7.0` via `scripts/bump_version.py` (`app/version.py`), fallback de templates em `app/templates/base.html`, `README.md` e `CHANGELOG.md`.

### Corrigido
- **Isolamento de Alertas e Visão do Aluno**: Garantido que alertas operacionais de diários pendentes e alunos aptos a exame nunca sejam expostos ao perfil `STUDENT` nem vazem entre dojos de terceiros para `SENSEI`/`INSTRUCTOR`.

---

## [2.6.0] - 2026-12-03

### Adicionado
- **Status das Aulas e Diário de Sessão (`/schedule` e `/classes`)**: Adicionado controle de status da aula (`REALIZADO`, `CANCELADO`, `AGENDADO`), registro completo de diário de sessão e novos testes automatizados em `tests/test_schedule_session_diary.py`.
- **Modais Globais RioAiki DOJOCHO (`app/templates/base.html`)**: Implementados modais globais customizados (`dojochoConfirm` e `dojochoAlert`) substituindo diálogos nativos do navegador em confirmações e avisos.
- **Script de Comissionamento (`deploy.sh`) e Documentação (`README.md`)**: Adicionado script `deploy.sh` idempotente para VM Linux (Google Cloud com `tmux`, Uvicorn e Nginx) com backup automático de `rioaiki.db`, `git pull origin main --tags`, atualização de dependências, execução obrigatória de `pytest` e reinício limpo com validação HTTP; adicionado guia de **Versionamento & Comissionamento** no `README.md`.

### Alterado / Refatorado
- **Ordenação Alfabética e Filtro Padrão em `/management`**: Praticantes e senseis ordenados alfabeticamente por padrão, com filtro inicial configurado em **Ativos**.
- **Modal de Edição, Cancelamento e Presença em `/events`**: Aprimorado o modal de edição/cancelamento/lista de presença e ocultado o bloco/contagem de `CONFIRMADOS` para o perfil `STUDENT` (coberto por `tests/test_events_tasks_visibility.py`).
- **Isolamento por Perfil em `/classifieds` e `/finance`**: Reforçado o isolamento de visualização e ações conforme o perfil autenticado (`ADMIN`, `SENSEI`, `STUDENT`).
- **Sincronização Imediata do Seletor de `COLUNAS`**: Sincronização responsiva imediata dos grids dinâmicos (`applyResponsiveGridColumns` e `syncAllDynamicGrids`) ao alternar o seletor de colunas ou redimensionar a janela.
- **Atualização de Versão**: Versão atualizada para `2.6.0` em `app/version.py`, `app/main.py` (log de arranque e instância FastAPI), `app/templates/base.html` (`?v=2.6.0` e rodapé) e `README.md`.

### Corrigido
- **Tratamento de Imagens Órfãs (`/static/uploads/...`)**: Adicionado fallback via evento `onerror` nos templates para substituir automaticamente imagens ausentes (`404`) em `/static/uploads/events/` pela capa padrão de evento e avatares em `/static/uploads/photos/` pelo círculo de iniciais do usuário, eliminando ícones de imagem quebrada.

---

## [2.5.2] - 02/12/2026

### Adicionado
- **Bateria Completa de Testes de Auditoria (`tests/test_auditoria_completa.py` e `pytest.ini`)**: Adicionados 92 casos de teste automatizados em banco SQLite temporário isolado cobrindo segurança, RBAC, isolamento entre dojos, financeiro, agenda dinâmica, CRUD sem erro 500 e produção/Git; `pytest.ini` configurado para isolar a coleta em `tests/`.
- **Relatório de Validação (`RelatorioTestes02122026.md`)**: Registrado o resultado integral da suíte (114/114 testes aprovados).

### Corrigido
- **Hardening RBAC e Isolamento por Dojo (`app/routes/management.py` e `app/routes/schedule.py`)**: Bloqueio explícito (HTTP `403`) em tentativas de escalação de `role` por `STUDENT` em `update_user()`, restrição de criação/movimentação de alunos e aprovação de exames por `SENSEI` aos seus próprios dojos, e bloqueio de registro de chamada em horários de outro dojo em `create_session_attendance()`.
- **Proteção LGPD de Dados Médicos (`app/routes/management.py` e `app/templates/page2_management.html`)**: Aplicado `can_view_health()` para ocultar dados clínicos e contatos de emergência no HTML de gestão fora do escopo autorizado (`ADMIN`, próprio usuário ou `SENSEI` responsável).
- **Subprocesso em Testes (`tests/test_version.py`)**: Adicionado `stdin=subprocess.DEVNULL` em `test_bump_version_script_dry_run()` para evitar falha `WinError 50` no Windows.

---

## [2.5.1] - 01/12/2026

### Adicionado
- **Governança de Git e Rotina de Versionamento (`AGENTS.md`)**: Documentadas as regras obrigatórias de fluxo de trabalho em branches (`fix/...`, `feature/...`), proteção contra commit de arquivos sensíveis e o procedimento padronizado da Rotina de Versionamento (`patch`, `minor`, `major`).

---

## [2.5.0] - 2026-12-01

### Adicionado
- **Agenda Semanal Dinâmica (`America/Sao_Paulo`)**: Navegação real entre semanas (`?week_start=YYYY-MM-DD`) com atalho `Hoje`, cabeçalhos calculados dinamicamente e nova rota `POST /api/schedules/{schedule_id}/delete` com RBAC por dojo.
- **Migração e Higienização Idempotente do Banco (`scripts/migrate_bloco2_db.py`)**: Rotina com backup online automático prévio, normalização `INCOME → RECEITA`, saneamento de 12 violações de chave estrangeira, ajuste de `PRAGMA user_version = 1` e ativação do modo `WAL`.
- **Suíte de Testes Automatizados**: Adicionados `tests/test_bloco2_financial_db.py`, `tests/test_bloco3_schedule_crud.py` e `tests/test_bloco4_security_deploy.py` (18 novos testes em banco SQLite temporário isolado cobrindo segurança, financeiro, agenda/CRUD, cookie `Secure`, `systemd` e deploy).
- **Documentação de Auditoria e Resumos por Bloco**: Adicionados `AUDITORIA_COMPLETA_RECOMENDACOES_01122026.md`, `Bloco2Alteracoes-011226.md`, `Bloco3Alteracoes01122026.md` e `Bloco4Alteracoes01122026.md`.

### Alterado / Refatorado
- **Cookie Seguro em Produção (`app/routes/auth_routes.py`)**: Parametrizada a flag `secure=True` no cookie `access_token` quando `ENVIRONMENT=production` (HTTPS), mantendo `secure=False` em desenvolvimento local HTTP, aplicada em `/login` e `/logout`.
- **Serviço `systemd` (`scripts/dojocho.service`) e Roteiro de Deploy (`originais/Roteiro_de_Deploy_Corrigido.md`)**: Corrigida seção `[Unit]`, adicionado `ENVIRONMENT=production` e `EnvironmentFile`, ajustado Uvicorn para `--workers 1 --host 127.0.0.1 --port 8000 --proxy-headers`, substituído fluxo manual via `tmux` por `systemd`, incluído backup/restauração obrigatória de `rioaiki.db` e `app/static/uploads/`, permissões seguras `755`/`644` (removido `chmod 777`) e criação de `.env` com `chmod 600` e `openssl rand -hex 32`.
- **Higienização LGPD no Git (`.gitignore`)**: Ignorados `cookies.txt`, `*.xlsx` e `app/static/uploads/` (mantendo `*.db`, `.env` e `backups/`); planilhas e uploads removidos do rastreamento Git preservando arquivos locais; `cookies.txt` removido do repositório e do disco.
- **Auto-seed Seguro (`app/main.py`), SQLite WAL (`app/database.py`) e Validação de Schema (`app/version.py`)**: Auto-seed restrito a ambiente de desenvolvimento; habilitados `PRAGMA journal_mode=WAL`, `PRAGMA busy_timeout=5000` e `PRAGMA foreign_keys=ON`; `validate_db_schema_version()` passa a validar `PRAGMA user_version == DB_SCHEMA_VERSION`.

### Corrigido
- **Segurança Crítica & RBAC (Bloco 1)**: Bloqueada escalação de privilégio `STUDENT → ADMIN` em `update_user()`, removido endpoint público `/api/import/faixa-preta`, restringido CORS para origens explícitas, corrigido IDOR em `/api/users/{user_id}/attendances` e mitigado DOM XSS nos templates `page2_management.html` e `page5_events.html`.
- **Módulo Financeiro (Bloco 2)**: Incluído `dojo_id` no JWT, aplicado isolamento estrito por dojo para `SENSEI` em leituras e mutações, e normalizado `type` (`INCOME → RECEITA`) com validação estrita `{"RECEITA", "DESPESA"}` (corrigindo receitas zeradas).
- **Agenda, CRUD de Usuários/Dojos e Eventos (Bloco 3)**: Removidas datas hardcoded na agenda, escopo do status `Realizado` restrito à semana exibida, taxa de presença calculada sobre alunos ativos do dojo da turma, tratamento de e-mail duplicado retornando HTTP `400`, exclusão segura de usuários/dojos sob `PRAGMA foreign_keys=ON` (bloqueando exclusão quando houver histórico financeiro) e preservação de `is_completed`/`is_present` na edição de eventos.

---

## [2.4.2] - 2026-08-21

### Adicionado
- **Roteiro de Deploy para Google Cloud**: Adicionado o documento final de deploy (`originais/Roteiro_de_Deploy_Corrigido.md`) contendo os alertas de segurança para backup do SQLite (`rioaiki.db`) e geração de chave `.env`.

### Alterado / Refatorado
- **Layout Responsivo em 2 Colunas no Dashboard**: Re-organizados os cards de **Graduações & Cores de Faixas** e **Aniversariantes do Mês** para exibição horizontal lado a lado no `page1_dashboard.html`.
- **Padronização Visual dos KPIs de Alunos e Senseis**: Atualizados os rótulos e distintivos nas páginas de Gestão e Dashboard para exibir a contagem de ativos e totais de forma transparente (`62 Ativos / 251 Totais`).

### Corrigido
- **Consistência nos KPIs de Alunos**: Eliminada a divergência visual entre os cartões do Painel Geral e as abas da página de Gestão (`/management`).
- **Correção Ortográfica**: Ajustada a grafia de "Practicantes" para "Praticantes" na aba de alunos da Gestão.

---

## [2.4.1] - 2026-08-21

### Adicionado
- **Suporte a Eixos Duplos (Dual Y-Axis) no Gráfico do Dashboard**: Adicionada escala secundária dedicada no lado direito (em tom azul) para exibir a evolução de **Alunos Ativos** proporcionalmente à **Frequência Mensal**.
- **Plano de Rollout para Produção**: Elaborado plano de implantação oficial (`implementation_plan.md`) cobrindo sanitização de banco, configuração de variáveis de ambiente (`JWT_SECRET_KEY`), HTTPS e rotina de backup.

### Alterado / Refatorado
- **Cálculo da Métrica de Alunos Ativos**: Alterada a curva azul no gráfico do dashboard de "Alunos Únicos Presentes" para o "Total de Alunos Ativos Matriculados Acumulados" até aquele mês com base no `start_date`.

### Corrigido
- **Visibilidade da Legenda do Gráfico**: Corrigida a cor do texto da legenda no `page1_dashboard.html` que estava fixada em branco tornando-a invisível no tema claro do sistema.

---

## [2.4.0] - 2026-08-21

### Adicionado
- **Gráfico Dinâmico de Duas Curvas no Dashboard**: Implementada rota `/api/dashboard/chart-data` para exibir simultaneamente o número de **Alunos Únicos (Ativos)** e a **Frequência Mensal (Presenças Totais)**.
- **Filtros Interativos no Gráfico**: Adicionados seletores de Dojo, período (mês inicial e final) e checkboxes para alternar a exibição das métricas em tempo real via AJAX.
- **Importação e Reconciliação em Lote de Alunos**: Script de automação para importar e cruzar 266 registros de alunos da planilha `Alunos Dojoweb.xlsx`, cadastrando alunos novos e vinculando-os automaticamente aos seus Dojos e Senseis correspondentes.

### Alterado / Refatorado
- **Restrição de Permissões de Dojo para Senseis**: Bloqueada a edição e exclusão de Dojos para Senseis que não sejam o responsável legal daquele Dojo específico.
- **Remoção de Ícone de Ajuda do Gráfico**: Retirado o ícone de dúvida/tooltip estático do cabeçalho do gráfico.

### Corrigido
- **Correção da Flag de Alunos Ativos**: Ajustada a lógica de parsing da coluna de status para evitar falso-positivo com a string "Inativo" contendo o termo "ativo".

---

## [2.3.3] - 2026-08-20

### Adicionado
- 

### Alterado / Refatorado
- 

### Corrigido
- 

---

## [2.3.2] - 2026-08-20

### Adicionado
- 

### Alterado / Refatorado
- 

### Corrigido
- 

---

## [2.3.1] - 2026-08-20

### Adicionado
- 

### Alterado / Refatorado
- 

### Corrigido
- 

---

## [2.3.0] - 2026-08-13

### Adicionado
- **Botão de Sair na Interface Mobile**: Botão de logout (`/logout`) integrado no topo do cabeçalho móvel e como aba fixa na barra inferior de navegação.
- **Suporte a Tema Claro no Menu Inferior e Rodapé Mobile**: Estilização Glassmorphic clara, bordas e contraste de ícones adaptados para Tema Claro em smartphones.
- **Headers de Segurança HTTP**: Middleware global adicionando `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` e `Referrer-Policy`.

### Alterado / Refatorado
- **Integridade Referencial SQLite**: Adicionada execução automática de `PRAGMA foreign_keys=ON` em todas as conexões SQLAlchemy.
- **Indexação de Banco de Dados**: Adicionado `index=True` em todas as colunas de chave estrangeira (`ForeignKey`) do ORM para otimização de consultas.
- **Migração do Ciclo de Vida FastAPI**: Atualizada a inicialização do app para o padrão moderno `lifespan` com `@asynccontextmanager`.
- **Padronização de Logging & Timezone**: Substituído o uso de `print()` por `logging` estruturado e migrado `datetime.utcnow()` para `datetime.now(timezone.utc)`.
- **Remoção de Logout no Refresh**: Removida a rotina `initReloadLogout()` no frontend para evitar encerramento de sessão em atualizações de página (F5 / Ctrl+R).

---

## [2.2.1] - 2026-08-13

### Adicionado
- **Botão de Alternância de Tema Mobile**: Inserida a funcionalidade de alternância de Tema Claro/Escuro diretamente na Barra Inferior Mobile e no cabeçalho.

### Corrigido
- **Fidelidade Visual das Cores de Faixas**: Ajustado o estilo do botão da Faixa Amarela (`5º Kyu`) na tabela de graduações com `!important` e sobreposição de especificidade CSS no mobile.
- **Cache-Busting de Recursos Estáticos**: Inseridos parâmetros `?v=2.2.0` / `?v=2.2.1` no `style.css` e `app.js` para garantir atualização imediata nos navegadores móveis.

---

## [2.2.0] - 2026-08-13

### Adicionado
- **Navegação Responsiva Mobile (Bottom Bar)**: Barra inferior de acesso rápido com 5 abas principais para dispositivos móveis (`< 768px`).
- **Suporte Multi-Dispositivo Touch-First**: Reestruturação das tabelas para cards empilhados e ergonomia touch para botões/modais em smartphones e tablets.
- **Arquivos de Implantação GCP Cloud**: Criação do serviço `dojocho.service` (systemd) e guia de deployment `gcp_deploy_guide.md` para Máquina Virtual no Google Cloud Platform.

### Alterado
- **Atualização de Versão Centralizada**: Versão alterada de `2.1.0` para `2.2.0` no `version.py`, API `GET /api/version` e footer da UI.

---

## [2.1.0] - 2026-08-13

### Adicionado
- **Módulo Financeiro**: Gestão completa de mensalidades, taxas de exames de graduação e controle de adimplência/inadimplência.
- **Importador de Graduação (Faixa Preta)**: Script de importação em lote com suporte para Dan, registros diplomáticos e histórico de exames.
- **API de Versão**: Endpoint público `GET /api/version` fornecendo metadados e versão atualizada da aplicação.
- **Exibição de Versão na UI**: Badge identificador de versão (`v2.1.0`) visível no rodapé principal da interface web.

### Alterado
- **Documentação e Padrão de Arquitetura**: Atualização do `DOCUMENTATION.md` para refletir os novos modelos financeiro e de versão.

---

## [2.0.0] - 2026-07-01

### Adicionado
- Reformulação visual completa em **Glassmorphism Neon Dark Mode**.
- Sistema de Presença e Chamada Digital por Aula.
- Mural de Classificados do Dojo com fluxo de aprovação por Senseis/Admin.
- Gestão de Eventos, Exames de Faixa e checklist organizacional.
- Autenticação baseada em JWT com controle RBAC (ADMIN, SENSEI, STUDENT).

---

## [1.0.0] - 2026-01-10

### Adicionado
- Lançamento inicial da plataforma DOJOCHO para cadastro de dojos e praticantes de Aikido.
