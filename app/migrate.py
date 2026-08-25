"""
migrate.py — Migrations non-destructives de la base de données.

Principe : uniquement des ADD COLUMN sur des tables existantes.
Jamais de DROP, jamais de renommage → les 39 livres existants sont préservés.

Appelé automatiquement au démarrage dans main.py, après create_all().
Idempotent : peut être exécuté plusieurs fois sans erreur.

Nouveaux champs ajoutés à la table `books` :
  - publisher      TEXT          : éditeur (ex. "Gallimard")
  - year           INTEGER       : année de publication
  - rating         INTEGER       : note personnelle 1-5 (NULL = non noté)
  - tags           TEXT          : liste de tags en JSON (ex. '["aliénation","domination"]')
  - date_started   TEXT          : date de début de lecture (ISO 8601, ex. "2026-01-15")
  - date_finished  TEXT          : date de fin de lecture (ISO 8601)
  - cover_url      TEXT          : URL d'une image de couverture (optionnel)
"""

import logging
from sqlalchemy import text
from app.database import engine

logger = logging.getLogger(__name__)


# ─── Catalogue des migrations ──────────────────────────────────────────────────
# Chaque entrée : (table, colonne, définition SQL)
# La migration est ignorée si la colonne existe déjà.

MIGRATIONS: list[tuple[str, str, str]] = [
    # Nouveaux champs Book — v2
    ("books", "publisher",     "TEXT"),
    ("books", "year",          "INTEGER"),
    ("books", "rating",        "INTEGER"),           # 1–5 étoiles, NULL = non noté
    ("books", "tags",          "TEXT DEFAULT '[]'"), # JSON array de strings
    ("books", "date_started",  "TEXT"),              # ISO 8601 : "YYYY-MM-DD"
    ("books", "date_finished", "TEXT"),              # ISO 8601 : "YYYY-MM-DD"
    ("books", "cover_url",     "TEXT"),              # URL image couverture
]


def _column_exists(conn, table: str, column: str) -> bool:
    """Vérifie si une colonne existe dans une table SQLite."""
    result = conn.execute(text(f"PRAGMA table_info({table})"))
    return any(row[1] == column for row in result)


def run_migrations() -> None:
    """
    Applique toutes les migrations ADD COLUMN manquantes.
    Sûr à relancer plusieurs fois (idempotent).
    """
    with engine.begin() as conn:
        applied = 0
        for table, column, definition in MIGRATIONS:
            if not _column_exists(conn, table, column):
                sql = f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                conn.execute(text(sql))
                logger.info(f"[migrate] ADD COLUMN {table}.{column} ({definition})")
                applied += 1
            else:
                logger.debug(f"[migrate] skip {table}.{column} (already exists)")

        if applied:
            logger.info(f"[migrate] {applied} colonne(s) ajoutée(s).")
        else:
            logger.info("[migrate] Base à jour, aucune migration nécessaire.")
