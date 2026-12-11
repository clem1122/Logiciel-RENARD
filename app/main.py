
from calendar import monthrange
from datetime import date
from io import BytesIO
from pathlib import Path
import re
import shutil

from flask import Flask, abort, redirect, render_template, request, send_file, url_for
from werkzeug.utils import secure_filename
from app.database import get_db, init_app as init_database
from app.document_generation import (
    generer_pdf_devis,
    generer_pdf_facture,
    generer_pdf_attestation_conference,
)

app = Flask(__name__)
init_database(app)
app.config.setdefault("DOCUMENTS_DIR", str(Path(app.root_path).parent / "data" / "devis"))
TAILLE_MAX_PIECE_JOINTE = 15 * 1024 * 1024
app.config.setdefault("MAX_CONTENT_LENGTH", TAILLE_MAX_PIECE_JOINTE + 1024 * 1024)

TARIFS_CONFERENCE = {60: 800, 90: 1000, 120: 1200}
STATUTS_DEVIS = ("Brouillon", "Envoyé", "Accepté", "Refusé", "Expiré", "Annulé", "Payé")


@app.template_filter("date_fr")
def date_fr(valeur):
    if not valeur:
        return ""
    try:
        return date.fromisoformat(valeur).strftime("%d/%m/%Y")
    except ValueError:
        return valeur


@app.before_request
def expirer_devis_hors_delai():
    db = get_db()
    resultat = db.execute(
        """
        UPDATE devis SET statut = 'Expiré'
        WHERE statut IN ('Brouillon', 'Envoyé') AND date_validite < ?
        """,
        (date.today().isoformat(),),
    )
    db.commit()


def lire_date_fr(valeur):
    morceaux = valeur.split("/")
    if len(morceaux) != 3 or any(len(morceau) != taille for morceau, taille in zip(morceaux, (2, 2, 4))):
        raise ValueError("La date doit respecter le format JJ/MM/AAAA.")
    jour, mois, annee = (int(morceau) for morceau in morceaux)
    return date(annee, mois, jour)


def normaliser_telephone_fr(valeur):
    compact = re.sub(r"[\s().-]", "", valeur)
    if not compact:
        return None

    if compact.startswith("0033"):
        compact = "+33" + compact[4:]
    if compact.startswith("+33"):
        national = compact[3:]
        if not re.fullmatch(r"[1-9][0-9]{8}", national):
            raise ValueError("Numéro de téléphone invalide")
        return f"+33 {national[0]} " + " ".join(
            national[index:index + 2] for index in range(1, 9, 2)
        )

    if re.fullmatch(r"0[1-9][0-9]{8}", compact):
        return " ".join(compact[index:index + 2] for index in range(0, 10, 2))
    raise ValueError("Numéro de téléphone invalide")


def ajouter_un_mois(jour):
    prochain_mois = jour.month % 12 + 1
    annee = jour.year + (jour.month == 12)
    return jour.replace(year=annee, month=prochain_mois, day=min(jour.day, monthrange(annee, prochain_mois)[1]))


def format_euros(centimes):
    return f"{centimes // 100},{centimes % 100:02d} €"


def lire_configuration(db):
    return db.execute("SELECT * FROM configuration WHERE id = 1").fetchone()


def creer_facture(db, devis):
    facture = db.execute("SELECT * FROM factures WHERE devis_id = ?", (devis["id"],)).fetchone()
    if facture:
        return facture
    numero = f"F{devis['numero'][1:]}"
    curseur = db.execute(
        "INSERT INTO factures (numero, date_emission, devis_id) VALUES (?, ?, ?)",
        (numero, date.today().isoformat(), devis["id"]),
    )
    db.commit()
    return db.execute("SELECT * FROM factures WHERE id = ?", (curseur.lastrowid,)).fetchone()


