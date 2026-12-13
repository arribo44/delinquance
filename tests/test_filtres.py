from django.http import QueryDict
from django.test import SimpleTestCase

from donnees import requetes
from donnees.filtres import NB_TYPES_DEFAUT, libelles, lire_filtres
from donnees.texte import normaliser


def q(texte):
    return QueryDict(texte)


class FiltresTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.opts = requetes.options()

    def test_valeurs_par_defaut_tous_departements(self):
        f = lire_filtres(q(""), self.opts)
        self.assertEqual(f.deps, ())  # aucun filtre = toute la France
        self.assertEqual(list(f.annees), self.opts["annees"])
        self.assertEqual(f.unite, "Victime")
        self.assertEqual(len(f.indicateurs), NB_TYPES_DEFAUT)

    def test_valeurs_inconnues_ignorees(self):
        f = lire_filtres(q("f=1&unite=Inconnue&annee=1900&annee=2025&dep=999&dep=75"
                           "&type=DROP TABLE&type=Violences sexuelles&region=Atlantide"), self.opts)
        self.assertEqual(f.unite, "Victime")
        self.assertEqual(f.annees, (2025,))
        self.assertEqual(f.deps, ("75",))
        self.assertEqual(f.regions, ())
        self.assertEqual(f.indicateurs, ("Violences sexuelles",))

    def test_type_d_une_autre_unite_refuse(self):
        f = lire_filtres(q("f=1&unite=Victime&annee=2025&type=Cambriolages de logement"), self.opts)
        self.assertEqual(f.indicateurs, ())
        self.assertFalse(f.complet)

    def test_changement_d_unite_reinitialise_les_types(self):
        f = lire_filtres(q("f=1&unite=Infraction&unite_prec=Victime&annee=2025&type=Violences sexuelles"),
                         self.opts)
        self.assertEqual(f.unite, "Infraction")
        self.assertEqual(len(f.indicateurs), NB_TYPES_DEFAUT)
        self.assertTrue(all(self.opts["unite_par_indicateur"][i] == "Infraction" for i in f.indicateurs))

    def test_types_hors_familles_retires(self):
        f = lire_filtres(q("f=1&unite=Victime&annee=2025&famille=Fraudes&type=Violences sexuelles"
                           "&type=Escroqueries et fraudes aux moyens de paiement"), self.opts)
        self.assertEqual(f.indicateurs, ("Escroqueries et fraudes aux moyens de paiement",))
        self.assertTrue(f.avertissements)

    def test_departements_restreints_aux_regions(self):
        f = lire_filtres(q("f=1&unite=Victime&annee=2025&region=Bretagne&dep=75&dep=29"), self.opts)
        self.assertEqual(f.deps, ("29",))

    def test_url_partageable_aller_retour(self):
        f = lire_filtres(q("f=1&unite=Véhicule&annee=2024&dep=13&type=Vols de véhicule"), self.opts)
        self.assertEqual(lire_filtres(QueryDict(f.query_string()), self.opts), f)

    def test_libelles(self):
        f = lire_filtres(q("f=1&unite=Infraction&annee=2025&type=Cambriolages de logement"), self.opts)
        lib = libelles(f)
        self.assertEqual(lib["nombre_label"], "Nombre d'infractions")
        self.assertEqual(lib["taux_label"], "pour 1000 logements")

    def test_normaliser(self):
        self.assertEqual(normaliser("  L'Haÿ-les-Roses "), "l hay les roses")


class RechercheCommunesTests(SimpleTestCase):
    def test_nom_exact_en_premier(self):
        self.assertEqual(requetes.rechercher_communes("lyon")[0]["code"], "69123")

    def test_code_insee(self):
        self.assertEqual(requetes.rechercher_communes("75056")[0]["nom"], "Paris")

    def test_sans_accents(self):
        noms = [r["nom"] for r in requetes.rechercher_communes("saint etienne")]
        self.assertIn("Saint-Étienne", noms)

    def test_terme_trop_court(self):
        self.assertEqual(requetes.rechercher_communes("a"), [])
