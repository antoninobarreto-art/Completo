# Alterações do Bloco 4 — Limpeza do Git, Cookie Seguro e Deploy (P0)

- **Data:** 01/12/2026
- **Escopo:** Higienização LGPD no rastreamento Git, flag `Secure` parametrizada para cookie de autenticação em produção, correção da unit `systemd` (`dojocho.service`), endurecimento do roteiro de deploy e testes automatizados de verificação.

---

## 1. Arquivos Alterados, Criados e Removidos

| Arquivo | Ação | Resumo das Alterações |
|---|---|---|
| `.gitignore` | Modificado | Adicionados `cookies.txt`, `*.xlsx` e `app/static/uploads/` (mantendo `*.db`, `.env` e `backups/`). |
| `cookies.txt` | Removido (`git rm -f`) | Apagado do repositório e do disco (continha JWT real de `ADMIN`). |
| `originais/Alunos Dojoweb.xlsx`, `app/arquivos/Alunos.xlsx`, `DojoSenseiResponsavel.xlsx` | Removidos do índice (`git rm --cached`) | Retirados do rastreamento do Git com preservação integral dos arquivos locais. |
| `app/static/uploads/` (87 arquivos) | Removido do índice (`git rm -r --cached`) | Retirado do rastreamento do Git com preservação integral das mídias locais. |
| `app/routes/auth_routes.py` | Modificado | Adicionado `_is_secure_cookie()` (`ENVIRONMENT=production`) aplicado em `set_cookie` (`/login`) e `delete_cookie` (`/login` e `/logout`), mantendo `secure=False` em desenvolvimento local HTTP. |
| `scripts/dojocho.service` | Modificado | Corrigido `[unit]` para `[Unit]`, incluídos `Environment="ENVIRONMENT=production"` e `EnvironmentFile=-/opt/dojocho/Completo/.env`, e ajustado Uvicorn para `--workers 1 --host 127.0.0.1 --port 8000 --proxy-headers`. |
| `originais/Roteiro_de_Deploy_Corrigido.md` | Modificado | Incluído backup/restauração obrigatória de `rioaiki.db` e `app/static/uploads/` antes de atualizar o código; removidos `chmod -R 777` e `tmux`; adotadas permissões `755`/`644`, criação de `.env` com `chmod 600` e `openssl rand -hex 32`, e gerenciamento via `systemd`. |
| `tests/test_bloco4_security_deploy.py` | Criado | Suíte com 6 testes automatizados cobrindo `Secure` no cookie (`production` vs `development`/unset), `logout`, `dojocho.service`, `.gitignore`/`cookies.txt` e regras de hardening do roteiro de deploy. |
| `Bloco4Alteracoes01122026.md` | Criado | Documento de resumo das alterações do Bloco 4. |

---

## 2. Detalhamento Técnico

### 2.1 Limpeza de Dados Sensíveis no Git (LGPD)
- `.gitignore` passou a bloquear explicitamente `cookies.txt`, `*.xlsx` e `app/static/uploads/`, além de `*.db`, `.env` e `backups/`.
- `git rm --cached` removeu do controle de versão as 3 planilhas (`originais/Alunos Dojoweb.xlsx`, `app/arquivos/Alunos.xlsx`, `DojoSenseiResponsavel.xlsx`) e os 87 arquivos em `app/static/uploads/`, mantendo todas as cópias locais no disco.
- `git rm -f cookies.txt` excluiu o arquivo do índice Git e do disco local.
- Verificação: `git ls-files cookies.txt "*.xlsx" "app/static/uploads" "*.db" "backups"` retornou saída vazia.

### 2.2 Cookie Seguro em Produção (`app/routes/auth_routes.py`)
- Criada a função auxiliar `_is_secure_cookie()`, que retorna `True` somente quando `os.getenv("ENVIRONMENT", "").strip().lower() == "production"`.
- `login_submit()` passa `secure=_is_secure_cookie()` no `response.set_cookie("access_token", ...)`, mantendo `httponly=True`, `samesite="lax"` e `path="/"`.
- `login_page()` e `logout()` também alinham `response.delete_cookie("access_token", ...)` com `httponly=True`, `secure=_is_secure_cookie()` e `samesite="lax"`.

### 2.3 Serviço `systemd` (`scripts/dojocho.service`)
- Corrigida a seção `[unit]` (linha 1) para `[Unit]`.
- Comando do Uvicorn alterado de `--host 0.0.0.0 --port 8000 --workers 4` para `--workers 1 --host 127.0.0.1 --port 8000 --proxy-headers`, evitando contenção/locks no SQLite e divisão do rate limiter em memória entre workers, além de processar `X-Forwarded-For`/`X-Forwarded-Proto` atrás do Nginx.
- Adicionados `Environment="ENVIRONMENT=production"` e `EnvironmentFile=-/opt/dojocho/Completo/.env`.

### 2.4 Roteiro de Deploy (`originais/Roteiro_de_Deploy_Corrigido.md`)
- Parada e inicialização migradas integralmente de `tmux` para `systemd` (`systemctl stop/enable/restart/status dojocho` com `scripts/dojocho.service`).
- Backup explícito de `rioaiki.db`, `app/static/uploads/` (compactado com `tar`) e `.env` antes de qualquer remoção ou atualização de código, seguido de restauração garantida.
- Remoção total de `chmod -R 777 app/static`, substituído por `chown` para o usuário de serviço e `chmod 755` em diretórios / `chmod 644` em arquivos.
- Geração do `.env` com `JWT_SECRET_KEY=$(openssl rand -hex 32)`, `ENVIRONMENT=production` e `chmod 600`.

---

## 3. Testes Executados e Aprovados

1. `python tests/test_bloco4_security_deploy.py` — **6/6 aprovados**:
   - `test_login_cookie_secure_in_production`
   - `test_login_cookie_not_secure_in_dev_and_unset`
   - `test_logout_delete_cookie_respects_production_secure_flag`
   - `test_systemd_service_configuration`
   - `test_gitignore_and_cookies_removed_from_disk`
   - `test_deploy_guide_hardening`
2. `python tests/test_bloco3_schedule_crud.py` — **6/6 aprovados** (regressão).
3. `python tests/test_bloco2_financial_db.py` — **6/6 aprovados** (regressão).
4. `python tests/test_version.py` — **4/4 aprovados** (regressão).

---

## 4. Nota Operacional Importante (Pré-Produção / GitHub)

- Como `cookies.txt` (contendo um JWT real de `ADMIN`) esteve versionado anteriormente no repositório, **recomenda-se rotacionar a `JWT_SECRET_KEY` em produção** usando `openssl rand -hex 32` no `.env` (conforme documentado em `originais/Roteiro_de_Deploy_Corrigido.md`), invalidando imediatamente qualquer token antigo.
- Caso o repositório já tenha histórico remoto exposto com dados sensíveis, avaliar também a limpeza do histórico Git (`git filter-repo` / BFG) antes ou após a rotação da chave.
- **Nenhuma alteração foi enviada ao GitHub (`commit`/`push` pendentes da validação final).**
