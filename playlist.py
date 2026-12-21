"""
Télécharge des vidéos / playlists YouTube sur le NAS (version Docker / NAS UGREEN).

Deux usages :
  - en ligne de commande : lit les URL dans /config/playlists.txt (ou la variable PLAYLISTS)
  - comme module : bot.py appelle telecharger(url, suivi) pour chaque lien reçu sur Discord

Sécurité : pour une playlist, seules les vidéos publiées par la chaîne propriétaire
de la playlist (donc toi) sont téléchargées ; les autres sont ignorées et listées.
(désactivable avec SEULEMENT_MA_CHAINE=0). Un lien de vidéo seule est toujours téléchargé.

Tous les réglages se font dans docker-compose.yml (section environment).
"""
import glob
import os
import pickle
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from types import SimpleNamespace

import yt_dlp

import loudness


def env_bool(nom, defaut):
    return os.environ.get(nom, str(defaut)).strip().lower() in ("1", "true", "oui", "yes")


# ---------------- Réglages (via variables d'environnement) ----------------
FORMAT = os.environ.get("FORMAT", "m4a").lower()          # m4a | mp3 | mp4
NORMALISER = env_bool("NORMALISER", True)                  # lisse le volume de chaque musique (m4a / mp3) ; NORMALISER=0 pour couper
CIBLE_LUFS = float(os.environ.get("CIBLE_LUFS", str(loudness.CIBLE_DEFAUT)))  # niveau visé
DOSSIER = os.environ.get("DOSSIER", "/music")              # monté sur le dossier music du NAS
DOSSIER_TITRES = os.environ.get("DOSSIER_TITRES", "Titres")  # sous-dossier des vidéos seules
FICHIER_PLAYLISTS = os.environ.get("FICHIER_PLAYLISTS", "/config/playlists.txt")
FICHIER_COOKIES = os.environ.get("COOKIES", "/config/cookies.txt")  # vidéos privées/non répertoriées
PLAYLISTS_EN_PARALLELE = min(int(os.environ.get("PLAYLISTS_EN_PARALLELE", "2")), 3)
SEULEMENT_MA_CHAINE = env_bool("SEULEMENT_MA_CHAINE", False)
INTERVALLE_HEURES = float(os.environ.get("INTERVALLE_HEURES", "0"))  # 0 = une seule passe
PAUSE_REQUETES = float(os.environ.get("PAUSE_REQUETES", "0"))  # pause (s) entre requêtes YouTube
PAUSE_VIDEOS = float(os.environ.get("PAUSE_VIDEOS", "0"))  # pause (s) avant chaque téléchargement
LISSAGE_PARALLELE = max(1, min(int(os.environ.get("LISSAGE_PARALLELE", "2")), 4))  # musiques lissées en même temps, pendant que les suivantes se téléchargent
LISSAGE_FENETRE = os.environ.get("LISSAGE_FENETRE", "").strip()  # plage HH:MM-HH:MM où le volume est lissé (ex. 02:00-07:00) ; vide = tout le temps
FICHIER_LISSAGE_ATTENTE = os.environ.get("FICHIER_LISSAGE_ATTENTE", "/config/lissage_en_attente.txt")  # musiques à lisser la nuit prochaine
RECHERCHE_ANTICIPEE = max(0, min(int(os.environ.get("RECHERCHE_ANTICIPEE", "2")), 5))  # recherches YouTube des musiques suivantes lancées d'avance (0 = désactivé)
SESSION_MAX = int(os.environ.get("SESSION_MAX", "300"))     # nouvelle session YouTube toutes les N musiques
BLOCAGE_SEUIL = int(os.environ.get("BLOCAGE_SEUIL", "5"))   # échecs d'affilée = session bloquée
BLOCAGE_PAUSE_MIN = float(os.environ.get("BLOCAGE_PAUSE_MIN", "10"))  # pause si une nouvelle session ne suffit pas
BLOCAGE_MAX = int(os.environ.get("BLOCAGE_MAX", "6"))       # nombre max de pauses par playlist
ROBOT_SEUIL = int(os.environ.get("ROBOT_SEUIL", "3"))       # « confirm you're not a bot » d'affilée = arrêt
PERIME_SEUIL = 3   # échecs d'affilée « yt-dlp ne sait plus décoder YouTube » = arrêt (réessayer n'y change rien)
# --------------------------------------------------------------------------

# Vidéos déjà téléchargées (identifiants YouTube) : un seul registre pour tout le dossier music
ARCHIVE = os.path.join(DOSSIER, ".deja_telecharges.txt")
# Téléchargements en cours, avant leur rangement par artiste / album.
# Hors de la bibliothèque : dans le dossier music, Audio Station (ou Plex…) les indexe pendant le téléchargement et
# en fait un faux album « .telechargement », qui peut rester affiché après le rangement.
DOSSIER_ATTENTE_ANCIEN = os.path.join(DOSSIER, ".telechargement")


def choisir_dossier_attente(env=None):
    """`DOSSIER_ATTENTE` s'il est renseigné ; sinon `attente` dans le dossier de configuration (monté à côté du
    dossier music, donc jamais indexé) si on peut y écrire ; sinon l'ancien emplacement, dans le dossier music."""
    env = os.environ if env is None else env
    choisi = env.get("DOSSIER_ATTENTE", "").strip()
    if choisi:
        return choisi
    config = os.path.dirname(FICHIER_PLAYLISTS) or "/config"
    if os.path.isdir(config) and os.access(config, os.W_OK | os.X_OK):
        return os.path.join(config, "attente")
    return DOSSIER_ATTENTE_ANCIEN


DOSSIER_ATTENTE = choisir_dossier_attente()
# fonction(chemin, info, deezer_id, categorie) -> {chemin, nouveau, classee}, appelée après chaque musique
# téléchargée pour la ranger par artiste / album (définie par bibliotheque.py)
RANGEMENT = None

# Fichiers créés modifiables par le groupe (pratique pour le partage SMB du NAS)
os.umask(0o002)


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def nom_dossier(titre):
    """Nom de dossier valide sous Windows/SMB (le NAS est souvent lu depuis un PC)."""
    titre = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", titre).strip(" .")
    return titre or "Playlist"


