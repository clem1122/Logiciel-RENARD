
from decimal import Decimal, InvalidOperation

from flask import Flask, redirect, render_template, request, url_for
from app.database import get_db, init_app as init_database

app = Flask(__name__)
init_database(app)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/etablissements", methods=["GET", "POST"])
def etablissements():
    error = None
    form_values = {"nom": "", "adresse": "", "code_postal": "", "ville": ""}

    if request.method == "POST":
        form_values = {
            field: request.form.get(field, "").strip()
            for field in form_values
        }
        if not all(form_values.values()):
            error = "Merci de renseigner tous les champs."
        else:
            db = get_db()
            db.execute(
                """
                INSERT INTO etablissements (nom, adresse, code_postal, ville)
                VALUES (:nom, :adresse, :code_postal, :ville)
                """,
                form_values,
            )
            db.commit()
            return redirect(url_for("etablissements"))

    rows = get_db().execute(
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
    )


@app.route("/conferences", methods=["GET", "POST"])
def conferences():
    error = None
    form_values = {"titre": "", "tarif_horaire": ""}

    if request.method == "POST":
        form_values = {
            "titre": request.form.get("titre", "").strip(),
            "tarif_horaire": request.form.get("tarif_horaire", "").strip(),
        }
        try:
            tarif = Decimal(form_values["tarif_horaire"].replace(",", "."))
            if not tarif.is_finite() or tarif < 0:
                raise InvalidOperation
            tarif_centimes = tarif * 100
            if tarif_centimes != tarif_centimes.to_integral_value():
                raise InvalidOperation
        except InvalidOperation:
            error = "Saisissez un tarif positif ou nul avec au maximum deux décimales."

        if not form_values["titre"]:
            error = "Le titre de la conférence est obligatoire."
        elif error is None:
            db = get_db()
            db.execute(
                """
                INSERT INTO conferences (titre, tarif_horaire_centimes)
                VALUES (?, ?)
                """,
                (form_values["titre"], int(tarif_centimes)),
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
    )


@app.route("/enseignants", methods=["GET", "POST"])
def enseignants():
    error = None
    form_values = {"titre": "M.", "prenom": "", "nom": "", "etablissement_id": ""}
    db = get_db()

    if request.method == "POST":
        form_values = {
            "titre": request.form.get("titre", "").strip(),
            "prenom": request.form.get("prenom", "").strip(),
            "nom": request.form.get("nom", "").strip(),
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
        else:
            db.execute(
                """
                INSERT INTO enseignants (titre, prenom, nom, etablissement_id)
                VALUES (?, ?, ?, ?)
                """,
                (form_values["titre"], form_values["prenom"], form_values["nom"], establishment_id),
            )
            db.commit()
            return redirect(url_for("enseignants"))

    etablissements = db.execute(
        "SELECT id, nom, ville FROM etablissements ORDER BY nom COLLATE NOCASE"
    ).fetchall()
    rows = db.execute(
        """
        SELECT enseignants.id, enseignants.titre, enseignants.prenom,
               enseignants.nom, etablissements.nom AS etablissement,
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
    )


@app.route("/clients")
def anciens_clients():
    return redirect(url_for("enseignants"))


@app.route("/prestations")
def anciennes_prestations():
    return redirect(url_for("conferences"))


@app.route("/<section>")
def section(section):
    sections = {
        "devis": "Devis",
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
