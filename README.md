# Sillon — copilote de production connecté à FL Studio

Tu parles normalement (« rends ma voix plus aérienne », « trouve ce qui masque le refrain »), Sillon lit ton projet FL,
écoute, cherche sur le web si besoin, planifie, **modifie réellement** le projet, vérifie, et tout reste annulable.

## Démarrer

1. Double-clic sur `Sillon.bat` (crée le port MIDI virtuel **Sillon** et ouvre la fenêtre).
2. Ouvre FL Studio **après** Sillon.
3. Une seule fois — FL › Options › MIDI settings :
   - **Input** : sélectionne `Sillon`, coche *Enable*, Controller type = **Sillon Bridge**, Port = **200**.
   - **Output** : sélectionne `Sillon`, Port = **200** (le même).
4. Le voyant en haut passe au vert avec le nom du projet.

Prérequis (déjà installés sur ce PC) : Python 3.12 + `mido python-rtmidi numpy scipy soundfile soundcard pywebview`,
loopMIDI (pilote teVirtualMIDI), Claude Code connecté à ton compte (`claude` dans le terminal).
Aucune clé API : la conversation passe par ton abonnement Claude.

Modes : **Analyse** (lecture seule), **Exécution** (chaque modif est soumise à validation — « Tout appliquer pour cette
demande » pour accélérer), **Autonome** (agit directement). Historique : chaque demande = un groupe annulable.

Depuis Claude Code directement (Sillon doit tourner) :
`claude mcp add sillon -e PYTHONPATH=<chemin du dossier sillon> -- python -m sillon.mcp_proxy`

## Architecture

```
 Interface (ui/, fenêtre pywebview)  ──SSE/HTTP──┐
                                                  ▼
 claude -p (abonnement) ──MCP stdio──► mcp_proxy ──HTTP──► server.py ─► engine.py (modes, validations, outils)
                                                                        ├─ fl.py      lecture projet / modifs journalisées
                                                                        ├─ audio.py   écoute loopback + analyse
                                                                        ├─ pianoroll  notes (.pyscript + .mid)
                                                                        ├─ knowledge  mémoire + inventaire plugins
                                                                        └─ bridge.py ─SysEx─► port "Sillon" ─► FL : device_Sillon.py
```

Le script FL est volontairement minimal : il exécute des **lots d'appels de l'API officielle** et renvoie les résultats.
Toute l'intelligence est côté application (testable sans FL : `python -m pytest tests`).

## Ce qui marche / ce qui ne marche pas (limites réelles de FL)

> État au 2026-11-30, **testé sur FL Studio 21.2.3 Producer Edition réel (API 30)** :
> - **Lecture complète d'un vrai projet en 0,16 s** : 12 pistes mixer, 308 channels, chaînes de plugins.
> - **Cycle d'écriture vérifié** sur une piste vide : réglage à -3 dB, relecture à -3,00 dB, annulation, retour
>   exact à 0 dB.
> - **Le port MIDI survit aux relances de Sillon.**
> - **Particularités de l'API 30, toutes gérées par Sillon :**
>   - `getCurrentTempo(False)` renvoie des millièmes de BPM ;
>   - un fader à zéro renvoie `-inf` dB ;
>   - `getRouteToLevel` et `getEqGain` n'existent pas (niveau des sends et EQ intégré du mixer indisponibles) ;
>   - les caractères spéciaux des noms (`°`) sont altérés par FL.
>
> `fl_api_check` refait ce diagnostic pour n'importe quelle version de FL.
> - **Écoute réelle vérifiée** : -11,1 LUFS mesurés sur le morceau en lecture.
> - **Réglage par valeur cible vérifié** : -3, -10,5 et +4 dB atteints à 0,03 dB près, en 20 à 30 ms. Il fait deux
>   mesures groupées au lieu d'un balayage audible.
> - **Paramètres de plugins lus en réel.** Leur écriture (`set_param`) et le Mix Doctor restent à tester sur le vrai FL.

