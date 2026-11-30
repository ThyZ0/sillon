"use strict";
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = (path, body) => fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());

let S = {};                       // dernier etat serveur
let conv = null;                  // conversation affichee
let convId = localStorage.getItem("sillon.conv") || null;
let live = "";                    // texte en cours de streaming

// ---------------------------------------------------------------- mini markdown
function md(src) {
  const lines = esc(src).split("\n");
  let out = "", list = null;
  const inline = (t) => t.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/(^|\W)\*([^*\n]+)\*(?=\W|$)/g, "$1<em>$2</em>");
  const close = () => { if (list) { out += `</${list}>`; list = null; } };
  for (const l of lines) {
    let m;
    if ((m = l.match(/^#{1,4}\s+(.*)/))) { close(); out += `<h4>${inline(m[1])}</h4>`; }
    else if ((m = l.match(/^\s*[-*]\s+(.*)/))) { if (list !== "ul") { close(); out += "<ul>"; list = "ul"; } out += `<li>${inline(m[1])}</li>`; }
    else if ((m = l.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); out += "<ol>"; list = "ol"; } out += `<li>${inline(m[1])}</li>`; }
    else if (!l.trim()) { close(); }
    else { close(); out += `<p>${inline(l)}</p>`; }
  }
  close();
  return out;
}

// ---------------------------------------------------------------- onglets / modes
document.querySelectorAll(".tabs button").forEach((b) => b.onclick = () => showTab(b.dataset.tab));
function showTab(name) {
  document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("on", x.id === "tab-" + name));
}
document.querySelectorAll(".modes button").forEach((b) => b.onclick = () => api("/api/mode", { mode: b.dataset.mode }));

// ---------------------------------------------------------------- etat general
function renderState() {
  document.querySelectorAll(".modes button").forEach((b) => b.classList.toggle("on", b.dataset.mode === S.mode));
  const c = $("#conn");
  c.classList.toggle("ok", !!S.connected);
  const p = S.project;
  $("#connText").textContent = S.port_error ? "Port MIDI indisponible" :
    S.connected ? `${(S.fl && S.fl.title || "FL Studio").replace(/\s*-\s*FL Studio.*$/, "") || "Projet sans titre"}${p && p.tempo ? " · " + Math.round(p.tempo * 10) / 10 + " BPM" : ""}` : "FL Studio non connecté";
  c.title = S.connected ? `FL ${S.fl && S.fl.fl} · API ${S.fl && S.fl.api}` : "Cliquer pour l'aide de connexion";
  renderPlan(S.plan); renderCards(); renderHistory(S.journal || []); renderSessions(); renderActivity(S.activity);
}
$("#conn").onclick = () => { if (!S.connected) { $("#setupDetail").textContent = S.port_error ? "Erreur port : " + S.port_error : "Script installé : " + (S.script || ""); $("#setup").showModal(); } };

function renderActivity(a) {
  const el = $("#activity");
  const busy = conv && conv.busy;
  el.hidden = !a && !busy;
  if (a) {
    const t = a.args && (a.args.track ?? a.args.channel);
    $("#activityText").textContent = a.label + (t !== undefined && t !== null ? ` · ${a.args.track !== undefined ? "piste" : "channel"} ${t}` : "") + "…";
  } else if (busy) $("#activityText").textContent = "Réflexion…";
}

function renderPlan(plan) {
  const el = $("#plan");
  if (!plan || !plan.steps || !plan.steps.length) { el.hidden = true; return; }
  el.hidden = false;
  const icon = { done: "✓", doing: "▸", skipped: "–" };
  el.innerHTML = `<h4>Plan${plan.goal ? " · " + esc(plan.goal) : ""}</h4><ul>` + plan.steps.map((s) =>
    `<li class="s-${esc(s.status || "todo")}"><span>${icon[s.status] || "○"}</span><span>${esc(s.text)}</span></li>`).join("") + "</ul>";
}

function describeArgs(tool, a) {
  if (!a) return "";
  if (tool === "set_params" && Array.isArray(a.items)) return a.items.map((i) => `${i.track !== undefined ? "piste " + i.track + " slot " + i.slot : "ch " + i.channel} · ${i.param} → ${i.target ?? i.value}${i.why ? "  (" + i.why + ")" : ""}`);
  if (tool === "write_notes") return [`${(a.notes || []).length} notes · ${a.label || ""}`];
  return Object.entries(a).filter(([k]) => k !== "why").map(([k, v]) => `${k} = ${typeof v === "object" ? JSON.stringify(v) : v}`);
}