def lire_lignes(chemin):
    try:
        with open(chemin, encoding="utf-8") as f:
            return [l.rstrip("\n") for l in f if l.strip()]
    except FileNotFoundError:
        return []


def oublier(chemin, cles, colonne=0):
    """Retire d'un registre les lignes dont le mot n° `colonne` est dans `cles`
    (archive yt-dlp « youtube <id> » : colonne 1)."""
    lignes = lire_lignes(chemin)
    garder = [l for l in lignes if (l.split(None, 1) + [""])[colonne].strip() not in cles]
    if len(garder) != len(lignes):
        tmp = chemin + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(l + "\n" for l in garder)
        os.replace(tmp, chemin)


def verifier_dossier():
    if not os.path.isdir(DOSSIER):
        sys.exit(f"Le dossier {DOSSIER} n'existe pas : vérifie le volume dans docker-compose.yml")


class Annulation(yt_dlp.utils.DownloadCancelled):
    """Levée dans les hooks yt-dlp quand l'utilisateur annule depuis Discord."""
    msg = "Téléchargement annulé"


# ---------------------------------------------------------------------------
# Suivi de l'avancement (lu par le bot Discord pendant le téléchargement)
# ---------------------------------------------------------------------------
class Suivi:
    """Avancement d'un lien. Mis à jour par le thread de téléchargement,
    lu par le bot : tout passe par un verrou."""

    def __init__(self, url):
        self._verrou = threading.Lock()
        self.url = url
        self.titre = None
        self.etat = "En attente"
        self.total = 0            # nombre de vidéos du lien
        self.faites = 0           # vidéos terminées (téléchargées, déjà présentes ou ignorées)
        self.video_titre = None
        self.video_frac = 0.0     # avancement de la vidéo en cours (0 → 1)
        self.vitesse = None       # octets/s
        self.eta = None           # secondes restantes pour la vidéo en cours
        self.erreurs = 0
        self.ignorees = 0
        self.debut = None
        self._fichiers = []       # parties de la vidéo en cours (vidéo + audio en mp4)
        self.annule = False       # demandé depuis Discord : arrêt au plus vite

    def annuler(self):
        self.annule = True

    def maj(self, **valeurs):
        with self._verrou:
            for cle, val in valeurs.items():
                setattr(self, cle, val)

    def debut_video(self, index, titre):
        with self._verrou:
            self.faites = index
            self.video_titre = titre
            self.video_frac = 0.0
            self.vitesse = self.eta = None
            self.etat = "Téléchargement"
            self._fichiers = []

    def photo(self):
        """Copie cohérente de l'état + pourcentage global."""
        with self._verrou:
            if self.total:
                pct = min(100.0, (self.faites + self.video_frac) / self.total * 100)
            else:
                pct = 0.0
            return {
                "url": self.url, "titre": self.titre, "etat": self.etat,
                "total": self.total, "faites": self.faites,
                "video_titre": self.video_titre, "video_pct": self.video_frac * 100,
                "vitesse": self.vitesse, "eta": self.eta,
                "erreurs": self.erreurs, "ignorees": self.ignorees,
                "debut": self.debut, "pourcentage": pct,
            }

    # --- hooks yt-dlp ---
    def hook_progression(self, d):
        if self.annule:   # interrompt la musique en cours de téléchargement
            raise Annulation()
        if d["status"] not in ("downloading", "finished"):
            return
        with self._verrou:
            fichier = d.get("filename")
            if fichier not in self._fichiers:
                self._fichiers.append(fichier)
            partie = self._fichiers.index(fichier)
            nb_parties = max(len(d.get("info_dict", {}).get("requested_formats") or [1]), partie + 1)
            if d["status"] == "finished":
                frac = 1.0
            else:
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                frac = min(1.0, d.get("downloaded_bytes", 0) / total) if total else 0.0
            # 95 % pour le téléchargement, les 5 % restants pour la conversion
            self.video_frac = max(self.video_frac, (partie + frac) / nb_parties * 0.95)
            self.vitesse = d.get("speed")
            self.eta = d.get("eta")

    def hook_conversion(self, d):
        if d["status"] == "started":
            self.maj(etat="Conversion / métadonnées", vitesse=None, eta=None)

    # --- échange avec le processus de téléchargement (voir executer_isole) ---
    CHAMPS_PARTAGES = ("titre", "etat", "total", "faites", "video_titre", "video_frac",
                       "vitesse", "eta", "erreurs", "ignorees", "debut")

    def etat_partage(self):
        with self._verrou:
            return {c: getattr(self, c) for c in self.CHAMPS_PARTAGES}


# ---------------------------------------------------------------------------
# Exécution dans un processus séparé
# ---------------------------------------------------------------------------
# yt-dlp fait de gros traitements en Python (expressions régulières et JSON sur le
# lecteur YouTube de plusieurs Mo, extraction de playlists…) qui gardent le verrou
# global de Python (GIL) pendant de longues secondes sur le CPU du NAS. Lancés dans un
# simple thread, ils figent le bot Discord : « Can't keep up, websocket is 18s behind »
# puis « L'application ne répond plus ». Dans un processus à part, le bot reste fluide.
INTERVALLE_ETAT = 0.5   # s entre deux envois de l'avancement au bot


def _processus_enfant(fonction, args, url, file, stop):
    """Point d'entrée du processus de téléchargement : exécute fonction(*args, suivi),
    envoie l'avancement au bot et applique l'annulation demandée depuis Discord."""
    import bibliotheque   # noqa: F401 — renseigne RANGEMENT (rangement artiste / album)
    suivi = Suivi(url)
    fini = threading.Event()

    def relais():
        precedent = None
        while not fini.wait(INTERVALLE_ETAT):
            if stop.is_set() and not suivi.annule:
                suivi.annuler()
            etat = suivi.etat_partage()
            if etat != precedent:
                file.put(("etat", etat))
                precedent = etat

    threading.Thread(target=relais, daemon=True).start()
    try:
        resultat = ("fin", fonction(*args, suivi))
        pickle.dumps(resultat)   # erreur claire plutôt qu'un résultat perdu en route
    except BaseException as e:  # noqa: BLE001 — renvoyée telle quelle au bot
        resultat = ("erreur", str(e) or type(e).__name__)
    finally:
        fini.set()
    file.put(("etat", suivi.etat_partage()))
    file.put(resultat)