@app.route("/")
def index():
    db = get_db()
    configuration = lire_configuration(db)
    statuts = {
        ligne["statut"]: ligne["nombre"]
        for ligne in db.execute(
            "SELECT statut, COUNT(*) AS nombre FROM devis GROUP BY statut"
        ).fetchall()
    }
    exercice_code = configuration["exercice_code"]
    factures_exercice = db.execute(
        """
        SELECT COUNT(*) AS nombre, COALESCE(SUM(devis.total_centimes), 0) AS total_centimes
        FROM factures
        JOIN devis ON devis.id = factures.devis_id
        WHERE factures.numero LIKE ?
        """,
        (f"F-{exercice_code}-%",),
    ).fetchone()
    activite = db.execute(
        """
        SELECT documents.* FROM (
            SELECT devis.id AS id_document, 'devis' AS type_document,
                   devis.numero, devis.cree_le AS cree_le,
                   SUBSTR(devis.date_emission, 1, 10) AS date_document,
                   devis.enseignant_titre, devis.enseignant_prenom,
                   devis.enseignant_nom, devis.etablissement_nom,
                   devis.total_centimes
            FROM devis
            UNION ALL
            SELECT factures.id AS id_document, 'facture' AS type_document,
                   factures.numero, factures.cree_le AS cree_le,
                   SUBSTR(factures.date_emission, 1, 10) AS date_document,
                   devis.enseignant_titre, devis.enseignant_prenom,
                   devis.enseignant_nom, devis.etablissement_nom,
                   devis.total_centimes
            FROM factures
            JOIN devis ON devis.id = factures.devis_id
        ) AS documents
        ORDER BY documents.cree_le DESC, documents.id_document DESC
        LIMIT 8
        """
    ).fetchall()
    return render_template(
        "index.html",
        devis_envoyes=statuts.get("Envoyé", 0),
        devis_acceptes=statuts.get("Accepté", 0),
        factures_exercice=factures_exercice["nombre"],
        montant_facture=format_euros(factures_exercice["total_centimes"]),
        exercice_code=exercice_code,
        activite=activite,
    )


@app.route("/etablissements", methods=["GET", "POST"])
def etablissements():
    return gerer_etablissement()


@app.route("/etablissements/<int:etablissement_id>/modifier", methods=["GET", "POST"])
def modifier_etablissement(etablissement_id):
    return gerer_etablissement(etablissement_id)


def gerer_etablissement(etablissement_id=None):
    db = get_db()
    error = None
    existant = None
    if etablissement_id is not None:
        existant = db.execute(
            "SELECT * FROM etablissements WHERE id = ?", (etablissement_id,)
        ).fetchone()
        if existant is None:
            abort(404)

    form_values = {
        field: existant[field] if existant else ""
        for field in ("nom", "adresse", "code_postal", "ville")
    }
    if request.method == "POST":
        form_values = {field: request.form.get(field, "").strip() for field in form_values}
        if not all(form_values.values()):
            error = "Merci de renseigner tous les champs."
        elif existant:
            db.execute(
                """
                UPDATE etablissements
                SET nom = :nom, adresse = :adresse,
                    code_postal = :code_postal, ville = :ville
                WHERE id = :id
                """,
                {**form_values, "id": etablissement_id},
            )
            db.commit()
            return redirect(url_for("etablissements"))
        else:
            db.execute(
                """
                INSERT INTO etablissements (nom, adresse, code_postal, ville)
                VALUES (:nom, :adresse, :code_postal, :ville)
                """,
                form_values,
            )
            db.commit()
            return redirect(url_for("etablissements"))

    rows = db.execute(
        """
        SELECT id, nom, adresse, code_postal, ville
        FROM etablissements
        ORDER BY nom COLLATE NOCASE
        """
    ).fetchall()
    return render_template(
        "etablissements.html",
        etablissements=rows,
        error=error,
        form_values=form_values,
        mode="modifier" if existant else "ajouter",
        form_action=(url_for("modifier_etablissement", etablissement_id=etablissement_id)
                     if existant else url_for("etablissements")),
    )


@app.route("/conferences", methods=["GET", "POST"])
def conferences():
    return gerer_conference()


@app.route("/conferences/<int:conference_id>/modifier", methods=["GET", "POST"])
def modifier_conference(conference_id):
    return gerer_conference(conference_id)


def gerer_conference(conference_id=None):
    db = get_db()
    error = None
    existante = None
    if conference_id is not None:
        existante = db.execute(
            "SELECT * FROM conferences WHERE id = ?", (conference_id,)
        ).fetchone()
        if existante is None:
            abort(404)
    form_values = {"titre": existante["titre"] if existante else ""}

    if request.method == "POST":
        form_values = {
            "titre": request.form.get("titre", "").strip(),
        }
        if not form_values["titre"]:
            error = "Le titre de la conférence est obligatoire."
        elif existante:
            db.execute(
                "UPDATE conferences SET titre = ? WHERE id = ?",
                (form_values["titre"], conference_id),
            )
            db.commit()
            return redirect(url_for("conferences"))
        else:
            db.execute(
                """
                INSERT INTO conferences (titre, tarif_horaire_centimes)
                VALUES (?, ?)
                """,
                (form_values["titre"], TARIFS_CONFERENCE[60]),
            )
            db.commit()
            return redirect(url_for("conferences"))

    rows = get_db().execute(
        """
        SELECT id, titre, tarif_horaire_centimes
        FROM conferences
        ORDER BY titre COLLATE NOCASE
        """
    ).fetchall()
    return render_template(
        "conferences.html",
        conferences=rows,
        error=error,
        form_values=form_values,
        mode="modifier" if existante else "ajouter",
        form_action=(url_for("modifier_conference", conference_id=conference_id)
                     if existante else url_for("conferences")),
    )


