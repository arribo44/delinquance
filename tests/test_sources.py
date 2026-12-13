"""Page « Sources et téléchargements » et client data.gouv.fr"""

from unittest import mock

import requests
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from donnees import datagouv, requetes


def jeu_api(sha1_com=None, url_com=None):
    sha1_com = sha1_com or requetes.metadonnees()["source_sha1"]
    return {
        "title": "Bases statistiques de la délinquance",
        "organization": {"name": "Ministère de l'Intérieur"},
        "license": "lov2", "frequency": "annual",
        "temporal_coverage": {"start": "2016-01-01", "end": "2025-12-31"},
        "last_modified": "2026-07-09T12:00:00", "page": "https://www.data.gouv.fr/datasets/x/",
        "resources": [
            {"id": "1", "title": "COM - Base communale (fichier parquet)", "format": "parquet", "type": "main",
             "filesize": 16095547, "last_modified": "2026-07-09T12:00:00",
             "url": url_com or "https://static.data.gouv.fr/resources/x/com.parquet",
             "checksum": {"type": "sha1", "value": sha1_com}},
            {"id": "2", "title": "REG - Base régionale", "format": "csv", "type": "main", "filesize": 346163,
             "last_modified": "2026-07-09", "url": "https://static.data.gouv.fr/resources/x/reg.csv"},
            {"id": "3", "title": "Documentation - Bases statistiques", "format": "pdf", "type": "documentation",
             "filesize": 277329, "last_modified": "2026-07-09", "url": "https://static.data.gouv.fr/resources/x/doc.pdf"},
        ],
    }


def reponse(donnees):
    r = mock.Mock()
    r.raise_for_status.return_value = None
    r.json.return_value = donnees
    return r


class SourcesTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def get(self, donnees=None, **kwargs):
        with mock.patch("donnees.datagouv.requests.get", return_value=reponse(donnees or jeu_api()), **kwargs):
            return self.client.get("/sources/")

    def test_page_et_statuts(self):
        page = self.get()
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Base communale")
        self.assertContains(page, "Utilisé par ce site · à jour")
        self.assertContains(page, "Non utilisé par ce site")
        self.assertContains(page, "À lire en premier")
        self.assertContains(page, 'href="https://static.data.gouv.fr/resources/x/com.parquet"')
        self.assertContains(page, "/export.csv?")
        self.assertNotContains(page, "vega")  # pas de graphiques sur cette page

    def test_nouvelle_version_signalee(self):
        self.assertContains(self.get(jeu_api(sha1_com="0" * 40)), "Utilisé par ce site · nouvelle version")

    def test_lien_hors_data_gouv_jamais_affiche(self):
        for url in ["https://attaquant.example/com.parquet", "http://static.data.gouv.fr/x.parquet",
                    "javascript:alert(1)"]:
            with self.subTest(url=url):
                cache.clear()
                page = self.get(jeu_api(url_com=url))
                self.assertNotContains(page, url)
                self.assertContains(page, "lien indisponible")

    def test_titre_echappe(self):
        donnees = jeu_api()
        donnees["resources"][1]["title"] = "REG - <script>alert(1)</script>"
        self.assertNotContains(self.get(donnees), "<script>alert(1)")

    def test_api_injoignable_sans_copie(self):
        with mock.patch("donnees.datagouv.requests.get", side_effect=requests.ConnectionError("hors ligne")):
            page = self.client.get("/sources/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "momentanément injoignable")
        self.assertContains(page, "Télécharger la sélection (CSV)")  # l'export reste disponible

    def test_api_injoignable_copie_de_secours(self):
        self.get()                     # remplit le cache et la copie de secours
        cache.delete(datagouv.CLE_CACHE)
        with mock.patch("donnees.datagouv.requests.get", side_effect=requests.Timeout("lent")):
            page = self.client.get("/sources/")
        self.assertContains(page, "la liste ci-dessous est la dernière connue")
        self.assertContains(page, "Base communale")

    def test_un_seul_appel_grace_au_cache(self):
        with mock.patch("donnees.datagouv.requests.get", return_value=reponse(jeu_api())) as appel:
            self.client.get("/sources/")
            self.client.get("/sources/")
            self.client.get("/api/fraicheur")
        self.assertEqual(appel.call_count, 1)
        self.assertFalse(appel.call_args.kwargs["allow_redirects"])

    @override_settings(DATAGOUV_VERIFIER=False)
    def test_verification_desactivee(self):
        with mock.patch("donnees.datagouv.requests.get") as appel:
            page = self.client.get("/sources/")
        appel.assert_not_called()
        self.assertContains(page, "La consultation de data.gouv.fr est désactivée")


class FormatTests(SimpleTestCase):
    def test_taille_et_date(self):
        from tableau.templatetags.format_fr import date_fr, taille
        self.assertEqual(taille(16095547), "16,1 Mo")
        self.assertEqual(taille(174436049), "174 Mo")
        self.assertEqual(taille(None), "taille inconnue")
        self.assertEqual(date_fr("2026-07-09T12:00:00"), "9 juillet 2026")
        self.assertEqual(date_fr("2026-03-01"), "1er mars 2026")
