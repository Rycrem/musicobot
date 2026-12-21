"""Lissage de nuit : plage horaire, musiques reportées en journée, une seule à la fois.
Lancer : python -m unittest discover tests   (nécessite mutagen et aiohttp)"""
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime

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


def a(heure, minute=0):
    return datetime(2026, 12, 21, heure, minute)


class Fenetre(unittest.TestCase):
    def setUp(self):
        self.avant = dl.FENETRE_LISSAGE

    def tearDown(self):
        dl.FENETRE_LISSAGE = self.avant

    def test_lecture(self):
        self.assertEqual(dl._lire_fenetre("02:00-07:00"), (120, 420))
        self.assertEqual(dl._lire_fenetre(" 23:30 - 6:15 "), (1410, 375))
        for faux in ("", "02:00", "25:00-07:00", "02:60-07:00", "02:00-02:00", "nuit"):
            self.assertIsNone(dl._lire_fenetre(faux), faux)

    def test_sans_fenetre_toujours_autorise(self):
        dl.FENETRE_LISSAGE = None
        self.assertTrue(dl.dans_fenetre_lissage(a(14)))
        self.assertEqual(dl.secondes_avant_fenetre(a(14)), 0)

    def test_fenetre_dans_la_nuit(self):
        dl.FENETRE_LISSAGE = (120, 420)   # 02:00-07:00
        self.assertFalse(dl.dans_fenetre_lissage(a(1, 59)))
        self.assertTrue(dl.dans_fenetre_lissage(a(2)))
        self.assertTrue(dl.dans_fenetre_lissage(a(6, 59)))
        self.assertFalse(dl.dans_fenetre_lissage(a(7)))
        self.assertFalse(dl.dans_fenetre_lissage(a(14)))

    def test_fenetre_qui_passe_minuit(self):
        dl.FENETRE_LISSAGE = (23 * 60, 6 * 60)   # 23:00-06:00
        self.assertTrue(dl.dans_fenetre_lissage(a(23, 30)))
        self.assertTrue(dl.dans_fenetre_lissage(a(0, 10)))
        self.assertTrue(dl.dans_fenetre_lissage(a(5, 59)))
        self.assertFalse(dl.dans_fenetre_lissage(a(6)))
        self.assertFalse(dl.dans_fenetre_lissage(a(12)))

    def test_secondes_avant_le_debut(self):
        dl.FENETRE_LISSAGE = (120, 420)
        self.assertEqual(dl.secondes_avant_fenetre(a(1)), 3600)           # 01:00 -> 02:00
        self.assertEqual(dl.secondes_avant_fenetre(a(14)), 12 * 3600)     # 14:00 -> 02:00 le lendemain
        self.assertEqual(dl.secondes_avant_fenetre(a(3)), 0)              # déjà dedans