@app.route("/enseignants", methods=["GET", "POST"])
def enseignants():
    return gerer_enseignant()


@app.route("/enseignants/<int:enseignant_id>/modifier", methods=["GET", "POST"])
def modifier_enseignant(enseignant_id):
    return gerer_enseignant(enseignant_id)


def gerer_enseignant(enseignant_id=None):
    error = None
    db = get_db()
    existant = None
    if enseignant_id is not None:
        existant = db.execute(
            "SELECT * FROM enseignants WHERE id = ?", (enseignant_id,)
        ).fetchone()
        if existant is None:
            abort(404)
    form_values = {
        "titre": existant["titre"] if existant else "M.",
        "prenom": existant["prenom"] if existant else "",
        "nom": existant["nom"] if existant else "",
        "email": (existant["email"] or "") if existant else "",
        "telephone": (existant["telephone"] or "") if existant else "",
        "etablissement_id": str(existant["etablissement_id"]) if existant else "",
    }

    if request.method == "POST":
        form_values = {
            "titre": request.form.get("titre", "").strip(),
            "prenom": request.form.get("prenom", "").strip(),
            "nom": request.form.get("nom", "").strip(),
            "email": request.form.get("email", "").strip(),
            "telephone": request.form.get("telephone", "").strip(),
            "etablissement_id": request.form.get("etablissement_id", "").strip(),
        }
        establishment = None
        try:
            establishment_id = int(form_values["etablissement_id"])
            establishment = db.execute(
                "SELECT id FROM etablissements WHERE id = ?", (establishment_id,)
            ).fetchone()
        except ValueError:
            pass

        try:
            telephone_normalise = normaliser_telephone_fr(form_values["telephone"])
            telephone_invalide = False
        except ValueError:
            telephone_normalise = None
            telephone_invalide = True

        if form_values["titre"] not in {"M.", "Mme"}:
            error = "Choisissez un titre valide."
        elif not form_values["prenom"] or not form_values["nom"]:
            error = "Le prénom et le nom sont obligatoires."
        elif establishment is None:
            error = "Choisissez un établissement enregistré."
        elif telephone_invalide:
            error = "Saisissez un numero francais valide : 10 chiffres ou +33 suivi de 9 chiffres."
        elif existant:
            db.execute(
                """
                UPDATE enseignants
                SET titre = ?, prenom = ?, nom = ?, email = ?, telephone = ?, etablissement_id = ?
                WHERE id = ?
                """,
                (form_values["titre"], form_values["prenom"], form_values["nom"],
                 form_values["email"] or None, telephone_normalise,
                 establishment_id, enseignant_id),
            )
            db.commit()
            return redirect(url_for("enseignants"))
        else:
            db.execute(
                """
                INSERT INTO enseignants (titre, prenom, nom, email, telephone, etablissement_id)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (form_values["titre"], form_values["prenom"], form_values["nom"],
                 form_values["email"] or None, telephone_normalise, establishment_id),
            )
            db.commit()
            return redirect(url_for("enseignants"))

    etablissements = db.execute(
        "SELECT id, nom, ville FROM etablissements ORDER BY nom COLLATE NOCASE"
    ).fetchall()
    rows = db.execute(
        """
        SELECT enseignants.id, enseignants.titre, enseignants.prenom,
               enseignants.nom, enseignants.email, enseignants.telephone,
               etablissements.nom AS etablissement,
               etablissements.ville
        FROM enseignants
        JOIN etablissements ON etablissements.id = enseignants.etablissement_id
        ORDER BY enseignants.nom COLLATE NOCASE, enseignants.prenom COLLATE NOCASE
        """
    ).fetchall()
    return render_template(
        "enseignants.html",
        enseignants=rows,
        etablissements=etablissements,
        error=error,
        form_values=form_values,
        mode="modifier" if existant else "ajouter",
        form_action=(url_for("modifier_enseignant", enseignant_id=enseignant_id)
                     if existant else url_for("enseignants")),
    )


@app.route("/clients")
def anciens_clients():
    return redirect(url_for("enseignants"))


@app.route("/prestations")
def anciennes_prestations():
    return redirect(url_for("conferences"))


@app.route("/configuration", methods=["GET", "POST"])
def configuration():
    db = get_db()
    error = None
    values = dict(lire_configuration(db))
    champs = (
        "nom_association", "siret", "adresse_association", "email", "site_web",
        "iban", "bic", "conditions_paiement", "exercice_code",
    )
    if request.method == "POST":
        values.update({champ: request.form.get(champ, "").strip() for champ in champs})
        code = values["exercice_code"]
        if not values["nom_association"]:
            error = "Le nom de l’association est obligatoire."
        elif len(code) != 4 or not code.isdigit():
            error = "L’identifiant d’exercice doit contenir quatre chiffres (ex. 2627)."
        else:
            db.execute(
                """
                UPDATE configuration SET nom_association = ?, siret = ?,
                    adresse_association = ?, email = ?, site_web = ?, iban = ?,
                    bic = ?, conditions_paiement = ?, exercice_code = ?
                WHERE id = 1
                """,
                tuple(values[champ] for champ in champs),
            )
            db.commit()
            return redirect(url_for("configuration"))
    return render_template("configuration.html", values=values, error=error)


@app.route("/devis")
def liste_devis():
    rows = get_db().execute(
        """
        SELECT id, numero, date_emission, date_validite, statut,
               enseignant_titre, enseignant_prenom, enseignant_nom,
               etablissement_nom, total_centimes
        FROM devis ORDER BY id DESC
        """
    ).fetchall()
    return render_template("devis.html", devis=rows, statuts=STATUTS_DEVIS)


@app.route("/devis/<int:devis_id>/statut", methods=["POST"])
def modifier_statut_devis(devis_id):
    db = get_db()
    devis = db.execute("SELECT * FROM devis WHERE id = ?", (devis_id,)).fetchone()
    if devis is None:
        abort(404)
    nouveau_statut = request.form.get("statut", "")
    if nouveau_statut not in STATUTS_DEVIS:
        abort(400)
    facture = db.execute("SELECT id FROM factures WHERE devis_id = ?", (devis_id,)).fetchone()
    if facture and nouveau_statut != "Payé":
        abort(409, "Le statut d'un devis facturé ne peut plus être modifié.")
    db.execute("BEGIN IMMEDIATE")
    db.execute("UPDATE devis SET statut = ? WHERE id = ?", (nouveau_statut, devis_id))
    if nouveau_statut == "Payé":
        devis = db.execute("SELECT * FROM devis WHERE id = ?", (devis_id,)).fetchone()
        facture = creer_facture(db, devis)
        lignes = db.execute(
            "SELECT * FROM lignes_devis WHERE devis_id = ? ORDER BY id", (devis_id,)
        ).fetchall()
        chemin_pdf = Path(app.config["DOCUMENTS_DIR"]) / str(devis_id) / "facture.pdf"
        devis_facture = {**dict(devis), "date_emission": facture["date_emission"]}
        try:
            generer_pdf_facture(devis_facture, facture, lignes, chemin_pdf)
        except Exception:
            app.logger.exception("Échec de la génération du PDF de la facture %s", facture["numero"])
    else:
        db.commit()
    return redirect(url_for("detail_devis", devis_id=devis_id))


@app.route("/devis/<int:devis_id>/supprimer", methods=["POST"])
def supprimer_devis(devis_id):
    db = get_db()
    if db.execute("SELECT 1 FROM devis WHERE id = ?", (devis_id,)).fetchone() is None:
        abort(404)
    if db.execute("SELECT 1 FROM factures WHERE devis_id = ?", (devis_id,)).fetchone():
        abort(409, "Un devis facturé ne peut pas être supprimé.")
    db.execute("DELETE FROM devis WHERE id = ?", (devis_id,))
    db.commit()
    shutil.rmtree(Path(app.config["DOCUMENTS_DIR"]) / str(devis_id), ignore_errors=True)
    return redirect(url_for("liste_devis"))


@app.route("/devis/nouveau", methods=["GET", "POST"])
@app.route("/devis/<int:devis_id>/modifier", methods=["GET", "POST"])
def nouveau_devis(devis_id=None):
    db = get_db()
    configuration = lire_configuration(db)
    devis_existant = None
    lignes_initiales = [{"conference_id": "", "duree_minutes": "", "nombre_eleves": "20", "quantite": "1"}]
    if devis_id is not None:
        devis_existant = db.execute("SELECT * FROM devis WHERE id = ?", (devis_id,)).fetchone()
        if devis_existant is None:
            abort(404)
        if devis_existant["statut"] != "Brouillon":
            abort(409, "Seuls les devis au statut Brouillon peuvent être modifiés.")
        lignes_initiales = [
            {"conference_id": str(ligne["conference_id"] or ""),
             "duree_minutes": str(ligne["duree_minutes"]),
             "nombre_eleves": str(ligne["nombre_eleves"]),
             "quantite": str(ligne["quantite"])}
            for ligne in db.execute(
                "SELECT * FROM lignes_devis WHERE devis_id = ? ORDER BY id", (devis_id,)
            ).fetchall()
        ]
    aujourd_hui = date.today()
    valeurs = {
        "date_emission": aujourd_hui.isoformat(),
        "date_validite": ajouter_un_mois(aujourd_hui).isoformat(),
        "enseignant_id": "",
    }
    if devis_existant:
        valeurs.update({
            "date_emission": devis_existant["date_emission"],
            "date_validite": devis_existant["date_validite"],
            "enseignant_id": str(devis_existant["enseignant_id"] or ""),
        })
    erreur = None

    if request.method == "POST":
        valeurs.update({cle: request.form.get(cle, "").strip() for cle in valeurs})
        enseignant = None
        try:
            enseignant_id = int(valeurs["enseignant_id"])
            enseignant = db.execute(
                """
                SELECT enseignants.*, etablissements.nom AS etablissement_nom,
                       etablissements.adresse, etablissements.code_postal, etablissements.ville
                FROM enseignants JOIN etablissements
                    ON etablissements.id = enseignants.etablissement_id
                WHERE enseignants.id = ?
                """,
                (enseignant_id,),
            ).fetchone()
        except ValueError:
            pass

        lignes_form = list(zip(
            request.form.getlist("conference_id[]"),
            request.form.getlist("duree_minutes[]"),
            request.form.getlist("quantite[]"),
            request.form.getlist("nombre_eleves[]"),
        ))
        lignes_initiales = [
            {"conference_id": c, "duree_minutes": d, "quantite": q, "nombre_eleves": e}
            for c, d, q, e in lignes_form
        ] or [{"conference_id": "", "duree_minutes": "", "nombre_eleves": "20", "quantite": "1"}]
        lignes = []
        try:
            date_emission = lire_date_fr(valeurs["date_emission"])
            date_validite = lire_date_fr(valeurs["date_validite"])
            if date_validite < date_emission:
                raise ValueError
        except ValueError:
            erreur = "Vérifiez les dates : la validité ne peut pas précéder l’émission."

        if not configuration["exercice_code"]:
            erreur = "Configurez d’abord l’exercice comptable et les informations de l’association."
        elif any(not configuration[champ] for champ in (
            "siret", "adresse_association", "email", "iban", "bic", "conditions_paiement"
        )):
            erreur = "Complétez le SIRET, l’adresse, l’e-mail, l’IBAN, le BIC et les conditions de paiement dans la configuration."
        elif enseignant is None:
            erreur = "Choisissez un enseignant enregistré."

        for conference_id_brut, duree_brute, quantite_brute, eleves_brut in lignes_form:
            if not any((conference_id_brut, duree_brute, quantite_brute, eleves_brut)):
                continue
            try:
                conference_id = int(conference_id_brut)
                duree = int(duree_brute)
                quantite = int(quantite_brute)
                eleves = int(eleves_brut)
                if duree not in TARIFS_CONFERENCE or quantite <= 0 or eleves <= 0:
                    raise ValueError
                conference = db.execute(
                    "SELECT id, titre FROM conferences WHERE id = ?", (conference_id,)
                ).fetchone()
                if conference is None:
                    raise ValueError
                prix_unitaire = TARIFS_CONFERENCE[duree]
                lignes.append({
                    "conference_id": conference_id,
                    "conference_titre": conference["titre"],
                    "duree_minutes": duree,
                    "quantite": quantite,
                    "nombre_eleves": eleves,
                    "tarif_unitaire_centimes": prix_unitaire,
                    "total_centimes": prix_unitaire * quantite * eleves,
                })
            except ValueError:
                erreur = "Vérifiez chaque ligne : conférence, durée, quantité et nombre d’élèves."
                break

        if not lignes and erreur is None:
            erreur = "Ajoutez au moins une ligne de conférence."

        if erreur is None:
            db.execute("BEGIN IMMEDIATE")
            if devis_existant:
                numero = devis_existant["numero"]
            else:
                prefixe_numero = f"D-{configuration['exercice_code']}-"
                numeros_existants = db.execute(
                    "SELECT numero FROM devis WHERE numero LIKE ?",
                    (f"{prefixe_numero}%",),
                ).fetchall()
                sequence = 1
                for ligne_numero in numeros_existants:
                    numero_existant = ligne_numero["numero"]
                    suffixe = numero_existant[len(prefixe_numero):]
                    if numero_existant.startswith(prefixe_numero) and suffixe.isdigit():
                        sequence = max(sequence, int(suffixe) + 1)
                numero = f"D-{configuration['exercice_code']}-{sequence:03d}"
            total_centimes = sum(ligne["total_centimes"] for ligne in lignes)
            colonnes = (
                "numero, date_emission, date_validite, enseignant_id, enseignant_titre, "
                "enseignant_prenom, enseignant_nom, etablissement_nom, etablissement_adresse, "
                "etablissement_code_postal, etablissement_ville, association_nom, association_siret, "
                "association_adresse, association_email, association_site_web, association_iban, "
                "association_bic, association_conditions_paiement, total_centimes"
            )
            valeurs_sql = (numero, date_emission.isoformat(), date_validite.isoformat(), enseignant_id,
                enseignant["titre"], enseignant["prenom"], enseignant["nom"], enseignant["etablissement_nom"],
                enseignant["adresse"], enseignant["code_postal"], enseignant["ville"],
                configuration["nom_association"], configuration["siret"], configuration["adresse_association"],
                configuration["email"], configuration["site_web"], configuration["iban"], configuration["bic"],
                configuration["conditions_paiement"], total_centimes)
            placeholders = ", ".join("?" for _ in valeurs_sql)
            if devis_existant:
                colonnes_modifiees = colonnes.split(", ")[1:]
                curseur_update = db.execute(
                    f"UPDATE devis SET {', '.join(colonne + ' = ?' for colonne in colonnes_modifiees)} "
                    "WHERE id = ? AND statut = 'Brouillon'",
                    (*valeurs_sql[1:], devis_id),
                )
                if curseur_update.rowcount != 1:
                    db.rollback()
                    abort(409, "Seuls les devis au statut Brouillon peuvent être modifiés.")
                db.execute("DELETE FROM lignes_devis WHERE devis_id = ?", (devis_id,))
            else:
                curseur = db.execute(
                    f"INSERT INTO devis ({colonnes}) VALUES ({placeholders})", valeurs_sql
                )
                devis_id = curseur.lastrowid
            db.executemany(
                """
                INSERT INTO lignes_devis (
                    devis_id, conference_id, conference_titre, duree_minutes,
                    quantite, nombre_eleves, tarif_unitaire_centimes, total_centimes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(devis_id, ligne["conference_id"], ligne["conference_titre"],
                  ligne["duree_minutes"], ligne["quantite"], ligne["nombre_eleves"],
                  ligne["tarif_unitaire_centimes"], ligne["total_centimes"]) for ligne in lignes],
            )
            db.commit()
            return redirect(url_for("detail_devis", devis_id=devis_id))

    enseignants = db.execute(
        "SELECT id, titre, prenom, nom FROM enseignants ORDER BY nom COLLATE NOCASE"
    ).fetchall()
    conferences = db.execute("SELECT id, titre FROM conferences ORDER BY titre COLLATE NOCASE").fetchall()
    return render_template(
        "nouveau_devis.html", valeurs=valeurs, erreur=erreur,
        enseignants=enseignants, conferences=conferences,
        tarifs=TARIFS_CONFERENCE, lignes_initiales=lignes_initiales,
        mode="modifier" if devis_existant else "ajouter",
        form_action=(url_for("nouveau_devis", devis_id=devis_id)
                     if devis_existant else url_for("nouveau_devis")),
        numero_devis=devis_existant["numero"] if devis_existant else None,
    )


