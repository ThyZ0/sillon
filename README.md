# Sillon â€” copilote de production connectÃ© Ã  FL Studio

Tu parles normalement (Â« rends ma voix plus aÃ©rienne Â», Â« trouve ce qui masque le refrain Â»), Sillon lit ton projet FL,
Ã©coute, cherche sur le web si besoin, planifie, **modifie rÃ©ellement** le projet, vÃ©rifie, et tout reste annulable.

## DÃ©marrer

1. Double-clic sur `Sillon.bat` (crÃ©e le port MIDI virtuel **Sillon** et ouvre la fenÃªtre).
2. Ouvre FL Studio **aprÃ¨s** Sillon.
3. Une seule fois â€” FL â€º Options â€º MIDI settings :
   - **Input** : sÃ©lectionne `Sillon`, coche *Enable*, Controller type = **Sillon Bridge**, Port = **200**.
   - **Output** : sÃ©lectionne `Sillon`, Port = **200** (le mÃªme).
4. Le voyant en haut passe au vert avec le nom du projet.

PrÃ©requis (dÃ©jÃ  installÃ©s sur ce PC) : Python 3.12 + `mido python-rtmidi numpy scipy soundfile soundcard pywebview`,
loopMIDI (pilote teVirtualMIDI), Claude Code connectÃ© Ã  ton compte (`claude` dans le terminal).
Aucune clÃ© API : la conversation passe par ton abonnement Claude.

Modes : **Analyse** (lecture seule), **ExÃ©cution** (chaque modif est soumise Ã  validation â€” Â« Tout appliquer pour cette
demande Â» pour accÃ©lÃ©rer), **Autonome** (agit directement). Historique : chaque demande = un groupe annulable.

Depuis Claude Code directement (Sillon doit tourner) :
`claude mcp add sillon -e PYTHONPATH=<chemin du dossier sillon> -- python -m sillon.mcp_proxy`

## Architecture

```
 Interface (ui/, fenÃªtre pywebview)  â”€â”€SSE/HTTPâ”€â”€â”
                                                  â–¼
 claude -p (abonnement) â”€â”€MCP stdioâ”€â”€â–º mcp_proxy â”€â”€HTTPâ”€â”€â–º server.py â”€â–º engine.py (modes, validations, outils)
                                                                        â”œâ”€ fl.py      lecture projet / modifs journalisÃ©es
                                                                        â”œâ”€ audio.py   Ã©coute loopback + analyse
                                                                        â”œâ”€ pianoroll  notes (.pyscript + .mid)
                                                                        â”œâ”€ knowledge  mÃ©moire + inventaire plugins
                                                                        â””â”€ bridge.py â”€SysExâ”€â–º port "Sillon" â”€â–º FL : device_Sillon.py
```

Le script FL est volontairement minimal : il exÃ©cute des **lots d'appels de l'API officielle** et renvoie les rÃ©sultats.
Toute l'intelligence est cÃ´tÃ© application (testable sans FL : `python -m pytest tests`).

## Ce qui marche / ce qui ne marche pas (limites rÃ©elles de FL)

> Ã‰tat au 2026-11-30, **testÃ© sur FL Studio 21.2.3 Producer Edition rÃ©el (API 30)** :
> - **Lecture complÃ¨te d'un vrai projet en 0,16 s** : 12 pistes mixer, 308 channels, chaÃ®nes de plugins.
> - **Cycle d'Ã©criture vÃ©rifiÃ©** sur une piste vide : rÃ©glage Ã  -3 dB, relecture Ã  -3,00 dB, annulation, retour
>   exact Ã  0 dB.
> - **Le port MIDI survit aux relances de Sillon.**
> - **ParticularitÃ©s de l'API 30, toutes gÃ©rÃ©es par Sillon :**
>   - `getCurrentTempo(False)` renvoie des milliÃ¨mes de BPM ;
>   - un fader Ã  zÃ©ro renvoie `-inf` dB ;
>   - `getRouteToLevel` et `getEqGain` n'existent pas (niveau des sends et EQ intÃ©grÃ© du mixer indisponibles) ;
>   - les caractÃ¨res spÃ©ciaux des noms (`Â°`) sont altÃ©rÃ©s par FL.
>
> `fl_api_check` refait ce diagnostic pour n'importe quelle version de FL. Les rÃ©glages de plugins (`set_param`),
> l'Ã©coute et le Mix Doctor n'ont pas encore Ã©tÃ© testÃ©s sur le vrai FL.

