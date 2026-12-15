// Secondary routes on the shared grid: New project (six-track form, four-track preview), Repos (six-track table,
// four-track details) and the Terminals directory.
"use strict";

import { api, enc, every, h, icon, menu, openDialog, region, toast } from "./ui.js";
import { current, refreshOverview, setNav } from "./shell.js";
import { openTerminal, terminalRecords } from "./overlays.js";

function pageTitle(context, title, ...actions) {
  return h("header", { class: "page-title" }, h("div", {}, h("p", { class: "context" }, context), h("h1", {}, title)),
    actions.length ? h("div", { class: "row" }, actions) : null);
}

// ---------------------------------------------------------------- new project
export function pageNew(main) {
  setNav(null, null, "new");
  main.className = "page setup";
  const f = { mode: "new", path: "", repo: "", name: "", description: "", what: "", prod: "", push: "" };
  let nameTouched = false;
  const input = (id, key, attrs = {}) => {
    const el = h(attrs.rows ? "textarea" : "input", { id, class: "input" + (attrs.mono ? " mono" : ""), rows: attrs.rows, placeholder: attrs.placeholder || "", autocomplete: "off", spellcheck: attrs.mono ? "false" : null });
    el.addEventListener("input", () => { f[key] = el.value; if (key === "path" && !nameTouched) autoName(); replan(); });
    return el;
  };
  const field = (label, el, extra) => h("div", { class: "field" }, h("label", { for: el.id }, label), el, extra || null);
  const pathIn = input("np-path", "path", { mono: true, placeholder: "~/Projects/personal/my-project" });
  const nameIn = input("np-name", "name", { mono: true, placeholder: "my-project" });
  nameIn.addEventListener("input", () => { nameTouched = true; });
  const repoIn = input("np-repo", "repo", { mono: true, placeholder: "same as the project name" });
  function autoName() {
    const base = (f.path.split("/").filter(Boolean).pop() || "").toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^[^a-z]+/, "").slice(0, 32);
    nameIn.value = f.name = base;
  }
  const choice = (mode, title, sub) => {
    const radio = h("input", { type: "radio", name: "np-origin", value: mode, checked: f.mode === mode });
    radio.addEventListener("change", () => { if (radio.checked) { f.mode = mode; replan(); } });
    return h("label", { class: "choice" }, radio, h("span", {}, h("b", {}, title), h("small", { class: "meta" }, sub)));
  };
  const checks = h("div", { "aria-live": "polite" });
  const planList = h("ol", { class: "plan", "aria-label": "Commands" }, h("li", {}, h("span", {}, "Fill in the folder and the name.")));
  const note = h("p", {});
  const createStart = h("button", { type: "button", class: "btn primary", disabled: true }, "Create and start coordinator");
  const createOnly = h("button", { type: "button", class: "btn", disabled: true }, "Create only");
  const steps = ["Repo", "Project", "Facts", "Start"].map((s, i) => h("li", { class: i === 0 ? "on" : "" }, h("span", {}, String(i + 1)), s));
  const step = (i) => steps.forEach((li, j) => li.classList.toggle("on", j === i));
  const fs = (id, legend, i, ...kids) => h("fieldset", { class: "panel", id, onfocusin: () => step(i) }, h("legend", {}, legend), kids);
  const form = h("form", { class: "setup-form", onsubmit: (e) => e.preventDefault() },
    fs("repo-step", "Repo", 0,
      h("div", { class: "row fields", role: "radiogroup", "aria-label": "Repo origin" }, choice("new", "Create a new repo", "Run git init in a new folder."), choice("existing", "Use an existing folder", "Register the folder with coord.")),
      h("div", { class: "row fields" }, field("Folder", pathIn), field("Repo name", repoIn)), checks),
    fs("project-step", "Project", 1,
      h("div", { class: "row fields" }, field("Name", nameIn), field("Description", input("np-desc", "description", { placeholder: "One line" })))),
    fs("facts-step", "Project facts", 2,
      h("p", { class: "legend-note" }, "The coordinator reads these before it opens the ledger."),
      field("What it is", input("np-what", "what", { rows: 2 })),
      h("div", { class: "row fields" }, field("Production environment", input("np-env", "prod")), field("Who pushes and deploys", input("np-push", "push")))),
    h("div", { class: "panel row form-actions", onfocusin: () => step(3) }, createStart, createOnly, h("a", { class: "btn text", href: "#/" }, "Cancel")));
  const preview = h("aside", { class: "preview stack", "aria-label": "Preview" },
    h("section", { class: "panel" }, h("header", { class: "heading" }, h("h2", {}, "What will run")), h("div", { class: "pad stack" }, planList, note,
      h("p", { class: "dim" }, "Nothing runs until you confirm. Create only skips the last command."))),
    h("section", { class: "panel" }, h("header", { class: "heading" }, h("h2", {}, "After it starts")),
      h("p", { class: "pad" }, "The coordinator opens in the project view. Its terminal opens in a new Herdr workspace.")));
  main.replaceChildren(
    pageTitle("Workspace / Projects", "New project", h("a", { class: "btn", href: "#/repos" }, icon("repo"), "View repos")),
    h("ol", { class: "steps panel", "aria-label": "Setup steps" }, steps),
    h("div", { class: "split" }, form, preview));

  let planTimer = null, lastPlan = null, running = false, gen = 0;
  const body = (start) => ({ ...f, start, from: current.get() });
  function replan() { gen++; createStart.disabled = createOnly.disabled = true; clearTimeout(planTimer); planTimer = setTimeout(plan, 250); }
  const planItems = (p) => p.steps.map((s) => h("li", {}, h("code", {}, s.display)));
  async function plan() {
    if (running) return;
    const mine = gen;
    let p;
    try { p = await api("/api/new-project/plan", body(true)); } catch (e) { planList.replaceChildren(h("li", {}, h("span", { class: "error" }, e.message))); return; }
    if (mine !== gen) return;
    lastPlan = p;
    if (!f.repo) repoIn.placeholder = p.repo || "same as the project name";
    const errs = f.path || f.name ? p.errors : [];
    checks.replaceChildren(...p.checks.map((c) => h("div", { class: "checkline" }, icon("check"), c.text)),
      ...errs.map((e) => h("div", { class: "checkline bad" }, e)));
    pathIn.setAttribute("aria-invalid", String(errs.length > 0 && !!f.path));
    planList.replaceChildren(...(p.steps.length ? planItems(p) : [h("li", {}, h("span", {}, "Fill in the folder and the name."))]));
    note.replaceChildren("Project facts go in ", h("code", {}, `${shortPath(p.start_dir, 200)}/CLAUDE.md`), ".");
    createStart.disabled = createOnly.disabled = !p.ok;
  }
  // Confirm before run: the exact commands for the chosen mode, then step results in the same dialog.
  async function confirm(start) {
    if (!lastPlan || !lastPlan.ok || running) return;
    let p;
    try { p = await api("/api/new-project/plan", body(start)); } catch (e) { toast(e.message, true); return; }
    if (!p.ok) { toast(p.errors.join("; ") || "The plan is not valid", true); return; }
    const go = h("button", { type: "button", class: "btn primary" }, start ? "Create and start" : "Create project");
    const cancel = h("button", { type: "button", class: "btn", autofocus: true }, "Cancel");
    const list = h("ol", { class: "plan" }, planItems(p));
    const dlg = openDialog({
      kind: "modal wide", title: "What will run",
      body: [h("p", {}, "Create ", h("b", {}, p.name || f.name), start ? " and start its coordinator." : " without starting its coordinator."), list,
        h("p", {}, "Project facts will be written to ", h("code", {}, `${p.start_dir}/CLAUDE.md`), ".")],
      foot: [cancel, go],
      onClose: () => { if (!running) step(0); },
    });
    cancel.onclick = () => dlg.close();
    go.onclick = async () => {
      running = true;
      go.disabled = cancel.disabled = true;
      createStart.disabled = createOnly.disabled = true;
      go.textContent = "Running…";
      step(3);
      try {
        const r = await api("/api/new-project/create", body(start));
        list.replaceChildren(...r.steps.map((s) => h("li", { class: s.ok ? "ok" : "fail" }, h("span", {}, h("code", {}, s.display),
          s.out ? h("span", { class: "out" }, s.out.split("\n").slice(-6).join("\n")) : null))));
        if (r.ok) {
          toast(`Project ${r.project} created`);
          current.set(r.project);
          refreshOverview();
          go.textContent = "Done";
          setTimeout(() => { dlg.close(); location.hash = `#/p/${enc(r.project)}`; }, 1200);
        } else {
          toast("A step failed: its output is in the list", true);
          go.textContent = "Failed";
          cancel.disabled = false;
          cancel.textContent = "Close";
        }
      } catch (e) {
        toast(e.message, true);
        go.disabled = cancel.disabled = false;
        go.textContent = start ? "Create and start" : "Create project";
      } finally {
        running = false;
        if (!dlg.el.open) plan();
      }
    };
  }
  createStart.onclick = () => confirm(true);
  createOnly.onclick = () => confirm(false);
  return { key: "new", update() {} };
}