def charger_devis(devis_id):
    db = get_db()
    devis = db.execute("SELECT * FROM devis WHERE id = ?", (devis_id,)).fetchone()
    if devis is None:
        abort(404)
    lignes = db.execute(
        "SELECT * FROM lignes_devis WHERE devis_id = ? ORDER BY id", (devis_id,)
    ).fetchall()
    return devis, lignes


@app.route("/devis/<int:devis_id>")
def detail_devis(devis_id):
    devis, lignes = charger_devis(devis_id)
    pdf = Path(app.config["DOCUMENTS_DIR"]) / str(devis_id) / "devis.pdf"
    try:
        generer_pdf_devis(devis, lignes, pdf)
        pdf_disponible = True
        message_pdf = None
    except Exception:
        app.logger.exception("Échec de la génération du PDF du devis %s", devis["numero"])
        pdf_disponible = False
        message_pdf = "La génération du PDF a échoué. Vérifiez les dépendances WeasyPrint et le modèle du document."
    facture = get_db().execute("SELECT * FROM factures WHERE devis_id = ?", (devis_id,)).fetchone()
    piece_jointe = get_db().execute(
        "SELECT nom_fichier FROM pieces_jointes_devis WHERE devis_id = ?",
        (devis_id,),
    ).fetchone()
    return render_template(
        "detail_devis.html", devis=devis, lignes=lignes,
        total=format_euros(devis["total_centimes"]), pdf_disponible=pdf_disponible and pdf.exists(),
        message_pdf=message_pdf, facture=facture, statuts=STATUTS_DEVIS,
        piece_jointe=piece_jointe,
    )


