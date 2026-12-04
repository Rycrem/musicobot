"""Lissage en arrière-plan et recherches d'avance : l'ordre des erreurs et la fin des travaux doivent rester fiables.
Lancer : python -m unittest discover tests   (nécessite mutagen et aiohttp)"""
import os
import sys
import threading
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DOSSIER", "/tmp/music")
try:
    import yt_dlp  # noqa: F401
except ImportError:
    stub = types.ModuleType("yt_dlp")
    stub.utils = types.ModuleType("yt_dlp.utils")
    stub.utils.DownloadCancelled = type("DownloadCancelled", (Exception,), {})
    sys.modules.update({"yt_dlp": stub, "yt_dlp.utils": stub.utils})

import loudness  # noqa: E402
import playlist as dl  # noqa: E402


class FauxJournal:
    def __init__(self):
        self.lignes = []
        self.perime = False

    def info(self, m):
        self.lignes.append(("info", m))

    def warning(self, m):
        self.lignes.append(("warning", m))

    def error(self, m):
        self.lignes.append(("error", m))


class JournalDiffere(unittest.TestCase):
    def test_rejoue_dans_l_ordre(self):
        d, j = dl.JournalDiffere(), FauxJournal()
        d.info("a")
        d.warning("b")
        d.error("c")
        d.debug("ignoré")
        self.assertEqual(j.lignes, [])
        d.rejouer(j)
        self.assertEqual(j.lignes, [("info", "a"), ("warning", "b"), ("error", "c")])


class Anticipation(unittest.TestCase):
    def setUp(self):
        self.appels = []
        self.vrai = dl.choisir_video

        def faux(entree, journal):
            self.appels.append((entree["n"], threading.current_thread().name))
            if entree["n"] == 2:
                journal.error("YouTube refuse")
                raise dl.AucuneVideo("introuvable")
            journal.info(f"cherché {entree['n']}")
            return f"url{entree['n']}"
        dl.choisir_video = faux
        self.entrees = [{"n": n, "choisir": lambda r: None} for n in range(5)]

    def tearDown(self):
        dl.choisir_video = self.vrai

    def test_resultat_et_messages_rejoues_a_l_arrivee(self):
        r = dl.RechercheAnticipee(self.entrees, profondeur=2)
        j = FauxJournal()
        r.lancer(0)   # cherche 1 et 2 d'avance
        self.assertEqual(r.obtenir(0, j), "url0")   # la 0 est cherchée en direct
        self.assertEqual(r.obtenir(1, j), "url1")
        self.assertEqual(j.lignes, [("info", "cherché 0"), ("info", "cherché 1")])
        r.arreter()

    def test_erreur_d_avance_relancee_pour_la_bonne_musique(self):
        r = dl.RechercheAnticipee(self.entrees, profondeur=2)
        r.lancer(0)
        j = FauxJournal()
        with self.assertRaises(dl.AucuneVideo):
            r.obtenir(2, j)
        self.assertEqual(j.lignes, [("error", "YouTube refuse")])   # compté seulement maintenant, pas à la 1
        r.arreter()

    def test_pas_de_nouvelle_recherche_d_avance_pour_un_nouvel_essai(self):
        r = dl.RechercheAnticipee(self.entrees, profondeur=1)
        r.lancer(0)
        r.obtenir(1, FauxJournal())
        r.lancer(0)   # essai à nouveau : 1 a déjà été soumise
        self.assertNotIn(1, r.futurs)
        self.assertEqual(r.obtenir(1, FauxJournal()), "url1")   # direct
        r.arreter()

    def test_desactivee(self):
        r = dl.RechercheAnticipee(self.entrees, profondeur=0)
        r.lancer(0)
        self.assertEqual(r.futurs, {})
        self.assertEqual(r.obtenir(3, FauxJournal()), "url3")


class LissageArriere(unittest.TestCase):
    def setUp(self):
        self.vrai = loudness.lisser
        self.vus = []

    def tearDown(self):
        loudness.lisser = self.vrai

    def test_toutes_les_musiques_lissees_avant_la_fin(self):
        def faux(chemin, cible=None):
            time.sleep(0.05)
            self.vus.append(chemin)
            return loudness.Resultat("lisse", avant=-20.0, apres=-14.0)
        loudness.lisser = faux
        l = dl.LissageArriere("t", None, travailleurs=2)
        for n in range(6):
            l.ajouter(f"/m/{n}.m4a")
        l.terminer()
        self.assertEqual(sorted(self.vus), [f"/m/{n}.m4a" for n in range(6)])

    def test_une_erreur_ne_bloque_pas_les_suivantes(self):
        def faux(chemin, cible=None):
            if chemin.endswith("1.m4a"):
                raise RuntimeError("ffmpeg")
            self.vus.append(chemin)
            return loudness.Resultat("deja", avant=-14.0)
        loudness.lisser = faux
        l = dl.LissageArriere("t", None, travailleurs=1)
        for n in range(3):
            l.ajouter(f"/m/{n}.m4a")
        l.terminer()
        self.assertEqual(self.vus, ["/m/0.m4a", "/m/2.m4a"])

    def test_annulation_abandonne_celles_qui_n_ont_pas_commence(self):
        suivi = types.SimpleNamespace(annule=False, maj=lambda **k: None)

        def faux(chemin, cible=None):
            self.vus.append(chemin)
            suivi.annule = True   # annulé pendant la première
            return loudness.Resultat("lisse", avant=-20.0, apres=-14.0)
        loudness.lisser = faux
        l = dl.LissageArriere("t", suivi, travailleurs=1)
        for n in range(4):
            l.ajouter(f"/m/{n}.m4a")
        l.terminer()
        self.assertEqual(self.vus, ["/m/0.m4a"])


if __name__ == "__main__":
    unittest.main()
