# Bot musique pour NAS UGREEN

Bot Discord qui télécharge de la musique depuis YouTube directement sur un NAS (UGREEN ou tout NAS avec Docker), dans le dossier `music`.
Tout se pilote avec des commandes Discord ; le bot tourne dans Docker en permanence et redémarre avec le NAS.

> Guide complet pas à pas (installation, Discord, dépannage) : **[Guide-bot-musique.pdf](Guide-bot-musique.pdf)**

![Fonctionnement du bot : Discord, l'appli mobile et les planificateurs alimentent une file unique ; la musique est téléchargée depuis YouTube, reconnue sur Deezer puis rangée dans le dossier music du NAS](docs/images/architecture.png)

## Fonctionnalités

- **`/add <lien>`** : télécharge une vidéo ou une playlist YouTube entière (audio m4a avec titre, artiste et pochette intégrés).
- **`/chanson <titre>`** : télécharge une chanson à partir de son nom, avec ou sans l'artiste (« master of puppets », « metallica master of puppets »), sans chercher le lien YouTube. Le bot propose les chansons trouvées sur Deezer dans une liste (artiste et son nombre de fans, album, durée, lien ▶ pour écouter un extrait de 30 s sur Deezer) : la version studio d'abord, les lives et remixes à part. La chanson choisie est rangée dans `Artiste/Album/`, comme avec `/artiste`.
- **`/artiste <nom> [nombre]`** : toute la discographie studio d'un artiste (albums complets, EP, singles, sans doublons), ou ses N titres les plus populaires. Chaque titre est pris sur son album studio d'origine, avant les singles, best-of et éditions deluxe ; les albums live et les lives, démos ou remixes des bonus sont écartés. Le bot propose d'abord les artistes trouvés sur Deezer dans une liste (vrai nom pour les artistes solo, nombre d'albums, de titres et de fans) ; une fois le bon choisi, il affiche une fiche du téléchargement (visible de toi seul) avec la photo de l'artiste et un lien vers sa chaîne YouTube. Le bouton « Annuler le téléchargement » l'arrête ; si le dossier de l'artiste a été créé par ce téléchargement, il est supprimé. Le vrai nom et la chaîne YouTube viennent de MusicBrainz, quand l'artiste y est référencé.
- **`/top`** : top 10 du jour France, USA et Monde (classements Deezer), aussi téléchargé automatiquement chaque soir.
- **`/suivre <lien>`** : suit une playlist ; ses nouvelles musiques sont téléchargées automatiquement (vérification toutes les 6 h). `/suivies` liste les playlists suivies, `/retirer <numéro>` en arrête une, `/verifier` force la vérification.
- **`/ranger`** : range les musiques déjà présentes par artiste et album (voir [Organisation des musiques](#organisation-des-musiques)).
- **`/update`** : avancement en direct (pourcentage global, musique en cours, vitesse, file d'attente) ; un bouton annule le téléchargement en cours et une liste permet de retirer un lien de la file d'attente.
- Musiques déjà présentes sautées, erreurs sautées sans arrêter la playlist.
- Gestion des limites de YouTube : nouvelle session automatique, pause et reprise en cas de blocage anti-robot, prise en charge d'un `cookies.txt`.
- Discret : toutes les commandes et réponses ne sont visibles que par la personne qui les utilise.
- **`/help`** : rappel de toutes les commandes.

### Aperçu dans Discord

Les images ci-dessous reproduisent les réponses du bot (textes et champs repris du code) avec un artiste fictif.

| `/chanson` : choix de la version | `/artiste` : fiche du téléchargement | `/update` : suivi en direct |
|---|---|---|
| ![Réponse de /chanson : liste des chansons trouvées sur Deezer avec leurs fans, album et durée](docs/images/discord-chanson.png) | ![Fiche de /artiste : vrai nom, albums, fans Deezer, chaîne YouTube, statut et bouton d'annulation](docs/images/discord-artiste.png) | ![Suivi /update : barre d'avancement, musique en cours, vitesse, temps restant et file d'attente](docs/images/discord-update.png) |

## Installation rapide

1. **Créer le bot Discord** sur [discord.com/developers/applications](https://discord.com/developers/applications) : *New Application* → onglet *Bot* → *Reset Token* (copie le token).
   Invite-le avec *OAuth2 → URL Generator* : scopes `bot` + `applications.commands`, permissions *Send Messages* et *Embed Links*.
2. **Récupérer le projet** sur le NAS (dans un dossier, par ex. `docker/yt-music`) :
   ```bash
   git clone https://github.com/Rycrem/musicobot.git yt-music
   ```
   ou télécharge le zip du repo, décompresse-le et copie le dossier sur le NAS (le bot en fera un dépôt git au premier démarrage).
   Si tu reprends une ancienne installation, copie seulement tes fichiers (`bot.conf`, `cookies.txt`, `playlists_suivies.json`…) dans le nouveau dossier `config` : ne remplace pas le dossier entier, `config/bot.conf.example` est nécessaire à la construction.
3. **Adapter `docker-compose.yml`** : le chemin du dossier music du NAS (partie gauche) :
   ```yaml
   volumes:
     - /volume1/partage/music:/music   # ← ton chemin
     - ./config:/config
     - .:/code                         # ne pas toucher : sert à la mise à jour
   ```
4. **Lancer** : application Docker d'UGOS → *Projet → Créer* → choisir le dossier `yt-music` (ou `docker compose up -d --build` en SSH).
5. **Configurer** : au premier lancement, le bot crée `config/bot.conf` à partir de [`config/bot.conf.example`](config/bot.conf.example).
   Remplis au minimum `DISCORD_TOKEN` (et `GUILD_ID` pour que les commandes apparaissent tout de suite), puis redémarre le conteneur.
6. Dans Discord, tape **`/help`**.

Journaux attendus au démarrage :

```
Mise à jour : branche main de https://github.com/Rycrem/musicobot.git
Mise à jour : déjà à jour (a609f16)
yt-music : image version 11
Propriétaire du dossier music : UID=1000 GID=10
Deno OK (déchiffrement YouTube disponible)
Connexion à Discord…
Bot connecté : MonBot#1234 — dossier de destination /music, format m4a
```

## API HTTP (pour une application mobile)

Le bot peut aussi être piloté par une application, sans passer par Discord : recherche d'une chanson ou d'un
artiste sur Deezer, téléchargement, file d'attente et annulation. L'API utilise **la même file** que les commandes
Discord (mêmes règles de rangement, mêmes registres de doublons).

- Éteinte par défaut. Pour l'activer, renseigne `API_TOKEN` dans `config/bot.conf` (24 caractères minimum, voir
  [`bot.conf.example`](config/bot.conf.example)), puis **relance le projet** (le port est dans `docker-compose.yml`).
- Le port `8787` n'est publié que sur le NAS lui-même (`127.0.0.1`). Pour y accéder depuis un téléphone, place un
  reverse proxy HTTPS devant (sur DSM : Panneau de configuration → Portail de connexion → Avancé → Proxy inversé,
  source `https://ton-nas:port`, destination `http://localhost:8787`). Sans proxy, utilise `API_CERT` / `API_CLE`.
- Toutes les routes demandent `Authorization: Bearer <API_TOKEN>` ; un jeton refusé fait attendre 1 s la réponse.

| Route | Rôle |
|---|---|
| `GET /api/sante` | Test de connexion (`{"ok": true, "version": 1}`) |
| `GET /api/chansons?q=` · `POST /api/chansons {id}` | Chercher / télécharger une chanson |
| `GET /api/albums?q=` · `POST /api/albums {id}` | Chercher / télécharger un album entier |
| `GET /api/artistes?q=` · `POST /api/artistes {id, nombre}` | Chercher / télécharger un artiste (`nombre` 0 = tout) |
| `POST /api/liens {url}` | Télécharger un lien |
| `GET /api/file` | Tâches en cours / en attente (avancement) et dernières terminées |
| `DELETE /api/taches/<numéro>` | Annuler une tâche |

Les tests tournent sans Discord : `python -m unittest discover tests`.

## Lissage du volume

Les audios de YouTube n'ont pas tous le même volume. Le bot peut les ramener au même niveau sonore (norme EBU R128,
cible **-14 LUFS**, comme YouTube et Spotify) : le fichier est mesuré, puis réencodé une fois (AAC ou MP3 à 192 kb/s)
avec un simple gain, sans écraser la dynamique ni jamais saturer les pics. Titre, artiste, album, pochette et autres tags sont conservés. Le
résultat est contrôlé (durée, niveau) avant de remplacer l'original ; au moindre doute, l'original reste intact.

- **Nouveaux téléchargements** : activé par défaut (une ligne « Volume lissé : … LUFS » apparaît dans les journaux pour chaque musique) ; mets `NORMALISER: "0"` dans `docker-compose.yml` pour le couper (il faut alors recréer le conteneur), et règle
  `CIBLE_LUFS` si tu veux (`-14`, ou `-16` pour plus doux), puis redémarre. Compte quelques secondes de plus par musique.
- **Lissage de nuit** : le réencodage fait swapper un NAS modeste. Par défaut (`LISSAGE_FENETRE: "02:00-07:00"`), une musique
  téléchargée en journée garde son volume d'origine ; son chemin est noté dans `config/lissage_en_attente.txt` et elle est lissée
  la nuit suivante, **une à la fois** (`LISSAGE_PARALLELE: "1"`, tout le conteneur confondu), en priorité basse pour le processeur
  (`nice`) et le disque (`ionice`). Les journaux disent « reporté à la nuit » puis « Lissage de nuit : … ». Ce qui n'a pas pu être
  lissé avant 07:00 reprend la nuit suivante. `LISSAGE_FENETRE: ""` : retour au lissage immédiat. La plage peut passer minuit
  (`23:00-06:00`).
- **Mémoire** : le conteneur est plafonné à 1,5 Go, swap compris (`mem_limit` / `memswap_limit` dans `docker-compose.yml`). Si un pic
  dépasse, Docker le redémarre et la file reprend (`reprise.py`). Modifier ces valeurs demande de **recréer** le conteneur
  (UGOS > Projet > `yt-music` > arrêter puis démarrer, ou `docker compose up -d`) ; la reconstruction de l'image n'est pas nécessaire.
- **Musiques déjà sur le NAS** : sans SSH, dans DSM > Container Manager > Conteneur > `yt-music-bot` > Détails >
  Terminal > Créer > `bash`. Dans ce terminal, `cd /app` puis les commandes ci-dessous (sans `docker compose run --rm
  playlists`). Pour que ça continue si tu fermes la fenêtre : `nohup python normaliser_bibliotheque.py --appliquer > /music/.lissage.log 2>&1 &`
  puis `tail -f /music/.lissage.log`. Avec SSH, dans le dossier du projet :
  ```
  docker compose run --rm playlists python normaliser_bibliotheque.py              # essai à blanc : liste, ne change rien
  docker compose run --rm playlists python normaliser_bibliotheque.py --appliquer  # réécrit les fichiers
  ```
  Options : `--cible -14`, `--limite 20` (pour essayer sur quelques fichiers), `--sauvegarde /music/.avant-lissage`
  (garde une copie de chaque original), `--parallele 2`. On peut interrompre (Ctrl+C) et relancer : les fichiers déjà au
  bon niveau sont sautés.

## Configuration

| Fichier | Contenu |
|---|---|
| `config/bot.conf` | Token Discord, ID du serveur, personnes et salons autorisés, salon d'annonce du top. **Jamais versionné.** |
| `docker-compose.yml` | Chemin du dossier music et réglages : format (`m4a`/`mp3`/`mp4`), heure du top (`TOP_HEURE`), fréquence de vérification des playlists (`VERIF_HEURES`)… |
| `config/attente/` | Téléchargements en cours, avant leur rangement. Créé et vidé par le bot (voir [Dossier d'attente](#dossier-dattente)). |
| `config/cookies.txt` | Optionnel : cookies d'un compte YouTube si YouTube bloque le NAS (« Sign in to confirm you're not a bot »). **Jamais versionné.** |

Les fichiers de `config/` qui contiennent des secrets ou des données locales sont exclus par le [`.gitignore`](.gitignore).

### Dossier d'attente

Pendant un téléchargement, la musique est d'abord écrite dans un dossier d'attente, puis rangée par artiste et album une fois ses tags écrits. Ce dossier est **hors de la bibliothèque** : par défaut `config/attente/` (à côté de `bot.conf`). Dans le dossier music, Audio Station (ou Plex, Jellyfin…) l'indexait pendant le téléchargement et affichait un faux album « .telechargement », parfois avec des fichiers incomplets.

- Pour le placer ailleurs, renseigne `DOSSIER_ATTENTE` dans `docker-compose.yml` (chemin dans le conteneur). Si `config/` n'est pas utilisable, le bot retombe sur l'ancien emplacement, `music/.telechargement`.
- Au démarrage, le bot supprime l'ancien dossier `music/.telechargement` s'il est vide. S'il contient encore des musiques (téléchargement interrompu), il le signale dans les journaux : **`/ranger`** les range. Pense ensuite à relancer l'indexation d'Audio Station (Panneau de configuration → Service d'indexation) pour effacer l'ancien faux album.

## Organisation des musiques

Les musiques sont rangées par artiste et album ; seul le top du jour garde son dossier :

```
music/
├── <Artiste>/
│   ├── <Album>/
│   │   ├── 01 - <Titre>.m4a
│   │   └── 02 - <Titre>.m4a
│   └── <Titre d'un single>.m4a
├── Top du jour/            /top et top automatique : <Artiste> - <Titre>.m4a
└── Non classés/            musiques non reconnues sur Deezer
```

- Chaque musique est reconnue sur Deezer : directement pour `/top`, `/artiste` et `/chanson`, d'après le titre de la vidéo pour `/add` et les playlists suivies. Ses tags sont réécrits (titre, artiste, artiste de l'album, album, numéro de piste, année, genre, pochette de l'album) : Audio Station, Plex ou Jellyfin les classent correctement. Quand un morceau existe en plusieurs versions, c'est celle de l'album d'origine qui est retenue (plutôt qu'un single ou une compilation).
- Pour `/top`, `/artiste` et `/chanson`, seule la version studio est téléchargée. Le bot cherche d'abord la piste audio officielle sur YouTube Music (chaîne « Artiste - Topic », publiée par la maison de disques) ; à défaut, un résultat de recherche YouTube. Dans les deux cas, le titre doit être celui du morceau, sans live, clip, vidéo, paroles, remix, version longue… (sauf si le morceau Deezer en est un), l'artiste doit correspondre (YouTube Music) et la durée doit être celle du morceau Deezer à 3 secondes près (variable `TOLERANCE_DUREE`) : un clip avec une introduction ou un live dure presque toujours plus longtemps. Pour une piste officielle de YouTube Music (titre identique), l'écart toléré monte à 10 secondes (`TOLERANCE_DUREE_MUSIC`) : Deezer et YouTube n'ont pas toujours le même master, et la piste à ±3 s est préférée quand il y en a une. Entre plusieurs résultats valides, le plus vu est choisi (pour la recherche YouTube, la chaîne de l'artiste d'abord) ; une vidéo d'une autre chaîne doit avoir au moins 1000 vues (variable `VUES_MIN`). Si aucun résultat n'est sûr, le morceau n'est pas téléchargé : il est compté en erreur et retenté la fois suivante.
- Un single n'a pas de dossier d'album : il est directement dans le dossier de l'artiste (ses tags gardent le nom et la pochette du single).
- Le top du jour reste une catégorie à part (« Par dossier » dans Audio Station), avec les mêmes tags : ses musiques apparaissent aussi sous le bon artiste et le bon album.
- Une musique déjà présente dans la bibliothèque (même artiste, album et titre) n'est pas gardée en double.
- Une vidéo non reconnue (remix inconnu de Deezer, live, son de niche…) va dans `Non classés/`. Son artiste est celui du titre (« Artiste - Titre ») ou du dossier `Artistes/<nom>`, jamais le nom de la chaîne YouTube : sans artiste connu, le champ reste vide.
- **`/ranger`** fait la même chose pour les musiques déjà sur le NAS (anciens dossiers `Titres/`, `Top du jour/`, `Artistes/`, playlists…). Les musiques non reconnues restent à leur place et sont listées ; les dossiers vidés sont supprimés. À lancer une fois après la mise à jour, puis quand tu veux.
- Les registres des musiques déjà téléchargées sont communs à toute la bibliothèque (`music/.deja_telecharges*.txt`) ; ceux des anciens dossiers y sont repris automatiquement au démarrage.

### Indexation immédiate dans Audio Station

Le bot écrit directement dans le dossier music : Audio Station ne voit les nouveautés qu'à sa réindexation planifiée (minuit). Un conteneur ne peut pas appeler `synoindex` ; le bot note donc chaque nouveau fichier dans `config/a_indexer.txt` (variable `FICHIER_INDEX`, vide pour désactiver), et une tâche planifiée DSM les indexe chaque minute :

1. DSM > Panneau de configuration > Planificateur de tâches > Créer > Tâche planifiée > Script défini par l'utilisateur.
2. Utilisateur `root`, planification : toutes les minutes.
3. Commande : `sh /volume1/<dossier du projet>/synology/indexer.sh`. Si tes dossiers ne sont pas `/volume1/homes/Maxime/docker/yt-music/config` (liste) et `/volume1/music` (bibliothèque), passe-les en variables : `LISTE=… MUSIC=… sh …/indexer.sh`.

Un assistant interactif, à lancer depuis ton Mac, vérifie le NAS en SSH, teste `synoindex` et affiche la commande exacte à saisir : `sh synology/assistant-indexation.sh`.

Sans cette tâche, rien ne change : les titres apparaissent à la réindexation de minuit.

## Structure du projet

| Fichier | Rôle |
|---|---|
| `bot.py` | Bot Discord : commandes, file d'attente, suivi en direct, tâches planifiées |
| `playlist.py` | Moteur de téléchargement (yt-dlp) : reprise, sessions, gestion des blocages |
| `top.py` | Top du jour, chansons et discographies via l'API publique de Deezer, recherche sur YouTube |
| `api.py` | API HTTP facultative (application mobile), testée dans `tests/` |
| `bibliotheque.py` | Reconnaissance sur Deezer, tags (mutagen) et rangement par artiste / album, `/ranger` |
| `loudness.py`, `normaliser_bibliotheque.py` | Lissage du volume (ffmpeg ebur128) : à chaque téléchargement si `NORMALISER=1`, ou sur toute la bibliothèque avec le script |
| `indexation.py`, `synology/indexer.sh` | Indexation immédiate dans Audio Station (voir ci-dessous) |
| `Dockerfile` | Image Python 3.12 + ffmpeg + Deno + git + yt-dlp + discord.py |
| `entrypoint.sh` | Démarrage avec le propriétaire du dossier music (droits des fichiers) |
| `maj-code.sh` | Mise à jour depuis GitHub à chaque démarrage du conteneur |
| `requirements.txt` | Versions de yt-dlp et discord.py |
| `reprise.py` | Sauvegarde et reprise de la file d'attente après un redémarrage |
| `docs/images/` | Images de ce README |

## Mise à jour

**Il suffit de redémarrer le conteneur** (application Docker d'UGOS → *Conteneur* → *Redémarrer*, ou `docker compose restart` en SSH).
À chaque démarrage, le bot récupère les nouveautés de GitHub (branche `MAJ_BRANCHE` du `docker-compose.yml`) puis lance le code à jour. Les journaux indiquent ce qui a changé :

```
Mise à jour : branche ugreen de https://github.com/Rycrem/musicobot.git
Mise à jour : 4d18dda -> 635af0f
  635af0f Nouvelle commande /radio
```

- **Reprise après un redémarrage** : la file de téléchargement (en cours et en attente) est écrite dans `config/file_attente.json` à chaque changement et relue au démarrage ; les musiques déjà téléchargées sont sautées, la reprise continue là où elle s'était arrêtée. Une tâche qui tournait au moment de l'arrêt est reprise 3 fois au plus (si c'est elle qui fait tomber le bot, on ne boucle pas). `/ranger` n'est pas repris : relance-le. Le fichier est ignoré par git ; supprime-le pour repartir d'une file vide.
- **Tes fichiers ne sont jamais écrasés** : `config/bot.conf`, `cookies.txt`, `playlists_suivies.json`, `file_attente.json` et les registres `.deja_telecharges*` sont ignorés par git. Si un fichier du projet a été modifié à la main sur le NAS et que la mise à jour le touche, elle est annulée (rien n'est écrasé) et les journaux l'indiquent.
- **Nouvelle version de yt-dlp ou discord.py** (`requirements.txt`) : installée automatiquement au démarrage.
- **Changement du `Dockerfile`** (rare : ffmpeg, Deno, Python) : les journaux affichent « reconstruis le projet ». Dans UGOS → *Projet* → *yt-music* → reconstruire, ou en SSH :
  ```bash
  docker compose up -d --build
  ```
- **Changement du `docker-compose.yml`** : il est mis à jour sur le NAS, mais ne s'applique qu'en relançant le projet (pas seulement le conteneur).
- Pour désactiver la mise à jour : `MAJ_AUTO: "0"`. Sans accès à GitHub, le bot démarre avec la version déjà présente.

Pour mettre yt-dlp à jour (par exemple quand YouTube renvoie des erreurs), monte sa version dans [`requirements.txt`](requirements.txt) (numéro pris sur [pypi.org/project/yt-dlp](https://pypi.org/project/yt-dlp/)) puis redémarre.

### Branche `ugreen` : réglages propres à ton NAS

![Chemin d'une modification : PR features/…, main, fusion automatique dans ugreen, puis mise à jour au redémarrage du conteneur](docs/images/mise-a-jour.png)

Le NAS peut suivre une branche dédiée, `ugreen`, pour y mettre ce qui ne concerne que lui (chemin du dossier music, réglages…) sans toucher à `main`.

- Chaque modification de `main` est **fusionnée automatiquement dans `ugreen`** (GitHub Actions, [`fusion-ugreen.yml`](.github/workflows/fusion-ugreen.yml)). La branche est créée au premier passage. En cas de conflit, rien n'est forcé : une issue est ouverte.
- Sur `ugreen`, dans `docker-compose.yml` : ton chemin music et `MAJ_BRANCHE: ugreen`.
- Sur le NAS : `git clone -b ugreen https://github.com/Rycrem/musicobot.git yt-music` (ou le zip de la branche `ugreen`).

### Branches du dépôt

- Les modifications passent par une PR depuis une branche `features/<nom-de-la-feature>`.
- Une branche est supprimée automatiquement une fois sa PR fusionnée ([`nettoyage-branches.yml`](.github/workflows/nettoyage-branches.yml)). Pour nettoyer les anciennes : onglet *Actions* → *Nettoyage des branches fusionnées* → *Run workflow*.

## Avertissement

Projet à usage personnel. Respecte les conditions d'utilisation de YouTube et les droits d'auteur : ne télécharge que des contenus que tu as le droit de conserver.