@app.route("/devis/<int:devis_id>/piece-jointe", methods=["POST"])
def televerser_piece_jointe_devis(devis_id):
    db = get_db()
    devis = db.execute(
        "SELECT id, statut FROM devis WHERE id = ?", (devis_id,)
    ).fetchone()
    if devis is None:
        abort(404)
    if devis["statut"] not in ("Accepté", "Payé"):
        abort(409, "La pièce jointe est disponible uniquement pour un devis accepté ou payé.")

    fichier = request.files.get("piece_jointe")
    if fichier is None or not fichier.filename:
        return redirect(url_for("detail_devis", devis_id=devis_id, piece_jointe_erreur="absente"))

    nom_fichier = secure_filename(fichier.filename)
    extension = Path(nom_fichier).suffix.lower()
    contenu = fichier.stream.read(TAILLE_MAX_PIECE_JOINTE + 1)
    if len(contenu) > TAILLE_MAX_PIECE_JOINTE:
        return redirect(url_for("detail_devis", devis_id=devis_id, piece_jointe_erreur="taille"))

    if extension == ".pdf" and contenu.startswith(b"%PDF-"):
        type_mime = "application/pdf"
    elif extension == ".png" and contenu.startswith(b"\x89PNG\r\n\x1a\n"):
        type_mime = "image/png"
    else:
        return redirect(url_for("detail_devis", devis_id=devis_id, piece_jointe_erreur="format"))

    db.execute("BEGIN IMMEDIATE")
    db.execute(
        """
        INSERT INTO pieces_jointes_devis (devis_id, nom_fichier, type_mime, contenu)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(devis_id) DO UPDATE SET
            nom_fichier = excluded.nom_fichier,
            type_mime = excluded.type_mime,
            contenu = excluded.contenu,
            ajoute_le = CURRENT_TIMESTAMP
        """,
        (devis_id, nom_fichier, type_mime, contenu),
    )
    db.commit()
    return redirect(url_for("detail_devis", devis_id=devis_id))


