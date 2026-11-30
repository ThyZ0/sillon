"""Etat central de Sillon + catalogue des outils exposes a l'IA (via MCP) avec controle des modes."""
import json
import os
import pathlib
import threading
import time
import traceback

import numpy as np

from . import audio, pianoroll
from .bridge import Bridge, FLError
from .fl import FL, SLOTS, where
from .journal import Journal
from .knowledge import Memory, plugin_inventory, project_key

DATA = pathlib.Path(os.environ.get("SILLON_DATA") or pathlib.Path(os.environ.get("APPDATA", ".")) / "Sillon")
FL_USER = pathlib.Path(os.environ.get("USERPROFILE", "")) / "Documents" / "Image-Line" / "FL Studio"
MODES = ("analyse", "execution", "autonome")


class Engine:
    def __init__(self, bridge: Bridge, data_dir=DATA):
        self.data = pathlib.Path(data_dir)
        for sub in ("sessions", "snapshots", "midi", "captures"):
            (self.data / sub).mkdir(parents=True, exist_ok=True)
        self.listeners = []
        self.bridge = bridge
        self.journal = Journal(self.data / "journal.json", on_change=lambda: self.emit("journal", self.journal.groups[-50:]))
        self.fl = FL(bridge, self.journal)
        self.memory = Memory(self.data / "memory.json")
        self.mode = "execution"
        self.plan = []
        self.activity = None
        self.pending = {}       # validations en attente
        self.asks = {}          # actions demandees a l'utilisateur
        self.approve_all = False
        self.project = None     # resume du dernier overview
        self.lock = threading.Lock()
        self._param_cache = {}
        self.tools = self._catalog()

    # ------------------------------------------------------------ evenements
    def emit(self, kind, data):
        for fn in list(self.listeners):
            try:
                fn(kind, data)
            except Exception:
                pass

    def state(self):
        info = self.bridge.info
        return {"mode": self.mode, "connected": bool(info) and time.time() - self.bridge.last_ok < 8, "fl": info,
                "project": self.project, "plan": self.plan, "activity": self.activity,
                "pending": [self._public(p) for p in self.pending.values()],
                "asks": [self._public(a) for a in self.asks.values()], "journal": self.journal.groups[-50:]}

    @staticmethod
    def _public(d):
        return {k: v for k, v in d.items() if k not in ("event",)}

    def set_mode(self, mode):
        if mode not in MODES:
            raise ValueError(mode)
        self.mode = mode
        self.emit("mode", mode)

    def project_name(self):
        return project_key((self.bridge.info or {}).get("title"))

    # ------------------------------------------------------------ appel d'outil
    def call(self, name, args):
        tool = self.tools.get(name)
        if not tool:
            return {"error": "outil inconnu : %s" % name}
        args = args or {}
        if tool["kind"] == "write":
            if self.mode == "analyse":
                return {"error": "MODE ANALYSE : aucune modification autorisee. Presente plutot ton plan a "
                                 "l'utilisateur et propose-lui de passer en mode Execution."}
            if self.mode == "execution" and not self.approve_all:
                ok, note = self._ask_approval(name, args)
                if not ok:
                    return {"refused": True, "message": "L'utilisateur a refuse cette action." + (" Commentaire : " + note if note else "")}
        self.activity = {"tool": name, "label": tool["label"], "args": args, "since": time.time()}
        self.emit("activity", self.activity)
        own_group = tool["kind"] == "write" and self.journal.current is None and name != "undo"
        if own_group:  # hors conversation : chaque action est son propre groupe annulable
            self.journal.begin("%s (%s)" % (tool["label"], args.get("why") or "manuel"))
        try:
            result = tool["fn"](**args)
            return result
        except FLError as e:
            return {"error": str(e)}
        except (TypeError, ValueError, KeyError) as e:
            return {"error": "%s: %s" % (type(e).__name__, e)}
        except Exception as e:
            traceback.print_exc()
            return {"error": "%s: %s" % (type(e).__name__, e)}
        finally:
            if own_group:
                self.journal.end()
            self.activity = None
            self.emit("activity", None)
            self.emit("state", self.state())

    def _ask_approval(self, name, args):
        pid = "%d" % (time.time() * 1000)
        item = {"id": pid, "tool": name, "label": self.tools[name]["label"], "args": args,
                "why": args.get("why", ""), "event": threading.Event(), "decision": None, "note": ""}
        self.pending[pid] = item
        self.emit("state", self.state())
        item["event"].wait(timeout=900)
        self.pending.pop(pid, None)
        self.emit("state", self.state())
        return item["decision"] == "yes", item.get("note", "")

    def decide(self, pid, decision, note="", all_for_turn=False):
        item = self.pending.get(pid)
        if not item:
            return False
        item["decision"], item["note"] = decision, note
        if all_for_turn and decision == "yes":
            self.approve_all = True
        item["event"].set()
        return True

    def begin_turn(self, label):
        self.approve_all = False
        self.journal.begin(label)

    def end_turn(self):
        self.approve_all = False
        self.journal.end()
        for item in list(self.pending.values()):
            item["decision"] = "no"
            item["event"].set()

    # ------------------------------------------------------------ outils
    def _catalog(self):
        T = {}

        def tool(name, kind, label, desc, props=None, required=()):
            def deco(fn):
                T[name] = {"fn": fn, "kind": kind, "label": label, "description": desc,
                           "schema": {"type": "object", "properties": props or {}, "required": list(required)}}
                return fn
            return deco

        I = {"type": "integer"}
        N = {"type": "number"}
        S = {"type": "string"}
        B = {"type": "boolean"}
        LOC = {"track": dict(I, description="piste mixer (0 = Master)"), "slot": dict(I, description="slot d'effet 0-9"),
               "channel": dict(I, description="channel rack (au lieu de track+slot) pour un instrument")}
        WHY = {"why": dict(S, description="raison musicale courte, affichee a l'utilisateur")}

        @tool("fl_status", "read", "Connexion FL", "Etat de la connexion a FL Studio, version, titre du projet, mode courant.")
        def fl_status():
            info = self.bridge.ping()
            return {"connected": bool(info), "fl": info, "project": self.project_name(), "mode": self.mode,
                    "help": None if info else "FL Studio n'est pas joignable. Verifier : FL ouvert, Options > MIDI : "
                    "entree 'Sillon' activee avec le script 'Sillon Bridge', sortie 'Sillon' sur le meme numero de port."}

        @tool("fl_api_check", "read", "Compatibilite API",
              "Verifie quelles fonctions de l'API FL marchent dans la version installee (lecture seule). "
              "`calls` optionnel : [[module, fonction, [args]]] limite aux fonctions get*/is*/*Count/*Number.",
              {"calls": {"type": "array"}})
        def fl_api_check(calls=None):
            import re as _re
            std = [("general", "getVersion", []), ("ui", "getVersion", [4]), ("mixer", "getCurrentTempo", [True]),
                   ("mixer", "getCurrentTempo", [False]), ("patterns", "patternCount", []), ("patterns", "patternMax", []),
                   ("mixer", "trackCount", []), ("mixer", "getTrackVolume", [1, 1]), ("mixer", "getTrackPeaks", [0, 2]),
                   ("mixer", "getRouteToLevel", [1, 0]), ("mixer", "getEqGain", [1, 0]), ("mixer", "getTrackPluginId", [1, 0]),
                   ("plugins", "getParamCount", [0, 0]), ("plugins", "getParamValueString", [0, 0, 0]),
                   ("plugins", "getPresetCount", [0, 0]), ("channels", "channelCount", []), ("channels", "getChannelPitch", [0]),
                   ("channels", "getGridBit", [0, 0]), ("transport", "getSongLength", [3]), ("transport", "getSongPos", [-1]),
                   ("arrangement", "getMarkerName", [0]), ("playlist", "trackCount", []), ("ui", "getFocusedFormCaption", []),
                   ("general", "getUndoHistoryCount", [])]
            todo = std
            if calls:
                todo = []
                for c in calls:
                    if not _re.match(r"^(get|is)|.*(Count|Number|Max)$", c[1]):
                        raise ValueError("lecture seule : %s refuse" % c[1])
                    todo.append((c[0], c[1], list(c[2]) if len(c) > 2 else []))
            res = self.bridge.batch(todo)
            return [{"call": "%s.%s(%s)" % (m, f, ", ".join(map(str, a))), "status": s, "value": v}
                    for (m, f, a), (s, v) in zip(todo, res)]

        @tool("project_overview", "read", "Analyse du projet",
              "Lit tout le projet : pistes mixer utilisees (volume dB, pan, plugins par slot, sends), channels (et leur "
              "piste mixer), patterns, tempo. A appeler avant toute decision.")
        def project_overview():
            ov = self.fl.overview()
            self.project = {"title": project_key(ov["title"]), "tempo": ov["tempo"],
                            "tracks": [{"index": t["index"], "name": t["name"], "slots": t["slots"]} for t in ov["mixer_tracks"]],
                            "channels": ov["channels_total"], "patterns": len(ov["patterns"])}
            self.emit("project", self.project)
            return ov

        @tool("plugin_params", "read", "Lecture des parametres",
              "Liste les parametres d'un plugin (index, nom, valeur 0..1, valeur affichee). `query` filtre par nom.",
              dict(LOC, query=S, limit=I))
        def plugin_params(track=None, slot=None, channel=None, query=None, limit=200):
            return self.fl.plugin_params(track, slot, channel, query, limit)

        @tool("list_plugins", "read", "Inventaire des plugins",
              "Plugins disponibles sur ce PC : effets/generateurs d'origine FL, VST/VST3/CLAP tiers.")
        def list_plugins():
            return plugin_inventory()

        @tool("listen", "control", "Ecoute",
              "Joue le projet et ECOUTE la sortie audio du PC : sonie LUFS, crete, true peak, dynamique, bandes de "
              "frequence, resonances, sibilances, bruit, stereo/phase. Avec `track`, la piste est mise en solo le "
              "temps de l'ecoute (etat restaure ensuite). `position` = position de depart 0..1 dans le morceau.",
              {"seconds": N, "track": I, "position": N}, )
        def listen(seconds=8, track=None, position=None):
            seconds = max(1.0, min(float(seconds), 60.0))
            b = self.bridge
            was_playing, old_pos = b.call("transport", "isPlaying"), b.call("transport", "getSongPos")
            was_solo = b.call("mixer", "isTrackSolo", track) if track is not None else None
            box = {}
            try:
                if track is not None and not was_solo:
                    b.call("mixer", "soloTrack", track, 1)
                if position is not None:
                    b.call("transport", "setSongPos", float(position))
                th = threading.Thread(target=lambda: box.update(zip(("x", "sr", "dev"), audio.capture(seconds))))
                th.start()
                if not was_playing:
                    b.call("transport", "start")
                meters = self.fl.meters([0] + ([track] if track else []), seconds * 0.9)
                th.join()
            finally:
                if not was_playing:
                    b.call("transport", "stop")
                    b.call("transport", "setSongPos", float(old_pos))
                if track is not None and not was_solo:
                    b.call("mixer", "soloTrack", track, 0)
            label = "piste %s" % track if track is not None else "master"
            res = audio.analyze(box["x"], box["sr"], "%s via %s" % (label, box["dev"]))
            res["fl_meters"] = meters
            self.last_listen = res
            np_path = self.data / "captures" / ("last_%s.wav" % (track if track is not None else "master"))
            try:
                import soundfile as sf
                sf.write(str(np_path), box["x"], box["sr"])
                res["capture_file"] = str(np_path)
            except Exception:
                pass
            self.emit("analysis", res)
            return res

        @tool("analyze_audio_file", "read", "Analyse d'un fichier audio",
              "Analyse un fichier audio (wav/flac/aiff/ogg/mp3) : voix exportee, stem, morceau de reference. "
              "`compare_to` = second fichier (ex: reference) pour obtenir les ecarts par bande.",
              {"path": S, "compare_to": S}, ["path"])
        def analyze_audio_file(path, compare_to=None):
            x, sr = audio.load(path)
            res = audio.analyze(x, sr, pathlib.Path(path).name)
            if compare_to:
                y, sr2 = audio.load(compare_to)
                ref = audio.analyze(y, sr2, pathlib.Path(compare_to).name)
                res = {"file": res, "reference": ref, "difference": audio.compare(res, ref)}
            self.emit("analysis", res)
            return res

        @tool("meters", "read", "Mesure des niveaux",
              "Echantillonne les VU-metres FL de plusieurs pistes mixer pendant la lecture (crete, moyenne, clipping). "
              "Lance la lecture si besoin.", {"tracks": {"type": "array", "items": I}, "seconds": N}, ["tracks"])
        def meters(tracks, seconds=5):
            b = self.bridge
            started = not b.call("transport", "isPlaying")
            if started:
                b.call("transport", "start")
            try:
                return self.fl.meters([int(t) for t in tracks], min(float(seconds), 30))
            finally:
                if started:
                    b.call("transport", "stop")

        @tool("set_param", "write", "Reglage de parametre",
              "Regle UN parametre de plugin. `param` = index ou partie du nom. `value` 0..1, OU `target` = valeur "
              "affichee visee (ex: -6 pour -6 dB, 1200 pour 1200 Hz, 30 pour 30 %). Verifie par relecture, annulable.",
              dict(LOC, param={"type": ["integer", "string"]}, value=N, target=N, **WHY), ["param"])
        def set_param(param, track=None, slot=None, channel=None, value=None, target=None, why=""):
            p = self._resolve_param(param, track, slot, channel)
            return self.fl.set_param(value=value, target=target, param=p, track=track, slot=slot, channel=channel, why=why)

        @tool("set_params", "write", "Chaine de reglages",
              "Applique une serie de reglages en une seule validation (construire/ajuster une chaine). "
              "items = [{track, slot | channel, param, value | target, why}].",
              {"items": {"type": "array", "items": {"type": "object"}}, **WHY}, ["items"])
        def set_params(items, why=""):
            out = []
            for it in items:
                it = dict(it)
                it.setdefault("why", why)
                p = self._resolve_param(it.pop("param"), it.get("track"), it.get("slot"), it.get("channel"))
                try:
                    out.append(self.fl.set_param(param=p, **{k: it.get(k) for k in ("value", "target", "track", "slot", "channel", "why")}))
                except FLError as e:
                    out.append({"error": str(e), "item": it})
            return out

        @tool("set_track", "write", "Reglage de piste mixer",
              "Piste mixer : volume_db, pan (-1..1), mute, solo, name, stereo_sep (-1..1). Annulable.",
              {"track": I, "volume_db": N, "pan": N, "mute": B, "solo": B, "name": S, "stereo_sep": N, **WHY}, ["track"])
        def set_track(track, **kw):
            return self.fl.set_track(track, **kw)

        @tool("set_channel", "write", "Reglage de channel",
              "Channel rack : volume (0..1, 0.78 par defaut), pan (-1..1), mixer_track (routage vers une piste mixer), "
              "mute, name. Annulable.", {"channel": I, "volume": N, "pan": N, "mixer_track": I, "mute": B, "name": S, **WHY},
              ["channel"])
        def set_channel(channel, **kw):
            return self.fl.set_channel(channel, **kw)

        @tool("route", "write", "Routing",
              "Active/desactive un envoi entre pistes mixer (ex: voix -> bus reverb). `level` 0..1 si supporte.",
              {"src": I, "dst": I, "enabled": B, "level": N, **WHY}, ["src", "dst"])
        def route(src, dst, enabled=True, level=None, why=""):
            return self.fl.route(src, dst, enabled, level, why)

        @tool("transport", "control", "Transport", "Lecture/arret et position (0..1 du morceau).",
              {"action": {"type": "string", "enum": ["play", "stop", "status"]}, "position": N}, ["action"])
        def transport(action, position=None):
            return self.fl.transport(action, position)

        @tool("write_notes", "write", "Ecriture de notes",
              "Ecrit des notes MIDI pour le piano roll. notes = [{pitch 0-127, start (temps/beats), length (temps), "
              "velocity 1-127}]. Genere le script 'Sillon - Appliquer' (a lancer depuis le menu Scripts du piano roll "
              "du channel choisi, puis Ctrl+Alt+Y les fois suivantes) et un fichier .mid a glisser.",
              {"notes": {"type": "array", "items": {"type": "object"}}, "label": S, "replace": B, **WHY},
              ["notes", "label"])
        def write_notes(notes, label, replace=False, why=""):
            tempo = (self.project or {}).get("tempo")
            res = pianoroll.write(notes, label, FL_USER / "Settings" / "Piano roll scripts", self.data / "midi",
                                  replace, tempo)
            res["next_step"] = ("Dis a l'utilisateur : ouvrir le piano roll du channel cible > menu Scripts > "
                                "'Sillon - Appliquer' (ou Ctrl+Alt+Y si deja lance une fois). Sinon glisser le .mid.")
            self.emit("notes", {"label": label, "notes": notes})
            return res

        @tool("request_user_action", "control", "Action demandee",
              "Demande a l'utilisateur une action que l'API de FL ne permet pas (ex: charger un plugin dans un slot, "
              "exporter un stem). Avec wait_track/wait_slot/wait_plugin, Sillon verifie tout seul que le plugin "
              "est bien charge. Bloque jusqu'a confirmation (max 10 min).",
              {"message": S, "wait_track": I, "wait_slot": I, "wait_plugin": S}, ["message"])
        def request_user_action(message, wait_track=None, wait_slot=None, wait_plugin=None):
            aid = "%d" % (time.time() * 1000)
            item = {"id": aid, "message": message, "event": threading.Event(), "decision": None,
                    "wait": None if wait_track is None else {"track": wait_track, "slot": wait_slot, "plugin": wait_plugin}}
            self.asks[aid] = item
            self.emit("state", self.state())
            end = time.time() + 600
            found = None
            try:
                while time.time() < end and not item["event"].wait(1.0):
                    if item["wait"]:
                        try:
                            name = self.bridge.call("plugins", "getPluginName", wait_track, wait_slot if wait_slot is not None else -1)
                        except FLError:
                            name = None
                        if name and (not wait_plugin or wait_plugin.lower() in name.lower()):
                            found = name
                            break
            finally:
                self.asks.pop(aid, None)
                self.emit("state", self.state())
            if found:
                return {"done": True, "verified": True, "plugin": found}
            if item["decision"] == "done":
                return {"done": True, "verified": False}
            return {"done": False, "message": "annule ou delai depasse"}

        @tool("analyze_reference", "read", "Analyse de reference",
              "Analyse le STYLE d'une prod : lien (YouTube, SoundCloud...) ou fichier audio. Renvoie tempo (+ double/"
              "moitie), tonalite, progression d'accords, grille de batterie sur 1 mesure, swing, structure (sections "
              "par energie), sub/808, sonie et equilibre spectral. Sert a composer DANS LE STYLE, pas a copier.",
              {"source": dict(S, description="URL, chemin de fichier audio, OU simple texte (artiste + titre, ou style) : "
                                                 "Sillon cherche alors lui-meme un morceau correspondant"),
               "separate": dict(B, description="separe aussi la reference (~1-2 min) : equilibre batterie/basse/musique + instru sans voix")},
              ["source"])
        def analyze_reference(source, separate=False):
            from . import reference
            title = None
            if os.path.exists(source):
                path = source
            else:  # lien, ou simple description ("PNL Au DD", "drill UK sombre") : recherche automatique
                path, title = reference.fetch(source, self.data / "references")
            res = reference.analyze_style(str(path), title or pathlib.Path(str(path)).name)
            res["audio_file"] = str(path)
            if separate:
                from . import separate as sep, produce
                if sep.available():
                    self.activity = {"tool": "analyze_reference", "label": "Separation de la reference (equilibre des elements)", "args": {}}
                    self.emit("activity", self.activity)
                    st = sep.separate(path, produce.OUT / "Pistes separees")
                    lv = {}
                    for k, g in (("drums", "drums"), ("bass", "bass"), ("other", "music")):
                        x_, _ = audio.load(st[k])
                        lv[g] = produce._active_db(x_)
                    res["element_balance_db"] = {g: round(v - lv["drums"], 1) for g, v in lv.items() if v is not None}
                    res["instrumental"] = st["instrumental"]
            self.last_reference = res
            self.emit("analysis", dict(res["sound"], source="Reference : %s" % (title or path),
                                       bands_db_rel=res["sound"]["bands_db_rel"]))
            return res

        @tool("transcribe_reference", "control", "Releve d'un morceau",
              "RELEVE un morceau (lien, fichier, ou texte 'artiste titre' : recherche auto) pour le REFAIRE : tempo, "
              "tonalite, notes de basse/808, ligne melodique principale estimee, accords par demi-mesure, batterie "
              "mesure par mesure, sur `bars` mesures a partir de `start_bar` (defaut : premier passage plein). "
              "Les temps des notes sont en beats depuis le debut du passage.",
              {"source": S, "start_bar": I, "bars": I, "separate": B}, ["source"])
        def transcribe_reference(source, start_bar=None, bars=8, separate=True):
            from . import reference, separate as sep, produce
            title = None
            if os.path.exists(source):
                path = source
            else:
                path, title = reference.fetch(source, self.data / "references")
            stems = None
            from . import transcriber, notes as nt
            if separate and sep.available():
                self.activity = {"tool": "transcribe_reference", "label": "Separation en 6 pistes (IA locale, ~1-2 min)", "args": {}}
                self.emit("activity", self.activity)
                stems = sep.separate(path, produce.OUT / "Pistes separees", model="htdemucs_6s")
            name = title or pathlib.Path(str(path)).name
            res = None
            if stems and nt.available():  # releve v2 : temps reels, notes par piste, nettoyage, accords symbolises
                self.activity = {"tool": "transcribe_reference", "label": "Releve des notes piste par piste", "args": {}}
                self.emit("activity", self.activity)
                try:
                    res = transcriber.transcribe(str(path), stems, start_bar, bars, name)
                    self.last_transcription = res
                    self.last_stems = stems
                except Exception as e:
                    res = None
                    fallback = str(e)[:200]
            if res is None:
                res = reference.transcribe(str(path), start_bar, bars, name, stems)
            if stems:
                res["stems"] = stems
            res["midi"] = export_transcription(res)
            return res

        def export_transcription(tr):
            """Releve -> fichier MIDI multipiste (basse, melodie, toutes les notes, batterie) a glisser dans FL."""
            import mido
            from . import produce
            folder = produce.OUT / "Releves MIDI"
            folder.mkdir(parents=True, exist_ok=True)
            f = mido.MidiFile(ticks_per_beat=96)
            meta = mido.MidiTrack()
            f.tracks.append(meta)
            meta.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(float(tr["bpm"]))))

            def track(name, notes, ch=0):
                t = mido.MidiTrack()
                f.tracks.append(t)
                t.append(mido.MetaMessage("track_name", name=name))
                ev = []
                for n in notes or []:
                    a, b = int(n["start"] * 96), int((n["start"] + n["length"]) * 96)
                    ev += [(a, 1, mido.Message("note_on", channel=ch, note=int(n["pitch"]), velocity=int(n.get("velocity", 100)))),
                           (b, 0, mido.Message("note_off", channel=ch, note=int(n["pitch"]), velocity=0))]
                now = 0
                for tick, _, m in sorted(ev, key=lambda e: (e[0], e[1])):
                    t.append(m.copy(time=tick - now))
                    now = tick
            track("Basse 808", tr.get("bass_notes"))
            track("Melodie", tr.get("melody_notes"))
            track("Toutes les notes", tr.get("all_notes_instruments"))
            for name, gm in (("kick", 36), ("snare", 38), ("hats", 42)):
                rows = (tr.get("drums_per_bar") or {}).get(name) or []
                track(name.capitalize(), [{"pitch": gm, "start": b * 4 + k * 0.25, "length": 0.25}
                                          for b, row in enumerate(rows) for k, c in enumerate(row) if c == "x"], 9)
            out = folder / ("Releve - %s.mid" % pianoroll.safe(tr.get("title") or "morceau"))
            f.save(str(out))
            return str(out)

        @tool("fidelity_score", "read", "Note de fidelite",
              "Note de 0 a 100 la ressemblance entre un rendu et une reference (harmonie, rythme, spectre, sonie). "
              "Compare toujours a l'instru SANS VOIX de la reference quand elle existe. Sert a savoir objectivement si "
              "une nouvelle version est meilleure.", {"render": S, "original": S, "bpm": N}, ["render", "original"])
        def fidelity_score(render, original, bpm=None):
            from . import fidelity
            return fidelity.score(render, original, bpm)

        @tool("render_transcription", "control", "Releve en WAV",
              "Rejoue le DERNIER releve (transcribe_reference) proprement : accords en voicings enchaines, basse et "
              "melodie relevees, batterie relevee, avec les instruments echantillonnes. Sort un WAV + MIDI. "
              "`chord_sound`/`lead_sound` optionnels (piano, epiano, pad, choir, bell, glock...).",
              {"chord_sound": S, "lead_sound": S, "name": S})
        def render_transcription(chord_sound=None, lead_sound=None, name=None):
            from . import transcriber, produce, timbre, reference as ref_
            tr = getattr(self, "last_transcription", None)
            if not tr:
                return {"error": "aucun releve v2 en memoire : lance transcribe_reference d'abord"}
            stems = getattr(self, "last_stems", None) or {}
            choice, kit = {}, None
            if stems:  # reconnaissance de timbre : les sons qui ressemblent le plus a l'original
                self.activity = {"tool": "render_transcription", "label": "Reconnaissance des instruments de l'original", "args": {}}
                self.emit("activity", self.activity)
                load = lambda k: audio.load(stems[k])[0] if k in stems else None
                t0, bpm = tr.get("t0_seconds", 0.0), tr["bpm"]
                if not lead_sound and tr.get("melody_source") in stems:
                    lead_sound, choice["melodie"] = timbre.best_sound(timbre.MELODIC, tr["melody_notes"], bpm, load(tr["melody_source"]), t0)
                if not chord_sound:  # la piste harmonique qui joue vraiment sur ce passage
                    def energy(k):
                        x_ = load(k)
                        if x_ is None:
                            return 0.0
                        seg_ = x_[int(t0 * 44100): int((t0 + 12) * 44100)]
                        return float(np.sqrt(np.mean(seg_ ** 2))) if len(seg_) else 0.0
                    src = max([k for k in ("piano", "guitar", "other") if k in stems], key=energy)
                    chord_sound, choice["accords"] = timbre.best_sound(timbre.CHORD_SOUNDS, tr["all_notes_instruments"], bpm, load(src), t0)
                bass_sound, choice["basse"] = timbre.best_sound(timbre.BASS_SOUNDS, tr["bass_notes"], bpm, load("bass"), t0)                     if "bass" in stems else ("808", [])
                kit, choice["batterie"] = timbre.match_kit(load("drums"), tr.get("hit_times", {}))
            plan = transcriber.plan_from(tr, name, kit or None, chord_sound or "piano", lead_sound or "bell")
            if stems and bass_sound:
                for t in plan["tracks"]:
                    if t["name"] == "808":
                        t["sound"] = bass_sound
            r = produce.produce(plan)
            out = {k: r[k] for k in ("wav", "midi", "folder", "duration_s", "samples_used")}
            out["timbre_matching"] = choice
            return out

        @tool("separate_stems", "control", "Separation de pistes",
              "Separe un morceau (fichier, lien ou 'artiste titre') en 4 pistes : voix, batterie, basse, instruments "
              "(IA Demucs en local). Les WAV sont ranges dans Documents/Sillon Prods/Pistes separees, prets a glisser "
              "dans FL (acapella, instru, etc.).", {"source": S}, ["source"])
        def separate_stems(source):
            from . import reference, separate as sep, produce
            path = source if os.path.exists(source) else reference.fetch(source, self.data / "references")[0]
            self.activity = {"tool": "separate_stems", "label": "Separation des pistes (IA locale, ~1-3 min)", "args": {}}
            self.emit("activity", self.activity)
            return sep.separate(path, produce.OUT / "Pistes separees")

        @tool("find_samples", "read", "Recherche de samples",
              "Cherche dans les samples d'origine FL (2700+ : kicks, snares, claps, hats, percs, cymbales, risers, "
              "SFX, vocals, loops). role = kick|snare|clap|hat|openhat|perc|rim|crash|tom|shaker|riser|fx ; "
              "query = mots-cles dans le chemin (ex: 'trap', '808', 'vinyl').", {"role": S, "query": S, "limit": I})
        def find_samples(role=None, query=None, limit=30):
            from . import produce
            return produce.find_samples(role, query, limit)

        @tool("genre_template", "read", "Modele de genre",
              "Plan de prod COMPLET et fidele a un genre (groove de batterie authentique, kit, sons, harmonie, "
              "arrangement, mix) : trap, drill, boom bap, lofi, rnb, afro, house, rage, cloud, jersey, pop. `genre` "
              "accepte aussi un nom d'artiste ou une description (\"drill FR sombre\", \"comme Ninho\"). Personnalise-le "
              "(melodie ecrite a la main surtout) puis create_production.",
              {"genre": S, "key": S, "bpm": N, "name": S, "length": {"type": "string", "enum": ["short", "full"]},
               "mood": dict(S, description="sombre | triste | gore | melancolique | agressif | joyeux (deduit du texte sinon)")},
              ["genre"])
        def genre_template(genre, key=None, bpm=None, name=None, length="short", mood=None):
            from . import genres, moods
            g = genre if genre in genres.GENRES else genres.match(genre)
            note = None
            if not g:  # genre inconnu ("underground FR"...) : le plus proche plutot qu'une erreur
                g, note = "trap", "genre '%s' non repertorie : base trap, a adapter" % genre
            res = genres.template(g, key, bpm, name, length)
            md = mood if mood in moods.MOODS else moods.match(mood or "") or moods.match(genre)
            if md:
                res["plan"] = moods.apply(res["plan"], md)
                res["mood"] = md
                res["mood_rules"] = moods.MOODS[md]["melody"]
            if note:
                res["note"] = note
            return res

        @tool("create_production", "control", "Production",
              "Compose et produit un morceau COMPLET a partir d'un plan JSON : MIDI multipiste (a importer dans FL), "
              "stems wav et preecoute mixee (samples FL + synthes Sillon), puis l'ANALYSE de la preecoute (et l'ecart "
              "avec la derniere reference analysee). Voir le format du plan dans tes instructions.",
              {"plan": {"type": "object"}}, ["plan"])
        def create_production(plan):
            from . import produce
            ref = getattr(self, "last_reference", None)
            if ref and plan.get("match_bands", True) is not False and not isinstance(plan.get("match_bands"), dict):
                plan["match_bands"] = ref["sound"]["bands_db_rel"]  # cale l'equilibre du master sur la reference
                if ref.get("element_balance_db") and plan.get("element_balance") is None:
                    plan["element_balance"] = ref["element_balance_db"]  # memes proportions batterie/basse/musique
                if ref.get("groove") and plan.get("groove") is None:
                    plan["groove"] = ref["groove"]  # le 'feel' rythmique de la reference
                st = (ref["sound"] or {}).get("stereo") or {}
                if st.get("side_to_mid_db") is not None and plan.get("match_side_db") is None:
                    plan["match_side_db"] = st["side_to_mid_db"]
            res = produce.produce(plan)
            res["match_eq_applied"] = plan.pop("_match_eq_applied", None)
            res["stereo_width_factor"] = plan.pop("_width_factor", None)
            x, sr = audio.load(res["preview"])
            ana = audio.analyze(x, sr, "Preecoute : %s" % plan.get("name"))
            res["preview_analysis"] = {k: ana.get(k) for k in ("lufs_integrated", "true_peak_dbtp", "crest_factor_db",
                                                                "bands_db_rel", "spectral_centroid_hz", "stereo")}
            ref = getattr(self, "last_reference", None)
            if ref:
                res["vs_reference"] = audio.compare(ana, ref["sound"])
            res["import_in_fl"] = ("Glisser le .mid dans FL (ou Fichier > Importer > Fichier MIDI) : une piste = un "
                                   "channel, arrangement et marqueurs de sections inclus. Les stems .wav se glissent "
                                   "directement dans la playlist.")
            self.emit("analysis", ana)
            self.emit("production", res)
            return res

        @tool("mix_doctor", "control", "Mix Doctor",
              "Diagnostic complet du mix : lit le projet, mesure toutes les pistes pendant la lecture, ecoute le "
              "master, puis ECOUTE CHAQUE PISTE ISOLEE (solo temporaire, restaure) pour calculer les conflits de "
              "frequences entre pistes (masquage). Renvoie une liste hierarchisee probleme / preuve / action. "
              "Duree ~ seconds x (2 + nb pistes / 2).", {"seconds": N, "position": N, "max_tracks": I})
        def mix_doctor(seconds=6, position=None, max_tracks=10):
            from . import doctor
            seconds = max(2.0, min(float(seconds), 20.0))
            ov = self.fl.overview()
            names = {t["index"]: t["name"] for t in ov["mixer_tracks"]}
            cands = [t["index"] for t in ov["mixer_tracks"] if t["index"] != 0 and not t["muted"]]
            b = self.bridge
            was_playing, old_pos = b.call("transport", "isPlaying"), b.call("transport", "getSongPos")
            profiles, solo_now = {}, None
            try:
                if position is not None:
                    b.call("transport", "setSongPos", float(position))
                if not was_playing:
                    b.call("transport", "start")
                box = {}
                th = threading.Thread(target=lambda: box.update(zip(("x", "sr", "dev"), audio.capture(seconds))))
                th.start()
                meters = self.fl.meters(cands + [0], seconds * 0.9)
                th.join()
                master = audio.analyze(box["x"], box["sr"], "master")
                active = [t for t in cands if meters[t]["peak_db"] > -50][:int(max_tracks)]
                for t in active:
                    if b.call("mixer", "isTrackSolo", t):
                        continue
                    self.activity = {"tool": "mix_doctor", "label": "Mix Doctor : ecoute de %s" % names[t], "args": {}}
                    self.emit("activity", self.activity)
                    b.call("mixer", "soloTrack", t, 1)
                    solo_now = t
                    x, sr, _ = audio.capture(max(1.5, seconds / 2))
                    b.call("mixer", "soloTrack", t, 0)
                    solo_now = None
                    if np.abs(x).max() > 1e-4:
                        profiles[t] = doctor.band_levels(x, sr)
            finally:
                if solo_now is not None:
                    b.call("mixer", "soloTrack", solo_now, 0)
                if not was_playing:
                    b.call("transport", "stop")
                    b.call("transport", "setSongPos", float(old_pos))
            issues = doctor.diagnose(master, meters, profiles, names)
            self.emit("analysis", master)
            return {"issues": issues, "master": {k: master.get(k) for k in ("lufs_integrated", "true_peak_dbtp",
                    "crest_factor_db", "loudness_range_lu", "bands_db_rel", "stereo")},
                    "tracks_listened": [names[t] for t in profiles], "track_bands_db": {names[t]: p for t, p in profiles.items()}}

        @tool("analyze_vocal", "control", "Analyse de voix",
              "Analyse une VOIX : tonalite chantee, tessiture, justesse (ecart en cents), conseil Pitcher (Key/Scale/"
              "Speed). source = fichier audio, ou track = piste mixer a ecouter isolee (solo temporaire).",
              {"source": S, "track": I, "seconds": N})
        def analyze_vocal(source=None, track=None, seconds=12):
            if source:
                x, sr = audio.load(source)
            elif track is not None:
                res = T["listen"]["fn"](seconds=seconds, track=track)
                x, sr = audio.load(res["capture_file"])
            else:
                raise ValueError("indique source (fichier) ou track (piste mixer)")
            return audio.analyze_vocal(x, sr)

        def vocal_measure(track, seconds, dry):
            """Ecoute la voix isolee ; dry=True coupe temporairement ses effets pour mesurer la prise brute."""
            b = self.bridge
            was_on = b.call("mixer", "isTrackSlotsEnabled", track)
            try:
                if dry and was_on:
                    b.call("mixer", "enableTrackSlots", track, False)
                res = T["listen"]["fn"](seconds=seconds, track=track)
            finally:
                if dry and was_on:
                    b.call("mixer", "enableTrackSlots", track, True)
            return res

        def reference_vocal_profile(source):
            """Profil de la voix d'un morceau de reference (separation, passage le plus chante)."""
            from . import vocal, reference, separate as sep, produce
            if not sep.available():
                raise ValueError("separation indisponible : impossible d'isoler la voix de reference")
            path = source if os.path.exists(source) else reference.fetch(source, self.data / "references")[0]
            st = sep.separate(path, produce.OUT / "Pistes separees")
            x, sr = audio.load(st["vocals"])
            fr = sr * 20  # 20 s les plus chantees
            best = max(range(0, max(1, len(x) - fr), sr * 5), key=lambda i: float(np.mean(x[i:i + fr] ** 2)))
            seg = x[best:best + fr]
            return vocal.reference_profile(audio.analyze(seg, sr), seg, sr)

        def vocal_plan(track, style, seconds, reference_src=None):
            from . import vocal
            chain = {s: n for s, n in ((s, self.bridge.values([("plugins", "getPluginName", [track, s])])[0])
                                       for s in range(SLOTS)) if n}
            dry = vocal_measure(track, seconds, True)
            if dry.get("silence"):
                raise ValueError("voix muette pendant l'ecoute : choisis une position ou la voix chante (`position`)")
            st = vocal.pick_style(style)
            try:  # resonances fixes, en excluant les notes chantees
                xd, srd = audio.load(dry["capture_file"])
                v = audio.analyze_vocal(xd, srd)
                hist = v.get("pitch_classes_histogram") or {}
                from .reference import NOTES
                top = sorted(hist, key=hist.get, reverse=True)[:6]
                dry["stable_resonances"] = audio.stable_resonances(xd, srd, sung_pcs={NOTES.index(n) for n in top})
            except Exception:
                dry["stable_resonances"] = []
            if reference_src:
                prof = reference_vocal_profile(reference_src)
                p = vocal.plan_to_reference(dry, prof, chain)
            else:
                p = vocal.plan(dry, st, chain)
            # parametres reperes par leur sens (FR/EN) sur les vrais plugins
            maps = {}
            for step in p["steps"]:
                if "key" in step:
                    if step["slot"] not in maps:
                        maps[step["slot"]] = self.fl.plugin_params(track, step["slot"], limit=500)["params"]
                    step["param"] = vocal.find_param(maps[step["slot"]], step["key"], step.get("unit"))
            p["unresolved"] = [s["what"] for s in p["steps"] if s.get("param") is None]
            p["steps"] = [s for s in p["steps"] if s.get("param") is not None]
            p["chain"] = chain
            p["dry_measure"] = {k: dry.get(k) for k in ("lufs_integrated", "crest_factor_db", "bands_db_rel",
                                                         "resonances_hz", "sibilance", "noise_floor_dbfs")}
            return p, dry

        @tool("plan_vocal_mix", "control", "Plan de mix vocal",
              "SIMULATION : ecoute la voix SECHE (effets coupes le temps de l'ecoute, puis remis), mesure ses defauts "
              "(grave, boue, resonances, sibilances, dynamique, presence, air) et calcule un plan de reglages precis "
              "sur SA chaine existante selon le style (rap moderne, aerien, intime, sombre, agressif, lofi). "
              "Ne modifie rien. Montre le plan a l'utilisateur.",
              {"track": I, "style": S, "seconds": N, "position": N,
               "reference": dict(S, description="morceau/artiste dont il faut imiter le traitement de voix (Sillon isole sa voix et mesure son profil)")},
              ["track"])
        def plan_vocal_mix(track, style="", seconds=10, position=None, reference=None):
            if position is not None:
                self.bridge.call("transport", "setSongPos", float(position))
            p, _ = vocal_plan(track, style, seconds, reference)
            return p

        @tool("mix_vocal", "write", "Mix vocal",
              "Mix vocal guide par la mesure : snapshot de la chaine, ecoute de la voix seche, plan calcule (EQ, "
              "compression, reverb) applique sur les plugins existants avec verification, puis RE-ECOUTE et preuve "
              "avant/apres (ecart a la cible tonale, sibilances, dynamique). Annulable en un clic.",
              {"track": I, "style": S, "seconds": N, "position": N, "reference": S, **WHY}, ["track"])
        def mix_vocal(track, style="", seconds=10, position=None, why="", reference=None):
            from . import vocal
            T["snapshot_track"]["fn"](track=track, name="avant mix vocal piste %d %s" % (track, time.strftime("%H%M%S")))
            if position is not None:
                self.bridge.call("transport", "setSongPos", float(position))
            p, dry = vocal_plan(track, style, seconds, reference)
            applied = []
            for s in p["steps"]:
                try:
                    r = self.fl.set_param(value=s.get("value"), target=s.get("target") if "value" not in s else None,
                                          param=s["param"], track=track, slot=s["slot"], why="%s : %s" % (s["what"], s["why"]))
                    applied.append({"what": s["what"], "before": r["before"], "after": r["after"], "why": s["why"]})
                except FLError as e:
                    applied.append({"what": s["what"], "error": str(e)})
            if position is not None:
                self.bridge.call("transport", "setSongPos", float(position))
            after = vocal_measure(track, seconds, False)
            # place dans la prod : sonie voix seule vs prod sans la voix -> fader vers l'ecart vise par le style
            placement = None
            try:
                b = self.bridge
                if position is not None:
                    b.call("transport", "setSongPos", float(position))
                was_muted = b.call("mixer", "isTrackMuted", track)
                b.call("mixer", "muteTrack", track, 1)
                try:
                    beat = T["listen"]["fn"](seconds=seconds)
                finally:
                    b.call("mixer", "muteTrack", track, int(bool(was_muted)))
                v_l, b_l = after.get("lufs_integrated"), beat.get("lufs_integrated")
                if v_l is not None and b_l is not None:
                    want = vocal.STYLES[p["style"]]["vs_beat_db"]
                    delta = max(-6.0, min(6.0, (b_l + want) - v_l))
                    cur = b.call("mixer", "getTrackVolume", track, 1)
                    placement = {"voice_lufs": v_l, "beat_lufs": b_l, "target_gap_db": want, "fader_change_db": round(delta, 1)}
                    if abs(delta) >= 0.8 and cur > -60:
                        r = self.fl.set_track(track, volume_db=cur + delta,
                                              why="voix %.1f LUFS vs prod %.1f LUFS : ecart vise %+.1f dB (%s)" % (v_l, b_l, want, p["style"]))
                        placement["applied"] = r["changes"]
            except FLError as e:
                placement = {"error": str(e)}
            res = {"style": p["style"], "applied": applied, "missing_plugins": p["missing_plugins"],
                   "unresolved": p["unresolved"],
                   "verdict": vocal.verdict(dry, after, p["style"] if p["style"] in vocal.STYLES else "intime"),
                   "placement_in_beat": placement,
                   "note": "Snapshot pris avant : `undo` annule tout le mix vocal."}
            return res

        @tool("mix_vocal_file", "control", "Mix voix (fichier)",
              "Mixe une VOIX a partir d'un fichier audio, sans FL : passe-haut, EQ, de-esser dynamique, compresseur, "
              "saturation douce, reverb avec une vraie reponse impulsionnelle FL, delay cale sur le tempo. Sort la voix "
              "mixee, et le mix complet si `beat` (instru) est donne, plus les reglages a reproduire dans FL. "
              "`reference` = artiste/morceau dont imiter le traitement de voix.",
              {"vocal": S, "beat": S, "style": S, "reference": S, "bpm": N,
               "autotune": {"type": "object", "description": "{key: tonalite (sinon celle de l'instru), speed_ms: 10-20 = hard tune, 60 = franc, 120 = naturel}"},
               "width": dict(N, description="doubles automatiques 0..1 (largeur de la voix)"),
               "variants": {"type": "array", "items": {"type": "string"},
                            "description": "plusieurs styles a comparer (ex: ['rap moderne', 'aerien', 'intime']) : un mix par style"}},
              ["vocal"])
        def mix_vocal_file(vocal, beat=None, style="", reference=None, bpm=None, autotune=None, width=None, variants=None):
            from . import vocal_render, vocal as vc, produce
            prof = reference_vocal_profile(reference) if reference else None
            if variants:
                out = []
                for v in variants[:4]:
                    st = vc.pick_style(v)
                    r = vocal_render.mix_file(vocal, produce.OUT / "Mix voix" / ("variante " + st), st, beat, prof, bpm,
                                              autotune=autotune, width=width)
                    r["label"] = v
                    out.append(r)
                return {"variants": out}
            st = vc.pick_style(style)
            return vocal_render.mix_file(vocal, produce.OUT / "Mix voix", st, beat, prof, bpm, autotune=autotune, width=width)

        @tool("balance_vocals", "write", "Equilibre des voix",
              "Equilibre TOUTES les voix : chaque piste est ecoutee en solo, puis placee selon son role (lead = reference, "
              "doubles -7 dB ecartes a +-35 %, backs -10 dB a +-60 %, adlibs -9 dB alternes a +-45 %). "
              "roles = {piste mixer: lead|double|back|adlib}.", {"roles": {"type": "object"}, "seconds": N, **WHY}, ["roles"])
        def balance_vocals(roles, seconds=6, why=""):
            from . import vocal
            roles = {int(k): v for k, v in roles.items()}
            levels = {}
            for t in roles:
                r = T["listen"]["fn"](seconds=seconds, track=t)
                levels[t] = None if r.get("silence") else r.get("lufs_integrated")
            changes = []
            for t, delta, pan in vocal.group_plan(levels, roles):
                cur = self.bridge.call("mixer", "getTrackVolume", t, 1)
                r = self.fl.set_track(t, volume_db=cur + delta if abs(delta) >= 0.5 else None, pan=pan,
                                      why="%s : %+.1f dB, pan %+.0f %%" % (roles[t], delta, pan * 100))
                changes.append({"track": t, "role": roles[t], "measured_lufs": levels[t], "changes": r["changes"]})
            return {"levels": levels, "changes": changes}

        @tool("match_eq", "read", "EQ de correspondance",
              "Calcule les corrections d'EQ (frequence, gain, type) pour rapprocher l'equilibre spectral d'une "
              "source de celui d'une reference. source/reference = chemin audio, ou 'last_listen' (derniere ecoute) "
              "/ 'last_reference' (derniere reference analysee). A appliquer ensuite sur Fruity Parametric EQ 2.",
              {"source": S, "reference": S, "strength": N}, ["source", "reference"])
        def match_eq(source, reference, strength=0.7):
            from . import doctor

            def bands(spec):
                if spec == "last_listen":
                    if not getattr(self, "last_listen", None):
                        raise ValueError("aucune ecoute recente : utilise listen d'abord")
                    return self.last_listen["bands_db_rel"]
                if spec == "last_reference":
                    if not getattr(self, "last_reference", None):
                        raise ValueError("aucune reference analysee : utilise analyze_reference d'abord")
                    return self.last_reference["sound"]["bands_db_rel"]
                x, sr = audio.load(spec)
                return audio.analyze(x, sr)["bands_db_rel"]
            eq = doctor.match_eq(bands(source), bands(reference), float(strength))
            return {"eq": eq, "note": "Corrections larges et prudentes (70 %). Applique-les, reecoute, ajuste."}

        @tool("create_variations", "control", "Variantes",
              "Produit jusqu'a 4 VARIANTES d'un plan de prod (ex: A intime, B large, C sombre) pour comparer. "
              "variants = [{label, changes}] ou changes remplace des cles du plan (bpm, key, progression, tracks, "
              "drums, sections, mix, seed...). Chaque variante a sa preecoute + analyse.",
              {"plan": {"type": "object"}, "variants": {"type": "array", "items": {"type": "object"}}}, ["plan", "variants"])
        def create_variations(plan, variants):
            import copy
            from . import produce
            out = []
            for v in variants[:4]:
                p = copy.deepcopy(plan)
                p.update(copy.deepcopy(v.get("changes", {})))
                p["name"] = "%s - %s" % (plan.get("name", "Prod"), v.get("label", "variante"))
                res = produce.produce(p)
                x, sr = audio.load(res["preview"])
                a = audio.analyze(x, sr, p["name"])
                out.append({"label": v.get("label"), "name": p["name"], "preview": res["preview"], "folder": res["folder"],
                            "duration_s": res["duration_s"], "sections": res["sections"],
                            "analysis": {k: a.get(k) for k in ("lufs_integrated", "spectral_centroid_hz", "crest_factor_db",
                                                               "bands_db_rel", "stereo")}})
            return {"variants": out}

        @tool("prepare_release", "control", "Preparation de sortie",
              "Prepare la sortie d'un morceau sur les plateformes (Spotify, Apple Music, Deezer, YouTube Music...) : "
              "master WAV 44.1 kHz/24 bits avec true peak <= -1 dBTP, MP3 320, pochette 3000x3000 (fournie ou generee), "
              "metadata.json, CHECKLIST et liens des distributeurs. L'envoi final se fait par l'artiste chez un "
              "distributeur (compte et declarations de droits obligatoires). `source` = preview.wav d'une prod, ou un "
              "export de FL. `target_lufs` optionnel (sinon la sonie est conservee).",
              {"source": S, "title": S, "artist": S, "genre": S, "cover": S, "explicit": B, "target_lufs": N,
               "release_date": S}, ["source", "title", "artist"])
        def prepare_release(source, title, artist, **kw):
            from . import release, produce
            try:
                ff = produce.ffmpeg()
            except RuntimeError:
                ff = None
            return release.prepare(source, title, artist, produce.OUT, ffmpeg=ff, **kw)

        FL_TEMPLATES = pathlib.Path(r"C:\Program Files\Image-Line\FL Studio 21\Data\Templates")

        @tool("list_fl_templates", "read", "Modeles FL",
              "Liste les modeles de projet FL (avec instruments deja charges) : Trap, HipHop-Trap, Chillout, EDM-House...")
        def list_fl_templates():
            return sorted(str(p.relative_to(FL_TEMPLATES)).replace(".flp", "") for p in FL_TEMPLATES.rglob("*.flp"))

        @tool("open_fl_template", "write", "Ouvrir un modele FL",
              "Ouvre un modele de projet FL avec ses instruments (FL demande lui-meme s'il faut sauvegarder le projet "
              "en cours). Sert au mode 'prod dans FL' : ensuite set_steps / write_notes sur ses channels, puis "
              "record_fl pour capturer le rendu avec les vrais instruments de FL.", {"template": S, **WHY}, ["template"])
        def open_fl_template(template, why=""):
            import subprocess
            cands = [p for p in FL_TEMPLATES.rglob("*.flp") if template.lower() in str(p.relative_to(FL_TEMPLATES)).lower()]
            if not cands:
                return {"error": "modele introuvable", "available": list_fl_templates()}
            exe = next(FL_TEMPLATES.parent.parent.glob("FL64.exe"), None)
            if not exe:
                return {"error": "FL64.exe introuvable"}
            before = (self.bridge.info or {}).get("title")
            subprocess.Popen([str(exe), str(cands[0])])
            return {"opening": str(cands[0].name), "previous_title": before,
                    "next": "Si FL demande de sauvegarder le projet en cours, l'utilisateur choisit. Attends quelques "
                            "secondes puis project_overview pour lire les channels du modele."}

        @tool("record_fl", "control", "Enregistrement depuis FL",
              "Enregistre ce que FL JOUE (capture de la sortie audio) : le rendu avec les vrais instruments du "
              "projet. Lit depuis `position` (0 = debut) pendant `seconds`, sauvegarde un WAV 24 bits dans "
              "Documents/Sillon Prods/Enregistrements FL, et l'analyse.", {"seconds": N, "position": N, "name": S})
        def record_fl(seconds=30, position=0, name=None):
            from . import produce
            import soundfile as sf
            seconds = max(2.0, min(float(seconds), 300.0))
            b = self.bridge
            was_playing = b.call("transport", "isPlaying")
            if was_playing:
                b.call("transport", "stop")
            b.call("transport", "setSongPos", float(position or 0))
            box = {}
            th = threading.Thread(target=lambda: box.update(zip(("x", "sr", "dev"), audio.capture(seconds))))
            th.start()
            b.call("transport", "start")
            th.join()
            b.call("transport", "stop")
            folder = produce.OUT / "Enregistrements FL"
            folder.mkdir(parents=True, exist_ok=True)
            fname = pianoroll.safe(name or "FL %s" % time.strftime("%Y-%m-%d %H%M%S")) + ".wav"
            sf.write(str(folder / fname), box["x"], box["sr"], subtype="PCM_24")
            ana = audio.analyze(box["x"], box["sr"], fname)
            self.emit("analysis", ana)
            return {"wav": str(folder / fname), "device": box["dev"], "analysis": {k: ana.get(k) for k in (
                "silence", "warning", "lufs_integrated", "true_peak_dbtp", "bands_db_rel")}}

        @tool("render_midi", "control", "MIDI en WAV",
              "Transforme n'importe quel fichier MIDI en WAV (instruments echantillonnes FL : piano, glockenspiel, 808... "
              "+ kit de batterie). `sounds` optionnel : {nom de piste: son}. Le WAV est range dans Sillon Prods.",
              {"path": S, "name": S, "sounds": {"type": "object"}, "bpm": N}, ["path"])
        def render_midi(path, name=None, sounds=None, bpm=None):
            from . import produce
            r = produce.render_midi(path, name, sounds, bpm)
            return {k: r[k] for k in ("wav", "folder", "duration_s", "tracks", "samples_used")}

        @tool("set_steps", "write", "Step sequencer",
              "Ecrit des rythmes directement dans le step sequencer de FL (pattern courant ou `pattern`). "
              "steps = {channel (index ou partie du nom, ex 'kick'): 'x...x...x...x...'}. Verifie et annulable.",
              {"steps": {"type": "object"}, "pattern": I, **WHY}, ["steps"])
        def set_steps(steps, pattern=None, why=""):
            return self.fl.set_steps(steps, pattern, why)

        @tool("set_plan", "control", "Plan",
              "Affiche/met a jour le plan d'action dans l'interface. steps = [{text, status: todo|doing|done|skipped}].",
              {"steps": {"type": "array", "items": {"type": "object"}}, "goal": S}, ["steps"])
        def set_plan(steps, goal=""):
            self.plan = {"goal": goal, "steps": steps}
            self.emit("plan", self.plan)
            return {"ok": True}

        @tool("snapshot_track", "read", "Snapshot",
              "Sauvegarde tous les parametres des plugins d'une piste mixer (avant une grosse modification).",
              {"track": I, "name": S}, ["track"])
        def snapshot_track(track, name=None):
            snap = {"track": track, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "slots": {}}
            for s in range(SLOTS):
                if self.bridge.call("mixer", "isTrackPluginValid", track, s):
                    pp = self.fl.plugin_params(track, s, limit=5000)
                    snap["slots"][s] = {"plugin": pp["plugin"], "values": {p["index"]: p["value"] for p in pp["params"]}}
            name = name or "piste%d_%s" % (track, time.strftime("%H%M%S"))
            (self.data / "snapshots" / (pianoroll.safe(name) + ".json")).write_text(json.dumps(snap), "utf-8")
            return {"snapshot": name, "slots": {s: v["plugin"] for s, v in snap["slots"].items()}}

        @tool("restore_snapshot", "write", "Restauration de snapshot",
              "Restaure un snapshot de piste (seulement les slots dont le plugin n'a pas change).",
              {"name": S, **WHY}, ["name"])
        def restore_snapshot(name, why=""):
            snap = json.loads((self.data / "snapshots" / (pianoroll.safe(name) + ".json")).read_text("utf-8"))
            t, done = snap["track"], []
            for s, v in snap["slots"].items():
                s = int(s)
                cur = self.bridge.values([("plugins", "getPluginName", [t, s])])[0]
                if cur != v["plugin"]:
                    done.append({"slot": s, "skipped": "plugin different (%s)" % cur})
                    continue
                values = {int(k): val for k, val in v["values"].items()}
                params = list(values)
                olds = self.bridge.values([("plugins", "getParamValue", [p, t, s]) for p in params])
                self.bridge.batch([("plugins", "setParamValue", [values[p], p, t, s]) for p in params])
                self.journal.record("Snapshot '%s' restaure sur %s (slot %d)" % (name, v["plugin"], s),
                                    undo=[("plugins", "setParamValue", [o, p, t, s]) for o, p in zip(olds, params) if o is not None],
                                    why=why, target={"track": t, "slot": s})
                done.append({"slot": s, "restored": len(params)})
            return done

        @tool("undo", "control", "Annulation",
              "Annule le dernier groupe de modifications (ou celui d'id `group_id`) en restaurant les valeurs d'avant.",
              {"group_id": I})
        def undo(group_id=None):
            return self.undo(group_id)

        @tool("history", "read", "Historique", "Historique des modifications de Sillon (groupes annulables).")
        def history():
            return [{"id": g["id"], "label": g["label"], "time": g["time"],
                     "entries": [e["desc"] + (" [annule]" if e.get("undone") else "") for e in g["entries"]]}
                    for g in self.journal.groups[-20:]]

        @tool("memory_get", "read", "Memoire",
              "Lit la memoire musicale : preferences globales, contexte du projet ouvert, chaines et recherches sauvegardees.")
        def memory_get():
            return self.memory.get(self.project_name())

        @tool("memory_set", "control", "Memorisation",
              "Enregistre une connaissance. scope: global (preference valable partout, SEULEMENT si l'utilisateur le "
              "dit), project (ce morceau), chains (chaine d'effets reutilisable), research (synthese de recherche). "
              "value vide = supprimer.", {"scope": S, "key": S, "value": {}}, ["scope", "key"])
        def memory_set(scope, key, value=None):
            return self.memory.set(scope, key, value, self.project_name())

        return T

    def _resolve_param(self, param, track, slot, channel):
        if isinstance(param, int) or (isinstance(param, str) and param.isdigit()):
            return int(param)
        idx, sl = where(track, slot, channel)
        plug = self.bridge.call("plugins", "getPluginName", idx, sl)
        key = (idx, sl, plug)
        if key not in self._param_cache:
            count = self.bridge.call("plugins", "getParamCount", idx, sl)
            self._param_cache[key] = self.bridge.values([("plugins", "getParamName", [p, idx, sl]) for p in range(count)], "")
        names = self._param_cache[key]
        exact = [i for i, n in enumerate(names) if n.lower() == param.lower()]
        part = [i for i, n in enumerate(names) if param.lower() in n.lower()]
        if exact or len(part) == 1:
            return (exact or part)[0]
        raise FLError("parametre '%s' ambigu ou introuvable sur %s : %s" % (param, plug, [names[i] for i in part][:12] or "aucun"))

    def undo(self, group_id=None):
        g = self.journal.find(group_id) if group_id else self.journal.last_active()
        if not g:
            return {"error": "rien a annuler"}
        errors = self.fl.undo_group(g)
        self.journal.save()
        return {"undone": g["label"], "entries": len(g["entries"]), "errors": errors}
