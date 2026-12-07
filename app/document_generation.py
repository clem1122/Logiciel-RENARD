"""Rendu des devis et factures au format PDF."""

import os
from datetime import date
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape


APP_DIRECTORY = Path(__file__).resolve().parent
TEMPLATE_DIRECTORY = APP_DIRECTORY / "document_templates"
LOGO_PATH = APP_DIRECTORY / "static" / "images" / "logo-association.png"

templates = Environment(
    loader=FileSystemLoader(TEMPLATE_DIRECTORY),
    autoescape=select_autoescape(("html", "xml")),
    trim_blocks=True,
    lstrip_blocks=True,
)


def format_euros(centimes):
    return f"{centimes // 100},{centimes % 100:02d} €"


def format_date(value):
    return date.fromisoformat(value).strftime("%d/%m/%Y")


def preparer_lignes(lignes):
    durees = {60: "1 h", 90: "1 h 30", 120: "2 h"}
    return [
        {
            "description": f"{ligne['conference_titre']} ({durees[ligne['duree_minutes']]})",
            "tarif_unitaire": format_euros(ligne["tarif_unitaire_centimes"]),
            "nombre_eleves": ligne["nombre_eleves"],
            "quantite": ligne["quantite"],
            "total": format_euros(ligne["total_centimes"]),
        }
        for ligne in lignes
    ]


def _generer_pdf(nom_template, contexte, chemin_pdf, nom_style="documents.css"):
    if os.name == "nt" and not os.environ.get("WEASYPRINT_DLL_DIRECTORIES"):
        racine_msys2 = Path(os.environ.get("MSYS2_ROOT", r"C:\msys64"))
        dossier_dll = racine_msys2 / "ucrt64" / "bin"
        if dossier_dll.is_dir():
            os.environ["WEASYPRINT_DLL_DIRECTORIES"] = str(dossier_dll)

    from weasyprint import CSS, HTML

    chemin_pdf = Path(chemin_pdf)
    chemin_pdf.parent.mkdir(parents=True, exist_ok=True)
    html = templates.get_template(nom_template).render(**contexte)
    feuille_style = CSS(filename=str(TEMPLATE_DIRECTORY / nom_style))
    HTML(string=html, base_url=str(APP_DIRECTORY)).write_pdf(
        target=str(chemin_pdf), stylesheets=[feuille_style]
    )
    return chemin_pdf


def generer_pdf_devis(devis, lignes, chemin_pdf):
    contexte = {
        "document": {
            "type": "DEVIS",
            "numero": devis["numero"],
            "date_emission": format_date(devis["date_emission"]),
            "date_validite": format_date(devis["date_validite"]),
        },
        "association": {
            "nom": devis["association_nom"],
            "siret": devis["association_siret"],
            "email": devis["association_email"],
            "site_web": devis["association_site_web"],
            "adresse": devis["association_adresse"],
            "iban": devis["association_iban"],
            "bic": devis["association_bic"],
            "conditions_paiement": devis["association_conditions_paiement"],
        },
        "destinataire": {
            "enseignant": f"{devis['enseignant_titre']} {devis['enseignant_prenom']} {devis['enseignant_nom']}",
            "etablissement": devis["etablissement_nom"],
            "adresse": devis["etablissement_adresse"],
            "postal": f"{devis['etablissement_code_postal']} {devis['etablissement_ville']}",
        },
        "lignes": preparer_lignes(lignes),
        "total": format_euros(devis["total_centimes"]),
        "logo_uri": LOGO_PATH.as_uri(),
    }
    return _generer_pdf("devis.html", contexte, chemin_pdf)


def generer_pdf_facture(devis, facture, lignes, chemin_pdf):
    contexte = {
        "document": {
            "type": "FACTURE",
            "numero": facture["numero"],
            "date_emission": format_date(facture["date_emission"]),
        },
        "association": {
            "nom": devis["association_nom"],
            "siret": devis["association_siret"],
            "email": devis["association_email"],
            "site_web": devis["association_site_web"],
            "adresse": devis["association_adresse"],
        },
        "destinataire": {
            "enseignant": f"{devis['enseignant_titre']} {devis['enseignant_prenom']} {devis['enseignant_nom']}",
            "etablissement": devis["etablissement_nom"],
            "adresse": devis["etablissement_adresse"],
            "postal": f"{devis['etablissement_code_postal']} {devis['etablissement_ville']}",
        },
        "lignes": preparer_lignes(lignes),
        "total": format_euros(devis["total_centimes"]),
        "logo_uri": LOGO_PATH.as_uri(),
    }
    return _generer_pdf("facture.html", contexte, chemin_pdf)


def generer_pdf_attestation_conference(devis, lignes, chemin_pdf):
    seances = []
    durees = {60: "1 h", 90: "1 h 30", 120: "2 h"}
    total_seances = sum(ligne["quantite"] for ligne in lignes)
    for ligne in lignes:
        for numero_seance in range(1, ligne["quantite"] + 1):
            numero_page = len(seances) + 1
            seances.append({
                "conference": ligne["conference_titre"],
                "duree": durees[ligne["duree_minutes"]],
                "numero": numero_page,
                "total": total_seances,
                "numero_document": f"{devis['numero']}-{numero_page:02d}",
            })

    contexte = {
        "etablissement": devis["etablissement_nom"],
        "enseignant": f"{devis['enseignant_titre']} {devis['enseignant_prenom']} {devis['enseignant_nom']}",
        "seances": seances,
    }
    return _generer_pdf(
        "attestation_conference.html", contexte, chemin_pdf,
        "attestation_conference.css",
    )
