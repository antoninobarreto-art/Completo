# Alterações do Bloco 2 — Financeiro e Integridade do Banco (P0)

- **Data:** 01/12/2026
- **Escopo:** Isolamento financeiro de Senseis, normalização `INCOME → RECEITA`, validação estrita de tipo financeiro, higienização de chaves estrangeiras e estabilidade do `rioaiki.db`, validação real de versão do schema e auto-seed seguro.

---

## 1. Arquivos Alterados e Criados

| Arquivo | Tipo | Resumo das Alterações |
|---|---|---|
| `app/routes/auth_routes.py` | Modificado | Inclusão de `"dojo_id": user.dojo_id` no payload do token JWT emitido no login (`login_submit()`). |
| `app/routes/financial.py` | Modificado | Isolamento estrito por `dojo_id` para `SENSEI` (leituras e mutações), validação estrita de `type` contra `{"RECEITA", "DESPESA"}`, validação de `status` (`{"PAID", "PENDING", "OVERDUE"}`), validação de `amount >= 0`, parsing seguro de IDs (`_parse_optional_int()`) e verificação de existência de `User`/`Dojo`. |
| `app/templates/page6_financial.html` | Modificado | Opção `Geral (Todos os Dojos)` nos modais de lançamento/edição exibida apenas para `ADMIN`. |
| `app/database.py` | Modificado | Configuração de `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL` e `PRAGMA busy_timeout=5000` em `set_sqlite_pragma()`. |
| `app/version.py` | Modificado | Correção de `validate_db_schema_version()` para retornar `"valid": current_user_version == DB_SCHEMA_VERSION` em vez de `True` fixo. |
| `app/main.py` | Modificado | Auto-seed (`app/seed.py`) condicionado apenas a ambiente de desenvolvimento (`ENVIRONMENT` em `{"development", "dev", "local"}` ou `ALLOW_AUTO_SEED=true`); fora de desenvolvimento cria somente as tabelas vazias (`Base.metadata.create_all`) e orienta execução manual (`python -m app.seed`). |
| `scripts/migrate_bloco2_db.py` | Criado | Script idempotente de migração/verificação do `rioaiki.db` com backup online automático prévio, normalização `INCOME → RECEITA`, saneamento de FKs órfãs, ajuste de `PRAGMA user_version = 1` e ativação de `WAL`. |
| `tests/test_bloco2_financial_db.py` | Criado | Suíte automatizada de 6 testes cobrindo JWT `dojo_id`, isolamento financeiro de Senseis, validação estrita de `type`, `validate_db_schema_version()`, pragmas do SQLite e auto-seed seguro (em banco temporário isolado). |

---

## 2. Detalhamento Técnico por Frente

### 2.1 Isolamento Financeiro de Senseis (`auth_routes.py`, `financial.py`, `page6_financial.html`)
- **`login_submit()` (`app/routes/auth_routes.py`):** passa a gravar `"dojo_id": user.dojo_id` no JWT.
- **Resolução de escopo (`app/routes/financial.py`):**
  - `get_sensei_allowed_dojo_ids(current_user, db)` reúne o `dojo_id` do JWT, o `User.dojo_id` no banco e todos os `Dojo.id` em que `Dojo.responsible_sensei_id == user_id`.
  - `can_sensei_access_transaction(tx, allowed_dojo_ids, db)` garante acesso apenas a transações pertencentes aos dojos permitidos ao Sensei (ou ao aluno pertencente aos seus dojos caso `tx.dojo_id` seja `None`), negando `dojo_id=None` institucional.
- **Leituras (`GET /financial`, `/financial/students`, `/financial/dojo`):**
  - Sensei com dojos associados enxerga apenas seus dojos, alunos ativos desses dojos e transações cujo `dojo_id` pertence a `allowed_dojo_ids`.
  - Sensei sem nenhum dojo associado opera em modo *fail-closed* (0 dojos, 0 alunos, 0 transações).
- **Mutações (HTTP `403` fora do escopo do Sensei):**
  - `POST /api/financial/create`: exige `d_id` (inferido de `student.dojo_id` quando enviado apenas `user_id`) e valida que aluno e `dojo_id` pertencem a `allowed_dojo_ids`.
  - `POST /api/financial/{id}/update`: valida acesso ao lançamento original e impede mover `dojo_id` ou `user_id` para fora de `allowed_dojo_ids`.
  - `POST /api/financial/{id}/toggle-status`: valida `can_sensei_access_transaction()`.
  - `POST /api/financial/{id}/delete`: valida `can_sensei_access_transaction()`.
  - `POST /api/financial/generate-monthly-fees`: rejeita com `403` se `dojo_id` alvo estiver fora de `allowed_dojo_ids`; quando `dojo_id="ALL"` ou omitido, restringe a geração aos alunos de `allowed_dojo_ids`.

### 2.2 Correção de Receitas Zeradas (`INCOME` vs `RECEITA`)
- **Validação estrita na API (`app/routes/financial.py`):**
  - `ALLOWED_TX_TYPES = {"RECEITA", "DESPESA"}` aplicado em `POST /api/financial/create` e `POST /api/financial/{id}/update` (valores inválidos como `"INCOME"` retornam HTTP `400`).
