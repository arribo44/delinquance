"""Non-régression : les totaux calculés à partir de la base communale doivent
reproduire la base départementale officielle publiée par le SSMSI
(fichier DATAS/delinquance_dep_*.csv, téléchargé par DATAS/telecharger.py)."""

import unittest

from django.conf import settings
from django.test import SimpleTestCase

from donnees.base import requete_lignes

FICHIERS_DEP = sorted((settings.BASE_DIR / "DATAS").glob("delinquance_dep_*.csv"))


@unittest.skipUnless(FICHIERS_DEP, "base départementale officielle absente (lancer DATAS/telecharger.py)")
class TotauxOfficielsTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Le CSV officiel est lu en Python (la base DuckDB n'a pas accès aux fichiers)
        import pandas as pd
        off = pd.read_csv(FICHIERS_DEP[-1], sep=";", decimal=",", dtype={"Code_departement": str})
        nous = requete_lignes("""
            SELECT COD_DPT, annee, indicateur, sum(coalesce(nombre, complement_info_nombre))
            FROM delinquance WHERE NOT est_arrondissement GROUP BY ALL
        """)
        nous = pd.DataFrame(nous, columns=["Code_departement", "annee", "indicateur", "calcule"])
        cls.comparaison = off.merge(nous, on=["Code_departement", "annee", "indicateur"], how="inner")

    def test_toutes_les_lignes_comparees(self):
        self.assertGreater(len(self.comparaison), 15_000)

    def test_totaux_identiques_hors_mis_en_cause(self):
        c = self.comparaison[self.comparaison["unite_de_compte"] != "Mis en cause"]
        ecart = (c["calcule"] - c["nombre"]).abs()
        self.assertLess(ecart.max(), 0.01, c.loc[ecart.idxmax()].to_dict())

    def test_mis_en_cause_legerement_surestimes(self):
        # Une personne peut être mise en cause dans plusieurs communes : environ +0,3 %
        c = self.comparaison[self.comparaison["unite_de_compte"] == "Mis en cause"]
        ecart_global = c["calcule"].sum() / c["nombre"].sum() - 1
        self.assertGreaterEqual(ecart_global, 0)
        self.assertLess(ecart_global, 0.01)
