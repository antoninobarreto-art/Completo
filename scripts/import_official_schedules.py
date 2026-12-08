"""Script idempotente para importar a grade oficial semanal de 22 horários regulares do Grupo RioAiki."""

import os
import sys
import unicodedata
from typing import Optional

# Garante que o diretório raiz do projeto esteja no sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal
from app.models import ClassSchedule, Dojo, User

DOJO_ALIASES: dict[str, list[str]] = {
    "ninjakan noite": ["ninjakan", "ninjakan dojo", "dojo ninjakan"],
    "ninjakan sabado": ["ninjakan", "ninjakan dojo", "dojo ninjakan"],
    "midori dojo cefet itaguai": [
        "midori dojo cefet itaguai",
        "midori dojo",
        "midori cefet itaguai",
        "cefet itaguai",
    ],
    "kaizen dojo": ["kaizen dojo", "kaizen"],
    "nintai budo": ["nintai budo", "nintai"],
    "hikari dojo": ["hikari dojo", "hikari"],
    "hontai dojo": ["hontai dojo", "hontai"],
    "kurama dera dojo": ["kurama dera dojo", "kurama dera"],
    "daiki dojo meier": [
        "daiki dojo meier",
        "daiki meier",
        "daiki - meier",
        "daiki dojo",
    ],
    "daiki dojo teresopolis": [
        "daiki dojo teresopolis",
        "daiki teresopolis",
        "daiki - teresopolis",
        "daiki dojo",
    ],
    "dojo ilha": ["dojo ilha", "ilha"],
    "danketsu dojo": ["danketsu dojo", "danketsu"],
}

SENSEI_ALIASES: dict[str, list[str]] = {
    "antonino barreto": ["antonino rodrigues barreto neto", "antonino barreto"],
    "gastao luiz videira garcia junior": [
        "gastao luiz videira garcia junior",
        "gastao garcia",
        "gastao",
    ],
    "mario sergio felix de oliveira": [
        "mario sergio felix de oliveira",
        "mario sergio",
    ],
    "fabio castro da silva marques": [
        "fabio castro da silva marques",
        "fabio castro",
        "fabio marques",
    ],
    "joel arthur guimaraes junior": [
        "joel arthur guimaraes junior",
        "joel arthur",
        "joel guimaraes",
    ],
    "carlos linhares veloso filho": [
        "carlos linhares veloso filho",
        "carlos linhares",
    ],
    "marcelo ribeiro de britto": [
        "marcelo ribeiro de britto",
        "marcelo ribeiro",
        "marcelo britto",
    ],
    "aladar molnar": ["aladar molnar"],
    "marcos alvaredo": [
        "marcos antonio de almeida alvaredo",
        "marcos alvaredo",
    ],
}

OFFICIAL_SCHEDULES: list[dict[str, str]] = [
    # Segunda-feira
    {"weekday": "Segunda", "start_time": "07:00", "end_time": "08:15", "dojo": "Hontai Dojo", "sensei": "Aladar Molnar"},
    {"weekday": "Segunda", "start_time": "14:00", "end_time": "15:30", "dojo": "Midori Dojo Cefet Itaguaí", "sensei": "Gastão Luiz Videira Garcia Junior"},
    {"weekday": "Segunda", "start_time": "19:00", "end_time": "20:30", "dojo": "Kurama Dera Dojo", "sensei": "Antonino Barreto"},
    {"weekday": "Segunda", "start_time": "19:00", "end_time": "20:30", "dojo": "Daiki Dojo Méier", "sensei": "Marcos Alvaredo"},
    # Terça-feira
    {"weekday": "Terça", "start_time": "14:00", "end_time": "15:30", "dojo": "Midori Dojo Cefet Itaguaí", "sensei": "Gastão Luiz Videira Garcia Junior"},
    {"weekday": "Terça", "start_time": "19:00", "end_time": "20:00", "dojo": "Ninjakan noite", "sensei": "Antonino Barreto"},
    {"weekday": "Terça", "start_time": "19:00", "end_time": "22:00", "dojo": "Daiki Dojo Teresópolis", "sensei": "Marcos Alvaredo"},
    {"weekday": "Terça", "start_time": "20:00", "end_time": "22:00", "dojo": "Dojo Ilha", "sensei": "Mario Sergio Felix de Oliveira"},
    {"weekday": "Terça", "start_time": "20:00", "end_time": "21:15", "dojo": "Danketsu Dojo", "sensei": "Fabio Castro da Silva Marques"},
    # Quarta-feira
    {"weekday": "Quarta", "start_time": "07:00", "end_time": "08:15", "dojo": "Hontai Dojo", "sensei": "Aladar Molnar"},
    {"weekday": "Quarta", "start_time": "19:00", "end_time": "20:30", "dojo": "Daiki Dojo Méier", "sensei": "Marcos Alvaredo"},
    {"weekday": "Quarta", "start_time": "19:00", "end_time": "20:30", "dojo": "Kurama Dera Dojo", "sensei": "Antonino Barreto"},
    {"weekday": "Quarta", "start_time": "20:10", "end_time": "21:40", "dojo": "Midori Dojo Cefet Itaguaí", "sensei": "Gastão Luiz Videira Garcia Junior"},
    # Quinta-feira
    {"weekday": "Quinta", "start_time": "14:00", "end_time": "15:30", "dojo": "Midori Dojo Cefet Itaguaí", "sensei": "Gastão Luiz Videira Garcia Junior"},
    {"weekday": "Quinta", "start_time": "19:00", "end_time": "22:00", "dojo": "Daiki Dojo Teresópolis", "sensei": "Marcos Alvaredo"},
    {"weekday": "Quinta", "start_time": "20:00", "end_time": "22:00", "dojo": "Dojo Ilha", "sensei": "Mario Sergio Felix de Oliveira"},
    {"weekday": "Quinta", "start_time": "20:00", "end_time": "21:15", "dojo": "Danketsu Dojo", "sensei": "Fabio Castro da Silva Marques"},
    {"weekday": "Quinta", "start_time": "20:30", "end_time": "22:00", "dojo": "Kaizen Dojô", "sensei": "Joel Arthur Guimarães Junior"},
    {"weekday": "Quinta", "start_time": "21:00", "end_time": "22:00", "dojo": "Nintai Budô", "sensei": "Carlos Linhares Veloso Filho"},
    # Sábado
    {"weekday": "Sábado", "start_time": "08:00", "end_time": "10:00", "dojo": "Hikari dojo", "sensei": "Marcelo Ribeiro de Britto"},
    {"weekday": "Sábado", "start_time": "09:00", "end_time": "12:00", "dojo": "Daiki Dojo Teresópolis", "sensei": "Marcos Alvaredo"},
    {"weekday": "Sábado", "start_time": "12:00", "end_time": "13:31", "dojo": "Ninjakan Sábado", "sensei": "Antonino Barreto"},
]