- **Normalização no banco `rioaiki.db` (`scripts/migrate_bloco2_db.py`):**
  - Backup online automático gerado e validado antes da execução: `backups/rioaiki_backup_pre_bloco2_2026-12-01_183110.db` (`PRAGMA quick_check == ok`).
  - Distribuição final de `financial_transactions` (52 registros preservados, 0 registros com `INCOME`):
    - `RECEITA` / `PAID`: **26** registros — **R$ 9.100,00**
    - `RECEITA` / `PENDING`: **23** registros — **R$ 8.050,00**
    - `DESPESA` / `PAID`: **2** registros — **R$ 1.550,00**
    - `DESPESA` / `PENDING`: **1** registro — **R$ 480,00**

### 2.3 Higienização e Estabilidade do Banco (`database.py`, `version.py`, `rioaiki.db`)
- **Conexão SQLite (`app/database.py`):**
  - `PRAGMA foreign_keys=ON`
  - `PRAGMA journal_mode=WAL`
  - `PRAGMA busy_timeout=5000`
- **Validação de versão (`app/version.py`):**
  - `validate_db_schema_version(db)` compara `PRAGMA user_version` com `DB_SCHEMA_VERSION` (`1`).
- **Estado final dos PRAGMAs em `rioaiki.db`:**
  - `PRAGMA quick_check`: `ok`
  - `PRAGMA user_version`: `1`
  - `PRAGMA journal_mode`: `wal`
  - `PRAGMA foreign_key_check`: `[]` (**0 violações**)

#### Os 12 registros com violação de FK higienizados (histórico preservado)

| Tabela | ID | Descrição / Título | Campo Ajustado | Valor Final |
|---|---:|---|---|---|
| `events` | `1` | `Evento Seguro` | `main_sensei_id` | `NULL` |
| `events` | `2` | `Exame Geral de Graduação Kyu & Dan` | `main_sensei_id` | `NULL` |
| `events` | `3` | `Gasshuku de Verão na Serra (Petrópolis)` | `main_sensei_id` | `NULL` |
| `financial_transactions` | `5` | `Aluguel de Tatame e Espaço - Botafogo` (`DESPESA`, `PAID`, R$ 1.200,00) | `dojo_id` | `NULL` |
| `financial_transactions` | `6` | `Manutenção Tatames e Limpeza Especializada - Tijuca` (`DESPESA`, `PAID`, R$ 350,00) | `dojo_id` | `NULL` |
| `financial_transactions` | `8` | `Aquisição de Armas de Treino (Bokken & Jo)` (`DESPESA`, `PENDING`, R$ 480,00) | `dojo_id` | `NULL` |
| `financial_transactions` | `26` | `Mensalidade 2026-08 - Danilo Barbosa Bolça` (`user_id=59`, `RECEITA`, `PAID`, R$ 350,00) | `dojo_id` | `NULL` |
| `financial_transactions` | `27` | `Mensalidade 2026-08 - Darla de Souza Honório dos Santos` (`user_id=60`, `RECEITA`, `PENDING`, R$ 350,00) | `dojo_id` | `NULL` |
| `financial_transactions` | `31` | `Mensalidade 2026-08 - Fabio Castro da Silva Marques` (`user_id=75`, `RECEITA`, `PAID`, R$ 350,00) | `dojo_id` | `7` (*Danketsu Dojo*) |
| `financial_transactions` | `37` | `Mensalidade 2026-08 - Gastão Luiz Videira Garcia Junior` (`user_id=96`, `RECEITA`, `PENDING`, R$ 350,00) | `dojo_id` | `NULL` |
| `financial_transactions` | `56` | `Mensalidade 2026-08 - Luiz Otavio de Abreu` (`user_id=158`, `RECEITA`, `PENDING`, R$ 350,00) | `dojo_id` | `22` (*Midori Dojo*) |
| `financial_transactions` | `64` | `Mensalidade 2026-08 - Maurício Alves de Barros Neto` (`user_id=185`, `RECEITA`, `PAID`, R$ 350,00) | `dojo_id` | `NULL` |

### 2.4 Auto-Seed Seguro (`app/main.py`)
- Quando `rioaiki.db` não existir:
  - Em desenvolvimento (`ENVIRONMENT` em `development`/`dev`/`local` ou `ALLOW_AUTO_SEED=true`): executa `init_db()` e `seed_data()`.
  - Em produção ou sem `ENVIRONMENT` definido: **não** executa `seed_data()` (evita criação automática das senhas padrão `admin123` / `123456`); apenas cria tabelas vazias via `Base.metadata.create_all(bind=engine)` e registra aviso no log.

---

## 3. Testes Executados e Aprovados

1. `python tests/test_version.py` — **4/4 aprovados**:
   - `test_version_info_structure`
   - `test_validate_db_schema_version`
   - `test_api_version_endpoint`
   - `test_bump_version_script_dry_run`

2. `python tests/test_bloco2_financial_db.py` (banco temporário isolado, sem alterar `rioaiki.db`) — **6/6 aprovados**:
   - `test_login_jwt_contains_dojo_id`
   - `test_sensei_financial_isolation_reads_and_mutations`
   - `test_strict_transaction_type_validation`
   - `test_validate_db_schema_version_real`
   - `test_database_engine_pragmas`
   - `test_safe_auto_seed_behavior`
