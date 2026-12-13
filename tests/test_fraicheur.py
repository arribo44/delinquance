from unittest import mock

import requests
from django.core.cache import cache
from django.test import SimpleTestCase

from donnees import fraicheur, requetes


def reponse_api(sha1):
    r = mock.Mock()
    r.raise_for_status.return_value = None
    r.json.return_value = {"resources": [
        {"format": "pdf", "title": "Documentation"},
        {"format": "parquet", "title": "COM - Base statistique communale (fichier parquet)",
         "last_modified": "2027-07-01T10:00:00", "checksum": {"type": "sha1", "value": sha1}},
    ]}
    return r


class FraicheurTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_a_jour(self):
        sha1 = requetes.metadonnees()["source_sha1"]
        with mock.patch("donnees.datagouv.requests.get", return_value=reponse_api(sha1)):
            self.assertEqual(fraicheur.verifier()["statut"], "a_jour")

    def test_nouvelle_version(self):
        with mock.patch("donnees.datagouv.requests.get", return_value=reponse_api("0" * 40)):
            resultat = fraicheur.verifier()
        self.assertEqual(resultat["statut"], "nouvelle_version")
        self.assertEqual(resultat["distant"]["maj"], "2027-07-01")

    def test_api_injoignable(self):
        with mock.patch("donnees.datagouv.requests.get", side_effect=requests.ConnectionError("hors ligne")):
            self.assertEqual(fraicheur.verifier()["statut"], "inconnu")

    def test_resultat_mis_en_cache(self):
        with mock.patch("donnees.datagouv.requests.get", return_value=reponse_api("0" * 40)) as appel:
            fraicheur.verifier()
            fraicheur.verifier()
        self.assertEqual(appel.call_count, 1)
