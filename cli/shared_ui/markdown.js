(() => {
  "use strict";

  function escHtml(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function slugifyHeading(text) {
    return String(text || "")
      .trim()
      .toLowerCase()
      .replace(/[`*_~]/g, "")
      .replace(/[^a-z0-9\s-]/g, "")
      .replace(/\s+/g, "-");
  }

  function isSafeHref(url) {
    const u = String(url || "").trim();
    if (!u) return false;
    if (u.startsWith("#") || u.startsWith("/") || u.startsWith("./") || u.startsWith("../")) return true;
    return /^(https?:|mailto:)/i.test(u);
  }

  function renderInline(rawText) {
    const codeTokens = [];
    let s = String(rawText || "");

    // Protect inline code spans first so *, _, ~ inside filenames/code stay untouched
    s = s.replace(/`([^`]+)`/g, (_m, code) => {
      const idx = codeTokens.length;
      codeTokens.push(`<code>${escHtml(code)}</code>`);
      return `\uE000CODE${idx}\uE001`;
    });

    // Escape raw HTML in remaining text
    s = escHtml(s);

    // Links: [label](url)
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+(?:\s+"[^"]*")?)\)/g, (_m, label, rawHref) => {
      const href = rawHref.replace(/\s+"[^"]*"$/, "").trim();
      if (!isSafeHref(href)) return label;
      const isExternal = /^https?:/i.test(href);
      const attrs = isExternal ? ` target="_blank" rel="noopener"` : "";
      return `<a href="${escHtml(href)}"${attrs}>${label}</a>`;
    });

    // Bold + Italic, Bold (allowing nested single-* italics), Italic, Strikethrough
    s = s.replace(/\*\*\*([^*\n]+?)\*\*\*/g, "<strong><em>$1</em></strong>");
    s = s.replace(/\*\*((?:[^*\n]|\*(?!\*))+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^\w*])\*([^*\n]+?)\*(?!\*)/g, "$1<em>$2</em>");
    s = s.replace(/~~([^~\n]+?)~~/g, "<del>$1</del>");

    // Restore inline code spans
    s = s.replace(/\uE000CODE(\d+)\uE001/g, (_m, idx) => codeTokens[Number(idx)] || "");
    return s;
  }

  function splitTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
    if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
    const cells = [];
    let cur = "";
    for (let i = 0; i < trimmed.length; i++) {
      if (trimmed[i] === "\\" && trimmed[i + 1] === "|") {
        cur += "|";
        i += 1;
      } else if (trimmed[i] === "|") {
        cells.push(cur.trim());
        cur = "";
      } else {
        cur += trimmed[i];
      }
    }
    cells.push(cur.trim());
    return cells;
  }

  function isTableSeparator(line) {
    const t = line.trim();
    if (!t.includes("|")) return false;
    const cells = splitTableRow(t);
    return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
  }

  function parseAlignments(sepLine) {
    return splitTableRow(sepLine).map((c) => {
      const left = c.startsWith(":");
      const right = c.endsWith(":");
      if (left && right) return "center";
      if (right) return "right";
      return "left";
    });
  }

  function stripFrontmatter(src) {
    const s = String(src || "");
    if (!s.startsWith("---\n") && !s.startsWith("---\r\n")) return s;
    const m = s.match(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/);
    return m ? s.slice(m[0].length) : s;
  }

  function renderMarkdown(markdownText, options = {}) {
    let text = String(markdownText || "");
    if (options.stripFrontmatter !== false) {
      text = stripFrontmatter(text);
    }
    text = text.replace(/\r\n/g, "\n").trim();
    if (!text) return "";

    const lines = text.split("\n");
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      // Blank line
      if (!trimmed) {
        i += 1;
        continue;
      }

      // Fenced code block
      const fenceMatch = trimmed.match(/^(`{3,}|~{3,})(.*)$/);
      if (fenceMatch) {
        const fence = fenceMatch[1][0];
        const fenceLen = fenceMatch[1].length;
        const lang = fenceMatch[2].trim();
        const codeLines = [];
        i += 1;
        while (i < lines.length) {
          const closeRe = new RegExp(`^\\s*${fence}{${fenceLen},}\\s*$`);
          if (closeRe.test(lines[i])) {
            i += 1;
            break;
          }
          codeLines.push(lines[i]);
          i += 1;
        }
        const cls = lang ? ` class="lang-${escHtml(lang)}"` : "";
        out.push(`<pre class="md-pre"><code${cls}>${escHtml(codeLines.join("\n"))}</code></pre>`);
        continue;
      }

      // Heading
      const headingMatch = trimmed.match(/^(#{1,6})\s+(.+?)\s*#*$/);
      if (headingMatch) {
        const level = headingMatch[1].length;
        const content = headingMatch[2];
        const slug = slugifyHeading(content);
        const tag = `h${Math.min(6, Math.max(1, level))}`;
        out.push(`<${tag} id="${escHtml(slug)}" class="md-h${level}">${renderInline(content)}</${tag}>`);
        i += 1;
        continue;
      }

      // Horizontal rule
      if (/^([-*_])(\s*\1){2,}$/.test(trimmed)) {
        out.push(`<hr class="md-hr" />`);
        i += 1;
        continue;
      }

      // GFM Pipe Table
      if (trimmed.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        const headers = splitTableRow(lines[i]);
        const aligns = parseAlignments(lines[i + 1]);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
          rows.push(splitTableRow(lines[i]));
          i += 1;
        }
        const thead = headers
          .map((h, idx) => `<th style="text-align:${aligns[idx] || "left"}">${renderInline(h)}</th>`)
          .join("");
        const tbody = rows
          .map(
            (r) =>
              `<tr>${headers
                .map((_, idx) => `<td style="text-align:${aligns[idx] || "left"}">${renderInline(r[idx] || "")}</td>`)
                .join("")}</tr>`
          )
          .join("");
        out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody></table></div>`);
        continue;
      }

      // Blockquote
      if (trimmed.startsWith(">")) {
        const qLines = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) {
          qLines.push(lines[i].trim().replace(/^>\s?/, ""));
          i += 1;
        }
        out.push(`<blockquote class="md-quote">${renderMarkdown(qLines.join("\n"), { stripFrontmatter: false })}</blockquote>`);
        continue;
      }

      // Lists (unordered & ordered, supporting nesting by leading spaces)
      const listStart = line.match(/^(\s*)([-*+]|\d+\.)\s+(.*)$/);
      if (listStart) {
        const stack = []; // [{ tag, indent }]
        const openList = (tag, indent) => {
          out.push(`<${tag} class="md-list">`);
          stack.push({ tag, indent, hasOpenLi: false });
        };
        const closeTop = () => {
          const top = stack.pop();
          if (!top) return;
          if (top.hasOpenLi) out.push("</li>");
          out.push(`</${top.tag}>`);
        };

        while (i < lines.length) {
          const cur = lines[i];
          const lm = cur.match(/^(\s*)([-*+]|\d+\.)\s+(.*)$/);
          if (!lm) break;
          const indent = lm[1].replace(/\t/g, "  ").length;
          const tag = /^\d+\.$/.test(lm[2]) ? "ol" : "ul";
          const itemText = lm[3];

          if (!stack.length) {
            openList(tag, indent);
          } else {
            while (stack.length > 1 && indent < stack[stack.length - 1].indent) {
              closeTop();
            }
            const top = stack[stack.length - 1];
            if (indent > top.indent) {
              openList(tag, indent);
            } else if (top.tag !== tag && indent === top.indent) {
              closeTop();
              openList(tag, indent);
            } else if (top.hasOpenLi) {
              out.push("</li>");
              top.hasOpenLi = false;
            }
          }

          const top = stack[stack.length - 1];
          out.push(`<li>${renderInline(itemText)}`);
          top.hasOpenLi = true;
          i += 1;
        }
        while (stack.length) closeTop();
        continue;
      }

      // Paragraph (accumulate until blank line or block starter)
      const paraLines = [];
      while (i < lines.length) {
        const cur = lines[i];
        const ct = cur.trim();
        if (!ct) break;
        if (
          /^(`{3,}|~{3,})/.test(ct) ||
          /^#{1,6}\s+/.test(ct) ||
          /^([-*_])(\s*\1){2,}$/.test(ct) ||
          ct.startsWith(">") ||
          /^\s*([-*+]|\d+\.)\s+/.test(cur) ||
          (ct.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
        ) {
          break;
        }
        paraLines.push(ct);
        i += 1;
      }
      if (paraLines.length) {
        out.push(`<p>${renderInline(paraLines.join(" "))}</p>`);
      } else {
        i += 1;
      }
    }

    return out.join("\n");
  }

  window.renderMarkdown = renderMarkdown;
})();
