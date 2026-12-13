"""
Lecture et validation des filtres passés dans l'URL (GET).

Les filtres étant dans l'URL, toute vue est partageable par simple lien.
Seules les valeurs présentes dans la base sont retenues : une valeur inconnue
est ignorée, elle n'atteint jamais le SQL.
"""

from dataclasses import dataclass, field
from urllib.parse import urlencode

UNITE_LIBELLES = {
    "Victime": "victimes",
    "Victime entendue": "victimes entendues",
    "Infraction": "infractions",
    "Véhicule": "véhicules",
    "Mis en cause": "mis en cause",
}
UNITE_DEFAUT = "Victime"
NB_TYPES_DEFAUT = 3


@dataclass(frozen=True)
class Filtres:
    annees: tuple
    unite: str
    regions: tuple = ()
    deps: tuple = ()
    familles: tuple = ()
    indicateurs: tuple = ()
    # Informations d'affichage, hors clé de cache
    familles_deduites: tuple = field(default=(), compare=False, hash=False)
    avertissements: tuple = field(default=(), compare=False, hash=False)

    @property
    def complet(self):
        """Au moins une année et un type : sinon aucune donnée n'est sélectionnée"""
        return bool(self.annees) and bool(self.indicateurs)

    def parametres(self):
        """Liste (clé, valeur) pour reconstruire l'URL de cette sélection"""
        p = [("f", "1"), ("unite", self.unite)]
        p += [("annee", a) for a in self.annees]
        p += [("region", r) for r in self.regions]
        p += [("dep", d) for d in self.deps]
        p += [("famille", fa) for fa in self.familles]
        p += [("type", i) for i in self.indicateurs]
        return p

    def query_string(self):
        return urlencode(self.parametres())


def indicateurs_de(options, unite):
    return [i for i in options["indicateurs"] if options["unite_par_indicateur"].get(i) == unite]


def lire_filtres(get, options):
    """Construit un objet Filtres à partir de request.GET.

    Sans le paramètre f=1 (première visite), les valeurs par défaut s'appliquent :
    toutes les années, tous les départements, unité « Victime » et ses 3 premiers types.
    """
    soumis = get.get("f") == "1"
    avertissements = []

    def valeurs(nom, autorisees):
        autorisees = list(autorisees)
        demandees = set(get.getlist(nom))
        return tuple(v for v in autorisees if str(v) in demandees)

    annees = valeurs("annee", options["annees"]) if soumis else tuple(options["annees"])

    unites_dispo = [u for u in UNITE_LIBELLES if u in options["unites"]]
    unite = get.get("unite")
    if unite not in unites_dispo:
        unite = UNITE_DEFAUT if UNITE_DEFAUT in unites_dispo else unites_dispo[0]
    indicateurs_unite = indicateurs_de(options, unite)

    regions = valeurs("region", options["regions"])
    deps_dispo = [d["DEP"] for d in options["deps"] if not regions or d["LIB_REGION"] in regions]
    deps = valeurs("dep", deps_dispo)

    familles_unite = [fa for fa in options["familles"]
                      if any(i in indicateurs_unite for i in options["familles_mapping"].get(fa, []))]

    # Changement d'unité : les types et familles choisis n'existent pas dans la nouvelle unité
    unite_prec = get.get("unite_prec")
    changement_unite = soumis and unite_prec is not None and unite_prec != unite
    if not soumis or changement_unite:
        familles = ()
        indicateurs = tuple(indicateurs_unite[:NB_TYPES_DEFAUT])
    else:
        familles = valeurs("famille", familles_unite)
        indicateurs = valeurs("type", indicateurs_unite)

    famille_de = options["famille_par_indicateur"]
    if familles and indicateurs:
        incompatibles = [i for i in indicateurs if famille_de.get(i) not in familles]
        if incompatibles:
            avertissements.append(
                "Types hors des familles choisies, désélectionnés : " + ", ".join(incompatibles))
            indicateurs = tuple(i for i in indicateurs if i not in incompatibles)

    familles_deduites = ()
    if indicateurs and not familles:
        familles_deduites = tuple(sorted({famille_de[i] for i in indicateurs if i in famille_de}))

    return Filtres(
        annees=annees, unite=unite, regions=regions, deps=deps, familles=familles,
        indicateurs=indicateurs, familles_deduites=familles_deduites,
        avertissements=tuple(avertissements),
    )


def libelles(f):
    """Libellés dépendant de l'unité et des types (« Nombre de victimes », base du taux…)"""
    unite_label = UNITE_LIBELLES.get(f.unite, f.unite.lower())
    de_unite = ("d'" if unite_label[0] in "aeiouyéèh" else "de ") + unite_label
    cambriolages = [i for i in f.indicateurs if i == "Cambriolages de logement"]
    if cambriolages and len(cambriolages) == len(f.indicateurs):
        taux_label = "pour 1000 logements"
    elif cambriolages:
        taux_label = "pour 1000 habitants ou logements"
    else:
        taux_label = "pour 1000 habitants"
    return {
        "unite_label": unite_label,
        "de_unite": de_unite,
        "nombre_label": f"Nombre {de_unite}",
        "taux_label": taux_label,
    }
