(() => {
  "use strict";

  let STATE = null;
  let ACTIVE_TAB = "overview";
  let SELECTED_STAGE_ID = null;
  let BUSY = false;

  const FILTERS = {
    inboxStatus: "unreviewed",
    contraStatus: "open",
    contraSeverity: "ALL",
    contraLine: "ALL",
    contraQuery: "",
    mergeStatus: "pending",
    mergeQuery: "",
    researchSub: "queue",
    researchTier: "ALL",
    dnaFilter: "all",
    dnaQuery: "",
    healthLogQuery: "",
  };

  const EXPANDED_MERGES = new Set();
  const MERGE_SUBTABS = {};
  let PERSON_MODAL_HISTORY = [];

  let CURRENT_PROMPT = { text: "", cli: "" };
  let CURRENT_READER_TEXT = "";

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function humanizeAttr(str) {
    if (!str) return "Details";
    return String(str)
      .replace(/_/g, " ")
      .replace(/\bdob\b/gi, "Birth Date")
      .replace(/\bdod\b/gi, "Death Date")
      .replace(/\b\w/g, (m) => m.toUpperCase());
  }

  function basename(p) {
    if (!p) return "";
    const parts = String(p).split("/");
    return parts[parts.length - 1] || p;
  }

  function formatTimestamp(iso) {
    if (!iso) return "Not yet";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  }

  function showToast(msg, kind = "default") {
    const host = document.getElementById("toastHost");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    host.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.25s ease";
      setTimeout(() => el.remove(), 260);
    }, 3400);
  }

  async function copyText(text, label = "Copied to clipboard") {
    try {
      await navigator.clipboard.writeText(text);
      showToast(label, "ok");
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      showToast(label, "ok");
    }
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.remove("hidden");
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.add("hidden");
  }

  function openPromptModal(title, sub, promptText, cliCommand = "") {
    CURRENT_PROMPT = { text: promptText || "", cli: cliCommand || "" };
    document.getElementById("promptModalTitle").textContent = title || "Ready-to-Paste Antigravity Prompt";
    document.getElementById("promptModalSub").textContent =
      sub || "Paste this into Antigravity chat to run this AI-assisted step.";
    document.getElementById("promptModalText").textContent = CURRENT_PROMPT.text;
    const cliWrap = document.getElementById("promptCliWrap");
    if (CURRENT_PROMPT.cli) {
      document.getElementById("promptModalCli").textContent = CURRENT_PROMPT.cli;
      cliWrap.classList.remove("hidden");
    } else {
      cliWrap.classList.add("hidden");
    }
    openModal("promptModal");
  }

  function renderMd(md) {
    const html = typeof window.renderMarkdown === "function" ? window.renderMarkdown(md) : esc(md);
    return `<div class="md-body">${html}</div>`;
  }

  function openReaderModal(title, subtitle, bodyText) {
    CURRENT_READER_TEXT = bodyText || "";
    document.getElementById("readerModalTitle").textContent = title || "Document";
    document.getElementById("readerModalSub").textContent = subtitle || "";
    const bodyEl = document.getElementById("readerModalBody");
    bodyEl.innerHTML = renderMd(CURRENT_READER_TEXT);
    bodyEl.scrollTop = 0;
    openModal("readerModal");
  }

  function openLightbox(src, caption) {
    document.getElementById("lightboxImg").src = src;
    document.getElementById("lightboxCaption").textContent = caption || "Source Preview";
    openModal("lightboxModal");
  }

  function showConsole(title, body, status = "working") {
    const drawer = document.getElementById("consoleDrawer");
    const spinner = document.getElementById("consoleSpinner");
    const badge = document.getElementById("consoleBadge");
    document.getElementById("consoleTitle").textContent = title;
    document.getElementById("consoleBody").textContent = body;
    drawer.classList.remove("hidden");
    if (status === "working") {
      spinner.classList.remove("hidden");
      badge.className = "pill warn";
      badge.textContent = "Running…";
    } else if (status === "ok") {
      spinner.classList.add("hidden");
      badge.className = "pill ok";
      badge.textContent = "Completed";
    } else {
      spinner.classList.add("hidden");
      badge.className = "pill bad";
      badge.textContent = "Attention Needed";
    }
  }

  async function runLiveApi(endpoint, payload, title, triggerBtn = null) {
    if (BUSY) {
      showToast("Another operation is currently running. Please wait.", "default");
      return null;
    }
    BUSY = true;
    const origLabel = triggerBtn ? triggerBtn.innerHTML : null;
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.innerHTML = `<span class="spinner" style="width:13px;height:13px;border-width:2px"></span> Running…`;
    }
    showConsole(title, "Starting operation… please wait.", "working");
    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload || {}),
      });
      const data = await res.json();
      if (data.state) {
        STATE = data.state;
        updateChrome();
        render();
      }
      const ok = res.ok && data.ok !== false && !data.error;
      const out = data.output || data.error || JSON.stringify(data, null, 2);
      showConsole(title, out, ok ? "ok" : "bad");
      showToast(ok ? `${title} completed` : `${title} reported issues`, ok ? "ok" : "bad");
      return data;
    } catch (err) {
      showConsole(title, String(err), "bad");
      showToast(`Failed: ${err.message || err}`, "bad");
      return null;
    } finally {
      BUSY = false;
      if (triggerBtn && triggerBtn.isConnected && origLabel !== null) {
        triggerBtn.disabled = false;
        triggerBtn.innerHTML = origLabel;
      }
    }
  }

  async function postDecision(payload, successMsg = "Decision saved & synced") {
    try {
      const res = await fetch("/api/decision", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        showToast("Error: " + (data.error || "failed to save decision"), "bad");
        return;
      }
      STATE = data.state;
      updateChrome();
      render();
      showToast(successMsg, "ok");
    } catch (err) {
      showToast("Network error saving decision", "bad");
    }
  }

  async function queueResearch(ticketId, notes = "") {
    try {
      const res = await fetch("/api/research-request", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ticket_id: ticketId, notes }),
      });
      const data = await res.json();
      if (data.state) {
        STATE = data.state;
        updateChrome();
        render();
      }
      const prompt = data.prompt || `Run gw-research-sprint on ticket ${ticketId}`;
      openPromptModal(
        `Queued Research Ticket ${ticketId}`,
        "This ticket is logged in 04_audit/research_requests.jsonl. Paste this prompt into Antigravity to start investigating:",
        prompt
      );
      showToast(`Queued ${ticketId} for research`, "ok");
    } catch (err) {
      showToast("Could not queue research request", "bad");
    }
  }

  function resolveSource(sc) {
    const shortHash = sc && sc.sha256 ? String(sc.sha256).slice(0, 12) : "";
    const reg = shortHash ? (STATE.source_by_hash || {})[shortHash] : null;
    const path = (reg && reg.path) || (sc && sc.source_path) || "";
    const archiveStatus = (sc && sc.archive_status) || (reg && reg.status) || "present";
    const thumb =
      (shortHash && (STATE.thumb_by_hash || {})[shortHash]) ||
      (STATE.thumb_by_source || {})[path] ||
      (sc && (STATE.thumb_by_source || {})[sc.source_path]) ||
      null;
    return { path, shortHash, archiveStatus, thumb };
  }

  function getPeopleMap() {
    const map = {};
    for (const p of STATE.people || []) {
      if (p.id) map[p.id] = p;
    }
    return map;
  }

  function cleanField(v) {
    const s = String(v == null ? "" : v).trim();
    return !s || s.toLowerCase() === "null" || s.toLowerCase() === "none" ? "" : s;
  }

  function parseYearInt(v) {
    const s = cleanField(v);
    if (!s) return null;
    const m = s.match(/\b(1[0-9]{3}|20[0-9]{2})\b/);
    return m ? Number(m[1]) : null;
  }

  function formatLifespan(p) {
    const b = cleanField(p && p.birth_year);
    const d = cleanField(p && p.death_year);
    if (b && d) return `${b} – ${d}`;
    if (b) return `b. ${b}`;
    if (d) return `d. ${d}`;
    return "Dates unknown";
  }

  function formatSex(sex) {
    const s = cleanField(sex).toUpperCase();
    if (s === "F") return "Female";
    if (s === "M") return "Male";
    return "Unknown";
  }

  function extractBioSummary(bioMarkdown) {
    const md = String(bioMarkdown || "").trim();
    if (!md) return "";
    const bioMatch = md.match(/##\s*Biographical Summary\s*\n+([\s\S]*?)(?=\n##\s|$)/i);
    if (bioMatch && bioMatch[1].trim()) {
      return bioMatch[1].trim();
    }
    const stripped = md
      .replace(/^#[^\n]*\n+/, "")
      .replace(/^(?:-\s+\*\*[^\n]*\n)+/, "")
      .trim();
    const firstPara = stripped.split(/\n\s*\n/)[0] || "";
    if (firstPara && !firstPara.startsWith("#") && !firstPara.startsWith("|")) {
      return firstPara.trim();
    }
    return "";
  }

  function normalizeSearchName(name) {
    return String(name || "")
      .replace(/\([^)]*\)/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function getPersonContext(personId, peopleMap, excludeMergePairId = null) {
    const p = peopleMap[personId] || { id: personId, name: personId };
    const aliases = Array.isArray(p.aliases) ? p.aliases.filter(Boolean) : [];
    const bioSummary = extractBioSummary(p.bio_markdown);

    const parents = [];
    const parentIds = new Set();
    const spouses = [];
    const spouseIds = new Set();
    const siblings = [];
    const siblingIds = new Set();

    for (const fam of STATE.families || []) {
      const hId = cleanField(fam.husband_id);
      const wId = cleanField(fam.wife_id);
      const children = Array.isArray(fam.children) ? fam.children : [];
      const isChildHere = children.some((ch) => ch && ch.person_id === personId);

      if (isChildHere) {
        if (hId && !parentIds.has(hId)) {
          parentIds.add(hId);
          parents.push({ id: hId, name: (peopleMap[hId] && peopleMap[hId].name) || fam.husband_name || hId, role: "Father", famId: fam.id });
        } else if (!hId && cleanField(fam.husband_name)) {
          parents.push({ id: "", name: fam.husband_name, role: "Father", famId: fam.id });
        }
        if (wId && !parentIds.has(wId)) {
          parentIds.add(wId);
          parents.push({ id: wId, name: (peopleMap[wId] && peopleMap[wId].name) || fam.wife_name || wId, role: "Mother", famId: fam.id });
        } else if (!wId && cleanField(fam.wife_name)) {
          parents.push({ id: "", name: fam.wife_name, role: "Mother", famId: fam.id });
        }
        for (const ch of children) {
          if (ch && ch.person_id && ch.person_id !== personId && !siblingIds.has(ch.person_id)) {
            siblingIds.add(ch.person_id);
            siblings.push({
              id: ch.person_id,
              name: (peopleMap[ch.person_id] && peopleMap[ch.person_id].name) || ch.name || ch.person_id,
            });
          }
        }
      }

      if (hId === personId || wId === personId) {
        const spId = hId === personId ? wId : hId;
        const spName = hId === personId
          ? ((peopleMap[wId] && peopleMap[wId].name) || fam.wife_name || wId || "Unknown spouse")
          : ((peopleMap[hId] && peopleMap[hId].name) || fam.husband_name || hId || "Unknown spouse");
        if (spId) spouseIds.add(spId);
        spouses.push({
          id: spId,
          name: spName,
          famId: fam.id,
          marriage_date: cleanField(fam.marriage_date),
          marriage_place: cleanField(fam.marriage_place),
          children: children.map((ch) => ({
            id: ch.person_id || "",
            name: (ch.person_id && peopleMap[ch.person_id] && peopleMap[ch.person_id].name) || ch.name || ch.person_id || "",
          })),
        });
      }
    }

    const otherLinks = [];
    for (const lk of STATE.links || []) {
      if (lk.from_id !== personId && lk.to_id !== personId) continue;
      const otherId = lk.from_id === personId ? lk.to_id : lk.from_id;
      const otherName = (peopleMap[otherId] && peopleMap[otherId].name) || (lk.from_id === personId ? lk.to_name : lk.from_name) || otherId;
      if (lk.rel_type === "possible_same_as" && excludeMergePairId && otherId === excludeMergePairId) {
        continue;
      }
      if (lk.rel_type === "spouse_of" && spouseIds.has(otherId)) continue;
      if ((lk.rel_type === "parent_of" && lk.to_id === personId && parentIds.has(otherId)) ||
          (lk.rel_type === "child_of" && lk.from_id === personId && parentIds.has(otherId))) {
        continue;
      }
      otherLinks.push({
        id: lk.id || lk.link_id || "",
        rel_type: lk.rel_type || "related",
        direction: lk.from_id === personId ? "out" : "in",
        otherId,
        otherName,
        confidence: lk.confidence || "",
        notes: lk.notes || "",
      });
    }

    const claims = (STATE.claims || []).filter((c) => c.person_id === personId);
    const claimContraIds = new Set();
    for (const cl of claims) {
      if (cl.contradiction_id) claimContraIds.add(cl.contradiction_id);
      if (Array.isArray(cl.contradiction_ids)) {
        for (const cid of cl.contradiction_ids) claimContraIds.add(cid);
      }
    }

    const cleanName = normalizeSearchName(p.name);
    const cleanNameLower = cleanName.toLowerCase();

    const contradictions = (STATE.contradictions || []).filter((x) => {
      if (x.person_id === personId) return true;
      if (claimContraIds.has(x.id)) return true;
      const hay = `${x.analysis || ""} ${x.rationale || ""}`;
      if (hay.includes(personId)) return true;
      return false;
    });

    const proofArguments = (STATE.proof_arguments || []).filter((pa) => {
      const text = `${pa.title || ""}\n${pa.body || ""}`;
      if (text.includes(personId)) return true;
      if (cleanNameLower.length >= 6 && text.toLowerCase().includes(cleanNameLower)) return true;
      for (const al of aliases) {
        const an = normalizeSearchName(al).toLowerCase();
        if (an.length >= 8 && text.toLowerCase().includes(an)) return true;
      }
      return false;
    });

    const claimIds = new Set(claims.map((c) => c.id));
    const contraIds = new Set(contradictions.map((x) => x.id));
    const researchTickets = (STATE.research_queue || []).filter((t) => {
      if (t.person_id === personId) return true;
      const ref = t.claim_or_contradiction_id || t.target_id || "";
      if (ref && (claimIds.has(ref) || contraIds.has(ref))) return true;
      if (cleanNameLower.length >= 6 && String(t.subject || "").toLowerCase().includes(cleanNameLower)) return true;
      return false;
    });

    const allChildren = [];
    const childSeen = new Set();
    for (const sp of spouses) {
      for (const ch of sp.children || []) {
        const k = ch.id || ch.name;
        if (k && !childSeen.has(k)) {
          childSeen.add(k);
          allChildren.push(ch);
        }
      }
    }

    return {
      person: p,
      aliases,
      bioSummary,
      parents,
      spouses,
      children: allChildren,
      siblings,
      otherLinks,
      claims,
      contradictions,
      proofArguments,
      researchTickets,
    };
  }

  function renderSourceEntryHtml(sc, opts = {}) {
    const { path, shortHash, archiveStatus, thumb } = resolveSource(sc);
    const statusBadge =
      archiveStatus === "missing_from_sources"
        ? ` <span class="pill bad">Missing from sources/ (cached)</span>`
        : archiveStatus === "source_modified_reverify"
        ? ` <span class="pill warn">Modified — re-verify</span>`
        : "";
    const title = basename(path) || "Source";
    const transcriptBtn = shortHash
      ? `<button type="button" class="btn btn-xs btn-subtle" data-open-extraction="${esc(shortHash)}" data-source-title="${esc(title)}">Read Full Transcript</button>`
      : "";
    return `
      <div class="source-entry">
        <div class="source-entry-head">
          <div class="source-entry-meta">
            <strong title="${esc(path)}">${esc(title)}</strong>
            ${sc.source_class ? `<span class="pill neutral" style="margin-left:0.35rem">${esc(sc.source_class)}</span>` : ""}
            ${sc.locator ? `<span class="muted"> · ${esc(sc.locator)}</span>` : ""}
            ${statusBadge}
          </div>
          ${transcriptBtn}
        </div>
        ${sc.quote ? `<blockquote class="source-quote">"${esc(sc.quote)}"</blockquote>` : ""}
        ${
          thumb
            ? `<img class="thumb-preview ${opts.compact ? "thumb-sm" : ""}" src="/thumb/${encodeURIComponent(thumb)}" data-zoom-src="/thumb/${encodeURIComponent(thumb)}" data-zoom-caption="${esc(title)}" alt="Evidence scan" />`
            : ""
        }
      </div>
    `;
  }

  function renderPersonChip(id, name, extra = "") {
    if (id) {
      return `<button type="button" class="person-chip" data-inspect-person="${esc(id)}" title="Inspect ${esc(name)} (${esc(id)})">${esc(name)} <span class="chip-id">${esc(id)}</span>${extra ? ` <span class="chip-extra">${esc(extra)}</span>` : ""}</button>`;
    }
    return `<span class="person-chip static">${esc(name)}${extra ? ` <span class="chip-extra">${esc(extra)}</span>` : ""}</span>`;
  }

  async function openSourceExtraction(shortHash, fallbackTitle = "Source Transcript") {
    try {
      const res = await fetch(`/api/extraction/${encodeURIComponent(shortHash)}`, { cache: "no-store" });
      const data = await res.json();
      if (!data.exists) {
        showToast("No cached transcription found for this source.", "default");
        return;
      }
      const title = basename(data.source_path) || fallbackTitle;
      const metaParts = [];
      if (data.source_layer || data.info_layer) {
        metaParts.push([data.source_layer, data.info_layer].filter(Boolean).join(" / "));
      }
      if (data.creation_date) metaParts.push(`Dated ${data.creation_date}`);
      if (data.informant) metaParts.push(`Informant: ${data.informant}`);

      const headerMd = [];
      if (data.citation) headerMd.push(`> **Evidence Explained Citation:** ${data.citation}`);
      if (data.source_path) headerMd.push(`**Archive Path:** \`${data.source_path}\``);
      const fullMd = [...headerMd, data.markdown || ""].filter(Boolean).join("\n\n");

      CURRENT_READER_TEXT = fullMd;
      document.getElementById("readerModalTitle").textContent = title;
      document.getElementById("readerModalSub").textContent = metaParts.join(" · ") || "Cached verbatim transcription & atomic assertions";
      const bodyEl = document.getElementById("readerModalBody");
      const thumbHtml = data.thumb
        ? `<div class="reader-thumb-bar"><img class="thumb-preview" src="/thumb/${encodeURIComponent(data.thumb)}" data-zoom-src="/thumb/${encodeURIComponent(data.thumb)}" data-zoom-caption="${esc(title)}" alt="Source scan preview" /><div class="muted-sm">Click image to enlarge scan</div></div>`
        : "";
      bodyEl.innerHTML = `${thumbHtml}${renderMd(fullMd)}`;
      bodyEl.scrollTop = 0;
      openModal("readerModal");
    } catch {
      showToast("Could not load source transcription", "bad");
    }
  }

  function openProofArgumentModal(paId) {
    const pa = (STATE.proof_arguments || []).find((x) => x.id === paId);
    if (!pa) return;
    openReaderModal(pa.title || pa.id, `Proof Argument · ${pa.id}`, pa.body || "");
  }

  function renderPersonDossierHtml(ctx) {
    const p = ctx.person;
    const claimsHtml = ctx.claims.length
      ? ctx.claims
          .map((c) => {
            const sc = Number(c.score || 0);
            const barColor = sc >= 80 ? "var(--ok)" : sc >= 65 ? "var(--accent)" : sc >= 40 ? "var(--warn)" : "var(--bad)";
            const evHtml = (c.evidence || []).map((ev) => renderSourceEntryHtml(ev, { compact: true })).join("");
            return `
              <div class="dossier-claim">
                <div class="dossier-claim-head">
                  <div class="card-title-group">
                    <span class="pill ${sc >= 80 ? "ok" : sc >= 65 ? "neutral" : sc >= 40 ? "warn" : "bad"}">${esc(c.tier || "UNSCORED")} · ${sc}</span>
                    <strong>${esc(humanizeAttr(c.claim_type || "claim"))}</strong>
                    ${c.value ? `<span class="muted">(${esc(c.value)})</span>` : ""}
                  </div>
                  <span class="score-meter"><span style="width:${Math.max(0, Math.min(100, sc))}%;background:${barColor}"></span></span>
                </div>
                ${c.assertion ? `<p class="dossier-claim-text">${esc(c.assertion)}</p>` : ""}
                ${c.weaknesses ? `<div class="callout-box warn" style="margin:0.45rem 0"><strong>Weaknesses:</strong> ${esc(c.weaknesses)}</div>` : ""}
                ${c.recommended_action ? `<p class="muted-sm" style="margin:0.3rem 0"><strong>Recommended next step:</strong> ${esc(c.recommended_action)}</p>` : ""}
                ${evHtml ? `<div class="dossier-sources">${evHtml}</div>` : ""}
              </div>
            `;
          })
          .join("")
      : `<p class="muted-sm">No standalone formal GPS claims recorded on this individual.</p>`;

    const contrasHtml = ctx.contradictions.length
      ? ctx.contradictions
          .map((x) => renderCompactContradictionCard(x))
          .join("")
      : `<p class="muted-sm">No contradictions linked to this individual.</p>`;

    const paHtml = ctx.proofArguments.length
      ? `<div class="dossier-chip-row">${ctx.proofArguments
          .map(
            (pa) =>
              `<button type="button" class="btn btn-sm btn-subtle" data-read-pa="${esc(pa.id)}">Read ${esc(pa.id)}: ${esc(pa.title || "Proof Argument")}</button>`
          )
          .join("")}</div>`
      : "";

    const parentsHtml = ctx.parents.length
      ? ctx.parents.map((pr) => renderPersonChip(pr.id, pr.name, pr.role)).join("")
      : `<span class="muted-sm">None recorded</span>`;

    const spousesHtml = ctx.spouses.length
      ? ctx.spouses
          .map((sp) => {
            const mInfo = [sp.marriage_date, sp.marriage_place].filter(Boolean).join(", ");
            const kidsHtml = sp.children.length
              ? `<div class="kinship-subrow"><span class="kinship-sublabel">Children:</span> ${sp.children.map((ch) => renderPersonChip(ch.id, ch.name)).join("")}</div>`
              : "";
            return `
              <div class="kinship-family-block">
                <div class="kinship-row-inline">
                  ${renderPersonChip(sp.id, sp.name, mInfo ? `m. ${mInfo}` : "Spouse")}
                </div>
                ${kidsHtml}
              </div>
            `;
          })
          .join("")
      : `<span class="muted-sm">None recorded</span>`;

    const siblingsHtml = ctx.siblings.length
      ? ctx.siblings.map((sb) => renderPersonChip(sb.id, sb.name)).join("")
      : "";

    const otherLinksHtml = ctx.otherLinks.length
      ? `<ul class="detail-list" style="margin-top:0.35rem">${ctx.otherLinks
          .map(
            (lk) =>
              `<li><span class="pill neutral">${esc(humanizeAttr(lk.rel_type))}</span> ${renderPersonChip(lk.otherId, lk.otherName)}${lk.notes ? ` — <span class="muted">${esc(lk.notes)}</span>` : ""}</li>`
          )
          .join("")}</ul>`
      : "";

    return `
      <div class="dossier-section">
        <div class="dossier-vitals-grid">
          <div class="dossier-vital-item">
            <span class="dossier-vital-label">Lifespan</span>
            <strong>${esc(formatLifespan(p))}</strong>
          </div>
          <div class="dossier-vital-item">
            <span class="dossier-vital-label">Sex</span>
            <strong>${esc(formatSex(p.sex))}</strong>
          </div>
          <div class="dossier-vital-item">
            <span class="dossier-vital-label">Lineage Branch</span>
            <strong>${esc(cleanField(p.lineage_branch) ? humanizeAttr(p.lineage_branch) : "Unspecified")}</strong>
          </div>
          <div class="dossier-vital-item">
            <span class="dossier-vital-label">Direct Ancestor</span>
            <strong>${p.direct_ancestor ? "Yes" : "No"}</strong>
          </div>
        </div>
        ${
          ctx.aliases.length
            ? `<div class="alias-row" style="margin-top:0.75rem"><span class="alias-label">Also known as:</span> ${ctx.aliases.map((a) => `<span class="alias-pill">${esc(a)}</span>`).join("")}</div>`
            : ""
        }
      </div>

      ${
        ctx.bioSummary
          ? `<div class="dossier-section">
              <h4 class="dossier-heading">Biographical Summary</h4>
              <div class="dossier-bio">${renderMd(ctx.bioSummary)}</div>
            </div>`
          : ""
      }

      <div class="dossier-section">
        <h4 class="dossier-heading">Family &amp; Kinship Connections</h4>
        <div class="kinship-grid">
          <div>
            <div class="kinship-group-label">Parents</div>
            <div class="dossier-chip-row">${parentsHtml}</div>
          </div>
          <div>
            <div class="kinship-group-label">Spouse(s) &amp; Children</div>
            ${spousesHtml}
          </div>
        </div>
        ${
          siblingsHtml
            ? `<div style="margin-top:0.7rem"><div class="kinship-group-label">Siblings (Same Natal Family)</div><div class="dossier-chip-row">${siblingsHtml}</div></div>`
            : ""
        }
        ${
          otherLinksHtml
            ? `<div style="margin-top:0.7rem"><div class="kinship-group-label">Other Ledger Links</div>${otherLinksHtml}</div>`
            : ""
        }
      </div>

      <div class="dossier-section">
        <h4 class="dossier-heading">GPS-Scored Claims &amp; Cited Sources (${ctx.claims.length})</h4>
        ${claimsHtml}
      </div>

      <div class="dossier-section">
        <h4 class="dossier-heading">Linked Contradictions (${ctx.contradictions.length})</h4>
        ${contrasHtml}
      </div>

      ${
        paHtml
          ? `<div class="dossier-section">
              <h4 class="dossier-heading">Related Proof Arguments (${ctx.proofArguments.length})</h4>
              ${paHtml}
            </div>`
          : ""
      }

      ${
        p.bio_markdown
          ? `<details class="dossier-raw-details"><summary>View complete profile markdown</summary><div class="callout-box" style="margin-top:0.5rem">${renderMd(p.bio_markdown)}</div></details>`
          : ""
      }
    `;
  }

  function renderCompactContradictionCard(x, opts = {}) {
    const sides = x.sides || [];
    const sidesHtml = sides
      .map((s, idx) => {
        const srcsHtml = (s.sources || []).map((sc) => renderSourceEntryHtml(sc, { compact: true })).join("");
        return `
          <div class="evidence-side">
            <div class="evidence-side-head">
              <span class="evidence-side-label">Side ${idx + 1}</span>
              <span class="muted-sm" style="margin:0">${(s.sources || []).length} source(s)</span>
            </div>
            <div class="evidence-value">${esc(s.value || "(Unspecified)")}</div>
            ${srcsHtml}
          </div>
        `;
      })
      .join("");

    return `
      <div class="inline-conflict-card">
        <div class="card-head">
          <div class="card-title-group">
            <span class="pill ${esc(x.severity)}">${esc(x.severity)}</span>
            <span class="pill ${esc(x.status)}">${esc(x.status)}</span>
            ${x.human_locked ? `<span class="pill locked">Locked</span>` : ""}
            <strong>${esc(x.id)} · ${esc(x.subject || "")}</strong>
            <span class="muted">— ${esc(humanizeAttr(x.attribute))}</span>
          </div>
          ${opts.ownerBadge ? `<span class="pill neutral">${esc(opts.ownerBadge)}</span>` : ""}
        </div>
        ${
          x.accepted_value
            ? `<div class="callout-box ${x.status === "resolved" ? "ok" : "warn"}" style="margin:0.55rem 0"><strong>${x.status === "resolved" ? "Resolved Position:" : "Working Assessment:"}</strong> ${esc(x.accepted_value)}${x.rationale ? `<div style="margin-top:0.3rem;color:var(--muted)">${esc(x.rationale)}</div>` : ""}</div>`
            : ""
        }
        ${sidesHtml ? `<div class="split-grid" style="margin:0.55rem 0">${sidesHtml}</div>` : ""}
        ${
          x.analysis
            ? `<details style="margin-top:0.35rem"><summary>Read full forensic notes</summary><div class="callout-box" style="margin-top:0.45rem">${renderMd(x.analysis)}</div></details>`
            : ""
        }
      </div>
    `;
  }

  function openPersonModal(personId, pushHistory = true) {
    if (!STATE) return;
    const peopleMap = getPeopleMap();
    const p = peopleMap[personId];
    if (!p) {
      showToast(`No profile found for ${personId}`, "default");
      return;
    }
    if (pushHistory) {
      if (PERSON_MODAL_HISTORY[PERSON_MODAL_HISTORY.length - 1] !== personId) {
        PERSON_MODAL_HISTORY.push(personId);
      }
    }
    const ctx = getPersonContext(personId, peopleMap);
    const backBtn = document.getElementById("personModalBackBtn");
    backBtn.classList.toggle("hidden", PERSON_MODAL_HISTORY.length <= 1);
    if (PERSON_MODAL_HISTORY.length > 1) {
      const prevId = PERSON_MODAL_HISTORY[PERSON_MODAL_HISTORY.length - 2];
      const prevName = (peopleMap[prevId] && peopleMap[prevId].name) || prevId;
      backBtn.textContent = `← Back to ${prevName}`;
    }

    document.getElementById("personModalIdPill").textContent = p.id;
    const badges = [];
    if (p.direct_ancestor) badges.push(`<span class="pill ok">Direct Ancestor</span>`);
    if (cleanField(p.lineage_branch).toLowerCase().includes("namesake guard")) {
      badges.push(`<span class="pill bad">Namesake Guard</span>`);
    }
    document.getElementById("personModalBadges").innerHTML = badges.join("");
    document.getElementById("personModalTitle").textContent = p.name || p.id;
    document.getElementById("personModalSub").textContent =
      `${formatLifespan(p)} · ${formatSex(p.sex)}${cleanField(p.lineage_branch) ? ` · ${humanizeAttr(p.lineage_branch)}` : ""}`;

    const storyLink = document.getElementById("personModalStoryLink");
    storyLink.classList.toggle("hidden", !(STATE.workflow && STATE.workflow.capabilities && STATE.workflow.capabilities.has_story_site));

    const bodyEl = document.getElementById("personModalBody");
    bodyEl.innerHTML = renderPersonDossierHtml(ctx);
    bodyEl.scrollTop = 0;
    openModal("personModal");
  }

  function switchTab(tab, preset) {
    ACTIVE_TAB = tab;
    if (preset && tab === "contradictions") {
      if (preset.status) FILTERS.contraStatus = preset.status;
      if (preset.severity) FILTERS.contraSeverity = preset.severity;
    }
    if (preset && tab === "inbox" && preset.status) {
      FILTERS.inboxStatus = preset.status;
    }
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === ACTIVE_TAB);
    });
    render();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function setBadge(id, count, tone = "") {
    const el = document.getElementById(id);
    if (!el) return;
    if (!count || count <= 0) {
      el.classList.add("hidden");
      return;
    }
    el.textContent = String(count);
    el.className = `nav-badge ${tone}`.trim();
  }

  function updateChrome() {
    if (!STATE || !STATE.workflow) return;
    const wf = STATE.workflow;
    const c = wf.counts || {};
    const caps = wf.capabilities || {};

    document.getElementById("workspaceTitle").textContent = wf.workspace_title || "Genealogy Workforce";
    document.getElementById("phasePill").textContent = wf.phase_label || "Active";
    document.getElementById("workspaceSubtitle").textContent = wf.workspace_path || "";

    const v = wf.verify || {};
    const vBtn = document.getElementById("verifyPillBtn");
    const vTxt = document.getElementById("verifyPillText");
    if (v.passed) {
      vBtn.className = "status-chip ok";
      vTxt.textContent = v.warnings && v.warnings.length
        ? `Verified · ${v.warnings.length} warn`
        : "Verified · 0 errors";
    } else if (v.returncode === -1) {
      vBtn.className = "status-chip";
      vTxt.textContent = "Not verified yet";
    } else {
      vBtn.className = "status-chip bad";
      vTxt.textContent = `${(v.errors || []).length} Verify Errors`;
    }

    const driveBtn = document.getElementById("driveSyncBtn");
    driveBtn.classList.toggle("hidden", !caps.has_drive_sync);

    const storyLink = document.getElementById("openStoryLink");
    if (caps.has_story_site) {
      storyLink.classList.remove("hidden");
    } else {
      storyLink.classList.add("hidden");
    }

    setBadge("badge-inbox", c.research_sources_unreviewed, c.research_sources_unreviewed > 0 ? "warn" : "");
    setBadge("badge-contradictions", c.contradictions_open, (c.contradictions_by_severity?.CRITICAL || 0) > 0 ? "bad" : "");
    setBadge("badge-merges", c.merges_pending, c.merges_pending > 0 ? "warn" : "");
    setBadge("badge-research", c.research_queue_open, "");
    setBadge("badge-dna", c.dna_matches, "");
    setBadge("badge-health", (v.errors || []).length, "bad");

    if (!SELECTED_STAGE_ID) {
      SELECTED_STAGE_ID = wf.active_stage_id || "ingest";
    }
    if (c.research_sources_unreviewed === 0 && FILTERS.inboxStatus === "unreviewed" && c.research_sources_total > 0) {
      FILTERS.inboxStatus = "all";
    }
    const totalMerges = (STATE.links || []).filter((l) => l.rel_type === "possible_same_as").length;
    if (c.merges_pending === 0 && FILTERS.mergeStatus === "pending" && totalMerges > 0) {
      FILTERS.mergeStatus = "all";
    }
  }

  /* ============================================================
     TAB 1: WORKFLOW HOME
     ============================================================ */
  function renderOverview(root) {
    const wf = STATE.workflow;
    const c = wf.counts;
    const v = wf.verify || {};
    const caps = wf.capabilities || {};

    const pct = Math.max(0, Math.min(100, wf.overall_pct || 0));
    const radius = 38;
    const circ = 2 * Math.PI * radius;
    const dashOffset = circ * (1 - pct / 100);

    const selectedStage = (wf.stages || []).find((s) => s.id === SELECTED_STAGE_ID) || wf.stages[0];

    const stageLabelMap = {
      complete: "Complete",
      attention: "Needs You",
      in_progress: "In Progress",
      ready: "Ready",
      not_started: "Upcoming",
    };

    const stageNodesHtml = (wf.stages || [])
      .map((s) => {
        const isSel = selectedStage && s.id === selectedStage.id;
        const icon = s.status === "complete" ? "✓" : String(s.step);
        return `
          <button type="button" class="stage-node status-${esc(s.status)} ${isSel ? "selected" : ""}" data-select-stage="${esc(s.id)}">
            <div class="stage-top">
              <span class="stage-num">${icon}</span>
              <span class="stage-status-tag">${esc(stageLabelMap[s.status] || s.status)}</span>
            </div>
            <div class="stage-name">${esc(s.short_title)}</div>
            <div class="mini-bar"><div class="mini-bar-fill" style="width:${Number(s.progress_pct || 0)}%"></div></div>
          </button>
        `;
      })
      .join("");

    const stageActionButtons = buildStageActionsHtml(selectedStage, wf);

    const nextActionsHtml = (wf.next_actions || []).length
      ? wf.next_actions
          .map((act) => {
            const catLabels = {
              human: "Your Decision",
              agent: "AI Agent Step",
              cli: "Local Action",
              sync: "Archive Sync",
            };
            const pillClass = act.priority === "high" ? "warn" : act.priority === "medium" ? "ok" : "neutral";
            let primaryBtn = "";
            if (act.action_type === "tab") {
              primaryBtn = `<button type="button" class="btn btn-primary btn-sm" data-goto-tab="${esc(act.tab_target)}" data-preset='${esc(JSON.stringify(act.filter_preset || {}))}'>${esc(act.button_label)}</button>`;
            } else if (act.action_type === "api") {
              const confirmAttr = act.confirm ? ` data-confirm="${esc(act.confirm)}"` : "";
              primaryBtn = `<button type="button" class="btn btn-primary btn-sm" data-run-api="${esc(act.endpoint)}" data-payload='${esc(JSON.stringify(act.payload || {}))}' data-title="${esc(act.title)}"${confirmAttr}>${esc(act.button_label)}</button>`;
            } else if (act.action_type === "prompt") {
              primaryBtn = `<button type="button" class="btn btn-primary btn-sm" data-open-prompt="${esc(act.id)}">${esc(act.button_label)}</button>`;
            }

            let secondaryBtn = "";
            if (act.secondary_api) {
              secondaryBtn = `<button type="button" class="btn btn-subtle btn-sm" data-run-api="${esc(act.secondary_api.endpoint)}" data-payload='${esc(JSON.stringify(act.secondary_api.payload || {}))}' data-title="${esc(act.secondary_api.label)}">${esc(act.secondary_api.label)}</button>`;
            } else if (act.tab_target && act.action_type !== "tab") {
              secondaryBtn = `<button type="button" class="btn btn-subtle btn-sm" data-goto-tab="${esc(act.tab_target)}">Browse Queue</button>`;
            }

            return `
              <article class="action-card priority-${esc(act.priority)}">
                <div class="action-meta">
                  <span class="action-cat">${esc(catLabels[act.category] || act.category)}</span>
                  <span class="pill ${pillClass}">${esc(act.badge)}</span>
                </div>
                <h3 class="action-title">${esc(act.title)}</h3>
                <p class="action-why">${esc(act.why)}</p>
                <div class="action-footer">
                  ${primaryBtn}
                  ${secondaryBtn}
                </div>
              </article>
            `;
          })
          .join("")
      : `<div class="card empty-state"><h3>All Caught Up</h3><p>No urgent actions right now. Sync Google Drive or launch a new research sprint whenever you're ready.</p></div>`;

    const reviewPendingTotal = c.research_sources_unreviewed + c.merges_pending + (c.contradictions_by_severity?.CRITICAL || 0);

    root.innerHTML = `
      <section class="hero-card">
        <div>
          <div class="hero-eyebrow">Where You Are Right Now</div>
          <h2 class="hero-title">${esc(wf.headline)}</h2>
          <p class="hero-sub">${esc(wf.subheadline)}</p>
        </div>
        <div class="progress-ring-wrap">
          <div class="progress-ring">
            <svg width="96" height="96" viewBox="0 0 96 96">
              <circle cx="48" cy="48" r="${radius}" fill="none" stroke="#e8e2d6" stroke-width="8" />
              <circle cx="48" cy="48" r="${radius}" fill="none" stroke="#1e5641" stroke-width="8"
                stroke-linecap="round" stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${dashOffset.toFixed(1)}" />
            </svg>
            <span class="progress-ring-val">${pct}%</span>
          </div>
          <span class="progress-ring-label">Pipeline Progress</span>
        </div>
      </section>

      <section class="kpi-grid">
        <div class="kpi-tile" data-goto-tab="health">
          <div class="kpi-label">Archive Extracted</div>
          <div class="kpi-value">${c.extraction_pct.toFixed(0)}%</div>
          <div class="kpi-sub">${c.extracted_files.toLocaleString()} of ${c.unique_files.toLocaleString()} unique files</div>
        </div>
        <div class="kpi-tile" data-goto-tab="research">
          <div class="kpi-label">Knowledge Graph</div>
          <div class="kpi-value">${c.people.toLocaleString()} <span style="font-size:0.85rem;font-weight:500;color:var(--muted)">people</span></div>
          <div class="kpi-sub">${c.claims.toLocaleString()} claims · ${c.proof_arguments} proof args · ${c.dna_matches} DNA</div>
        </div>
        <div class="kpi-tile" data-goto-tab="${c.research_sources_unreviewed > 0 ? "inbox" : "contradictions"}">
          <div class="kpi-label">Waiting on You</div>
          <div class="kpi-value">${reviewPendingTotal} <span style="font-size:0.85rem;font-weight:500;color:var(--muted)">priority</span></div>
          <div class="kpi-sub">${c.research_sources_unreviewed} inbox · ${c.contradictions_open} conflicts · ${c.merges_pending} merges</div>
        </div>
        <div class="kpi-tile" data-goto-tab="health">
          <div class="kpi-label">Release Gate</div>
          <div class="kpi-value" style="color:${!v.passed ? "var(--bad)" : c.stale_cli_published_outputs > 0 ? "var(--warn)" : "var(--ok)"}">${!v.passed ? `${(v.errors || []).length} Errors` : c.stale_cli_published_outputs > 0 ? "Needs Rebuild" : "Passing"}</div>
          <div class="kpi-sub">${!caps.has_story_site ? "Not published yet" : c.stale_cli_published_outputs > 0 ? `${c.stale_cli_published_outputs} local output(s) out of date` : c.report_stale ? "Story & GEDCOM live · Audit Report stale" : "Family Story, Report & GEDCOM live"}</div>
        </div>
      </section>

      <div class="section-header">
        <div>
          <h2>Workflow Map</h2>
          <p>Click any of the 6 Genealogy Workforce stages to inspect its progress and actions.</p>
        </div>
      </div>

      <section class="stepper-shell">
        <div class="stepper-track">${stageNodesHtml}</div>
        ${
          selectedStage
            ? `
          <div class="stage-detail-panel">
            <div class="stage-detail-left">
              <div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.25rem">
                <span class="pill ${esc(selectedStage.status)}">Stage ${selectedStage.step} · ${esc(stageLabelMap[selectedStage.status] || selectedStage.status)}</span>
                <span class="muted-sm" style="margin:0">${selectedStage.progress_pct}% complete</span>
              </div>
              <h3>${esc(selectedStage.title)}</h3>
              <p class="stage-detail-summary">${esc(selectedStage.summary)}</p>
              ${
                selectedStage.substeps && selectedStage.substeps.length
                  ? renderSubstepsHtml(selectedStage.substeps)
                  : `<ul class="detail-list">
                      ${(selectedStage.details || []).map((d) => `<li>${esc(d)}</li>`).join("")}
                    </ul>`
              }
            </div>
            ${selectedStage.substeps && selectedStage.substeps.length ? "" : `<div class="stage-detail-actions">${stageActionButtons}</div>`}
          </div>
        `
            : ""
        }
      </section>

      <div class="section-header">
        <div>
          <h2>Recommended Next Actions</h2>
          <p>Ordered by impact — run safe local checks in one click, review items directly, or copy ready-made prompts for Antigravity.</p>
        </div>
      </div>

      <section class="actions-grid">${nextActionsHtml}</section>

      <div class="section-header">
        <div>
          <h2>Quick Tools</h2>
          <p>Common maintenance actions you can run anytime.</p>
        </div>
      </div>

      <section class="quick-bar">
        <span class="quick-bar-label">Run Now</span>
        <button type="button" class="btn btn-sm btn-subtle" data-run-api="/api/verify" data-title="Mechanical Verification Gate">Run Verify Gate</button>
        <button type="button" class="btn btn-sm btn-subtle" data-run-api="/api/sync-state" data-title="Sync State & Replay Decisions">Sync State</button>
        <button type="button" class="btn btn-sm btn-subtle" data-run-api="/api/rebuild" data-title="Rebuild Family Story & GEDCOM">Rebuild Story &amp; GEDCOM</button>
        ${caps.has_drive_sync ? `<button type="button" class="btn btn-sm btn-subtle" id="quickDriveBtn">Google Drive Sync…</button>` : ""}
        <button type="button" class="btn btn-sm btn-subtle" id="quickCriticBtn">Copy Blind Critic Prompt</button>
        ${caps.has_audit_report ? `<button type="button" class="btn btn-sm btn-subtle" id="quickReportBtn">Read Audit Report</button>` : ""}
      </section>
    `;

    const qd = document.getElementById("quickDriveBtn");
    if (qd) qd.addEventListener("click", openDriveModal);
    const qc = document.getElementById("quickCriticBtn");
    if (qc) {
      qc.addEventListener("click", () =>
        openPromptModal(
          "Independent Blind Critic Review",
          "Paste into Antigravity to run an adversarial peer review (>= 9.0/10, 0 Blockers release gate).",
          wf.prompts.blind_critic
        )
      );
    }
    const qr = document.getElementById("quickReportBtn");
    if (qr) qr.addEventListener("click", openAuditReport);
  }

  function renderSubstepActionHtml(act) {
    if (!act) return "";
    const cls = act.style === "primary" ? "btn-primary" : "btn-subtle";
    if (act.type === "api") {
      const confirmAttr = act.confirm ? ` data-confirm="${esc(act.confirm)}"` : "";
      return `<button type="button" class="btn ${cls} btn-sm" data-run-api="${esc(act.endpoint)}" data-payload='${esc(JSON.stringify(act.payload || {}))}' data-title="${esc(act.title || act.label)}"${confirmAttr}>${esc(act.label)}</button>`;
    }
    if (act.type === "wf_prompt") {
      return `<button type="button" class="btn ${cls} btn-sm" data-copy-wf-prompt="${esc(act.prompt_key)}">${esc(act.label)}</button>`;
    }
    if (act.type === "open_report") {
      return `<button type="button" class="btn btn-subtle btn-sm" data-open-report="1">${esc(act.label)}</button>`;
    }
    if (act.type === "log_critic") {
      return `<button type="button" class="btn btn-subtle btn-sm" data-open-critic-modal="1">${esc(act.label)}</button>`;
    }
    if (act.type === "link") {
      return `<a class="btn btn-subtle btn-sm" href="${esc(act.href)}" target="_blank" rel="noopener">${esc(act.label)}</a>`;
    }
    return "";
  }

  function renderSubstepsHtml(substeps) {
    const rows = (substeps || [])
      .map((st) => {
        const icon = st.status === "complete" ? "✓" : String(st.step);
        return `
          <li class="substep-row status-${esc(st.status)}">
            <div class="substep-main">
              <span class="substep-num">${icon}</span>
              <div style="min-width:0">
                <div class="substep-title-row">
                  <span class="substep-title">${esc(st.title)}</span>
                  <span class="runner-pill ${esc(st.runner)}">${esc(st.runner_label)}</span>
                  <span class="pill ${esc(st.status)}">${esc(st.status_label)}</span>
                </div>
                <p class="substep-note">${esc(st.note)}</p>
              </div>
            </div>
            <div class="substep-actions">
              ${renderSubstepActionHtml(st.secondary_action)}
              ${renderSubstepActionHtml(st.primary_action)}
            </div>
          </li>
        `;
      })
      .join("");
    return `<ol class="substeps-list">${rows}</ol>`;
  }

  function buildStageActionsHtml(stage, wf) {
    if (!stage) return "";
    const caps = wf.capabilities || {};
    if (stage.id === "ingest") {
      return `
        ${caps.has_drive_sync ? `<button type="button" class="btn btn-primary btn-sm" data-open-drive="1">Sync Google Drive…</button>` : ""}
        <button type="button" class="btn btn-subtle btn-sm" data-run-api="/api/sync-sources" data-payload='{"dry_run":true}' data-title="Preview Local Source Reconciliation">Preview Local Sync</button>
        <button type="button" class="btn btn-subtle btn-sm" data-goto-tab="health">Archive Health</button>
      `;
    }
    if (stage.id === "extract") {
      return `
        <button type="button" class="btn btn-primary btn-sm" data-copy-wf-prompt="extract_queue">Copy Extraction Prompt</button>
        <button type="button" class="btn btn-subtle btn-sm" data-run-api="/api/media-extract" data-payload='{}' data-title="Refresh Text Extraction & Queue">Run Local Text Extract</button>
      `;
    }
    if (stage.id === "synthesize") {
      return `
        <button type="button" class="btn btn-primary btn-sm" data-copy-wf-prompt="synthesize">Copy Synthesis Prompt</button>
        <button type="button" class="btn btn-subtle btn-sm" data-run-api="/api/sync-state" data-title="Sync State & Dashboards">Sync State Now</button>
        <button type="button" class="btn btn-subtle btn-sm" data-goto-tab="research">Research Queue</button>
        <button type="button" class="btn btn-subtle btn-sm" data-goto-tab="dna">DNA Evidence</button>
      `;
    }
    if (stage.id === "review") {
      return `
        ${wf.counts.research_sources_unreviewed > 0 ? `<button type="button" class="btn btn-primary btn-sm" data-goto-tab="inbox">Review ${wf.counts.research_sources_unreviewed} Inbox Finds</button>` : ""}
        <button type="button" class="btn btn-subtle btn-sm" data-goto-tab="contradictions">Contradictions (${wf.counts.contradictions_open})</button>
        ${wf.counts.merges_pending > 0 ? `<button type="button" class="btn btn-subtle btn-sm" data-goto-tab="merges">Merge Queue (${wf.counts.merges_pending})</button>` : ""}
      `;
    }
    if (stage.id === "research") {
      return `
        <button type="button" class="btn btn-primary btn-sm" data-copy-wf-prompt="research_sprint">Copy Sprint Prompt</button>
        <button type="button" class="btn btn-subtle btn-sm" data-goto-tab="research">Open Research Queue</button>
      `;
    }
    const cliStale = (wf.counts.stale_cli_published_outputs || 0) > 0;
    const repStale = Boolean(wf.counts.report_stale);
    return `
      ${cliStale ? `<button type="button" class="btn btn-primary btn-sm" data-run-api="/api/rebuild" data-title="Rebuild Story & GEDCOM">Rebuild Story &amp; GEDCOM</button>` : ""}
      ${caps.has_story_site ? `<a class="btn ${cliStale ? "btn-subtle" : "btn-primary"} btn-sm" href="/story/" target="_blank" rel="noopener">Open Family Story ↗</a>` : ""}
      ${repStale ? `<button type="button" class="btn btn-subtle btn-sm" data-copy-wf-prompt="refresh_report">Copy Audit Report Refresh Prompt</button>` : ""}
      <button type="button" class="btn btn-subtle btn-sm" data-run-api="/api/verify" data-title="Mechanical Verification Gate">Run Verify Gate</button>
      ${cliStale ? "" : `<button type="button" class="btn btn-subtle btn-sm" data-run-api="/api/rebuild" data-title="Rebuild Story & GEDCOM">Rebuild Story &amp; GEDCOM</button>`}
    `;
  }

  /* ============================================================
     TAB 2: RESEARCH INBOX
     ============================================================ */
  function renderInbox(root) {
    const items = STATE.research_sources || [];
    const unrev = items.filter((r) => r.review_status === "unreviewed").length;
    const acc = items.filter((r) => r.review_status === "accepted").length;
    const quar = items.filter((r) => r.review_status === "quarantined").length;

    const filtered = items.filter((r) => {
      if (FILTERS.inboxStatus === "all") return true;
      return r.review_status === FILTERS.inboxStatus;
    });

    const cardsHtml = filtered.length
      ? filtered
          .map((r) => {
            const { thumb } = resolveSource({ sha256: r.sha256, source_path: r.workspace_path });
            const personLabel = r.person_name || r.person_id || "";
            return `
              <article class="card">
                <div class="inbox-layout">
                  <div>
                    <div class="card-head">
                      <div class="card-title-group">
                        <span class="pill ${esc(r.review_status)}">${esc(r.review_status)}</span>
                        <h3>${esc(r.repository || "Archival Discovery")}</h3>
                        ${personLabel ? `<span class="pill neutral">${esc(personLabel)}</span>` : ""}
                        ${r.target_ticket ? `<span class="pill neutral">Ticket ${esc(r.target_ticket)}</span>` : ""}
                      </div>
                      <span class="muted-sm" style="margin:0">${esc(r.id)} · ${esc(formatTimestamp(r.captured_at))}</span>
                    </div>

                    ${r.citation ? `<div class="callout-box" style="margin-top:0.75rem"><strong>Citation:</strong> ${esc(r.citation)}</div>` : ""}
                    ${r.notes ? `<p style="margin:0.65rem 0 0;color:var(--ink-soft);font-size:0.89rem">${esc(r.notes)}</p>` : ""}

                    <div style="margin-top:0.6rem;display:flex;flex-wrap:wrap;gap:0.75rem;align-items:center;font-size:0.82rem;color:var(--muted)">
                      <span>File: <code>${esc(r.workspace_path)}</code></span>
                      ${r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">Open External Source ↗</a>` : ""}
                    </div>
                  </div>
                  ${
                    thumb
                      ? `<img class="thumb-preview" src="/thumb/${encodeURIComponent(thumb)}" data-zoom-src="/thumb/${encodeURIComponent(thumb)}" data-zoom-caption="${esc(r.repository || r.id)}" alt="Artifact preview" />`
                      : ""
                  }
                </div>

                <div class="card-actions">
                  <button type="button" class="btn btn-ok btn-sm" data-review-rs="${esc(r.id)}" data-review-status="accepted">
                    ${r.review_status === "accepted" ? "✓ Accepted" : "Accept & Include in Tree"}
                  </button>
                  <button type="button" class="btn btn-bad btn-sm" data-review-rs="${esc(r.id)}" data-review-status="quarantined">
                    ${r.review_status === "quarantined" ? "Quarantined" : "Quarantine / Exclude"}
                  </button>
                </div>
              </article>
            `;
          })
          .join("")
      : `<div class="card empty-state"><h3>Nothing in this view</h3><p>Switch filters above to see accepted or quarantined agent discoveries.</p></div>`;

    root.innerHTML = `
      <div class="section-header">
        <div>
          <h2>Research Inbox</h2>
          <p>Agent-discovered records are stored safely in <code>research_sources/</code> (never modifying your original <code>sources/</code>) until you accept or quarantine them.</p>
        </div>
      </div>

      <div class="filter-bar">
        <div class="segmented">
          <button type="button" class="seg-btn ${FILTERS.inboxStatus === "unreviewed" ? "active" : ""}" data-inbox-filter="unreviewed">Unreviewed (${unrev})</button>
          <button type="button" class="seg-btn ${FILTERS.inboxStatus === "accepted" ? "active" : ""}" data-inbox-filter="accepted">Accepted (${acc})</button>
          <button type="button" class="seg-btn ${FILTERS.inboxStatus === "quarantined" ? "active" : ""}" data-inbox-filter="quarantined">Quarantined (${quar})</button>
          <button type="button" class="seg-btn ${FILTERS.inboxStatus === "all" ? "active" : ""}" data-inbox-filter="all">All (${items.length})</button>
        </div>
      </div>

      ${cardsHtml}
    `;
  }

  /* ============================================================
     TAB 3: CONTRADICTIONS
     ============================================================ */
  function renderContradictions(root) {
    const all = STATE.contradictions || [];
    const sevOrder = { CRITICAL: 0, HIGH: 1, MEDIUM: 2, LOW: 3 };
    const q = FILTERS.contraQuery.trim().toLowerCase();

    const filtered = all
      .filter((x) => {
        if (FILTERS.contraStatus === "open" && x.status === "resolved") return false;
        if (FILTERS.contraStatus === "resolved" && x.status !== "resolved") return false;
        if (FILTERS.contraSeverity !== "ALL" && String(x.severity || "").toUpperCase() !== FILTERS.contraSeverity) return false;
        if (FILTERS.contraLine !== "ALL" && String(x.line || "").toLowerCase() !== FILTERS.contraLine.toLowerCase()) return false;
        if (q) {
          const hay = `${x.id} ${x.subject} ${x.attribute} ${x.rationale} ${x.accepted_value}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      })
      .sort((a, b) => {
        if ((a.status === "resolved") !== (b.status === "resolved")) {
          return a.status === "resolved" ? 1 : -1;
        }
        return (sevOrder[a.severity] ?? 9) - (sevOrder[b.severity] ?? 9);
      });

    const openCount = all.filter((x) => x.status !== "resolved").length;
    const resCount = all.length - openCount;

    const cardsHtml = filtered.length
      ? filtered
          .map((x) => {
            const sides = x.sides || [];
            const sidesHtml = sides
              .map((s, idx) => {
                const srcsHtml = (s.sources || [])
                  .map((sc) => renderSourceEntryHtml(sc))
                  .join("");
                return `
                  <div class="evidence-side">
                    <div class="evidence-side-head">
                      <span class="evidence-side-label">Competing Side ${idx + 1}</span>
                      <span class="muted-sm" style="margin:0">${(s.sources || []).length} source(s)</span>
                    </div>
                    <div class="evidence-value">${esc(s.value || "(Unspecified)")}</div>
                    ${srcsHtml}
                  </div>
                `;
              })
              .join("");

            const valA = sides[0]?.value || "";
            const valB = sides[1]?.value || "";

            return `
              <article class="card">
                <div class="card-head">
                  <div class="card-title-group">
                    <span class="pill ${esc(x.severity)}">${esc(x.severity)}</span>
                    <span class="pill ${esc(x.status)}">${esc(x.status)}</span>
                    ${x.human_locked ? `<span class="pill locked">Locked by You</span>` : ""}
                    <h3>${esc(x.subject || x.id)}</h3>
                    <span class="muted">— ${esc(humanizeAttr(x.attribute))}</span>
                  </div>
                  <span class="muted-sm" style="margin:0">${esc(x.id)}${x.line ? ` · ${esc(x.line)}` : ""}</span>
                </div>

                ${
                  x.accepted_value
                    ? `<div class="callout-box ${x.status === "resolved" ? "ok" : "warn"}"><strong>${x.status === "resolved" ? "Accepted Resolution:" : "Working Assessment:"}</strong> ${esc(x.accepted_value)}${x.rationale ? `<div style="margin-top:0.3rem;color:var(--muted)">${esc(x.rationale)}</div>` : ""}</div>`
                    : ""
                }

                <div class="split-grid">${sidesHtml}</div>

                ${
                  x.analysis
                    ? `<details style="margin-top:0.35rem"><summary>Read full analytical notes</summary><div class="callout-box" style="margin-top:0.5rem">${renderMd(x.analysis)}</div></details>`
                    : ""
                }

                <div class="card-actions">
                  <button type="button" class="btn btn-ok btn-sm" data-adjudicate-id="${esc(x.id)}" data-adjudicate-side="0" data-adjudicate-val="${esc(valA)}">Accept Side 1</button>
                  <button type="button" class="btn btn-ok btn-sm" data-adjudicate-id="${esc(x.id)}" data-adjudicate-side="1" data-adjudicate-val="${esc(valB)}">Accept Side 2</button>
                  <button type="button" class="btn btn-subtle btn-sm" data-queue-research="${esc(x.id)}">Queue Targeted Research</button>
                </div>
              </article>
            `;
          })
          .join("")
      : `<div class="card empty-state"><h3>No matching contradictions</h3><p>Try widening your filters or clearing the search box.</p></div>`;

    root.innerHTML = `
      <div class="section-header">
        <div>
          <h2>Source Contradictions</h2>
          <p>Every conflict below is backed by at least two competing records. Accepting a side locks your decision in <code>human_input/decisions.jsonl</code>.</p>
        </div>
      </div>

      <div class="filter-bar">
        <div class="segmented">
          <button type="button" class="seg-btn ${FILTERS.contraStatus === "open" ? "active" : ""}" data-contra-status="open">Open (${openCount})</button>
          <button type="button" class="seg-btn ${FILTERS.contraStatus === "resolved" ? "active" : ""}" data-contra-status="resolved">Resolved (${resCount})</button>
          <button type="button" class="seg-btn ${FILTERS.contraStatus === "all" ? "active" : ""}" data-contra-status="all">All (${all.length})</button>
        </div>
        <select id="contraSevSelect" class="select" aria-label="Filter by severity">
          <option value="ALL" ${FILTERS.contraSeverity === "ALL" ? "selected" : ""}>All Severities</option>
          <option value="CRITICAL" ${FILTERS.contraSeverity === "CRITICAL" ? "selected" : ""}>Critical Only</option>
          <option value="HIGH" ${FILTERS.contraSeverity === "HIGH" ? "selected" : ""}>High Only</option>
          <option value="MEDIUM" ${FILTERS.contraSeverity === "MEDIUM" ? "selected" : ""}>Medium Only</option>
          <option value="LOW" ${FILTERS.contraSeverity === "LOW" ? "selected" : ""}>Low Only</option>
        </select>
        <select id="contraLineSelect" class="select" aria-label="Filter by family line">
          <option value="ALL" ${FILTERS.contraLine === "ALL" ? "selected" : ""}>All Lines</option>
          <option value="paternal" ${FILTERS.contraLine === "paternal" ? "selected" : ""}>Paternal</option>
          <option value="maternal" ${FILTERS.contraLine === "maternal" ? "selected" : ""}>Maternal</option>
        </select>
        <input id="contraSearchInput" class="input input-search" type="search" placeholder="Search person, date, or attribute…" value="${esc(FILTERS.contraQuery)}" />
      </div>

      <p class="muted-sm" style="margin:0 0 0.85rem">Showing ${filtered.length} of ${all.length} contradictions</p>
      ${cardsHtml}
    `;

    document.getElementById("contraSevSelect").addEventListener("change", (e) => {
      FILTERS.contraSeverity = e.target.value;
      render();
    });
    document.getElementById("contraLineSelect").addEventListener("change", (e) => {
      FILTERS.contraLine = e.target.value;
      render();
    });
    document.getElementById("contraSearchInput").addEventListener("input", (e) => {
      FILTERS.contraQuery = e.target.value;
      render();
      const inp = document.getElementById("contraSearchInput");
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    });
  }

  /* ============================================================
     TAB 4: MERGE QUEUE
     ============================================================ */
  function buildMergeSignals(ctxA, ctxB, combinedContras) {
    const signals = [];
    const bA = parseYearInt(ctxA.person.birth_year);
    const bB = parseYearInt(ctxB.person.birth_year);
    if (bA != null && bB != null) {
      const gap = Math.abs(bA - bB);
      if (gap === 0) {
        signals.push({ tone: "ok", label: `Same birth year (${bA})` });
      } else if (gap <= 2) {
        signals.push({ tone: "ok", label: `Birth years within ${gap} yr (${bA} vs ${bB})` });
      } else if (gap <= 8) {
        signals.push({ tone: "warn", label: `${gap}-yr birth gap (${bA} vs ${bB})` });
      } else {
        signals.push({ tone: "bad", label: `${gap}-yr birth gap (${bA} vs ${bB})` });
      }
    }

    const dA = parseYearInt(ctxA.person.death_year);
    const dB = parseYearInt(ctxB.person.death_year);
    if (dA != null && dB != null) {
      const dGap = Math.abs(dA - dB);
      if (dGap === 0) {
        signals.push({ tone: "ok", label: `Same death year (${dA})` });
      } else if (dGap <= 2) {
        signals.push({ tone: "warn", label: `${dGap}-yr death gap (${dA} vs ${dB})` });
      } else {
        signals.push({ tone: "bad", label: `${dGap}-yr death gap (${dA} vs ${dB})` });
      }
    }

    const sA = cleanField(ctxA.person.sex).toUpperCase();
    const sB = cleanField(ctxB.person.sex).toUpperCase();
    if (sA && sB && sA !== "U" && sB !== "U") {
      if (sA !== sB) {
        signals.push({ tone: "bad", label: `Sex mismatch (${formatSex(sA)} vs ${formatSex(sB)})` });
      }
    }

    const branchB = cleanField(ctxB.person.lineage_branch);
    const branchA = cleanField(ctxA.person.lineage_branch);
    if (branchA.toLowerCase().includes("namesake guard") || branchB.toLowerCase().includes("namesake guard")) {
      signals.push({ tone: "bad", label: "Namesake Guard profile" });
    }

    const pIdsA = new Set(ctxA.parents.map((p) => p.id).filter(Boolean));
    const sharedParents = ctxB.parents.filter((p) => p.id && pIdsA.has(p.id));
    if (sharedParents.length) {
      signals.push({ tone: "warn", label: `Share ${sharedParents.length} parent(s)` });
    }

    const spIdsA = new Set(ctxA.spouses.map((s) => s.id).filter(Boolean));
    const sharedSpouses = ctxB.spouses.filter((s) => s.id && spIdsA.has(s.id));
    if (sharedSpouses.length) {
      signals.push({ tone: "ok", label: `Share spouse (${sharedSpouses[0].name})` });
    }

    if (combinedContras.length) {
      const resolvedCount = combinedContras.filter((x) => x.status === "resolved").length;
      const openCount = combinedContras.length - resolvedCount;
      const parts = [];
      if (resolvedCount) parts.push(`${resolvedCount} resolved`);
      if (openCount) parts.push(`${openCount} open`);
      signals.push({
        tone: resolvedCount > 0 ? "ok" : "warn",
        label: `${combinedContras.length} linked conflict${combinedContras.length === 1 ? "" : "s"} (${parts.join(", ")})`,
      });
    }

    return signals;
  }

  function renderMergeProfileCard(ctx, roleLabel) {
    const p = ctx.person;
    const branch = cleanField(p.lineage_branch);
    const isGuard = branch.toLowerCase().includes("namesake guard");
    const bioShort = ctx.bioSummary
      ? ctx.bioSummary.length > 260
        ? ctx.bioSummary.slice(0, 257).trimEnd() + "…"
        : ctx.bioSummary
      : "";

    const kinshipRows = [];
    if (ctx.parents.length) {
      kinshipRows.push(
        `<div class="merge-kin-row"><span class="merge-kin-label">Parents:</span> ${ctx.parents.map((pr) => renderPersonChip(pr.id, pr.name)).join("")}</div>`
      );
    }
    if (ctx.spouses.length) {
      kinshipRows.push(
        `<div class="merge-kin-row"><span class="merge-kin-label">Spouse:</span> ${ctx.spouses
          .map((sp) => renderPersonChip(sp.id, sp.name, sp.marriage_date ? `m. ${sp.marriage_date}` : ""))
          .join("")}</div>`
      );
    }
    if (ctx.children.length) {
      const shownKids = ctx.children.slice(0, 4);
      const extraKids = ctx.children.length - shownKids.length;
      kinshipRows.push(
        `<div class="merge-kin-row"><span class="merge-kin-label">Children (${ctx.children.length}):</span> ${shownKids
          .map((ch) => renderPersonChip(ch.id, ch.name))
          .join("")}${extraKids > 0 ? `<span class="muted-sm"> +${extraKids} more</span>` : ""}</div>`
      );
    }
    if (ctx.siblings.length && !ctx.spouses.length) {
      const shownSibs = ctx.siblings.slice(0, 3);
      const extraSibs = ctx.siblings.length - shownSibs.length;
      kinshipRows.push(
        `<div class="merge-kin-row"><span class="merge-kin-label">Siblings:</span> ${shownSibs
          .map((sb) => renderPersonChip(sb.id, sb.name))
          .join("")}${extraSibs > 0 ? `<span class="muted-sm"> +${extraSibs} more</span>` : ""}</div>`
      );
    }

    return `
      <div class="evidence-side merge-profile-box ${isGuard ? "guard-box" : ""}">
        <div class="evidence-side-head">
          <div>
            <span class="evidence-side-label">${esc(roleLabel)} (${esc(p.id)})</span>
            ${p.direct_ancestor ? `<span class="pill ok" style="margin-left:0.35rem">Direct Ancestor</span>` : ""}
            ${isGuard ? `<span class="pill bad" style="margin-left:0.35rem">Namesake Guard</span>` : ""}
          </div>
          <button type="button" class="btn btn-xs btn-subtle" data-inspect-person="${esc(p.id)}">Inspect Profile</button>
        </div>

        <div class="evidence-value">${esc(p.name)}</div>
        <div class="muted-sm" style="margin:0 0 0.45rem">
          ${esc(formatLifespan(p))} · ${esc(formatSex(p.sex))}${branch ? ` · ${esc(humanizeAttr(branch))}` : ""}
        </div>

        ${
          ctx.aliases.length
            ? `<div class="alias-row">${ctx.aliases.slice(0, 6).map((a) => `<span class="alias-pill">${esc(a)}</span>`).join("")}${ctx.aliases.length > 6 ? `<span class="muted-sm">+${ctx.aliases.length - 6}</span>` : ""}</div>`
            : ""
        }

        ${bioShort ? `<p class="merge-bio-snippet">${esc(bioShort)}</p>` : ""}

        ${
          kinshipRows.length
            ? `<div class="merge-kin-block">${kinshipRows.join("")}</div>`
            : `<div class="merge-kin-empty muted-sm">No structured family units linked to this profile.</div>`
        }

        <div class="merge-profile-stats">
          <span><strong>${ctx.claims.length}</strong> claim${ctx.claims.length === 1 ? "" : "s"}</span>
          <span>·</span>
          <span><strong>${ctx.contradictions.length}</strong> conflict${ctx.contradictions.length === 1 ? "" : "s"}</span>
          <span>·</span>
          <span><strong>${ctx.spouses.length + (ctx.parents.length ? 1 : 0)}</strong> family unit${ctx.spouses.length + (ctx.parents.length ? 1 : 0) === 1 ? "" : "s"}</span>
        </div>
      </div>
    `;
  }

  function renderMergeInvestigationWorkspace(pairKey, link, ctxA, ctxB, combinedContras, combinedPAs, combinedTickets) {
    const totalClaims = ctxA.claims.length + ctxB.claims.length;
    const totalContext = combinedPAs.length + combinedTickets.length;
    const defaultSub = combinedContras.length > 0 ? "diff" : "diff";
    const activeSub = MERGE_SUBTABS[pairKey] || defaultSub;

    let bodyHtml = "";

    if (activeSub === "diff") {
      const bA = parseYearInt(ctxA.person.birth_year);
      const bB = parseYearInt(ctxB.person.birth_year);
      const bDiff = bA != null && bB != null ? Math.abs(bA - bB) : null;
      const dA = parseYearInt(ctxA.person.death_year);
      const dB = parseYearInt(ctxB.person.death_year);
      const dDiff = dA != null && dB != null ? Math.abs(dA - dB) : null;

      const rows = [
        {
          field: "Full Name",
          a: esc(ctxA.person.name),
          b: esc(ctxB.person.name),
          status: normalizeSearchName(ctxA.person.name).toLowerCase() === normalizeSearchName(ctxB.person.name).toLowerCase() ? ["ok", "Same"] : ["warn", "Different"],
        },
        {
          field: "Aliases / AKA",
          a: ctxA.aliases.length ? ctxA.aliases.map((x) => `<span class="alias-pill">${esc(x)}</span>`).join(" ") : `<span class="muted">None recorded</span>`,
          b: ctxB.aliases.length ? ctxB.aliases.map((x) => `<span class="alias-pill">${esc(x)}</span>`).join(" ") : `<span class="muted">None recorded</span>`,
          status: ctxA.aliases.length || ctxB.aliases.length ? ["neutral", "Info"] : ["neutral", "—"],
        },
        {
          field: "Birth Year",
          a: esc(cleanField(ctxA.person.birth_year) || "Unknown"),
          b: esc(cleanField(ctxB.person.birth_year) || "Unknown"),
          status:
            bDiff == null
              ? ["neutral", "Unknown"]
              : bDiff === 0
              ? ["ok", "Exact match"]
              : bDiff <= 2
              ? ["ok", `${bDiff} yr apart`]
              : bDiff <= 8
              ? ["warn", `${bDiff} yrs apart`]
              : ["bad", `${bDiff} yrs apart`],
        },
        {
          field: "Death Year",
          a: esc(cleanField(ctxA.person.death_year) || "Unknown"),
          b: esc(cleanField(ctxB.person.death_year) || "Unknown"),
          status:
            dDiff == null
              ? ["neutral", "One/both unknown"]
              : dDiff === 0
              ? ["ok", "Exact match"]
              : dDiff <= 2
              ? ["warn", `${dDiff} yr apart`]
              : ["bad", `${dDiff} yrs apart`],
        },
        {
          field: "Sex",
          a: esc(formatSex(ctxA.person.sex)),
          b: esc(formatSex(ctxB.person.sex)),
          status:
            cleanField(ctxA.person.sex) && cleanField(ctxB.person.sex) && cleanField(ctxA.person.sex) !== "U" && cleanField(ctxB.person.sex) !== "U"
              ? cleanField(ctxA.person.sex).toUpperCase() === cleanField(ctxB.person.sex).toUpperCase()
                ? ["ok", "Match"]
                : ["bad", "Conflict"]
              : ["neutral", "Unknown"],
        },
        {
          field: "Lineage Branch",
          a: esc(cleanField(ctxA.person.lineage_branch) ? humanizeAttr(ctxA.person.lineage_branch) : "Unspecified"),
          b: esc(cleanField(ctxB.person.lineage_branch) ? humanizeAttr(ctxB.person.lineage_branch) : "Unspecified"),
          status:
            cleanField(ctxA.person.lineage_branch).toLowerCase() === cleanField(ctxB.person.lineage_branch).toLowerCase()
              ? ["ok", "Same"]
              : cleanField(ctxB.person.lineage_branch).toLowerCase().includes("namesake guard")
              ? ["bad", "Namesake Guard"]
              : ["warn", "Different"],
        },
        {
          field: "Parents",
          a: ctxA.parents.length ? ctxA.parents.map((pr) => renderPersonChip(pr.id, pr.name)).join(" ") : `<span class="muted">None recorded</span>`,
          b: ctxB.parents.length ? ctxB.parents.map((pr) => renderPersonChip(pr.id, pr.name)).join(" ") : `<span class="muted">None recorded</span>`,
          status: (() => {
            if (!ctxA.parents.length && !ctxB.parents.length) return ["neutral", "—"];
            const setA = new Set(ctxA.parents.map((x) => x.id).filter(Boolean));
            const shared = ctxB.parents.some((x) => x.id && setA.has(x.id));
            if (shared) return ["ok", "Shared"];
            if (!ctxA.parents.length || !ctxB.parents.length) return ["neutral", "One-sided"];
            return ["bad", "Different"];
          })(),
        },
        {
          field: "Spouse(s)",
          a: ctxA.spouses.length
            ? ctxA.spouses.map((sp) => renderPersonChip(sp.id, sp.name, sp.marriage_date ? `m. ${sp.marriage_date}` : "")).join(" ")
            : `<span class="muted">None recorded</span>`,
          b: ctxB.spouses.length
            ? ctxB.spouses.map((sp) => renderPersonChip(sp.id, sp.name, sp.marriage_date ? `m. ${sp.marriage_date}` : "")).join(" ")
            : `<span class="muted">None recorded</span>`,
          status: (() => {
            if (!ctxA.spouses.length && !ctxB.spouses.length) return ["neutral", "—"];
            const setA = new Set(ctxA.spouses.map((x) => x.id).filter(Boolean));
            const shared = ctxB.spouses.some((x) => x.id && setA.has(x.id));
            if (shared) return ["ok", "Shared"];
            if (!ctxA.spouses.length || !ctxB.spouses.length) return ["neutral", "One-sided"];
            return ["warn", "Different"];
          })(),
        },
        {
          field: "Children",
          a: ctxA.children.length ? ctxA.children.map((ch) => renderPersonChip(ch.id, ch.name)).join(" ") : `<span class="muted">None recorded</span>`,
          b: ctxB.children.length ? ctxB.children.map((ch) => renderPersonChip(ch.id, ch.name)).join(" ") : `<span class="muted">None recorded</span>`,
          status: ctxA.children.length || ctxB.children.length ? ["neutral", `${ctxA.children.length} vs ${ctxB.children.length}`] : ["neutral", "—"],
        },
      ];

      bodyHtml = `
        <div class="table-wrap merge-diff-wrap">
          <table class="merge-diff-table">
            <thead>
              <tr>
                <th style="width:15%">Attribute</th>
                <th style="width:36%">${esc(ctxA.person.name)} (${esc(ctxA.person.id)})</th>
                <th style="width:36%">${esc(ctxB.person.name)} (${esc(ctxB.person.id)})</th>
                <th style="width:13%">Signal</th>
              </tr>
            </thead>
            <tbody>
              ${rows
                .map(
                  (r) => `
                <tr>
                  <td><strong>${esc(r.field)}</strong></td>
                  <td>${r.a}</td>
                  <td>${r.b}</td>
                  <td><span class="pill ${esc(r.status[0])}">${esc(r.status[1])}</span></td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>
        </div>

        <div class="split-grid" style="margin-top:0.85rem;margin-bottom:0">
          <div class="evidence-side">
            <div class="evidence-side-head">
              <span class="evidence-side-label">Full Biography · ${esc(ctxA.person.id)}</span>
              <button type="button" class="btn btn-xs btn-subtle" data-inspect-person="${esc(ctxA.person.id)}">Open Full Dossier</button>
            </div>
            <div class="merge-bio-full">${ctxA.bioSummary ? renderMd(ctxA.bioSummary) : `<p class="muted-sm">No biographical summary recorded.</p>`}</div>
          </div>
          <div class="evidence-side">
            <div class="evidence-side-head">
              <span class="evidence-side-label">Full Biography · ${esc(ctxB.person.id)}</span>
              <button type="button" class="btn btn-xs btn-subtle" data-inspect-person="${esc(ctxB.person.id)}">Open Full Dossier</button>
            </div>
            <div class="merge-bio-full">${ctxB.bioSummary ? renderMd(ctxB.bioSummary) : `<p class="muted-sm">No biographical summary recorded.</p>`}</div>
          </div>
        </div>
      `;
    } else if (activeSub === "claims") {
      const renderCol = (ctx) => {
        if (!ctx.claims.length) {
          return `<div class="evidence-side"><div class="evidence-side-label">${esc(ctx.person.name)} (${esc(ctx.person.id)})</div><p class="muted-sm" style="margin-top:0.5rem">No standalone formal GPS claims recorded on this individual.</p></div>`;
        }
        return `
          <div class="evidence-side">
            <div class="evidence-side-head">
              <span class="evidence-side-label">${esc(ctx.person.name)} (${esc(ctx.person.id)})</span>
              <span class="muted-sm" style="margin:0">${ctx.claims.length} claim${ctx.claims.length === 1 ? "" : "s"}</span>
            </div>
            ${ctx.claims
              .map((c) => {
                const sc = Number(c.score || 0);
                return `
                  <div class="dossier-claim" style="margin-top:0.6rem">
                    <div class="dossier-claim-head">
                      <div class="card-title-group">
                        <span class="pill ${sc >= 80 ? "ok" : sc >= 65 ? "neutral" : sc >= 40 ? "warn" : "bad"}">${esc(c.tier || "")} · ${sc}</span>
                        <strong>${esc(humanizeAttr(c.claim_type || "claim"))}</strong>
                        ${c.value ? `<span class="muted">${esc(c.value)}</span>` : ""}
                      </div>
                    </div>
                    ${c.assertion ? `<p class="dossier-claim-text">${esc(c.assertion)}</p>` : ""}
                    ${c.weaknesses ? `<div class="callout-box warn" style="margin:0.45rem 0"><strong>Weaknesses:</strong> ${esc(c.weaknesses)}</div>` : ""}
                    ${(c.evidence || []).map((ev) => renderSourceEntryHtml(ev, { compact: true })).join("")}
                  </div>
                `;
              })
              .join("")}
          </div>
        `;
      };
      bodyHtml = `<div class="split-grid" style="margin:0">${renderCol(ctxA)}${renderCol(ctxB)}</div>`;
    } else if (activeSub === "conflicts") {
      bodyHtml = combinedContras.length
        ? combinedContras
            .map((entry) => renderCompactContradictionCard(entry.contra, { ownerBadge: entry.ownerBadge }))
            .join("")
        : `<div class="callout-box" style="margin:0">No source contradictions are linked to either candidate profile.</div>`;
    } else {
      const paCards = combinedPAs.length
        ? combinedPAs
            .map(
              (pa) => `
              <div class="callout-box" style="margin:0 0 0.65rem;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:0.75rem">
                <div>
                  <span class="pill ok" style="margin-right:0.4rem">${esc(pa.id)}</span>
                  <strong>${esc(pa.title || pa.id)}</strong>
                  <div class="muted-sm">References this candidate pair or family cluster in the formal GPS proof argument.</div>
                </div>
                <button type="button" class="btn btn-sm btn-primary" data-read-pa="${esc(pa.id)}">Read Proof Argument</button>
              </div>
            `
            )
            .join("")
        : `<p class="muted-sm">No formal Proof Arguments mention these candidates yet.</p>`;

      const ticketRows = combinedTickets.length
        ? `<div class="table-wrap" style="margin-top:0.65rem"><table><thead><tr><th>Tier</th><th>Ticket</th><th>Subject</th><th>Goal</th><th></th></tr></thead><tbody>${combinedTickets
            .map((t) => {
              const tid = t.ticket_id || t.id || t.claim_or_contradiction_id || "";
              return `<tr><td><span class="pill ${Number(t.tier) === 1 ? "bad" : Number(t.tier) === 2 ? "warn" : "neutral"}">Tier ${esc(t.tier)}</span></td><td><code>${esc(tid)}</code></td><td>${esc(t.subject || "")}</td><td>${esc(t.goal || t.description || "")}</td><td><button type="button" class="btn btn-xs btn-subtle" data-queue-research="${esc(tid)}">Queue</button></td></tr>`;
            })
            .join("")}</tbody></table></div>`
        : `<p class="muted-sm">No open research queue tickets target these profiles.</p>`;

      bodyHtml = `
        <div>
          <h4 class="dossier-heading" style="margin-top:0">Related Proof Arguments (${combinedPAs.length})</h4>
          ${paCards}
          <h4 class="dossier-heading" style="margin-top:1rem">Related Research Tickets (${combinedTickets.length})</h4>
          ${ticketRows}
        </div>
      `;
    }

    return `
      <div class="merge-investigator">
        <div class="merge-inv-head">
          <div class="segmented">
            <button type="button" class="seg-btn ${activeSub === "diff" ? "active" : ""}" data-merge-subtab="${esc(pairKey)}" data-sub="diff">Side-by-Side Diff</button>
            <button type="button" class="seg-btn ${activeSub === "claims" ? "active" : ""}" data-merge-subtab="${esc(pairKey)}" data-sub="claims">Claims &amp; Sources (${totalClaims})</button>
            <button type="button" class="seg-btn ${activeSub === "conflicts" ? "active" : ""}" data-merge-subtab="${esc(pairKey)}" data-sub="conflicts">Related Conflicts (${combinedContras.length})</button>
            <button type="button" class="seg-btn ${activeSub === "context" ? "active" : ""}" data-merge-subtab="${esc(pairKey)}" data-sub="context">Proofs &amp; Tickets (${totalContext})</button>
          </div>
          <div class="merge-inv-links">
            <button type="button" class="btn btn-xs btn-subtle" data-inspect-person="${esc(ctxA.person.id)}">Dossier: ${esc(ctxA.person.id)}</button>
            <button type="button" class="btn btn-xs btn-subtle" data-inspect-person="${esc(ctxB.person.id)}">Dossier: ${esc(ctxB.person.id)}</button>
          </div>
        </div>
        <div class="merge-inv-body">${bodyHtml}</div>
      </div>
    `;
  }

  function renderMerges(root) {
    const peopleMap = getPeopleMap();
    const allMerges = (STATE.links || []).filter((l) => l.rel_type === "possible_same_as");
    const pendingCount = allMerges.filter((l) => !l.resolution || l.resolution === "pending").length;
    const resolvedCount = allMerges.length - pendingCount;
    const q = FILTERS.mergeQuery.trim().toLowerCase();

    const filtered = allMerges.filter((l) => {
      const isPending = !l.resolution || l.resolution === "pending";
      if (FILTERS.mergeStatus === "pending" && !isPending) return false;
      if (FILTERS.mergeStatus === "resolved" && isPending) return false;
      if (q) {
        const pA = peopleMap[l.from_id] || {};
        const pB = peopleMap[l.to_id] || {};
        const hay = `${l.from_id} ${l.to_id} ${pA.name || l.from_name || ""} ${pB.name || l.to_name || ""} ${l.notes || ""} ${(pA.aliases || []).join(" ")} ${(pB.aliases || []).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const cardsHtml = filtered.length
      ? filtered
          .map((l) => {
            const pA = peopleMap[l.from_id] || { id: l.from_id, name: l.from_name || l.from_id };
            const pB = peopleMap[l.to_id] || { id: l.to_id, name: l.to_name || l.to_id };
            const ctxA = getPersonContext(l.from_id, peopleMap, l.to_id);
            const ctxB = getPersonContext(l.to_id, peopleMap, l.from_id);
            const res = l.resolution || "pending";
            const pairKey = `${l.from_id}__${l.to_id}`;
            const isExpanded = EXPANDED_MERGES.has(pairKey);

            // Deduplicate combined contradictions, proof arguments, and tickets
            const contraMap = new Map();
            for (const x of ctxA.contradictions) {
              contraMap.set(x.id, { contra: x, ownerBadge: pA.id });
            }
            for (const x of ctxB.contradictions) {
              if (contraMap.has(x.id)) {
                contraMap.get(x.id).ownerBadge = `${pA.id} & ${pB.id}`;
              } else {
                contraMap.set(x.id, { contra: x, ownerBadge: pB.id });
              }
            }
            const combinedContras = Array.from(contraMap.values());

            const paMap = new Map();
            for (const pa of [...ctxA.proofArguments, ...ctxB.proofArguments]) {
              paMap.set(pa.id, pa);
            }
            const combinedPAs = Array.from(paMap.values());

            const tMap = new Map();
            for (const t of [...ctxA.researchTickets, ...ctxB.researchTickets]) {
              const tid = t.ticket_id || t.id || t.claim_or_contradiction_id || JSON.stringify(t);
              tMap.set(tid, t);
            }
            const combinedTickets = Array.from(tMap.values());

            const signals = buildMergeSignals(ctxA, ctxB, combinedContras);
            const totalClaims = ctxA.claims.length + ctxB.claims.length;
            const evidenceSummaryBits = [];
            if (totalClaims) evidenceSummaryBits.push(`${totalClaims} claim${totalClaims === 1 ? "" : "s"}`);
            if (combinedContras.length) evidenceSummaryBits.push(`${combinedContras.length} conflict${combinedContras.length === 1 ? "" : "s"}`);
            if (combinedPAs.length) evidenceSummaryBits.push(`${combinedPAs.length} proof${combinedPAs.length === 1 ? "" : "s"}`);
            const invLabel = isExpanded
              ? "Hide Evidence & Comparison"
              : evidenceSummaryBits.length
              ? `Investigate Evidence (${evidenceSummaryBits.join(" · ")})`
              : "Compare Side-by-Side";

            return `
              <article class="card merge-card ${isExpanded ? "merge-card-expanded" : ""}">
                <div class="card-head">
                  <div class="card-title-group">
                    <span class="pill ${res === "pending" ? "warn" : "ok"}">${esc(res)}</span>
                    ${l.human_locked ? `<span class="pill locked">Locked by You</span>` : ""}
                    ${l.confidence ? `<span class="pill neutral">Match confidence: ${esc(l.confidence)}</span>` : ""}
                    <h3>${esc(pA.name)} &nbsp;↔&nbsp; ${esc(pB.name)}</h3>
                  </div>
                  <span class="muted-sm" style="margin:0">${esc(l.from_id)} / ${esc(l.to_id)}</span>
                </div>

                ${
                  signals.length
                    ? `<div class="merge-signals-row">${signals.map((sg) => `<span class="pill ${esc(sg.tone)}">${esc(sg.label)}</span>`).join("")}</div>`
                    : ""
                }

                <div class="split-grid">
                  ${renderMergeProfileCard(ctxA, "Primary Profile")}
                  ${renderMergeProfileCard(ctxB, "Candidate Profile")}
                </div>

                ${l.notes ? `<div class="callout-box"><strong>Synthesizer Notes:</strong> ${esc(l.notes)}</div>` : ""}

                ${
                  isExpanded
                    ? renderMergeInvestigationWorkspace(pairKey, l, ctxA, ctxB, combinedContras, combinedPAs, combinedTickets)
                    : ""
                }

                <div class="card-actions merge-card-actions">
                  <button type="button" class="btn btn-sm ${isExpanded ? "btn-primary" : "btn-subtle"}" data-toggle-merge-inv="${esc(pairKey)}">
                    ${esc(invLabel)}
                  </button>
                  <div class="merge-decision-group">
                    <button type="button" class="btn btn-ok btn-sm" data-merge-from="${esc(l.from_id)}" data-merge-to="${esc(l.to_id)}" data-merge-from-name="${esc(pA.name)}" data-merge-to-name="${esc(pB.name)}" data-merge-decision="merge">
                      ${res === "merge" ? `✓ Merged into ${esc(pA.name)}` : `Merge into ${esc(pA.name)}`}
                    </button>
                    <button type="button" class="btn btn-bad btn-sm" data-merge-from="${esc(l.from_id)}" data-merge-to="${esc(l.to_id)}" data-merge-from-name="${esc(pA.name)}" data-merge-to-name="${esc(pB.name)}" data-merge-decision="distinct">
                      ${res === "distinct" ? "✓ Kept as Distinct People" : "Keep as Two Distinct People"}
                    </button>
                    <button type="button" class="btn btn-ghost btn-sm" data-queue-research="${esc(l.id || l.link_id || `${l.from_id}/${l.to_id}`)}" data-queue-notes="${esc(`Investigate merge candidate ${pA.name} (${l.from_id}) vs ${pB.name} (${l.to_id})`)}">
                      Queue Research
                    </button>
                  </div>
                </div>
              </article>
            `;
          })
          .join("")
      : `<div class="card empty-state"><h3>${allMerges.length ? "No matching merge candidates" : "No Pending Merges"}</h3><p>${allMerges.length ? "Try switching between Pending, Resolved, and All above or clearing the search box." : "All borderline duplicate person matches have been resolved."}</p></div>`;

    root.innerHTML = `
      <div class="section-header">
        <div>
          <h2>Possible Duplicate People (Merge Queue)</h2>
          <p>Compare biographies, kinship connections, GPS claims, source transcripts, and related conflicts right here before deciding whether to merge or keep distinct.</p>
        </div>
      </div>

      <div class="filter-bar">
        <div class="segmented">
          <button type="button" class="seg-btn ${FILTERS.mergeStatus === "pending" ? "active" : ""}" data-merge-filter="pending">Pending (${pendingCount})</button>
          <button type="button" class="seg-btn ${FILTERS.mergeStatus === "resolved" ? "active" : ""}" data-merge-filter="resolved">Resolved (${resolvedCount})</button>
          <button type="button" class="seg-btn ${FILTERS.mergeStatus === "all" ? "active" : ""}" data-merge-filter="all">All (${allMerges.length})</button>
        </div>
        <input id="mergeSearchInput" class="input input-search" type="search" placeholder="Search candidate names, aliases, IDs, or notes…" value="${esc(FILTERS.mergeQuery)}" />
      </div>

      ${cardsHtml}
    `;

    const mInp = document.getElementById("mergeSearchInput");
    if (mInp) {
      mInp.addEventListener("input", (e) => {
        FILTERS.mergeQuery = e.target.value;
        render();
        const fresh = document.getElementById("mergeSearchInput");
        if (fresh) {
          fresh.focus();
          fresh.setSelectionRange(fresh.value.length, fresh.value.length);
        }
      });
    }
  }

  /* ============================================================
     TAB 5: RESEARCH QUEUE (ACTIONABLE INVESTIGATIONS)
     ============================================================ */
  function renderResearch(root) {
    const queue = STATE.research_queue || [];
    const weak = (STATE.claims || []).filter((c) => (c.score || 0) < 65).sort((a, b) => (a.score || 0) - (b.score || 0));
    const packets = STATE.human_packets || [];
    const queuedSet = new Set((STATE.research_requests || []).map((r) => r.ticket_id));

    if (!["queue", "weak", "packets"].includes(FILTERS.researchSub)) {
      FILTERS.researchSub = "queue";
    }

    let bodyHtml = "";
    if (FILTERS.researchSub === "queue") {
      const openTickets = queue.filter((t) => {
        if (t.status === "resolved") return false;
        if (FILTERS.researchTier !== "ALL" && String(t.tier) !== FILTERS.researchTier) return false;
        return true;
      });
      bodyHtml = `
        <div class="filter-bar">
          <div class="segmented">
            <button type="button" class="seg-btn ${FILTERS.researchTier === "ALL" ? "active" : ""}" data-rtier="ALL">All Tiers</button>
            <button type="button" class="seg-btn ${FILTERS.researchTier === "1" ? "active" : ""}" data-rtier="1">Tier 1 (Highest Impact)</button>
            <button type="button" class="seg-btn ${FILTERS.researchTier === "2" ? "active" : ""}" data-rtier="2">Tier 2</button>
            <button type="button" class="seg-btn ${FILTERS.researchTier === "3" ? "active" : ""}" data-rtier="3">Tier 3</button>
            <button type="button" class="seg-btn ${FILTERS.researchTier === "4" ? "active" : ""}" data-rtier="4">Tier 4</button>
          </div>
          <button type="button" class="btn btn-primary btn-sm" style="margin-left:auto" data-copy-wf-prompt="research_sprint">Copy Batch Sprint Prompt</button>
        </div>
        <div class="card table-wrap">
          <table>
            <thead><tr><th>Tier</th><th>Person</th><th>Ref</th><th>Research Goal</th><th>Action</th></tr></thead>
            <tbody>
              ${
                openTickets.length
                  ? openTickets
                      .map((t) => {
                        const tid = t.ticket_id || t.id || t.claim_or_contradiction_id || "";
                        const isQueued = queuedSet.has(tid);
                        const personCell = t.person_id
                          ? renderPersonChip(t.person_id, t.subject || t.person_id)
                          : `<strong>${esc(t.subject || "")}</strong>`;
                        return `
                          <tr>
                            <td><span class="pill ${Number(t.tier) === 1 ? "bad" : Number(t.tier) === 2 ? "warn" : "neutral"}">Tier ${esc(t.tier)}</span></td>
                            <td>${personCell}</td>
                            <td><code>${esc(tid)}</code></td>
                            <td>${esc(t.goal || t.description || "")}</td>
                            <td style="white-space:nowrap">
                              <button type="button" class="btn btn-sm ${isQueued ? "btn-subtle" : "btn-primary"}" data-queue-research="${esc(tid)}">${isQueued ? "Queued ✓" : "Research"}</button>
                            </td>
                          </tr>
                        `;
                      })
                      .join("")
                  : `<tr><td colspan="5" class="muted">No open tickets in this tier.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      `;
    } else if (FILTERS.researchSub === "weak") {
      bodyHtml = `
        <div class="card table-wrap">
          <table>
            <thead><tr><th>GPS Score</th><th>Tier</th><th>Person &amp; Claim</th><th>Weaknesses</th><th>Action</th></tr></thead>
            <tbody>
              ${
                weak.length
                  ? weak
                      .map((c) => {
                        const sc = Number(c.score || 0);
                        const barColor = sc < 40 ? "var(--bad)" : "var(--warn)";
                        const subjHtml = c.person_id
                          ? renderPersonChip(c.person_id, c.subject || c.person_id)
                          : `<strong>${esc(c.subject)}</strong>`;
                        return `
                          <tr>
                            <td>
                              <div class="score-chip">
                                <span>${sc}</span>
                                <span class="score-meter"><span style="width:${sc}%;background:${barColor}"></span></span>
                              </div>
                            </td>
                            <td><span class="pill ${sc < 40 ? "bad" : "warn"}">${esc(c.tier)}</span></td>
                            <td>
                              ${subjHtml}
                              <div class="muted-sm" style="margin:0.25rem 0 0">${esc(c.assertion || c.value || "")}</div>
                            </td>
                            <td class="muted">${esc(c.weaknesses || "")}</td>
                            <td><button type="button" class="btn btn-sm btn-subtle" data-queue-research="${esc(c.id)}">Research</button></td>
                          </tr>
                        `;
                      })
                      .join("")
                  : `<tr><td colspan="5" class="muted">No weak claims below 65 GPS.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      `;
    } else {
      bodyHtml = packets.length
        ? packets
            .map(
              (hp, idx) => `
                <article class="card">
                  <div class="card-head">
                    <div class="card-title-group">
                      <span class="pill warn">Offline Human Action</span>
                      <h3>${esc(hp.filename)}</h3>
                    </div>
                    <button type="button" class="btn btn-primary btn-sm" data-read-packet="${idx}">Open Action Packet</button>
                  </div>
                  <div class="md-body" style="margin-top:0.65rem">${typeof window.renderMarkdown === "function" ? window.renderMarkdown((hp.content || "").replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/, "").slice(0, 420)) : esc((hp.content || "").slice(0, 260))}</div>
                </article>
              `
            )
            .join("")
        : `<div class="card empty-state"><h3>No Offline Human Action Packets</h3><p>When archival research hits a courthouse, paywall, or DNA test only a human can complete, a self-contained packet appears here.</p></div>`;
    }

    root.innerHTML = `
      <div class="section-header">
        <div>
          <h2>Research Queue</h2>
          <p>Actionable archival investigations, weak claims needing stronger primary records, and offline courthouse packets — pick any item to launch a research sprint.</p>
        </div>
      </div>

      <div class="filter-bar">
        <div class="segmented">
          <button type="button" class="seg-btn ${FILTERS.researchSub === "queue" ? "active" : ""}" data-rsub="queue">Open Tickets (${queue.filter((t) => t.status !== "resolved").length})</button>
          <button type="button" class="seg-btn ${FILTERS.researchSub === "weak" ? "active" : ""}" data-rsub="weak">Weak Claims (${weak.length})</button>
          <button type="button" class="seg-btn ${FILTERS.researchSub === "packets" ? "active" : ""}" data-rsub="packets">Offline Action Packets (${packets.length})</button>
        </div>
      </div>

      ${bodyHtml}
    `;
  }

  /* ============================================================
     TAB 6: DNA EVIDENCE (BCG STANDARDS 51-57 LEDGER)
     ============================================================ */
  function renderDna(root) {
    const dna = STATE.dna_matches || [];
    const plausibleCount = dna.filter((d) => String(d.plausibility || "").toLowerCase() === "plausible").length;
    const unquantCount = dna.filter((d) => d.shared_cm == null || Number(d.shared_cm) <= 0).length;
    const endogamyCount = dna.filter((d) => Boolean(d.endogamy_caveat)).length;
    const testers = new Set(dna.map((d) => d.tester_name || d.tester_id).filter(Boolean));
    const q = FILTERS.dnaQuery.trim().toLowerCase();

    const filtered = dna.filter((d) => {
      if (FILTERS.dnaFilter === "plausible" && String(d.plausibility || "").toLowerCase() !== "plausible") return false;
      if (FILTERS.dnaFilter === "unquantified" && d.shared_cm != null && Number(d.shared_cm) > 0) return false;
      if (FILTERS.dnaFilter === "endogamy" && !d.endogamy_caveat) return false;
      if (q) {
        const hay = `${d.id || ""} ${d.match_name || ""} ${d.tester_name || ""} ${d.predicted_relationship || ""} ${d.triangulated_group || ""} ${d.notes || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    root.innerHTML = `
      <div class="section-header">
        <div>
          <h2>DNA Evidence Ledger</h2>
          <p>Genetic genealogy matches evaluated against BCG Standards 51–57 (Shared cM plausibility, triangulation clusters, and endogamy caveats). Reference data supporting your Proof Arguments.</p>
        </div>
      </div>

      <section class="kpi-grid" style="margin-top:0;margin-bottom:1rem">
        <div class="kpi-tile" style="cursor:default">
          <div class="kpi-label">Logged DNA Matches</div>
          <div class="kpi-value">${dna.length}</div>
          <div class="kpi-sub">Across ${testers.size} tested kit${testers.size === 1 ? "" : "s"}</div>
        </div>
        <div class="kpi-tile" style="cursor:default">
          <div class="kpi-label">Plausible (BCG)</div>
          <div class="kpi-value" style="color:var(--ok)">${plausibleCount}</div>
          <div class="kpi-sub">Within Shared cM bounds</div>
        </div>
        <div class="kpi-tile" style="cursor:default">
          <div class="kpi-label">Unquantified / Pending cM</div>
          <div class="kpi-value" style="color:${unquantCount > 0 ? "var(--warn)" : "var(--ink)"}">${unquantCount}</div>
          <div class="kpi-sub">Awaiting segment / cM export</div>
        </div>
        <div class="kpi-tile" style="cursor:default">
          <div class="kpi-label">Endogamy Caveats</div>
          <div class="kpi-value">${endogamyCount}</div>
          <div class="kpi-sub">Flagged for conservative weighting</div>
        </div>
      </section>

      <div class="filter-bar">
        <div class="segmented">
          <button type="button" class="seg-btn ${FILTERS.dnaFilter === "all" ? "active" : ""}" data-dna-filter="all">All (${dna.length})</button>
          <button type="button" class="seg-btn ${FILTERS.dnaFilter === "plausible" ? "active" : ""}" data-dna-filter="plausible">Plausible (${plausibleCount})</button>
          <button type="button" class="seg-btn ${FILTERS.dnaFilter === "unquantified" ? "active" : ""}" data-dna-filter="unquantified">Needs cM (${unquantCount})</button>
          ${endogamyCount > 0 ? `<button type="button" class="seg-btn ${FILTERS.dnaFilter === "endogamy" ? "active" : ""}" data-dna-filter="endogamy">Endogamy (${endogamyCount})</button>` : ""}
        </div>
        <input id="dnaSearchInput" class="input input-search" type="search" placeholder="Search match, tester, cluster, or notes…" value="${esc(FILTERS.dnaQuery)}" />
      </div>

      <div class="card table-wrap">
        <table>
          <thead><tr><th>Match &amp; Tester</th><th>Shared cM</th><th>Predicted Rel</th><th>BCG Status</th><th>Cluster &amp; Correlation Notes</th></tr></thead>
          <tbody>
            ${
              filtered.length
                ? filtered
                    .map((d) => {
                      const cm = d.shared_cm != null && Number(d.shared_cm) > 0 ? `${d.shared_cm} cM` : null;
                      const matchHtml = d.match_person_id
                        ? renderPersonChip(d.match_person_id, d.match_name || d.match_person_id)
                        : `<strong>${esc(d.match_name || d.id)}</strong>`;
                      const testerHtml = d.tester_id
                        ? renderPersonChip(d.tester_id, d.tester_name || d.tester_id)
                        : d.tester_name
                        ? `<span>${esc(d.tester_name)}</span>`
                        : "";
                      const plaus = String(d.plausibility || "unchecked");
                      const plausCls = plaus === "plausible" ? "ok" : plaus === "implausible" ? "bad" : "neutral";
                      const clusterText = d.triangulated_group || "";
                      const cleanNote = String(d.notes || "").replace(/^\[score-check:[^\]]*\]\s*/i, "").trim();
                      return `
                        <tr>
                          <td>
                            <div>${matchHtml}</div>
                            ${testerHtml ? `<div class="muted-sm" style="margin-top:0.3rem">Tester: ${testerHtml}</div>` : ""}
                          </td>
                          <td class="tabular" style="white-space:nowrap">
                            ${cm ? `<strong>${esc(cm)}</strong>` : `<span class="pill warn">Unquantified</span>`}
                            ${d.segments ? `<div class="muted-sm" style="margin-top:0.15rem">${esc(d.segments)} segs</div>` : ""}
                          </td>
                          <td style="white-space:nowrap">${esc(d.predicted_relationship || "—")}</td>
                          <td>
                            <div style="display:flex;flex-direction:column;gap:0.25rem;align-items:flex-start">
                              <span class="pill ${plausCls}">${esc(humanizeAttr(plaus))}</span>
                              ${d.gps_corroboration_eligible ? `<span class="pill ok">GPS Eligible</span>` : ""}
                              ${d.endogamy_caveat ? `<span class="pill warn">Endogamy Caveat</span>` : ""}
                            </div>
                          </td>
                          <td>
                            ${clusterText ? `<div style="font-weight:600;font-size:0.83rem;color:var(--ink)">${esc(clusterText)}</div>` : ""}
                            ${cleanNote ? `<div class="muted-sm" style="margin-top:0.2rem">${esc(cleanNote)}</div>` : ""}
                            ${d.source_path ? `<div class="muted-sm" style="margin-top:0.2rem">Source: <code>${esc(basename(d.source_path))}</code></div>` : ""}
                          </td>
                        </tr>
                      `;
                    })
                    .join("")
                : `<tr><td colspan="5" class="muted">No matching DNA records.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;

    const dInp = document.getElementById("dnaSearchInput");
    if (dInp) {
      dInp.addEventListener("input", (e) => {
        FILTERS.dnaQuery = e.target.value;
        render();
        const fresh = document.getElementById("dnaSearchInput");
        if (fresh) {
          fresh.focus();
          fresh.setSelectionRange(fresh.value.length, fresh.value.length);
        }
      });
    }
  }

  /* ============================================================
     TAB 6: ARCHIVE HEALTH & PUBLISH
     ============================================================ */
  function renderHealth(root) {
    const wf = STATE.workflow;
    const ah = STATE.archive_health || {};
    const v = wf.verify || {};
    const caps = wf.capabilities || {};
    const ts = wf.timestamps || {};
    const c = wf.counts || {};
    const pii = ah.pii_warning_files || [];
    const log = STATE.search_log || [];

    const sc = ah.status_counts || {};
    const palette = [
      ["extracted", "Text & Docs Extracted", "#1e5641"],
      ["image_doc_priority", "Document Scans", "#3c7a62"],
      ["scanned_pdf", "Scanned PDFs", "#7aa891"],
      ["image_photo_likely", "Family Photos", "#c79652"],
      ["audio", "Audio Recordings", "#7c679c"],
      ["video", "Video Clips", "#5c7a99"],
      ["zip_archive", "ZIP Archives", "#9c8f7d"],
      ["empty_text", "Empty / Stubs", "#cfc7b9"],
      ["proprietary_binary", "Proprietary Formats", "#b87951"],
      ["failed", "Unreadable", "#b42318"],
    ];
    const totalBar = Object.values(sc).reduce((a, b) => a + Number(b || 0), 0) || 1;
    const barSegs = palette
      .filter(([k]) => (sc[k] || 0) > 0)
      .map(([k, label, col]) => {
        const pct = ((sc[k] / totalBar) * 100).toFixed(2);
        return `<span style="width:${pct}%;background:${col}" title="${esc(label)}: ${sc[k]}"></span>`;
      })
      .join("");
    const legendHtml = palette
      .filter(([k]) => (sc[k] || 0) > 0)
      .map(
        ([k, label, col]) =>
          `<span class="legend-item"><span class="legend-swatch" style="background:${col}"></span>${esc(label)} <strong>${sc[k].toLocaleString()}</strong></span>`
      )
      .join("");

    const lastSync = wf.last_sync;
    const lastSyncText = lastSync
      ? `Last reconciled ${formatTimestamp(lastSync.ts)} · +${lastSync.counts?.added || 0} added, ${lastSync.counts?.moved || 0} moved, ${lastSync.counts?.deleted || 0} removed`
      : "No remote sync logged yet.";

    root.innerHTML = `
      <div class="section-header">
        <div>
          <h2>Published Outputs &amp; Release Gate</h2>
          <p>Pure derived views generated from your verified Single Source of Truth.</p>
        </div>
        <button type="button" class="btn btn-primary btn-sm" data-run-api="/api/rebuild" data-title="Rebuild Story Site & Export GEDCOM">Rebuild All Published Views</button>
      </div>

      <div class="grid-3">
        <div class="card">
          <div class="card-head">
            <strong>Family Story Website</strong>
            <span class="pill ${!caps.has_story_site ? "neutral" : c.deploy_stale ? "warn" : "ok"}">${!caps.has_story_site ? "Not Built" : c.deploy_stale ? "Needs Redeploy" : "Live"}</span>
          </div>
          <p class="muted-sm">Interactive family tree, stories, timeline, and Proof Arguments.</p>
          <p class="muted-sm">Built: ${esc(formatTimestamp(ts.story_updated_at))}${caps.has_story_deploy ? ` · Deployed: ${esc(formatTimestamp(ts.last_deployed_at))}` : ""}</p>
          <div style="margin-top:0.85rem;display:flex;gap:0.45rem;flex-wrap:wrap">
            ${caps.has_story_site ? `<a class="btn btn-subtle btn-sm" href="/story/" target="_blank" rel="noopener">Local Preview ↗</a>` : `<button type="button" class="btn btn-primary btn-sm" data-run-api="/api/rebuild" data-title="Build Family Story">Build Now</button>`}
            ${caps.deploy_url ? `<a class="btn btn-subtle btn-sm" href="${esc(caps.deploy_url)}" target="_blank" rel="noopener">Live Site ↗</a>` : ""}
            ${caps.has_story_deploy ? `<button type="button" class="btn btn-primary btn-sm" data-run-api="/api/deploy-story" data-title="Redeploy Family Story" data-confirm="Build the sanitized public bundle, run verify, and deploy Family Story live to ${esc(caps.deploy_url || "Firebase Hosting")}?">Redeploy</button>` : ""}
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <strong>Audit Report</strong>
            <span class="pill ${caps.has_audit_report ? "ok" : "neutral"}">${caps.has_audit_report ? "Ready" : "Not Built"}</span>
          </div>
          <p class="muted-sm">Executive scorecard, contradictions register, and verification appendix.</p>
          <p class="muted-sm">Updated: ${esc(formatTimestamp(ts.report_updated_at))}</p>
          <div style="margin-top:0.85rem;display:flex;gap:0.45rem;flex-wrap:wrap">
            ${caps.has_audit_report ? `<button type="button" class="btn btn-subtle btn-sm" id="openReportBtn">Preview Report</button>` : ""}
            <button type="button" class="btn btn-subtle btn-sm" data-copy-wf-prompt="blind_critic">Blind Critic Prompt</button>
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <strong>GEDCOM 7.0 Export</strong>
            <span class="pill ${caps.has_gedcom ? "ok" : "neutral"}">${caps.has_gedcom ? "Ready" : "Not Exported"}</span>
          </div>
          <p class="muted-sm">Standards-compliant tree file with citations and quality scores.</p>
          <p class="muted-sm">Updated: ${esc(formatTimestamp(ts.gedcom_updated_at))}</p>
          <div style="margin-top:0.85rem">
            ${caps.has_gedcom ? `<a class="btn btn-subtle btn-sm" href="/gedcom" download="family_tree.ged">Download family_tree.ged</a>` : `<button type="button" class="btn btn-subtle btn-sm" data-run-api="/api/rebuild" data-title="Export GEDCOM 7.0">Export Now</button>`}
          </div>
        </div>
      </div>

      <div class="section-header">
        <div>
          <h2>Verification Gate &amp; Source Sync</h2>
          <p>Zero-tolerance mechanical check plus non-destructive Google Drive and local source reconciliation.</p>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-head">
            <div class="card-title-group">
              <span class="pill ${v.passed ? "ok" : "bad"}">${v.passed ? "PASSED · 0 Errors" : `FAILED · ${(v.errors || []).length} Errors`}</span>
              <h3>Mechanical Verification Gate</h3>
            </div>
            <button type="button" class="btn btn-subtle btn-sm" data-run-api="/api/verify" data-title="Mechanical Verification Gate">Re-Run Verify</button>
          </div>
          <p class="muted-sm">${esc(v.summary_line || "Checks citations, GPS math, Dual-Source contradictions, and decision locks.")}</p>

          ${
            (v.errors || []).length
              ? `<div class="callout-box bad"><strong>Errors (${v.errors.length}):</strong><ul class="detail-list" style="margin-top:0.35rem;color:var(--bad)">${v.errors.map((e) => `<li>${esc(e)}</li>`).join("")}</ul></div>`
              : ""
          }
          ${
            pii.length
              ? `<div class="callout-box warn"><strong>PII Review Warnings (${pii.length}):</strong> Review before sharing publicly.<ul class="detail-list" style="margin-top:0.35rem">${pii.map((p) => `<li><code>${esc(basename(p.path))}</code> (${esc((p.warnings || []).join(", "))})</li>`).join("")}</ul></div>`
              : ""
          }
          ${
            (v.warnings || []).length
              ? `<details style="margin-top:0.65rem"><summary>Inspect ${v.warnings.length} non-blocking warning(s)</summary><ul class="detail-list" style="margin-top:0.45rem">${v.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></details>`
              : ""
          }
        </div>

        <div class="card">
          <div class="card-head">
            <div class="card-title-group">
              <h3>Archive Sync &amp; File Health</h3>
            </div>
            ${caps.has_drive_sync ? `<button type="button" class="btn btn-primary btn-sm" data-open-drive="1">Google Drive Sync…</button>` : ""}
          </div>
          <p class="muted-sm">${esc(lastSyncText)}</p>
          <div class="stacked-bar">${barSegs}</div>
          <div class="legend-row">${legendHtml}</div>
          ${
            c.deleted_files
              ? `<div class="callout-box warn" style="margin-top:0.85rem"><strong>${c.deleted_files} tombstoned / moved source(s)</strong> (${c.cited_missing_files} cited in claims or contradictions). Cached transcriptions and thumbnails are safely preserved.</div>`
              : ""
          }
          <div style="margin-top:0.85rem;display:flex;gap:0.5rem;flex-wrap:wrap">
            <button type="button" class="btn btn-subtle btn-sm" data-run-api="/api/sync-sources" data-payload='{"dry_run":true}' data-title="Preview Local Source Reconciliation">Preview Local Sync</button>
            <button type="button" class="btn btn-subtle btn-sm" data-run-api="/api/sync-sources" data-payload='{"dry_run":false,"rebuild":true}' data-title="Reconcile Local Sources & Rebuild">Reconcile Local Sources</button>
          </div>
        </div>
      </div>

      <div class="section-header">
        <div>
          <h2>Anti-Duplication Search Log (${log.length})</h2>
          <p>Every external archival search attempted by researchers is recorded here so nothing is searched twice.</p>
        </div>
      </div>

      <div class="card table-wrap">
        <table>
          <thead><tr><th>Time</th><th>Ticket</th><th>Repository</th><th>Query</th><th>Result</th></tr></thead>
          <tbody>
            ${
              log.length
                ? log
                    .slice()
                    .reverse()
                    .map(
                      (r) => `
                        <tr>
                          <td class="muted" style="white-space:nowrap">${esc(formatTimestamp(r.ts))}</td>
                          <td><code>${esc(r.ticket_id || "—")}</code></td>
                          <td><strong>${esc(r.repository || "")}</strong></td>
                          <td>${esc(r.query || "")}</td>
                          <td><span class="pill ${r.result === "FOUND" ? "ok" : r.result === "NIL" ? "neutral" : "warn"}">${esc(r.result || "")}</span></td>
                        </tr>
                      `
                    )
                    .join("")
                : `<tr><td colspan="5" class="muted">No external searches logged yet.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;

    const repBtn = document.getElementById("openReportBtn");
    if (repBtn) repBtn.addEventListener("click", openAuditReport);
  }

  function openDriveModal() {
    const wf = STATE?.workflow || {};
    const ls = wf.last_sync;
    const box = document.getElementById("driveLastSyncSummary");
    if (ls) {
      const cnt = ls.counts || {};
      box.innerHTML = `<strong>Last Sync:</strong> ${esc(formatTimestamp(ls.ts))} — <strong>+${cnt.added || 0}</strong> added, <strong>${cnt.moved || 0}</strong> moved, <strong>${cnt.deleted || 0}</strong> removed, <strong>${cnt.modified_in_place || 0}</strong> modified.`;
    } else {
      box.textContent = "No previous Drive sync recorded in sync_history.jsonl.";
    }
    openModal("driveModal");
  }

  async function openAuditReport() {
    try {
      const res = await fetch("/api/report");
      const data = await res.json();
      if (!data.exists) {
        showToast("AUDIT_REPORT.md has not been generated yet.", "default");
        return;
      }
      openReaderModal(
        "Genealogy Audit Report",
        `Updated ${formatTimestamp(data.updated_at)} · 06_published/AUDIT_REPORT.md`,
        data.markdown
      );
    } catch {
      showToast("Could not load Audit Report", "bad");
    }
  }

  function render() {
    const root = document.getElementById("appRoot");
    if (!STATE) return;
    if (ACTIVE_TAB === "overview") renderOverview(root);
    else if (ACTIVE_TAB === "inbox") renderInbox(root);
    else if (ACTIVE_TAB === "contradictions") renderContradictions(root);
    else if (ACTIVE_TAB === "merges") renderMerges(root);
    else if (ACTIVE_TAB === "research") renderResearch(root);
    else if (ACTIVE_TAB === "dna") renderDna(root);
    else renderHealth(root);
  }

  async function fetchState(silent = false) {
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      STATE = await res.json();
      updateChrome();
      render();
      if (!silent) showToast("Workspace state refreshed", "ok");
    } catch (err) {
      document.getElementById("appRoot").innerHTML = `
        <div class="card empty-state">
          <h3>Workbench Server Not Running</h3>
          <p>Open this dashboard via the local Genealogy Workforce server so it can read live state and save your decisions:</p>
          <pre class="code-box mono-sm" style="max-width:640px;margin:1rem auto;text-align:left">python3 ~/.gemini/config/plugins/genealogy-workforce/cli/gw.py workbench --workspace "&lt;your-workspace&gt;" --port 8765</pre>
        </div>
      `;
    }
  }

  /* ============================================================
     EVENT DELEGATION
     ============================================================ */
  document.addEventListener("click", (e) => {
    const target = e.target.closest("[data-close-modal]");
    if (target) {
      closeModal(target.dataset.closeModal);
      return;
    }

    if (e.target.classList.contains("modal-backdrop")) {
      e.target.classList.add("hidden");
      return;
    }

    const stageBtn = e.target.closest("[data-select-stage]");
    if (stageBtn) {
      SELECTED_STAGE_ID = stageBtn.dataset.selectStage;
      render();
      return;
    }

    const tabJump = e.target.closest("[data-goto-tab]");
    if (tabJump) {
      let preset = null;
      if (tabJump.dataset.preset) {
        try { preset = JSON.parse(tabJump.dataset.preset); } catch {}
      }
      switchTab(tabJump.dataset.gotoTab, preset);
      return;
    }

    const driveOpen = e.target.closest("[data-open-drive]");
    if (driveOpen) {
      openDriveModal();
      return;
    }

    const driveModeBtn = e.target.closest("[data-drive-mode]");
    if (driveModeBtn) {
      const mode = driveModeBtn.dataset.driveMode;
      closeModal("driveModal");
      if (mode === "dry_run") {
        runLiveApi("/api/pull-drive", { dry_run: true }, "Google Drive Sync Preview (Dry Run)");
      } else if (mode === "copy") {
        runLiveApi("/api/pull-drive", { dry_run: false, copy_only: true }, "Google Drive Pull (Add & Update Only)");
      } else {
        if (window.confirm("Run a full one-way mirror sync from Google Drive into sources/Genealogy? Removed files will be safely tombstoned with cached extractions preserved.")) {
          runLiveApi("/api/pull-drive", { dry_run: false, copy_only: false }, "Google Drive Full Mirror Sync");
        }
      }
      return;
    }

    const apiBtn = e.target.closest("[data-run-api]");
    if (apiBtn) {
      if (apiBtn.dataset.confirm && !window.confirm(apiBtn.dataset.confirm)) {
        return;
      }
      let payload = {};
      if (apiBtn.dataset.payload) {
        try { payload = JSON.parse(apiBtn.dataset.payload); } catch {}
      }
      runLiveApi(apiBtn.dataset.runApi, payload, apiBtn.dataset.title || "Running action", apiBtn);
      return;
    }

    const promptActionBtn = e.target.closest("[data-open-prompt]");
    if (promptActionBtn && STATE?.workflow?.next_actions) {
      const act = STATE.workflow.next_actions.find((a) => a.id === promptActionBtn.dataset.openPrompt);
      if (act) {
        openPromptModal(act.title, act.why, act.prompt_text || "", act.cli_command || "");
      }
      return;
    }

    const openRep = e.target.closest("[data-open-report]");
    if (openRep) {
      openAuditReport();
      return;
    }

    const openCritic = e.target.closest("[data-open-critic-modal]");
    if (openCritic) {
      const latest = STATE?.workflow?.blind_critic?.latest;
      if (latest) {
        document.getElementById("criticScoreInput").value = latest.score ?? 9.5;
        document.getElementById("criticBlockersInput").value = latest.blockers ?? 0;
        document.getElementById("criticMajorsInput").value = latest.majors ?? 0;
        document.getElementById("criticMinorsInput").value = latest.minors ?? 0;
        document.getElementById("criticSummaryInput").value = latest.summary || "";
      }
      openModal("criticModal");
      return;
    }

    const wfPromptBtn = e.target.closest("[data-copy-wf-prompt]");
    if (wfPromptBtn && STATE?.workflow?.prompts) {
      const key = wfPromptBtn.dataset.copyWfPrompt;
      const txt = STATE.workflow.prompts[key];
      if (txt) {
        openPromptModal("Ready-to-Paste Antigravity Prompt", "Paste this into Antigravity chat to launch this agent workflow.", txt);
      }
      return;
    }

    const inboxFilter = e.target.closest("[data-inbox-filter]");
    if (inboxFilter) {
      FILTERS.inboxStatus = inboxFilter.dataset.inboxFilter;
      render();
      return;
    }

    const reviewRs = e.target.closest("[data-review-rs]");
    if (reviewRs) {
      const id = reviewRs.dataset.reviewRs;
      const status = reviewRs.dataset.reviewStatus;
      postDecision(
        { action: "review_research_source", target_id: id, status },
        status === "accepted" ? `Accepted ${id} into your archive` : `Quarantined ${id}`
      );
      return;
    }

    const contraSt = e.target.closest("[data-contra-status]");
    if (contraSt) {
      FILTERS.contraStatus = contraSt.dataset.contraStatus;
      render();
      return;
    }

    const adjBtn = e.target.closest("[data-adjudicate-id]");
    if (adjBtn) {
      const id = adjBtn.dataset.adjudicateId;
      const sideIdx = Number(adjBtn.dataset.adjudicateSide) + 1;
      const val = adjBtn.dataset.adjudicateVal || "";
      const rationale = window.prompt(
        `Locking Side ${sideIdx} (${val || "selected value"}) for ${id}.\nOptional rationale (leave blank for default):`,
        `Accepted Side ${sideIdx} in Researcher Workbench`
      );
      if (rationale === null) return;
      postDecision(
        {
          action: "adjudicate_contradiction",
          target_id: id,
          accepted_value: val,
          rationale: rationale.trim() || `Accepted Side ${sideIdx} in Researcher Workbench`,
          lock: true,
        },
        `Locked resolution for ${id}`
      );
      return;
    }

    const mergeFilter = e.target.closest("[data-merge-filter]");
    if (mergeFilter) {
      FILTERS.mergeStatus = mergeFilter.dataset.mergeFilter;
      render();
      return;
    }

    const toggleMergeInv = e.target.closest("[data-toggle-merge-inv]");
    if (toggleMergeInv) {
      const key = toggleMergeInv.dataset.toggleMergeInv;
      if (EXPANDED_MERGES.has(key)) {
        EXPANDED_MERGES.delete(key);
      } else {
        EXPANDED_MERGES.add(key);
      }
      render();
      return;
    }

    const mergeSub = e.target.closest("[data-merge-subtab]");
    if (mergeSub) {
      MERGE_SUBTABS[mergeSub.dataset.mergeSubtab] = mergeSub.dataset.sub;
      render();
      return;
    }

    const inspectPerson = e.target.closest("[data-inspect-person]");
    if (inspectPerson) {
      const isModalOpen = !document.getElementById("personModal").classList.contains("hidden");
      if (!isModalOpen) PERSON_MODAL_HISTORY = [];
      openPersonModal(inspectPerson.dataset.inspectPerson, true);
      return;
    }

    const readPa = e.target.closest("[data-read-pa]");
    if (readPa) {
      openProofArgumentModal(readPa.dataset.readPa);
      return;
    }

    const extBtn = e.target.closest("[data-open-extraction]");
    if (extBtn) {
      openSourceExtraction(extBtn.dataset.openExtraction, extBtn.dataset.sourceTitle || "Source Transcript");
      return;
    }

    const mergeBtn = e.target.closest("[data-merge-decision]");
    if (mergeBtn) {
      const fromId = mergeBtn.dataset.mergeFrom;
      const toId = mergeBtn.dataset.mergeTo;
      const fromName = mergeBtn.dataset.mergeFromName || fromId;
      const toName = mergeBtn.dataset.mergeToName || toId;
      const decision = mergeBtn.dataset.mergeDecision;
      if (decision === "merge") {
        if (!window.confirm(`Merge "${toName}" (${toId}) into "${fromName}" (${fromId})? This decision will be locked in human_input/decisions.jsonl.`)) {
          return;
        }
      }
      postDecision(
        {
          action: "resolve_merge",
          pair: [fromId, toId],
          decision,
          canonical_id: fromId,
        },
        decision === "merge" ? `Merged ${toId} into ${fromId}` : `Marked ${fromId} and ${toId} as distinct people`
      );
      return;
    }

    const queueBtn = e.target.closest("[data-queue-research]");
    if (queueBtn) {
      queueResearch(queueBtn.dataset.queueResearch, queueBtn.dataset.queueNotes || "");
      return;
    }

    const rsubBtn = e.target.closest("[data-rsub]");
    if (rsubBtn) {
      FILTERS.researchSub = rsubBtn.dataset.rsub;
      render();
      return;
    }

    const rtierBtn = e.target.closest("[data-rtier]");
    if (rtierBtn) {
      FILTERS.researchTier = rtierBtn.dataset.rtier;
      render();
      return;
    }

    const dnaFilterBtn = e.target.closest("[data-dna-filter]");
    if (dnaFilterBtn) {
      FILTERS.dnaFilter = dnaFilterBtn.dataset.dnaFilter;
      render();
      return;
    }

    const pktBtn = e.target.closest("[data-read-packet]");
    if (pktBtn) {
      const hp = (STATE.human_packets || [])[Number(pktBtn.dataset.readPacket)];
      if (hp) {
        openReaderModal(hp.filename, "05_research_log/human_packets/" + hp.filename, hp.content);
      }
      return;
    }

    const zoomImg = e.target.closest("[data-zoom-src]");
    if (zoomImg) {
      openLightbox(zoomImg.dataset.zoomSrc, zoomImg.dataset.zoomCaption);
    }
  });

  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("verifyPillBtn").addEventListener("click", () => switchTab("health"));
  document.getElementById("driveSyncBtn").addEventListener("click", openDriveModal);
  document.getElementById("refreshBtn").addEventListener("click", () => fetchState(false));

  document.getElementById("consoleCloseBtn").addEventListener("click", () => {
    document.getElementById("consoleDrawer").classList.add("hidden");
  });
  document.getElementById("consoleCopyBtn").addEventListener("click", () => {
    copyText(document.getElementById("consoleBody").textContent || "", "Output copied");
  });
  document.getElementById("promptCopyMainBtn").addEventListener("click", () => {
    copyText(CURRENT_PROMPT.text, "Antigravity prompt copied!");
  });
  document.getElementById("promptCopyCliBtn").addEventListener("click", () => {
    copyText(CURRENT_PROMPT.cli, "CLI command copied!");
  });
  document.getElementById("readerCopyBtn").addEventListener("click", () => {
    copyText(CURRENT_READER_TEXT, "Document text copied");
  });
  document.getElementById("personModalBackBtn").addEventListener("click", () => {
    if (PERSON_MODAL_HISTORY.length > 1) {
      PERSON_MODAL_HISTORY.pop();
      openPersonModal(PERSON_MODAL_HISTORY[PERSON_MODAL_HISTORY.length - 1], false);
    }
  });

  document.getElementById("criticForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      score: parseFloat(document.getElementById("criticScoreInput").value),
      blockers: parseInt(document.getElementById("criticBlockersInput").value || "0", 10),
      majors: parseInt(document.getElementById("criticMajorsInput").value || "0", 10),
      minors: parseInt(document.getElementById("criticMinorsInput").value || "0", 10),
      summary: document.getElementById("criticSummaryInput").value.trim(),
    };
    try {
      const res = await fetch("/api/log-critic", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || data.ok === false) {
        showToast("Error: " + (data.error || "failed to log review"), "bad");
        return;
      }
      STATE = data.state;
      closeModal("criticModal");
      updateChrome();
      render();
      const passed = data.recorded?.passed;
      showToast(
        passed
          ? `Blind Critic PASSED (${data.recorded.score}/10, 0 blockers) recorded!`
          : `Blind Critic review logged (${data.recorded.score}/10, ${data.recorded.blockers} blockers)`,
        passed ? "ok" : "bad"
      );
    } catch {
      showToast("Network error logging Blind Critic result", "bad");
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      // Close topmost open modal only so layered modals (e.g. Lightbox/Reader over Person Dossier) unwind cleanly
      const modalOrder = ["lightboxModal", "criticModal", "readerModal", "promptModal", "driveModal", "personModal"];
      for (const id of modalOrder) {
        const el = document.getElementById(id);
        if (el && !el.classList.contains("hidden")) {
          closeModal(id);
          break;
        }
      }
    }
  });

  fetchState(true);
})();
