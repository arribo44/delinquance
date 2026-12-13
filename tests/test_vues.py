"""Tests des pages, de l'export et des protections de sécurité"""

import csv
import io
import json

import duckdb
from django.conf import settings
from django.core.cache import cache
from django.test import Client, SimpleTestCase, override_settings

from donnees.base import connexion, requete_lignes
from tableau.views import cellule_sure

SELECTION = "f=1&unite=Victime&annee=2025&type=Violences+sexuelles"


class PagesTests(SimpleTestCase):
    def setUp(self):
        cache.clear()  # remet à zéro les compteurs de limite de débit

    def test_pages_principales(self):
        for url in ["/", f"/?{SELECTION}&carte=nombre", "/communes/", "/communes/?q=lyon",
                    "/communes/69123/", f"/communes/69123/?{SELECTION}", "/explorateur/"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_vue_par_defaut_sur_toute_la_france(self):
        reponse = self.client.get("/")
        self.assertContains(reponse, "tous les départements")
        self.assertEqual(reponse.context["f"].deps, ())

    def test_selection_vide(self):
        reponse = self.client.get("/?f=1&unite=Victime")
        self.assertContains(reponse, "Sélectionner au moins une année")

    def test_commune_inconnue(self):
        self.assertEqual(self.client.get("/communes/99999/").status_code, 404)
        self.assertEqual(self.client.get("/communes/abc/").status_code, 404)

    def test_fiche_commune_compare_a_la_strate(self):
        reponse = self.client.get(f"/communes/69123/?{SELECTION}")
        niveaux = [c["niveau"] for c in reponse.context["comparaisons"]]
        self.assertEqual(niveaux[:2], ["Département", "France"])
        self.assertIn("Communes de plus de 200 000 habitants", niveaux)

    def test_top_sans_arrondissements(self):
        reponse = self.client.get(f"/?{SELECTION}&dep=75")
        codes = {ligne["CODGEO_2026"] for ligne in reponse.context["top"]}
        self.assertEqual(codes, {"75056"})

    def test_api_communes(self):
        donnees = self.client.get("/api/communes?q=marseille").json()
        self.assertEqual(donnees["resultats"][0]["code"], "13055")
        self.assertEqual(self.client.get("/api/communes?q=x").json(), {"resultats": []})


class ExportTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def lire(self, reponse):
        texte = b"".join(reponse.streaming_content).decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(texte)))

    def test_export_colonnes_et_arrondissements(self):
        reponse = self.client.get(f"/export.csv?{SELECTION}&dep=75")
        self.assertEqual(reponse.status_code, 200)
        self.assertIn("attachment", reponse["Content-Disposition"])
        lignes = self.lire(reponse)
        self.assertEqual(len(lignes), 21)  # Paris + 20 arrondissements
        for colonne in ("CODGEO_2026", "est_arrondissement", "est_diffuse", "complement_info_nombre"):
            self.assertIn(colonne, lignes[0])
        paris = [ligne for ligne in lignes if ligne["est_arrondissement"] == "False"]
        self.assertEqual([ligne["CODGEO_2026"] for ligne in paris], ["75056"])

    @override_settings(EXPORT_MAX_LIGNES=10)
    def test_export_trop_volumineux_refuse(self):
        self.assertEqual(self.client.get(f"/export.csv?{SELECTION}").status_code, 413)

    def test_injection_csv_neutralisee(self):
        self.assertEqual(cellule_sure("=CMD()"), "'=CMD()")
        self.assertEqual(cellule_sure("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(cellule_sure("Lyon"), "Lyon")
        self.assertEqual(cellule_sure(-3), -3)


class SecuriteTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_entetes_de_securite(self):
        reponse = self.client.get("/")
        csp = reponse["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe", csp)
        self.assertEqual(reponse["X-Frame-Options"], "DENY")
        self.assertEqual(reponse["X-Content-Type-Options"], "nosniff")
        self.assertIn("Permissions-Policy", reponse)

    def test_aucun_script_ni_style_en_ligne(self):
        html = self.client.get(f"/?{SELECTION}").content.decode()
        self.assertNotIn("<style", html)
        self.assertNotIn(" style=", html)
        self.assertNotIn(" onclick=", html)
        # Seuls des scripts externes ou des blocs de données JSON
        for morceau in html.split("<script")[1:]:
            entete = morceau.split(">", 1)[0]
            self.assertTrue("src=" in entete or 'type="application/json"' in entete, entete)

    def test_hote_inconnu_refuse(self):
        # Protection contre le DNS rebinding : ALLOWED_HOSTS
        self.assertEqual(self.client.get("/", HTTP_HOST="attaquant.example").status_code, 400)

    def test_duckdb_sans_acces_aux_fichiers(self):
        with self.assertRaises(duckdb.Error):
            requete_lignes("SELECT * FROM read_csv('/etc/passwd')")
        with self.assertRaises(duckdb.Error):
            connexion().execute("SET enable_external_access = true")

    @override_settings(LIMITES_DEBIT={"/api/": (3, 60)})
    def test_limite_de_debit(self):
        client = Client()
        codes = [client.get("/api/communes?q=lyon").status_code for _ in range(5)]
        self.assertEqual(codes, [200, 200, 200, 429, 429])


class ExplorateurTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.client = Client(enforce_csrf_checks=True)
        page = self.client.get("/explorateur/")
        self.jeton = str(page.context["csrf_token"])

    def post(self, chemin, corps, **kwargs):
        donnees = corps if isinstance(corps, (str, bytes)) else json.dumps(corps)
        options = {"content_type": "application/json", "HTTP_X_CSRFTOKEN": self.jeton}
        options.update(kwargs)
        return self.client.post(f"/explorateur/api/{chemin}", donnees, **options)

    def test_lignes_et_facettes(self):
        reponse = self.post("rows", {"table": "delinquance_communes", "limit": 5,
                                     "filters": {"annee": {"values": [2025]}, "nom_commune": {"contains": "lyon"}},
                                     "sort": [{"col": "nombre", "dir": "desc"}]})
        self.assertEqual(reponse.status_code, 200, reponse.content)
        self.assertEqual(len(reponse.json()["rows"]), 5)
        facettes = self.post("facets", {"table": "familles", "filters": {}}).json()
        self.assertIn("famille", facettes)

    def test_csrf_obligatoire(self):
        reponse = self.client.post("/explorateur/api/rows", "{}", content_type="application/json")
        self.assertEqual(reponse.status_code, 403)

    def test_json_obligatoire(self):
        self.assertEqual(self.post("rows", "{}", content_type="text/plain").status_code, 400)

    def test_corps_trop_volumineux(self):
        reponse = self.post("rows", {"table": "a" * 70_000})
        self.assertEqual(reponse.status_code, 413)

    def test_identifiants_inconnus_refuses(self):
        for corps in [{"table": "delinquance; DROP TABLE x"},
                      {"table": "delinquance", "filters": {'x" OR 1=1 --': {"contains": "a"}}},
                      {"table": "delinquance", "sort": [{"col": "1; --"}]},
                      {"table": "delinquance", "filters": {"annee": {"values": [{"a": 1}]}}},
                      {"table": "delinquance", "filters": {"nombre": {"min": "nan"}}},
                      {"table": "delinquance", "filters": {"annee": {"values": list(range(500))}}},
                      {"table": "delinquance", "limit": "abc"}]:
            with self.subTest(corps=corps):
                reponse = self.post("rows", corps)
                self.assertEqual(reponse.status_code, 400)
                self.assertNotIn("DuckDB", reponse.json()["error"])

    def test_offset_borne(self):
        reponse = self.post("rows", {"table": "familles", "offset": 10**12})
        self.assertEqual(reponse.status_code, 200)
        self.assertLess(reponse.json()["offset"], 100)

    def test_methode_get_refusee_sur_api_post(self):
        self.assertEqual(self.client.get("/explorateur/api/rows").status_code, 405)


class PagesErreurTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_404_thematique(self):
        reponse = self.client.get("/communes/99999/")
        self.assertEqual(reponse.status_code, 404)
        self.assertTemplateUsed(reponse, "erreurs/404.html")
        self.assertContains(reponse, "Dossier introuvable", status_code=404)
        self.assertContains(reponse, 'action="/communes/"', status_code=404)
        # Pas de bibliothèques de graphiques sur les pages d'erreur
        self.assertNotContains(reponse, "vega", status_code=404)

    def test_404_chemin_echappe(self):
        reponse = self.client.get("/<script>alert(1)</script>")
        self.assertNotContains(reponse, "<script>alert", status_code=404)

    def test_400_hote_refuse(self):
        reponse = self.client.get("/", HTTP_HOST="pirate.example")
        self.assertEqual(reponse.status_code, 400)
        self.assertTemplateUsed(reponse, "erreurs/400.html")
        self.assertContains(reponse, "Demande non conforme", status_code=400)
        self.assertNotContains(reponse, "pirate.example", status_code=400)  # hôte jamais réaffiché
        self.assertIn("Content-Security-Policy", reponse)

    def test_400_api_json(self):
        reponse = self.client.get("/api/communes?q=lyon", HTTP_HOST="pirate.example")
        self.assertEqual(reponse.status_code, 400)
        self.assertEqual(reponse.json()["error"], "Requête invalide.")

    def test_403_csrf_page(self):
        reponse = Client(enforce_csrf_checks=True).post("/communes/")
        self.assertEqual(reponse.status_code, 403)
        self.assertTemplateUsed(reponse, "erreurs/403.html")
        self.assertContains(reponse, "Session expirée", status_code=403)
        self.assertNotContains(reponse, "CSRF cookie", status_code=403)  # raison technique non affichée

    def test_403_csrf_api_json(self):
        reponse = Client(enforce_csrf_checks=True).post(
            "/explorateur/api/rows", data="{}", content_type="application/json")
        self.assertEqual(reponse.status_code, 403)
        self.assertEqual(reponse.json()["error"], "Jeton de sécurité expiré : recharger la page.")

    def test_403_acces_refuse(self):
        from django.test import RequestFactory

        from tableau.views import acces_refuse
        reponse = acces_refuse(RequestFactory().get("/"))
        self.assertEqual(reponse.status_code, 403)
        self.assertIn("Accès refusé", reponse.content.decode())

    @override_settings(LIMITES_DEBIT={"/export.csv": (1, 60)})
    def test_429_limite_debit(self):
        from django.test import RequestFactory

        from config.middleware import LimiteDebitMiddleware
        mw = LimiteDebitMiddleware(lambda r: None)
        rf = RequestFactory()
        self.assertIsNone(mw(rf.get("/export.csv")))
        reponse = mw(rf.get("/export.csv"))
        self.assertEqual(reponse.status_code, 429)
        self.assertEqual(reponse["Retry-After"], "60")
        self.assertIn("Trop de demandes", reponse.content.decode())
        self.assertIn("une minute", reponse.content.decode())

    @override_settings(LIMITES_DEBIT={"/api/": (1, 60)})
    def test_429_api_json(self):
        self.client.get("/api/communes?q=ly")
        reponse = self.client.get("/api/communes?q=ly")
        self.assertEqual(reponse.status_code, 429)
        self.assertIn("error", reponse.json())

    def test_429_exports_simultanes(self):
        from unittest import mock
        with mock.patch("tableau.views._exports.acquire", return_value=False), \
                mock.patch("donnees.requetes.compter_export", return_value=10):
            reponse = self.client.get("/export.csv")
        self.assertEqual(reponse.status_code, 429)
        self.assertEqual(reponse["Retry-After"], "30")
        self.assertContains(reponse, "Exports en file d'attente", status_code=429)

    def test_500_thematique(self):
        from django.test import RequestFactory

        from tableau.views import erreur_serveur
        reponse = erreur_serveur(RequestFactory().get("/"))
        self.assertEqual(reponse.status_code, 500)
        self.assertIn("Incident technique", reponse.content.decode())

    @override_settings(DUCKDB_FILE=settings.BASE_DIR / "DATAS" / "absente.duckdb")
    def test_503_base_absente(self):
        reponse = self.client.get("/")
        self.assertEqual(reponse.status_code, 503)
        self.assertEqual(reponse["Retry-After"], "300")
        self.assertContains(reponse, "Données en cours d'actualisation", status_code=503)
        self.assertNotContains(reponse, "telecharger.py", status_code=503)  # pas de détail interne
        api = self.client.get("/api/communes?q=lyon")
        self.assertEqual(api.status_code, 503)
        self.assertEqual(api.json()["error"], "Les données sont en cours de préparation ou de mise à jour.")

    def test_503_delai_depasse(self):
        from unittest import mock

        from donnees.base import DelaiDepasse
        with mock.patch("donnees.requetes.classement", side_effect=DelaiDepasse()):
            reponse = self.client.get("/communes/")
        self.assertEqual(reponse.status_code, 503)
        self.assertEqual(reponse["Retry-After"], "30")
        self.assertContains(reponse, "Calcul trop long", status_code=503)


class ThemeTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_theme_par_defaut(self):
        reponse = self.client.get("/sources/")
        self.assertContains(reponse, '<html lang="fr" data-theme="scene">')
        self.assertContains(reponse, '<option value="scene" selected>')
        self.assertIn("Cookie", reponse["Vary"])

    def test_theme_du_cookie(self):
        self.client.cookies["theme"] = "dossier"
        reponse = self.client.get("/sources/")
        self.assertContains(reponse, 'data-theme="dossier"')
        self.assertContains(reponse, '<option value="dossier" selected>')

    def test_cookie_inconnu_ignore(self):
        self.client.cookies["theme"] = '"><script>alert(1)</script>'
        reponse = self.client.get("/sources/")
        self.assertContains(reponse, 'data-theme="scene"')
        self.assertNotContains(reponse, "<script>alert")

    def test_choix_sans_javascript(self):
        reponse = self.client.get("/theme/", {"t": "dossier", "suivant": "/communes/?annees=2024"})
        self.assertEqual(reponse.status_code, 302)
        self.assertEqual(reponse["Location"], "/communes/?annees=2024")
        cookie = reponse.cookies["theme"]
        self.assertEqual(cookie.value, "dossier")
        self.assertEqual(cookie["samesite"], "Lax")

    def test_theme_inconnu_pas_de_cookie(self):
        reponse = self.client.get("/theme/", {"t": "pirate", "suivant": "/"})
        self.assertEqual(reponse.status_code, 302)
        self.assertNotIn("theme", reponse.cookies)

    def test_pas_de_redirection_ouverte(self):
        for suivant in ["//pirate.example/", "https://pirate.example/", "/\\pirate.example", "javascript:alert(1)"]:
            reponse = self.client.get("/theme/", {"t": "clair", "suivant": suivant})
            self.assertEqual(reponse["Location"], "/", suivant)

    def test_explorateur_theme(self):
        self.client.cookies["theme"] = "commandement"
        reponse = self.client.get("/explorateur/")
        self.assertContains(reponse, 'data-theme="commandement"')

    def test_erreurs_suivent_le_theme(self):
        self.client.cookies["theme"] = "dossier"
        reponse = self.client.get("/communes/99999/")
        self.assertContains(reponse, 'data-theme="dossier"', status_code=404)


class VersionTests(SimpleTestCase):
    def test_version_affichee(self):
        version = (settings.BASE_DIR / "VERSION").read_text().strip()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertContains(self.client.get("/sources/"), f'<p class="version">Version {version}</p>')
        self.assertContains(self.client.get("/communes/99999/"), f"Version {version}", status_code=404)
        self.assertContains(self.client.get("/explorateur/"), f"Version {version}")