| CapacitÃ© | Ã‰tat |
|---|---|
| Lire mixer, plugins par slot, paramÃ¨tres (valeur + affichage), routing, channels, patterns, tempo | OK via API |
| RÃ©gler un paramÃ¨tre en unitÃ©s rÃ©elles (Â« -6 dB Â», Â« 1200 Hz Â») | OK (recherche dichotomique sur l'affichage), vÃ©rifiÃ© par relecture |
| Volume/pan/mute/solo/nom/stÃ©rÃ©o des pistes, routing, channels | OK, annulable |
| Ã‰couter le projet ou une piste isolÃ©e (solo temporaire) : LUFS, true peak, spectre, rÃ©sonances, sibilances, phase | OK si FL sort sur la carte son par dÃ©faut |
| VU-mÃ¨tres de toutes les pistes pendant la lecture | OK |
| Analyse de fichiers audio + comparaison Ã  une rÃ©fÃ©rence | OK |
| Ã‰crire des notes | Semi-auto : Sillon gÃ©nÃ¨re le script Â« Sillon - Appliquer Â» ; tu le lances depuis le menu Scripts du piano roll (puis Ctrl+Alt+Y) â€” FL n'a pas d'API pour lancer un script de piano roll |
| **Charger un plugin dans un slot** | **Impossible via l'API FL.** Sillon te demande de le charger et **dÃ©tecte tout seul** quand c'est fait, puis le rÃ¨gle |
| Lire les notes existantes / les clips de playlist / rendre l'audio | Impossible via l'API : export manuel puis `analyze_audio_file` |
| EQ intÃ©grÃ© des pistes mixer, niveau des sends | Selon version de l'API (FL 2024+), erreurs propres sinon |

## Production (crÃ©er des morceaux)

Â« Fais-moi une prod trap sombre Ã  140 Â», Â« refais un truc dans le style de <lien> Â» :

- `analyze_reference` : tÃ©lÃ©charge l'audio du lien (yt-dlp + ffmpeg) ou lit un fichier, et en extrait le **style**.
  Il retrouve le tempo, avec son double et sa moitiÃ©, la tonalitÃ©, la progression d'accords, la grille de batterie,
  le swing, les sections par Ã©nergie, la place du sub et la balance spectrale. TestÃ© en aller-retour sur des prods de
  Sillon Ã  72, 90, 128, 140 et 160 BPM : tempo et tonalitÃ© justes, accords reconnus (le point de dÃ©part de la boucle
  peut Ãªtre dÃ©calÃ©), grille de batterie approximative. TestÃ© une fois sur un vrai beat YouTube : le tÃ©lÃ©chargement
  et l'analyse marchent, mais sur une vraie prod mixÃ©e la grille de batterie et les accords sont peu fiables.
  L'assistant les corrige alors avec sa connaissance du genre.
- `create_production` : l'assistant Ã©crit un plan (tempo, tonalitÃ©, progression, motifs de batterie avec rolls et
  ghost notes, 808 avec slides, mÃ©lodies, sections et arrangement, mix). Sillon en tire :
  - un **MIDI multipiste** Ã  glisser dans FL : une piste par instrument, plus le tempo et les marqueurs de sections.
    La structure du fichier est vÃ©rifiÃ©e par les tests ; l'import dans FL reste **Ã  vÃ©rifier**, notamment comment FL
    traite les marqueurs ;
  - des **stems wav** et une **prÃ©Ã©coute mixÃ©e**, rendue avec les samples d'origine de FL et les synthÃ©s de Sillon
    (808, sub, pad, cordes, keys, pluck, arp, cloche FM, lead), avec sidechain, reverb, limiteur et sonie visÃ©e ;
  - l'**analyse de la prÃ©Ã©coute** et son Ã©cart avec la rÃ©fÃ©rence, pour corriger et relancer.