@app.route("/devis/<int:devis_id>/piece-jointe/telecharger")
def telecharger_piece_jointe_devis(devis_id):
    piece_jointe = get_db().execute(
        """
        SELECT nom_fichier, type_mime, contenu
        FROM pieces_jointes_devis WHERE devis_id = ?
        """,
        (devis_id,),
    ).fetchone()
    if piece_jointe is None:
        abort(404)
    return send_file(
        BytesIO(piece_jointe["contenu"]),
        mimetype=piece_jointe["type_mime"],
        as_attachment=True,
        download_name=piece_jointe["nom_fichier"],
    )


@app.route("/devis/<int:devis_id>/pdf")
def telecharger_pdf_devis(devis_id):
    devis, lignes = charger_devis(devis_id)
    chemin = Path(app.config["DOCUMENTS_DIR"]) / str(devis_id) / "devis.pdf"
    try:
        generer_pdf_devis(devis, lignes, chemin)
    except Exception:
        app.logger.exception("Échec de la génération du PDF du devis %s", devis["numero"])
        abort(503, "La génération du PDF est indisponible.")
    return send_file(chemin, as_attachment=True, download_name=f"{devis['numero']}.pdf")


@app.route("/devis/<int:devis_id>/attestation-conference.pdf")
def telecharger_attestation_conference(devis_id):
    devis, lignes = charger_devis(devis_id)
    chemin = Path(app.config["DOCUMENTS_DIR"]) / str(devis_id) / "attestation-conference.pdf"
    try:
        generer_pdf_attestation_conference(devis, lignes, chemin)
    except Exception:
        app.logger.exception(
            "Échec de la génération de la feuille de présence du devis %s",
            devis["numero"],
        )
        abort(503, "La génération de la feuille de présence est indisponible.")
    return send_file(
        chemin,
        as_attachment=True,
        download_name=f"Attestation-de-conference-{devis['numero']}.pdf",
    )