def executer_isole(fonction, args, suivi):
    """Exécute fonction(*args, suivi) dans un processus séparé et renvoie son résultat.
    `suivi` (côté bot) est tenu à jour pendant l'exécution ; suivi.annuler() arrête le
    processus au plus vite. Bloquant : à appeler depuis un thread (asyncio.to_thread)."""
    import multiprocessing
    import queue
    ctx = multiprocessing.get_context("spawn")   # processus neuf, sans l'état du bot
    file, stop = ctx.Queue(), ctx.Event()
    proc = ctx.Process(target=_processus_enfant, args=(fonction, args, suivi.url, file, stop),
                       daemon=True, name="telechargement")
    proc.start()
    try:
        while True:
            if suivi.annule and not stop.is_set():
                stop.set()
            try:
                genre, valeur = file.get(timeout=INTERVALLE_ETAT)
            except queue.Empty:
                if not proc.is_alive():
                    try:   # dernier message arrivé juste avant l'arrêt du processus
                        genre, valeur = file.get(timeout=2)
                    except queue.Empty:
                        raise RuntimeError(f"le processus de téléchargement s'est arrêté "
                                           f"brutalement (code {proc.exitcode})") from None
                else:
                    continue
            if genre == "etat":
                suivi.maj(**valeur)
            elif genre == "erreur":
                raise RuntimeError(valeur)
            else:
                return valeur
    finally:
        proc.join(timeout=10)
        if proc.is_alive():
            proc.kill()
            proc.join()


class Journal:
    """Redirige les messages de yt-dlp vers la console et compte les erreurs."""

    def __init__(self, prefixe="", suivi=None):
        self.prefixe = prefixe
        self.suivi = suivi
        self.erreurs = []
        self.perime = False   # yt-dlp n'a pas su résoudre le calcul de YouTube (remis à False par vidéo)

    def debug(self, msg):
        if not msg.startswith("[debug] "):
            self.info(msg)

    def info(self, msg):
        print(f"{self.prefixe}{msg}", flush=True)

    def warning(self, msg):
        if est_ytdlp_perime(msg):
            # Une ligne au lieu de la trace Deno complète (des dizaines de lignes par vidéo)
            self.perime = True
            msg = msg.splitlines()[0] + " [yt-dlp à mettre à jour, détail masqué]"
        print(f"{self.prefixe}ATTENTION : {msg}", flush=True)

    def error(self, msg):
        self.perime = self.perime or est_ytdlp_perime(msg)
        print(f"{self.prefixe}{msg}", flush=True)
        self.erreurs.append(msg)


# ---------------------------------------------------------------------------
# Téléchargement
# ---------------------------------------------------------------------------
def options_communes(journal):
    opts = {
        "logger": journal,
        "noprogress": True,             # pas de barre dans les logs Docker (le bot affiche l'avancement)
        "ignoreerrors": True,
        "concurrent_fragment_downloads": 4,
        "retries": 10,
        "fragment_retries": 10,
    }
    if PAUSE_REQUETES > 0:
        opts["sleep_interval_requests"] = PAUSE_REQUETES
    if PAUSE_VIDEOS > 0:   # pause aléatoire avant chaque téléchargement (pas pour les déjà présentes)
        opts["sleep_interval"] = PAUSE_VIDEOS
        opts["max_sleep_interval"] = PAUSE_VIDEOS * 2
    if FICHIER_COOKIES and os.path.isfile(FICHIER_COOKIES):
        opts["cookiefile"] = FICHIER_COOKIES
    return opts


def options_format():
    if FORMAT in ("m4a", "mp3"):
        extraction = {"key": "FFmpegExtractAudio", "preferredcodec": FORMAT}
        if FORMAT == "m4a":
            # audio d'origine de YouTube, sans réencodage : quasi instantané
            fmt = "bestaudio[ext=m4a]/bestaudio/best"
        else:
            fmt = "bestaudio/best"
            extraction["preferredquality"] = "192"
        return {
            "format": fmt,
            "writethumbnail": True,
            "postprocessors": [
                {"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"},
                extraction,
                {"key": "FFmpegMetadata", "add_metadata": True},   # titre, artiste...
                {"key": "EmbedThumbnail"},                          # pochette dans le fichier
            ],
        }
    return {  # mp4
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best",
        "merge_output_format": "mp4",
    }


def nettoyer_restes(dossier, video_id):
    """Supprime la miniature laissée par un téléchargement échoué."""
    if not video_id:
        return
    for ext in ("jpg", "webp", "png", "part"):
        chemin = os.path.join(dossier, f"*[{video_id}].{ext}")
        for f in glob.glob(glob.escape(chemin).replace(glob.escape("*"), "*", 1)):
            try:
                os.remove(f)
            except OSError:
                pass


def nettoyer_annulation(dossier):
    """Après une annulation : supprime les morceaux de fichiers inachevés (.part, .ytdl)
    et les miniatures orphelines (pochette téléchargée avant la musique)."""
    medias = {".m4a", ".mp3", ".mp4", ".webm", ".opus"}
    try:
        noms = os.listdir(dossier)
    except OSError:
        return
    bases = {os.path.splitext(n)[0] for n in noms if os.path.splitext(n)[1].lower() in medias}
    for n in noms:
        base, ext = os.path.splitext(n)
        ext = ext.lower()
        if ext in (".part", ".ytdl") or (ext in (".jpg", ".webp", ".png") and base not in bases):
            try:
                os.remove(os.path.join(dossier, n))
            except OSError:
                pass


_verrou_cookies = threading.Lock()   # plusieurs sessions yt-dlp (recherches d'avance) ne doivent pas écrire cookies.txt en même temps


