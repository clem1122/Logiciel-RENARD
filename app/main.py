
from flask import Flask, render_template
from app.database import init_app as init_database

app = Flask(__name__)
init_database(app)


@app.route("/")
def index():
    return render_template("index.html")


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