def normalize_text(value: str) -> str:
    """Remove acentos via NFKD, converte para minúsculas e normaliza espaços."""
    decomposed = unicodedata.normalize("NFKD", value or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.lower().strip().split())


def format_hhmm(time_str: str) -> str:
    """Garante formato estrito HH:MM."""
    parts = time_str.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Horário inválido: {time_str!r}")
    return f"{int(parts[0]):02d}:{int(parts[1]):02d}"


def resolve_entity(
    raw_name: str,
    aliases: dict[str, list[str]],
    candidates: list[tuple[int, str]],
) -> Optional[int]:
    """Resolve o ID de um registro usando normalização, aliases e fallback parcial."""
    norm_source = normalize_text(raw_name)
    search_terms = [norm_source] + [normalize_text(a) for a in aliases.get(norm_source, [])]

    norm_candidates = [(entity_id, normalize_text(name)) for entity_id, name in candidates]

    # 1. Correspondência exata
    for term in search_terms:
        for entity_id, norm_cand in norm_candidates:
            if norm_cand == term:
                return entity_id

    # 2. Fallback por correspondência parcial (in)
    for term in search_terms:
        for entity_id, norm_cand in norm_candidates:
            if term in norm_cand or norm_cand in term:
                return entity_id

    # 3. Fallback por correspondência de todos os tokens (ex.: "marcos alvaredo" -> "marcos antonio de almeida alvaredo")
    for term in search_terms:
        term_tokens = set(term.split())
        if len(term_tokens) < 2:
            continue
        token_matches = [
            entity_id
            for entity_id, norm_cand in norm_candidates
            if term_tokens.issubset(set(norm_cand.split()))
        ]
        if len(token_matches) == 1:
            return token_matches[0]

    return None


def import_official_schedules() -> dict[str, int]:
    """Importa os 22 horários regulares oficiais de forma idempotente."""
    db = SessionLocal()
    stats = {"inserted": 0, "existing": 0, "pending": 0}

    try:
        dojos = [(d.id, d.name) for d in db.query(Dojo).order_by(Dojo.id).all()]
        users = [(u.id, u.name) for u in db.query(User).order_by(User.id).all()]

        for item in OFFICIAL_SCHEDULES:
            weekday = item["weekday"]
            start_time = format_hhmm(item["start_time"])
            end_time = format_hhmm(item["end_time"])
            dojo_name = item["dojo"]
            sensei_name = item["sensei"]

            dojo_id = resolve_entity(dojo_name, DOJO_ALIASES, dojos)
            if dojo_id is None:
                stats["pending"] += 1
                print(
                    f"[AVISO] Dojô não encontrado para '{dojo_name}' ({weekday} {start_time}-{end_time}). "
                    f"Dojôs disponíveis: {[name for _, name in dojos]}"
                )
                continue

            sensei_id = resolve_entity(sensei_name, SENSEI_ALIASES, users)
            if sensei_id is None:
                stats["pending"] += 1
                print(
                    f"[AVISO] Sensei não encontrado para '{sensei_name}' ({weekday} {start_time}-{end_time}, Dojô '{dojo_name}'). "
                    f"Senseis/usuários disponíveis (amostra): {[name for _, name in users[:20]]}"
                )
                continue

            existing = (
                db.query(ClassSchedule)
                .filter(
                    ClassSchedule.dojo_id == dojo_id,
                    ClassSchedule.weekday == weekday,
                    ClassSchedule.start_time == start_time,
                    ClassSchedule.end_time == end_time,
                    ClassSchedule.is_extraordinary.is_(False),
                )
                .first()
            )

            if existing:
                stats["existing"] += 1
                continue

            schedule = ClassSchedule(
                dojo_id=dojo_id,
                instructor_sensei_id=sensei_id,
                weekday=weekday,
                start_time=start_time,
                end_time=end_time,
                title="Aikido Geral",
                level="Todos os Níveis",
                is_extraordinary=False,
            )
            db.add(schedule)
            stats["inserted"] += 1

        db.commit()
    finally:
        db.close()

    print("\n=== Relatório de Importação de Horários Oficiais ===")
    print(f"Inseridos:             {stats['inserted']}")
    print(f"Já existentes:         {stats['existing']}")
    print(f"Pendências de vínculo: {stats['pending']}")
    return stats


if __name__ == "__main__":
    import_official_schedules()