- `set_steps` : Ã©crit les rythmes directement dans le step sequencer de FL (API officielle, annulable).
- `find_samples` : recherche parmi les 2 700 samples d'origine de FL. Beaucoup sont de l'OGG dans un conteneur
  WAV : Sillon les dÃ©code lui-mÃªme.
- RÃ¨gle : on s'inspire du style, on ne recopie jamais une mÃ©lodie, un texte ou un sample identifiable.

Les prods sont enregistrÃ©es dans `Documents\Sillon Prods\<nom>\`. Le chat affiche un lecteur et un bouton pour ouvrir
le dossier. La prÃ©Ã©coute sert de maquette : le son final vient des instruments de FL que tu charges sur les channels
importÃ©s.

## Outils avancÃ©s

- **Mix Doctor** (`mix_doctor`) : mesure toutes les pistes, Ã©coute le master, puis Ã©coute chaque piste isolÃ©e.
  Il calcule les conflits de frÃ©quences entre pistes, en donnant la prioritÃ© Ã  la voix, et rend un diagnostic
  classÃ© P1, P2, P3 : problÃ¨me, preuve, action.
- **EQ de correspondance** (`match_eq`) : donne les corrections d'EQ pour rapprocher ton son d'une rÃ©fÃ©rence.
- **Variantes** (`create_variations`) : jusqu'Ã  4 directions d'une mÃªme prod, chacune avec un lecteur dans le chat.
- **Analyse de voix** (`analyze_vocal`) : tonalitÃ© chantÃ©e, tessiture, justesse en cents, et rÃ©glage de Pitcher
  conseillÃ©.
- **Vocal chops, textures, couleur du master** dans les prods : les 47 voix des packs FL, du vinyle, de la bande,
  de la pluie, plus des rÃ©glages lofi, warmth et width.
- **Vigie** : pendant la lecture, Sillon prÃ©vient tout seul si le master sature et propose de corriger.
- **DictÃ©e vocale** : bouton micro dans la barre de saisie, s'il est disponible.
- **Instance de test isolÃ©e** : `SILLON_PORT=7390 SILLON_NO_MIDI=1 SILLON_DATA=... SILLON_OUT=...
  pythonw -m sillon --headless`. Elle ne touche ni au port MIDI ni aux donnÃ©es de l'instance principale.

## Sortie sur les plateformes

`prepare_release` prÃ©pare un package conforme aux exigences habituelles des distributeurs. Le package contient :
- un master WAV 44,1 kHz en 24 bits, avec un true peak infÃ©rieur ou Ã©gal Ã  -1 dBTP ;
- un MP3 en 320 kbit/s ;
- une pochette de 3000Ã—3000 en RGB, fournie ou gÃ©nÃ©rÃ©e ;
- les fichiers `metadata.json` et `CHECKLIST.txt` ;
- les liens vers les distributeurs.

Spotify, Apple Music et Deezer n'acceptent aucun envoi direct d'un particulier. Il faut passer par un distributeur
(DistroKid, TuneCore, Amuse, CD Baby, RouteNote), avec un compte et une dÃ©claration des droits. C'est toi qui fais
l'envoi final. Le package est rangÃ© dans `Documents\Sillon Prods\Release - <artiste> - <titre>\`.

## DonnÃ©es

`%APPDATA%\Sillon` : `sessions/` (conversations), `journal.json` (historique annulable), `memory.json`
(prÃ©fÃ©rences, contexte par projet, chaÃ®nes, recherches), `snapshots/`, `captures/` (derniÃ¨res Ã©coutes), `midi/`.

