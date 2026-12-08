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
            email TEXT,
            telephone TEXT,
            etablissement_id INTEGER NOT NULL,
            FOREIGN KEY (etablissement_id)
                REFERENCES etablissements (id)
                ON UPDATE CASCADE
                ON DELETE RESTRICT
        )
        """
    )
    colonnes_enseignants = {
        ligne["name"] for ligne in db.execute("PRAGMA table_info(enseignants)")
    }
    if "email" not in colonnes_enseignants:
        db.execute("ALTER TABLE enseignants ADD COLUMN email TEXT")
    if "telephone" not in colonnes_enseignants:
        db.execute("ALTER TABLE enseignants ADD COLUMN telephone TEXT")
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS configuration (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            nom_association TEXT NOT NULL,
            siret TEXT NOT NULL DEFAULT '',
            adresse_association TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            site_web TEXT NOT NULL DEFAULT '',
            iban TEXT NOT NULL DEFAULT '',
            bic TEXT NOT NULL DEFAULT '',
            conditions_paiement TEXT NOT NULL DEFAULT '',
            exercice_code TEXT NOT NULL DEFAULT '',
            prochain_numero_devis INTEGER NOT NULL DEFAULT 1
                CHECK (prochain_numero_devis > 0)
        )
        """
    )
    db.execute(
        """
        INSERT OR IGNORE INTO configuration (id, nom_association, email, site_web)
        VALUES (1, 'Dessine-moi un Photon', 'contact@dmup.fr', 'dessinemoiunphoton.fr')
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS devis (
            id INTEGER PRIMARY KEY,
            numero TEXT NOT NULL UNIQUE,
            date_emission TEXT NOT NULL,
            date_validite TEXT NOT NULL,
            statut TEXT NOT NULL DEFAULT 'Brouillon'
                CHECK (statut IN ('Brouillon', 'Envoyé', 'Accepté', 'Refusé', 'Expiré', 'Annulé', 'Payé')),
            enseignant_id INTEGER,
            enseignant_titre TEXT NOT NULL,
            enseignant_prenom TEXT NOT NULL,
            enseignant_nom TEXT NOT NULL,
            etablissement_nom TEXT NOT NULL,
            etablissement_adresse TEXT NOT NULL,
            etablissement_code_postal TEXT NOT NULL,
            etablissement_ville TEXT NOT NULL,
            association_nom TEXT NOT NULL,
            association_siret TEXT NOT NULL,
            association_adresse TEXT NOT NULL,
            association_email TEXT NOT NULL,
            association_site_web TEXT NOT NULL,
            association_iban TEXT NOT NULL,
            association_bic TEXT NOT NULL,
            association_conditions_paiement TEXT NOT NULL,
            total_centimes INTEGER NOT NULL CHECK (total_centimes >= 0),
            cree_le TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (enseignant_id) REFERENCES enseignants (id) ON DELETE SET NULL
        )
        """
    )
    colonnes_devis = {
        ligne["name"] for ligne in db.execute("PRAGMA table_info(devis)")
    }
    for colonne in (
        "association_nom", "association_siret", "association_adresse",
        "association_email", "association_site_web", "association_iban",
        "association_bic", "association_conditions_paiement",
    ):
        if colonne not in colonnes_devis:
            db.execute(
                f"ALTER TABLE devis ADD COLUMN {colonne} TEXT NOT NULL DEFAULT ''"
            )
    colonnes_devis = {
        ligne["name"] for ligne in db.execute("PRAGMA table_info(devis)")
    }
    db.commit()
    schema_devis = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'devis'"
    ).fetchone()["sql"]
    if "'Payé'" not in schema_devis:
        import re

        schema_migre = re.sub(
            r"CREATE TABLE\s+devis\s*\(",
            "CREATE TABLE devis_migration (",
            schema_devis,
            count=1,
            flags=re.IGNORECASE,
        )
        schema_migre = re.sub(
            r"CHECK\s*\(statut\s+IN\s*\(([^)]*)\)\)",
            lambda match: f"CHECK (statut IN ({match.group(1)}, 'Payé'))",
            schema_migre,
            count=1,
            flags=re.IGNORECASE,
        )
        if schema_migre == schema_devis or "'Payé'" not in schema_migre:
            raise RuntimeError("Impossible de migrer les statuts des devis.")
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute(schema_migre)
        noms_colonnes = ", ".join(colonnes_devis)
        db.execute(
            f"INSERT INTO devis_migration ({noms_colonnes}) SELECT {noms_colonnes} FROM devis"
        )
        db.execute("DROP TABLE devis")
        db.execute("ALTER TABLE devis_migration RENAME TO devis")
        db.commit()
        db.execute("PRAGMA foreign_keys = ON")
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS lignes_devis (
            id INTEGER PRIMARY KEY,
            devis_id INTEGER NOT NULL,
            conference_id INTEGER,
            conference_titre TEXT NOT NULL,
            duree_minutes INTEGER NOT NULL CHECK (duree_minutes IN (60, 90, 120)),
            quantite INTEGER NOT NULL CHECK (quantite > 0),
            nombre_eleves INTEGER NOT NULL CHECK (nombre_eleves > 0),
            tarif_unitaire_centimes INTEGER NOT NULL CHECK (tarif_unitaire_centimes >= 0),
            total_centimes INTEGER NOT NULL CHECK (total_centimes >= 0),
            FOREIGN KEY (devis_id) REFERENCES devis (id) ON DELETE CASCADE,
            FOREIGN KEY (conference_id) REFERENCES conferences (id) ON DELETE SET NULL
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS factures (
            id INTEGER PRIMARY KEY,
            numero TEXT NOT NULL UNIQUE,
            date_emission TEXT NOT NULL,
            devis_id INTEGER NOT NULL UNIQUE,
            cree_le TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (devis_id) REFERENCES devis (id) ON DELETE RESTRICT
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS pieces_jointes_devis (
            id INTEGER PRIMARY KEY,
            devis_id INTEGER NOT NULL UNIQUE,
            nom_fichier TEXT NOT NULL,
            type_mime TEXT NOT NULL CHECK (type_mime IN ('application/pdf', 'image/png')),
            contenu BLOB NOT NULL,
            ajoute_le TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (devis_id) REFERENCES devis (id) ON DELETE CASCADE
        )
        """
    )
    factures_a_renumeroter = db.execute(
        """
        SELECT factures.id, devis.numero AS devis_numero
        FROM factures
        JOIN devis ON devis.id = factures.devis_id
        WHERE factures.numero != 'F' || SUBSTR(devis.numero, 2)
        """
    ).fetchall()
    for facture in factures_a_renumeroter:
        db.execute(
            "UPDATE factures SET numero = ? WHERE id = ?",
            (f"__renumerotation_facture_{facture['id']}__", facture["id"]),
        )
    for facture in factures_a_renumeroter:
        db.execute(
            "UPDATE factures SET numero = ? WHERE id = ?",
            (f"F{facture['devis_numero'][1:]}", facture["id"]),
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
