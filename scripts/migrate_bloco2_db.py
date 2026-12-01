# -*- coding: utf-8 -*-
"""
Migração Bloco 2 (P0) — Higienização financeira e integridade referencial de rioaiki.db.

Ações executadas de forma idempotente e segura:
1. Gera backup online automático antes de qualquer alteração e valida com PRAGMA quick_check.
2. Exibe diagnóstico pré-migração (PRAGMAs, distribuição de financial_transactions e violações de FK).
3. Em transação única:
   - Normaliza financial_transactions.type = 'INCOME' para 'RECEITA'.
   - Corrige events.main_sensei_id órfãos (ajustando para NULL).
   - Corrige financial_transactions.dojo_id órfãos (vinculando ao dojo do usuário/sensei quando único ou NULL).
   - Define PRAGMA user_version = 1.
4. Ativa PRAGMA journal_mode = WAL fora da transação.
5. Confirma PRAGMA foreign_key_check vazio, quick_check ok, user_version = 1 e journal_mode = wal.
"""

import datetime
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = Path(os.environ.get("RIOAIKI_DB_PATH", ROOT / "rioaiki.db"))
DEFAULT_BACKUP_DIR = Path(os.environ.get("RIOAIKI_BACKUP_DIR", ROOT / "backups"))


def create_online_backup(db_path: Path, backup_dir: Path) -> Path:
    """Cria backup online consistente via sqlite3.backup() e valida com PRAGMA quick_check."""
    if not db_path.exists():
        raise FileNotFoundError(f"Banco de dados não encontrado em: {db_path}")

    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    backup_path = backup_dir / f"rioaiki_backup_pre_bloco2_{stamp}.db"

    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(backup_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    chk = sqlite3.connect(str(backup_path))
    try:
        quick = chk.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        chk.close()

    if quick != "ok":
        backup_path.unlink(missing_ok=True)
        raise RuntimeError(f"Backup falhou na verificação de integridade (quick_check={quick}).")

    return backup_path


def migrate_database(db_path: Path = DEFAULT_DB_PATH, backup_dir: Path = DEFAULT_BACKUP_DIR) -> dict:
    """Executa backup + migração idempotente do Bloco 2 e retorna resumo da execução."""
    backup_path = create_online_backup(db_path, backup_dir)
    print(f"[BACKUP] Criado e validado com sucesso: {backup_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        pre_user_version = cur.execute("PRAGMA user_version").fetchone()[0]
        pre_journal_mode = cur.execute("PRAGMA journal_mode").fetchone()[0]
        pre_fks = [tuple(r) for r in cur.execute("PRAGMA foreign_key_check").fetchall()]
        pre_tx_dist = [
            tuple(r)
            for r in cur.execute(
                "SELECT type, status, COUNT(*), COALESCE(SUM(amount), 0) "
                "FROM financial_transactions GROUP BY type, status ORDER BY type, status"
            ).fetchall()
        ]

        print("\n=== DIAGNÓSTICO PRÉ-MIGRAÇÃO ===")
        print(f"PRAGMA user_version: {pre_user_version}")
        print(f"PRAGMA journal_mode: {pre_journal_mode}")
        print(f"PRAGMA foreign_key_check ({len(pre_fks)} violações): {pre_fks}")
        print(f"Distribuição financial_transactions: {pre_tx_dist}")

        orphan_events = [
            dict(r)
            for r in cur.execute(
                "SELECT id, title, main_sensei_id, status FROM events "
                "WHERE main_sensei_id IS NOT NULL AND main_sensei_id NOT IN (SELECT id FROM users) "
                "ORDER BY id"
            ).fetchall()
        ]
        orphan_txs = [
            dict(r)
            for r in cur.execute(
                "SELECT id, description, amount, type, dojo_id, user_id, status "
                "FROM financial_transactions "
                "WHERE dojo_id IS NOT NULL AND dojo_id NOT IN (SELECT id FROM dojos) "
                "ORDER BY id"
            ).fetchall()
        ]

        print(f"\nRegistros órfãos em events ({len(orphan_events)}):")
        for ev in orphan_events:
            print(f"  {ev}")
        print(f"\nRegistros órfãos em financial_transactions ({len(orphan_txs)}):")
        for tx in orphan_txs:
            print(f"  {tx}")

        # Iniciar transação atômica para correções de dados e user_version
        conn.execute("BEGIN IMMEDIATE")
        try:
            # 1. Normalizar INCOME -> RECEITA
            cur.execute("UPDATE financial_transactions SET type = 'RECEITA' WHERE type = 'INCOME'")
            normalized_income_count = cur.rowcount

            # 2. Corrigir events.main_sensei_id órfãos -> NULL
            fixed_events = []
            for ev in orphan_events:
                cur.execute("UPDATE events SET main_sensei_id = NULL WHERE id = ?", (ev["id"],))
                fixed_events.append(
                    {
                        "table": "events",
                        "id": ev["id"],
                        "old_main_sensei_id": ev["main_sensei_id"],
                        "new_main_sensei_id": None,
                        "reason": "main_sensei_id inexistente em users -> NULL",
                    }
                )

            # 3. Corrigir financial_transactions.dojo_id órfãos sem perder histórico
            valid_dojo_ids = {
                row[0] for row in cur.execute("SELECT id FROM dojos").fetchall()
            }
            fixed_txs = []
            for tx in orphan_txs:
                new_dojo_id = None
                reason = "sem user_id correspondente -> NULL"

                if tx["user_id"] is not None:
                    user_row = cur.execute(
                        "SELECT id, name, dojo_id FROM users WHERE id = ?", (tx["user_id"],)
                    ).fetchone()
                    if user_row:
                        if user_row["dojo_id"] in valid_dojo_ids:
                            new_dojo_id = user_row["dojo_id"]
                            reason = f"vinculado ao User.dojo_id={new_dojo_id} ({user_row['name']})"
                        else:
                            resp_dojos = [
                                r[0]
                                for r in cur.execute(
                                    "SELECT id FROM dojos WHERE responsible_sensei_id = ? ORDER BY id",
                                    (user_row["id"],),
                                ).fetchall()
                            ]
                            if len(resp_dojos) == 1:
                                new_dojo_id = resp_dojos[0]
                                reason = (
                                    f"vinculado ao dojo responsável único={new_dojo_id} "
                                    f"({user_row['name']})"
                                )
                            else:
                                new_dojo_id = None
                                reason = (
                                    f"usuário ({user_row['name']}) sem dojo único válido -> NULL"
                                )
                    else:
                        new_dojo_id = None
                        reason = f"user_id={tx['user_id']} inexistente em users -> NULL"

                cur.execute(
                    "UPDATE financial_transactions SET dojo_id = ? WHERE id = ?",
                    (new_dojo_id, tx["id"]),
                )
                fixed_txs.append(
                    {
                        "table": "financial_transactions",
                        "id": tx["id"],
                        "old_dojo_id": tx["dojo_id"],
                        "new_dojo_id": new_dojo_id,
                        "reason": reason,
                    }
                )

            # 4. Atualizar PRAGMA user_version = 1
            cur.execute("PRAGMA user_version = 1")
            conn.commit()
        except Exception:
            conn.rollback()
            raise

        # 5. Ativar WAL fora da transação aberta
        post_journal_mode = cur.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        cur.execute("PRAGMA busy_timeout = 5000")

        # 6. Verificações pós-migração
        post_user_version = cur.execute("PRAGMA user_version").fetchone()[0]
        post_quick_check = cur.execute("PRAGMA quick_check").fetchone()[0]
        post_fks = [tuple(r) for r in cur.execute("PRAGMA foreign_key_check").fetchall()]
        post_tx_dist = [
            tuple(r)
            for r in cur.execute(
                "SELECT type, status, COUNT(*), COALESCE(SUM(amount), 0) "
                "FROM financial_transactions GROUP BY type, status ORDER BY type, status"
            ).fetchall()
        ]

        print("\n=== RESUMO PÓS-MIGRAÇÃO ===")
        print(f"Registros 'INCOME' convertidos para 'RECEITA': {normalized_income_count}")
        print(f"Correções em events ({len(fixed_events)}):")
        for item in fixed_events:
            print(f"  {item}")
        print(f"Correções em financial_transactions ({len(fixed_txs)}):")
        for item in fixed_txs:
            print(f"  {item}")
        print(f"PRAGMA quick_check: {post_quick_check}")
        print(f"PRAGMA user_version: {post_user_version}")
        print(f"PRAGMA journal_mode: {post_journal_mode}")
        print(f"PRAGMA foreign_key_check ({len(post_fks)} violações): {post_fks}")
        print(f"Distribuição financial_transactions: {post_tx_dist}")

        if post_quick_check != "ok":
            raise RuntimeError(f"quick_check pós-migração inválido: {post_quick_check}")
        if post_fks:
            raise RuntimeError(f"Ainda existem violações de FK: {post_fks}")
        if post_user_version != 1:
            raise RuntimeError(f"PRAGMA user_version esperado 1, obtido {post_user_version}")

        return {
            "backup_path": str(backup_path),
            "normalized_income_count": normalized_income_count,
            "fixed_events": fixed_events,
            "fixed_txs": fixed_txs,
            "post_fks": post_fks,
            "post_user_version": post_user_version,
            "post_journal_mode": post_journal_mode,
            "post_tx_dist": post_tx_dist,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        migrate_database()
    except Exception as exc:
        print(f"[ERRO] Migração abortada: {exc}", file=sys.stderr)
        sys.exit(1)
