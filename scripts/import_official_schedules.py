"""Importa a grade oficial semanal de 22 horários regulares do Grupo RioAiki.

Uso:
    python scripts/import_official_schedules.py
"""

from __future__ import annotations

import logging
import sys
import unicodedata
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.database import SessionLocal
from app.models import ClassSchedule, Dojo, User

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger("import_official_schedules")

OFFICIAL_SCHEDULES = [
    # Segunda-feira (day_of_week = 0 / "Segunda")
    {"weekday": "Segunda", "start_time": "07:00", "end_time": "08:15", "dojo": "Hontai Dojo", "sensei": "Aladar Molnar"},
    {"weekday": "Segunda", "start_time": "14:00", "end_time": "15:30", "dojo": "Midori Dojo Cefet Itaguaí", "sensei": "Gastão Luiz Videira Garcia Junior"},
    {"weekday": "Segunda", "start_time": "19:00", "end_time": "20:30", "dojo": "Kurama Dera Dojo", "sensei": "Antonino Barreto"},
    {"weekday": "Segunda", "start_time": "19:00", "end_time": "20:30", "dojo": "Daiki Dojo Méier", "sensei": "Marcos Alvaredo"},
    # Terça-feira (day_of_week = 1 / "Terça")
    {"weekday": "Terça", "start_time": "14:00", "end_time": "15:30", "dojo": "Midori Dojo Cefet Itaguaí", "sensei": "Gastão Luiz Videira Garcia Junior"},
    {"weekday": "Terça", "start_time": "19:00", "end_time": "20:00", "dojo": "Ninjakan noite", "sensei": "Antonino Barreto"},
    {"weekday": "Terça", "start_time": "19:00", "end_time": "22:00", "dojo": "Daiki Dojo Teresópolis", "sensei": "Marcos Alvaredo"},
    {"weekday": "Terça", "start_time": "20:00", "end_time": "22:00", "dojo": "Dojo Ilha", "sensei": "Mario Sergio Felix de Oliveira"},
    {"weekday": "Terça", "start_time": "20:00", "end_time": "21:15", "dojo": "Danketsu Dojo", "sensei": "Fabio Castro da Silva Marques"},
    # Quarta-feira (day_of_week = 2 / "Quarta")
    {"weekday": "Quarta", "start_time": "07:00", "end_time": "08:15", "dojo": "Hontai Dojo", "sensei": "Aladar Molnar"},
    {"weekday": "Quarta", "start_time": "19:00", "end_time": "20:30", "dojo": "Daiki Dojo Méier", "sensei": "Marcos Alvaredo"},
    {"weekday": "Quarta", "start_time": "19:00", "end_time": "20:30", "dojo": "Kurama Dera Dojo", "sensei": "Antonino Barreto"},
    {"weekday": "Quarta", "start_time": "20:10", "end_time": "21:40", "dojo": "Midori Dojo Cefet Itaguaí", "sensei": "Gastão Luiz Videira Garcia Junior"},
    # Quinta-feira (day_of_week = 3 / "Quinta")
    {"weekday": "Quinta", "start_time": "14:00", "end_time": "15:30", "dojo": "Midori Dojo Cefet Itaguaí", "sensei": "Gastão Luiz Videira Garcia Junior"},
    {"weekday": "Quinta", "start_time": "19:00", "end_time": "22:00", "dojo": "Daiki Dojo Teresópolis", "sensei": "Marcos Alvaredo"},
    {"weekday": "Quinta", "start_time": "20:00", "end_time": "22:00", "dojo": "Dojo Ilha", "sensei": "Mario Sergio Felix de Oliveira"},
    {"weekday": "Quinta", "start_time": "20:00", "end_time": "21:15", "dojo": "Danketsu Dojo", "sensei": "Fabio Castro da Silva Marques"},
    {"weekday": "Quinta", "start_time": "20:30", "end_time": "22:00", "dojo": "Kaizen Dojô", "sensei": "Joel Arthur Guimarães Junior"},
    # Sábado (day_of_week = 5 / "Sábado")
    {"weekday": "Sábado", "start_time": "08:00", "end_time": "10:00", "dojo": "Hikari dojo", "sensei": "Marcelo Ribeiro de Britto"},
    {"weekday": "Sábado", "start_time": "09:00", "end_time": "12:00", "dojo": "Daiki Dojo Teresópolis", "sensei": "Marcos Alvaredo"},
    {"weekday": "Sábado", "start_time": "12:00", "end_time": "13:31", "dojo": "Ninjakan Sábado", "sensei": "Antonino Barreto"},
    {"weekday": "Sábado", "start_time": "21:00", "end_time": "22:00", "dojo": "Nintai Budô", "sensei": "Carlos Linhares Veloso Filho"},
]


