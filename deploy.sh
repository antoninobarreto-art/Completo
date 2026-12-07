#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# RioAiki DOJOCHO - Script de Comissionamento e Deploy Idempotente (Linux/GCP)
# Uso: ./deploy.sh
# Nota: Para produção com reinício automático após reboot da VM, prefira o
#       supervisor systemd definido em scripts/dojocho.service.
# ==============================================================================

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

TMUX_SESSION="${TMUX_SESSION:-dojocho}"
APP_HOST="${APP_HOST:-127.0.0.1}"
APP_PORT="${APP_PORT:-8000}"

VENV_ACTIVATE=""
PYTHON_BIN="python3"
if [ -n "${VIRTUAL_ENV:-}" ] && [ -f "${VIRTUAL_ENV}/bin/activate" ]; then
    VENV_ACTIVATE="${VIRTUAL_ENV}/bin/activate"
    PYTHON_BIN="${VIRTUAL_ENV}/bin/python"
elif [ -f ".venv/bin/activate" ]; then
    VENV_ACTIVATE=".venv/bin/activate"
    PYTHON_BIN=".venv/bin/python"
elif [ -f "venv/bin/activate" ]; then
    VENV_ACTIVATE="venv/bin/activate"
    PYTHON_BIN="venv/bin/python"
fi

echo "============================================================"
echo " RioAiki DOJOCHO - Iniciando Deploy Seguro"
echo " Diretório: $APP_DIR"
echo "============================================================"

# 1. Backup online automático da base de dados rioaiki.db (seguro em modo WAL)
echo "[1/5] Realizando backup online da base de dados..."
mkdir -p backups
if [ -f "rioaiki.db" ]; then
    "$PYTHON_BIN" scripts/backup_db.py
else
    echo "      Aviso: rioaiki.db não encontrado no diretório atual (pulando backup)."
fi

# 2. Atualização do repositório e tags
echo "[2/5] Atualizando repositório e tags (git pull origin main --tags)..."
git pull origin main --tags

# 3. Ativação do ambiente virtual (se existir) e atualização de dependências
echo "[3/5] Verificando ambiente virtual e dependências..."
if [ -f ".venv/bin/activate" ]; then
    VENV_ACTIVATE=".venv/bin/activate"
    PYTHON_BIN=".venv/bin/python"
elif [ -f "venv/bin/activate" ]; then
    VENV_ACTIVATE="venv/bin/activate"
    PYTHON_BIN="venv/bin/python"
fi

if [ -n "$VENV_ACTIVATE" ]; then
    # shellcheck disable=SC1090
    source "$VENV_ACTIVATE"
    echo "      Ambiente virtual ativado: $VENV_ACTIVATE"
    pip install -r requirements.txt
else
    echo "      Nenhum ambiente virtual (.venv/venv) encontrado; usando Python do sistema."
    if [ -f "requirements.txt" ]; then
        python3 -m pip install -r requirements.txt
    fi
fi

# 4. Execução obrigatória da suíte de testes (aborta se falhar)
echo "[4/5] Executando suíte de testes ($PYTHON_BIN -m pytest)..."
"$PYTHON_BIN" -m pytest
echo "      Todos os testes passaram!"

# 5. Reinício limpo do servidor Uvicorn na sessão tmux e verificação HTTP
echo "[5/5] Reiniciando servidor Uvicorn na sessão tmux '${TMUX_SESSION}'..."
mkdir -p app/static/uploads/photos app/static/uploads/events app/static/uploads/classifieds app/static/uploads/sessions

if tmux has-session -t "$TMUX_SESSION" 2>/dev/null; then
    tmux kill-session -t "$TMUX_SESSION"
    sleep 1
fi

# Garante que não haja processo Uvicorn órfão segurando a porta
pkill -f "uvicorn app.main:app" 2>/dev/null || true
sleep 1

TARGET_ENV="${ENVIRONMENT:-production}"
if [ -n "$VENV_ACTIVATE" ]; then
    START_CMD="cd '$APP_DIR' && source '$VENV_ACTIVATE' && export ENVIRONMENT='$TARGET_ENV' && exec python3 -m uvicorn app.main:app --host $APP_HOST --port $APP_PORT --workers 1 --proxy-headers"
else
    START_CMD="cd '$APP_DIR' && export ENVIRONMENT='$TARGET_ENV' && exec python3 -m uvicorn app.main:app --host $APP_HOST --port $APP_PORT --workers 1 --proxy-headers"
fi

tmux new-session -d -s "$TMUX_SESSION" "bash -lc \"$START_CMD\""

echo "      Aguardando inicialização do Uvicorn em http://${APP_HOST}:${APP_PORT}..."
READY=0
for i in $(seq 1 15); do
    if curl -fsS -o /dev/null "http://${APP_HOST}:${APP_PORT}/api/version"; then
        READY=1
        break
    fi
    sleep 1
done

if [ "$READY" -ne 1 ]; then
    echo "ERRO: O servidor não respondeu com sucesso em http://${APP_HOST}:${APP_PORT}/api/version após 15s."
    echo "Verifique os logs com: tmux attach -t ${TMUX_SESSION}"
    exit 1
fi

echo "      Verificação HTTP:"
curl -fsS "http://${APP_HOST}:${APP_PORT}/api/version"
echo ""
echo "============================================================"
echo " Deploy concluído com sucesso! Sessão tmux: ${TMUX_SESSION}"
echo "============================================================"
