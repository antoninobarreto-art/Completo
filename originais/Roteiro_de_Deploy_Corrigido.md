# Roteiro de Deploy: DOJOCHO (Produção Segura com systemd)

Este documento detalha o processo de atualização e publicação do **DOJOCHO** na VM de produção (Google Cloud), preservando o banco SQLite, os arquivos de mídia enviados pelos usuários e o proxy reverso Nginx com HTTPS.

> [!WARNING]
> **PONTOS CRÍTICOS DE ATENÇÃO DURANTE O DEPLOY:**
> 1. **Banco de Dados (`rioaiki.db`) e Mídia (`app/static/uploads/`)**: Faça backup de ambos **ANTES** de atualizar ou remover a pasta antiga. Sem isso, cadastros, presenças, histórico financeiro e fotos enviadas em produção serão perdidos permanentemente.
> 2. **Segurança (`.env` e `JWT_SECRET_KEY`)**: O sistema exige a variável `JWT_SECRET_KEY` (gerada criptograficamente com `openssl rand -hex 32`) e `ENVIRONMENT=production` no arquivo `.env` protegido com `chmod 600`. Em produção, `ENVIRONMENT=production` ativa `Secure=True` no cookie de autenticação (HTTPS) e desativa o auto-seed de desenvolvimento.
> 3. **Permissões Seguras**: **Nunca** utilize permissões abertas em `app/static`. Aplique propriedade do usuário do serviço e permissões `755` para diretórios e `644` para arquivos.
> 4. **Gerenciamento via `systemd`**: Utilize o serviço `dojocho.service` com `--workers 1 --host 127.0.0.1 --proxy-headers` para evitar locks no SQLite, unificar o rate limiter em memória e ler o IP real dos clientes atrás do Nginx.

---

## 1. Parar o Serviço em Execução (`systemd`)

Antes de realizar o backup final e atualizar o código, interrompa o serviço gerenciado pelo `systemd`:

```bash
sudo systemctl stop dojocho
```

Confirme que não há processo antigo ativo:

```bash
sudo systemctl status dojocho --no-pager
```

---

## 2. Backup Obrigatório de Produção (`rioaiki.db`, `app/static/uploads/` e `.env`)

> [!CAUTION]
> **Obrigatório:** Execute os backups abaixo **antes** de sobrescrever ou remover a pasta da versão anterior. Nunca apague `rioaiki.db` nem `app/static/uploads/`.

Defina os caminhos de trabalho (ajuste `/opt/dojocho/Completo` caso sua VM utilize outro diretório de instalação):

```bash
APP_DIR="/opt/dojocho/Completo"
BKP_DIR="$HOME/dojocho_backup_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BKP_DIR"
```

1. **Backup do banco de dados SQLite (`rioaiki.db`)**:
   ```bash
   cp -a "$APP_DIR/rioaiki.db" "$BKP_DIR/rioaiki.db"
   ```
   *(Se o serviço ainda estiver no ar antes da janela de manutenção, você também pode gerar uma cópia consistente com `python3 "$APP_DIR/scripts/backup_db.py"`.)*

2. **Backup completo da pasta de uploads (`app/static/uploads/`)**:
   ```bash
   if [ -d "$APP_DIR/app/static/uploads" ]; then
       tar -czf "$BKP_DIR/uploads_backup.tar.gz" -C "$APP_DIR/app/static" uploads
   fi
   ```

3. **Backup do `.env` existente (se houver)**:
   ```bash
   if [ -f "$APP_DIR/.env" ]; then
       cp -a "$APP_DIR/.env" "$BKP_DIR/.env"
       chmod 600 "$BKP_DIR/.env"
   fi
   ```

4. **Valide que os arquivos de backup foram gravados**:
   ```bash
   ls -lh "$BKP_DIR"
   ```

---

## 3. Atualizar o Código e Restaurar os Dados Preservados

### Opção A — Atualização via Git (Recomendada)

```bash
cd "$APP_DIR"
git fetch origin
git pull origin main
```

### Opção B — Atualização via Pacote `.zip`

Caso esteja substituindo o diretório por um novo pacote, remova a pasta antiga **somente após confirmar o Passo 2**:

```bash
cd /opt/dojocho
sudo rm -rf "$APP_DIR"
unzip ~/Completo-nova-versao.zip -d "$APP_DIR"
cd "$APP_DIR"
```