function renderCards() {
  const el = $("#cards");
  let h = "";
  for (const p of S.pending || []) {
    h += `<div class="card"><h4>À valider · ${esc(p.label)}</h4>${p.why ? `<div class="why">${esc(p.why)}</div>` : ""}
      <ul>${describeArgs(p.tool, p.args).map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
      <div class="btns"><button class="btn" data-ap="${p.id}" data-d="yes">Appliquer</button>
      <button class="btn alt" data-ap="${p.id}" data-d="yes" data-all="1">Tout appliquer pour cette demande</button>
      <button class="btn no" data-ap="${p.id}" data-d="no">Refuser</button></div></div>`;
  }
  for (const a of S.asks || []) {
    h += `<div class="card ask"><h4>Action à faire dans FL</h4><div>${md(a.message)}</div>
      ${a.wait ? `<div class="why">Détection automatique en cours (piste ${a.wait.track}, slot ${a.wait.slot ?? "-"})…</div>` : ""}
      <div class="btns"><button class="btn" data-ask="${a.id}" data-d="done">C'est fait</button><button class="btn no" data-ask="${a.id}" data-d="cancel">Annuler</button></div></div>`;
  }
  for (const [i, s] of (S.suggestions || []).entries()) {
    h += `<div class="card ask"><h4>Sillon a remarqué</h4><div>${esc(s.text)}</div>
      <div class="btns"><button class="btn" data-sug="${i}">Corriger avec Sillon</button><button class="btn alt" data-dis="${i}">Ignorer</button></div></div>`;
  }
  el.innerHTML = h;
  el.querySelectorAll("[data-sug]").forEach((b) => b.onclick = () => { const s = S.suggestions.splice(+b.dataset.sug, 1)[0]; $("#input").value = s.prompt; renderCards(); showTab("chat"); $("#input").focus(); });
  el.querySelectorAll("[data-dis]").forEach((b) => b.onclick = () => { S.suggestions.splice(+b.dataset.dis, 1); renderCards(); });
  el.querySelectorAll("[data-ap]").forEach((b) => b.onclick = () => api("/api/approve", { id: b.dataset.ap, decision: b.dataset.d, all: !!b.dataset.all }));
  el.querySelectorAll("[data-ask]").forEach((b) => b.onclick = () => api("/api/ask", { id: b.dataset.ask, decision: b.dataset.d }));
}