| Capacité | État |
|---|---|
| Lire mixer, plugins par slot, paramètres (valeur + affichage), routing, channels, patterns, tempo | OK via API |
| Régler un paramètre en unités réelles (« -6 dB », « 1200 Hz ») | OK (recherche dichotomique sur l'affichage), vérifié par relecture |
| Volume/pan/mute/solo/nom/stéréo des pistes, routing, channels | OK, annulable |
| Écouter le projet ou une piste isolée (solo temporaire) : LUFS, true peak, spectre, résonances, sibilances, phase | OK si FL sort sur la carte son par défaut |
| VU-mètres de toutes les pistes pendant la lecture | OK |
| Analyse de fichiers audio + comparaison à une référence | OK |
| Écrire des notes | Semi-auto : Sillon génère le script « Sillon - Appliquer » ; tu le lances depuis le menu Scripts du piano roll (puis Ctrl+Alt+Y) — FL n'a pas d'API pour lancer un script de piano roll |
| **Charger un plugin dans un slot** | **Impossible via l'API FL.** Sillon te demande de le charger et **détecte tout seul** quand c'est fait, puis le règle |
| Lire les notes existantes / les clips de playlist / rendre l'audio | Impossible via l'API : export manuel puis `analyze_audio_file` |
| EQ intégré des pistes mixer, niveau des sends | Selon version de l'API (FL 2024+), erreurs propres sinon |

## Production (créer des morceaux)

« Fais-moi une prod trap sombre à 140 », « refais un truc dans le style de <lien> » :

- `analyze_reference` : télécharge l'audio du lien (yt-dlp + ffmpeg) ou lit un fichier, et en extrait le **style**.
  Il retrouve le tempo, avec son double et sa moitié, la tonalité, la progression d'accords, la grille de batterie,
  le swing, les sections par énergie, la place du sub et la balance spectrale. Testé en aller-retour sur des prods de
  Sillon à 72, 90, 128, 140 et 160 BPM : tempo et tonalité justes, accords reconnus (le point de départ de la boucle
  peut être décalé), grille de batterie approximative. Testé une fois sur un vrai beat YouTube : le téléchargement
  et l'analyse marchent, mais sur une vraie prod mixée la grille de batterie et les accords sont peu fiables.
  L'assistant les corrige alors avec sa connaissance du genre.
- `create_production` : l'assistant écrit un plan (tempo, tonalité, progression, motifs de batterie avec rolls et
  ghost notes, 808 avec slides, mélodies, sections et arrangement, mix). Sillon en tire :
  - un **MIDI multipiste** à glisser dans FL : une piste par instrument, plus le tempo et les marqueurs de sections.
    La structure du fichier est vérifiée par les tests ; l'import dans FL reste **à vérifier**, notamment comment FL
    traite les marqueurs ;
  - des **stems wav** et une **préécoute mixée**, rendue avec les samples d'origine de FL et les synthés de Sillon
    (808, sub, pad, cordes, keys, pluck, arp, cloche FM, lead), avec sidechain, reverb, limiteur et sonie visée ;
  - l'**analyse de la préécoute** et son écart avec la référence, pour corriger et relancer.
- `set_steps` : écrit les rythmes directement dans le step sequencer de FL (API officielle, annulable).
- `find_samples` : recherche parmi les 2 700 samples d'origine de FL. Beaucoup sont de l'OGG dans un conteneur
  WAV : Sillon les décode lui-même.
- Règle : on s'inspire du style, on ne recopie jamais une mélodie, un texte ou un sample identifiable.