@app.route("/factures")
def liste_factures():
    factures = get_db().execute(
        """
        SELECT factures.id, factures.devis_id, factures.numero, factures.date_emission,
               devis.numero AS devis_numero, devis.enseignant_titre,
               devis.enseignant_prenom, devis.enseignant_nom,
               devis.etablissement_nom, devis.total_centimes
        FROM factures JOIN devis ON devis.id = factures.devis_id
        ORDER BY factures.id DESC
        """
    ).fetchall()
    return render_template("factures.html", factures=factures)


def charger_facture(facture_id):
    facture = get_db().execute(
        """
        SELECT factures.*, devis.numero AS devis_numero FROM factures
        JOIN devis ON devis.id = factures.devis_id WHERE factures.id = ?
        """, (facture_id,),
    ).fetchone()
    if facture is None:
        abort(404)
    devis = get_db().execute(
        "SELECT * FROM devis WHERE id = ?", (facture["devis_id"],)
    ).fetchone()
    lignes = get_db().execute(
        "SELECT * FROM lignes_devis WHERE devis_id = ? ORDER BY id",
        (facture["devis_id"],),
    ).fetchall()
    return facture, devis, lignes


@app.route("/factures/<int:facture_id>")
def detail_facture(facture_id):
    facture, devis, lignes = charger_facture(facture_id)
    pdf = Path(app.config["DOCUMENTS_DIR"]) / str(facture["devis_id"]) / "facture.pdf"
    try:
        generer_pdf_facture(devis, facture, lignes, pdf)
        pdf_disponible = True
        message_pdf = None
    except Exception:
        app.logger.exception("Échec de la génération du PDF de la facture %s", facture["numero"])
        pdf_disponible = False
        message_pdf = "La génération du PDF a échoué. Vérifiez les dépendances WeasyPrint et le modèle du document."
    return render_template(
        "detail_facture.html", facture=facture, devis=devis, lignes=lignes,
        total=format_euros(devis["total_centimes"]), pdf_disponible=pdf_disponible and pdf.exists(),
        message_pdf=message_pdf,
    )


