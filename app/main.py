
from calendar import monthrange
from datetime import date
from pathlib import Path
import shutil
import subprocess
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from flask import Flask, abort, redirect, render_template, request, send_file, url_for
from app.database import get_db, init_app as init_database

app = Flask(__name__)
init_database(app)
app.config.setdefault("DOCUMENTS_DIR", str(Path(app.root_path).parent / "data" / "devis"))

TARIFS_CONFERENCE = {60: 800, 90: 1000, 120: 1200}


def ajouter_un_mois(jour):
    prochain_mois = jour.month % 12 + 1
    annee = jour.year + (jour.month == 12)
    return jour.replace(year=annee, month=prochain_mois, day=min(jour.day, monthrange(annee, prochain_mois)[1]))


def format_euros(centimes):
    return f"{centimes // 100},{centimes % 100:02d} €"


def echapper_latex(valeur):
    remplacements = {
        "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%",
        "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{",
        "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    }
    return "".join(remplacements.get(caractere, caractere) for caractere in str(valeur))


def lire_configuration(db):
    return db.execute("SELECT * FROM configuration WHERE id = 1").fetchone()


def source_devis(devis, lignes):
    durees = {60: "1 h", 90: "1 h 30", 120: "2 h"}
    total = format_euros(devis["total_centimes"])
    lignes_tex = "\n".join(
        "{} & {} & {} & {} & {} \\\\ \\hline".format(
            echapper_latex(f"{ligne['conference_titre']} ({durees[ligne['duree_minutes']]})"),
            echapper_latex(format_euros(ligne["tarif_unitaire_centimes"])),
            ligne["nombre_eleves"],
            ligne["quantite"],
            echapper_latex(format_euros(ligne["total_centimes"])),
        )
        for ligne in lignes
    )
    variables = {
        "type": "DEVIS",
        "numero": echapper_latex(devis["numero"]),
        "date_emission": echapper_latex(date.fromisoformat(devis["date_emission"]).strftime("%d/%m/%Y")),
        "date_validite": echapper_latex(date.fromisoformat(devis["date_validite"]).strftime("%d/%m/%Y")),
        "association_nom": echapper_latex(devis["association_nom"]),
        "association_siret": echapper_latex(devis["association_siret"]),
        "association_adresse": echapper_latex(devis["association_adresse"]),
        "association_email": echapper_latex(devis["association_email"]),
        "association_site_web": echapper_latex(devis["association_site_web"]),
        "association_iban": echapper_latex(devis["association_iban"]),
        "association_bic": echapper_latex(devis["association_bic"]),
        "conditions_paiement": echapper_latex(devis["association_conditions_paiement"]),
        "enseignant": echapper_latex(f"{devis['enseignant_titre']} {devis['enseignant_prenom']} {devis['enseignant_nom']}"),
        "etablissement": echapper_latex(devis["etablissement_nom"]),
        "adresse": echapper_latex(devis["etablissement_adresse"]),
        "postal": echapper_latex(f"{devis['etablissement_code_postal']} {devis['etablissement_ville']}"),
        "total": echapper_latex(total),
        "lignes": lignes_tex,
    }
    return render_template("variables.tex.j2", **variables)


def generer_sources_devis(devis, lignes):
    repertoire = Path(app.config["DOCUMENTS_DIR"]) / str(devis["id"])
    repertoire.mkdir(parents=True, exist_ok=True)
    contenu = source_devis(devis, lignes)
    chemin = repertoire / "main.tex"
    (repertoire / "variables.tex").write_text(contenu, encoding="utf-8")
    (repertoire / "main.tex").write_text(
        render_template("devis_main.tex.j2"), encoding="utf-8"
    )
    commandes = render_template("devis_commands.tex.j2")
    (repertoire / "commands.tex").write_text(commandes, encoding="utf-8")
    return repertoire, chemin


@app.route("/")
def index():
    return render_template("index.html")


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

        if form_values["titre"] not in {"M.", "Mme"}:
            error = "Choisissez un titre valide."
        elif not form_values["prenom"] or not form_values["nom"]:
            error = "Le prénom et le nom sont obligatoires."
        elif establishment is None:
            error = "Choisissez un établissement enregistré."
        elif existant:
            db.execute(
                """
                UPDATE enseignants
                SET titre = ?, prenom = ?, nom = ?, email = ?, telephone = ?, etablissement_id = ?
                WHERE id = ?
                """,
                (form_values["titre"], form_values["prenom"], form_values["nom"],
                 form_values["email"] or None, form_values["telephone"] or None,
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
                 form_values["email"] or None, form_values["telephone"] or None, establishment_id),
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
               enseignant_titre, enseignant_prenom, enseignant_nom, total_centimes
        FROM devis ORDER BY id DESC
        """
    ).fetchall()
    return render_template("devis.html", devis=rows)


@app.route("/devis/nouveau", methods=["GET", "POST"])
def nouveau_devis():
    db = get_db()
    configuration = lire_configuration(db)
    aujourd_hui = date.today()
    valeurs = {
        "date_emission": aujourd_hui.isoformat(),
        "date_validite": ajouter_un_mois(aujourd_hui).isoformat(),
        "enseignant_id": "",
    }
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
        lignes = []
        try:
            date_emission = date.fromisoformat(valeurs["date_emission"])
            date_validite = date.fromisoformat(valeurs["date_validite"])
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
            sequence = db.execute(
                "SELECT COUNT(*) + 1 FROM devis WHERE numero LIKE ?",
                (f"D-{configuration['exercice_code']}-%",),
            ).fetchone()[0]
            numero = f"D-{configuration['exercice_code']}-{sequence:03d}"
            total_centimes = sum(ligne["total_centimes"] for ligne in lignes)
            colonnes = (
                "numero, date_emission, date_validite, enseignant_id, enseignant_titre, "
                "enseignant_prenom, enseignant_nom, etablissement_nom, etablissement_adresse, "
                "etablissement_code_postal, etablissement_ville, association_nom, association_siret, "
                "association_adresse, association_email, association_site_web, association_iban, "
                "association_bic, association_conditions_paiement, total_centimes"
            )
            valeurs_sql = (numero, valeurs["date_emission"], valeurs["date_validite"], enseignant_id,
                enseignant["titre"], enseignant["prenom"], enseignant["nom"], enseignant["etablissement_nom"],
                enseignant["adresse"], enseignant["code_postal"], enseignant["ville"],
                configuration["nom_association"], configuration["siret"], configuration["adresse_association"],
                configuration["email"], configuration["site_web"], configuration["iban"], configuration["bic"],
                configuration["conditions_paiement"], total_centimes)
            placeholders = ", ".join("?" for _ in valeurs_sql)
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
        tarifs=TARIFS_CONFERENCE,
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
    repertoire, _ = generer_sources_devis(devis, lignes)
    pdf = repertoire / "devis.pdf"
    message_pdf = None
    compilateur = shutil.which("pdflatex")
    if compilateur and not pdf.exists():
        resultat = subprocess.run(
            [compilateur, "-interaction=nonstopmode", "-halt-on-error", "main.tex"],
            cwd=repertoire, capture_output=True, text=True, timeout=120,
        )
        produit = repertoire / "main.pdf"
        if resultat.returncode == 0 and produit.exists():
            produit.replace(pdf)
        else:
            message_pdf = "La compilation LaTeX a échoué. Vérifiez le modèle et les paquets LaTeX installés."
    elif not compilateur:
        message_pdf = "Le fichier source est prêt. Installez pdflatex pour produire le PDF automatiquement."
    return render_template(
        "detail_devis.html", devis=devis, lignes=lignes,
        total=format_euros(devis["total_centimes"]), pdf_disponible=pdf.exists(),
        message_pdf=message_pdf,
    )


@app.route("/devis/<int:devis_id>/pdf")
def telecharger_pdf_devis(devis_id):
    devis, _ = charger_devis(devis_id)
    chemin = Path(app.config["DOCUMENTS_DIR"]) / str(devis_id) / "devis.pdf"
    if not chemin.exists():
        return redirect(url_for("detail_devis", devis_id=devis_id))
    return send_file(chemin, as_attachment=True, download_name=f"{devis['numero']}.pdf")


@app.route("/devis/<int:devis_id>/sources")
def telecharger_sources_devis(devis_id):
    devis, lignes = charger_devis(devis_id)
    repertoire, _ = generer_sources_devis(devis, lignes)
    archive = BytesIO()
    with ZipFile(archive, "w", ZIP_DEFLATED) as zip_file:
        for nom in ("main.tex", "variables.tex", "commands.tex"):
            zip_file.write(repertoire / nom, arcname=nom)
    archive.seek(0)
    return send_file(
        archive, mimetype="application/zip", as_attachment=True,
        download_name=f"{devis['numero']}_sources_latex.zip",
    )


@app.route("/<section>")
def section(section):
    sections = {
        "factures": "Factures"
    }

    if section not in sections:
        return "Page introuvable", 404

    return render_template(
        "section.html",
        title=sections[section]
    )


if __name__ == "__main__":
    app.run(debug=True)
