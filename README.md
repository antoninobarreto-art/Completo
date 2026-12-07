# RioAiki DOJOCHO (v2.7.4)

Sistema de Gerenciamento de Dojos, Praticantes, Frequência, Graduação, Eventos, Classificados e Financeiro do **Grupo RioAiki**.

## Stack Tecnológica

- **Backend:** FastAPI, SQLAlchemy, SQLite (`rioaiki.db` em modo WAL)
- **Frontend:** Jinja2 Templates, HTML5, CSS3, JavaScript Vanilla
- **Testes:** `pytest` (suíte automatizada em `tests/`)
- **Produção:** VM Linux (Google Cloud) com `tmux`, Uvicorn e Nginx

## Execução Local (Desenvolvimento)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

---

## Versionamento & Comissionamento

### 1. Publicação da Tag `v2.6.0` (Windows PowerShell)

Antes de enviar para produção, valide os testes, garanta que nenhum arquivo sensível (`.env`, `*.db`, `*.xlsx`, `app/static/uploads/`, `backups/`) esteja no staging, faça o merge para `main` e publique a tag:

```powershell
# 1. Conferir estado e rodar os testes
git status
python -m pytest

# 2. Commit na branch de trabalho e merge para main
git add .
git commit -m "release: v2.6.0 - ordenacao alfabetica, status de aulas, isolamento por perfil e deploy.sh"
git checkout main
git pull origin main
git merge --no-ff feature/schedule-session-status -m "merge: release v2.6.0"

# 3. Criar tag anotada e enviar para o repositório remoto
git tag -a v2.6.0 -m "Release v2.6.0"
git push origin main --tags
```

### 2. Comissionamento na VM Linux (Google Cloud)

Acesse a VM via SSH, navegue até o diretório do projeto e execute o script idempotente `deploy.sh`:

```bash
cd ~/Completo   # ou caminho onde o repositório está clonado
chmod +x deploy.sh   # necessário apenas na primeira execução
./deploy.sh
```

O script `deploy.sh` executa automaticamente em ordem:
1. Backup datado de `rioaiki.db` em `backups/rioaiki_YYYYMMDD_HHMMSS.db`.
2. Atualização do código e tags (`git pull origin main --tags`).
3. Ativação do ambiente virtual (`.venv` ou `venv`) e `pip install -r requirements.txt`.
4. Execução obrigatória de `python3 -m pytest` (abortando o deploy em caso de falha).
5. Reinício limpo do Uvicorn na sessão `tmux` (`dojocho`) e verificação HTTP via `curl -I http://127.0.0.1:8000`.

Para acompanhar os logs do servidor em tempo real após o deploy:

```bash
tmux attach -t dojocho
# Pressione Ctrl+B e depois D para desanexar sem parar o servidor
```
