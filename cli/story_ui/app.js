(() => {
  "use strict";

  const DATA = window.FAMILY_STORY_DATA || {};
  let activeTab = "tree";
  let includeResearch = true;
  let query = "";

  // Interactive Tree state
  let treeMode = "pedigree"; // "pedigree" | "hourglass"
  let maxDepth = 4; // 3..6 generations shown in pedigree
  let focusId = null;
  let selectedId = null;
  let breadcrumbs = [];
  let zoom = 1;
  let panX = 28;
  let panY = 34;
  let needsAutoCenter = true;

  let lastNodeClick = { pid: null, ts: 0 };

  function renderMd(md, compact = false) {
    const html = typeof window.renderMarkdown === "function" ? window.renderMarkdown(md) : esc(md);
    return `<div class="md-body${compact ? " compact" : ""}">${html}</div>`;
  }

  function renderBioBlock(md, compact = false) {
    const full = String(md || "").trim();
    if (!full) return "";
    // Show clean preview first if biography is very long, with expandable full Markdown (including tables)
    if (full.length > 900) {
      const cut = full.indexOf("\n## ", 300);
      if (cut > 0 && cut < full.length - 120) {
        const preview = full.slice(0, cut);
        const rest = full.slice(cut);
        return `${renderMd(preview, compact)}<details class="md-fold"><summary>Read full biography &amp; tables</summary><div style="margin-top:0.55rem">${renderMd(rest, compact)}</div></details>`;
      }
    }
    return renderMd(full, compact);
  }

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function cleanField(v) {
    const s = String(v == null ? "" : v).trim();
    return !s || s.toLowerCase() === "null" || s.toLowerCase() === "none" ? "" : s;
  }

  function humanize(str) {
    const s = cleanField(str);
    if (!s) return "";
    return s.replace(/_/g, " ").replace(/\b\w/g, (m) => m.toUpperCase());
  }

  function lifespan(p) {
    if (!p) return "";
    const b = cleanField(p.birth_year);
    const d = cleanField(p.death_year);
    if (b && d) return `${b} – ${d}`;
    if (b) return `b. ${b}`;
    if (d) return `d. ${d}`;
    return "Dates unknown";
  }

  function tierClass(tier) {
    if (!tier) return "WEAK";
    const t = String(tier).toUpperCase();
    if (t.startsWith("DISPUTED") || t.startsWith("UNSUBSTANTIATED")) return "DISPUTED";
    if (t === "STRONG" || t === "MODERATE" || t === "WEAK") return t;
    return "WEAK";
  }

  /* ============================================================
     UNIFIED FAMILY GRAPH ENGINE (links.jsonl + families/*.md)
     ============================================================ */
  function buildGraph() {
    const peopleById = {};
    for (const p of DATA.people || []) {
      if (p && p.id) peopleById[p.id] = { ...p };
    }

    const ensurePerson = (id, name) => {
      if (!id) return;
      if (!peopleById[id]) {
        peopleById[id] = {
          id,
          name: name || id,
          sex: "U",
          birth_year: "",
          death_year: "",
          lineage_branch: "",
          direct_ancestor: false,
          bio_markdown: "",
        };
      } else if (!peopleById[id].name && name) {
        peopleById[id].name = name;
      }
    };

    const parentsOf = {};
    const childrenOf = {};
    const spousesMap = {};
    const siblingsSet = {};
    const otherLinks = {};

    const addParentChild = (parId, chId) => {
      if (!parId || !chId || parId === chId) return;
      if (!parentsOf[chId]) parentsOf[chId] = new Set();
      parentsOf[chId].add(parId);
      if (!childrenOf[parId]) childrenOf[parId] = new Set();
      childrenOf[parId].add(chId);
    };

    const addSpouse = (a, b, meta = {}) => {
      if (!a || !b || a === b) return;
      for (const [u, v] of [[a, b], [b, a]]) {
        if (!spousesMap[u]) spousesMap[u] = {};
        const prev = spousesMap[u][v] || { id: v, marriage_date: "", marriage_place: "", notes: "" };
        spousesMap[u][v] = {
          id: v,
          marriage_date: prev.marriage_date || cleanField(meta.marriage_date),
          marriage_place: prev.marriage_place || cleanField(meta.marriage_place),
          notes: prev.notes || cleanField(meta.notes),
        };
      }
    };

    const addSibling = (a, b) => {
      if (!a || !b || a === b) return;
      if (!siblingsSet[a]) siblingsSet[a] = new Set();
      if (!siblingsSet[b]) siblingsSet[b] = new Set();
      siblingsSet[a].add(b);
      siblingsSet[b].add(a);
    };

    const addOther = (u, v, relType, confidence, notes) => {
      if (!u || !v || u === v) return;
      if (!otherLinks[u]) otherLinks[u] = [];
      const key = `${v}|${relType}`;
      if (!otherLinks[u].some((x) => `${x.id}|${x.rel_type}` === key)) {
        otherLinks[u].push({ id: v, rel_type: relType, confidence: confidence || "", notes: notes || "" });
      }
    };

    // 1. Ingest links.jsonl
    for (const l of DATA.links || []) {
      const a = l.from_id;
      const b = l.to_id;
      const rt = l.rel_type;
      if (!a || !b || rt === "possible_same_as") continue;
      ensurePerson(a, l.from_name);
      ensurePerson(b, l.to_name);
      if (rt === "parent_of") {
        addParentChild(a, b);
      } else if (rt === "spouse_of") {
        addSpouse(a, b, { notes: l.notes });
      } else if (rt === "sibling_of") {
        addSibling(a, b);
      } else if (rt === "stepparent_of") {
        addOther(b, a, "stepparent", l.confidence, l.notes);
        addOther(a, b, "stepchild", l.confidence, l.notes);
      } else {
        addOther(a, b, rt, l.confidence, l.notes);
        addOther(b, a, rt, l.confidence, l.notes);
      }
    }

    // 2. Ingest families/*.md (adds marriages + parent-child + sibling groupings)
    for (const fam of DATA.families || []) {
      const h = cleanField(fam.husband_id);
      const w = cleanField(fam.wife_id);
      if (h) ensurePerson(h, fam.husband_name);
      if (w) ensurePerson(w, fam.wife_name);
      if (h && w) {
        addSpouse(h, w, {
          marriage_date: fam.marriage_date,
          marriage_place: fam.marriage_place,
        });
      }
      const kids = (fam.children || []).map((c) => {
        const cid = typeof c === "string" ? c : c.person_id;
        const cname = typeof c === "object" ? c.name : cid;
        if (cid) ensurePerson(cid, cname);
        return cid;
      }).filter(Boolean);

      for (const cid of kids) {
        if (h) addParentChild(h, cid);
        if (w) addParentChild(w, cid);
      }
      for (let i = 0; i < kids.length; i++) {
        for (let j = i + 1; j < kids.length; j++) {
          addSibling(kids[i], kids[j]);
        }
      }
    }

    // Also infer siblings from shared parents
    for (const chSet of Object.values(childrenOf)) {
      const arr = Array.from(chSet);
      for (let i = 0; i < arr.length; i++) {
        for (let j = i + 1; j < arr.length; j++) {
          addSibling(arr[i], arr[j]);
        }
      }
    }

    // Sort helpers
    const sortByBirthThenName = (ids) =>
      Array.from(ids || []).sort((a, b) => {
        const pa = peopleById[a] || {};
        const pb = peopleById[b] || {};
        const ya = parseInt(cleanField(pa.birth_year), 10) || 9999;
        const yb = parseInt(cleanField(pb.birth_year), 10) || 9999;
        if (ya !== yb) return ya - yb;
        return String(pa.name || a).localeCompare(String(pb.name || b));
      });

    const sortParents = (ids) =>
      Array.from(ids || []).sort((a, b) => {
        const sa = String(peopleById[a]?.sex || "U").toUpperCase();
        const sb = String(peopleById[b]?.sex || "U").toUpperCase();
        const rank = (s) => (s === "M" ? 0 : s === "F" ? 1 : 2);
        if (rank(sa) !== rank(sb)) return rank(sa) - rank(sb);
        return String(peopleById[a]?.name || a).localeCompare(String(peopleById[b]?.name || b));
      });

    const parentsList = {};
    const childrenList = {};
    const siblingsList = {};
    const spousesList = {};

    for (const id of Object.keys(peopleById)) {
      parentsList[id] = sortParents(parentsOf[id]);
      childrenList[id] = sortByBirthThenName(childrenOf[id]);
      siblingsList[id] = sortByBirthThenName(siblingsSet[id]);
      spousesList[id] = Object.values(spousesMap[id] || {});
    }

    // Claims by person + best GPS score
    const claimsByPerson = {};
    for (const cl of DATA.claims || []) {
      const pid = cl.person_id;
      if (!pid) continue;
      if (!claimsByPerson[pid]) claimsByPerson[pid] = [];
      claimsByPerson[pid].push(cl);
    }

    const bestScoreOf = (pid) => {
      const arr = claimsByPerson[pid] || [];
      if (!arr.length) return { score: null, tier: "WEAK" };
      let best = arr[0];
      for (const c of arr) {
        if ((c.score || 0) > (best.score || 0)) best = c;
      }
      return { score: best.score || 0, tier: tierClass(best.tier) };
    };

    return {
      peopleById,
      parentsList,
      childrenList,
      siblingsList,
      spousesList,
      otherLinks,
      claimsByPerson,
      bestScoreOf,
    };
  }

  const GRAPH = buildGraph();

  function detectDefaultRoot() {
    const people = Object.values(GRAPH.peopleById);
    if (!people.length) return null;

    // 1. Check Focus Person in goals.md
    const m = String(DATA.goals || "").match(/\*\*Focus Person:\*\*\s*([^\n*]+)/i);
    if (m) {
      const words = m[1].trim().toLowerCase().split(/\s+/).filter(Boolean);
      const hit = people.find((p) => {
        const nm = String(p.name || "").toLowerCase();
        return words.every((w) => nm.includes(w));
      });
      if (hit) return hit.id;
    }
    // 2. Fallback to P-0001 if present
    if (GRAPH.peopleById["P-0001"]) return "P-0001";
    // 3. Person with deepest ancestry
    const withParents = people.filter((p) => (GRAPH.parentsList[p.id] || []).length > 0);
    return (withParents[0] || people[0]).id;
  }

  const ROOT_ID = detectDefaultRoot();
  focusId = ROOT_ID;
  selectedId = ROOT_ID;
  if (ROOT_ID) breadcrumbs = [ROOT_ID];

  /* ============================================================
     RELATIONSHIP LABELER RELATIVE TO ANY ANCHOR PERSON
     ============================================================ */
  function computeRelationshipLabels(anchorId) {
    const labels = {};
    if (!anchorId || !GRAPH.peopleById[anchorId]) return labels;
    labels[anchorId] = "Focus Person";

    const sexWord = (pid, m, f, u) => {
      const s = String(GRAPH.peopleById[pid]?.sex || "U").toUpperCase();
      return s === "M" ? m : s === "F" ? f : u;
    };

    // Spouses & siblings of anchor
    for (const sp of GRAPH.spousesList[anchorId] || []) {
      labels[sp.id] = sexWord(sp.id, "Husband", "Wife", "Spouse");
    }
    for (const sib of GRAPH.siblingsList[anchorId] || []) {
      if (!labels[sib]) labels[sib] = sexWord(sib, "Brother", "Sister", "Sibling");
    }

    // Descendants BFS
    const descQ = [{ id: anchorId, gen: 0 }];
    const descSeen = new Set([anchorId]);
    while (descQ.length) {
      const { id, gen } = descQ.shift();
      if (gen >= 4) continue;
      for (const ch of GRAPH.childrenList[id] || []) {
        if (descSeen.has(ch)) continue;
        descSeen.add(ch);
        const ng = gen + 1;
        if (!labels[ch]) {
          if (ng === 1) labels[ch] = sexWord(ch, "Son", "Daughter", "Child");
          else if (ng === 2) labels[ch] = sexWord(ch, "Grandson", "Granddaughter", "Grandchild");
          else labels[ch] = `${ng - 2}× Great-Grandchild`;
        }
        descQ.push({ id: ch, gen: ng });
      }
    }

    // Ancestors BFS with paternal/maternal side tracking
    const ancQ = [];
    for (const par of GRAPH.parentsList[anchorId] || []) {
      const s = String(GRAPH.peopleById[par]?.sex || "U").toUpperCase();
      const side = s === "M" ? "Paternal" : s === "F" ? "Maternal" : "";
      labels[par] = s === "M" ? "Father" : s === "F" ? "Mother" : "Parent";
      ancQ.push({ id: par, gen: 1, side });

      // Aunts / Uncles & 1st Cousins
      for (const sib of GRAPH.siblingsList[par] || []) {
        if (!labels[sib]) {
          const au = sexWord(sib, "Uncle", "Aunt", "Aunt/Uncle");
          labels[sib] = side ? `${side} ${au}` : au;
        }
        for (const cous of GRAPH.childrenList[sib] || []) {
          if (!labels[cous]) labels[cous] = side ? `${side} 1st Cousin` : "1st Cousin";
        }
      }
    }

    const ancSeen = new Set([anchorId, ...(GRAPH.parentsList[anchorId] || [])]);
    while (ancQ.length) {
      const { id, gen, side } = ancQ.shift();
      if (gen >= 11) continue;
      for (const par of GRAPH.parentsList[id] || []) {
        if (ancSeen.has(par)) continue;
        ancSeen.add(par);
        const ng = gen + 1;
        const base =
          ng === 2
            ? sexWord(par, "Grandfather", "Grandmother", "Grandparent")
            : ng === 3
            ? sexWord(par, "Great-Grandfather", "Great-Grandmother", "Great-Grandparent")
            : `${ng - 2}× Great-${sexWord(par, "Grandfather", "Grandmother", "Grandparent")}`;
        labels[par] = side ? `${side} ${base}` : base;
        ancQ.push({ id: par, gen: ng, side });
      }
    }

    return labels;
  }

  let ROOT_LABELS = computeRelationshipLabels(ROOT_ID);

  /* ============================================================
     EVIDENCE & CITATIONS HELPERS
     ============================================================ */
  function activeClaims() {
    return (DATA.claims || []).filter((c) => {
      const evs = (c.evidence || []).filter(
        (e) => e.review_status !== "quarantined" && (includeResearch || e.origin !== "agent_research")
      );
      if (evs.length === 0 && (c.evidence || []).length > 0 && !includeResearch) return false;
      if (query && activeTab !== "tree") {
        if (!JSON.stringify(c).toLowerCase().includes(query)) return false;
      }
      return true;
    });
  }

  function visibleEvidence(claim) {
    return (claim.evidence || []).filter(
      (e) => e.review_status !== "quarantined" && (includeResearch || e.origin !== "agent_research")
    );
  }

  function resolveSource(ev) {
    const shortHash = ev && ev.sha256 ? String(ev.sha256).slice(0, 12) : "";
    const reg = shortHash ? (DATA.source_by_hash || {})[shortHash] : null;
    const path = (reg && reg.path) || (ev && ev.source_path) || "";
    const archiveStatus = (ev && ev.archive_status) || (reg && reg.status) || "present";
    return { path, shortHash, archiveStatus };
  }

  function resolveThumb(ev) {
    const { path, shortHash } = resolveSource(ev);
    if (shortHash && (DATA.thumb_by_hash || {})[shortHash]) {
      return DATA.thumb_by_hash[shortHash];
    }
    const bySrc = DATA.thumb_by_source || {};
    return bySrc[path] || (ev && bySrc[ev.source_path]) || null;
  }

  function openCitation(claimId, evIdx) {
    const cl = (DATA.claims || []).find((c) => c.id === claimId);
    if (!cl) return;
    const ev = visibleEvidence(cl)[evIdx];
    if (!ev) return;
    document.getElementById("citTitle").textContent = `${cl.subject} — ${humanize(cl.claim_type)}`;
    const { path, shortHash, archiveStatus } = resolveSource(ev);
    const thumb = resolveThumb(ev);
    const stBadge =
      archiveStatus === "missing_from_sources"
        ? ` <span class="badge missing">Missing from sources/ (cached)</span>`
        : archiveStatus === "source_modified_reverify"
        ? ` <span class="badge modified">Source modified — re-verify</span>`
        : "";
    let html = `<p><span class="badge">${esc(ev.source_class || "Source")}</span> <span class="badge">${esc(ev.origin || "user_archive")}</span> <span class="badge">${esc(ev.review_status || "approved")}</span>${stBadge}</p>`;
    html += `<p class="muted-sm"><strong>Path:</strong> <code>${esc(path)}</code>${shortHash ? ` <span>(${esc(shortHash)})</span>` : ""}<br/><strong>Locator:</strong> ${esc(ev.locator || "N/A")}</p>`;
    if (ev.quote) html += `<blockquote>"${esc(ev.quote)}"</blockquote>`;
    if (thumb) html += `<img class="thumb-preview" src="thumbs/${encodeURIComponent(thumb)}" alt="Source scan preview" />`;
    document.getElementById("citBody").innerHTML = html;
    document.getElementById("citationDialog").showModal();
  }

  /* ============================================================
     NAVIGATION HELPERS FOR TREE
     ============================================================ */
  function setTreeFocus(pid, pushCrumb = true) {
    if (!pid || !GRAPH.peopleById[pid]) return;
    focusId = pid;
    selectedId = pid;
    if (pushCrumb) {
      const idx = breadcrumbs.indexOf(pid);
      if (idx >= 0) breadcrumbs = breadcrumbs.slice(0, idx + 1);
      else breadcrumbs = [...breadcrumbs.slice(-6), pid];
    }
    zoom = 1;
    panX = 28;
    panY = 34;
    needsAutoCenter = true;
    if (activeTab !== "tree") switchTab("tree");
    else render();
  }

  function selectPerson(pid) {
    if (!pid || !GRAPH.peopleById[pid]) return;
    if (treeMode === "hourglass") {
      setTreeFocus(pid, true);
      return;
    }
    const now = Date.now();
    if (lastNodeClick.pid === pid && now - lastNodeClick.ts < 420) {
      lastNodeClick = { pid: null, ts: 0 };
      setTreeFocus(pid, true);
      return;
    }
    lastNodeClick = { pid, ts: now };
    selectedId = pid;

    // Update selection & inspector in-place so the Pedigree DOM stays intact for native dblclick
    const inspector = document.querySelector(".inspector-card");
    if (inspector && activeTab === "tree" && treeMode === "pedigree") {
      document.querySelectorAll(".tree-node").forEach((el) => {
        el.classList.toggle("selected", el.dataset.selectPerson === pid);
      });
      document.querySelectorAll(".tree-edge").forEach((el) => {
        el.classList.toggle("highlight", el.dataset.fromPid === pid || el.dataset.toPid === pid);
      });
      inspector.innerHTML = renderPersonInspectorHtml(pid);
      return;
    }
    render();
  }

  function switchTab(tab) {
    activeTab = tab;
    document.querySelectorAll(".nav-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === activeTab);
    });
    render();
  }

  /* ============================================================
     PEDIGREE COMPACT TREE LAYOUT
     ============================================================ */
  function layoutPedigree(rootPid, depthLimit) {
    const NODE_W = 224;
    const NODE_H = 76;
    const COL_GAP = 54;
    const ROW_GAP = 16;
    const STEP_Y = NODE_H + ROW_GAP;
    const PAD_X = 28;
    const PAD_Y = 42;

    let nextSlot = 0;
    const nodes = [];
    const edges = [];

    function visit(pid, gen, pathSet) {
      const key = `${pid}@${gen}@${nodes.length}`;
      const rawParents = (GRAPH.parentsList[pid] || []).filter((p) => !pathSet.has(p));
      const canExpand = gen < depthLimit && rawParents.length > 0;
      const hiddenParentCount = gen >= depthLimit ? rawParents.length : 0;

      let yCenter;
      const childNodes = [];
      if (canExpand) {
        const nextPath = new Set(pathSet);
        nextPath.add(pid);
        for (const parId of rawParents.slice(0, 2)) {
          childNodes.push(visit(parId, gen + 1, nextPath));
        }
        yCenter = (childNodes[0].y + childNodes[childNodes.length - 1].y) / 2;
      } else {
        yCenter = PAD_Y + nextSlot * STEP_Y;
        nextSlot += 1;
      }

      const x = PAD_X + gen * (NODE_W + COL_GAP);
      const node = {
        key,
        pid,
        gen,
        x,
        y: yCenter,
        hiddenParentCount,
        isDuplicateInTree: false,
      };
      nodes.push(node);

      for (const parNode of childNodes) {
        edges.push({ from: node, to: parNode });
      }
      return node;
    }

    if (rootPid && GRAPH.peopleById[rootPid]) {
      visit(rootPid, 0, new Set());
    }

    const seenPids = new Set();
    for (const n of nodes) {
      if (seenPids.has(n.pid)) n.isDuplicateInTree = true;
      seenPids.add(n.pid);
    }

    const maxGenSeen = nodes.reduce((m, n) => Math.max(m, n.gen), 0);
    const width = PAD_X * 2 + (maxGenSeen + 1) * NODE_W + maxGenSeen * COL_GAP + 40;
    const height = Math.max(420, PAD_Y * 2 + nextSlot * STEP_Y + 20);

    return { nodes, edges, width, height, maxGenSeen, NODE_W, NODE_H, COL_GAP, PAD_X };
  }

  /* ============================================================
     TAB 1: INTERACTIVE FAMILY TREE VIEW
     ============================================================ */
  function renderTreeTab(root) {
    if (!focusId || !GRAPH.peopleById[focusId]) {
      root.innerHTML = `<div class="card"><p class="muted">No people found in this family archive yet.</p></div>`;
      return;
    }

    const focusRelLabels = computeRelationshipLabels(focusId);
    const relLabelFor = (pid) => {
      if (focusId === ROOT_ID) return ROOT_LABELS[pid] || "";
      return focusRelLabels[pid] || ROOT_LABELS[pid] || "";
    };

    const crumbsHtml = breadcrumbs
      .map((pid, idx) => {
        const nm = GRAPH.peopleById[pid]?.name || pid;
        if (idx === breadcrumbs.length - 1) {
          return `<span class="crumb-current">${esc(nm)}</span>`;
        }
        return `<button type="button" class="crumb-btn" data-focus-person="${esc(pid)}">${esc(nm)}</button><span aria-hidden="true">›</span>`;
      })
      .join("");

    let stageContentHtml = "";
    let layout = null;

    if (treeMode === "pedigree") {
      layout = layoutPedigree(focusId, maxDepth);
      const genNames = [
        "Focus",
        "Parents",
        "Grandparents",
        "Great-Grandparents",
        "2× Great-Grandparents",
        "3× Great-Grandparents",
        "4× Great-Grandparents",
      ];

      const headersHtml = [];
      for (let g = 0; g <= layout.maxGenSeen; g++) {
        const gx = layout.PAD_X + g * (layout.NODE_W + layout.COL_GAP);
        headersHtml.push(
          `<div class="gen-header" style="left:${gx}px;width:${layout.NODE_W}px">${esc(genNames[g] || `Gen ${g}`)}</div>`
        );
      }

      const pathsHtml = layout.edges
        .map((e) => {
          const x1 = e.from.x + layout.NODE_W;
          const y1 = e.from.y + layout.NODE_H / 2;
          const x2 = e.to.x;
          const y2 = e.to.y + layout.NODE_H / 2;
          const mid = (x1 + x2) / 2;
          const isHl = e.from.pid === selectedId || e.to.pid === selectedId;
          return `<path class="tree-edge ${isHl ? "highlight" : ""}" data-from-pid="${esc(e.from.pid)}" data-to-pid="${esc(e.to.pid)}" d="M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}" />`;
        })
        .join("");

      const nodesHtml = layout.nodes
        .map((n) => {
          const p = GRAPH.peopleById[n.pid] || {};
          const scoreInfo = GRAPH.bestScoreOf(n.pid);
          const isSel = n.pid === selectedId;
          const isFoc = n.gen === 0;
          const rel = relLabelFor(n.pid);
          const gpsTxt = scoreInfo.score != null ? `GPS ${scoreInfo.score}` : "";
          const expandBtn =
            n.hiddenParentCount > 0
              ? `<button type="button" class="expand-pill" data-focus-person="${esc(n.pid)}" title="Explore ${n.hiddenParentCount} earlier ancestor(s)">+${n.hiddenParentCount}</button>`
              : "";
          return `
            <div class="tree-node tier-${esc(scoreInfo.tier)} ${isSel ? "selected" : ""} ${isFoc ? "is-focus" : ""} ${n.hiddenParentCount > 0 ? "has-expand" : ""}"
                 style="left:${n.x}px;top:${n.y}px"
                 data-select-person="${esc(n.pid)}"
                 data-dbl-focus="${esc(n.pid)}"
                 title="${esc(p.name)} — Click to inspect, double-click to center tree">
              <div class="node-name">${esc(p.name || n.pid)}</div>
              <div class="node-dates">${esc(lifespan(p))}</div>
              <div class="node-meta">
                <span class="node-rel-tag">${esc(rel || humanize(p.lineage_branch) || "Relative")}</span>
                <span>${esc(gpsTxt)}</span>
              </div>
              ${expandBtn}
            </div>
          `;
        })
        .join("");

      // Immediate family strip for the focus person (Spouses, Siblings, Children)
      const fSpouses = GRAPH.spousesList[focusId] || [];
      const fSiblings = GRAPH.siblingsList[focusId] || [];
      const fChildren = GRAPH.childrenList[focusId] || [];
      const stripParts = [];
      if (fSpouses.length) {
        stripParts.push(
          `<div class="strip-group"><span class="strip-label">Spouse${fSpouses.length > 1 ? "s" : ""}:</span>` +
            fSpouses
              .map((sp) => `<button type="button" class="person-chip" data-select-person="${esc(sp.id)}">${esc(GRAPH.peopleById[sp.id]?.name || sp.id)}</button>`)
              .join("") +
            `</div>`
        );
      }
      if (fSiblings.length) {
        stripParts.push(
          `<div class="strip-group"><span class="strip-label">Siblings:</span>` +
            fSiblings
              .map((sid) => `<button type="button" class="person-chip" data-select-person="${esc(sid)}">${esc(GRAPH.peopleById[sid]?.name || sid)}</button>`)
              .join("") +
            `</div>`
        );
      }
      if (fChildren.length) {
        stripParts.push(
          `<div class="strip-group"><span class="strip-label">Children:</span>` +
            fChildren
              .map((cid) => `<button type="button" class="person-chip" data-focus-person="${esc(cid)}">${esc(GRAPH.peopleById[cid]?.name || cid)}</button>`)
              .join("") +
            `</div>`
        );
      }

      stageContentHtml = `
        <div id="treeViewport" class="tree-viewport">
          <div id="treeCanvas" class="tree-canvas" style="width:${layout.width}px;height:${layout.height}px;transform:translate(${panX}px,${panY}px) scale(${zoom})">
            <svg class="tree-svg" width="${layout.width}" height="${layout.height}">${pathsHtml}</svg>
            ${headersHtml.join("")}
            ${nodesHtml}
          </div>
        </div>
        ${stripParts.length ? `<div class="family-strip">${stripParts.join("")}</div>` : ""}
        <div class="tree-legend">
          <div class="legend-dots">
            <span class="legend-dot"><i style="background:var(--strong)"></i>Strong GPS (80+)</span>
            <span class="legend-dot"><i style="background:var(--mod)"></i>Moderate (65–79)</span>
            <span class="legend-dot"><i style="background:var(--weak)"></i>Weak / Needs Sources</span>
            <span class="legend-dot"><i style="background:var(--disp)"></i>Disputed</span>
          </div>
          <span>Drag to pan · Click any person to view relationships &amp; sources · Double-click to re-center</span>
        </div>
      `;
    } else {
      stageContentHtml = renderHourglassHtml(focusId, relLabelFor);
    }

    const inspectorHtml = renderPersonInspectorHtml(selectedId || focusId);

    root.innerHTML = `
      <div class="tree-workspace">
        <section class="tree-stage-card">
          <div class="tree-toolbar">
            <div class="toolbar-group">
              <div class="segmented" role="tablist">
                <button type="button" class="seg-btn ${treeMode === "pedigree" ? "active" : ""}" data-tree-mode="pedigree">Pedigree Chart</button>
                <button type="button" class="seg-btn ${treeMode === "hourglass" ? "active" : ""}" data-tree-mode="hourglass">Family Focus</button>
              </div>
              ${
                treeMode === "pedigree"
                  ? `<select id="depthSelect" class="select-sm" aria-label="Generations to display">
                      <option value="3" ${maxDepth === 3 ? "selected" : ""}>3 Generations</option>
                      <option value="4" ${maxDepth === 4 ? "selected" : ""}>4 Generations</option>
                      <option value="5" ${maxDepth === 5 ? "selected" : ""}>5 Generations</option>
                      <option value="6" ${maxDepth === 6 ? "selected" : ""}>6 Generations</option>
                    </select>`
                  : ""
              }
            </div>

            <div class="toolbar-group">
              ${
                treeMode === "pedigree"
                  ? `<button type="button" class="btn btn-xs btn-subtle" id="zoomOutBtn" title="Zoom out">−</button>
                     <span id="zoomVal" class="muted-sm" style="min-width:38px;text-align:center">${Math.round(zoom * 100)}%</span>
                     <button type="button" class="btn btn-xs btn-subtle" id="zoomInBtn" title="Zoom in">+</button>
                     <button type="button" class="btn btn-xs btn-subtle" id="fitTreeBtn">Fit</button>`
                  : ""
              }
              ${
                focusId !== ROOT_ID && ROOT_ID
                  ? `<button type="button" class="btn btn-xs btn-primary" data-reset-root="1">Back to ${esc(GRAPH.peopleById[ROOT_ID]?.name?.split(" ")[0] || "Root")}</button>`
                  : ""
              }
            </div>
          </div>

          <div class="breadcrumb-bar">
            <span>Path:</span>
            ${crumbsHtml}
          </div>

          ${stageContentHtml}
        </section>

        <aside class="inspector-card">${inspectorHtml}</aside>
      </div>
    `;

    if (treeMode === "pedigree") {
      wirePedigreeInteractions(layout);
    }
  }

  function renderHourglassHtml(pid, relLabelFor) {
    const p = GRAPH.peopleById[pid] || {};
    const parents = GRAPH.parentsList[pid] || [];
    const spouses = GRAPH.spousesList[pid] || [];
    const siblings = GRAPH.siblingsList[pid] || [];
    const children = GRAPH.childrenList[pid] || [];
    const others = GRAPH.otherLinks[pid] || [];

    const parentCards = parents.length
      ? parents
          .map((parId) => {
            const par = GRAPH.peopleById[parId] || {};
            const gpars = GRAPH.parentsList[parId] || [];
            const role = String(par.sex || "").toUpperCase() === "M" ? "Father" : String(par.sex || "").toUpperCase() === "F" ? "Mother" : "Parent";
            return `
              <div class="hg-card" data-focus-person="${esc(parId)}">
                <div class="hg-card-role">${esc(role)}</div>
                <div class="hg-card-name">${esc(par.name || parId)}</div>
                <div class="hg-card-sub">${esc(lifespan(par))}</div>
                ${
                  gpars.length
                    ? `<div class="hg-mini-chips">${gpars
                        .map((gp) => `<button type="button" class="person-chip" data-focus-person="${esc(gp)}">↑ ${esc(GRAPH.peopleById[gp]?.name || gp)}</button>`)
                        .join("")}</div>`
                    : ""
                }
              </div>
            `;
          })
          .join("")
      : `<div class="muted-sm">No parents recorded yet for ${esc(p.name || pid)}.</div>`;

    const spouseBlocks = spouses.length
      ? spouses
          .map((sp) => {
            const spP = GRAPH.peopleById[sp.id] || {};
            const marDetails = [sp.marriage_date ? `m. ${sp.marriage_date}` : "", sp.marriage_place].filter(Boolean).join(" · ");
            return `
              <div class="hg-card" style="max-width:none" data-focus-person="${esc(sp.id)}">
                <div class="hg-card-role">Spouse</div>
                <div class="hg-card-name">${esc(spP.name || sp.id)}</div>
                <div class="hg-card-sub">${esc(lifespan(spP))}${marDetails ? `<br/>${esc(marDetails)}` : ""}</div>
              </div>
            `;
          })
          .join("")
      : `<div class="hg-card" style="max-width:none;cursor:default;opacity:0.75"><div class="hg-card-role">Spouse</div><div class="hg-card-sub">No spouse recorded</div></div>`;

    const siblingHtml = siblings.length
      ? `<div>
          <div class="hg-tier-label">Siblings (${siblings.length})</div>
          <div class="hg-row" style="justify-content:flex-start">
            ${siblings
              .map((sid) => {
                const sp = GRAPH.peopleById[sid] || {};
                return `<button type="button" class="person-chip" data-focus-person="${esc(sid)}">${esc(sp.name || sid)} <span class="muted">(${esc(lifespan(sp))})</span></button>`;
              })
              .join("")}
          </div>
        </div>`
      : "";

    const childCards = children.length
      ? children
          .map((cid) => {
            const ch = GRAPH.peopleById[cid] || {};
            const gkids = GRAPH.childrenList[cid] || [];
            return `
              <div class="hg-card" data-focus-person="${esc(cid)}">
                <div class="hg-card-role">Child</div>
                <div class="hg-card-name">${esc(ch.name || cid)}</div>
                <div class="hg-card-sub">${esc(lifespan(ch))}</div>
                ${
                  gkids.length
                    ? `<div class="hg-mini-chips">${gkids
                        .slice(0, 4)
                        .map((gk) => `<button type="button" class="person-chip" data-focus-person="${esc(gk)}">↓ ${esc(GRAPH.peopleById[gk]?.name || gk)}</button>`)
                        .join("")}</div>`
                    : ""
                }
              </div>
            `;
          })
          .join("")
      : `<div class="muted-sm">No children recorded for ${esc(p.name || pid)}.</div>`;

    const otherHtml = others.length
      ? `<div>
          <div class="hg-tier-label">DNA Matches &amp; Associates (${others.length})</div>
          <div class="hg-row" style="justify-content:flex-start">
            ${others
              .map((o) => {
                const op = GRAPH.peopleById[o.id] || {};
                return `<button type="button" class="person-chip" data-focus-person="${esc(o.id)}"><span class="badge">${esc(humanize(o.rel_type))}</span> ${esc(op.name || o.id)}</button>`;
              })
              .join("")}
          </div>
        </div>`
      : "";

    return `
      <div class="hourglass-wrap">
        <div>
          <div class="hg-tier-label">Parents &amp; Grandparents</div>
          <div class="hg-row">${parentCards}</div>
        </div>

        <div>
          <div class="hg-tier-label">Selected Person &amp; Spouse</div>
          <div class="hg-center-grid">
            <div class="hg-card center-focus" style="cursor:default">
              <div class="hg-card-role">${esc(relLabelFor(pid) || "Selected Person")}</div>
              <div class="hg-card-name" style="font-size:1.35rem">${esc(p.name || pid)}</div>
              <div class="hg-card-sub">${esc(lifespan(p))}${cleanField(p.lineage_branch) ? ` · ${esc(humanize(p.lineage_branch))}` : ""}</div>
            </div>
            <div style="display:flex;flex-direction:column;gap:0.65rem">${spouseBlocks}</div>
          </div>
        </div>

        ${siblingHtml}

        <div>
          <div class="hg-tier-label">Children (${children.length})</div>
          <div class="hg-row">${childCards}</div>
        </div>

        ${otherHtml}
      </div>
    `;
  }

  function renderPersonInspectorHtml(pid) {
    const p = GRAPH.peopleById[pid];
    if (!p) return `<p class="muted">Select any person on the tree to explore their relationships and verified sources.</p>`;

    const rootRel = ROOT_LABELS[pid] || "";
    const parents = GRAPH.parentsList[pid] || [];
    const spouses = GRAPH.spousesList[pid] || [];
    const siblings = GRAPH.siblingsList[pid] || [];
    const children = GRAPH.childrenList[pid] || [];
    const others = GRAPH.otherLinks[pid] || [];
    const pClaims = (GRAPH.claimsByPerson[pid] || []).filter((c) => {
      const evs = visibleEvidence(c);
      return evs.length > 0 || (c.evidence || []).length === 0 || includeResearch;
    });

    const renderRelButtons = (ids, roleFn) =>
      ids
        .map((id) => {
          const rp = GRAPH.peopleById[id] || {};
          const role = roleFn ? roleFn(rp, id) : "";
          return `
            <button type="button" class="rel-item" data-focus-person="${esc(id)}">
              <span class="rel-item-main">
                <span class="rel-item-name">${esc(rp.name || id)}</span>
                <span class="rel-item-sub">${role ? `${esc(role)} · ` : ""}${esc(lifespan(rp))}</span>
              </span>
              <span class="muted" aria-hidden="true">→</span>
            </button>
          `;
        })
        .join("");

    const spousesHtml = spouses
      .map((sp) => {
        const rp = GRAPH.peopleById[sp.id] || {};
        const mar = [sp.marriage_date ? `m. ${sp.marriage_date}` : "", sp.marriage_place].filter(Boolean).join(", ");
        return `
          <button type="button" class="rel-item" data-focus-person="${esc(sp.id)}">
            <span class="rel-item-main">
              <span class="rel-item-name">${esc(rp.name || sp.id)}</span>
              <span class="rel-item-sub">${esc(lifespan(rp))}${mar ? ` · ${esc(mar)}` : ""}</span>
            </span>
            <span class="muted" aria-hidden="true">→</span>
          </button>
        `;
      })
      .join("");

    const othersHtml = others
      .map((o) => {
        const rp = GRAPH.peopleById[o.id] || {};
        return `
          <button type="button" class="rel-item" data-focus-person="${esc(o.id)}">
            <span class="rel-item-main">
              <span class="rel-item-name">${esc(rp.name || o.id)}</span>
              <span class="rel-item-sub">${esc(humanize(o.rel_type))}${o.notes ? ` — ${esc(o.notes.slice(0, 95))}` : ""}</span>
            </span>
            <span class="muted" aria-hidden="true">→</span>
          </button>
        `;
      })
      .join("");

    const claimsHtml = pClaims
      .map((cl) => {
        const tc = tierClass(cl.tier);
        const evs = visibleEvidence(cl);
        const hasRes = evs.some((e) => e.origin === "agent_research");
        const btns = evs
          .map((e, i) => {
            const { path, archiveStatus } = resolveSource(e);
            const label = path ? path.split("/").pop() : e.source_id || "Source";
            const warnCls = archiveStatus !== "present" ? " cit-warn" : "";
            const warnPrefix = archiveStatus === "missing_from_sources" ? "⚠ " : archiveStatus === "source_modified_reverify" ? "↻ " : "";
            return `<button type="button" class="cit-btn${warnCls}" data-open-cit="${esc(cl.id)}" data-cit-idx="${i}">[${i + 1}] ${warnPrefix}${esc(label)}</button>`;
          })
          .join("");
        return `
          <div class="claim-mini tier-${tc}">
            <div style="display:flex;flex-wrap:wrap;gap:0.35rem;margin-bottom:0.25rem">
              <span class="badge ${tc}">${cl.score || 0}/100 ${esc(cl.tier)}</span>
              ${hasRes ? `<span class="badge research">Agent Research</span>` : ""}
            </div>
            <div><strong>${esc(humanize(cl.claim_type))}:</strong> ${esc(cl.assertion || cl.value || "")}</div>
            ${btns ? `<div>${btns}</div>` : ""}
          </div>
        `;
      })
      .join("");

    return `
      <div class="inspector-head">
        <div class="inspector-rel">${esc(rootRel || humanize(p.lineage_branch) || "Family Member")}</div>
        <h2>${esc(p.name || pid)}</h2>
        <div class="inspector-dates">
          ${esc(lifespan(p))}${p.direct_ancestor ? ` · <span class="badge direct">Direct Ancestor</span>` : ""}
        </div>
        <div class="inspector-actions">
          ${pid !== focusId ? `<button type="button" class="btn btn-primary btn-sm" data-focus-person="${esc(pid)}">Focus Tree Here</button>` : `<span class="badge direct">Current Tree Focus</span>`}
          ${treeMode === "pedigree" ? `<button type="button" class="btn btn-subtle btn-sm" data-open-hourglass="${esc(pid)}">Family Focus View</button>` : ""}
        </div>
      </div>

      ${
        parents.length
          ? `<div class="rel-section"><h3 class="rel-section-title">Parents (${parents.length})</h3><div class="rel-list">${renderRelButtons(parents, (rp) => (rp.sex === "M" ? "Father" : rp.sex === "F" ? "Mother" : "Parent"))}</div></div>`
          : ""
      }
      ${
        spouses.length
          ? `<div class="rel-section"><h3 class="rel-section-title">Spouse${spouses.length > 1 ? "s" : ""} (${spouses.length})</h3><div class="rel-list">${spousesHtml}</div></div>`
          : ""
      }
      ${
        siblings.length
          ? `<div class="rel-section"><h3 class="rel-section-title">Siblings (${siblings.length})</h3><div class="rel-list">${renderRelButtons(siblings)}</div></div>`
          : ""
      }
      ${
        children.length
          ? `<div class="rel-section"><h3 class="rel-section-title">Children (${children.length})</h3><div class="rel-list">${renderRelButtons(children)}</div></div>`
          : ""
      }
      ${
        others.length
          ? `<div class="rel-section"><h3 class="rel-section-title">DNA Matches &amp; Associates (${others.length})</h3><div class="rel-list">${othersHtml}</div></div>`
          : ""
      }
      ${
        p.bio_markdown
          ? `<div class="rel-section"><h3 class="rel-section-title">Biography Notes</h3>${renderBioBlock(p.bio_markdown, true)}</div>`
          : ""
      }
      ${
        pClaims.length
          ? `<div class="rel-section"><h3 class="rel-section-title">Verified Claims &amp; Sources (${pClaims.length})</h3>${claimsHtml}</div>`
          : ""
      }
    `;
  }

  function wirePedigreeInteractions(layout) {
    const vp = document.getElementById("treeViewport");
    const canvas = document.getElementById("treeCanvas");
    if (!vp || !canvas) return;

    const applyTransform = () => {
      canvas.style.transform = `translate(${panX}px, ${panY}px) scale(${zoom})`;
      const zv = document.getElementById("zoomVal");
      if (zv) zv.textContent = `${Math.round(zoom * 100)}%`;
    };

    const fitToViewport = () => {
      const vw = vp.clientWidth || 800;
      const vh = vp.clientHeight || 600;
      const scaleX = (vw - 44) / layout.width;
      const scaleY = (vh - 56) / layout.height;
      zoom = Math.max(0.32, Math.min(1.0, Math.min(scaleX, scaleY)));
      panX = Math.max(18, (vw - layout.width * zoom) / 2);
      panY = Math.max(18, (vh - layout.height * zoom) / 2);
      applyTransform();
    };

    const centerOnFocusNode = () => {
      const vw = vp.clientWidth || 800;
      const vh = vp.clientHeight || 600;
      const rootNode = layout.nodes.find((n) => n.gen === 0);
      zoom = layout.maxGenSeen >= 3 ? 0.85 : 0.95;
      if (rootNode) {
        panX = 24;
        panY = Math.round(vh / 2 - (rootNode.y + layout.NODE_H / 2) * zoom);
      } else {
        fitToViewport();
        return;
      }
      applyTransform();
    };

    if (needsAutoCenter) {
      needsAutoCenter = false;
      centerOnFocusNode();
    }

    let dragging = false;
    let capturedId = null;
    let startX = 0;
    let startY = 0;
    let origX = 0;
    let origY = 0;
    let moved = false;

    vp.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || e.target.closest("button")) return;
      dragging = true;
      moved = false;
      capturedId = e.pointerId;
      startX = e.clientX;
      startY = e.clientY;
      origX = panX;
      origY = panY;
    });

    vp.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (!moved && Math.hypot(dx, dy) > 5) {
        moved = true;
        vp.classList.add("dragging");
        try { vp.setPointerCapture(capturedId); } catch {}
      }
      if (moved) {
        panX = origX + dx;
        panY = origY + dy;
        applyTransform();
      }
    });

    const endDrag = () => {
      if (moved && capturedId != null) {
        try { vp.releasePointerCapture(capturedId); } catch {}
      }
      dragging = false;
      capturedId = null;
      vp.classList.remove("dragging");
    };
    vp.addEventListener("pointerup", endDrag);
    vp.addEventListener("pointercancel", endDrag);

    vp.addEventListener("click", (e) => {
      if (moved) {
        e.stopPropagation();
        moved = false;
      }
    }, true);

    vp.addEventListener(
      "wheel",
      (e) => {
        if (!e.ctrlKey && !e.metaKey) {
          panX -= e.deltaX;
          panY -= e.deltaY;
          applyTransform();
          e.preventDefault();
          return;
        }
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.1 : 0.9;
        const nextZoom = Math.max(0.32, Math.min(1.6, zoom * factor));
        const rect = vp.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        panX = mx - ((mx - panX) / zoom) * nextZoom;
        panY = my - ((my - panY) / zoom) * nextZoom;
        zoom = nextZoom;
        applyTransform();
      },
      { passive: false }
    );

    const depthSel = document.getElementById("depthSelect");
    if (depthSel) {
      depthSel.addEventListener("change", (e) => {
        maxDepth = Number(e.target.value) || 4;
        needsAutoCenter = true;
        render();
      });
    }
    const zin = document.getElementById("zoomInBtn");
    const zout = document.getElementById("zoomOutBtn");
    const fitBtn = document.getElementById("fitTreeBtn");
    if (zin) zin.addEventListener("click", () => { zoom = Math.min(1.6, zoom * 1.15); applyTransform(); });
    if (zout) zout.addEventListener("click", () => { zoom = Math.max(0.35, zoom / 1.15); applyTransform(); });
    if (fitBtn) fitBtn.addEventListener("click", fitToViewport);
  }

  /* ============================================================
     TAB 2: OVERVIEW
     ============================================================ */
  function renderOverview(root) {
    const claims = activeClaims();
    const strong = claims.filter((c) => c.tier === "STRONG").length;
    const openConf = (DATA.contradictions || []).filter((x) => x.status !== "resolved").length;
    const ah = DATA.archive_health || {};
    const delNote = ah.deleted_files_count ? ` · ${ah.deleted_files_count} tombstoned` : "";

    let html = `<div class="grid">
      <div class="card"><div class="muted-sm">People</div><p style="font-size:1.85rem;font-weight:700;margin:0.2rem 0">${(DATA.people || []).length}</p><p class="muted-sm" style="margin:0">${(DATA.families || []).length} family units mapped</p></div>
      <div class="card"><div class="muted-sm">Audited Claims</div><p style="font-size:1.85rem;font-weight:700;margin:0.2rem 0">${claims.length}</p><p class="muted-sm" style="margin:0">${strong} STRONG (85–100 GPS)</p></div>
      <div class="card"><div class="muted-sm">Open Conflicts</div><p style="font-size:1.85rem;font-weight:700;margin:0.2rem 0">${openConf}</p><p class="muted-sm" style="margin:0">Tracked transparently</p></div>
      <div class="card"><div class="muted-sm">Archive Files</div><p style="font-size:1.85rem;font-weight:700;margin:0.2rem 0">${(ah.total_real_files || 0).toLocaleString()}</p><p class="muted-sm" style="margin:0">100% accounted for${delNote}</p></div>
    </div>`;

    if (DATA.goals) {
      html += `<div class="card" style="margin-top:1rem">${renderMd(DATA.goals)}</div>`;
    }

    const directPeople = (DATA.people || []).filter((p) => p.direct_ancestor || ROOT_LABELS[p.id]);
    const listPeople = directPeople.length ? directPeople : DATA.people || [];

    html += `<div style="display:flex;align-items:baseline;justify-content:space-between;margin:1.5rem 0 0.75rem"><h2 style="margin:0;font-family:var(--font-serif)">Direct Ancestors &amp; Key Relatives (${listPeople.length})</h2><button type="button" class="btn btn-primary btn-sm" data-goto-tab="tree">Explore Interactive Tree</button></div><div class="grid">`;
    for (const p of listPeople) {
      const scoreInfo = GRAPH.bestScoreOf(p.id);
      const rel = ROOT_LABELS[p.id] || humanize(p.lineage_branch);
      const parCount = (GRAPH.parentsList[p.id] || []).length;
      const chCount = (GRAPH.childrenList[p.id] || []).length;
      html += `
        <div class="card tier-${scoreInfo.tier}" style="cursor:pointer" data-focus-person="${esc(p.id)}">
          <div style="font-size:0.74rem;font-weight:700;color:var(--accent);text-transform:uppercase;letter-spacing:0.04em">${esc(rel || "Relative")}</div>
          <div style="font-weight:700;font-size:1rem;margin-top:0.15rem">${esc(p.name)}</div>
          <div class="muted-sm">${esc(lifespan(p))}</div>
          <div style="display:flex;flex-wrap:wrap;gap:0.35rem;margin-top:0.55rem">
            ${scoreInfo.score != null ? `<span class="badge ${scoreInfo.tier}">GPS ${scoreInfo.score}</span>` : ""}
            ${parCount ? `<span class="badge">${parCount} parent${parCount > 1 ? "s" : ""}</span>` : ""}
            ${chCount ? `<span class="badge">${chCount} child${chCount > 1 ? "ren" : ""}</span>` : ""}
          </div>
        </div>
      `;
    }
    html += `</div>`;
    root.innerHTML = html;
  }

  /* ============================================================
     TAB 3: PEOPLE & STORIES
     ============================================================ */
  function renderPeople(root) {
    const claims = activeClaims();
    const people = (DATA.people || []).filter(
      (p) => !query || JSON.stringify(p).toLowerCase().includes(query) || claims.some((c) => c.person_id === p.id)
    );
    let html = "";
    for (const p of people) {
      const pClaims = claims.filter((c) => c.person_id === p.id);
      const parents = GRAPH.parentsList[p.id] || [];
      const spouses = GRAPH.spousesList[p.id] || [];
      const children = GRAPH.childrenList[p.id] || [];
      const rel = ROOT_LABELS[p.id] || "";

      const relChips = [
        ...parents.map((id) => `<button type="button" class="person-chip" data-focus-person="${esc(id)}">↑ ${esc(GRAPH.peopleById[id]?.name || id)}</button>`),
        ...spouses.map((sp) => `<button type="button" class="person-chip" data-focus-person="${esc(sp.id)}">⚭ ${esc(GRAPH.peopleById[sp.id]?.name || sp.id)}</button>`),
        ...children.map((id) => `<button type="button" class="person-chip" data-focus-person="${esc(id)}">↓ ${esc(GRAPH.peopleById[id]?.name || id)}</button>`),
      ].join("");

      html += `<div class="card" style="margin-bottom:0.95rem">
        <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:0.6rem">
          <div>
            ${rel ? `<div style="font-size:0.74rem;font-weight:700;color:var(--accent);text-transform:uppercase;letter-spacing:0.05em">${esc(rel)}</div>` : ""}
            <h3 style="margin:0.1rem 0 0;font-family:var(--font-serif);font-size:1.25rem">${esc(p.name)} <span class="muted-sm">(${esc(lifespan(p))})</span></h3>
          </div>
          <button type="button" class="btn btn-subtle btn-sm" data-focus-person="${esc(p.id)}">View in Family Tree →</button>
        </div>
        ${relChips ? `<div style="display:flex;flex-wrap:wrap;gap:0.35rem;margin-top:0.65rem">${relChips}</div>` : ""}
        ${p.bio_markdown ? `<div style="margin-top:0.75rem">${renderBioBlock(p.bio_markdown, false)}</div>` : ""}`;

      for (const cl of pClaims) {
        const tc = tierClass(cl.tier);
        const evs = visibleEvidence(cl);
        const hasRes = evs.some((e) => e.origin === "agent_research");
        const btns = evs
          .map((e, i) => {
            const { path, archiveStatus } = resolveSource(e);
            const label = path ? path.split("/").pop() : e.source_id || "Source";
            const warnCls = archiveStatus !== "present" ? " cit-warn" : "";
            const warnPrefix = archiveStatus === "missing_from_sources" ? "⚠ " : archiveStatus === "source_modified_reverify" ? "↻ " : "";
            return `<button type="button" class="cit-btn${warnCls}" data-open-cit="${esc(cl.id)}" data-cit-idx="${i}">[${i + 1}] ${warnPrefix}${esc(label)}</button>`;
          })
          .join("");
        html += `<div class="claim-mini tier-${tc}" style="margin-top:0.65rem">
          <span class="badge ${tc}">${cl.score || 0}/100 ${esc(cl.tier)}</span>
          ${hasRes ? `<span class="badge research">Includes Agent Research</span>` : ""}
          <strong>${esc(humanize(cl.claim_type))}:</strong> ${esc(cl.assertion || "")}
          ${btns ? `<div>${btns}</div>` : ""}
        </div>`;
      }
      html += `</div>`;
    }
    root.innerHTML = html || `<div class="card"><p class="muted">No matching people or claims.</p></div>`;
  }

  /* ============================================================
     TAB 4 & 5: TIMELINE & PROOF ARGUMENTS
     ============================================================ */
  function renderTimeline(root) {
    const claims = activeClaims()
      .slice()
      .sort((a, b) => String(a.value || "9999").localeCompare(String(b.value || "9999")));
    let html = `<div class="card"><h2 style="margin-top:0;font-family:var(--font-serif)">Chronological Timeline</h2>`;
    for (const cl of claims) {
      const tc = tierClass(cl.tier);
      html += `<p style="margin:0.55rem 0"><span class="badge ${tc}">${esc(cl.value || "undated")}</span> <strong style="cursor:pointer;text-decoration:underline;text-decoration-color:var(--border-strong)" data-focus-person="${esc(cl.person_id || "")}">${esc(cl.subject)}</strong> — ${esc(cl.assertion)} <span class="muted-sm">(${cl.score || 0}/100)</span></p>`;
    }
    html += `</div>`;
    root.innerHTML = html;
  }

  function renderArguments(root) {
    const pas = DATA.proof_arguments || [];
    const html = pas
      .map(
        (pa) =>
          `<article class="card" style="margin-bottom:1.1rem">${renderMd(pa.body || `# ${pa.title || ""}`)}</article>`
      )
      .join("");
    root.innerHTML = html || `<div class="card"><p class="muted">No formal BCG Proof Arguments authored yet.</p></div>`;
  }

  function render() {
    const root = document.getElementById("app");
    if (activeTab === "tree") renderTreeTab(root);
    else if (activeTab === "overview") renderOverview(root);
    else if (activeTab === "people") renderPeople(root);
    else if (activeTab === "timeline") renderTimeline(root);
    else renderArguments(root);
  }

  /* ============================================================
     SEARCH AUTOCOMPLETE & EVENT DELEGATION
     ============================================================ */
  const searchInput = document.getElementById("searchInput");
  const searchDropdown = document.getElementById("searchDropdown");

  function updateSearchDropdown() {
    const q = searchInput.value.trim().toLowerCase();
    if (!q) {
      searchDropdown.classList.add("hidden");
      return;
    }
    const hits = Object.values(GRAPH.peopleById)
      .filter((p) => {
        const hay = `${p.name || ""} ${p.birth_year || ""} ${p.death_year || ""} ${p.lineage_branch || ""}`.toLowerCase();
        return hay.includes(q);
      })
      .slice(0, 12);

    if (!hits.length) {
      searchDropdown.innerHTML = `<div style="padding:0.6rem 0.75rem" class="muted-sm">No matching people</div>`;
      searchDropdown.classList.remove("hidden");
      return;
    }

    searchDropdown.innerHTML = hits
      .map((p) => {
        const rel = ROOT_LABELS[p.id] || humanize(p.lineage_branch);
        return `
          <button type="button" class="search-hit" data-jump-person="${esc(p.id)}">
            <strong>${esc(p.name)}</strong>
            <span>${esc(lifespan(p))}${rel ? ` · ${esc(rel)}` : ""}</span>
          </button>
        `;
      })
      .join("");
    searchDropdown.classList.remove("hidden");
  }

  searchInput.addEventListener("input", (e) => {
    query = e.target.value.trim().toLowerCase();
    updateSearchDropdown();
    if (activeTab !== "tree") render();
  });

  searchInput.addEventListener("focus", () => {
    if (searchInput.value.trim()) updateSearchDropdown();
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".search-wrap")) {
      searchDropdown.classList.add("hidden");
    }

    const jumpBtn = e.target.closest("[data-jump-person]");
    if (jumpBtn) {
      searchDropdown.classList.add("hidden");
      searchInput.value = "";
      query = "";
      setTreeFocus(jumpBtn.dataset.jumpPerson, true);
      return;
    }

    const gotoTab = e.target.closest("[data-goto-tab]");
    if (gotoTab) {
      switchTab(gotoTab.dataset.gotoTab);
      return;
    }

    const modeBtn = e.target.closest("[data-tree-mode]");
    if (modeBtn) {
      treeMode = modeBtn.dataset.treeMode;
      render();
      return;
    }

    const openHg = e.target.closest("[data-open-hourglass]");
    if (openHg) {
      treeMode = "hourglass";
      setTreeFocus(openHg.dataset.openHourglass, true);
      return;
    }

    const resetBtn = e.target.closest("[data-reset-root]");
    if (resetBtn && ROOT_ID) {
      breadcrumbs = [ROOT_ID];
      setTreeFocus(ROOT_ID, false);
      return;
    }

    const focusBtn = e.target.closest("[data-focus-person]");
    if (focusBtn) {
      const pid = focusBtn.dataset.focusPerson;
      if (pid && GRAPH.peopleById[pid]) setTreeFocus(pid, true);
      return;
    }

    const selBtn = e.target.closest("[data-select-person]");
    if (selBtn) {
      const pid = selBtn.dataset.selectPerson;
      if (pid && GRAPH.peopleById[pid]) selectPerson(pid);
      return;
    }

    const citBtn = e.target.closest("[data-open-cit]");
    if (citBtn) {
      openCitation(citBtn.dataset.openCit, Number(citBtn.dataset.citIdx));
    }
  });

  document.addEventListener("dblclick", (e) => {
    const dbl = e.target.closest("[data-dbl-focus]");
    if (dbl) {
      setTreeFocus(dbl.dataset.dblFocus, true);
    }
  });

  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("includeResearchToggle").addEventListener("change", (e) => {
    includeResearch = e.target.checked;
    render();
  });

  document.getElementById("citCloseBtn").addEventListener("click", () => {
    document.getElementById("citationDialog").close();
  });

  // Show back-to-workbench button when served from localhost workbench server
  if (window.location.protocol.startsWith("http") && window.location.pathname.startsWith("/story")) {
    document.getElementById("workbenchBackLink").classList.remove("hidden");
  }

  // Personalize title if Focus Person exists
  if (ROOT_ID && GRAPH.peopleById[ROOT_ID]) {
    document.getElementById("siteTitle").textContent = `${GRAPH.peopleById[ROOT_ID].name.split(" ").slice(-1)[0]} Family Tree & Verified History`;
  }

  render();
})();
