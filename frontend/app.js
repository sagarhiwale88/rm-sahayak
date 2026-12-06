// RM-Sahayak page logic: mic -> server (16 kHz PCM), server -> speaker (24 kHz PCM),
// transcript bubbles, and cards for tool results.
(() => {
  const $ = (id) => document.getElementById(id);
  const micBtn = $("micBtn"), statusEl = $("status"), hint = $("micHint");
  const transcript = $("transcript"), cards = $("cards");
  const textForm = $("textForm"), textInput = $("textInput");

  let ws = null, micCtx = null, micStream = null, playerCtx = null, player = null;
  let live = false, retries = 0, agentPlaying = false;
  // Voice "bye": the agent calls end_session, says goodbye, and we stop once that audio has played.
  const endAfterReply = { requested: false, turnDone: false, timer: null };
  function finishVoiceEnd() {
    if (!endAfterReply.requested) return;
    clearTimeout(endAfterReply.timer);
    Object.assign(endAfterReply, { requested: false, turnDone: false, timer: null });
    setTimeout(() => { if (live) stop("Session ended by voice. Tap to start again."); }, 400);
  }
  const bubbles = { user: null, agent: null };

  // ---------- latency: end of the RM's speech -> first audio of the reply ----------
  // End of speech is found on the mic stream with a simple energy detector whose threshold adapts to
  // background noise. The figure includes Gemini's own end-of-turn wait, i.e. what the RM actually feels.
  // Guards against false readings: mic sound while the agent is playing (its own voice leaking back, or
  // a "hmm") is ignored, and a sample only counts once Gemini confirms the RM really spoke (a transcript
  // of the RM's speech arrives); noise during a lookup pause is never timed as a question.
  const latencyEl = $("latency");
  const lat = { floor: 200, lastVoiceAt: 0, lastPlayAt: 0, waiting: false, heard: false, candidate: null,
                pending: null, samples: [] };
  const toolStarted = {};

  function newTurn(heard) {
    lat.waiting = true; lat.heard = heard; lat.candidate = null;
    lat.lookupMs = 0; lat.turnBubble = null; lat.firstText = "";
  }

  function onMicFrame(buf) {
    const pcm = new Int16Array(buf);
    let sum = 0;
    for (let i = 0; i < pcm.length; i++) sum += pcm[i] * pcm[i];
    const rms = Math.sqrt(sum / pcm.length), now = performance.now();
    const echoWindow = agentPlaying || now - lat.lastPlayAt < 300; // agent audible: mic may hear it
    gate.peak = Math.max(rms, gate.peak * 0.9985); // the RM's own voice level (close to the mic); halves in ~18 s
    const loud = rms > Math.max(lat.floor * 3, 400, gate.peak * 0.3);
    if (loud) gate.openUntil = now + gate.holdMs;
    if (loud && !echoWindow) {
      lat.lastVoiceAt = now;
      if (!lat.waiting) newTurn(false);
    } else if (!loud && !echoWindow) {
      lat.floor += (rms - lat.floor) * (rms < lat.floor ? 0.05 : 0.002); // follow the noise floor
    }
    return now < gate.openUntil;
  }

  // Noise gate: only audio near the RM's own voice level (close to the mic) is sent; quieter sound is
  // sent as digital silence, so a TV, video or people talking nearby never reach Gemini, and the clean
  // silence lets Gemini detect the end of the RM's turn quickly instead of waiting for the chatter to
  // stop. Held open briefly so soft word endings are kept. Disable with ?gate=0.
  const gate = { on: new URLSearchParams(location.search).get("gate") !== "0", holdMs: 500, openUntil: 0, peak: 0 };

  function onUserHeard() { // Gemini transcribed the RM's speech: the turn being timed is real
    lat.heard = true;
    if (lat.candidate && performance.now() - lat.candidate.at < 4000) showLatency(lat.candidate.ms);
    lat.candidate = null;
  }

  function onAgentAudio() {
    const now = performance.now();
    if (!lat.waiting || !lat.lastVoiceAt) return;
    lat.waiting = false;
    const ms = Math.round(now - lat.lastVoiceAt);
    if (lat.heard) showLatency(ms);
    else lat.candidate = { ms, at: now }; // wait for the transcript before trusting it
  }

  function showLatency(ms) {
    lat.samples.push(ms);
    const sorted = [...lat.samples].sort((a, b) => a - b);
    const median = sorted[Math.floor(sorted.length / 2)];
    latencyEl.hidden = false;
    latencyEl.textContent = `⚡ first audio ${fmtMs(ms)} · median ${fmtMs(median)} (${sorted.length})`;
    latencyEl.className = "latency " + (ms < 1000 ? "good" : ms < 2000 ? "ok" : "slow");
    lat.firstText = `${fmtMs(ms)} to first audio`;
    lat.pending = lat.firstText + (lat.lookupMs ? ` · lookup ${fmtMs(lat.lookupMs)}` : "");
    const b = lat.turnBubble || bubbles.agent;
    if (b) { b.dataset.latency = lat.pending; lat.turnBubble = b; lat.pending = null; }
  }

  const fmtMs = (ms) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

  // ---------- status / transcript ----------
  function setStatus(text, cls) { statusEl.textContent = text; statusEl.className = "status " + cls; }

  function clearEmpty(el) { const e = el.querySelector(".empty"); if (e) e.remove(); }

  function addLine(role, text) {
    clearEmpty(transcript);
    const p = document.createElement("p");
    p.className = "msg " + role;
    p.textContent = text;
    transcript.appendChild(p);
    transcript.scrollTop = transcript.scrollHeight;
    return p;
  }

  function onTranscript(role, text, final) {
    // The RM's speech transcript can arrive late, after the agent has started replying. Without a
    // barge-in ("interrupted" clears bubbles.agent) that text belongs to the turn the agent is
    // answering, so keep it above the reply instead of letting the two bubbles swap places.
    if (role === "user" && bubbles.agent && !bubbles.user) {
      const prev = bubbles.agent.previousElementSibling;
      const b = prev && prev.classList.contains("msg") && prev.classList.contains("user") && prev.dataset.late !== "done"
        ? prev : transcript.insertBefore(Object.assign(document.createElement("p"), { className: "msg user" }), bubbles.agent);
      if (final) { if (text.length >= b.textContent.length * 0.6) b.textContent = text.trim(); b.dataset.late = "done"; }
      else b.textContent += text;
      return;
    }
    const other = role === "user" ? "agent" : "user";
    bubbles[other] = null; // the other side's turn has ended
    if (!bubbles[role]) {
      bubbles[role] = addLine(role, "");
      if (role === "agent" && lat.pending) { bubbles.agent.dataset.latency = lat.pending; lat.turnBubble = bubbles.agent; lat.pending = null; }
    }
    const b = bubbles[role];
    if (final) {
      // Final events carry the full sentence; keep whichever is longer to avoid duplicates.
      if (text.length >= b.textContent.length * 0.6) b.textContent = text.trim();
      bubbles[role] = null;
    } else {
      b.textContent += text;
    }
    transcript.scrollTop = transcript.scrollHeight;
  }

  // ---------- cards ----------
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const rupees = (n) => "₹" + Number(n).toLocaleString("en-IN");

  // Render Markdown text: tables become HTML tables, the rest stays as plain text.
  function renderBody(md) {
    const lines = String(md).split("\n");
    let html = "", buf = [], table = [];
    const flushText = () => { if (buf.join("").trim()) html += `<div class="body">${esc(buf.join("\n").trim())}</div>`; buf = []; };
    const flushTable = () => {
      if (!table.length) return;
      const rows = table.filter((r) => !/^\|[\s:|-]+\|$/.test(r.trim()))
        .map((r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.replace(/\\\*/g, "*").trim()));
      const [head, ...rest] = rows;
      html += `<div class="tbl"><table><thead><tr>${head.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>` +
        rest.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("") + "</tbody></table></div>";
      table = [];
    };
    for (const l of lines) {
      if (l.trim().startsWith("|")) { flushText(); table.push(l); }
      else { flushTable(); buf.push(l); }
    }
    flushTable(); flushText();
    return html;
  }

  function addCard(html) {
    clearEmpty(cards);
    const div = document.createElement("div");
    div.className = "card";
    div.innerHTML = html;
    cards.prepend(div);
  }

  function searchCard(res) {
    const results = res.results || [];
    if (!results.length) { addCard(`<div class="card-title">No matching BoB page found</div><div class="meta">${esc(res.query)}</div>`); return; }
    const one = (r, i) => {
      const title = (r.text.split("\n")[0] || "").replace(/^Bank of Baroda >\s*/, "");
      const body = r.text.split("\n").slice(1).join("\n");
      return `<div class="card-head"><span class="card-title">${esc(title)}</span>
          <span class="badge ${r.doc_type === "official_rate_card" ? "official" : ""}">${r.doc_type === "official_rate_card" ? "Official rate card" : r.doc_type === "faq" ? "FAQ" : "Product page"}</span></div>
        <div class="meta">${r.effective_date ? "Effective " + esc(r.effective_date) + " · " : ""}Saved ${esc(r.saved_on)}${i === 0 ? " · search: “" + esc(res.query) + "”" : ""}</div>
        ${renderBody(body)}
        <a href="${esc(r.source_url)}" target="_blank" rel="noopener">${esc(r.source_url)}</a>`;
    };
    let html = one(results[0], 0);
    if (results.length > 1) {
      html += `<details class="more"><summary>${results.length - 1} more source(s)</summary>` +
        results.slice(1).map((r, i) => `<div class="card" style="margin-top:8px">${one(r, i + 1)}</div>`).join("") + "</details>";
    }
    addCard(html);
  }

  function emiCard(r) {
    if (r.error) { addCard(`<div class="card-title">EMI</div><div class="meta">${esc(r.error)}</div>`); return; }
    addCard(`<div class="card-head"><span class="card-title">EMI calculation</span><span class="badge">calculator</span></div>
      <div class="emi">
        <div><div class="lbl">Monthly EMI</div><div class="big">${rupees(r.emi)}</div></div>
        <div><div class="lbl">Loan</div><div>${rupees(r.principal)}</div></div>
        <div><div class="lbl">Rate · Tenure</div><div>${esc(r.annual_rate_percent)}% · ${esc(r.tenure_months)} months</div></div>
        <div><div class="lbl">Total interest</div><div>${rupees(r.total_interest)}</div></div>
      </div>`);
  }

  function compareCard(r) {
    const rows = r.rows || [];
    if (!rows.length) { addCard(`<div class="card-title">Comparison unavailable</div><div class="meta">${esc(r.product)}</div>`); return; }
    const badge = (v) => v === "official" ? `<span class="badge official">official site</span>`
      : v === "third_party" ? `<span class="badge warn">online source</span>` : `<span class="badge">not found</span>`;
    const src = (row) => row.source_url
      ? `<a href="${esc(row.source_url)}" target="_blank" rel="noopener">${esc(row.source || "source")}</a>` : esc(row.source || "");
    const body = rows.map((row) => `<tr class="${row.bank === "Bank of Baroda" ? "home" : ""}">
        <td><strong>${esc(row.bank)}</strong></td><td>${esc(row.rate)}</td><td>${esc(row.fees)}</td>
        <td>${esc(row.key_feature)}</td><td>${esc(row.effective_date || "")}</td><td>${badge(row.verification)} ${src(row)}</td></tr>`).join("");
    const pitch = (r.pitch_points || []).map((p) => `<li>${esc(p)}</li>`).join("");
    addCard(`<div class="card-head"><span class="card-title">Comparison: ${esc(r.product)}</span><span class="badge">live web · ${esc(r.searched_on)}</span></div>
      ${r.customer_profile ? `<div class="meta">Profile: ${esc(r.customer_profile)}</div>` : ""}
      ${r.summary ? `<div>${esc(r.summary)}</div>` : ""}
      <div class="tbl"><table><thead><tr><th>Bank</th><th>Rate</th><th>Fees</th><th>Key feature</th><th>Effective</th><th>Source</th></tr></thead><tbody>${body}</tbody></table></div>
      ${pitch ? `<div><div class="lbl">Pitch points</div><ul class="pitch">${pitch}</ul></div>` : ""}
      <div class="meta">${esc(r.note || "")}</div>`);
  }

  function rateCard(r) {
    const tables = r.tables || [];
    if (!tables.length) { addCard(`<div class="card-title">Rate Card API: no matching table</div><div class="meta">“${esc(r.query || "")}” · checking the knowledge base instead</div>`); return; }
    const one = (t) => {
      const head = `<tr>${t.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>`;
      const body = t.rows.slice(0, 12).map((row) => `<tr>${t.columns.map((c) => `<td>${esc(row[c] ?? "")}</td>`).join("")}</tr>`).join("");
      const more = t.rows_total > t.rows.length ? ` · showing ${t.rows.length} of ${t.rows_total} rows` : "";
      return `<div class="card-head"><span class="card-title">${esc(t.title)}</span><span class="badge official">Internal Rate Card API</span></div>
        <div class="meta">${t.effective_date ? "Effective " + esc(t.effective_date) + " · " : ""}v${esc(t.version)}${t.updated_at ? " · updated " + esc(String(t.updated_at).replace("T", " ")) : ""}${more}</div>
        <div class="tbl"><table><thead>${head}</thead><tbody>${body}</tbody></table></div>
        ${t.notes ? `<div class="meta">${esc(t.notes)}</div>` : ""}
        <div class="meta">Table ${esc(t.id)} · ${r.store === "Firestore" ? "live from Firestore" : esc(r.store || "")}</div>`;
    };
    let html = one(tables[0]);
    if (tables.length > 1) html += `<details class="more"><summary>1 more matching table</summary><div class="card" style="margin-top:8px">${one(tables[1])}</div></details>`;
    addCard(html);
  }

  function lookupCard(r) {
    if (r.error) { addCard(`<div class="card-title">Lookup</div><div class="meta">${esc(r.error)}</div>`); return; }
    const badge = r.verification === "official" ? `<span class="badge official">official site</span>`
      : r.verification === "third_party" ? `<span class="badge warn">online source</span>` : `<span class="badge">not found</span>`;
    const src = r.source_url ? `<a href="${esc(r.source_url)}" target="_blank" rel="noopener">${esc(r.source || r.source_url)}</a>` : "";
    addCard(`<div class="card-head"><span class="card-title">${esc(r.bank)} · ${esc(r.question)}</span>${badge}</div>
      ${r.customer_profile ? `<div class="meta">Profile: ${esc(r.customer_profile)}</div>` : ""}
      <div class="body">${esc(r.answer)}</div>
      <div class="meta">Live web · ${esc(r.searched_on)} ${src ? "· " + src : ""}</div>`);
  }

  // ---------- access code (public deployment) ----------
  const accessCode = () => localStorage.getItem("rmSahayakCode") || "";
  async function ensureAccessCode(force) {
    if (!force) {
      const cfg = await (await fetch("/api/config")).json().catch(() => ({}));
      if (!cfg.access_code_required || accessCode()) return true;
    }
    const c = window.prompt("Enter the RM-Sahayak access code shared by your team:");
    if (!c) return false;
    localStorage.setItem("rmSahayakCode", c.trim());
    loadFollowups();
    return true;
  }

  // ---------- leads & follow-ups ----------
  const fuList = $("fuList"), fuStore = $("fuStore");
  const draftCards = {};
  const fmtDate = (iso) => iso ? new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" }) : "No date";
  const leadAmount = (l) => (l.amount_rupees ? " · " + rupees(l.amount_rupees) : "");

  function renderFollowups(list, store) {
    if (store) fuStore.textContent = "· " + store;
    if (!list || !list.length) { fuList.innerHTML = `<li class="empty">No upcoming follow-ups. Say “log a lead for …” to add one.</li>`; return; }
    const today = new Date().toISOString().slice(0, 10);
    fuList.innerHTML = list.map((l) => `<li class="${l.follow_up_date === today ? "today" : ""}">
        <span class="fu-date">${esc(fmtDate(l.follow_up_date))}</span>
        <span class="fu-main"><strong>${esc(l.client_name)}</strong> · ${esc(l.product)}${esc(leadAmount(l))}
          <span class="fu-sub">${esc(l.follow_up_action || "")}${l.notes ? " — " + esc(l.notes) : ""}</span></span>
        <span class="fu-id">${esc(l.lead_id || "")}</span></li>`).join("");
  }

  async function loadFollowups() {
    try {
      const res = await fetch("/api/followups", { headers: { "X-Access-Code": accessCode() } });
      if (res.status === 401) { fuList.innerHTML = `<li class="empty">Enter the access code (tap the mic) to see follow-ups.</li>`; return; }
      const r = await res.json(); renderFollowups(r.followups, r.store);
    }
    catch (_) { fuList.innerHTML = `<li class="empty">Follow-ups unavailable.</li>`; }
  }

  const leadFields = (l) => `<div class="emi">
      <div><div class="lbl">Client</div><div><strong>${esc(l.client_name)}</strong></div></div>
      <div><div class="lbl">Product</div><div>${esc(l.product)}${esc(leadAmount(l))}</div></div>
      <div><div class="lbl">Follow-up</div><div>${esc(fmtDate(l.follow_up_date))} · ${esc(l.follow_up_action)}</div></div>
      <div><div class="lbl">Notes</div><div>${esc(l.notes || "—")}</div></div></div>`;

  const fieldLabel = { follow_up_date: "Follow-up", follow_up_action: "Next step", amount_rupees: "Amount", product: "Product", status: "Status" };
  const fmtVal = (k, v) => k === "amount_rupees" ? (v ? rupees(v) : "—") : k === "follow_up_date" ? fmtDate(v) : (v || "—");

  function activityList(lead) {
    const items = (lead.activity || []).slice(-6).reverse();
    if (!items.length) return "";
    return `<div><div class="lbl">Follow-up log</div><ul class="activity">${items.map((a) => {
      const ch = Object.entries(a.changes || {}).map(([k, [o, n]]) => `${fieldLabel[k] || k}: ${esc(fmtVal(k, o))} → ${esc(fmtVal(k, n))}`).join(" · ");
      const what = a.type === "created" ? "Lead created" : ch || "Note";
      return `<li><span class="fu-date">${esc(String(a.at).slice(0, 16).replace("T", " "))}</span> ${what}${a.note ? ` — <em>${esc(a.note)}</em>` : ""}</li>`;
    }).join("")}</ul></div>`;
  }

  function leadChoices(r, title) {
    addCard(`<div class="card-head"><span class="card-title">${title}</span><span class="badge warn">Your choice</span></div>
      <ul class="pitch">${(r.leads || []).map((l) => `<li><strong>${esc(l.lead_id)}</strong> · ${esc(l.client_name)} · ${esc(l.product)}${esc(leadAmount(l))} · ${esc(fmtDate(l.follow_up_date))}</li>`).join("")}</ul>`);
  }

  function draftCard(r) {
    if (r.error) { addCard(`<div class="card-title">Lead not prepared</div><div class="meta">${esc(r.error)}</div>`); return; }
    if (r.status === "existing_lead_found") { leadChoices(r, "Client already has an open lead: update it or create new?"); return; }
    if (r.status === "choose_lead") { leadChoices(r, "Which lead?"); return; }
    if (r.kind === "update") {
      const rows = Object.entries(r.changes || {}).map(([k, [o, n]]) =>
        `<tr><td>${esc(fieldLabel[k] || k)}</td><td>${esc(fmtVal(k, o))}</td><td><strong>${esc(fmtVal(k, n))}</strong></td></tr>`).join("");
      addCard(`<div class="card-head"><span class="card-title">Update ${esc(r.lead_id)} · ${esc(r.lead.client_name)}</span><span class="badge warn" data-state>Awaiting your “yes”</span></div>
        <div class="meta">${esc(r.lead.product)}${esc(leadAmount(r.lead))}</div>
        ${rows ? `<div class="tbl"><table><thead><tr><th>Field</th><th>Was</th><th>Now</th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}
        ${r.note ? `<div><div class="lbl">Follow-up note</div><div>${esc(r.note)}</div></div>` : ""}
        <div class="meta">Draft ${esc(r.draft_id)} · nothing is saved until you confirm by voice</div>`);
    } else {
      addCard(`<div class="card-head"><span class="card-title">New lead</span><span class="badge warn" data-state>Awaiting your “yes”</span></div>
        ${leadFields(r.lead)}<div class="meta">Draft ${esc(r.draft_id)} · nothing is saved until you confirm by voice</div>`);
    }
    draftCards[r.draft_id] = cards.firstElementChild;
  }

  function savedCard(r) {
    if (r.error) { addCard(`<div class="card-title">Lead not saved</div><div class="meta">${esc(r.error)}</div>`); return; }
    const card = draftCards[r.draft_id];
    const verb = r.kind === "update" ? "Updated" : "Saved";
    if (card) {   // turn the pending draft into the saved record
      const b = card.querySelector("[data-state]");
      b.className = "badge official"; b.textContent = `${verb} · ${r.lead_id}`;
      const metas = card.querySelectorAll(".meta"); metas[metas.length - 1].textContent = `${verb} in ${r.store} at ${new Date().toLocaleTimeString("en-IN")}`;
      card.insertAdjacentHTML("beforeend", activityList(r.lead));
      delete draftCards[r.draft_id];
    } else {
      addCard(`<div class="card-head"><span class="card-title">Lead ${verb.toLowerCase()}</span><span class="badge official">${esc(r.lead_id)}</span></div>
        ${leadFields(r.lead)}${activityList(r.lead)}<div class="meta">${verb} in ${esc(r.store)}</div>`);
    }
    renderFollowups(r.upcoming, r.store);
  }

  function leadHistoryCard(r) {
    if (r.error) { addCard(`<div class="card-title">Lead history</div><div class="meta">${esc(r.error)}</div>`); return; }
    (r.leads || []).slice(0, 2).forEach((l) => addCard(
      `<div class="card-head"><span class="card-title">${esc(l.client_name)} · ${esc(l.product)}</span><span class="badge ${l.status === "open" ? "warn" : "official"}">${esc(l.lead_id)} · ${esc(l.status || "open")}</span></div>
       ${leadFields(l)}${activityList(l)}`));
  }

  loadFollowups();

  // ---------- audio ----------
  async function startAudio() {
    playerCtx = new AudioContext({ sampleRate: 24000 });
    await playerCtx.audioWorklet.addModule("/static/pcm-player.js");
    player = new AudioWorkletNode(playerCtx, "pcm-player", { outputChannelCount: [2] });
    player.connect(playerCtx.destination);
    player.port.onmessage = (e) => {
      agentPlaying = !!e.data;
      lat.lastPlayAt = performance.now();
      micBtn.classList.toggle("speaking", agentPlaying);
      if (!agentPlaying && endAfterReply.turnDone) finishVoiceEnd();
    };

    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    micCtx = new AudioContext({ sampleRate: 16000 });
    await micCtx.audioWorklet.addModule("/static/pcm-recorder.js");
    const src = micCtx.createMediaStreamSource(micStream);
    const rec = new AudioWorkletNode(micCtx, "pcm-recorder");
    const mute = micCtx.createGain(); mute.gain.value = 0;
    src.connect(rec); rec.connect(mute); mute.connect(micCtx.destination);
    rec.port.onmessage = (e) => {
      if (!ws || ws.readyState !== 1) return;
      const voiced = onMicFrame(e.data);
      ws.send(gate.on && !voiced ? new ArrayBuffer(e.data.byteLength) : e.data);
    };
  }

  function stopAudio() {
    micStream?.getTracks().forEach((t) => t.stop());
    micCtx?.close(); playerCtx?.close();
    micStream = micCtx = playerCtx = player = null;
    micBtn.classList.remove("speaking");
  }

  // ---------- connection ----------
  function connect() {
    return new Promise((resolve, reject) => {
      ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws?code=" + encodeURIComponent(accessCode()));
      ws.binaryType = "arraybuffer";
      ws.onopen = () => { retries = 0; resolve(); };
      ws.onerror = () => reject(new Error("Could not connect to the server."));
      ws.onclose = (e) => {
        if (e.code === 4401) {  // wrong or missing access code
          localStorage.removeItem("rmSahayakCode");
          stop("Wrong access code. Tap the mic to enter it again.");
          return;
        }
        if (!live) return;
        // Network blip: reconnect automatically (mic keeps running), give up after 3 tries.
        if (retries < 3) {
          retries += 1;
          setStatus("Reconnecting…", "idle");
          setTimeout(() => connect().then(() => setStatus("Live", "live")).catch(() => {}), 800 * retries); // a failed attempt fires onclose again
        } else {
          stop("Connection lost. Check your internet and tap to start again.");
        }
      };
      ws.onmessage = (e) => {
        if (typeof e.data !== "string") { onAgentAudio(); player?.port.postMessage(e.data, [e.data]); return; }
        const m = JSON.parse(e.data);
        if (m.type !== "reconnecting" && statusEl.textContent === "Reconnecting…") setStatus("Live", "live");
        if (m.type === "reconnecting") setStatus("Reconnecting…", "idle");
        else if (m.type === "transcript") { if (m.role === "user") onUserHeard(); onTranscript(m.role, m.text, m.final); }
        else if (m.type === "interrupted") {
          player?.port.postMessage("clear"); bubbles.agent = null;
          newTurn(false); // time the reply to the interruption (counts once the RM's words are transcribed)
        }
        else if (m.type === "turn_complete") {
          bubbles.agent = null; bubbles.user = null;
          if (endAfterReply.requested) { endAfterReply.turnDone = true; if (!agentPlaying) finishVoiceEnd(); }
        }
        else if (m.type === "tool_call") {
          const a = m.args || {};
          toolStarted[m.name] = { at: performance.now(), line: null };
          if (m.name === "end_session") {
            endAfterReply.requested = true;
            endAfterReply.timer = setTimeout(finishVoiceEnd, 12000); // safety net if no goodbye arrives
          }
          toolStarted[m.name].line = addLine("tool", m.name === "get_rate_card" ? `Rate Card API: “${[a.product, a.customer_segment, a.tenure_or_amount].filter(Boolean).join(", ")}”…`
            : m.name === "search_bob_products" ? `Searching BoB pages: “${a.query || ""}”`
            : m.name === "calculate_emi" ? "Calculating EMI…"
            : m.name === "compare_with_competitors" ? `Comparing “${a.competitor_product || a.product || ""}” with ${a.banks || "SBI, HDFC, ICICI, Axis, PNB"} (live web)…`
            : m.name === "lookup_competitor" ? `Looking up ${a.bank || "bank"}: “${a.question || ""}” (live web)…`
            : m.name === "create_lead" ? `Preparing lead for ${a.client_name || "client"}…`
            : m.name === "update_lead" ? `Preparing update for ${a.client_name || a.lead_id || "lead"}…`
            : m.name === "confirm_lead" ? "Saving…"
            : m.name === "get_lead" ? `Opening ${a.client_name || a.lead_id || "lead"}'s history…`
            : m.name === "list_upcoming_followups" ? "Checking follow-ups…"
            : m.name === "end_session" ? "Ending session…"
            : `Running ${m.name}…`);
        } else if (m.type === "tool_result") {
          const t = toolStarted[m.name];
          if (t) {
            const took = Math.round(performance.now() - t.at);
            t.line.textContent += ` (${fmtMs(took)})`; delete toolStarted[m.name];
            // bank-system time for this turn, shown next to the voice latency
            lat.lookupMs = (lat.lookupMs || 0) + took;
            const tag = (lat.firstText || "") + ` · lookup ${fmtMs(lat.lookupMs)}`;
            if (lat.turnBubble) lat.turnBubble.dataset.latency = tag.replace(/^ · /, ""); else if (lat.pending) lat.pending = tag.replace(/^ · /, "");
          }
          if (m.name === "get_rate_card") rateCard(m.result || {});
          else if (m.name === "search_bob_products") searchCard(m.result || {});
          else if (m.name === "calculate_emi") emiCard(m.result || {});
          else if (m.name === "compare_with_competitors") compareCard(m.result || {});
          else if (m.name === "lookup_competitor") lookupCard(m.result || {});
          else if (m.name === "create_lead") draftCard(m.result || {});
          else if (m.name === "update_lead") draftCard(m.result || {});
          else if (m.name === "confirm_lead") savedCard(m.result || {});
          else if (m.name === "get_lead") leadHistoryCard(m.result || {});
          else if (m.name === "list_upcoming_followups") renderFollowups((m.result || {}).followups, (m.result || {}).store);
        } else if (m.type === "error") { addLine("tool", "Error: " + m.message); setStatus("Error", "error"); }
      };
    });
  }

  async function start() {
    try {
      if (!(await ensureAccessCode())) { stop("An access code is needed. Tap the mic to enter it."); return; }
      setStatus("Connecting…", "idle");
      await connect();
      await startAudio();
      live = true;
      micBtn.setAttribute("aria-pressed", "true");
      micBtn.setAttribute("aria-label", "Stop conversation");
      hint.textContent = "Listening. Use earphones so RM-Sahayak doesn't hear itself.";
      setStatus("Live", "live");
    } catch (err) {
      stop(err.name === "NotAllowedError" ? "Microphone blocked. Allow mic access in the browser and try again." : String(err.message || err));
    }
  }

  function stop(msg) {
    live = false;
    if (ws) ws.onclose = null;
    try { ws?.close(); } catch (_) {}
    ws = null;
    stopAudio();
    micBtn.setAttribute("aria-pressed", "false");
    micBtn.setAttribute("aria-label", "Start conversation");
    hint.textContent = msg || "Tap to start. Then just talk, and interrupt any time.";
    setStatus(msg ? "Offline" : "Ready", msg ? "idle" : "ready");
  }

  micBtn.addEventListener("click", () => (live ? stop() : start()));

  textForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = textInput.value.trim();
    if (!text) return;
    if (!live) await start();
    if (ws && ws.readyState === 1) {
      ws.send(JSON.stringify({ type: "text", text }));
      lat.lastVoiceAt = performance.now(); newTurn(true); // typed question: time from send
      addLine("user", text);
      textInput.value = "";
    }
  });
})();