Les prods sont enregistrées dans `Documents\Sillon Prods\<nom>\`. Le chat affiche un lecteur et un bouton pour ouvrir
le dossier. La préécoute sert de maquette : le son final vient des instruments de FL que tu charges sur les channels
importés.

## Mix vocal guidé par la mesure

`plan_vocal_mix` simule et `mix_vocal` applique. Sillon procède ainsi :
1. Il coupe un instant les effets de la piste pour écouter la **voix sèche**.
2. Il la compare à un **profil tonal cible par style** : rap moderne, aérien, intime, sombre, agressif ou lofi.
3. Il calcule les réglages sur ta chaîne existante :
   - Fruity Parametric EQ 2 : passe-haut, boue, résonances mesurées, présence, sibilances, air ;
   - Fruity Compressor : seuil réglé selon le facteur de crête ;
   - Reeverb 2 : déclin, pré-délai, coupe-bas, dose.
4. Il applique avec vérification. Un snapshot est pris avant, donc tout s'annule en un clic.
5. Il **réécoute** et rend un verdict avant/après : écart à la cible, sibilances, dynamique.
6. Il **place la voix dans la prod** : il mesure la sonie de la voix seule et de la prod sans la voix, puis règle
   le fader.

Les paramètres sont reconnus par leur sens, en français comme en anglais. Sur le vrai FL, les cartes de paramètres
de l'EQ 2, du Fruity Compressor et du Reeverb 2 (noms français) sont vérifiées ; l'application complète reste à
tester sur une vraie session.

Seules les **résonances fixes** sont coupées : celles qui restent présentes quelle que soit la note chantée.
Sur une voix chantée, les pics du spectre moyen sont surtout les notes elles-mêmes ; les couper abîmait la mélodie.

**Autres outils voix :**
- **« Comme la voix de X »** (`reference=`) : la voix du morceau de référence est isolée, puis Sillon mesure son
  équilibre, sa compression et sa reverb (la traîne après les phrases). Ta voix vise ce profil.
- **`balance_vocals`** : lead, doubles, backs et adlibs sont écoutés un par un, puis placés en niveau et en stéréo.
- **`mix_vocal_file`** : mix d'une voix en fichier, sans FL. La chaîne de traitement :
  1. réduction de bruit, seulement si de vrais silences permettent d'apprendre le bruit ;
  2. respirations adoucies ;
  3. passe-haut et EQ ;
  4. de-esser dynamique ;
  5. compresseur à anticipation ;
  6. saturation ;
  7. doubles gauche/droite ;
  8. reverb avec une vraie réponse impulsionnelle FL ;
  9. delay au tempo ;
  10. autotune optionnel (vocodeur WORLD, vitesse du hard tune au naturel).

  Tu obtiens la voix mixée, le mix avec l'instru et les réglages à refaire dans FL.

## Outils avancés

- **Mix Doctor** (`mix_doctor`) : mesure toutes les pistes, écoute le master, puis écoute chaque piste isolée.
  Il calcule les conflits de fréquences entre pistes, en donnant la priorité à la voix, et rend un diagnostic
  classé P1, P2, P3 : problème, preuve, action.
- **EQ de correspondance** (`match_eq`) : donne les corrections d'EQ pour rapprocher ton son d'une référence.
- **Variantes** (`create_variations`) : jusqu'à 4 directions d'une même prod, chacune avec un lecteur dans le chat.
- **Analyse de voix** (`analyze_vocal`) : tonalité chantée, tessiture, justesse en cents, et réglage de Pitcher
  conseillé.
- **Vocal chops, textures, couleur du master** dans les prods : les 47 voix des packs FL, du vinyle, de la bande,
  de la pluie, plus des réglages lofi, warmth et width.
- **Vigie** : pendant la lecture, Sillon prévient tout seul si le master sature et propose de corriger.
- **Dictée vocale** : bouton micro dans la barre de saisie, s'il est disponible.
- **Instance de test isolée** : `SILLON_PORT=7390 SILLON_NO_MIDI=1 SILLON_DATA=... SILLON_OUT=...
  pythonw -m sillon --headless`. Elle ne touche ni au port MIDI ni aux données de l'instance principale.

## Séparation de pistes et relevé de morceaux

- **`separate_stems`** sépare un morceau en voix, batterie, basse et instruments grâce à Demucs, qui tourne en local.
  Il faut environ 100 s pour un morceau de 3 min sur le processeur. Les WAV sont rangés dans
  `Sillon Prods\Pistes separees`, prêts à glisser dans FL.
- **`transcribe_reference`** relève un morceau piste par piste, pour pouvoir le refaire :
  - tempo et batterie, lus sur la piste batterie ;
  - basse et 808, lues sur la piste basse ;
  - mélodie et accords, lus sur la piste instruments ;
  - tonalité, déduite du chroma et pondérée par la basse.
- **Test réel sur « MNG Act 3 N°VII »** : 140 BPM, ré# mineur et basse Si / Do# / Ré# relevés correctement.
  La mélodie passe de 2 notes lisibles sur le mix à 12 notes sur la piste séparée.
- **Relevé v2** :
  - séparation en 6 pistes : voix, batterie, basse, piano, guitare, autres ;
  - tempo précis, chaque temps recalé sur les vrais coups de batterie ;
  - Basic Pitch (Spotify) lancé piste par piste ;
  - filtre des fuites de batterie, registres respectés ;
  - accords symbolisés, un par demi-mesure.
- **Rendu du relevé** (`render_transcription`) : les sons et le kit sont choisis par **reconnaissance de timbre**.
  Chaque son disponible est comparé aux pistes séparées de l'original. Export MIDI et WAV.
- **`render_midi`** : n'importe quel MIDI en WAV.
- **`fidelity_score`** : note de 0 à 100 de la ressemblance avec une référence (harmonie, rythme, spectre, sonie).
- **Prérequis** :
  - `pip install torch --index-url https://download.pytorch.org/whl/cpu` puis `pip install demucs` ;
  - un Python 3.11 isolé dans `%APPDATA%\Sillon\basic-pitch-env`, avec `basic-pitch[onnx] librosa pyworld`, pour le
    relevé v2 et l'autotune.

  Sans ces paquets, Sillon se rabat sur des méthodes plus simples, moins précises.

