import sqlite3
from pathlib import Path

from flask import current_app, g


def get_db():
    """Retourne une connexion SQLite, partagée pendant la requête courante."""
    if "db" not in g:
        database_path = Path(current_app.config["DATABASE"])
        database_path.parent.mkdir(parents=True, exist_ok=True)

        g.db = sqlite3.connect(database_path)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")

    return g.db


def close_db(_error=None):
    """Ferme la connexion à la fin du contexte Flask."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """Crée les tables manquantes sans effacer les données existantes."""
    db = get_db()
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS etablissements (
            id INTEGER PRIMARY KEY,
            nom TEXT NOT NULL,
            adresse TEXT NOT NULL,
            code_postal TEXT NOT NULL,
            ville TEXT NOT NULL
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS conferences (
            id INTEGER PRIMARY KEY,
            titre TEXT NOT NULL,
            tarif_horaire_centimes INTEGER NOT NULL
                CHECK (tarif_horaire_centimes >= 0)
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS enseignants (
            id INTEGER PRIMARY KEY,
            titre TEXT NOT NULL CHECK (titre IN ('M.', 'Mme')),
            prenom TEXT NOT NULL,
            nom TEXT NOT NULL,
            etablissement_id INTEGER NOT NULL,
            FOREIGN KEY (etablissement_id)
                REFERENCES etablissements (id)
                ON UPDATE CASCADE
                ON DELETE RESTRICT
        )
        """
    )
    db.commit()


def init_app(app):
    """Configure le chemin de la base et son cycle de vie dans Flask."""
    project_directory = Path(app.root_path).parent
    app.config.setdefault(
        "DATABASE", str(project_directory / "data" / "dmup.sqlite3")
    )
    app.teardown_appcontext(close_db)

    with app.app_context():
        init_db()