// ---------------------------------------------------------------- conversation
function renderConv() {
  const el = $("#messages");
  const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
  if (!conv || !conv.messages.length) {
    el.innerHTML = `<div class="empty"><h3>Que veux-tu entendre ?</h3>Décris une intention : « voix aérienne et mélancolique », « refrain plus puissant », « trouve ce qui masque ma voix »… Sillon lit ton projet, écoute, propose un plan et agit.</div>`;
  } else {
    el.innerHTML = conv.messages.map((m, i) => {
      if (m.role === "user") return `<div class="msg user">${esc(m.text)}</div>`;
      const last = i === conv.messages.length - 1;
      let h = (m.blocks || []).map((b) => {
        if (b.type === "text") return `<div class="text">${md(b.text)}</div>`;
        if (b.type === "error") return `<div class="err">${esc(b.text)}</div>`;
        const st = b.result === null || b.result === undefined ? (conv.busy && last ? "run" : "ko") : b.error ? "ko" : "ok";
        const sym = { run: "◌", ok: "✓", ko: "✕" }[st];
        const arg = describeArgs(b.name, b.input).join(" · ");
        let extra = "";
        if (b.name === "create_production" && b.result && !b.error) {
          try {
            const r = JSON.parse(b.result);
            extra = `<div class="prod"><div class="prod-t">${esc((b.input.plan || {}).name || "Prod")} · ${esc(r.duration_s)} s · ${esc((r.sections || []).join(" › "))}</div>
              <audio controls preload="none" src="/api/file?p=${encodeURIComponent(r.preview)}"></audio>
              <div class="btns"><button class="btn" data-reveal="${esc(r.wav || r.preview)}">WAV à glisser dans FL</button><button class="btn alt" data-open="${esc(r.folder)}">Dossier (MIDI + stems)</button></div></div>`;
          } catch { /* resultat tronque : pas de lecteur */ }
        }
        if (b.name === "create_variations" && b.result && !b.error) {
          try {
            extra = JSON.parse(b.result).variants.map((v) => `<div class="prod"><div class="prod-t">${esc(v.label)} · ${esc(v.duration_s)} s · centre ${esc(v.analysis.spectral_centroid_hz)} Hz</div>
              <audio controls preload="none" src="/api/file?p=${encodeURIComponent(v.preview)}"></audio>
              <div class="btns"><button class="btn alt" data-open="${esc(v.folder)}">Dossier</button></div></div>`).join("");
          } catch { /* ignore */ }
        }
        if (b.name === "mix_vocal_file" && b.result && !b.error) {
          try {
            const res = JSON.parse(b.result);
            extra = (res.variants || [res]).map((r) => { const i = r.info || {}, lv = i.level_variation_db || []; return `<div class="prod"><div class="prod-t">Voix mixée${r.label ? " · " + esc(r.label) : ""}</div>
              <audio controls preload="none" src="/api/file?p=${encodeURIComponent(r.vocal_mixed)}"></audio>
              ${r.full_mix ? `<div>Avec l'instru</div><audio controls preload="none" src="/api/file?p=${encodeURIComponent(r.full_mix)}"></audio>` : ""}
              <div class="why">Régularité du niveau : ${esc(lv[0])} → ${esc(lv[1])} dB · compression ${esc(i.compression_db)} dB · de-esser ${esc(i.deesser_max_db)} dB${i.autotune && i.autotune.ecart_moyen_avant_cents !== undefined ? ` · justesse ${Math.round(i.autotune.ecart_moyen_avant_cents)} → ${Math.round(i.autotune.ecart_moyen_apres_cents)} cents` : ""}</div>
              <div class="btns"><button class="btn" data-reveal="${esc(r.full_mix || r.vocal_mixed)}">Glisser dans FL</button></div></div>`; }).join("");
          } catch { /* ignore */ }
        }
        if (b.name === "transcribe_reference" && b.result && !b.error) {
          try {
            const r = JSON.parse(b.result);
            extra = `<div class="prod"><div class="prod-t">Relevé : ${esc(r.title || "")} · ${esc(r.bpm)} BPM · ${esc((r.key || {}).name || "")}</div>
              <div class="btns">${r.midi ? `<button class="btn" data-reveal="${esc(r.midi)}">MIDI du relevé à glisser dans FL</button>` : ""}
              ${r.stems && r.stems.instrumental ? `<button class="btn alt" data-reveal="${esc(r.stems.instrumental)}">Instru sans voix</button>` : ""}</div></div>`;
          } catch { /* ignore */ }
        }
        if (b.name === "separate_stems" && b.result && !b.error) {
          try {
            const st = JSON.parse(b.result);
            const fr = { vocals: "Voix (acapella)", drums: "Batterie", bass: "Basse", other: "Instruments", instrumental: "Instru complète sans voix" };
            extra = `<div class="prod"><div class="prod-t">Pistes séparées</div>` + Object.entries(st).map(([k, p]) =>
              `<div>${esc(fr[k] || k)}</div><audio controls preload="none" src="/api/file?p=${encodeURIComponent(p)}"></audio>
               <div class="btns"><button class="btn alt" data-reveal="${esc(p)}">Glisser dans FL</button></div>`).join("") + "</div>";
          } catch { /* ignore */ }
        }
        if (b.name === "mix_doctor" && b.result && !b.error) {
          try {
            const issues = JSON.parse(b.result).issues || [];
            extra = `<div class="prod"><div class="prod-t">Mix Doctor · ${issues.length} point(s)</div>` + issues.map((i) =>
              `<div class="doc p${i.priority}"><b>P${i.priority} · ${esc(i.problem)}</b><div class="why">${esc(i.evidence)}</div><div>→ ${esc(i.action)}</div></div>`).join("") + "</div>";
          } catch { /* ignore */ }
        }
        return extra + `<details class="tool"><summary><span class="st ${st}">${sym}</span><span class="lbl">${esc(b.label)}</span><span class="arg">${esc(arg)}</span></summary>${b.result ? `<pre>${esc(pretty(b.result))}</pre>` : ""}</details>`;
      }).join("");
      if (last && conv.busy) h += `<div class="text typing">${live ? md(live) : ""}</div>`;
      return `<div class="msg assistant">${h}</div>`;
    }).join("");
  }
  el.querySelectorAll("[data-open]").forEach((b) => b.onclick = () => api("/api/open", { path: b.dataset.open }));
  el.querySelectorAll("[data-reveal]").forEach((b) => b.onclick = () => api("/api/reveal", { path: b.dataset.reveal }));
  if (atBottom) el.scrollTop = el.scrollHeight;
  $("#send").hidden = !!(conv && conv.busy);
  $("#stop").hidden = !(conv && conv.busy);
  renderSuggest();
  renderActivity(S.activity);
}
function pretty(t) { try { return JSON.stringify(JSON.parse(t), null, 1); } catch { return t; } }

function renderSuggest() {
  const el = $("#suggest");
  if (conv && conv.messages.length) { el.innerHTML = ""; return; }
  const ideas = ["Analyse mon projet et dis-moi ce qui ne va pas", "Mixe ma voix pour qu'elle soit plus présente et aérienne",
    "Écoute le mix et trouve les conflits de fréquences", "Rends le refrain plus puissant que le couplet"];
  el.innerHTML = ideas.map((t) => `<button>${esc(t)}</button>`).join("");
  el.querySelectorAll("button").forEach((b) => b.onclick = () => { $("#input").value = b.textContent; $("#input").focus(); });
}

async function loadConv(id) {
  conv = await api("/api/conv" + (id ? "?id=" + encodeURIComponent(id) : ""));
  convId = conv.id; localStorage.setItem("sillon.conv", convId);
  live = ""; renderConv(); renderSessions();
}

$("#composer").onsubmit = async (e) => {
  e.preventDefault();
  const text = $("#input").value.trim();
  if (!text || (conv && conv.busy)) return;
  $("#input").value = ""; autosize();
  const r = await api("/api/chat", { conv: convId, text });
  if (r.error) alert(r.error);
};
$("#input").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#composer").requestSubmit(); } });
$("#input").addEventListener("input", autosize);
function autosize() { const t = $("#input"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 160) + "px"; }
$("#stop").onclick = () => api("/api/stop", { conv: convId });

// glisser-deposer : les chemins des fichiers deposes sont ajoutes a la demande (fenetre Sillon)
window.sillonDropped = (paths) => {
  const t = $("#input");
  t.value = (t.value ? t.value.trim() + " " : "") + paths.map((p) => `"${p}"`).join(" ") + " ";
  autosize(); t.focus();
  showTab("chat");
};
document.addEventListener("dragover", (e) => { e.preventDefault(); document.body.classList.add("dragging"); });
document.addEventListener("dragleave", () => document.body.classList.remove("dragging"));
document.addEventListener("drop", (e) => { e.preventDefault(); document.body.classList.remove("dragging"); });

// ---------------------------------------------------------------- dictee vocale (si le moteur web la propose)
(() => {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return;
  const mic = $("#mic");
  mic.hidden = false;
  let rec = null;
  mic.onclick = () => {
    if (rec) { rec.stop(); return; }
    rec = new SR();
    rec.lang = "fr-FR"; rec.interimResults = true; rec.continuous = false;
    const base = $("#input").value ? $("#input").value + " " : "";
    rec.onresult = (e) => { $("#input").value = base + Array.from(e.results).map((r) => r[0].transcript).join(""); autosize(); };
    rec.onerror = (e) => { $("#input").placeholder = "Dictée indisponible (" + e.error + ")"; };
    rec.onend = () => { rec = null; mic.classList.remove("on"); $("#input").focus(); };
    mic.classList.add("on");
    rec.start();
  };
})();

// ---------------------------------------------------------------- projet
$("#refresh").onclick = async () => {
  $("#refresh").disabled = true; $("#project").innerHTML = `<div class="empty">Lecture du projet…</div>`;
  const ov = await api("/api/tool", { name: "project_overview" });
  $("#refresh").disabled = false;
  renderProject(ov);
};
function renderProject(ov) {
  const el = $("#project");
  if (!ov || ov.error) { el.innerHTML = `<div class="empty">${esc(ov && ov.error || "Erreur")}</div>`; return; }
  $("#projTitle").textContent = `${(ov.title || "").replace(/\s*-\s*FL Studio.*$/, "") || "Sans titre"} · ${ov.tempo} BPM · ${ov.channels_total} channels · ${ov.patterns.length} patterns`;
  const name = (i) => (ov.mixer_tracks.find((t) => t.index === i) || {}).name || "Insert " + i;
  el.innerHTML = `<div class="section-t">Mixer</div>` + ov.mixer_tracks.map((t) => `<div class="trk"><div class="hd"><span class="num">${t.index}</span><span class="nm">${esc(t.name)}</span>
    <span class="vals">${t.volume_db ?? "?"} dB · pan ${t.pan}${t.muted ? " · MUTE" : ""}${t.solo ? " · SOLO" : ""}</span></div>
    ${Object.keys(t.slots).length ? `<div class="slots">${Object.entries(t.slots).map(([s, n]) => `<span class="slot" title="slot ${s}">${esc(n)}</span>`).join("")}</div>` : ""}
    ${t.fed_by_channels.length || t.sends_to.length ? `<div class="meta">${t.fed_by_channels.length ? "← " + esc(t.fed_by_channels.join(", ")) : ""}${t.sends_to.length ? "  → " + t.sends_to.map((d) => esc(name(d))).join(", ") : ""}</div>` : ""}
  </div>`).join("") + `<div class="section-t">Patterns</div><div class="trk">${ov.patterns.map((p) => esc(p.name)).join(" · ") || "—"}</div>`;
}

// ---------------------------------------------------------------- historique
function renderHistory(groups) {
  const el = $("#history");
  const active = groups.filter((g) => g.entries.some((e) => !e.undone)).length;
  $("#histCount").textContent = active ? active : "";
  if (!groups.length) { el.innerHTML = `<div class="empty">Aucune modification pour l'instant.</div>`; return; }
  el.innerHTML = groups.slice().reverse().map((g) => {
    const can = g.entries.some((e) => !e.undone);
    return `<div class="grp"><div class="hd"><span class="t">${esc(g.time)}</span><span class="l" title="${esc(g.label)}">${esc(g.label)}</span>
      ${can ? `<button class="ghost" data-undo="${g.id}">Annuler</button>` : `<span class="muted">annulé</span>`}</div>
      <ul>${g.entries.map((e) => `<li class="${e.undone ? "undone" : ""}">${esc(e.desc)}${e.why ? ` <span class="why">— ${esc(e.why)}</span>` : ""}</li>`).join("")}</ul></div>`;
  }).join("");
  el.querySelectorAll("[data-undo]").forEach((b) => b.onclick = async () => { const r = await api("/api/undo", { group: +b.dataset.undo }); if (r.error || (r.errors && r.errors.length)) alert(r.error || r.errors.join("\n")); });
}
$("#undoLast").onclick = async () => { const r = await api("/api/undo", {}); if (r.error) alert(r.error); };

// ---------------------------------------------------------------- analyse
function renderAnalysis(r) {
  const el = $("#analysis");
  if (r.file) r = r.file;  // comparaison : on montre le fichier analyse
  $("#anaSource").textContent = r.source || "Analyse";
  if (r.silence) { el.innerHTML = `<div class="empty">${esc(r.warning)}</div>`; return; }
  const k = (v, label, cls = "") => `<div class="kpi ${cls}"><div class="v">${v ?? "—"}</div><div class="k">${label}</div></div>`;
  const tp = r.true_peak_dbtp;
  let h = `<div class="kpis">${k(r.lufs_integrated, "LUFS intégré")}${k(tp, "True peak dBTP", tp > -1 ? "bad" : tp > -2 ? "warn" : "")}
    ${k(r.crest_factor_db, "Facteur de crête dB")}${k(r.loudness_range_lu, "LRA (LU)")}
    ${k(r.stereo ? r.stereo.correlation : null, "Corrélation", r.stereo && r.stereo.correlation < 0.2 ? "warn" : "")}
    ${k(r.clipped_samples, "Échantillons saturés", r.clipped_samples ? "bad" : "")}</div>`;
  const b = r.bands_db_rel || {};
  const vals = Object.values(b);
  const min = Math.min(...vals, -40), max = Math.max(...vals, 0);
  h += `<div class="section-t">Répartition spectrale</div><div class="bands">` + Object.entries(b).map(([n, v]) =>
    `<div class="band"><span>${esc(n)}</span><div class="track"><div class="fill" style="width:${Math.max(2, (v - min) / (max - min) * 100)}%"></div></div><span class="n">${v} dB</span></div>`).join("") + "</div>";
  if (r.resonances_hz && r.resonances_hz.length) h += `<div class="section-t">Résonances</div><div class="trk">${r.resonances_hz.map((x) => `${x.hz} Hz (+${x.excess_db} dB)`).join(" · ")}</div>`;
  if (r.sibilance) h += `<div class="section-t">Sibilance</div><div class="trk">${Math.round(r.sibilance.sibilant_frames_ratio * 100)} % des trames fortes sont sibilantes${r.sibilance.worst_ratio_db !== null ? ` · pire écart ${r.sibilance.worst_ratio_db} dB` : ""}</div>`;
  if (r.fl_meters) h += `<div class="section-t">VU FL</div><div class="trk">${Object.entries(r.fl_meters).map(([t, m]) => `piste ${t} : crête ${m.peak_db} dB${m.clipping ? " ⚠ clip" : ""}`).join(" · ")}</div>`;
  el.innerHTML = h;
}
$("#listenBtn").onclick = async () => {
  $("#listenBtn").disabled = true; $("#anaSource").textContent = "Écoute en cours…";
  const r = await api("/api/tool", { name: "listen", args: { seconds: 8 } });
  $("#listenBtn").disabled = false;
  if (r.error) { $("#anaSource").textContent = r.error; } else renderAnalysis(r);
};

// ---------------------------------------------------------------- sessions
function renderSessions() {
  const el = $("#sessions");
  const list = S.sessions || [];
  el.innerHTML = list.length ? list.map((s) => `<button data-c="${esc(s.id)}" class="${s.id === convId ? "on" : ""}">${esc(s.title)}<small>${esc(s.created)}</small></button>`).join("") : `<div class="empty">Aucune conversation.</div>`;
  el.querySelectorAll("[data-c]").forEach((b) => b.onclick = () => { loadConv(b.dataset.c); showTab("chat"); });
}
$("#newConv").onclick = () => { convId = null; localStorage.removeItem("sillon.conv"); conv = { id: null, messages: [], busy: false }; renderConv(); showTab("chat"); };

// ---------------------------------------------------------------- flux temps reel
function connect() {
  const es = new EventSource("/api/events");
  es.addEventListener("state", (e) => { S = Object.assign(S, JSON.parse(e.data)); renderState(); });
  es.addEventListener("mode", (e) => { S.mode = JSON.parse(e.data); renderState(); });
  es.addEventListener("activity", (e) => { S.activity = JSON.parse(e.data); renderActivity(S.activity); });
  es.addEventListener("plan", (e) => { S.plan = JSON.parse(e.data); renderPlan(S.plan); });
  es.addEventListener("journal", (e) => { S.journal = JSON.parse(e.data); renderHistory(S.journal); });
  es.addEventListener("project", (e) => { S.project = JSON.parse(e.data); renderState(); });
  es.addEventListener("analysis", (e) => renderAnalysis(JSON.parse(e.data)));
  es.addEventListener("suggestion", (e) => { (S.suggestions = S.suggestions || []).push(JSON.parse(e.data)); renderCards(); });
  es.addEventListener("conv", (e) => {
    const c = JSON.parse(e.data);
    if (!convId || c.id === convId) { const wasNew = !convId; conv = c; convId = c.id; localStorage.setItem("sillon.conv", convId); live = ""; renderConv(); if (wasNew) api("/api/state").then((s) => { S = Object.assign(S, s); renderSessions(); }); }
  });
  es.addEventListener("delta", (e) => { const d = JSON.parse(e.data); if (d.conv === convId) { live += d.text; const t = $(".typing"); if (t) { t.innerHTML = md(live); $("#messages").scrollTop = $("#messages").scrollHeight; } } });
  es.addEventListener("done", () => api("/api/state").then((s) => { S = Object.assign(S, s); renderState(); }));
  let lost = false;
  es.onerror = () => { lost = true; S.connected = false; $("#connText").textContent = "Moteur Sillon en redémarrage… reconnexion"; };
  // apres un redemarrage du moteur : on recharge la conversation en cours, sans rien perdre a l'ecran
  es.onopen = () => { if (lost) { lost = false; if (convId) loadConv(convId).catch(() => {}); } };
}

loadConv(convId).catch(() => {}).finally(connect);
