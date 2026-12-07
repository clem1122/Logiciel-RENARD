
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


@app.route("/<section>")
def section(section):
    sections = {
        "devis": "Devis",
        "factures": "Factures",
        "clients": "Clients",
        "prestations": "Prestations"
    }

    if section not in sections:
        return "Page introuvable", 404

    return render_template(
        "section.html",
        title=sections[section]
    )


if __name__ == "__main__":
    app.run(debug=True)