DOJO_ALIASES = {
    "midori dojo cefet itaguai": "Midori Dojo",
}


def normalize_text(value: str) -> str:
    """Normaliza texto removendo acentos, espaços extras e diferenciando caixa."""
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(without_accents.casefold().split())


def find_best_match(items: list, target_name: str, label: str):
    """Localiza item por nome normalizado exato ou por subconjunto único de tokens."""
    target_norm = normalize_text(target_name)
    exact = [item for item in items if normalize_text(item.name) == target_norm]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        logger.warning("%s '%s' possui múltiplos matches exatos.", label, target_name)
        return exact[0]

    target_tokens = set(target_norm.split())
    token_matches = [
        item for item in items if target_tokens.issubset(set(normalize_text(item.name).split()))
    ]
    if len(token_matches) == 1:
        return token_matches[0]
    if len(token_matches) > 1:
        logger.warning(
            "%s '%s' possui múltiplos matches parciais: %s",
            label,
            target_name,
            [m.name for m in token_matches],
        )
        return None
    return None


def import_official_schedules() -> dict[str, int]:
    """Importa os 22 horários regulares de forma idempotente."""
    db = SessionLocal()
    inserted = 0
    already_exists = 0
    pending_links = 0

    try:
        dojos = db.query(Dojo).all()
        senseis = db.query(User).filter(User.is_sensei.is_(True)).all()
        all_users = db.query(User).all()

        for entry in OFFICIAL_SCHEDULES:
            dojo_name = DOJO_ALIASES.get(normalize_text(entry["dojo"]), entry["dojo"])
            dojo = find_best_match(dojos, dojo_name, "Dojo")
            if not dojo:
                logger.warning(
                    "Dojo não encontrado para %s (%s-%s): '%s'",
                    entry["weekday"],
                    entry["start_time"],
                    entry["end_time"],
                    entry["dojo"],
                )
                pending_links += 1
                continue

            sensei = find_best_match(senseis, entry["sensei"], "Sensei")
            if not sensei:
                sensei = find_best_match(all_users, entry["sensei"], "Usuário/Sensei")
            if not sensei:
                logger.warning(
                    "Sensei não encontrado para %s (%s-%s) no dojo '%s': '%s'",
                    entry["weekday"],
                    entry["start_time"],
                    entry["end_time"],
                    dojo.name,
                    entry["sensei"],
                )
                pending_links += 1

            existing = (
                db.query(ClassSchedule)
                .filter(
                    ClassSchedule.dojo_id == dojo.id,
                    ClassSchedule.weekday == entry["weekday"],
                    ClassSchedule.start_time == entry["start_time"],
                    ClassSchedule.end_time == entry["end_time"],
                    ClassSchedule.is_extraordinary.is_(False),
                )
                .first()
            )
            if existing:
                already_exists += 1
                continue

            schedule = ClassSchedule(
                dojo_id=dojo.id,
                instructor_sensei_id=sensei.id if sensei else None,
                weekday=entry["weekday"],
                start_time=entry["start_time"],
                end_time=entry["end_time"],
                title="Aikido Geral",
                level="Todos os Níveis",
                is_extraordinary=False,
            )
            db.add(schedule)
            inserted += 1

        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    logger.info(
        "Resumo da importação: inseridos=%d, já existentes=%d, pendências de vínculo=%d",
        inserted,
        already_exists,
        pending_links,
    )
    return {
        "inserted": inserted,
        "already_exists": already_exists,
        "pending_links": pending_links,
    }


if __name__ == "__main__":
    import_official_schedules()
