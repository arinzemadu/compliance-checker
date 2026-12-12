// Compliance Checker page. Everything that comes from a scanned site is inserted with
// textContent (never innerHTML), so a hostile page can't inject markup here.
"use strict";

const $ = (sel) => document.querySelector(sel);
const IMPACTS = ["critical", "serious", "moderate", "minor"];
const STATUS = {
  fail: "Failed",
  review: "Needs review",
  pass: "Passed automated checks",
  manual: "Check manually",
};

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function safeUrl(u) {
  try {
    const p = new URL(u);
    return p.protocol === "https:" || p.protocol === "http:" ? p.href : null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------- regions / laws
let regions = [];

async function loadRegions() {
  try {
    const res = await fetch("api/regions");
    if (!res.ok) throw new Error();
    regions = await res.json();
  } catch {
    $("#law-list").append(el("p", { class: "hint", text: "Couldn't load the law summaries right now." }));
    return;
  }
  const select = $("#region");
  select.replaceChildren(...regions.map((r) => el("option", { value: r.id, text: `${r.name} – WCAG ${r.wcag} AA` })));
  const saved = localStorage.getItem("region");
  const guess = guessRegion();
  select.value = regions.some((r) => r.id === saved) ? saved : guess;

  $("#law-list").replaceChildren(...regions.filter((r) => r.laws.length).map((r) =>
    el("details", { class: "law" },
      el("summary", {}, r.name, el("span", { class: "target", text: `– checks against WCAG ${r.wcag} AA` })),
      el("p", { text: r.summary }),
      el("dl", {}, r.laws.map((l) => [
        el("dt", { text: l.name }),
        el("dd", {}, el("span", { class: "who", text: `Applies to: ${l.applies_to}` }), l.text),
      ])),
    )));
}

function guessRegion() {
  const lang = (navigator.language || "").toLowerCase();
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  if (lang.endsWith("-gb") || tz === "Europe/London") return "uk";
  if (tz === "America/Toronto") return "ca-on";
  if (lang.endsWith("-ca")) return "ca";
  if (lang.endsWith("-au") || tz.startsWith("Australia/")) return "au";
  if (tz.startsWith("Europe/")) return "eu";
  if (lang === "en-us" || tz.startsWith("America/")) return "us";
  return "other";
}

// ---------------------------------------------------------------- scanning
const form = $("#scan-form");
const urlInput = $("#url");
const button = $("#scan-btn");
const status = $("#status");

function setStatus(text, kind = "") {
  status.className = "status " + kind;
  status.replaceChildren(kind === "busy" ? el("span", { class: "spinner", "aria-hidden": "true" }) : "", text);
}

function fieldError(msg) {
  const e = $("#url-error");
  e.textContent = msg || "";
  e.hidden = !msg;
  urlInput.setAttribute("aria-invalid", msg ? "true" : "false");
  if (msg) urlInput.focus();
}

form.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  let url = urlInput.value.trim();
  if (!url) return fieldError("Enter the address of the page to check, for example https://example.com");
  if (!/^https?:\/\//i.test(url)) url = "https://" + url;
  try {
    new URL(url);
  } catch {
    return fieldError("That doesn't look like a web address. Example: https://example.com");
  }
  fieldError("");
  urlInput.value = url;
  localStorage.setItem("region", $("#region").value);

  button.disabled = true;
  button.textContent = "Checking…";
  $("#results").hidden = true;
  setStatus("Checking the page. This usually takes 10–30 seconds…", "busy");

  try {
    const res = await fetch("api/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, region: $("#region").value }),
    });
    let data = null;
    try { data = await res.json(); } catch { /* not JSON */ }
    if (!res.ok || !data || data.error) {
      throw new Error((data && data.error) || `The checker isn't responding (error ${res.status}). Please try again later.`);
    }
    render(data);
    const s = data.summary;
    setStatus(`Done: ${s.fail} of ${s.criteria} criteria failed, ${s.issues} problem${s.issues === 1 ? "" : "s"} found.`);
    $("#results").focus();
  } catch (err) {
    setStatus(err.message || "Something went wrong. Please try again.", "error");
  } finally {
    button.disabled = false;
    button.textContent = "Check accessibility";
  }
});