## Ambiances et références

- **Moteur d'ambiance** : sombre, triste, gore, mélancolique, agressif ou joyeux. Chaque ambiance fixe la gamme
  (phrygien, mineur harmonique…), les grilles, la manière d'écrire la mélodie (contour, notes de tension, fin non
  résolue) et les sons. Une demande sombre ne sort plus joyeuse.
- **Tonalité** : mineur et relatif majeur sont départagés par les accords réellement joués et par la basse.
- **D'une référence**, une prod reprend automatiquement l'équilibre spectral, la largeur stéréo, le **groove**
  (micro-décalages de chaque double-croche) et l'équilibre batterie / basse / musique.

## Mastering des prods

- Équilibrage automatique des pistes par rôle.
- Glue douce, soft clip des seules crêtes, puis un vrai limiteur : plafond -1 dBTP, 6 dB de limitation au maximum.
- Couleur du master dosée en parallèle. Le volume vise -9 à -11 LUFS sans écraser.

## Sortie sur les plateformes

`prepare_release` prépare un package conforme aux exigences habituelles des distributeurs. Le package contient :
- un master WAV 44,1 kHz en 24 bits, avec un true peak inférieur ou égal à -1 dBTP ;
- un MP3 en 320 kbit/s ;
- une pochette de 3000×3000 en RGB, fournie ou générée ;
- les fichiers `metadata.json` et `CHECKLIST.txt` ;
- les liens vers les distributeurs.

Spotify, Apple Music et Deezer n'acceptent aucun envoi direct d'un particulier. Il faut passer par un distributeur
(DistroKid, TuneCore, Amuse, CD Baby, RouteNote), avec un compte et une déclaration des droits. C'est toi qui fais
l'envoi final. Le package est rangé dans `Documents\Sillon Prods\Release - <artiste> - <titre>\`.

## Données

`%APPDATA%\Sillon` : `sessions/` (conversations), `journal.json` (historique annulable), `memory.json`
(préférences, contexte par projet, chaînes, recherches), `snapshots/`, `captures/` (dernières écoutes), `midi/`.