class Reportees(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.sauve = (dl.FICHIER_LISSAGE_ATTENTE, dl.FENETRE_LISSAGE, loudness.lisser, dl.log, dl.dans_fenetre_lissage)
        dl.FICHIER_LISSAGE_ATTENTE = os.path.join(self.dossier, "attente.txt")
        dl.FENETRE_LISSAGE = (120, 420)
        self.messages = []
        dl.log = self.messages.append
        self.lisses = []

        def faux_lisser(chemin, cible=-14.0, **kw):
            self.lisses.append(chemin)
            return loudness.Resultat("lisse", avant=-20.0, apres=-14.0)
        loudness.lisser = faux_lisser
        self.jour = True
        dl.dans_fenetre_lissage = lambda maintenant=None: not self.jour

    def tearDown(self):
        dl.FICHIER_LISSAGE_ATTENTE, dl.FENETRE_LISSAGE, loudness.lisser, dl.log, dl.dans_fenetre_lissage = self.sauve

    def musique(self, nom):
        chemin = os.path.join(self.dossier, nom)
        open(chemin, "w").close()
        return chemin

    def test_en_journee_le_lissage_est_reporte_pas_lance(self):
        m = self.musique("a.m4a")
        liss = dl.LissageArriere("Test", travailleurs=1)
        liss.ajouter(m)
        liss.terminer()
        self.assertEqual(self.lisses, [])
        self.assertEqual(dl.lire_lissage_en_attente(), [m])
        self.assertTrue(any("reporté à la nuit" in x for x in self.messages))

    def test_la_nuit_le_lissage_est_immediat(self):
        self.jour = False
        m = self.musique("a.m4a")
        liss = dl.LissageArriere("Test", travailleurs=1)
        liss.ajouter(m)
        liss.terminer()
        self.assertEqual(self.lisses, [m])
        self.assertEqual(dl.lire_lissage_en_attente(), [])

    def test_file_sans_doublon_et_retrait(self):
        for c in ("/x/1", "/x/2", "/x/1"):
            dl.reporter_lissage(c)
        self.assertEqual(dl.lire_lissage_en_attente(), ["/x/1", "/x/2"])
        dl.retirer_lissage_en_attente({"/x/1"})
        self.assertEqual(dl.lire_lissage_en_attente(), ["/x/2"])

    def test_lissage_de_nuit_traite_tout_et_saute_les_absentes(self):
        self.jour = False
        a_, b_ = self.musique("a.m4a"), self.musique("b.m4a")
        for c in (a_, os.path.join(self.dossier, "disparue.m4a"), b_):
            dl.reporter_lissage(c)
        self.assertEqual(dl.lisser_en_attente(), (3, 0))
        self.assertEqual(self.lisses, [a_, b_])
        self.assertEqual(dl.lire_lissage_en_attente(), [])

    def test_lissage_de_nuit_s_arrete_a_la_fin_de_la_plage(self):
        a_, b_, c_ = (self.musique(n) for n in ("a.m4a", "b.m4a", "c.m4a"))
        for c in (a_, b_, c_):
            dl.reporter_lissage(c)
        etat = iter([False])   # dans la plage pour la 1re musique seulement : ensuite le jour revient
        dl.dans_fenetre_lissage = lambda maintenant=None: not next(etat, True)
        self.assertEqual(dl.lisser_en_attente(), (1, 2))
        self.assertEqual(self.lisses, [a_])
        self.assertEqual(dl.lire_lissage_en_attente(), [b_, c_])   # reprise la nuit suivante

    def test_pas_d_arret_demande_pas_de_travail(self):
        self.jour = False
        self.assertEqual(dl.lisser_en_attente(), (0, 0))
        evt = threading.Event()
        evt.set()
        dl.reporter_lissage(self.musique("a.m4a"))
        self.assertEqual(dl.lisser_en_attente(evt), (0, 1))
        self.assertEqual(self.lisses, [])


@unittest.skipUnless(sys.platform != "win32", "verrous fcntl : Linux / macOS")
class UneSeuleFois(unittest.TestCase):
    def test_pas_deux_lissages_en_meme_temps_avec_une_place(self):
        sauve = (loudness.lisser, dl.LISSAGE_PARALLELE)
        actifs, maxi, verrou = [0], [0], threading.Lock()

        def lent(chemin, cible=-14.0, **kw):
            with verrou:
                actifs[0] += 1
                maxi[0] = max(maxi[0], actifs[0])
            time.sleep(0.15)
            with verrou:
                actifs[0] -= 1
            return loudness.Resultat("deja", avant=-14.0)
        loudness.lisser, dl.LISSAGE_PARALLELE = lent, 1
        try:
            fils = [threading.Thread(target=dl.lisser_exclusif, args=(f"/x/{i}",)) for i in range(3)]
            for f in fils:
                f.start()
            for f in fils:
                f.join()
        finally:
            loudness.lisser, dl.LISSAGE_PARALLELE = sauve
        self.assertEqual(maxi[0], 1)


class Priorite(unittest.TestCase):
    def test_nice_toujours_present_et_ionice_en_tete_si_disponible(self):
        loudness._PREFIXE = None
        p = loudness._prefixe_priorite()
        if p:
            self.assertIn("nice" if "nice" in " ".join(p) else p[0], " ".join(p))
        if any(x.endswith("ionice") for x in p):
            self.assertEqual(p[1], "-c3")
        self.assertIs(loudness._prefixe_priorite(), p)   # calculé une seule fois


if __name__ == "__main__":
    unittest.main()
