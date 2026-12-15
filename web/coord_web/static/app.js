// coord web UI entry: the frame (bar + rail), the hash router and the home choice. Plain JS modules, no build step.
// Routes: #/p/<project>[/chat|/ledger], #/new, #/repos[/<repo>], #/terminals, #/term/<pane>.
"use strict";

import { $, closeAllDialogs, h, leaveRoute } from "./ui.js";
import { buildShell, current, loadOverview, setNav, store } from "./shell.js";
import { openInbox, openTerminals } from "./overlays.js";
import { pageProject } from "./project.js";
import { pageNew, pageRepos, pageTerminals } from "./pages.js";

const main = $("main");
let page = null; // {key, update(parts)} of the page on screen

function keyOf(parts) {
  if (parts[0] === "p" && parts[1]) return `p:${parts[1]}`;
  if (parts[0] === "term") return "terminals";
  return parts[0] || "home";
}

function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").map((p) => { try { return decodeURIComponent(p); } catch (_) { return p; } });
  const key = keyOf(parts);
  // navigating: open dialogs close without sending focus back to their openers (the new view places it)
  if (page && page.key === key) { closeAllDialogs(null); page.update(parts); return; } // same page: a view change keeps its state
  leaveRoute();
  closeAllDialogs(null);
  page = null;
  main.className = "page";
  window.scrollTo({ top: 0 });
  if (parts[0] === "new") page = pageNew(main);
  else if (parts[0] === "repos") page = pageRepos(main, parts[1]);
  else if (parts[0] === "terminals") page = pageTerminals(main);
  else if (parts[0] === "term" && parts[1]) page = pageTerminals(main, parts.slice(1).join("/"));
  else if (parts[0] === "p" && parts[1]) page = pageProject(main, parts[1], parts[2], parts[3]);
  else pageHome();
}

// Home: a valid last project, else one with needs, else the first; none at all -> New project. A failed overview
// is shown as an error, not as an empty workspace.
async function pageHome() {
  setNav(null, null, "home");
  main.replaceChildren(h("p", { class: "meta", role: "status" }, "Loading projects…"));
  if (!store.data) await loadOverview();
  if (location.hash.replace(/^#\/?/, "")) return; // the user went somewhere meanwhile
  const o = store.data;
  if (!o) {
    main.replaceChildren(h("section", { class: "panel pad" }, h("h1", {}, "Coord"),
      h("p", { class: "error" }, `Could not load the workspace: ${store.error || "no answer"}`),
      h("button", { type: "button", class: "btn", onclick: () => { store.data = null; route(); } }, "Retry")));
    return;
  }
  const last = current.get();
  const pick = last && o.projects.some((p) => p.name === last) ? last : (o.projects.find((p) => p.needs) || o.projects[0] || {}).name;
  location.replace(pick ? `#/p/${encodeURIComponent(pick)}` : "#/new");
}

buildShell({ openInbox, openTerminals });
window.addEventListener("hashchange", route);
route();