// ---------------------------------------------------------------- rendering
function render(d) {
  const when = new Date(d.scanned_at).toLocaleString();
  const shown = d.final_url && d.final_url !== d.url ? `${d.url} → ${d.final_url}` : d.url;
  $("#results-meta").replaceChildren(
    el("strong", { text: d.title || "(no page title)" }), el("br"),
    shown, el("br"),
    `${d.standard} (${d.region.name}) · ${when} · ${d.engine}`,
  );

  const s = d.summary;
  $("#tiles").replaceChildren(
    tile("fail", s.fail, "criteria failed"),
    tile("review", s.review, "need review"),
    tile("pass", s.pass, "passed automated checks"),
    tile("manual", s.manual, "to check manually"),
    tile("", s.elements, `elements with problems (${s.issues} issue type${s.issues === 1 ? "" : "s"})`),
  );

  // Problems, grouped by impact
  const issues = $("#issues");
  if (!d.issues.length) {
    issues.replaceChildren(el("p", { text: "No problems found by the automated checks. Remember to test the “Check manually” criteria too." }));
  } else {
    issues.replaceChildren(...IMPACTS.flatMap((lvl) => {
      const group = d.issues.filter((i) => i.impact === lvl);
      if (!group.length) return [];
      return [el("h3", {}, el("span", { class: `impact ${lvl}`, text: lvl }), ` ${group.length} issue${group.length === 1 ? "" : "s"}`),
              ...group.map(issueItem)];
    }));
  }

  // Criteria table
  const nameOf = Object.fromEntries(d.criteria.map((c) => [c.id, c.name]));
  $("#criteria").replaceChildren(...d.criteria.map((c) =>
    el("tr", { "data-status": c.status },
      el("td", {}, el("strong", { text: c.id }), " ", c.name),
      el("td", { text: c.level }),
      el("td", {}, el("span", { class: `st ${c.status}`, text: STATUS[c.status] })),
    )));
  document.querySelector('input[name="filter"][value="all"]').checked = true;
  applyFilter("all");

  // Needs review
  $("#review-card").hidden = !d.review.length;
  $("#review").replaceChildren(...d.review.map(issueItem));

  // Remember names for the issue criteria lists
  for (const span of document.querySelectorAll(".sc-list[data-ids]")) {
    span.textContent = "WCAG: " + span.dataset.ids.split(",").map((id) => `${id} ${nameOf[id] || ""}`.trim()).join(", ");
  }

  $("#results").hidden = false;
}

function tile(kind, num, label) {
  return el("div", { class: `tile ${kind}` }, el("span", { class: "num", text: num }), el("span", { class: "lbl", text: label }));
}

function issueItem(i) {
  const help = safeUrl(i.help_url);
  return el("details", { class: "issue" },
    el("summary", {},
      i.impact ? el("span", { class: `impact ${i.impact}`, text: i.impact }) : "",
      el("span", { text: i.help }),
      el("span", { class: "count", text: `${i.count} element${i.count === 1 ? "" : "s"}` })),
    el("div", { class: "issue-body" },
      el("p", { text: i.description }),
      i.criteria.length ? el("p", { class: "sc-list", "data-ids": i.criteria.join(",") }) : "",
      help ? el("p", {}, el("a", { href: help, rel: "noopener noreferrer", target: "_blank" }, "How to fix this", el("span", { class: "visually-hidden", text: " (opens in a new tab)" }))) : "",
      el("ol", {}, i.elements.map((e) => el("li", {},
        el("pre", {}, el("code", { text: e.html })),
        e.target ? el("div", {}, "Selector: ", el("code", { text: e.target })) : "",
        e.summary ? el("p", { class: "fix", text: e.summary }) : "",
      ))),
      i.count > i.elements.length ? el("p", { class: "hint", text: `…and ${i.count - i.elements.length} more.` }) : "",
    ));
}

function applyFilter(value) {
  for (const row of document.querySelectorAll("#criteria tr")) {
    row.hidden = value !== "all" && row.dataset.status !== value;
  }
}
document.querySelectorAll('input[name="filter"]').forEach((r) => r.addEventListener("change", () => applyFilter(r.value)));

// ---------------------------------------------------------------- print / PDF
let openedForPrint = [];
window.addEventListener("beforeprint", () => {
  applyFilter("all");
  openedForPrint = [...document.querySelectorAll("#results details:not([open])")];
  openedForPrint.forEach((d) => (d.open = true));
});
window.addEventListener("afterprint", () => {
  openedForPrint.forEach((d) => (d.open = false));
  applyFilter(document.querySelector('input[name="filter"]:checked').value);
});
$("#print-btn").addEventListener("click", () => window.print());

$("#year").textContent = new Date().getFullYear();
loadRegions();