// ---------------------------------------------------------------- repos
// A path for display: the home folder as ~, and long paths cut at the front (the end names the repo).
export function shortPath(path, max = 56) {
  const p = String(path || "").replace(/^\/(?:home|Users)\/[^/]+(?=\/|$)/, "~");
  return p.length > max ? "…" + p.slice(-(max - 1)) : p;
}

const REPO_FILTERS = [["all", "All repositories"], ["mono", "Monorepos"], ["shared", "With shared paths"], ["unowned", "Without a writer"]];

export function pageRepos(main, selectedName) {
  setNav(null, null, "repos");
  main.className = "page registry";
  // Requests run as the project being viewed; a stored name that no longer exists falls back to the first project
  // (what the server does too), so the previews show the command that will really run.
  let from = current.get();
  let data = null, selected = selectedName || "", preset = "all", loadError = null;
  const filter = h("input", { class: "input", id: "repo-filter", type: "search", placeholder: "Filter by repo, path or project", autocomplete: "off" });
  const presetLabel = h("span", { class: "filter-label" }, "Filters");
  const presetBtn = h("button", { type: "button", class: "btn" }, icon("filter"), presetLabel, icon("down"));
  // Arrow keys move between the radios (native); Enter, Space or a pointer click applies the choice and closes.
  menu(presetBtn, (close) => [h("div", { class: "label" }, "Filter repositories"), ...REPO_FILTERS.map(([value, label]) => {
    const r = h("input", { type: "radio", name: "repo-preset", value, checked: preset === value });
    const apply = () => { r.checked = true; preset = value; draw(); close(); };
    r.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); apply(); } });
    r.addEventListener("click", (e) => { if (e.detail > 0) apply(); }); // keyboard-made clicks (arrows) have detail 0
    return h("label", { class: "item", onclick: (e) => { if (e.detail > 0 && e.target !== r) apply(); } }, r, label);
  })], { label: "Filter repositories" });
  const count = h("span", { class: "num" });
  const tbody = h("tbody");
  const details = h("aside", { class: "details", "aria-label": "Selected repo" });
  const register = h("button", { type: "button", class: "btn primary end", onclick: () => openRegister() }, icon("plus"), "Register repo");
  main.replaceChildren(
    pageTitle("Workspace / Access", "Repos", register),
    h("div", { class: "split" },
      h("div", { class: "panel registry-main" },
        h("header", { class: "heading" }, h("h2", {}, "Repositories"), count),
        h("div", { class: "row tools-row" }, h("div", { class: "search" }, icon("search"), h("label", { for: "repo-filter", class: "sr" }, "Filter by repo, path or project"), filter), presetBtn),
        h("div", { class: "table-wrap", role: "region", "aria-label": "Registered repositories", tabindex: "0" },
          h("table", {}, h("thead", {}, h("tr", {}, ["Repo and path", "Kind", "Writer", "Shared"].map((c) => h("th", { scope: "col" }, c)))), tbody)),
        h("p", { class: "rule" }, "Each repository has one writer project. Other projects can read it and ask the writer for changes.")),
      details));

  const matches = (r) => {
    const q = filter.value.trim().toLowerCase();
    if (q && !`${r.name} ${r.path} ${r.writer || ""}`.toLowerCase().includes(q)) return false;
    if (preset === "mono") return r.kind === "monorepo";
    if (preset === "shared") return r.shared_paths.length > 0;
    if (preset === "unowned") return !r.writer;
    return true;
  };
  function draw() {
    presetLabel.textContent = preset === "all" ? "Filters" : `Filters · ${REPO_FILTERS.find((x) => x[0] === preset)[1]}`;
    presetLabel.classList.toggle("on", preset !== "all");
    if (loadError && !data) { tbody.replaceChildren(h("tr", {}, h("td", { colspan: "4" }, h("span", { class: "error" }, `Could not load repos: ${loadError} `), h("button", { type: "button", class: "btn text", onclick: load }, "Retry")))); return; }
    if (!data) { tbody.replaceChildren(h("tr", {}, h("td", { colspan: "4", class: "meta" }, "Loading repos…"))); return; }
    count.textContent = `${data.repos.length} registered`;
    const rows = data.repos.filter(matches);
    if (!rows.some((r) => r.name === selected) && rows.length && !data.repos.some((r) => r.name === selected)) selected = rows[0].name;
    tbody.replaceChildren();
    if (!data.repos.length) tbody.append(h("tr", {}, h("td", { colspan: "4", class: "meta" }, "No repos registered yet.")));
    else if (!rows.length) tbody.append(h("tr", {}, h("td", { colspan: "4", class: "meta" }, "No repos match the filter.")));
    for (const r of rows) {
      tbody.append(h("tr", { class: r.name === selected ? "sel" : "" },
        h("th", { scope: "row" }, h("a", { href: `#/repos/${enc(r.name)}`, "aria-current": r.name === selected ? "true" : null, title: r.path }, r.name, h("span", { class: "mono dim" }, shortPath(r.path)))),
        h("td", {}, r.kind), h("td", {}, r.writer || h("span", { class: "dim" }, "No project")), h("td", {}, String(r.shared_paths.length))));
    }
    drawDetail();
  }
  function drawDetail() {
    const r = data && data.repos.find((x) => x.name === selected);
    if (!r) { details.replaceChildren(h("section", { class: "panel" }, h("p", { class: "empty" }, data && data.repos.length ? "Select a repo." : "Nothing to show."))); return; }
    const info = h("section", { class: "panel info" },
      h("div", { class: "heading apart" }, h("h2", {}, r.name), h("span", { class: "meta" }, r.kind)),
      h("p", { class: "mono dim path" }, String(r.path || "").replace(/^\/(?:home|Users)\/[^/]+(?=\/|$)/, "~")),
      h("section", {}, h("h3", {}, "Access by project"),
        r.writer ? h("div", { class: "row apart" }, h("b", {}, r.writer), h("span", { class: "live" }, "Writes")) : h("p", { class: "dim" }, "No project writes it yet."),
        h("div", { class: "row apart" }, "Other projects", h("span", { class: "dim" }, "Read"))),
      h("section", {}, h("h3", {}, "Shared paths", h("span", { class: "total" }, String(r.shared_paths.length))),
        h("p", { class: "dim" }, "One task at a time can edit these paths."),
        r.shared_paths.length ? h("p", { class: "mono pre" }, r.shared_paths.join("\n")) : h("p", { class: "dim" }, "None.")),
      h("section", {}, h("h3", {}, "In use now"),
        r.in_use.length ? r.in_use.map((u) => h("p", {}, `${u.project} · ${u.task} (${u.mode}) `, h("code", {}, u.branch || "?"))) : h("p", {}, "No worktrees open.")));
    const change = h("section", { class: "change panel stack" }, h("header", { class: "heading" }, h("h2", {}, "Change access")));
    if (!from) change.append(h("p", {}, "Open a project first: requests go from the project you are viewing."));
    else if (!r.writer) change.append(h("p", {}, "No project writes this repo. A project takes it with ", h("code", {}, `coord project add <project> --write ${r.name}`), "."));
    else if (r.writer === from) change.append(h("p", {}, h("b", {}, from), ` writes ${r.name}: its workers change it directly.`));
    else {
      const id = `ask-${r.name}`;
      const ta = h("textarea", { class: "input", id, rows: "2", placeholder: `What should change in ${r.name}?` });
      const cmd = h("pre", { class: "cmd" });
      const btn = h("button", { type: "button", class: "btn primary" }, `Ask ${r.writer} for a change`);
      const upd = () => { cmd.textContent = `COORD_PROJECT=${from} coord ask ${r.writer} "${ta.value.trim() || "…"}"`; btn.disabled = !ta.value.trim(); };
      ta.addEventListener("input", upd); upd();
      btn.onclick = async () => {
        btn.disabled = true;
        try { const res = await api(`/api/project/${enc(from)}/ask`, { writer: r.writer, text: ta.value }); toast(res.out || "Request sent"); ta.value = ""; }
        catch (e) { toast(e.message, true); }
        finally { upd(); }
      };
      change.append(h("p", {}, "Send a request from ", h("b", {}, from), " to the ", h("b", {}, r.writer), " coordinator."),
        h("div", { class: "field" }, h("label", { for: id }, "Request"), ta), cmd, btn);
    }
    details.replaceChildren(info, change);
  }
  function openRegister() {
    const nameI = h("input", { id: "reg-name", class: "input mono", autocomplete: "off", spellcheck: "false" });
    const kind = h("select", { id: "reg-kind", class: "input" }, h("option", { value: "repo" }, "repo"), h("option", { value: "monorepo" }, "monorepo"));
    const pathI = h("input", { id: "reg-path", class: "input mono", autocomplete: "off", spellcheck: "false", "aria-describedby": "reg-path-err" });
    const shared = h("textarea", { id: "reg-shared", class: "input mono", rows: "2", "aria-describedby": "reg-shared-note" });
    const pathErr = h("span", { id: "reg-path-err", class: "field-error", "aria-live": "polite" });
    const nameErr = h("span", { id: "reg-name-err", class: "field-error", "aria-live": "polite" });
    nameI.setAttribute("aria-describedby", "reg-name-err");
    const cmd = h("pre", {});
    const list = () => shared.value.split("\n").map((s) => s.trim()).filter(Boolean);
    const upd = () => {
      cmd.textContent = `${from ? `COORD_PROJECT=${from} ` : ""}coord repo add ${nameI.value.trim() || "<name>"} ${pathI.value.trim() || "<path>"} --kind ${kind.value}` + list().map((s) => ` --shared ${s}`).join("");
      const badName = nameI.value && !/^[a-z0-9][a-z0-9-]{0,47}$/.test(nameI.value.trim());
      const badPath = pathI.value && !pathI.value.trim().startsWith("/");
      nameErr.textContent = badName ? "Lower-case letters, digits and dashes." : "";
      pathErr.textContent = badPath ? "Use an absolute path." : "";
      nameI.setAttribute("aria-invalid", String(!!badName));
      pathI.setAttribute("aria-invalid", String(!!badPath));
      go.disabled = !nameI.value.trim() || !pathI.value.trim() || badName || badPath;
    };
    const go = h("button", { type: "button", class: "btn primary" }, "Register");
    const cancel = h("button", { type: "button", class: "btn" }, "Cancel");
    const dlg = openDialog({
      title: "Register repo",
      body: [h("div", { class: "row fields" }, h("div", { class: "field" }, h("label", { for: "reg-name" }, "Repo name"), nameI, nameErr), h("div", { class: "field" }, h("label", { for: "reg-kind" }, "Kind"), kind)),
        h("div", { class: "field" }, h("label", { for: "reg-path" }, "Absolute path"), pathI, pathErr),
        h("div", { class: "field" }, h("label", { for: "reg-shared" }, "Shared paths"), shared),
        h("p", { class: "dim", id: "reg-shared-note" }, "One path per line. coord finds lockfiles by itself."),
        h("h3", {}, "What will run"), cmd],
      foot: [cancel, go],
    });
    nameI.focus();
    [nameI, pathI, kind, shared].forEach((el) => el.addEventListener("input", upd));
    upd();
    cancel.onclick = () => dlg.close();
    go.onclick = async () => {
      go.disabled = true;
      go.textContent = "Registering…";
      try {
        const r = await api("/api/repos/register", { from, name: nameI.value.trim(), path: pathI.value.trim(), kind: kind.value, shared: list() });
        toast(r.out || "Repository registered");
        selected = nameI.value.trim();
        dlg.close();
        await load();
        location.replace(`#/repos/${enc(selected)}`);
      } catch (e) { toast(e.message, true); go.textContent = "Register"; upd(); }
    };
  }
  filter.addEventListener("input", draw);
  async function load() {
    try { data = await api("/api/repos"); loadError = null; } catch (e) { loadError = e.message; }
    if (data && !data.projects.includes(from)) from = data.projects[0] || null;
    if (data && !selected && data.repos.length) selected = data.repos[0].name;
    draw();
  }
  draw();
  load();
  return { key: "repos", update(parts) { selected = parts[1] || selected; draw(); } };
}

// ---------------------------------------------------------------- terminals
export function pageTerminals(main, pane) {
  setNav(null, null, "terminals");
  main.className = "page";
  const listBox = h("div", { class: "records" }, h("p", { class: "meta" }, "Loading panes…"));
  main.replaceChildren(pageTitle("Workspace", "Terminals"),
    h("section", { class: "panel" }, h("header", { class: "heading" }, h("h2", {}, "Coordinator and worker panes"), h("span", { class: "meta end" }, "Open one to watch it and type into it")), listBox));
  const list = region(listBox, "terminals-page");
  every(5000, async () => {
    try {
      const { panes } = await api("/api/panes");
      list.render(JSON.stringify(panes), () => terminalRecords(panes, (p) => openTerminal(p)));
    } catch (e) { list.render(`error:${e.message}`, () => [h("p", { class: "error" }, e.message)]); }
  });
  const open = (p) => { if (p) openTerminal(p, { onClose: () => { if (location.hash.startsWith("#/term/")) history.replaceState(null, "", "#/terminals"); } }); };
  open(pane);
  return { key: "terminals", update(parts) { if (parts[0] === "term") open(parts.slice(1).join("/")); } };
}
