"""
Vérification de la fraîcheur des données auprès de data.gouv.fr.

Le SHA-1 du fichier parquet ayant servi à construire la base (table metadonnees)
est comparé à celui de la ressource publiée (client partagé donnees.datagouv,
réponse mise en cache) ; l'affichage des pages n'attend jamais data.gouv.fr.
"""

from django.conf import settings

from . import datagouv, requetes


def verifier():
    meta = requetes.metadonnees()
    local = {
        "fichier": meta.get("source_fichier"),
        "sha1": meta.get("source_sha1"),
        "construction": meta.get("date_construction"),
    }
    if not settings.DATAGOUV_VERIFIER:
        return {"statut": "desactive", "local": local}
    try:
        jeu, perime = datagouv.jeu_de_donnees()
    except datagouv.DataGouvIndisponible:
        return {"statut": "inconnu", "local": local}

    ressource = datagouv.ressource_parquet_communale(jeu)
    statut, distant = "inconnu", None
    if ressource:
        distant = {"titre": ressource.titre, "maj": ressource.maj, "sha1": ressource.sha1}
        if ressource.sha1 and local["sha1"]:
            statut = "a_jour" if ressource.sha1 == local["sha1"] else "nouvelle_version"
    return {"statut": statut, "local": local, "distant": distant, "liste_ancienne": perime}