def fermer(ydl):
    """Ferme une session yt-dlp ; une erreur d'écriture de cookies.txt ne doit rien casser."""
    try:
        with _verrou_cookies:
            ydl.close()
    except Exception as e:  # noqa: BLE001
        log(f"ATTENTION : impossible de mettre à jour {FICHIER_COOKIES} ({e}). "
            "Vérifie que le dossier config est modifiable.")


def est_blocage_robot(message):
    """YouTube demande de se connecter (« Sign in to confirm you're not a bot ») :
    l'adresse IP du NAS est bloquée, seuls des cookies de compte YouTube y remédient."""
    m = (message or "").lower().replace("\u2019", "'")
    return "confirm you're not a bot" in m or "sign in to confirm" in m


def est_ytdlp_perime(message):
    """YouTube a changé son lecteur et yt-dlp ne sait plus résoudre son calcul JavaScript
    (« n challenge » / signature, exécuté par Deno) : seules les miniatures restent disponibles.
    Ni une nouvelle session, ni une pause, ni des cookies n'y font rien : il faut une version
    plus récente de yt-dlp (requirements.txt)."""
    m = (message or "").lower()
    return "challenge solving failed" in m or "signature solving failed" in m


def url_video(entree):
    return (entree.get("webpage_url") or entree.get("url")
            or f"https://www.youtube.com/watch?v={entree['id']}")


class AucuneVideo(RuntimeError):
    """Aucun résultat de recherche ne correspond : ce n'est pas un blocage de YouTube."""


def doit_choisir(entree):
    """Vrai si l'entrée est une recherche dont il faut choisir UN résultat (clé « choisir », ou « recherches »
    pour YouTube Music d'abord) ; sinon son URL est téléchargée telle quelle. Oublier « recherches » faisait
    télécharger les 5 résultats de chaque recherche."""
    return bool(entree.get("choisir") or entree.get("recherches"))


class JournalDiffere:
    """Journal d'une recherche lancée d'avance : garde les messages, rejoués dans le vrai journal quand la musique
    arrive. Sans cela, l'erreur d'une recherche en avance serait comptée pour la musique en cours de téléchargement."""

    def __init__(self):
        self.messages = []
        self.perime = False

    def debug(self, msg):
        pass

    def info(self, msg):
        self.messages.append(("info", msg))

    def warning(self, msg):
        self.messages.append(("warning", msg))

    def error(self, msg):
        self.messages.append(("error", msg))

    def rejouer(self, journal):
        for niveau, msg in self.messages:
            getattr(journal, niveau)(msg)


class RechercheAnticipee:
    """Cherche sur YouTube les musiques suivantes pendant que la courante se télécharge : la recherche (et le choix
    de la bonne vidéo) n'attend plus la fin du téléchargement et du traitement de la précédente."""

    def __init__(self, entrees, profondeur=None):
        self.entrees = entrees
        self.profondeur = RECHERCHE_ANTICIPEE if profondeur is None else profondeur
        self.futurs = {}
        self.soumis = set()   # une recherche d'avance par musique : un nouvel essai (après un blocage) cherche en direct
        self.pool = ThreadPoolExecutor(max_workers=self.profondeur) if self.profondeur else None

    @staticmethod
    def _chercher(entree):
        diffe = JournalDiffere()
        try:
            return "ok", choisir_video(entree, diffe), diffe
        except BaseException as e:  # noqa: BLE001 — relancée telle quelle quand la musique arrive
            return "erreur", e, diffe

    def lancer(self, i):
        """Lance la recherche des musiques qui suivent la n°i."""
        if not self.pool:
            return
        for j in range(i + 1, min(i + 1 + self.profondeur, len(self.entrees))):
            if j not in self.soumis and doit_choisir(self.entrees[j]):
                self.soumis.add(j)
                self.futurs[j] = self.pool.submit(self._chercher, self.entrees[j])

    def obtenir(self, i, journal):
        """URL de la musique n°i : résultat de la recherche d'avance si elle existe, sinon recherche directe."""
        futur = self.futurs.pop(i, None)
        if futur is None:
            return choisir_video(self.entrees[i], journal)
        statut, valeur, diffe = futur.result()
        diffe.rejouer(journal)
        if statut == "erreur":
            raise valeur
        return valeur

    def arreter(self):
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)


# ---------------- Lissage de nuit ----------------
# Le lissage (réencodage ffmpeg) fait swapper un NAS modeste : en journée il est reporté, les musiques téléchargées sont
# notées dans FICHIER_LISSAGE_ATTENTE et lissées la nuit, dans la plage LISSAGE_FENETRE, par bot.py (boucle_lissage).