@app.route("/factures/<int:facture_id>/supprimer", methods=["POST"])
def supprimer_facture(facture_id):
    db = get_db()
    facture = db.execute(
        "SELECT id, devis_id FROM factures WHERE id = ?", (facture_id,)
    ).fetchone()
    if facture is None:
        abort(404)

    db.execute("DELETE FROM factures WHERE id = ?", (facture_id,))
    db.commit()
    chemin_pdf = Path(app.config["DOCUMENTS_DIR"]) / str(facture["devis_id"]) / "facture.pdf"
    try:
        chemin_pdf.unlink(missing_ok=True)
    except OSError:
        app.logger.warning("Impossible de supprimer le PDF de la facture %s", facture_id)
    return redirect(url_for("detail_devis", devis_id=facture["devis_id"]))


@app.route("/factures/<int:facture_id>/pdf")
def telecharger_pdf_facture(facture_id):
    facture, devis, lignes = charger_facture(facture_id)
    chemin = Path(app.config["DOCUMENTS_DIR"]) / str(facture["devis_id"]) / "facture.pdf"
    try:
        generer_pdf_facture(devis, facture, lignes, chemin)
    except Exception:
        app.logger.exception("Échec de la génération du PDF de la facture %s", facture["numero"])
        abort(503, "La génération du PDF est indisponible.")
    return send_file(chemin, as_attachment=True, download_name=f"{facture['numero']}.pdf")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
