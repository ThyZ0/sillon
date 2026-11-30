"""Lecture du projet FL et modifications journalisees (annulables, verifiees par relecture)."""
import re
import time

from .bridge import FLError

SLOTS = 10


def where(track=None, slot=None, channel=None):
    """Adresse d'un plugin : (index, slotIndex) au sens de l'API plugins."""
    if channel is not None:
        return channel, -1
    if track is None or slot is None:
        raise ValueError("indique track+slot (mixer) ou channel (channel rack)")
    return track, slot


def first_number(text):
    if isinstance(text, (int, float)):
        return float(text)
    low = (text or "").lower()
    if "-inf" in low or "-oo" in low:
        return float("-inf")
    m = re.search(r"-?\d+(?:[.,]\d+)?", low)
    if not m:
        return None
    v = float(m.group(0).replace(",", "."))
    if re.search(r"\d\s*k(hz)?\b", low):
        v *= 1000
    return v


def cap(names, n=6):
    """Les projets vocaux ont des centaines de prises par piste : on garde un apercu lisible."""
    return names if len(names) <= n else names[:n] + ["... (+%d autres)" % (len(names) - n)]


class FL:
    def __init__(self, bridge, journal):
        self.b = bridge
        self.j = journal

    # ------------------------------------------------------------ lecture
    def overview(self):
        """Vue structuree du projet : pistes mixer utilisees, chaines, routing, channels, patterns."""
        b = self.b
        info = b.call("sillon", "ping")
        n_tracks, n_ch, n_pat, tempo, playing, title = b.values([
            ("mixer", "trackCount", []), ("channels", "channelCount", []), ("patterns", "patternCount", []),
            ("mixer", "getCurrentTempo", [False]), ("transport", "isPlaying", []), ("ui", "getProgTitle", []),
        ])
        n_tracks = (n_tracks or 127) - 1  # la derniere piste est "Current"
        if tempo and tempo > 1000:  # API 30 (FL 21.2) : getCurrentTempo renvoie des milliemes de BPM
            tempo = tempo / 1000
        names = b.values([("mixer", "getTrackName", [i]) for i in range(n_tracks)], "")
        slot_ok = b.values([("mixer", "isTrackPluginValid", [i, s]) for i in range(n_tracks) for s in range(SLOTS)], False)
        ch_calls = []
        for c in range(n_ch or 0):
            ch_calls += [("channels", f, [c]) for f in ("getChannelName", "getChannelType", "getTargetFxTrack",
                                                         "getChannelVolume", "getChannelPan", "isChannelMuted")]
        ch_vals = b.values(ch_calls)
        channels = []
        for c in range(n_ch or 0):
            name, typ, fx, vol, pan, mute = ch_vals[c * 6:(c + 1) * 6]
            channels.append({"index": c, "name": name, "type": typ, "mixer_track": fx,
                             "volume": round(vol or 0, 3), "pan": round(pan or 0, 3), "muted": bool(mute)})
        targets = {c["mixer_track"] for c in channels}
        used = [i for i in range(n_tracks)
                if i == 0 or any(slot_ok[i * SLOTS:(i + 1) * SLOTS]) or i in targets
                or (names[i] and not re.fullmatch(r"Insert \d+", names[i]))]
        tracks = []
        detail = b.values([(m, f, [i] + extra) for i in used for m, f, extra in (
            ("mixer", "getTrackVolume", [1]), ("mixer", "getTrackPan", []), ("mixer", "isTrackMuted", []),
            ("mixer", "isTrackSolo", []), ("mixer", "getTrackStereoSep", []), ("mixer", "isTrackSlotsEnabled", []))])
        plug_calls = [("plugins", "getPluginName", [i, s]) for i in used for s in range(SLOTS) if slot_ok[i * SLOTS + s]]
        plug_names = iter(b.values(plug_calls, "?"))
        routes = b.values([("mixer", "getRouteSendActive", [i, d]) for i in used for d in used if d != i], False)
        r = iter(routes)
        for k, i in enumerate(used):
            vol, pan, mute, solo, sep, fx_on = detail[k * 6:(k + 1) * 6]
            tracks.append({
                "index": i, "name": names[i] or ("Master" if i == 0 else "Insert %d" % i),
                "volume_db": None if vol is None else round(vol, 2), "pan": round(pan or 0, 3),
                "muted": bool(mute), "solo": bool(solo), "stereo_sep": sep, "fx_enabled": fx_on,
                "slots": {s: next(plug_names) for s in range(SLOTS) if slot_ok[i * SLOTS + s]},
                "sends_to": [d for d in used if d != i and next(r)],
                "fed_by_channels": cap([c["name"] for c in channels if c["mixer_track"] == i]),
            })
        pats = b.values([("patterns", f, [p]) for p in range(1, (n_pat or 0) + 1)
                         for f in ("getPatternName", "getPatternLength")])
        patterns = [{"index": p + 1, "name": pats[p * 2], "length_steps": pats[p * 2 + 1]} for p in range(n_pat or 0)]
        # projets vocaux : des centaines de channels de prises -> on detaille les 40 premiers, le reste en resume
        summary = {}
        for c in channels:
            summary.setdefault(c["mixer_track"], {"count": 0, "types": set()})
            summary[c["mixer_track"]]["count"] += 1
            summary[c["mixer_track"]]["types"].add(c["type"])
        return {"fl": info, "title": title, "tempo": tempo, "playing": playing,
                "mixer_tracks": tracks, "channels_total": len(channels), "channels": channels[:40],
                "channels_per_mixer_track": {t: {"count": v["count"], "types": sorted(v["types"])} for t, v in summary.items()},
                "patterns": patterns,
                "note": None if len(channels) <= 40 else "%d channels : seuls les 40 premiers sont detailles "
                        "(channels_per_mixer_track resume le reste ; type 4 = audio/prise)." % len(channels)}

    def plugin_params(self, track=None, slot=None, channel=None, query=None, limit=200):
        idx, sl = where(track, slot, channel)
        b = self.b
        name, count = b.values([("plugins", "getPluginName", [idx, sl]), ("plugins", "getParamCount", [idx, sl])])
        if not name:
            raise FLError("aucun plugin a cet emplacement")
        count = count or 0
        pnames = b.values([("plugins", "getParamName", [p, idx, sl]) for p in range(count)], "")
        keep = [p for p in range(count) if pnames[p] and not pnames[p].startswith("MIDI CC")
                and (not query or query.lower() in pnames[p].lower())][:limit]
        vals = b.values([c for p in keep for c in (("plugins", "getParamValue", [p, idx, sl]),
                                                  ("plugins", "getParamValueString", [p, idx, sl]))])
        params = [{"index": p, "name": pnames[p], "value": round(vals[k * 2] or 0, 4), "display": vals[k * 2 + 1]}
                  for k, p in enumerate(keep)]
        return {"plugin": name, "param_count": count, "params": params}

    def meters(self, tracks, seconds=4.0, rate=15):
        """Echantillonne les crêtes des pistes mixer pendant la lecture (pas d'audio brut, juste les VU)."""
        peaks = {t: [] for t in tracks}
        end = time.time() + seconds
        while time.time() < end:
            vals = self.b.values([("mixer", "getTrackPeaks", [t, 2]) for t in tracks], 0.0)
            for t, v in zip(tracks, vals):
                peaks[t].append(v or 0.0)
            time.sleep(1 / rate)
        import math
        out = {}
        for t, xs in peaks.items():
            db = lambda x: round(20 * math.log10(x), 1) if x > 1e-6 else -120.0
            mx = max(xs) if xs else 0.0
            avg = sum(xs) / len(xs) if xs else 0.0
            out[t] = {"peak_db": db(mx), "avg_peak_db": db(avg), "clipping": mx > 1.0, "samples": len(xs)}
        return out

    # ------------------------------------------------------------ ecriture
    def set_param(self, value=None, target=None, param=None, track=None, slot=None, channel=None, why=""):
        """Regle un parametre. `value` 0..1, ou `target` valeur affichee visee (ex: -6 pour -6 dB, 1200 pour 1.2 kHz)."""
        idx, sl = where(track, slot, channel)
        b = self.b
        pname, old, old_s, plug = b.values([("plugins", "getParamName", [param, idx, sl]),
                                            ("plugins", "getParamValue", [param, idx, sl]),
                                            ("plugins", "getParamValueString", [param, idx, sl]),
                                            ("plugins", "getPluginName", [idx, sl])])
        if plug is None or pname is None:
            raise FLError("plugin ou parametre introuvable")
        if target is not None:
            try:
                value = self._seek(lambda v: [("plugins", "setParamValue", [v, param, idx, sl]),
                                              ("plugins", "getParamValueString", [param, idx, sl])], float(target))
            except Exception:
                b.batch([("plugins", "setParamValue", [old, param, idx, sl])])  # remettre la valeur d'origine
                raise
        value = max(0.0, min(1.0, float(value)))
        b.batch([("plugins", "setParamValue", [value, param, idx, sl])])
        new, new_s = b.values([("plugins", "getParamValue", [param, idx, sl]),
                               ("plugins", "getParamValueString", [param, idx, sl])])
        ok = new is not None and abs(new - value) < 0.02
        self.j.record("%s > %s : %s -> %s" % (plug, pname, old_s or old, new_s or new),
                      undo=[("plugins", "setParamValue", [old, param, idx, sl])], why=why,
                      target={"track": track, "slot": slot, "channel": channel})
        return {"plugin": plug, "param": pname, "before": old_s or old, "after": new_s or new, "verified": ok}

    def _sample(self, calls_for, grid):
        """Mesure l'affichage pour chaque valeur de `grid` en UN SEUL aller-retour (balayage de quelques ms)."""
        res = self.b.batch([c for v in grid for c in calls_for(v)])
        return [(v, first_number(res[2 * k + 1][1]) if res[2 * k + 1][0] == "ok" else None) for k, v in enumerate(grid)]

    def _seek(self, calls_for, target):
        """Valeur 0..1 dont l'affichage est le plus proche de `target` : grille grossiere puis fine, 2 lots seulement
        (l'ancienne dichotomie faisait 18 allers-retours, audibles pendant la lecture)."""
        def dist(x):
            return abs(x - target) if x is not None and x not in (float("inf"), float("-inf")) else float("inf")
        coarse = self._sample(calls_for, [i / 32 for i in range(33)])
        if all(x is None for _, x in coarse):
            raise FLError("ce parametre n'affiche pas de valeur numerique : utilise `value` (0..1)")
        best = min(coarse, key=lambda p: dist(p[1]))[0]
        lo, hi = max(0.0, best - 1 / 32), min(1.0, best + 1 / 32)
        fine = self._sample(calls_for, [lo + (hi - lo) * i / 32 for i in range(33)])
        return min(fine + coarse, key=lambda p: dist(p[1]))[0]

    def set_track(self, track, volume_db=None, pan=None, mute=None, solo=None, name=None, stereo_sep=None, why=""):
        b = self.b
        old = dict(zip(("vol", "vol_db", "pan", "mute", "solo", "name", "sep"), b.values([
            ("mixer", "getTrackVolume", [track]), ("mixer", "getTrackVolume", [track, 1]),
            ("mixer", "getTrackPan", [track]), ("mixer", "isTrackMuted", [track]), ("mixer", "isTrackSolo", [track]),
            ("mixer", "getTrackName", [track]), ("mixer", "getTrackStereoSep", [track])])))
        done, undo = [], []
        if volume_db is not None:
            try:
                v = self._seek(lambda v: [("mixer", "setTrackVolume", [track, v]), ("mixer", "getTrackVolume", [track, 1])],
                               float(volume_db)) if volume_db > -100 else 0.0
            except Exception:
                b.call("mixer", "setTrackVolume", track, old["vol"])  # la recherche a bouge le fader : on remet
                raise
            b.call("mixer", "setTrackVolume", track, v)
            undo.append(("mixer", "setTrackVolume", [track, old["vol"]]))
            done.append("volume %.1f dB -> %.1f dB" % (old["vol_db"], b.call("mixer", "getTrackVolume", track, 1)))
        if pan is not None:
            b.call("mixer", "setTrackPan", track, float(pan))
            undo.append(("mixer", "setTrackPan", [track, old["pan"]]))
            done.append("pan %.2f -> %.2f" % (old["pan"], b.call("mixer", "getTrackPan", track)))
        if stereo_sep is not None:
            b.call("mixer", "setTrackStereoSep", track, float(stereo_sep))
            undo.append(("mixer", "setTrackStereoSep", [track, old["sep"]]))
            done.append("separation %s -> %s" % (old["sep"], b.call("mixer", "getTrackStereoSep", track)))
        if mute is not None and bool(mute) != bool(old["mute"]):
            b.call("mixer", "muteTrack", track, int(bool(mute)))
            undo.append(("mixer", "muteTrack", [track, int(bool(old["mute"]))]))
            done.append("mute -> %s" % b.call("mixer", "isTrackMuted", track))
        if solo is not None and bool(solo) != bool(old["solo"]):
            b.call("mixer", "soloTrack", track, int(bool(solo)))
            undo.append(("mixer", "soloTrack", [track, int(bool(old["solo"]))]))
            done.append("solo -> %s" % b.call("mixer", "isTrackSolo", track))
        if name is not None:
            b.call("mixer", "setTrackName", track, name)
            undo.append(("mixer", "setTrackName", [track, old["name"]]))
            done.append("nom '%s' -> '%s'" % (old["name"], b.call("mixer", "getTrackName", track)))
        if undo:
            self.j.record("Piste %d (%s) : %s" % (track, old["name"], ", ".join(done)), undo=undo, why=why,
                          target={"track": track})
        return {"track": track, "changes": done}

    def route(self, src, dst, enabled=True, level=None, why=""):
        b = self.b
        was = b.call("mixer", "getRouteSendActive", src, dst)
        b.call("mixer", "setRouteTo", src, dst, bool(enabled))
        undo = [("mixer", "setRouteTo", [src, dst, bool(was)]), ("mixer", "afterRoutingChanged", [])]
        if level is not None:
            try:
                old_lvl = b.call("mixer", "getRouteToLevel", src, dst)
                b.call("mixer", "setRouteToLevel", src, dst, float(level))
                undo.insert(0, ("mixer", "setRouteToLevel", [src, dst, old_lvl]))
            except FLError as e:
                level = "non supporte par cette version de FL (%s)" % e
        b.call("mixer", "afterRoutingChanged")
        now = b.call("mixer", "getRouteSendActive", src, dst)
        self.j.record("Routing %d -> %d : %s -> %s" % (src, dst, was, now), undo=undo, why=why, target={"track": src})
        return {"src": src, "dst": dst, "before": was, "after": now, "level": level, "verified": now == bool(enabled)}

    def set_channel(self, channel, volume=None, pan=None, mixer_track=None, mute=None, name=None, why=""):
        b = self.b
        old = dict(zip(("vol", "pan", "fx", "mute", "name"), b.values([
            ("channels", "getChannelVolume", [channel]), ("channels", "getChannelPan", [channel]),
            ("channels", "getTargetFxTrack", [channel]), ("channels", "isChannelMuted", [channel]),
            ("channels", "getChannelName", [channel])])))
        done, undo = [], []
        for key, val, setter, getter in (("vol", volume, "setChannelVolume", "getChannelVolume"),
                                         ("pan", pan, "setChannelPan", "getChannelPan"),
                                         ("fx", mixer_track, "setTargetFxTrack", "getTargetFxTrack"),
                                         ("name", name, "setChannelName", "getChannelName")):
            if val is not None:
                b.call("channels", setter, channel, val)
                undo.append(("channels", setter, [channel, old[key]]))
                done.append("%s %s -> %s" % (key, old[key], b.call("channels", getter, channel)))
        if mute is not None and bool(mute) != bool(old["mute"]):
            b.call("channels", "muteChannel", channel)
            undo.append(("channels", "muteChannel", [channel]))
            done.append("mute -> %s" % b.call("channels", "isChannelMuted", channel))
        if undo:
            self.j.record("Channel %d (%s) : %s" % (channel, old["name"], ", ".join(done)), undo=undo, why=why,
                          target={"channel": channel})
        return {"channel": channel, "changes": done}

    def find_channel(self, ref):
        if isinstance(ref, int) or str(ref).isdigit():
            return int(ref)
        n = self.b.call("channels", "channelCount")
        names = self.b.values([("channels", "getChannelName", [c]) for c in range(n)], "")
        hit = [c for c, nm in enumerate(names) if str(ref).lower() in (nm or "").lower()]
        if not hit:
            raise FLError("aucun channel ne contient '%s' (channels : %s)" % (ref, names))
        return hit[0]

    def set_steps(self, steps, pattern=None, why=""):
        """Ecrit des pas dans le step sequencer du pattern courant. steps = {channel(index ou nom): 'x...x...'}"""
        b = self.b
        if pattern is not None:
            b.call("patterns", "jumpToPattern", int(pattern))
        done, undo = [], []
        for ref, pat in steps.items():
            ch = self.find_channel(ref)
            pat = pat.replace(" ", "").replace("|", "")
            old = b.values([("channels", "getGridBit", [ch, i]) for i in range(len(pat))], False)
            b.batch([("channels", "setGridBit", [ch, i, c in "xXo"]) for i, c in enumerate(pat)])
            now = b.values([("channels", "getGridBit", [ch, i]) for i in range(len(pat))], False)
            ok = all(bool(n) == (c in "xXo") for n, c in zip(now, pat))
            undo += [("channels", "setGridBit", [ch, i, bool(o)]) for i, o in enumerate(old)]
            done.append({"channel": ch, "name": b.call("channels", "getChannelName", ch), "pattern": pat, "verified": ok})
        self.j.record("Step sequencer : " + ", ".join("%s %s" % (d["name"], d["pattern"]) for d in done), undo=undo,
                      why=why, target={"pattern": pattern})
        return done

    def transport(self, action, position=None):
        b = self.b
        if position is not None:
            b.call("transport", "setSongPos", float(position))
        if action == "play" and not b.call("transport", "isPlaying"):
            b.call("transport", "start")
        elif action == "stop":
            b.call("transport", "stop")
        return {"playing": b.call("transport", "isPlaying"), "position": b.call("transport", "getSongPos")}

    def undo_group(self, group):
        """Rejoue les appels inverses d'un groupe du journal, du plus recent au plus ancien."""
        errors = []
        for entry in reversed(group["entries"]):
            if entry.get("undone"):
                continue
            for status, msg in self.b.batch([tuple(c) for c in entry["undo"]]):
                if status != "ok":
                    errors.append(msg)
            entry["undone"] = True
        return errors