### Restaurar `rioaiki.db` e `app/static/uploads/`

```bash
cp -a "$BKP_DIR/rioaiki.db" "$APP_DIR/rioaiki.db"
mkdir -p "$APP_DIR/app/static/uploads/photos" \
         "$APP_DIR/app/static/uploads/classifieds" \
         "$APP_DIR/app/static/uploads/events" \
         "$APP_DIR/app/static/uploads/sessions"

if [ -f "$BKP_DIR/uploads_backup.tar.gz" ]; then
    tar -xzf "$BKP_DIR/uploads_backup.tar.gz" -C "$APP_DIR/app/static"
fi
```

---

## 4. Configurar Ambiente Virtual, `.env` Seguro e Permissões

1. **Criar/Atualizar Ambiente Virtual (`venv`)**:
   ```bash
   cd "$APP_DIR"
   python3 -m venv venv
   source venv/bin/activate
   pip install --upgrade pip
   pip install -r requirements.txt
   ```

2. **Configurar o `.env` com `chmod 600` e `JWT_SECRET_KEY` criptográfica**:
   - Caso já exista um `.env` válido no backup (`$BKP_DIR/.env`) e não seja necessário rotacionar a chave:
     ```bash
     cp -a "$BKP_DIR/.env" "$APP_DIR/.env"
     chmod 600 "$APP_DIR/.env"
     ```
   - Para **primeiro deploy** ou **rotação obrigatória da chave JWT**:
     ```bash
     cat <<EOF > "$APP_DIR/.env"
     JWT_SECRET_KEY=$(openssl rand -hex 32)
     ENVIRONMENT=production
     EOF
     chmod 600 "$APP_DIR/.env"
     ```
   > [!IMPORTANT]
   > Certifique-se de que `ENVIRONMENT=production` esteja presente no `.env` (ou na unit do `systemd`) para garantir cookie `Secure=True` em HTTPS e proteção contra auto-seed.

3. **Aplicar Propriedade e Permissões Seguras (`755` para pastas / `644` para arquivos)**:
   Substitua `ubuntu` pelo usuário configurado no `dojocho.service`:
   ```bash
   sudo chown -R ubuntu:ubuntu "$APP_DIR"
   find "$APP_DIR/app/static" -type d -exec chmod 755 {} +
   find "$APP_DIR/app/static" -type f -exec chmod 644 {} +
   chmod 600 "$APP_DIR/.env"
   ```

---

## 5. Configurar e Iniciar o Serviço via `systemd` (`dojocho.service`)

O arquivo `scripts/dojocho.service` já define:
- Seção `[Unit]` corrigida;
- `ENVIRONMENT=production` e leitura de `/opt/dojocho/Completo/.env`;
- Execução do Uvicorn com `--workers 1 --host 127.0.0.1 --port 8000 --proxy-headers` (compatível com SQLite + rate limiter em memória + cabeçalhos `X-Forwarded-*` do Nginx).

1. **Ajuste usuário, diretório ou porta (se necessário)**:
   Verifique se `User`, `WorkingDirectory` e `--port` (ex.: `8000` ou `8501`, conforme o `proxy_pass` do `/etc/nginx/sites-available/dojocho`) correspondem à VM:
   ```bash
   cat "$APP_DIR/scripts/dojocho.service"
   ```

2. **Instalar e ativar o serviço no `systemd`**:
   ```bash
   sudo cp "$APP_DIR/scripts/dojocho.service" /etc/systemd/system/dojocho.service
   sudo systemctl daemon-reload
   sudo systemctl enable dojocho
   sudo systemctl restart dojocho
   ```

3. **Validar inicialização e saúde da aplicação**:
   ```bash
   sudo systemctl status dojocho --no-pager
   journalctl -u dojocho -n 50 --no-pager
   curl -s http://127.0.0.1:8000/api/version
   ```
   *(Ajuste `8000` para a porta configurada no `dojocho.service` e no Nginx.)*

> [!NOTE]
> Com o DNS, Firewall e Nginx (HTTPS via Certbot) ativos e apontando para `127.0.0.1:<porta>`, o acesso via `https://dojocho.com.br` será restaurado automaticamente e o serviço subirá sozinho em caso de reinicialização da VM.