def _lire_fenetre(texte):
    """(début, fin) en minutes depuis minuit pour « HH:MM-HH:MM » (peut passer minuit), ou None si vide ou invalide."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", (texte or "").strip())
    if not m or int(m[1]) > 23 or int(m[3]) > 23 or int(m[2]) > 59 or int(m[4]) > 59:
        return None
    debut, fin = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    return None if debut == fin else (debut, fin)


FENETRE_LISSAGE = _lire_fenetre(LISSAGE_FENETRE)


def dans_fenetre_lissage(maintenant=None):
    """Vrai si le lissage peut tourner maintenant (toujours vrai sans fenêtre, ou avec une fenêtre invalide)."""
    if not FENETRE_LISSAGE:
        return True
    t = maintenant or datetime.now()
    minute = t.hour * 60 + t.minute
    debut, fin = FENETRE_LISSAGE
    return debut <= minute < fin if debut < fin else (minute >= debut or minute < fin)


def secondes_avant_fenetre(maintenant=None):
    """0 dans la fenêtre, sinon le nombre de secondes jusqu'à son début."""
    if dans_fenetre_lissage(maintenant):
        return 0.0
    t = maintenant or datetime.now()
    debut = FENETRE_LISSAGE[0]
    cible = t.replace(hour=debut // 60, minute=debut % 60, second=0, microsecond=0)
    if cible <= t:
        cible += timedelta(days=1)
    return (cible - t).total_seconds()


def reporter_lissage(chemin):
    """Note une musique à lisser plus tard (ajout d'une ligne : sans risque avec plusieurs processus)."""
    try:
        os.makedirs(os.path.dirname(FICHIER_LISSAGE_ATTENTE) or ".", exist_ok=True)
        with open(FICHIER_LISSAGE_ATTENTE, "a", encoding="utf-8") as f:
            f.write(chemin + "\n")
        return True
    except OSError as e:
        log(f"Impossible de noter {os.path.basename(chemin)} pour le lissage de nuit : {e}")
        return False


def lire_lissage_en_attente():
    """Chemins à lisser, dans l'ordre, sans doublon."""
    try:
        with open(FICHIER_LISSAGE_ATTENTE, encoding="utf-8") as f:
            return list(dict.fromkeys(ligne.strip() for ligne in f if ligne.strip()))
    except FileNotFoundError:
        return []
    except OSError as e:
        log(f"Lecture de {FICHIER_LISSAGE_ATTENTE} impossible : {e}")
        return []


def retirer_lissage_en_attente(faits):
    """Retire les chemins traités (fichier temporaire puis renommage : jamais de fichier à moitié écrit)."""
    restants = [c for c in lire_lissage_en_attente() if c not in faits]
    try:
        tmp = FICHIER_LISSAGE_ATTENTE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("".join(c + "\n" for c in restants))
        os.replace(tmp, FICHIER_LISSAGE_ATTENTE)
    except OSError as e:
        log(f"Écriture de {FICHIER_LISSAGE_ATTENTE} impossible : {e}")


def lisser_exclusif(chemin):
    """loudness.lisser, avec au plus LISSAGE_PARALLELE lissages à la fois dans tout le conteneur : le bot, ses processus
    de téléchargement et le lissage de nuit se partagent les mêmes places (verrous sur des fichiers de /tmp)."""
    try:
        import fcntl
    except ImportError:   # pas de verrous (hors Linux) : on lisse sans limite commune
        return loudness.lisser(chemin, cible=CIBLE_LUFS)
    while True:
        for i in range(LISSAGE_PARALLELE):
            try:
                verrou = open(f"/tmp/musicobot-lissage-{i}.lock", "w")
            except OSError:   # /tmp inaccessible : on lisse sans verrou plutôt que de ne rien faire
                return loudness.lisser(chemin, cible=CIBLE_LUFS)
            try:
                fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                verrou.close()
                continue
            try:
                return loudness.lisser(chemin, cible=CIBLE_LUFS)
            finally:
                verrou.close()   # libère la place
        time.sleep(1)


def lisser_et_journaliser(chemin, prefixe):
    """Lisse une musique et écrit le résultat dans les journaux. Ne lève jamais d'exception."""
    nom = os.path.basename(chemin)
    try:
        r = lisser_exclusif(chemin)
        if r.statut == "lisse":
            log(f"{prefixe}Volume lissé : {r.avant:.1f} -> {r.apres:.1f} LUFS (cible {CIBLE_LUFS:g}) : {nom}")
        elif r.statut == "deja":
            log(f"{prefixe}Volume déjà au bon niveau ({r.avant:.1f} LUFS) : {nom}")
        elif r.statut == "echec":   # la musique reste telle quelle : le script de lissage la rattrapera
            log(f"{prefixe}Lissage du volume impossible de {nom} : {r.message}")
        return r
    except Exception as e:  # noqa: BLE001
        log(f"{prefixe}Lissage du volume impossible de {nom} : {e}")
        return None


def lisser_en_attente(arret=None):
    """Lisse les musiques reportées, une à la fois, tant qu'on est dans la fenêtre. Renvoie (traitées, restantes).
    Bloquant : à appeler depuis un thread (asyncio.to_thread). `arret` : threading.Event pour s'interrompre."""
    chemins = lire_lissage_en_attente()
    if not chemins:
        return 0, 0
    log(f"Lissage de nuit : {len(chemins)} musique(s) en attente.")
    faits = set()
    for chemin in chemins:
        if not dans_fenetre_lissage() or (arret is not None and arret.is_set()):
            break
        if os.path.exists(chemin):   # absente : déplacée ou supprimée depuis, rien à lisser
            lisser_et_journaliser(chemin, "[nuit] ")
        faits.add(chemin)
    retirer_lissage_en_attente(faits)
    restantes = len(chemins) - len(faits)
    log(f"Lissage de nuit : {len(faits)} traitée(s), {restantes} reportée(s) à la nuit suivante." if restantes
        else f"Lissage de nuit terminé : {len(faits)} musique(s) traitée(s).")
    return len(faits), restantes


class LissageArriere:
    """Lisse le volume des musiques dans des fils à part, pendant que les suivantes se téléchargent : le lissage
    (réencodage, plusieurs dizaines de secondes sur un NAS) ne retarde plus la musique d'après."""

    def __init__(self, titre, suivi=None, travailleurs=None):
        import queue
        self.titre = titre
        self.suivi = suivi
        self.file = queue.Queue()
        self.restantes = 0
        self.verrou = threading.Lock()
        self.fils = [threading.Thread(target=self._boucle, daemon=True, name="lissage")
                     for _ in range(travailleurs or LISSAGE_PARALLELE)]
        for f in self.fils:
            f.start()

    def ajouter(self, chemin):
        with self.verrou:
            self.restantes += 1
        self.file.put(chemin)

    def _boucle(self):
        while True:
            chemin = self.file.get()
            if chemin is None:
                return
            try:
                if not (self.suivi and self.suivi.annule):
                    self._lisser(chemin)
            finally:
                with self.verrou:
                    self.restantes -= 1

    def _lisser(self, chemin):
        if not dans_fenetre_lissage():   # en journée : plus tard, pour ne pas ralentir le NAS
            if reporter_lissage(chemin):
                log(f"[{self.titre}] Lissage du volume reporté à la nuit ({LISSAGE_FENETRE}) : {os.path.basename(chemin)}")
            return
        lisser_et_journaliser(chemin, f"[{self.titre}] ")

    def terminer(self):
        """Attend la fin des lissages en cours ; une annulation abandonne ceux qui n'ont pas commencé."""
        try:
            while True:
                with self.verrou:
                    n = self.restantes
                if n <= 0:
                    break
                if self.suivi:
                    self.suivi.maj(etat=f"Lissage du volume ({n} restante{'s' if n > 1 else ''})")
                time.sleep(0.5)
        finally:
            for _ in self.fils:
                self.file.put(None)
            for f in self.fils:
                f.join()


def choisir_video(entree, journal):
    """Recherches « ytsearchN:… » / YouTube Music : URL du résultat désigné par entree["choisir"]
    (ex. celui qui a la durée du morceau Deezer).

    entree["recherches"] = [(url, choisir, secours), ...] : essayées dans l'ordre, jusqu'à ce
    qu'une trouve un résultat. choisir(resultats, detail) reçoit les résultats rapides de la
    recherche et une fonction detail(resultat) qui lit la fiche complète d'une vidéo (durée,
    chaîne, description) pour les recherches YouTube Music, dont les résultats n'ont que le titre.
    Une recherche « secours » (YouTube Music) échoue en silence : on passe à la suivante.
    Sans « recherches » : une seule, entree["url"] et entree["choisir"]."""
    recherches = entree.get("recherches") or [(entree["url"], entree["choisir"], False)]
    # Recherche silencieuse dans les journaux ; ses erreurs comptent comme celles du téléchargement
    discret = SimpleNamespace(debug=lambda msg: None, info=lambda msg: None,
                              warning=journal.warning, error=journal.error)
    muet = SimpleNamespace(debug=lambda msg: None, info=lambda msg: None,
                           warning=lambda msg: None, error=lambda msg: journal.info(f"(recherche) {msg}"))
    for url, choisir, secours in recherches:
        logger = muet if secours else discret
        ydl = yt_dlp.YoutubeDL(options_communes(journal) | {"extract_flat": True, "logger": logger})

        info = None

        def detail(resultat, ydl=ydl):
            if not resultat.get("id"):
                return None
            try:   # process=False : fiche de la vidéo sans choisir de format
                return ydl.extract_info(f"https://www.youtube.com/watch?v={resultat['id']}",
                                        download=False, process=False)
            except Exception:  # noqa: BLE001 — vidéo illisible : candidat écarté
                return None
        try:
            info = ydl.extract_info(url, download=False)
            choisie = choisir([e for e in (info or {}).get("entries") or [] if e], detail) if info else None
        except Exception as e:  # noqa: BLE001
            if not secours:
                raise
            journal.info(f"(recherche YouTube Music indisponible : {e})")
            choisie = None
        finally:
            fermer(ydl)
        if choisie:
            return f"https://www.youtube.com/watch?v={choisie['id']}" if choisie.get("id") else url_video(choisie)
        if not info and not secours:   # erreur YouTube, déjà notée dans le journal
            return None
    raise AucuneVideo("aucune version studio fiable trouvée sur YouTube (live, clip, "
                      "remix ou durée différente du morceau Deezer) : non téléchargé")


def telecharger(url, suivi=None, entrees=None, titre=None, dossier=None):
    """Télécharge une vidéo ou une playlist. Renvoie un résumé (dict).
    Avec `entrees` (+ titre, dossier) : télécharge directement cette liste
    (ex. recherches « ytsearch1:… » du top du jour) sans analyser `url`.
    Lève une exception si le lien est illisible."""
    journal = Journal(suivi=suivi)
    if suivi:
        suivi.maj(etat="Analyse du lien", debut=time.time())

    if entrees is not None:
        ids_chaine = None
    else:
        # 1) Analyse rapide : titre, type, liste des vidéos, chaîne propriétaire
        ydl = yt_dlp.YoutubeDL(options_communes(journal) | {"extract_flat": "in_playlist"})
        try:
            info = ydl.extract_info(url, download=False)
        finally:
            fermer(ydl)
        if not info:
            raise RuntimeError(journal.erreurs[-1] if journal.erreurs else "lien illisible")

        titre = info.get("title") or "Sans titre"
        est_playlist = info.get("_type") == "playlist"
        if est_playlist:
            entrees = [e for e in (info.get("entries") or []) if e]
            dossier = os.path.join(DOSSIER, nom_dossier(titre))
            ids_chaine = {info.get("channel_id"), info.get("uploader_id")} - {None}
            if SEULEMENT_MA_CHAINE and not ids_chaine:
                raise RuntimeError("impossible d'identifier la chaîne propriétaire de la playlist")
        else:
            entrees = [info]
            dossier = os.path.join(DOSSIER, DOSSIER_TITRES)
            ids_chaine = None   # vidéo seule : pas de filtre
    if RANGEMENT:   # rangé ensuite par artiste / album
        dossier = DOSSIER_ATTENTE
    os.makedirs(dossier, exist_ok=True)
    journal.prefixe = f"[{titre[:40]}] "
    if suivi:
        suivi.maj(titre=titre, total=len(entrees))

    # 2) Filtre « seulement ma chaîne »
    ignorees = {}

    def filtre(info_video, *, incomplete=False):
        if not (SEULEMENT_MA_CHAINE and ids_chaine):
            return None
        ids_video = {info_video.get("channel_id"), info_video.get("uploader_id")} - {None}
        if not ids_video:
            return None if incomplete else "chaîne inconnue"
        if ids_video & ids_chaine:
            return None
        ignorees[info_video.get("id")] = info_video.get("title") or info_video.get("id")
        if suivi:
            suivi.maj(ignorees=len(ignorees))
        return "vidéo d'une autre chaîne"

    # 3) Téléchargement vidéo par vidéo (permet un pourcentage global fiable)
    telechargees = set()

    def note_fin(d):
        if d["status"] == "finished":
            telechargees.add(d.get("info_dict", {}).get("id"))

    # 4) Rangement par artiste / album après chaque musique
    courante = {}   # entrée en cours de téléchargement (identifiant Deezer éventuel)
    fichiers = []   # [(chemin, id YouTube)] des nouveaux fichiers de la bibliothèque
    classement = {"rangees": 0, "non_classees": 0}

    # Lissage du volume en arrière-plan : la musique suivante se télécharge pendant que celle-ci est lissée
    lissage = LissageArriere(titre, suivi) if NORMALISER and FORMAT in ("m4a", "mp3") else None
    recherche = RechercheAnticipee(entrees)

    class Rangement(yt_dlp.postprocessor.PostProcessor):
        def run(self, info):
            if suivi:
                suivi.maj(etat="Classement par artiste / album (Deezer)")
            try:
                r = RANGEMENT(info["filepath"], info, courante.get("deezer"), courante.get("categorie"))
            except Exception as e:  # noqa: BLE001 — la musique reste téléchargée, /ranger la rattrapera
                log(f"[{titre}] Rangement impossible de {os.path.basename(info['filepath'])} : {e}")
                if lissage:
                    lissage.ajouter(info["filepath"])
                return [], info
            info["filepath"] = r["chemin"]
            classement["rangees" if r["classee"] else "non_classees"] += 1
            if r["nouveau"]:   # pas un doublon d'une musique déjà présente
                fichiers.append((r["chemin"], info.get("id")))
                if lissage:   # lissé une fois rangé : un doublon (supprimé par le rangement) n'est pas lissé pour rien
                    lissage.ajouter(r["chemin"])
            return [], info

    class Lissage(yt_dlp.postprocessor.PostProcessor):   # sans rangement : le fichier téléchargé est lissé tel quel
        def run(self, info):
            lissage.ajouter(info["filepath"])
            return [], info

    def session():
        ydl = yt_dlp.YoutubeDL(opts)
        if RANGEMENT:
            ydl.add_post_processor(Rangement(), when="after_move")
        elif lissage:
            ydl.add_post_processor(Lissage(), when="after_move")
        return ydl

    opts = options_communes(journal) | options_format() | {
        "outtmpl": os.path.join(dossier, "%(title)s [%(id)s].%(ext)s"),
        "noplaylist": True,
        "match_filter": filtre,
        "windowsfilenames": True,
        "download_archive": ARCHIVE,   # musiques déjà téléchargées, sautées
        "progress_hooks": [note_fin] + ([suivi.hook_progression] if suivi else []),
        "postprocessor_hooks": [suivi.hook_conversion] if suivi else [],
    }

    log(f"=== {titre} ({len(entrees)} vidéo(s)) -> {dossier}")
    ydl = session()
    session_essais = 0    # musiques tentées avec la session actuelle
    session_neuve = True  # aucune réussite depuis la dernière nouvelle session

    def nouvelle_session(raison):
        nonlocal ydl, session_essais, session_neuve
        log(f"[{titre}] Nouvelle session YouTube ({raison}).")
        fermer(ydl)
        ydl = session()
        session_essais, session_neuve = 0, True

    try:
        echecs = {}   # musiques en erreur : on les saute et on continue
        serie = []    # index des échecs consécutifs
        pauses = 0
        reessai_jusqua = -1   # musiques en cours de nouvel essai : ne relancent pas de blocage
        robot = []            # index des échecs « not a bot » consécutifs
        perimes = []          # index des échecs consécutifs « yt-dlp à mettre à jour »
        index_ok = set()      # musiques réussies (téléchargées ou déjà présentes)
        bloque = False
        perime = False
        annule = False
        i = 0
        while i < len(entrees):
            if suivi and suivi.annule:
                annule = True
                break
            entree = entrees[i]
            cle = entree.get("id") or i
            if suivi:
                suivi.debut_video(i, entree.get("title") or entree.get("id"))
            if SESSION_MAX and session_essais >= SESSION_MAX:
                nouvelle_session(f"préventif, après {SESSION_MAX} musiques")
            nb_erreurs, nb_ok = len(journal.erreurs), len(telechargees)
            journal.perime = False
            courante.update(deezer=entree.get("deezer"), categorie=entree.get("categorie"))
            recherche.lancer(i)   # cherche déjà les musiques suivantes pendant que celle-ci se télécharge
            try:
                adresse = recherche.obtenir(i, journal) if doit_choisir(entree) else url_video(entree)
                if adresse:
                    ydl.extract_info(adresse, download=True)
            except AucuneVideo as e:
                journal.info(f"ERREUR : {e}")   # échec, sans compter dans les séries de blocage
                echecs[cle] = entree.get("title") or "?"
                if suivi:
                    suivi.maj(erreurs=len(echecs))
                i += 1
                continue
            except Exception as e:  # noqa: BLE001
                if suivi and suivi.annule:
                    annule = True
                    break
                journal.error(f"ERREUR : {e}")
            if suivi and suivi.annule:   # annulé pendant la conversion : on s'arrête là
                annule = True
                if entree.get("id") in telechargees:
                    index_ok.add(i)
                break
            if len(telechargees) > nb_ok or len(journal.erreurs) > nb_erreurs:
                session_essais += 1   # les musiques déjà présentes ne comptent pas
            if len(journal.erreurs) > nb_erreurs and entree.get("id") not in telechargees:
                nettoyer_restes(dossier, entree.get("id"))
                echecs[cle] = entree.get("title") or entree.get("id") or "?"
                if i > reessai_jusqua:
                    serie.append(i)
                if suivi:
                    suivi.maj(erreurs=len(echecs))
                # yt-dlp trop ancien pour le YouTube du moment : inutile d'insister
                if journal.perime:
                    perimes.append(i)
                    if len(perimes) >= PERIME_SEUIL:
                        for j in perimes:   # pas de vrais échecs : elles seront retentées
                            echecs.pop(entrees[j].get("id") or j, None)
                        perime = True
                        log(f"[{titre}] yt-dlp {yt_dlp.version.__version__} ne sait plus décoder YouTube "
                            f"(calcul du lecteur en échec, seules les miniatures sont disponibles) : arrêt "
                            f"({i + 1 - len(perimes)}/{len(entrees)} traitées). Ni les cookies ni une pause "
                            f"n'y changent rien : monte la version de yt-dlp dans requirements.txt "
                            f"(https://pypi.org/project/yt-dlp/) puis redémarre. Les musiques restantes "
                            f"seront retentées.")
                        if suivi:
                            suivi.maj(erreurs=len(echecs), etat="yt-dlp à mettre à jour")
                        break
                    i += 1
                    continue
                perimes = []
                # Blocage anti-robot : inutile d'insister (nouvelle session / pause n'y font rien)
                if est_blocage_robot(journal.erreurs[-1]):
                    robot.append(i)
                    if ROBOT_SEUIL and len(robot) >= ROBOT_SEUIL:
                        for j in robot:   # pas de vrais échecs : elles seront retentées
                            echecs.pop(entrees[j].get("id") or j, None)
                        bloque = True
                        log(f"[{titre}] YouTube demande de confirmer qu'on n'est pas un robot : "
                            f"arrêt ({i + 1 - len(robot)}/{len(entrees)} traitées). Ajoute un fichier "
                            f"cookies.txt dans le dossier config pour débloquer.")
                        if suivi:
                            suivi.maj(erreurs=len(echecs), etat="Bloqué par YouTube (anti-robot)")
                        break
                    i += 1
                    continue
                robot = []
                if BLOCAGE_SEUIL and len(serie) >= BLOCAGE_SEUIL:
                    # Plusieurs échecs d'affilée : YouTube a sans doute bloqué la session.
                    # 1er recours : nouvelle session et on réessaie tout de suite.
                    # Si ça échoue encore avec une session neuve : courte pause.
                    if not session_neuve:
                        nouvelle_session(f"{len(serie)} échecs d'affilée")
                    elif pauses < BLOCAGE_MAX:
                        pauses += 1
                        reprise = datetime.now() + timedelta(minutes=BLOCAGE_PAUSE_MIN)
                        log(f"[{titre}] Toujours bloqué avec une nouvelle session : pause "
                            f"{pauses}/{BLOCAGE_MAX}, reprise à {reprise:%H:%M}.")
                        if suivi:
                            suivi.maj(etat=f"YouTube bloque : pause, reprise à {reprise:%H:%M}",
                                      vitesse=None, eta=None)
                        fin_pause = time.time() + BLOCAGE_PAUSE_MIN * 60
                        while time.time() < fin_pause and not (suivi and suivi.annule):
                            time.sleep(2)
                        nouvelle_session("après la pause")
                    else:
                        serie = []   # plus de pauses possibles : on saute simplement
                        i += 1
                        continue
                    # on réessaie les musiques de la série
                    for j in serie:
                        echecs.pop(entrees[j].get("id") or j, None)
                    if suivi:
                        suivi.maj(erreurs=len(echecs))
                    reessai_jusqua = serie[-1]
                    i = serie[0]
                    serie = []
                    continue
            else:
                serie = []
                robot = []
                perimes = []
                index_ok.add(i)
                if entree.get("id") in telechargees:
                    session_neuve = False
            i += 1
        index_echecs = [j for j, e in enumerate(entrees) if (e.get("id") or j) in echecs]
        echecs = list(echecs.values())
    finally:
        fermer(ydl)
        recherche.arreter()
        if lissage:
            lissage.terminer()
    telechargees.discard(None)
    if annule:
        nettoyer_annulation(dossier)
        log(f"[{titre}] annulé depuis Discord ({len(telechargees)} musique(s) déjà téléchargée(s)).")
    if suivi:
        suivi.maj(faites=len(entrees), video_frac=0.0, etat="Annulé" if annule else "Terminé")

    if echecs:
        log(f"[{titre}] {len(echecs)} musique(s) en erreur, sautée(s) :")
        for v in echecs:
            print("  -", v, flush=True)
    if ignorees:
        log(f"[{titre}] {len(ignorees)} vidéo(s) ignorée(s) (autre chaîne) :")
        for v in ignorees.values():
            print("  -", v, flush=True)
    resume = {
        "titre": titre,
        "dossier": dossier,
        "total": len(entrees),
        "telechargees": len(telechargees),
        "ignorees": len(ignorees),
        "erreurs": len(echecs),
        "echecs": echecs,
        "index_echecs": index_echecs,
        "bloque": bloque,
        "perime": perime,   # arrêt : yt-dlp à mettre à jour
        "annule": annule,
        "index_ok": sorted(index_ok),
    }
    if RANGEMENT:
        resume.update(classement, fichiers=fichiers)
    log(f"[{titre}] terminé : {resume['telechargees']} téléchargée(s), "
        f"{resume['ignorees']} ignorée(s), {resume['erreurs']} erreur(s).")
    return resume


# ---------------------------------------------------------------------------
# Mode ligne de commande (playlists.txt)
# ---------------------------------------------------------------------------
def traiter(url):
    try:
        telecharger(url)
    except Exception as e:  # noqa: BLE001
        log(f"Erreur sur {url} : {e}")


def lire_playlists():
    urls = []
    if os.environ.get("PLAYLISTS"):
        urls += re.split(r"[\s,]+", os.environ["PLAYLISTS"])
    if os.path.isfile(FICHIER_PLAYLISTS):
        with open(FICHIER_PLAYLISTS, encoding="utf-8") as f:
            urls += [l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")]
    return list(dict.fromkeys(u for u in urls if u))   # sans doublons, ordre conservé


def une_passe():
    urls = lire_playlists()
    if not urls:
        log(f"Aucune playlist trouvée. Ajoute des URL dans {FICHIER_PLAYLISTS}.")
        return
    log(f"{len(urls)} lien(s) à traiter, format {FORMAT}, destination {DOSSIER}")
    with ThreadPoolExecutor(max_workers=PLAYLISTS_EN_PARALLELE) as pool:
        list(pool.map(traiter, urls))
    log("Passe terminée.")


if __name__ == "__main__":
    if FORMAT not in ("m4a", "mp3", "mp4"):
        sys.exit(f"FORMAT invalide : {FORMAT} (attendu : m4a, mp3 ou mp4)")
    verifier_dossier()
    # Rangement par artiste / album (ce fichier est lancé directement : bibliotheque.py
    # renseigne RANGEMENT dans le module « playlist », pas dans celui-ci)
    import bibliotheque
    RANGEMENT = bibliotheque.ranger_telechargement
    bibliotheque.migrer_registres()

    while True:
        une_passe()
        if INTERVALLE_HEURES <= 0:
            break
        log(f"Prochaine vérification dans {INTERVALLE_HEURES} h.")
        time.sleep(INTERVALLE_HEURES * 3600)
