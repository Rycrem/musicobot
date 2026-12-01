"""Choix d'une vidéo de la recherche YouTube de secours (top.choix_video), sans réseau.
Lancer : python -m unittest discover tests   (nécessite aussi mutagen)"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DOSSIER", "/tmp/music")
try:
    import yt_dlp  # noqa: F401
except ImportError:   # le moteur de téléchargement n'est pas nécessaire pour tester le choix d'une vidéo
    stub = types.ModuleType("yt_dlp")
    stub.utils = types.ModuleType("yt_dlp.utils")
    stub.utils.DownloadCancelled = type("DownloadCancelled", (Exception,), {})
    sys.modules.update({"yt_dlp": stub, "yt_dlp.utils": stub.utils})

import top  # noqa: E402


def video(titre, duree=210, vues=500_000, chaine="Une chaîne"):
    return {"id": f"{titre}-{chaine}", "title": titre, "duration": duree, "view_count": vues, "channel": chaine}


def choisir(resultats, titre="L'ombre au tableau", duree=210, artiste="Francis Cabrel"):
    return top.choix_video(artiste, titre, duree)(resultats)


class ChoixVideo(unittest.TestCase):
    def test_meme_titre_d_un_autre_artiste_refuse(self):
        # Une autre chanson, du même nom et de la même durée, très écoutée : ce n'est pas celle de Cabrel
        self.assertIsNone(choisir([video("L'ombre au tableau", chaine="Un autre chanteur")]))
        self.assertIsNone(choisir([video("L'ombre au tableau (audio)", chaine="Un autre chanteur")]))

    def test_l_ombre_au_tableau_de_brassens_n_est_pas_celle_de_cabrel(self):
        # Cas réel : deux chansons du même titre, à la seconde près de la même durée. Seul l'artiste les distingue.
        brassens = [video("Georges Brassens - L'ombre au tableau", duree=210, vues=2_000_000),
                    video("L'ombre au tableau", duree=210, vues=900_000, chaine="Georges Brassens - Topic")]
        self.assertIsNone(choisir(brassens))
        # Pour Brassens lui-même, ces mêmes vidéos sont valables : la chaîne officielle passe avant la plus vue
        self.assertEqual("Georges Brassens - Topic", choisir(brassens, artiste="Georges Brassens")["channel"])

    def test_une_ombre_n_est_pas_l_ombre(self):
        # Les articles comptent : « Une ombre au tableau » (Brassens) n'est pas « L'ombre au tableau » (Cabrel)
        self.assertIsNone(choisir([video("Georges Brassens - Une ombre au tableau", vues=2_000_000)]))
        self.assertIsNone(choisir([video("Une ombre au tableau", chaine="Georges Brassens - Topic")]))
        self.assertIsNone(choisir([video("Une ombre au tableau - Francis Cabrel")]))

    def test_artiste_nomme_dans_le_titre_accepte(self):
        for titre in ("Francis Cabrel - L'ombre au tableau", "L'ombre au tableau - Francis Cabrel (audio)",
                      "FRANCIS CABREL – L'Ombre au Tableau"):
            self.assertIsNotNone(choisir([video(titre)]), titre)

    def test_chaine_de_l_artiste_acceptee_sans_son_nom_dans_le_titre(self):
        self.assertIsNotNone(choisir([video("L'ombre au tableau", vues=10, chaine="Francis Cabrel")]))
        self.assertIsNotNone(choisir([video("L'ombre au tableau", chaine="FrancisCabrelVEVO")]))

    def test_chaine_de_l_artiste_preferee_puis_la_plus_vue(self):
        pistes = [video("Francis Cabrel - L'ombre au tableau", vues=900_000), video("L'ombre au tableau", vues=50, chaine="Francis Cabrel")]
        self.assertEqual("Francis Cabrel", choisir(pistes)["channel"])

    def test_unleash_the_beast_d_indicator_n_est_pas_celui_de_scorpions(self):
        # Cas réel : 29 vues sur YouTube ; YouTube n'en donnait pas le nombre dans la recherche, ce qui passait pour « assez vue »
        pistes = [video("Indicator - Unleash the Beast", duree=240, vues=None, chaine="Indicator"),
                  video("Unleash the Beast", duree=240, vues=None, chaine="Indicator"),
                  video("Indicator - Unleash the Beast", duree=240, vues=29, chaine="Indicator")]
        for p in pistes:
            self.assertIsNone(choisir([p], titre="Unleash the Beast", artiste="Scorpions", duree=240), p)

    def test_nombre_de_vues_inconnu_ne_suffit_pas_hors_chaine_de_l_artiste(self):
        self.assertIsNone(choisir([video("Francis Cabrel - L'ombre au tableau", vues=None)]))
        # La chaîne de l'artiste, elle, n'a pas besoin du nombre de vues
        self.assertIsNotNone(choisir([video("L'ombre au tableau", vues=None, chaine="Francis Cabrel")]))

    def test_les_regles_existantes_restent(self):
        self.assertIsNone(choisir([video("Francis Cabrel - L'ombre au tableau", vues=10)]))            # trop peu de vues, chaîne inconnue
        self.assertIsNone(choisir([video("Francis Cabrel - L'ombre au tableau", duree=230)]))          # durée trop éloignée
        self.assertIsNone(choisir([video("Francis Cabrel - L'ombre au tableau (Live)")]))               # live


if __name__ == "__main__":
    unittest.main()
