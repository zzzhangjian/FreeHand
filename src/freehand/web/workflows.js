(() => {
  const { tr } = window.freehandI18n;
  const active = (status) => status === "running" || status === "stopping";
  const labels = { running: "Running", stopping: "Stopping…", completed: "Completed", failed: "Failed",
    pending: "Awaiting approval", rejected: "Rejected", stopped: "Stopped", unconfirmed: "Status unconfirmed" };
  const levels = { ask: "Request approval", auto: "Approve for me", full: "Full access" };
  const reasons = { ask: labels.pending, full: levels.full, matched: "Policy approved this review",
    uncertain: "Manual review required", unavailable: "Manual review required", approve: "Approved",
    reject: labels.rejected, edit: "Edit", stop: labels.stopped };
  const scopeText = "Three model calls share the materials. No tools or file changes.";
  const executors = { demo: "Offline example", model: "Model only", freehand: "Freehand", codex: "Codex",
    claude: "Claude Code", pi: "Pi", opencode: "OpenCode" };
  const external = ["codex", "claude", "pi", "opencode"];
  const group = (project) => view.overview?.task_groups?.[project || ""] || { items: [], active: 0, count: 0 };
  const enabled = () => Boolean(desktop && view.overview?.workflows === 1);
  const supportsM4 = () => view.overview?.workflow_revision >= 4 && !view.overview?.workflow_error;
  const compatibility = () => view.overview?.workflow_error || tr("Update the service to edit trees or retry runs.");
  const filters = new Set();
  const taskView = el("section", "workflow-view");
  taskView.hidden = true;
  $("head").after(taskView);
  const main = taskView.parentElement;
  let currentTask = null;
  let showSequence = 0;

  function button(text, click, cls = "btn") {
    const b = el("button", cls, text);
    b.type = "button";
    b.addEventListener("click", click);
    return b;
  }

  function newMenu(anchor, project) {
    popMenu(anchor, [["New conversation here", () => openFolder(project)], ["New task", () => draft(project)]]);
  }

  function runningOnly(project) {
    if (!runningCount(project)) filters.delete(project);
    return enabled() && filters.has(project);
  }

  function runningCount(project) {
    const sessions = sessionGroups(view.overview).find((item) => item.path === project)?.sessions || [];
    return group(project).active + sessions.filter(rowBusy).length;
  }

  function projectStatus(head, tools, project) {
    if (!enabled()) return;
    const pending = group(project).items.filter((task) => task.review_since);
    if (pending.length) {
      const review = button(tr("Needs review: $1", pending.length), (event) => {
        event.stopPropagation();
        if (pending.length === 1) void show(pending[0].id);
        else openDrawer("workflow", tr("Needs review"), [], [reviewRows(pending)]);
      }, "chip workflow-review");
      head.insertBefore(review, tools);
    }
    const count = runningCount(project);
    if (!count) return;
    const filter = button(tr("$1 running", count), (event) => {
      event.stopPropagation();
      if (runningOnly(project)) filters.delete(project); else filters.add(project);
      view.folded.delete(project);
      keep("folded", [...view.folded]);
      drawSessions();
    }, "chip workflow-count");
    filter.setAttribute("aria-pressed", String(runningOnly(project)));
    head.insertBefore(filter, tools);
  }

  function taskRow(task) {
    const row = button("", () => show(task.id), "row workflow-row");
    row.dataset.task = task.id;
    row.classList.toggle("unread", Boolean(task.review_since));
    if (task.id === currentTask) {
      row.classList.add("current");
      row.setAttribute("aria-current", "page");
    }
    const status = tr(labels[task.status]);
    const marks = { completed: "✓", failed: "⊗", pending: "◷",
      rejected: "⊘", stopped: "⊘", unconfirmed: "?" };
    const mark = el("span", "task-mark " + task.status, marks[task.status] || "◌");
    mark.setAttribute("aria-hidden", "true");
    row.append(mark, el("span", "name raw", task.title), el("span", "meta", status));
    row.title = [task.title, status, task.project || tr("No project")].join(" · ");
    row.setAttribute("aria-label", row.title);
    return row;
  }

  function pendingTasks() {
    if (!enabled()) return [];
    return Object.values(view.overview?.task_groups || {}).flatMap(({ items }) => items)
      .filter((task) => task.review_since)
      .sort((a, b) => Number(b.status === "pending") - Number(a.status === "pending")
        || b.review_since - a.review_since);
  }

  function reviewRows(tasks) {
    const rows = el("div", "workflow-panel");
    for (const task of tasks) {
      const row = taskRow(task);
      row.querySelector(".name").append(el("small", "muted raw workflow-review-project",
        task.project?.split(/[/\\]/).at(-1) || tr("No project")));
      rows.append(row);
    }
    return rows;
  }

  function forProject(project) {
    if (!enabled()) return [];
    const items = group(project).items, running = items.filter((task) => active(task.status));
    const pending = items.filter((task) => task.review_since);
    const recent = items.filter((task) => !active(task.status) && !task.review_since).slice(0, 8);
    const shown = runningOnly(project) ? running : [...new Set([...pending, ...running, ...recent])];
    return shown.map((task) => ({ date: task.review_since || task.created,
      priority: task.status === "pending" ? -1 : task.review_since ? 0 : active(task.status) ? 1 : 3,
      task, draw: () => taskRow(task) }));
  }

  // Overview refreshes replace the rows, so retain disclosure state outside the DOM.
  const expanded = new Set();
  function groupRows(entries, tasks, project) {
    const parents = new Map(entries.map(entry => [entry.session, entry]));
    const standalone = { date: tasks[0].date, priority: tasks[0].priority };
    for (const item of tasks) {
      const parent = parents.get(item.task.source) || standalone;
      (parent.children ||= []).push(item.task);
    }
    if (standalone.children) entries.push(standalone);
    for (const entry of entries) {
      if (!entry.children) continue;
      const draw = entry.draw;
      entry.draw = () => {
        const key = JSON.stringify([project, entry.session]);
        const group = el("div", "task-group");
        const list = el("div", "task-children");
        const toggle = button("", () => {
          if (list.hidden) expanded.add(key); else expanded.delete(key);
          update();
        }, "task-toggle");
        toggle.dataset.taskGroup = key;
        const update = () => {
          list.hidden = !expanded.has(key);
          toggle.setAttribute("aria-expanded", String(!list.hidden));
        };
        update();
        const tasks = entry.children;
        const failed = tasks.filter(t => t.status === "failed").length;
        const running = tasks.some(t => active(t.status));
        const count = el("span", "task-count", String(failed || tasks.length));
        count.classList.toggle("failed", !!failed);
        count.classList.toggle("live", running);
        toggle.title = tr("Tasks") + " · " + tasks.length + (failed ? " · " + tr("Failed") + " " + failed : "");
        if (running) toggle.title += " · " + tr("Running");
        toggle.setAttribute("aria-label", toggle.title);
        toggle.append(icon("chev"));
        if (!draw) toggle.append(el("span", "", "Tasks"));
        toggle.append(count);
        group.append(toggle);
        if (draw) group.append(draw());
        list.append(...tasks.map(taskRow));
        group.append(list);
        return group;
      };
    }
  }

  function searchRows(box, query) {
    if (!enabled()) return 0;
    const rows = Object.values(view.overview?.task_groups || {}).flatMap(({ items }) => items)
      .filter((task) => `${task.title} ${task.project || ""}`.toLowerCase().includes(query));
    rows.sort((a, b) => b.created - a.created);
    box.append(...rows.map(taskRow));
    return rows.length;
  }

  function appendHistory(box, project) {
    if (!enabled() || group(project).count <= forProject(project).length || runningOnly(project)) return;
    box.append(button("View tasks", () => history(project), "all"));
  }

  function history(project, source = null) {
    const box = el("div", "workflow-panel"), list = el("div");
    const filter = el("input");
    filter.type = "search";
    filter.placeholder = tr("Search tasks");
    filter.setAttribute("aria-label", filter.placeholder);
    box.append(filter, list);
    openDrawer("workflow", tr("Tasks"), [], [box]);
    let revision = 0;
    const load = async (before = "") => {
      const request = ++revision;
      const params = new URLSearchParams({ q: filter.value });
      if (before) params.set("before", before);
      if (project === null) params.set("no_project", "1"); else params.set("cwd", project);
      if (source) params.set("source", source);
      const { items, next_before } = await api(`/api/tasks?${params}`).catch((error) => {
        if (request === revision) list.replaceChildren(el("p", "", error.message));
        return {};
      });
      if (!items || request !== revision || !box.isConnected) return;
      if (!before) list.replaceChildren();
      list.querySelector(".all")?.remove();
      list.append(...items.map(taskRow));
      if (!before && !items.length) list.append(el("p", "", "No tasks yet"));
      if (next_before) list.append(button("Load more", () => load(next_before), "all"));
    };
    filter.addEventListener("input", () => load());
    void load();
  }

  const draftKey = (project, source) => `workfreehand.draft:${JSON.stringify([project, source])}`;
  const templateRef = (template) => ({ template: template.id, version: template.version });
  const localized = (item, key) => document.documentElement.lang === "zh-CN" ? item[`${key}_zh`] : item[key];
  const branchLabel = (node, role) => node.gate ? (node.when ? "✓ " : "✕ ") + role : role;
  const favoritesKey = "freehand.workflowFavorites";

  function hierarchy(plan, node, element) {
    let depth = 1;
    while (node.parent) {
      node = plan.nodes.find((item) => item.id === node.parent);
      depth++;
    }
    element.dataset.depth = depth;
    element.style.marginInlineStart = (depth - 1) * 12 + "px";
  }

  function templateNodes(template, bindings, ordered = template.nodes) {
    const list = el("ol", "workflow-template-nodes");
    const roles = new Map(template.nodes.map((node) => [node.id, localized(node, "role")]));
    for (const node of ordered) {
      const line = el("li", "raw", branchLabel(node, roles.get(node.id)));
      if (node.kind === "condition") {
        const source = node.dependencies.length ? tr("Dependencies") : tr("Task goal");
        if (node.expression) line.append(" · " + tr("Expression") + " · " + node.expression);
        else line.append(" · " + source + " · " + tr("Contains") + " “" + node.contains + "”");
      }
      for (const [side, title] of [["inputs", "Input mapping"], ["outputs", "Output mapping"]]) {
        if (!node[side]) continue;
        const paths = Object.entries(node[side]).map(([key, path]) => key + " ← " + path);
        line.append(el("div", "muted raw", tr(title) + " · " + paths.join(", ")));
      }
      hierarchy(template, node, line);
      if (node.dependencies.length) {
        line.append(el("small", "muted raw", ` ← ${node.dependencies.map((id) => roles.get(id)).join(", ")}`));
      }
      if (!node.kind && bindings?.[node.id]) line.append(el("div", "muted raw", routeLabel(bindings[node.id])));
      list.append(line);
    }
    return list;
  }

  const savedPath = "/api/workflow-templates/saved";

  // Rank by prerequisites, independently of delegation depth. A parent may finish after several stages.
  function flowColumns(nodes, deps) {
    const byId = new Map(nodes.map(n => [n.id, n]));
    const ranks = new Map(), columns = [];
    function rank(n) {
      if (!ranks.has(n.id)) ranks.set(n.id, Math.max(0, ...deps(n).map(id => rank(byId.get(id)) + 1)));
      return ranks.get(n.id);
    }
    for (const node of nodes) (columns[rank(node)] ??= []).push(node);
    return columns;
  }

  function styleFlowNode(box, node, title) {
    box.classList.add("flow-node");
    if (node.kind) box.dataset.kind = node.kind;
    if (node.gate) box.dataset.outcome = String(node.when);
    box.classList.toggle("flow-lead", node.id === "lead");
    box.title = title;
  }

  // Let translated labels wrap naturally. Route edges after layout so they follow the actual box sizes.
  function flowPreview(columns, label) {
    const graph = el("div", "flow-preview");
    const stage = el("div", "flow-stage");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("aria-hidden", "true");
    stage.append(svg);
    graph.append(stage);
    const boxes = new Map(), edges = [];
    const widest = Math.max(...columns.map(column => column.length));
    const observer = new ResizeObserver(draw);
    columns.forEach((column, rank) => {
      const group = el("div", "flow-group");
      for (const node of column) {
        const box = el("span", "raw", label(node));
        styleFlowNode(box, node, label(node));
        boxes.set(node.id, { box, rank });
        group.append(box);
        observer.observe(box);
        for (const id of node.dependencies) {
          const path = document.createElementNS(svg.namespaceURI, "path");
          edges.push({ path, from: id, to: node.id });
          svg.append(path);
        }
      }
      stage.append(group);
    });
    observer.observe(graph);
    observer.observe(stage);
    return graph;

    function draw() {
      if (!stage.clientWidth) return;
      // Keep parallel tasks on one line so their edges never pass through another row.
      const vertical = graph.clientWidth < columns.length * 148 &&
        (widest <= 2 || graph.clientWidth >= widest * 100);
      stage.classList.toggle("vertical", vertical);
      const origin = stage.getBoundingClientRect();
      const positions = new Map();
      for (const [id, { box, rank }] of boxes) {
        const rect = box.getBoundingClientRect();
        const x = rect.left - origin.left, y = rect.top - origin.top;
        positions.set(id, vertical
          ? { rank, start: y, end: y + rect.height, side: x, size: rect.width }
          : { rank, start: x, end: x + rect.width, side: y, size: rect.height });
      }
      const point = (x, y) => vertical ? y + " " + x : x + " " + y;
      function port(edge, end, other) {
        const box = positions.get(edge[end]);
        const peers = edges.filter(e => e[end] === edge[end]);
        peers.sort((a, b) => positions.get(a[other]).side - positions.get(b[other]).side);
        return box.side + box.size * (peers.indexOf(edge) + 1) / (peers.length + 1);
      }
      for (const edge of edges) {
        const a = positions.get(edge.from), b = positions.get(edge.to);
        const x = a.end, to = b.start, mid = (x + to) / 2;
        const y = port(edge, "from", "to"), target = port(edge, "to", "from");
        const route = b.rank > a.rank + 1
          ? `L${point(x + 8, y)} L${point(x + 8, 3)} L${point(to - 8, 3)} L${point(to - 8, target)} L`
          : `C${point(mid, y)} ${point(mid, target)} `;
        edge.path.setAttribute("d", `M${point(x, y)} ${route}${point(to, target)} ` +
          `m${point(-5, -3)} l${point(5, 3)} ${point(-5, 3)}`);
      }
    }
  }

  function flowGraph(nodes, deps, label, edit) {
    const columns = flowColumns(nodes, deps);
    const rows = Math.max(...columns.map(col => col.length));
    const gap = 40, step = 156;
    const width = columns.length * step, height = rows * 54;
    const graph = el("div", "flow-board");
    const stage = el("div", "flow-stage");
    Object.assign(stage.style, { width: width + "px", height: height + "px" });
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.setAttribute("aria-hidden", "true");
    stage.append(svg);
    const positions = new Map();
    columns.forEach((column, index) => column.forEach((n, row) => {
      const x = (index + .5) * step, y = (row + .5) * height / column.length;
      positions.set(n.id, { x, y });
      const box = edit(n);
      styleFlowNode(box, n, label(n));
      Object.assign(box.style, { left: x / width * 100 + "%", top: y / height * 100 + "%",
        width: (step - gap) / width * 100 + "%", height: 34 / height * 100 + "%" });
      stage.append(box);
    }));
    for (const node of nodes) {
      const end = positions.get(node.id);
      for (const key of deps(node)) {
        const start = positions.get(key);
        const x = start.x + (step - gap) / 2, to = end.x - (step - gap) / 2, mid = (x + to) / 2;
        const path = document.createElementNS(svg.namespaceURI, "path");
        path.dataset.from = key;
        path.dataset.to = node.id;
        // Route shortcuts above intermediate stages so lines never pass through a task.
        const route = end.x - start.x > step
          ? `H${x + gap / 3} V5 H${to - gap / 3} V${end.y} H${to}`
          : `C${mid} ${start.y} ${mid} ${end.y} ${to} ${end.y}`;
        path.setAttribute("d", `M${x} ${start.y} ${route} m-5 -4 l5 4 -5 4`);
        svg.append(path);
      }
    }
    graph.append(stage);
    return graph;
  }

  function infiniteCanvas(template) {
    const storage = id => "workfreehand.layout:" + id;
    const positions = new Map();
    for (const [key, point] of Object.entries(template ? recall(storage(template.id), {}) || {} : {})) {
      if (Number.isFinite(point?.x) && Number.isFinite(point?.y)) positions.set(key, point);
    }
    const viewport = el("div", "designer-viewport"), tools = el("div", "designer-tools");
    const scale = el("output");
    let x = 0, y = 0, zoom = 1, stage, nodes, lines, initial, drag;
    function paint() {
      stage.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
      viewport.style.backgroundPosition = x + "px " + y + "px";
      viewport.style.backgroundSize = 22 * zoom + "px " + 22 * zoom + "px";
      scale.textContent = Math.round(zoom * 100) + "%";
    }
    function route() {
      for (const row of nodes) {
        const point = positions.get(row.dataset.key);
        row.style.left = point.x + "px";
        row.style.top = point.y + "px";
      }
      for (const path of lines) {
        const a = positions.get(path.dataset.from), b = positions.get(path.dataset.to);
        const sign = a.x <= b.x ? 1 : -1;
        const start = a.x + sign * 58, end = b.x - sign * 58;
        const bend = sign * Math.max(36, Math.abs(end - start) / 2);
        path.setAttribute("d", `M${start} ${a.y} C${start + bend} ${a.y} ${end - bend} ${b.y} ${end} ${b.y}`
          + ` m${-6 * sign} -5 l${6 * sign} 5 ${-6 * sign} 5`);
      }
    }
    function fit() {
      if (!viewport.clientWidth) return;
      const points = [...positions.values()];
      const xs = points.map(p => p.x), ys = points.map(p => p.y);
      const left = Math.min(...xs), right = Math.max(...xs), top = Math.min(...ys), bottom = Math.max(...ys);
      zoom = Math.min(1.25, viewport.clientWidth / (right - left + 192), viewport.clientHeight / (bottom - top + 128));
      x = (viewport.clientWidth - (left + right) * zoom) / 2;
      y = (viewport.clientHeight - (top + bottom) * zoom) / 2;
      paint();
    }
    function magnify(factor, cx = viewport.clientWidth / 2, cy = viewport.clientHeight / 2) {
      const next = Math.max(.1, Math.min(3, zoom * factor));
      x = cx - (cx - x) * next / zoom;
      y = cy - (cy - y) * next / zoom;
      zoom = next;
      paint();
    }
    const step = (label, symbol, factor) => {
      const control = button(symbol, () => magnify(factor));
      control.title = tr(label);
      control.setAttribute("aria-label", control.title);
      return control;
    };
    tools.append(step("Zoom out", "−", .8), scale, step("Zoom in", "+", 1.25), button(tr("Fit"), fit));
    if (template) tools.append(button(tr("Auto layout"), () => {
      positions.clear();
      for (const [id, point] of initial) positions.set(id, point);
      route(); fit();
    }));
    viewport.onwheel = event => {
      if (!template && !event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      const rect = viewport.getBoundingClientRect();
      magnify(Math.exp(-event.deltaY * .002), event.clientX - rect.left, event.clientY - rect.top);
    };
    viewport.onpointerdown = event => {
      if (event.button !== 0 || drag || event.target.closest(".flow-port")) return;
      const row = event.target.closest(".flow-node");
      const key = template && row?.dataset.key;
      drag = { key, origin: key ? positions.get(key) : { x, y }, id: event.pointerId,
        left: event.clientX, top: event.clientY };
    };
    viewport.onpointermove = event => {
      if (event.pointerId !== drag?.id || !(event.buttons & 1)) return;
      const dx = event.clientX - drag.left, dy = event.clientY - drag.top;
      if (!drag.moved && Math.hypot(dx, dy) < 3) return;
      viewport.setPointerCapture(event.pointerId);
      drag.moved = true;
      if (drag.key) {
        positions.set(drag.key, { x: drag.origin.x + dx / zoom, y: drag.origin.y + dy / zoom });
        route();
      } else {
        x = drag.origin.x + dx; y = drag.origin.y + dy;
        paint();
      }
    };
    viewport.onpointerup = viewport.onpointercancel = viewport.onlostpointercapture = event => {
      if (drag?.id === event.pointerId) drag = null;
    };
    function mount(board) {
      stage = board.querySelector(".flow-stage");
      nodes = [...stage.querySelectorAll(".flow-node")];
      lines = stage.querySelectorAll("path");
      initial = new Map();
      if (!template) positions.clear();
      const w = parseFloat(stage.style.width), h = parseFloat(stage.style.height);
      for (const row of nodes) {
        const key = row.dataset.key;
        // CSS rounds percentages differently when a dependency introduces another column.
        initial.set(key, { x: Math.round(parseFloat(row.style.left) * w / 100),
          y: Math.round(parseFloat(row.style.top) * h / 100 * 1.45) });
        row.draggable = false;
        if (!template) continue;
        const port = el("span", "flow-port");
        port.draggable = true;
        port.title = tr("Drag a task onto another to run it first.");
        row.append(port);
      }
      for (const key of positions.keys()) if (!initial.has(key)) positions.delete(key);
      let added = false;
      for (const [id, point] of initial) {
        if (positions.has(id)) continue;
        let { x, y } = point;
        while ([...positions.values()].some(p => Math.abs(p.x - x) < 130 && Math.abs(p.y - y) < 52)) y += 76;
        positions.set(id, { x, y });
        added = true;
      }
      viewport.replaceChildren(board);
      route(); paint();
      if (added) fit();
    }
    const point = event => {
      const rect = viewport.getBoundingClientRect();
      return { x: (event.clientX - rect.left - x) / zoom, y: (event.clientY - rect.top - y) / zoom };
    };
    return { viewport, tools, mount, fit, point, place: (id, p) => positions.set(id, p),
      save: id => keep(storage(id), Object.fromEntries(positions)) };
  }

  function treeEditor(template, form, controls, disclosure) {
    const tree = structuredClone(template.tree || { added: [], dependencies: {} });
    const core = template.nodes.filter(n => !n.custom);
    const box = el("section", "workflow-tree-editor"), title = el("strong", "raw");
    const outline = el("div", "workflow-outline"), inspector = el("div", "workflow-inspector");
    const edges = tree.dependencies;
    const all = () => [...core, ...tree.added];
    const find = id => all().find(n => n.id === id);
    const label = n => core.includes(n) ? localized(n, "role") : branchLabel(n, n.role);
    const depth = n => n.parent ? depth(find(n.parent)) + 1 : 1;
    const fixed = n => [...(n.gate ? [n.gate] : []), ...(n.base_dependencies || n.dependencies || []),
      ...tree.added.filter(child => child.parent === n.id).map(child => child.id)];
    const deps = n => [...new Set([...fixed(n), ...(edges[n.id] || [])])];
    const mappings = new WeakMap();
    function rowsFor(node, side) {
      if (!mappings.has(node)) mappings.set(node, {});
      return mappings.get(node)[side] ??= Object.entries(node[side] || {}).map(([alias, ref]) => {
        const [source, ...path] = ref.split(".");
        return { alias, source, path: path.join(".") };
      });
    }
    function mappingFields(node, side) {
      const rows = rowsFor(node, side), input = side === "inputs";
      const group = el("fieldset", "mapping-fields");
      const sources = input ? [["goal", tr("Task goal")], ["materials", tr("Materials")],
        ...deps(node).map(id => [id, label(find(id)) + " · " + id])] : [["output", tr("Output")]];
      group.dataset.mapping = side;
      group.append(el("legend", "", tr(input ? "Input mapping" : "Output mapping")));
      for (const row of rows) {
        const line = el("div", "mapping-row");
        const alias = el("input"), source = el("select"), path = el("input");
        Object.assign(alias, { name: "alias", placeholder: "score", maxLength: 48, value: row.alias });
        Object.assign(path, { name: "path", placeholder: "items.0.score", maxLength: 240, value: row.path });
        alias.setAttribute("aria-label", tr("Name"));
        path.setAttribute("aria-label", tr("JSON path"));
        source.setAttribute("aria-label", tr("Dependencies"));
        for (const [key, text] of sources) source.append(new Option(text, key));
        if (!sources.some(([key]) => key === row.source)) {
          source.append(new Option(row.source + " · " + tr("Unavailable"), row.source));
        }
        source.value = row.source;
        alias.oninput = () => { row.alias = alias.value.trim(); };
        source.onchange = () => { row.source = source.value; };
        path.oninput = () => { row.path = path.value.trim(); };
        const remove = button("×", () => { rows.splice(rows.indexOf(row), 1); draw(); });
        remove.setAttribute("aria-label", tr("Remove"));
        line.append(alias, remove, source, path);
        group.append(line);
      }
      const add = button(tr("Add"), () => {
        rows.push({ alias: "", source: input ? deps(node)[0] || "goal" : "output", path: "" });
        draw();
        inspector.querySelectorAll('[data-mapping="' + side + '"] input[name=alias]')[rows.length - 1].focus();
      });
      add.disabled = rows.length >= 12;
      if (rows.length) group.append(el("small", "muted", tr("JSON path") + " · " + tr("Optional")));
      group.append(add);
      inspector.append(group);
    }
    function mappedTree() {
      const copy = structuredClone(tree);
      for (const [index, node] of tree.added.entries()) {
        for (const side of ["inputs", "outputs"]) {
          const target = copy.added[index];
          delete target[side];
          if (node.kind && (side === "outputs" || !("expression" in node))) continue;
          const pairs = new Map();
          for (const { alias, source, path } of rowsFor(node, side)) {
            if (!/^[A-Za-z][A-Za-z0-9_]{0,47}$/.test(alias) || pairs.has(alias)) {
              throw new Error(label(node) + " · " + tr("Name") + " · " + (alias || "?"));
            }
            if (side === "inputs" && !["goal", "materials", ...deps(node)].includes(source)) {
              throw new Error(label(node) + " · " + source + " · " + tr("Unavailable"));
            }
            pairs.set(alias, path ? source + "." + path : source);
          }
          if (pairs.size) target[side] = Object.fromEntries(pairs);
        }
      }
      return copy;
    }
    function needs(n, id) {
      return n.id === id || deps(n).some(key => needs(find(key), id));
    }
    let selected = "lead", canvas = null;
    const palette = el("aside", "designer-palette");
    palette.append(el("strong", "", tr("Components")));
    let component;
    const counts = { task: 1, condition: 3, parallel: 2, join: 1 };
    const captions = { task: "New task", condition: "Condition", parallel: "Parallel", join: "Join" };
    const symbols = { task: "□", condition: "◇", parallel: "⑂", join: "⋈" };
    const available = kind => all().length + counts[kind] <= (controls.nodes?.valueAsNumber ?? 8);
    function insert(kind, point) {
      if (!available(kind)) return;
      const inputs = all().filter(n => n.parent && !n.kind).slice(-2).map(n => n.id);
      const create = (role, data, dx = 0, dy = 0) => {
        const id = Array.from({ length: 8 }, (_, i) => "extra" + (i + 1)).find(k => !find(k));
        tree.added.push({ id, role, parent: "lead", ...data });
        if (point) canvas.place(id, { x: point.x + dx, y: point.y + dy });
        return id;
      };
      const name = tr(captions[kind]);
      if (kind === "condition") {
        selected = create(name, { kind, contains: "" });
        for (const when of [true, false]) {
          create(tr("New task") + (when ? " A" : " B"), { gate: selected, when }, 175, when ? -46 : 46);
        }
      } else if (kind === "parallel") {
        selected = create(name + " A", {}, 0, -46);
        create(name + " B", {}, 0, 46);
      } else if (kind === "join") {
        selected = create(name, { kind });
        edges[selected] = inputs;
      } else selected = create(name, {});
      draw();
      inspector.querySelector("input[type=text]")?.select();
    }
    for (const kind of Object.keys(counts)) {
      const item = button(tr(captions[kind]), () => insert(kind), "btn");
      item.dataset.component = kind;
      item.prepend(el("span", "", symbols[kind]));
      item.draggable = true;
      item.ondragstart = event => {
        component = kind;
        event.dataTransfer.setData("application/x-flow-component", kind);
        event.dataTransfer.effectAllowed = "copy";
      };
      item.ondragend = () => { component = null; };
      palette.append(item);
    }
    function connectPalette() {
      canvas.viewport.ondragover = event => {
        if (!component) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
      };
      canvas.viewport.ondrop = event => {
        if (!component) return;
        event.preventDefault();
        event.stopPropagation();
        insert(component, canvas.point(event));
        component = null;
      };
    }

    function centerNode() {
      if (canvas) return;
      const board = outline.querySelector(".flow-board");
      const current = board.querySelector('[aria-pressed=true]');
      board.scrollLeft = current.offsetLeft - board.clientWidth / 2;
      board.scrollTop = current.offsetTop - board.clientHeight / 2;
    }
    function draw() {
      const nodes = all(), node = find(selected);
      const limit = controls.nodes?.valueAsNumber ?? 8;
      for (const item of palette.querySelectorAll("button")) {
        const count = counts[item.dataset.component];
        item.title = tr("Node limit") + " · " + nodes.length + " + " + count + " / " + limit;
        item.disabled = !available(item.dataset.component);
      }
      const maxDepth = controls.depth?.valueAsNumber ?? 3;
      const full = nodes.length >= (controls.nodes?.valueAsNumber ?? 8);
      title.textContent = tr("$1 levels · $2 nodes", Math.max(...nodes.map(depth)), nodes.length);
      let source = null;
      const board = flowGraph(nodes, deps, label, n => {
        const row = button("", () => { selected = n.id; draw(); }, "raw");
        row.dataset.key = n.id;
        row.dataset.depth = depth(n);
        row.setAttribute("aria-pressed", String(n.id === selected));
        row.append(el("strong", "raw", label(n)));
        row.draggable = true;
        row.ondragstart = event => {
          source = n;
          event.dataTransfer.setData("application/x-workflow-node", n.id);
          event.dataTransfer.effectAllowed = "link";
          for (const target of nodes) {
            if (needs(n, target.id) || deps(target).includes(n.id)) continue;
            board.querySelector('[data-key="' + target.id + '"]').classList.add("flow-target");
          }
        };
        row.ondragend = () => {
          source = null;
          board.querySelectorAll(".flow-target").forEach(item => item.classList.remove("flow-target"));
        };
        row.ondragover = event => {
          if (!source || !row.classList.contains("flow-target")) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = "link";
        };
        row.ondrop = event => {
          if (!source || needs(source, n.id) || deps(n).includes(source.id)) return;
          event.preventDefault();
          event.stopPropagation();
          (edges[n.id] ??= []).push(source.id);
          selected = n.id;
          draw();
        };
        return row;
      });
      if (canvas) canvas.mount(board);
      else outline.replaceChildren(board);
      const current = board.querySelector('[aria-pressed=true]');
      centerNode();
      inspector.replaceChildren();
      const actions = el("div", "workflow-actions");
      function add(parent, copy) {
        const id = Array.from({ length: 8 }, (_, i) => "extra" + (i + 1)).find(k => !find(k));
        const role = copy ? label(node).slice(0, 180) + " · " + tr("Copy") : tr("New task") + " " + id.slice(5);
        tree.added.push({ id, role, parent });
        if (copy) {
          edges[id] = [...deps(node)];
          const data = { inputs: rowsFor(node, "inputs"), outputs: rowsFor(node, "outputs") };
          mappings.set(find(id), structuredClone(data));
        }
        selected = id;
        draw();
        inspector.querySelector("input[type=text]").select();
      }
      const child = button(tr("Add child"), () => add(node.id, false));
      child.disabled = full || depth(node) >= maxDepth || Boolean(node.kind || node.gate);
      actions.append(child);
      if (node.parent) {
        const sibling = button(tr("Add sibling"), () => add(node.parent, false));
        const copy = button(tr("Copy"), () => add(node.parent, true));
        sibling.disabled = full;
        copy.disabled = full || Boolean(node.kind || node.gate);
        actions.append(sibling, copy);
      }
      if (!core.includes(node)) {
        const role = el("input"), parent = el("select");
        Object.assign(role, { type: "text", value: node.role, maxLength: 200, required: true });
        role.setAttribute("aria-label", tr("Task goal"));
        role.oninput = () => {
          node.role = role.value;
          current.title = label(node);
          current.querySelector("strong").textContent = label(node);
        };
        const height = n => 1 + Math.max(0, ...nodes.filter(c => c.parent === n.id).map(height));
        for (const candidate of nodes) {
          if (candidate.kind || candidate.gate) continue;
          if (candidate.id !== node.parent &&
              (needs(node, candidate.id) || depth(candidate) + height(node) > maxDepth)) continue;
          parent.append(new Option(label(candidate), candidate.id));
        }
        parent.value = node.parent;
        parent.name = "parent";
        parent.onchange = () => { node.parent = parent.value; draw(); };
        const field = el("label", "", tr("Parent task"));
        field.append(parent);
        if (node.kind === "condition") {
          const mode = el("select"), advanced = "expression" in node;
          mode.name = "conditionMode";
          mode.append(new Option(tr("Contains"), "contains"), new Option(tr("Expression"), "expression"));
          mode.value = advanced ? "expression" : "contains";
          mode.onchange = () => {
            delete node[advanced ? "expression" : "contains"];
            node[mode.value] = "";
            draw();
          };
          const match = el("input");
          Object.assign(match, { type: "text", name: mode.value, maxLength: advanced ? 512 : 200, required: true,
            value: node[mode.value] });
          match.oninput = () => { node[mode.value] = match.value; };
          const rule = el("label", "", tr("Condition"));
          rule.append(mode, match);
          inspector.append(rule);
          if (advanced) inspector.append(el("code", "mapping-example raw", 'score >= 80 and not ("draft" in tags)'));
          else inspector.append(el("small", "muted", deps(node).length ? tr("Dependencies") : tr("Task goal")));
        }
        inspector.append(role);
        if (!node.kind && !node.gate) inspector.append(field);
        const remove = button(tr("Remove"), () => {
          const removed = new Set(nodes.filter(n => n.id === node.id || n.gate === node.id).map(n => n.id));
          tree.added = tree.added.filter(n => !removed.has(n.id));
          for (const id of removed) delete edges[id];
          for (const key of Object.keys(edges)) edges[key] = edges[key].filter(id => !removed.has(id));
          selected = node.parent;
          draw();
        });
        remove.disabled = Boolean(node.gate) || nodes.some(c => c.parent === node.id);
        actions.append(remove);
      }
      const list = el("fieldset", "workflow-dependencies");
      list.append(el("legend", "", tr("Dependencies")));
      for (const other of nodes) {
        if (node === other) continue;
        const field = el("label", "workflow-delegate"), input = el("input");
        input.type = "checkbox";
        input.value = other.id;
        input.checked = deps(node).includes(other.id);
        input.disabled = fixed(node).includes(other.id) || needs(other, node.id);
        input.onchange = () => {
          const previous = edges[node.id] || [];
          edges[node.id] = input.checked ? [...previous, other.id] : previous.filter(k => k !== other.id);
          draw();
        };
        field.append(input, el("span", "raw", label(other)));
        list.append(field);
      }
      inspector.append(actions, list);
      if (!core.includes(node) && (!node.kind || "expression" in node)) mappingFields(node, "inputs");
      if (!core.includes(node) && !node.kind) mappingFields(node, "outputs");
    }
    box.append(title, el("small", "muted", tr("Drag a task onto another to run it first.")), outline, inspector);

    form.append(box);
    // Hidden details have no layout until expanded.
    disclosure.ontoggle = () => { if (disclosure.open) centerNode(); };
    if (controls.depth) controls.depth.onchange = controls.nodes.onchange = draw;
    draw();
    const read = () => {
      for (const n of tree.added) {
        if (n.kind === "condition" && !(n.expression ?? n.contains).trim()) throw new Error(tr("Condition"));
        if (n.kind === "join" && deps(n).length < 2) throw new Error(tr("Join") + " · " + tr("Dependencies") + " ≥ 2");
      }
      for (const key of Object.keys(edges)) if (!edges[key].length) delete edges[key];
      return tree.added.length || Object.keys(edges).length || template.tree ? { tree: mappedTree() } : {};
    };
    read.palette = palette;
    read.show = value => {
      canvas = value;
      if (canvas) connectPalette();
      draw();
    };
    return read;
  }

  function presetEditor(template, project, saved, task = null) {
    const editing = Boolean(template.preset);
    const box = el("details", "workflow-preset"), form = el("form", "workflow-form");
    const name = el("input"), scope = el("select"), error = el("p", "workflow-error");
    name.value = editing ? template.name : "";
    name.placeholder = localized(template, "name");
    name.required = true;
    name.maxLength = 100;
    name.setAttribute("aria-label", tr("Name"));
    scope.setAttribute("aria-label", tr("Project"));
    scope.append(new Option(tr("All projects"), ""));
    if (project) scope.append(new Option(tr("Project") + " · " + project, project));
    scope.value = template.project || "";
    scope.disabled = editing;
    form.append(name, scope);
    const controls = {};
    if (editing) {
      for (const [key, [label, max]] of Object.entries(limits)) {
        const field = el("label", "", tr(label)), input = el("input");
        Object.assign(input, { type: "number", name: key, value: template.preset.limits[key],
          min: key === "revisions" ? 0 : 1, max, required: true });
        controls[key] = input;
        field.append(input);
        form.append(field);
      }
    }
    let canvas, finish;
    const edits = task ? () => ({}) : treeEditor(template, form, controls, box);
    const save = el("button", "btn ink", tr("Save"));
    save.type = "submit";
    form.append(error, save);
    form.onsubmit = async event => {
      event.preventDefault();
      event.stopPropagation();
      save.disabled = true;
      const reference = editing ? { id: template.id, revision: template.revision,
        limits: Object.fromEntries(Object.entries(controls).map(([k, c]) => [k, c.valueAsNumber])) }
        : task ? { task } : templateRef(template);
      try {
        const result = await api(savedPath, { ...reference, ...edits(), name: name.value, cwd: scope.value });
        canvas?.save(result.id);
        finish?.();
        box.open = false;
        saved(result);
      } catch (failure) { error.textContent = failure.message; }
      finally { save.disabled = false; }
    };
    box.append(el("summary", "", editing ? tr("Edit") : tr("Save a copy")), form);
    if (!task) box.design = async () => {
      canvas ??= infiniteCanvas(template);
      await stackedDialog((dialog, done) => {
        finish = done;
        dialog.setAttribute("aria-label", tr("Workflow designer"));
        const header = el("header");
        header.append(el("strong", "raw", localized(template, "name")), canvas.tools, button(tr("Close"), done));
        dialog.append(header, edits.palette, canvas.viewport, form);
        edits.show(canvas);
        requestAnimationFrame(canvas.fit);
      }, "workflow-designer");
      finish = null;
      if (box.isConnected) {
        box.append(form);
        edits.show(null);
      }
    };
    return box;
  }

  async function templateLibrary(host, select) {
    const root = el("div", "workflow-panel workflow-template-library");
    host.append(root);
    if (!supportsM4()) root.append(el("p", "workflow-compatibility", compatibility()));
    if (view.overview?.workflow_error) return;
    let templates;
    try { ({ templates } = await api("/api/workflow-templates")); }
    catch (error) { root.append(el("p", "workflow-error", error.message)); return; }
    if (!root.isConnected) return;
    const project = view.session ? view.state?.project : place();
    const query = project ? "?" + new URLSearchParams({ cwd: project }) : "";
    try { if (supportsM4()) templates.push(...(await api(savedPath + query)).templates); }
    catch (failure) { root.append(el("p", "workflow-error", failure.message)); }
    const tabs = el("div", "wb-tabs"), list = el("div", "workflow-panel flow-cards");
    const search = el("input");
    search.type = "search";
    search.placeholder = "Search";
    search.setAttribute("aria-label", "Search");
    let onlyFavorites = false;
    const saved = recall(favoritesKey, []);
    let favorites = Array.isArray(saved) ? [...new Set(saved)] : [];
    const libraryTab = button("Template library", () => { onlyFavorites = false; render(); });
    const favoritesTab = button("Favorites", () => { onlyFavorites = true; render(); });
    tabs.append(libraryTab, favoritesTab);
    function render() {
      const expanded = new Set([...list.querySelectorAll("details[open]")].map((item) => item.dataset.template));
      libraryTab.setAttribute("aria-pressed", String(!onlyFavorites));
      favoritesTab.setAttribute("aria-pressed", String(onlyFavorites));
      const visible = onlyFavorites ? favorites.map((id) => templates.find((t) => t.id === id)).filter(Boolean)
        : templates;
      const query = search.value.trim().toLowerCase();
      list.replaceChildren();
      for (const template of visible) {
        if (!localized(template, "name").toLowerCase().includes(query)) continue;
        const item = el("details", "workflow-template");
        item.dataset.template = template.id;
        item.open = expanded.has(template.id);
        const position = favorites.indexOf(template.id);
        const toggle = button(position < 0 ? "Add to favorites" : "Remove from favorites", () => {
          favorites = position < 0 ? [...favorites, template.id] : favorites.filter((id) => id !== template.id);
          keep(favoritesKey, favorites); render();
        });
        const controls = el("div", "workflow-actions");
        controls.append(button("Use template", () => select(template), "btn ink"), toggle);
        if (onlyFavorites) {
          for (const [offset, label] of [[-1, "Move up"], [1, "Move down"]]) {
            const move = button(label, () => {
              const target = position + offset;
              [favorites[position], favorites[target]] = [favorites[target], favorites[position]];
              keep(favoritesKey, favorites); render();
            });
            move.disabled = position + offset < 0 || position + offset >= favorites.length;
            controls.append(move);
          }
        }
        const scope = template.project ? tr("Project") : tr("All projects");
        const preset = template.preset;
        const bindings = preset?.executor ? Object.fromEntries(template.nodes.map(node =>
          [node.id, preset.bindings?.[node.id] || preset])) : null;
        const suffix = template.preset ? " · " + scope + " · v" + template.revision : "";
        const summary = el("summary", "flow-card");
        const name = el("strong", "raw", localized(template, "name") + suffix);
        const deps = n => n.dependencies;
        const columns = flowColumns(template.nodes, deps);
        const label = n => branchLabel(n, localized(n, "role"));
        const preview = flowPreview(columns, label);
        const info = tr("$1 levels · $2 nodes", template.max_depth, template.nodes.length);
        summary.append(name, preview, el("small", "muted", (position < 0 ? "" : "★ · ") + info));
        item.append(summary, el("p", "muted raw", localized(template, "example")),
          templateNodes(template, bindings, columns.flat()), controls);
        if (supportsM4()) {
          const editor = presetEditor(template, project, result => {
            templates = [result, ...templates.filter(t => t.id !== result.id)];
            onlyFavorites = false;
            search.value = "";
            render();
          });
          controls.append(button(tr("Workflow designer"), editor.design, "btn open-designer"));
          item.append(editor);
        }
        list.append(item);
      }
      if (!list.childElementCount) list.append(el("p", "muted", "No matches"));
    }
    search.addEventListener("input", render);
    root.append(tabs, search, list);
    render();
  }

  const chooseTemplateProject = (current) => choose("Choose a project", "", (view.overview?.projects || [])
    .filter((item) => !item.missing).map((item) => ({
      value: item.path, label: item.name, detail: item.path, current: item.path === current,
    })));

  async function applyTemplate(template) {
    const currentProject = view.session ? view.state?.project : place();
    const project = currentProject || await chooseTemplateProject();
    if (!project) return;
    const source = currentProject ? view.session : null;
    if (template.preset) {
      const { template: base, version } = template.preset;
      const draft = recall(draftKey(project, source), {}) || {};
      const initial = { ...template.preset, goal: draft.goal || "", materials: draft.materials || "" };
      await templateDraft(project, source, { template: base, version, tree: initial.tree }, "", initial);
    } else await templateDraft(project, source, templateRef(template));
  }

  const workflowScope = (plan, bindings) => {
    if (!bindings) return tr(scopeText);
    const parts = [tr("The lead plans, evaluates and can request one revision.")];
    if (["feature-delivery", "bug-fix"].includes(plan.id)) {
      parts.push(tr("Patches use isolated copies of Git HEAD. Local edits are excluded. No automatic merge."));
      if ((bindings.test || bindings.lead).executor === "model") {
        parts.push(tr("Model-only verification is static. Project tests will not run."));
      }
    }
    if (Object.values(bindings).some((route) => route.executor !== "model")) {
      parts.push(tr("Agents can read project files. Reports go to the lead."));
    }
    return parts.join(" ");
  };

  function routeLabel(route) {
    return [tr(executors[route.executor]), route.connection, route.model || tr("Use the CLI default")]
      .filter(Boolean).join(" · ");
  }

  const limits = {
    calls: ["Executor calls", 16], parallel: ["Concurrency", 2], seconds: ["Timeout (seconds)", 180],
    revisions: ["Revisions", 1], depth: ["Maximum depth", 3], nodes: ["Node limit", 8],
  };


  const renderProbes = (items, tools) => items.replaceChildren(...tools.map((tool) => {
    const status = tr({ detected: "Detected", missing: "Missing", probe_failed: "Version check failed",
      unsupported: "Unsupported version" }[tool.status] || "");
    const support = tool.noninteractive === true ? tr("Non-interactive command detected")
      : tool.noninteractive === false ? tr("Non-interactive command unverified") : "";
    const credentials = tr({ configured: "Local credentials detected", not_configured: "Needs you to sign in",
      unverified: "Sign-in status unverified", select_model: "Select a model to check Pi credentials",
    }[tool.credentials] || "");
    const fields = [executors[tool.id], tool.version, status + (tool.exit_code ? ` (${tool.exit_code})` : ""),
      support, credentials, tool.credential_model, tool.path];
    return el("li", "", fields.filter(Boolean).join(" · "));
  }));

  const preferencesKey = "workfreehand.agentDefaults";
  const preferences = () => recall(preferencesKey, {}) || {};
  const botIds = ["freehand", ...external];
  const defaultFor = id => preferences().models?.[id] || "";
  function refreshBots() {
    const hidden = preferences().hidden || [];
    for (const entry of bots.querySelectorAll(".bot-entry")) {
      entry.hidden = hidden.includes(entry.dataset.bot);
      entry.title = defaultFor(entry.dataset.bot) || executors[entry.dataset.bot];
    }
    bots.hidden = !enabled();
  }

  async function agentSettings(host) {
    const root = el("form", "workflow-form agent-settings");
    host.append(root);
    root.append(el("p", "muted", "Loading…"));
    let capability;
    try { capability = await api("/api/task-executors"); }
    catch (error) { root.textContent = error.message; return; }
    if (!root.isConnected) return;
    const saved = preferences();
    root.replaceChildren();
    const models = {}, visible = {}, budget = {};
    const field = (label, control) => {
      const item = el("label", "", tr(label));
      item.append(control);
      return item;
    };
    const available = id => external.includes(id)
      ? capability.tools.some(tool => tool.id === id && tool.execution === "read_only")
      : capability.connections.some(item => item.supported) && (id !== "freehand" || capability.freehand);
    root.append(el("h3", "", "Bots"));
    for (const id of botIds) {
      const row = el("div", "agent-default");
      const model = models[id] = el("input");
      model.name = id;
      model.maxLength = 1000;
      model.value = saved.models?.[id] || "";
      model.placeholder = tr(id === "freehand" ? "Default model" : "Use the CLI default");
      visible[id] = !saved.hidden?.includes(id);
      const label = executors[id] + (available(id) ? "" : " · " + tr("Unavailable"));
      row.append(el("strong", "", label), field("Sidebar",
        toggle(visible[id], on => { visible[id] = on; }, executors[id] + " · " + tr("Sidebar"))),
        field("Default model", model));
      root.append(row);
    }
    const report = el("ul", "workflow-probes");
    const probe = button("Check versions and credentials", async () => {
      probe.disabled = true;
      try {
        const result = await api("/api/task-executors/probe", { pi_model: models.pi.value.trim() });
        renderProbes(report, result.tools);
      } catch (error) { report.textContent = error.message; }
      finally { probe.disabled = false; }
    });
    root.append(probe, report);
    const routes = el("div", "agent-grid");
    const picker = (name, label) => {
      const select = el("select");
      select.name = name;
      select.append(new Option(tr("Automatic"), ""));
      for (const id of ["model", ...botIds]) {
        const option = new Option(tr(executors[id]) + (available(id) ? "" : " · " + tr("Unavailable")), id);
        option.disabled = !available(id);
        select.append(option);
      }
      select.value = saved[name] || "";
      routes.append(field(label, select));
      return select;
    };
    const single = picker("single", "Single task"), lead = picker("lead", "Workflow lead");
    root.append(el("h3", "", "Workflows"), routes, el("h3", "", "Run limits"));
    const grid = el("div", "agent-grid");
    for (const [key, [label, maximum]] of Object.entries(limits)) {
      const input = budget[key] = el("input");
      Object.assign(input, { type: "number", required: true, name: key, min: key === "revisions" ? 0 : 1,
        max: maximum, value: saved.limits?.[key] ?? maximum });
      grid.append(field(label, input));
    }
    const actions = el("div", "workflow-actions"), note = el("span", "muted");
    note.setAttribute("role", "status");
    const save = el("button", "btn ink", "Save");
    save.type = "submit";
    const persist = value => {
      try { localStorage.setItem(preferencesKey, JSON.stringify(value)); }
      catch (error) { note.textContent = error.message; return false; }
      refreshBots();
      note.textContent = tr("Saved");
      return true;
    };
    actions.append(save, button("Restore defaults", () => {
      if (!persist({})) return;
      root.remove();
      void agentSettings(host);
    }), note);
    root.append(grid, actions);
    root.addEventListener("input", () => { note.textContent = ""; });
    root.addEventListener("click", event => {
      if (event.target.closest(".switch")) note.textContent = "";
    });
    root.addEventListener("submit", event => {
      event.preventDefault();
      persist({ single: single.value, lead: lead.value, hidden: botIds.filter(id => !visible[id]),
        models: Object.fromEntries(botIds.map(id => [id, models[id].value.trim()])),
        limits: Object.fromEntries(Object.entries(budget).map(([key, input]) => [key, input.valueAsNumber])) });
    });
  }

  const routingLabels = { review: "Review plan before execution", locks: "Lock executor",
    children: "Delegate to", fallback: "Reassign on failure" };

  function routingFields(plan, initial, field, container) {
    const saved = initial.template === plan.id ? initial.routing : null;
    const check = (key, checked) => {
      const input = el("input");
      input.type = "checkbox";
      input.name = key;
      input.checked = Boolean(checked);
      const label = field(tr(routingLabels[key]), input);
      label.className = "workflow-delegate";
      return { input, label };
    };
    const review = check("review", saved?.review);
    container.prepend(review.label);
    const rows = [];
    for (const row of container.querySelectorAll("fieldset")) {
      const role = row.dataset.node;
      if (role !== "first" && role !== "second") continue;
      const lock = check("locks", saved?.locks?.includes(role));
      row.append(lock.label);
      const select = (key) => {
        const control = el("select");
        control.name = key;
        control.append(new Option(tr("Default"), ""));
        for (const node of plan.nodes) {
          if (!node.kind) control.append(new Option(branchLabel(node, localized(node, "role")), node.id));
        }
        control.value = saved?.[key]?.[role] || "";
        row.append(field(tr(routingLabels[key]), control));
        return control;
      };
      const child = select("children"), fallback = select("fallback");
      const update = () => {
        child.disabled = !row.querySelector("[name=delegate]").checked;
        fallback.disabled = lock.input.checked;
      };
      row.addEventListener("change", update);
      update();
      rows.push({ role, lock, child, fallback });
    }
    return () => {
      const routing = { review: review.input.checked, locks: [], children: {}, fallback: {} };
      for (const { role, lock, child, fallback } of rows) {
        if (lock.input.checked) routing.locks.push(role);
        if (!child.disabled && child.value) routing.children[role] = child.value;
        if (!fallback.disabled && fallback.value) routing.fallback[role] = fallback.value;
      }
      return routing;
    };
  }

  function selectConnection(profile, profiles, saved, active) {
    for (const item of profiles) profile.append(new Option(item.name, item.id));
    const desired = saved || active;
    if (profiles.some(item => item.id === desired)) profile.value = desired;
    else if (saved) {
      // Preserve the missing destination through autosaves until the user chooses a replacement.
      const missing = new Option(tr("Unavailable") + " · " + saved, saved);
      missing.disabled = true;
      profile.append(missing);
      profile.value = saved;
    }
  }

  function workflowRoutes(plan, capability, initial, field) {
    const profiles = capability.connections.filter((item) => item.supported);
    const container = el("section", "workflow-review-nodes");
    const controls = new Map();
    for (const node of plan.nodes) {
      if (node.kind) continue;
      const lead = node.id === "lead";
      const saved = initial.bindings?.[node.id] || (lead ? initial : {});
      const row = el("fieldset", "workflow-template workflow-route");
      row.dataset.node = node.id;
      hierarchy(plan, node, row);
      const mode = el("select"), profile = el("select"), model = el("input");
      mode.name = node.id;
      mode.setAttribute("aria-label", localized(node, "role"));
      model.maxLength = 1000;
      if (!lead) mode.append(new Option(tr("Same as lead"), "inherit"));
      for (const id of ["model", "freehand", ...external]) {
        const label = tr(executors[id]);
        const option = new Option(label, id);
        option.disabled = external.includes(id)
          ? !capability.tools.some((tool) => tool.id === id && tool.execution === "read_only")
          : !profiles.length || (id === "freehand" && !capability.freehand);
        if (option.disabled) option.textContent = label + " · " + tr("Unavailable");
        mode.append(option);
      }
      selectConnection(profile, profiles, saved.connection, capability.active_connection);
      const defaultModel = () => profiles.find((item) => item.id === profile.value)?.model || "";
      const wanted = initial.bindings?.[node.id]?.executor || (lead && initial.template === plan.id && saved.executor);
      const preferred = wanted || (lead && preferences().lead);
      if (preferred) mode.value = preferred;
      else mode.selectedIndex = [...mode.options].findIndex((option) => !option.disabled);
      const connectionField = field(tr("Model connection"), profile);
      const modelField = field(tr("Model"), model);
      const update = () => {
        const cli = external.includes(mode.value);
        connectionField.hidden = cli || mode.value === "inherit";
        profile.required = !connectionField.hidden;
        modelField.hidden = mode.value === "inherit";
        model.placeholder = cli ? tr("Use the CLI default") : "";
        model.value = defaultFor(mode.value) || (cli ? "" : defaultModel());
      };
      update();
      if (wanted && saved.executor === mode.value && saved.model != null) model.value = saved.model;
      mode.addEventListener("change", update);
      profile.addEventListener("change", update);
      row.append(el("legend", "raw", branchLabel(node, localized(node, "role"))), mode, connectionField, modelField);
      if (plan.id === "task-division" && !lead && !node.custom) {
        const check = el("input");
        check.type = "checkbox";
        check.checked = initial.template === plan.id && Boolean(initial.delegates?.includes(node.id));
        check.value = node.id;
        check.name = "delegate";
        const permission = field(tr("Allow one subtask"), check);
        permission.className = "workflow-delegate";
        row.append(permission);
      }
      container.append(row);
      controls.set(node.id, { mode, profile, read: () => ({ executor: mode.value,
        connection: external.includes(mode.value) ? null : profile.value, model: model.value.trim() }) });
    }
    const policy = plan.id === "task-division" && routingFields(plan, initial, field, container);
    const read = () => {
      const lead = controls.get("lead").read();
      const bindings = {};
      for (const [key, control] of controls) {
        if (key !== "lead" && control.mode.value !== "inherit") bindings[key] = control.read();
      }
      const delegates = [...container.querySelectorAll("[name=delegate]:checked")].map(input => input.value);
      const coordinated = plan.id === "code-review" && initial.template === plan.id && initial.coordinate;
      return { ...lead, bindings, delegates, ...(coordinated ? { coordinate: true } : {}),
        ...(policy ? { routing: policy() } : {}) };
    };
    const scope = el("p", "muted");
    function refresh() {
      const { bindings, executor, coordinate } = read();
      const lead = { executor };
      const fixed = !plan.tree && !coordinate && plan.id === "code-review"
        && executor === "model" && !Object.keys(bindings).length;
      scope.textContent = workflowScope(plan, fixed ? null : { lead, ...bindings });
      return [...controls.values()].some(({ mode, profile }) => !mode.value || mode.selectedOptions[0]?.disabled
        || (profile.required && (!profile.value || profile.selectedOptions[0]?.disabled)));
    }
    container.append(scope);
    return { container, read, refresh };
  }

  async function templateDraft(project, source, reference, selection = "", revision = null, composerKey = "") {
    const key = composerKey || draftKey(project, source);
    const previous = revision || recall(key, {}) || {};
    const initial = { ...previous, id: previous.id || crypto.randomUUID(), goal: previous.goal || "",
      materials: previous.materials ?? selection };
    if (reference.tree && !supportsM4()) return toast(compatibility());
    initial.tree = reference.tree;
    let plan, capability;
    try { plan = await api("/api/workflow-templates/plan", { ...reference, goal: "", materials: "" }); }
    catch (error) { toast(error.message); return; }
    if (initial.template !== plan.id) delete initial.bindings;
    try { capability = await api("/api/task-executors"); }
    catch (error) { toast(error.message); return; }
    const next = await openDialog((box, done) => {
      const form = el("form", "workflow-form workflow-plan-draft"), goal = el("textarea"), materials = el("textarea");
      goal.value = initial.goal;
      materials.value = initial.materials;
      goal.maxLength = materials.maxLength = 32_000;
      const field = (label, control) => {
        const node = el("label", "", label);
        node.append(control);
        return node;
      };
      const routes = workflowRoutes(plan, capability, initial, field);
      const payload = () => ({ ...reference, goal: goal.value, materials: materials.value });
      const budget = el("details", "workflow-template");
      budget.append(el("summary", "", tr("Run limits")));
      const inputs = {}, defaults = preferences().limits;
      for (const [key, [label, maximum]] of Object.entries(limits)) {
        const control = el("input");
        Object.assign(control, { type: "number", name: key, min: key === "revisions" ? 0 : 1,
          max: maximum, value: initial.limits?.[key] ?? defaults?.[key] ?? maximum });
        budget.append(field(tr(label), control));
        inputs[key] = control;
      }
      const workflowOptions = () => ({ ...routes.read(),
        limits: Object.fromEntries(Object.entries(inputs).map(([key, control]) => [key, control.valueAsNumber])) });
      const remember = () => keep(key, { ...initial, ...payload(), ...workflowOptions() });
      const actions = el("div", "workflow-actions");
      const save = el("button", "btn ink", "Save draft"), error = el("p", "workflow-error");
      save.type = "submit";
      error.setAttribute("role", "alert");
      actions.append(save, button("Single task", () => {
        keep(key, { ...initial, goal: goal.value, materials: materials.value, template: null });
        done("single");
      }), button("Choose a project", () => { remember(); done("project"); }));
      if (composerKey) actions.replaceChildren(save);
      form.append(field("Task goal", goal), field("Materials", materials));
      {
        const level = el("select");
        level.name = "approval";
        for (const [value, label] of Object.entries(levels)) level.append(new Option(tr(label), value));
        const review = plan.id === "code-review";
        const run = button(review ? tr("Run review") : tr("Run workflow"), async () => {
          if (plan.tree && !supportsM4()) return toast(compatibility());
          if (!form.checkValidity()) {
            budget.open = true;
            form.reportValidity();
            return;
          }
          for (const control of actions.querySelectorAll("button")) control.disabled = true;
          diff.disabled = true;
          error.textContent = "";
          remember();
          try {
            const started = await api("/api/tasks", {
              inline: !!composerKey, ...payload(), ...workflowOptions(),
              ...(initial.rework_of ? { rework_of: initial.rework_of } : {}),
              approval: level.value, id: initial.id, cwd: project, source,
            });
            keep(key, null);
            done(started);
            pollOverview(true);
          } catch (failure) {
            error.textContent = failure.message;
            for (const control of actions.querySelectorAll("button")) control.disabled = false;
            diff.disabled = false;
            run.disabled = routes.refresh();
          }
        }, "btn ink");
        run.disabled = routes.refresh();
        const diff = button("Load current diff", async () => {
          diff.disabled = true;
          run.disabled = true;
          error.textContent = "";
          try {
            const { patch } = await api("/api/workflow-templates/review-diff?" + new URLSearchParams({ cwd: project }));
            if (!form.isConnected) return;
            const existing = materials.value.trim();
            if (existing === patch.trim() || existing.endsWith("\n\n" + patch.trim())) return;
            const combined = existing ? existing + "\n\n" + patch : patch;
            if (combined.length > materials.maxLength) throw new Error("The patch and materials are too long.");
            materials.value = combined;
            remember();
          } catch (failure) { error.textContent = failure.message; }
          finally { diff.disabled = false; run.disabled = routes.refresh(); }
        });
        routes.container.addEventListener("change", () => {
          if (!diff.disabled) run.disabled = routes.refresh();
          remember();
        });
        if (review) form.append(diff);
        form.append(routes.container, budget, field(tr("Approval level"), level));
        actions.prepend(run);
      }
      form.append(templateNodes(plan), error, actions);
      form.addEventListener("input", remember);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        save.disabled = true;
        try {
          const submitted = payload();
          await api("/api/workflow-templates/plan", submitted);
          if (form.isConnected && JSON.stringify(submitted) === JSON.stringify(payload())) {
            keep(key, { ...initial, ...submitted, ...workflowOptions() });
            done(null);
          } else save.disabled = false;
        }
        catch (failure) { error.textContent = failure.message; save.disabled = false; }
      });
      box.setAttribute("aria-label", localized(plan, "name"));
      box.append(el("h2", "raw", localized(plan, "name")), el("p", "muted raw", project),
        el("p", "muted raw", localized(plan, "example")), form);
      remember();
    }, "workflow-dialog");
    if (next?.id) {
      if (composerKey) return next;
      void show(next.id);
    }
    if (next === "single") await draft(project, source);
    if (next === "project") {
      const target = await chooseTemplateProject(project);
      if (!target || target === project) await templateDraft(project, source, reference);
      else await templateDraft(target, null, reference);
    }
  }

  function suggestWorkflows(goal, host, project, choose) {
    const rules = [
      ["sequential", /\bsequential\b/i],
      ["orchestrator", /\borchestrator\b/i],
      ["router", /\brouter\b/i],
      ["handoff", /\bhandoff\b/i],
      ["hierarchy", /\bhierarchy\b/i],
      ["blackboard", /\bblackboard\b/i],
      ["event-driven", /\bevent-driven\b/i],
      ["batch", /\b(batch|bulk|each line)\b/i],
      ["bug-fix", /\b(debug|fix|troubleshoot|crash)\b/i],
      ["feature-delivery", /\b(implement|build|add)\b/i],
      ["debate", /\b(compare|debate|tradeoffs?)\b/i],
      ["research", /\b(research|investigate|fact.check)\b/i],
      ["draft-review", /\b(draft|rewrite|proofread)\b/i],
      ["code-review", /\b(review|diff|patch)\b/i],
    ];
    const saved = recall(favoritesKey, []);
    const favorites = Array.isArray(saved) ? [...new Set(saved)] : [];
    let catalog;
    const draw = () => {
      host.replaceChildren();
      if (!catalog) return;
      const matches = rules.map(([id, pattern]) => {
        const keywords = catalog.find(item => item.id === id)?.keywords_zh || [];
        return [id, goal.value.match(pattern)?.[0] || keywords.find(word => goal.value.includes(word))];
      })
        .filter(([, reason]) => reason);
      if (goal.value.trim() && !matches.length) matches.push(["task-division", ""]);
      const pinned = favorites.filter(id => catalog.some(item => item.id === id));
      if (pinned.length) {
        host.append(el("strong", "", tr("Favorites")));
        const row = el("div", "workflow-actions");
        for (const id of pinned) {
          const plan = catalog.find(item => item.id === id);
          const use = button("", () => choose(plan));
          use.dataset.favorite = id;
          use.textContent = localized(plan, "name");
          row.append(use);
        }
        host.append(row);
      }
      if (!matches.length) return;
      host.append(el("strong", "", tr("Suggestions")));
      for (const [id, reason] of matches.slice(0, 3)) {
        const plan = catalog.find(item => item.id === id);
        if (!plan) continue;
        const row = el("div", "workflow-actions");
        const use = button("", () => choose(plan));
        use.dataset.suggestion = id;
        use.textContent = localized(plan, "name");
        const size = tr("$1 levels · $2 nodes", plan.max_depth, plan.nodes.length);
        row.append(use, el("span", "raw", [reason, size].filter(Boolean).join(" · ")));
        host.append(row, el("p", "muted raw", localized(plan, "example")));
      }
    };
    goal.addEventListener("input", draw);
    api("/api/workflow-templates").then(async ({ templates }) => {
      if (favorites.length && supportsM4()) {
        const query = "?" + new URLSearchParams({ cwd: project });
        const saved = await api(savedPath + query).catch(() => null);
        if (saved) templates.push(...saved.templates);
      }
      catalog = templates;
      draw();
    }).catch(() => { host.hidden = true; });
  }

  async function draft(project, source = null, selection = "", bot = null) {
    if (view.overview?.workflow_error) return toast(compatibility());
    const key = draftKey(project, source) + (bot ? ":" + bot : "");
    const previous = recall(key, {}) || {};
    if (previous.template) {
      const { template, version, tree } = previous;
      await templateDraft(project, source, { template, version, tree }, selection);
      return;
    }
    let capable;
    try { capable = await api("/api/task-executors"); }
    catch (error) { toast(error.message); return; }
    const id = previous.id || crypto.randomUUID();
    const task = await openDialog((box, done) => {
      const title = el("h2", "", "New task"), form = el("form", "workflow-form");
      box.setAttribute("aria-label", tr("New task"));
      const goal = el("textarea");
      goal.value = previous.goal || "";
      goal.maxLength = 32_000;
      goal.required = true;
      const materials = el("textarea", "workflow-materials");
      materials.value = previous.materials ?? selection;
      materials.maxLength = 32_000;
      const mode = el("select"), profile = el("select"), model = el("input"), externalModel = el("input");
      const option = (value, label) => {
        const o = el("option", "", label); o.value = value; return o;
      };
      const profiles = capable.connections.filter((item) => item.supported);
      mode.append(...Object.entries(executors).map(([id, name]) => {
        const o = option(id, name);
        o.disabled = (id === "model" && !profiles.length)
          || (id === "freehand" && (!capable.freehand || !profiles.length))
          || (external.includes(id) && !capable.tools.some((tool) => tool.id === id && tool.execution === "read_only"));
        return o;
      }));
      mode.value = bot || (Object.hasOwn(executors, previous.executor)
        ? previous.executor : preferences().single || (profiles.length ? "model" : "demo"));
      mode.disabled = Boolean(bot);
      selectConnection(profile, profiles, previous.connection, capable.active_connection);
      const defaultModel = () => profiles.find((p) => p.id === profile.value)?.model || "";
      const localModel = () => defaultFor(mode.value) || defaultModel();
      model.value = external.includes(previous.executor) ? defaultModel() : previous.model || localModel();
      externalModel.value = external.includes(previous.executor) ? previous.model || "" : defaultFor(mode.value);
      externalModel.placeholder = tr("Use the CLI default");
      model.maxLength = externalModel.maxLength = 1000;
      const field = (text, control) => {
        const label = el("label");
        label.append(el("span", "", text), control);
        return label;
      };
      const modelFields = el("div", "workflow-form");
      modelFields.append(field("Connection", profile), field("Model", model));
      const externalField = field("Model (optional)", externalModel);
      const describe = el("p", "muted");
      const run = el("button", "btn ink", "Run task");
      const preview = el("details", "workflow-preview"), recipient = el("p", "muted raw");
      const previewText = el("pre", "workflow-preview-text raw");
      preview.append(el("summary", "", "Preview"), recipient, previewText);
      let submitting = false;
      run.type = "submit";
      const payload = () => ({ id, goal: goal.value, materials: materials.value, executor: mode.value,
        connection: profile.value,
        model: (external.includes(mode.value) ? externalModel : model).value.trim(),
        source, ...(project === null ? { no_project: true } : { cwd: project }) });
      const sync = () => {
        const local = mode.value === "model" || mode.value === "freehand";
        modelFields.hidden = !local;
        model.required = local;
        externalField.hidden = !external.includes(mode.value);
        const unavailable = Boolean(mode.selectedOptions[0]?.disabled)
          || (local && (!profile.value || profile.selectedOptions[0]?.disabled));
        run.disabled = unavailable || submitting;
        const descriptions = {
          demo: "Runs a sample task locally without a model request.",
          model: "Only this text is sent to the selected connection. Tools are disabled.",
          freehand: "Freehand can run read-only shell commands without shell network access.",
          codex: "Codex uses its local login and its read-only sandbox.",
          claude: "Claude Code uses its local login and read-only file tools.",
          pi: "Pi uses its local login and read-only file tools.",
          opencode: "OpenCode 1.19.6 or later within 1.x uses its local provider login and read-only file tools.",
          unavailable: "The selected executor is unavailable. Check its configuration.",
        };
        describe.textContent = tr(descriptions[unavailable ? "unavailable" : mode.value]);
        const target = local ? profile.selectedOptions[0]?.textContent : tr(executors[mode.value]);
        const chosenModel = (local ? model : externalModel).value.trim();
        recipient.textContent = [target, chosenModel].filter(Boolean).join(" · ");
        previewText.textContent = mode.value === "demo" ? "" : goal.value.trim()
          + (materials.value.trim() ? "\n\nMaterials:\n" + materials.value.trim() : "");
      };
      const remember = () => keep(key, payload());
      form.addEventListener("input", () => { sync(); remember(); });
      mode.addEventListener("change", () => {
        if (external.includes(mode.value)) externalModel.value = defaultFor(mode.value);
        else model.value = localModel();
        sync(); remember();
      });
      profile.addEventListener("change", () => { model.value = defaultModel(); sync(); remember(); });
      const probes = el("details"), items = el("ul", "workflow-probes");
      const probe = button("Check versions and credentials", async () => {
        probe.disabled = true;
        try {
          const pi_model = mode.value === "pi" ? externalModel.value.trim() : "";
          const { tools } = await api("/api/task-executors/probe", { pi_model });
          for (const o of mode.options) {
            if (external.includes(o.value)) {
              o.disabled = tools.find((tool) => tool.id === o.value)?.execution !== "read_only";
            }
          }
          sync();
          renderProbes(items, tools);
        }
        catch (error) { items.replaceChildren(el("li", "", error.message)); }
        finally { probe.disabled = false; }
      });
      renderProbes(items, capable.tools);
      probes.append(el("summary", "", "External agent availability"), items, probe);
      const error = el("div", "workflow-error");
      error.setAttribute("role", "alert");
      sync();
      const suggestions = el("section", "workflow-suggestions");
      suggestions.hidden = !project || Boolean(bot);
      if (project && !bot) suggestWorkflows(goal, suggestions, project, plan => {
        if (submitting) return;
        remember();
        done({ plan });
      });
      form.append(field("Task goal", goal), suggestions, field("Materials", materials), field("Executor", mode),
        modelFields, externalField, describe, probes, preview, error, run);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (run.disabled) return;
        submitting = true;
        sync();
        error.textContent = "";
        remember();
        try {
          const started = await api("/api/tasks", payload());
          keep(key, null);
          done(started);
          pollOverview(true);
        } catch (failure) { error.textContent = failure.message; submitting = false; sync(); }
      });
      box.append(title, el("p", "muted raw", project || tr("No project")), form);
      requestAnimationFrame(() => goal.focus());
    }, "workflow-dialog");
    if (task?.plan) {
      const preset = task.plan.preset;
      const ref = preset ? { template: preset.template, version: preset.version, tree: preset.tree }
        : templateRef(task.plan);
      const current = recall(key, {});
      const initial = preset ? { ...preset, goal: current.goal, materials: current.materials } : null;
      await templateDraft(project, source, ref, "", initial);
    } else if (task) void show(task.id);
  }

  function runCanvas(rows, states) {
    const canvas = infiniteCanvas(null);
    const root = el("section", "run-canvas"), bar = el("div", "run-canvas-bar");
    const summary = el("strong"), alert = el("p", "workflow-error raw");
    const inspector = el("div", "run-inspector"), title = el("strong", "raw");
    const info = el("p", "muted raw"), report = el("pre", "workflow-preview-text raw");
    const follow = button(tr("Auto"), () => { pinned = null; refresh(); });
    const cards = new Map();
    let lines;
    let pinned = null, taskStatus, latestText = "";
    root.setAttribute("aria-label", tr("Run canvas"));
    alert.setAttribute("role", "alert");
    const expand = button("⛶", () => {
      const large = root.classList.toggle("run-large");
      expand.setAttribute("aria-pressed", String(large));
      canvas.fit();
      root.scrollIntoView({ block: "nearest" });
    });
    expand.setAttribute("aria-label", tr("Fit to window"));
    expand.setAttribute("aria-pressed", "false");
    expand.title = tr("Fit to window");
    canvas.tools.append(expand);
    bar.append(summary, canvas.tools);
    const heading = el("div", "run-canvas-bar");
    heading.append(title, follow);
    inspector.append(heading, info, report);
    root.append(bar, alert, canvas.viewport, inspector);

    function rebuild() {
      const nodes = [...rows.values()].map(row => row.node);
      const dependencies = node => [...new Set([...(node.dependencies || []),
        ...nodes.filter(n => n.dynamic && n.parent === node.id).map(n => n.id)])];
      cards.clear();
      const board = flowGraph(nodes, dependencies, node => rows.get(node.id).role, node => {
        const key = node.id;
        const card = button("", () => { pinned = key; refresh(); }, "run-node");
        card.dataset.key = key;
        const name = el("strong", "raw", rows.get(key).role), badge = el("small"), preview = el("small", "raw");
        card.append(name, badge, preview);
        cards.set(key, { card, badge, preview });
        return card;
      });
      lines = board.querySelectorAll("path");
      canvas.mount(board);
    }

    function state(row) {
      if (["pending", "running", "waiting"].includes(row.state)) {
        if (["stopped", "rejected", "unconfirmed", "failed"].includes(taskStatus)) {
          return taskStatus === "failed" ? "blocked" : taskStatus;
        }
        if (taskStatus === "pending") return "approval";
      }
      return row.state;
    }
    const status = row => tr(state(row) === "approval" ? labels.pending : states[state(row)]);
    const update = (element, value) => {
      if (element.textContent !== value) element.textContent = value;
    };
    function refresh() {
      const latest = [...rows.keys()].sort((a, b) => (rows.get(b).seq || 0) - (rows.get(a).seq || 0));
      const byState = key => latest.find(id => state(rows.get(id)) === key);
      const chosen = pinned || byState("failed") || byState("running") || byState("waiting") || "lead";
      for (const [key, { card, badge, preview }] of cards) {
        const row = rows.get(key);
        card.dataset.status = state(row);
        card.setAttribute("aria-pressed", String(key === chosen));
        card.title = row.role + " · " + status(row);
        update(badge, status(row));
        const snippet = row.error || row.tool || row.preview || (row.used ? tr("Executor calls") + " " + row.used : "");
        update(preview, snippet.slice(0, 120));
      }
      for (const path of lines) path.dataset.status = state(rows.get(path.dataset.from));
      const row = rows.get(chosen) || rows.values().next().value;
      follow.setAttribute("aria-pressed", String(!pinned));
      inspector.dataset.status = state(row);
      update(title, row.role + " · " + status(row));
      update(info, [row.details.querySelector(".workflow-assignment")?.textContent,
        row.calls?.textContent, row.tool, row.node.reason].filter(Boolean).join(" · "));
      update(report, row.content.textContent || (chosen === "lead" ? latestText : ""));
    }
    function render(task, count, text) {
      const output = task.result.output ?? text;
      if (taskStatus === task.status && !task.events.length && latestText === output && !task.result.error) return;
      taskStatus = task.status;
      latestText = output;
      if (cards.size !== rows.size) rebuild();
      update(summary, tr("Run canvas") + " · " + tr(labels[taskStatus]) + " · " + count);
      const failure = [...rows.values()].find(row => row.error && row.state === "failed");
      const error = failure ? failure.role + " · " + failure.error : task.result.error || "";
      alert.hidden = !error;
      update(alert, error);
      refresh();
    }
    return { root, render };
  }

  // Keep only IDs between conversations. Detached cards stop polling and replay events on return.
  const feed = el("section", "task-feed");
  $("dock").before(feed);
  const threads = new Map();
  let thread = null;
  const cardWrites = new Map();
  function saveCard(id, expanded) {
    if (!view.overview?.task_cards) return;
    const queued = cardWrites.get(id) || Promise.resolve();
    const write = queued.then(() => api("/api/tasks/" + id + "/card", { expanded }))
      .catch(error => toast(error.message));
    cardWrites.set(id, write);
    write.then(() => { if (cardWrites.get(id) === write) cardWrites.delete(id); });
  }

  function mountCard(id, expanded) {
    const card = el("details", "task-card");
    card.dataset.id = id;
    card.open = expanded;
    card.ontoggle = () => {
      if (!card.isConnected || thread.get(id) === card.open) return;
      thread.set(id, card.open);
      saveCard(id, card.open);
    };
    feed.append(card);
    void show(id, card);
    return card;
  }

  function appendCard(id) {
    if (!thread || thread.has(id)) return;
    thread.set(id, true);
    mountCard(id, true);
    saveCard(id, true);
    feed.scrollTop = feed.scrollHeight;
  }

  function switchThread(key) {
    feed.replaceChildren();
    thread = null;
    if (key === null) return;
    if (!threads.has(key)) {
      const current = new Map();
      threads.set(key, current);
      if (view.overview?.task_cards) {
        const [project, source] = JSON.parse(key);
        const query = new URLSearchParams(project ? { cwd: project } : { no_project: "1" });
        if (source) query.set("source", source);
        api("/api/task-cards?" + query).then(({ cards }) => {
          const recent = [...current];
          current.clear();
          const before = feed.firstChild;
          for (const { id, expanded } of cards) {
            if (recent.some(([task]) => task === id)) continue;
            current.set(id, expanded);
            if (thread === current) feed.insertBefore(mountCard(id, expanded), before);
          }
          for (const [id, expanded] of recent) current.set(id, expanded);
          if (current === thread && !recent.length) feed.scrollTop = feed.scrollHeight;
        }).catch(error => toast(error.message));
      }
    }
    thread = threads.get(key);
    for (const [id, expanded] of thread) mountCard(id, expanded);
  }

  function deliveryReview(task, card, patch) {
    const section = el("section", "workflow-panel delivery-review");
    const { artifact, delivery } = task.result;
    const caption = el("strong", "raw", tr("Delivery review") + " · v" + artifact.version);
    section.append(caption, el("code", "raw", "HEAD " + artifact.base.slice(0, 12) + " · "
      + tr("$1 files", delivery.count)), el("p", "muted raw", artifact.checks.join(" · ")));
    for (const [role, report] of Object.entries(delivery.reports)) {
      const row = el("details");
      const node = task.workflow.nodes.find(item => item.id === role);
      row.append(el("summary", "", "✓ " + localized(node, "role") + " · " + tr("Agent report")),
        el("pre", "workflow-preview-text raw", report));
      section.append(row);
    }
    const decisions = new Map(Object.entries(task.decisions || {}));
    const progress = el("p", "muted delivery-progress");
    function tally(path, decision) {
      if (path) decisions.set(path, decision);
      const applied = [...decisions.values()].filter(item => item === "apply").length;
      progress.textContent = tr("Applied $1 · Rejected $2 · Pending $3", applied,
        decisions.size - applied, delivery.count - decisions.size);
    }
    tally();
    section.append(progress);
    function superseded(id) {
      section.append(button(tr("Open revision"), () => void show(id), "btn open-revision"));
    }
    if (task.superseded_by) {
      superseded(task.superseded_by);
      return section;
    }
    const form = el("div", "workflow-form");
    const feedback = el("textarea");
    feedback.placeholder = tr("Describe what needs to change");
    feedback.setAttribute("aria-label", feedback.placeholder);
    feedback.maxLength = 4000;
    const error = el("p", "workflow-error");
    const revise = button(tr("Request changes"), async () => {
      const note = feedback.value.trim();
      if (!note) return feedback.focus();
      const plan = task.workflow, { goal, executor, connection, model } = task;
      const bindings = Object.fromEntries(Object.entries(task.bindings || {})
        .filter(([key]) => key !== "lead" && !task.inherited?.includes(key)));
      const materials = [task.materials, tr("Review feedback") + "\n" + note].filter(Boolean).join("\n\n");
      if (goal.length + materials.length + 14 > 32000) {
        error.textContent = tr("The patch and materials are too long.");
        return;
      }
      const candidate = materials + "\n\n" + patch;
      const initial = { goal, executor, connection, model, template: plan.id, bindings, limits: task.limits,
        rework_of: task.id, materials: patch && goal.length + candidate.length + 14 <= 32000 ? candidate : materials };
      revise.disabled = true;
      try {
        const key = draftKey(task.project, task.source) + ":revision:" + task.id;
        const next = await templateDraft(task.project, task.source, { ...templateRef(plan), tree: plan.tree },
          "", initial, key);
        if (!next || !section.isConnected) return;
        progress.remove();
        form.remove();
        section.querySelector(".edit-review")?.remove();
        superseded(next.id);
        if (card) appendCard(next.id);
        else void show(next.id);
      } finally { revise.disabled = false; }
    }, "btn request-revision");
    form.append(feedback, el("p", "muted", tr("Starting a revision disables writing this version.")), error, revise);
    section.append(form);
    if (view.overview?.project_edits && delivery.files.length) section.append(editReview(task, tally));
    if (!delivery.files.length) section.append(el("p", "workflow-error", tr("Review at most 16 files per delivery.")));
    return section;
  }

  function editReview(task, tally) {
    const section = el("section", "workflow-panel edit-review");
    const list = el("div", "workflow-panel"), error = el("p", "workflow-error");
    const request = body => api("/api/tasks/" + task.id + "/edits", body);
    const preview = button(tr("Preview changes"), async () => {
      preview.disabled = true;
      error.textContent = "";
      list.replaceChildren();
      try {
        const { files } = await request({ action: "preview" });
        for (const file of files) {
          const item = el("div", "workflow-template");
          item.append(el("strong", "raw", file.path + (file.line ? " · L" + file.line : "")));
          const state = el("p", "muted");
          const result = decision => {
            tally?.(file.path, decision);
            state.textContent = tr(decision === "apply" ? "Applied" : "Rejected");
            item.replaceChildren(el("strong", "raw", file.path), state);
          };
          if (file.error) item.append(el("p", "workflow-error", file.error));
          else if (file.decision) result(file.decision);
          else {
            const diff = el("pre", "workflow-preview-text raw");
            for (const [prefix, text] of [["− ", file.old], ["+ ", file.new]]) {
              if (text) diff.append(el("span", prefix === "+ " ? "edit-add" : "edit-remove",
                text.split("\n").map(line => prefix + line).join("\n") + "\n"));
            }
            const controls = el("div", "workflow-actions");
            const decide = async action => {
              if (action === "apply" && !await confirmDialog(tr("Apply this change?"),
                task.project + "/" + file.path, tr("Apply change"), { danger: true, extra: diff.cloneNode(true) })) {
                return;
              }
              if (!item.isConnected) return;
              controls.replaceChildren();
              try { result((await request({ action, token: file.token })).decision); }
              catch (failure) { state.textContent = failure.message; }
            };
            controls.append(button(tr("Apply change"), () => decide("apply"), "btn ink edit-apply"),
              button(tr("Reject"), () => decide("reject"), "btn edit-reject"));
            item.append(diff, controls, state);
          }
          list.append(item);
        }
      } catch (failure) { error.textContent = failure.message; }
      finally { preview.disabled = false; }
    }, "btn edit-preview");
    section.append(el("strong", "raw", task.project), preview, error, list);
    return section;
  }

  async function show(id, card = null) {
    const selected = card ? null : ++showSequence;
    if (!card) {
      currentTask = id;
      if (view.drawer) closeDrawer();
    }
    const heading = el(card ? "strong" : "h1", "raw", tr("Task details")), context = el("span", "muted raw");
    heading.tabIndex = -1;
    const panel = el("div", "workflow-panel"), status = el("p", "muted");
    status.setAttribute("role", "status");
    const goal = el("p", "workflow-goal raw"), out = el("pre", "workflow-output raw"), usage = el("p", "muted");
    const materials = el("details", "workflow-preview"), materialText = el("pre", "workflow-preview-text raw");
    const approval = el("section", "workflow-approval workflow-template");
    approval.hidden = true;
    const nodes = el("section", "workflow-review-nodes");
    const nodeRows = new Map(), spending = el("p", "muted raw");
    let used = 0;
    const meter = el("progress", "workflow-progress"), count = el("span", "muted raw");
    const jump = el("select", "workflow-jump");
    jump.setAttribute("aria-label", tr("Review nodes"));
    jump.addEventListener("change", () => {
      const row = nodeRows.get(jump.value);
      if (!row) return;
      row.details.open = true;
      row.title.focus({ preventScroll: true });
      row.details.scrollIntoView({ block: "nearest" });
      jump.value = "";
    });
    let addNode, diagram;
    const nodeStatus = { ...labels, waiting: "Waiting for subtask",
      pending: "Awaiting dependencies", blocked: "Blocked", skipped: "Skipped" };
    materials.hidden = true;
    materials.append(el("summary", "", "Materials"), materialText);
    const toolStatus = el("p", "muted workflow-tool");
    toolStatus.hidden = true;
    const stop = button("Stop task", async () => {
      stop.disabled = true;
      try { render(await api(`/api/tasks/${id}/stop`, {})); }
      catch (error) { status.textContent = error.message; stop.disabled = false; }
    });
    stop.hidden = true;
    const actions = el("div", "workflow-actions");
    actions.append(stop);
    if (card) {
      actions.append(button(tr("Details"), () => void show(id), "btn card-details"),
        button(tr("Hide card"), () => {
          thread.delete(id);
          saveCard(id, null);
          card.remove();
          input.focus();
        }, "btn card-hide"));
    } else {
      actions.append(button("Back to conversation", () => {
        close();
        input.focus();
      }));
    }
    const delegated = el("p", "workflow-delegation-count muted raw");
    panel.append(context, heading, actions, status, goal, materials, approval, nodes, toolStatus,
      delegated, out, usage);
    const live = () => panel.isConnected && (card !== null || selected === showSequence);
    function visible() {
      if (document.hidden) return false;
      if (!card) return true;
      const bounds = card.getBoundingClientRect(), area = feed.getBoundingClientRect();
      return card.open && !currentTask && bounds.bottom > area.top && bounds.top < area.bottom;
    }
    const reopen = () => { if (live()) void show(id, card); };
    if (card) {
      const summary = el("summary");
      summary.append(heading, status);
      card.replaceChildren(summary, panel);
      context.hidden = true;
    } else {
      taskView.replaceChildren(panel);
      taskView.scrollTop = 0;
      taskView.hidden = false;
      main.classList.add("workflow-open");
      heading.focus({ preventScroll: true });
      drawSessions();
    }
    let after = 0, text = "", failed = false, patchText = "";
    function approvalCard(task, evt) {
      approval.hidden = false;
      const plan = task.workflow;
      if (!approval.childElementCount) {
        approval.append(el("strong", "raw", localized(plan, "name") + " v" + plan.version),
          el("p", "raw", task.bindings ? tr(levels[task.approval])
            : [tr(levels[task.approval]), task.connection, task.model].join(" · ")),
          el("p", "muted", workflowScope(plan, task.bindings)), templateNodes(plan, task.bindings));
        for (const [key, focus] of Object.entries(task.restored_focus || {})) {
          const node = plan.nodes.find(n => n.id === key);
          if (!node) continue;
          const route = task.restored_routes[key] || key;
          approval.append(el("p", "raw", [localized(node, "role"), routeLabel(task.bindings[route]), focus]
            .join(" · ")));
        }
        if (task.routing) {
          const policy = task.routing;
          if (policy.review) approval.append(el("p", "", tr(routingLabels.review)));
          for (const node of plan.nodes.filter(n => n.parent)) {
            const role = localized(node, "role");
            if (policy.locks?.includes(node.id)) {
              approval.append(el("p", "raw", role + " · " + tr(routingLabels.locks)));
            }
            for (const key of ["children", "fallback"]) {
              const target = policy[key]?.[node.id];
              if (target) approval.append(el("p", "raw",
                [role, tr(routingLabels[key]), routeLabel(task.bindings[target])].join(" · ")));
            }
          }
        }
        if (task.delegates?.length) {
          const roles = plan.nodes.filter(n => task.delegates.includes(n.id)).map(n => localized(n, "role"));
          approval.append(el("p", "raw", roles.join(", ") + " · " + tr("Allow one subtask")));
        }
        if (task.limits) {
          approval.append(el("p", "muted raw", Object.entries(limits).map(([key, [label]]) =>
            tr(label) + " " + task.limits[key]).join(" · ")), spending);
        }
        if (evt.base) approval.append(el("code", "raw", "HEAD · " + evt.base));
      }
      const date = new Date(evt.time * 1000).toLocaleString();
      approval.append(el("p", "muted raw", date + " · " + tr(reasons[evt.reason])));
      if (task.status !== "pending" || evt.decision !== "pending") return;
      const controls = el("div", "workflow-actions"), error = el("p", "workflow-error");
      error.setAttribute("role", "alert");
      const decide = async (decision) => {
        if (decision === "edit" && recall(draftKey(task.project, task.source), null)) {
          const title = tr("Overwrites your changes");
          if (!await confirmDialog(title, task.project, tr("Replace"), { danger: true })) return;
        }
        for (const b of controls.children) b.disabled = true;
        try {
          await api(`/api/tasks/${id}/approval`, { decision, scope: evt.scope });
          pollOverview(true);
          if (!live()) return;
          if (card) delete card.dataset.status;
          reopen();
          if (decision === "edit") {
            const { goal, materials, executor, connection, model, bindings } = task;
            const overrides = Object.fromEntries(Object.entries(bindings || {})
              .filter(([key]) => key !== "lead" && !task.inherited?.includes(key)));
            await templateDraft(task.project, task.source, { ...templateRef(plan), tree: plan.tree }, "",
              { goal, materials, executor, connection, model, template: plan.id, bindings: overrides,
                limits: task.limits, delegates: task.delegates, routing: task.routing });
          }
        } catch (failure) {
          error.textContent = failure.message;
          for (const b of controls.children) b.disabled = false;
        }
      };
      controls.append(button(tr("Approve"), () => decide("approve"), "btn ink"),
        button(tr("Edit"), () => decide("edit")), button(tr("Reject"), () => decide("reject")));
      approval.append(controls, error);
    }
    const permissions = el("details", "workflow-template workflow-permissions");
    const policy = el("select"), delegation = el("input"), fallback = el("input");
    const requests = el("div", "workflow-panel"), policyError = el("p", "workflow-error");
    let policyVersion = 0;
    const savePolicy = button(tr("Save"), async () => {
      savePolicy.disabled = true;
      try {
        await api(`/api/tasks/${id}/permissions`, { version: policyVersion, level: policy.value,
          delegation: delegation.checked, fallback: fallback.checked });
      } catch (err) { policyError.textContent = err.message; savePolicy.disabled = false; }
    });
    function showPolicy(task) {
      const controls = el("div", "workflow-form");
      permissions.append(el("summary", "", tr("Run permissions")), controls);
      for (const [key, value] of Object.entries(levels)) {
        policy.append(new Option(tr(value), key));
        if (key === task.approval) break;
      }
      policy.value = task.approval;
      policy.setAttribute("aria-label", tr("Approval level"));
      const hint = tr("Changes apply to future calls. Manual mode asks before each call.");
      controls.append(policy, el("p", "muted", hint));
      for (const [control, label, visible] of [[delegation, "Allow one subtask", task.delegates?.length],
        [fallback, routingLabels.fallback, Object.keys(task.routing?.fallback || {}).length]]) {
        control.type = "checkbox";
        control.checked = true;
        const wrap = el("label", "workflow-delegate", tr(label));
        wrap.append(control);
        if (visible) controls.append(wrap);
      }
      controls.append(savePolicy, policyError);
      approval.after(permissions, requests);
    }
    function permissionEvent(task, evt) {
      if (evt.actor === "permissions") {
        policyVersion = evt.version;
        policy.value = evt.level;
        delegation.checked = evt.delegation;
        fallback.checked = evt.fallback;
        savePolicy.disabled = false;
        policyError.textContent = "";
        requests.replaceChildren();
        approval.append(el("p", "raw", [tr("Run permissions"), "v" + evt.version, tr(levels[evt.level]),
          !evt.delegation && "− " + tr("Allow one subtask"), !evt.fallback && "− " + tr(routingLabels.fallback)]
          .filter(Boolean).join(" · ")));
      } else if (evt.actor === "allow") {
        requests.querySelector('[data-request="' + evt.allow + '"]')?.remove();
      } else if (task.status === "running") {
        const row = el("div", "workflow-actions");
        row.dataset.request = evt.request;
        const allow = button(tr("Approve"), async () => {
          allow.disabled = true;
          try { await api(`/api/tasks/${id}/permissions`, { version: evt.version, allow: evt.request }); }
          catch (err) { toast(err.message); allow.disabled = false; }
        });
        row.append(el("span", "raw", [nodeRows.get(evt.node)?.role, evt.phase,
          routeLabel(task.bindings?.[evt.route] || task)].join(" · ")), allow);
        requests.append(row);
      }
    }
    function planChange(task, evt) {
      if (["permissions", "allow", "request"].includes(evt.actor)) return permissionEvent(task, evt);
      const roles = task.workflow.nodes.filter(node => node.parent && !node.custom);
      const name = key => localized(task.workflow.nodes.find(n => n.id === key), "role");
      if (evt.actor === "fallback") {
        const row = nodeRows.get(evt.role);
        row.details.append(el("p", "raw", tr(routingLabels.fallback) + " · " + routeLabel(task.bindings[evt.to])));
        return;
      }
      approval.querySelector(".workflow-revision")?.remove();
      const history = el("details", "workflow-history");
      history.append(el("summary", "raw", "v" + evt.version + " · " + tr("Details")));
      for (const { id: key } of roles) {
        history.append(el("p", "raw", name(key) + " · " + routeLabel(task.bindings[evt.routes[key]])),
          el("p", "workflow-goal raw", evt.focus[key]));
      }
      if (evt.instruction) history.append(el("p", "workflow-goal raw", evt.instruction));
      approval.append(history);
      if (evt.actor || task.status !== "running") return;
      const form = el("form", "workflow-form workflow-revision"), controls = {};
      form.append(el("strong", "", tr(routingLabels.review)));
      for (const { id: key } of roles) {
        const text = el("textarea"), route = el("select");
        text.value = evt.focus[key];
        text.maxLength = 1000;
        text.required = true;
        text.setAttribute("aria-label", name(key));
        route.setAttribute("aria-label", name(key));
        for (const node of task.workflow.nodes) {
          route.append(new Option(name(node.id) + " · " + routeLabel(task.bindings[node.id]), node.id));
        }
        route.value = evt.routes[key];
        route.disabled = Boolean(task.routing.locks?.includes(key));
        form.append(el("strong", "raw", name(key)), route, text);
        controls[key] = { text, route };
      }
      const submit = el("button", "btn ink", tr("Approve")), error = el("p", "workflow-error");
      submit.type = "submit";
      const instruction = el("input");
      instruction.maxLength = 2000;
      instruction.placeholder = tr("Describe a plan change");
      const propose = button(tr("Generate proposal"), () => form.requestSubmit());
      form.append(instruction, propose, error, submit);
      form.onsubmit = async event => {
        event.preventDefault();
        const focus = {}, routes = {};
        for (const [key, control] of Object.entries(controls)) {
          focus[key] = control.text.value;
          routes[key] = control.route.value;
        }
        const change = event.submitter === submit ? {} : { instruction: instruction.value };
        submit.disabled = propose.disabled = true;
        try { await api(`/api/tasks/${id}/revision`, { version: evt.version, focus, routes, ...change }); }
        catch (failure) { error.textContent = failure.message; submit.disabled = propose.disabled = false; }
      };
      approval.append(form);
    }

    const history = el("select", "workflow-run-history");
    history.setAttribute("aria-label", tr("History"));
    history.onchange = () => void show(history.value);
    const recovery = el("div", "workflow-actions workflow-recovery");
    (card ? actions : status).after(history, recovery);
    let previousRuns = "";
    function runControls(task) {
      const runs = task.history || [];
      history.hidden = runs.length < 2;
      const signature = JSON.stringify(runs);
      if (previousRuns !== signature) {
        previousRuns = signature;
        history.replaceChildren(...runs.map((run, index) => new Option(
          [tr("History") + " " + (index + 1), new Date(run.created * 1000).toLocaleString(),
            tr(labels[run.status])].join(" · "), run.id)));
        history.value = id;
      }
      const name = key => nodeRows.get(key)?.role || key;
      recovery.replaceChildren();
      const submit = (action, title) => {
        const control = button(title, async () => {
          const check = action === "reconcile";
          if (check && !await confirmDialog(title, tr("Verify previous actions before continuing."), tr("Confirm"))) {
            return;
          }
          control.disabled = true;
          try {
            const next = await api('/api/tasks/' + id + '/' + action, check ? { checked: true } : {});
            pollOverview(true);
            if (live()) card ? appendCard(next.id) : void show(next.id);
          } catch (error) { toast(error.message); control.disabled = false; }
        });
        control.dataset.action = action;
        recovery.append(control);
      };
      if (task.status === "unconfirmed") {
        const info = task.recovery;
        const waiting = [...new Set([...Object.keys(info?.outstanding || {}), ...(info?.active || [])])];
        recovery.append(el("p", "raw", [tr("Verify previous actions before continuing."),
          ...waiting.map(name)].join(" · ")), button(tr("Refresh"), reopen));
        if (info?.can_reconcile) submit("reconcile", tr("Finish reconciliation"));
      }
      const latest = runs.filter(r => !["stopped", "rejected"].includes(r.status)).at(-1);
      if (supportsM4() && task.status === "failed" && task.workflow && (!latest || latest.id === id)) {
        submit("retry", tr("Retry failed branches"));
      }
      if (task.reused?.length) {
        recovery.append(el("p", "raw", [tr("Reused results"), ...task.reused.map(name)].join(" · ")));
      }
      recovery.hidden = !recovery.childElementCount;
    }

    function render(task) {
      const model = task.result.actual_model || task.model;
      const executor = tr(executors[task.executor] || task.executor);
      status.textContent = [tr(labels[task.status]), executor, model].filter(Boolean).join(" · ");
      heading.textContent = task.title;
      if (card) card.dataset.status = task.status;
      context.textContent = task.project || tr("No project");
      goal.textContent = task.goal;
      materials.hidden = !task.materials;
      materialText.textContent = task.materials || "";
      if (task.workflow && task.status === "running" && !permissions.isConnected) showPolicy(task);
      if (task.workflow && !nodeRows.size) {
        nodes.append(el("h2", "", tr("$1 levels · $2 nodes", task.depth, task.workflow.nodes.length)));
        const toolbar = el("div", "workflow-actions workflow-navigation");
        meter.max = task.workflow.nodes.length;
        jump.append(new Option(tr("Review nodes"), ""));
        const toggle = button("", () => {
          const expand = [...nodeRows.values()].some((row) => !row.details.open);
          for (const row of nodeRows.values()) row.details.open = expand;
        });
        const sync = () => {
          const expand = [...nodeRows.values()].some((row) => !row.details.open);
          toggle.textContent = (expand ? "＋ " : "− ") + tr("Details");
          toggle.setAttribute("aria-expanded", String(!expand));
        };
        toolbar.append(meter, count, jump, toggle);
        diagram = runCanvas(nodeRows, nodeStatus);
        nodes.append(toolbar, diagram.root);
        addNode = (node) => {
          const details = el("details", "workflow-template"), title = el("summary", "raw");
          const content = el("pre", "workflow-preview-text raw");
          const state = task.status === "stopped" ? nodeStatus.stopped : nodeStatus.pending;
          const role = branchLabel(node, localized(node, "role"));
          title.textContent = role + " · " + tr(state);
          hierarchy(task.workflow, node, details);
          details.dataset.node = node.id;
          details.append(title);
          if (task.bindings && !node.kind) {
            const assignment = routeLabel(node.binding || task.bindings[node.id]);
            details.append(el("p", "muted raw workflow-assignment", assignment));
          }
          if (node.reason) details.append(el("p", "workflow-goal raw", node.reason));
          details.append(content);
          if (node.reason) nodeRows.get(node.parent).details.after(details);
          else nodes.append(details);
          const option = new Option(role, node.id);
          jump.append(option);
          details.addEventListener("toggle", sync);
          nodeRows.set(node.id, { node, title, content, role, details, option, state: "pending" });
        };
        task.workflow.nodes.forEach(addNode);
        sync();
      }
      for (const evt of task.events) {
        if (evt.seq <= after) continue;
        after = evt.seq;
        if (evt.kind === "approval") approvalCard(task, evt);
        if (evt.kind === "plan_change") planChange(task, evt);
        if (evt.kind === "call" && task.limits) {
          const row = nodeRows.get(evt.node);
          if (!row.calls) {
            row.calls = el("p", "muted raw");
            row.details.insertBefore(row.calls, row.content);
            row.used = 0;
          }
          row.calls.textContent = tr("Executor calls") + " · " + (++row.used);
          used++;
        }
        if (evt.kind === "text") text += evt.text;
        if (evt.kind === "tool") {
          const row = nodeRows.get(evt.node);
          if (row) row.tool = evt.started ? tr("Tool $1", evt.name) : "";
          toolStatus.hidden = false;
          toolStatus.textContent = [nodeRows.get(evt.node)?.role, tr("Tool $1", evt.name)].filter(Boolean).join(" · ");
        }
        if (evt.kind === "delegation" && !nodeRows.has(evt.id)) {
          const { parent, delegate, reason, binding } = evt;
          addNode({ id: evt.id, parent, role: delegate, role_zh: delegate, reason, binding, dynamic: true });
          meter.max = nodeRows.size;
          nodes.querySelector("h2").textContent = tr("$1 levels · $2 nodes", evt.depth, nodeRows.size);
        }
        if (evt.kind === "node" && nodeRows.has(evt.node)) {
          const row = nodeRows.get(evt.node);
          const result = evt.result;
          row.seq = evt.seq;
          const planned = evt.status === "running" && result.phase === "plan" && result.decision;
          row.state = planned ? "waiting" : evt.status;
          row.title.textContent = row.role + " · " + tr(nodeStatus[row.state]);
          if (result.route && task.bindings) {
            row.details.querySelector(".workflow-assignment").textContent = routeLabel(task.bindings[result.route]);
          }
          const usage = result.usage;
          const decision = result.decision;
          let report = evt.status === "waiting" ? null : result.output;
          if (typeof result.matched === "boolean") report = (result.matched ? "✓ " : "✕ ") + tr("Condition");
          if (result.phase === "join") {
            report = tr("Join") + " · " + JSON.parse(result.output).map(key => nodeRows.get(key)?.role).join(", ");
          }
          if (decision?.revise) {
            const names = [decision.revise].flat().map(key => nodeRows.get(key)?.role).join(", ");
            report = [tr("Review feedback"), names, decision.feedback].join(" · ");
          } else if (decision) {
            report = Object.entries(decision).map(([key, value]) => nodeRows.get(key)?.role + " · " + value)
              .join("\n");
          }
          if (evt.node === "implement" && result.artifact && result.output) {
            patchText = result.output;
            const patch = result.output, version = result.artifact.version;
            const download = button(tr("Download") + " · v" + version + ".patch", () =>
              saveBlob(new Blob([patch], { type: "text/plain" }), `workflow-${id}-v${version}.patch`));
            row.details.append(download, el("pre", "workflow-preview-text raw", result.artifact.workspace));
          }
          const artifact = result.artifact;
          const version = artifact && "v" + artifact.version + " · " + artifact.sha256.slice(0, 12);
          const outcome = typeof result.passed === "boolean" && tr(result.passed ? "Passed" : "Failed");
          const entry = [result.reused && tr("Reused results"), version, outcome, result.error,
            result.actual_model, report,
            usage && tr("$1 input tokens · $2 output tokens", usage.input_tokens, usage.output_tokens),
          ].filter(Boolean).join("\n\n");
          row.error = result.error || "";
          if (evt.status !== "running") row.tool = "";
          row.preview = result.reused ? tr("Reused results") : report || result.actual_model || "";
          if (result.phase === "invalidated") {
            const history = el("details", "workflow-history");
            history.append(el("summary", "", tr("Previous attempt")), el("pre", "workflow-preview-text raw",
              row.content.textContent));
            row.details.append(history);
            row.content.textContent = "";
          }
          if (entry) row.content.textContent = [row.content.textContent, entry].filter(Boolean).join("\n\n");
        }
      }
      for (const row of nodeRows.values()) {
        if ((["stopped", "rejected", "pending"].includes(task.status) && row.state === "pending")
            || (task.status === "unconfirmed" && row.state === "running")) {
          row.title.textContent = row.role + " · " + tr(labels[task.status]);
        }
      }
      if (nodeRows.size) {
        let done = 0;
        for (const row of nodeRows.values()) {
          row.option.textContent = row.title.textContent;
          row.details.dataset.status = row.state;
          if (["completed", "skipped"].includes(row.state)) done++;
        }
        meter.value = done;
        count.textContent = done + " / " + nodeRows.size;
        meter.setAttribute("aria-label", tr("Done") + " " + count.textContent);
        diagram.render(task, count.textContent, text);
      }
      if (task.limits) {
        const cost = task.result.cost_usd == null ? tr("Cost unknown") : "$" + task.result.cost_usd;
        spending.textContent = tr("Executor calls") + " " + used + " / " + task.limits.calls + " · " + cost;
      }
      delegated.hidden = !task.delegates?.length;
      if (!delegated.hidden) delegated.textContent = tr("Delegated subtasks") + " · " + task.children.length;
      const follow = card?.open && feed.scrollHeight - feed.scrollTop - feed.clientHeight < 32;
      out.textContent = task.result.output ?? text;
      if (follow && card === feed.lastElementChild) feed.scrollTop = feed.scrollHeight;
      if (task.result.error) usage.textContent = task.result.error;
      else if (task.result.usage) {
        const { input_tokens, output_tokens } = task.result.usage;
        usage.textContent = tr("$1 input tokens · $2 output tokens", input_tokens, output_tokens)
          + (task.result.cost_usd == null ? "" : ` · $${task.result.cost_usd}`);
      }
      if (task.result.truncated || task.result.incomplete) {
        panel.querySelector(".workflow-limit")?.remove();
        panel.append(el("p", "workflow-limit muted", "The answer reached an output limit."));
      }
      if (task.status !== "running") {
        approval.querySelector(".workflow-revision")?.remove();
        permissions.remove();
        requests.remove();
      }
      if (supportsM4() && task.workflow && task.status === "completed" && !actions.querySelector(".workflow-preset")) {
        actions.append(presetEditor(task.workflow, task.project, result => {
          toast(tr("Template library") + " · " + result.name);
        }, id));
      }
      if (task.status === "completed" && task.result.delivery && !panel.querySelector(".delivery-review")) {
        out.before(deliveryReview(task, card, patchText));
      }
      if (task.propose_edits && task.status === "completed" && !panel.querySelector(".edit-review")) {
        out.before(editReview(task));
      }
      if (card && task.status === "completed" && task.result.output && !actions.querySelector(".card-context")) {
        actions.append(button(tr("Use as context"), () => {
          const quote = [task.goal, task.result.output].join("\n\n").split("\n").map(line => "> " + line).join("\n");
          const text = [input.value, quote].filter(Boolean).join("\n\n") + "\n\n";
          if (text.length > 32000) return notice(tr("Select a shorter excerpt to use as context."));
          setInput(text);
          grow();
        }, "btn card-context"));
      }
      if (!task.workflow && task.status === "completed" && task.result.output
          && (task.executor === "model" || external.includes(task.executor)) && !panel.querySelector(".task-reply")) {
        panel.append(replyForm(task, card));
      }
      runControls(task);
      stop.hidden = !active(task.status);
      stop.disabled = task.status === "stopping";
      if (!card && task.source && !panel.querySelector(".workflow-source")) {
        panel.append(button("Open source conversation", () => guard(openSession)(task.source), "btn workflow-source"));
      }
    }
    while (live()) {
      let task;
      try { task = await api(`/api/tasks/${id}?after=${after}`); }
      catch (error) {
        status.textContent = error.message;
        if (error.httpStatus === 404) break;
        failed = true;
      }
      if (!live()) break;
      if (task) {
        failed = false;
        render(task);
        if (task.status === "unconfirmed" && !task.recovery?.can_reconcile) {
          await new Promise(resolve => setTimeout(resolve, 3000));
          continue;
        }
        if (!active(task.status)) {
          if (task.status !== "pending" && task.review_since && visible()) {
            await api(`/api/tasks/${id}/review`, {}).catch((error) => toast(error.message));
          }
          pollOverview(true);
          break;
        }
      }
      await new Promise((resolve) => setTimeout(resolve, failed ? 2000 : 350));
    }
  }

  function close() {
    if (!currentTask) return;
    currentTask = null;
    ++showSequence;
    taskView.replaceChildren();
    taskView.hidden = true;
    main.classList.remove("workflow-open");
    drawSessions();
  }

  let selection = "";
  const selectedText = () => {
    const selected = window.getSelection();
    return selected && log.contains(selected.anchorNode) && log.contains(selected.focusNode)
      ? selected.toString().slice(0, 32_000) : "";
  };
  const fromChat = button("New task", () => {
    const materials = selection || selectedText();
    selection = "";
    void draft(view.session ? view.state?.project ?? null : place() ?? null, view.session, materials);
  }, "chip workflow-from-chat");
  fromChat.addEventListener("pointerdown", () => {
    selection = selectedText();
  });
  const related = button("Related tasks", () => history(view.state?.project ?? null, view.session),
    "chip workflow-related");
  $("attach").after(fromChat, related);
  const meter = button("", () => showContext(), "icon chat-context");
  if (desktop) {
    fromChat.classList.replace("chip", "icon");
    fromChat.replaceChildren(icon("taskShield"));
    meter.hidden = true;
    $("send").before(meter);
  }
  const bots = el("section", "workspace-bots");
  if (desktop) {
    const toggle = button("Bots", () => {
      list.hidden = !list.hidden;
      toggle.setAttribute("aria-expanded", String(!list.hidden));
      keep("workfreehand.bots.folded", list.hidden);
    }, "bots-toggle nav-action");
    const list = el("div", "bots-list");
    list.hidden = recall("workfreehand.bots.folded", true) === true;
    toggle.setAttribute("aria-expanded", String(!list.hidden));
    toggle.prepend(icon("bot"));
    toggle.append(icon("down"));
    for (const id of botIds) {
      const entry = button(executors[id], () => {
        const project = view.session ? view.state?.project : place();
        void draft(project ?? null, view.session, "", id);
      }, "bot-entry");
      entry.dataset.bot = id;
      entry.prepend(el("span", "bot-avatar", executors[id][0]));
      list.append(entry);
    }
    const configure = button("Bots & Agents", () => openSettings("agents"), "bot-entry-link bots-configure");
    list.append(configure);
    bots.append(toggle, list);
    addEventListener("storage", event => {
      if (!event.key || event.key === preferencesKey) refreshBots();
    });
    $("inbox").after(bots);
    refreshBots();
  }
  function taskLocation(project, source) {
    return { source, ...(project ? { cwd: project } : { no_project: true }) };
  }

  // Reuse the task ID after a lost response, but never for an edited request.
  function taskSender() {
    let last, id;
    return async body => {
      const signature = JSON.stringify(body);
      if (signature !== last) {
        last = signature;
        id = crypto.randomUUID();
      }
      const task = await api("/api/tasks", { ...body, id });
      last = null;
      pollOverview(true);
      return task;
    };
  }

  function replyForm(task, card) {
    const form = el("form", "workflow-form task-reply");
    const question = el("textarea");
    question.rows = 2;
    question.placeholder = tr("Ask a follow-up");
    question.setAttribute("aria-label", question.placeholder);
    question.maxLength = 32000;
    const resume = el("input");
    resume.type = "checkbox";
    resume.checked = !!(task.native && task.result.executor_session);
    const option = el("label", "native-session");
    option.append(resume, tr("Resume native session"));
    option.hidden = !resume.checked;
    const previous = [task.materials, "User: " + task.goal, "Assistant: " + task.result.output]
      .filter(Boolean).join("\n\n");
    const preview = el("details"), history = el("pre", "workflow-preview-text raw");
    preview.append(el("summary", "", tr("Previous messages sent with this question")), history);
    const warning = el("p", "muted", tr("Only the most recent text will be sent."));
    const send = el("button", "btn ink", tr("Send"));
    send.type = "submit";
    const error = el("p", "workflow-error");
    const key = "workfreehand.reply:" + task.id;
    question.value = recall(key, "") || "";
    function update() {
      const available = Math.max(0, 32000 - question.value.trim().length - "\n\nMaterials:\n".length);
      history.textContent = previous.slice(Math.max(0, previous.length - available));
      preview.hidden = resume.checked;
      warning.hidden = resume.checked || previous.length <= available;
      send.disabled = !question.value.trim() || (!resume.checked && !available);
    }
    update();
    resume.onchange = update;
    question.addEventListener("input", () => { keep(key, question.value); update(); });
    question.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.shiftKey && !composing(event)) {
        event.preventDefault();
        form.requestSubmit();
      }
    });
    const submit = taskSender();
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (send.disabled) return;
      send.disabled = question.disabled = resume.disabled = true;
      try {
        const next = await submit({ ...taskLocation(task.project, task.source), goal: question.value.trim(),
          executor: task.executor, model: task.model, connection: task.connection, inline: !!card,
          ...(resume.checked ? { native: true, native_parent: task.id } : { materials: history.textContent }) });
        keep(key, null);
        if (form.isConnected) {
          if (card) {
            card.open = false;
            appendCard(next.id);
          } else void show(next.id);
        }
      } catch (failure) {
        error.textContent = failure.message;
        send.disabled = question.disabled = resume.disabled = false;
      }
    });
    form.append(option, preview, warning, question, error, send);
    return form;
  }

  function taskComposer() {
    const row = el("div", "execution-picker");
    const mode = el("select"), target = el("select"), model = el("input", "raw");
    const hint = el("span", "muted");
    const loadAgain = button("↻", () => refresh(true), "icon");
    const create = taskSender();
    const choices = new Map();
    const project = () => view.session ? view.state?.project ?? null : place() ?? null;
    const scope = () => JSON.stringify([project(), view.session]);
    let current, generation = 0, catalog = [], profiles = [], loading = false;
    const active = () => !row.hidden && (mode.value !== "agent" || target.value !== "freehand");
    const native = el("input"), persist = el("label", "native-session");
    native.type = "checkbox";
    persist.append(native, tr("Save native session"));
    persist.title = tr("The CLI stores this conversation locally for follow-ups.");
    const permission = el("select", "edit-permission");
    permission.setAttribute("aria-label", tr("Project access"));
    permission.append(new Option(tr("Read only"), "read"), new Option(tr("Propose edits"), "propose"));
    const instruction = el("p", "edit-instruction");
    instruction.hidden = true;
    permission.onchange = () => {
      instruction.hidden = permission.hidden || permission.value !== "propose";
      instruction.textContent = tr("Return only a JSON array of edits. One edit per file.")
        + " " + tr("Use a unique original fragment or an empty old value for a new file.") +
        ' [{"path":"src/example.py","old":"before","new":"after"}]';
    };
    row.append(mode, target, model, permission, hint, persist, loadAgain, instruction);
    row.hidden = true;
    $("input-wrap").before(row);
    model.maxLength = 1000;
    function labels() {
      mode.setAttribute("aria-label", tr("Execution mode"));
      const selected = mode.value || "agent";
      mode.replaceChildren(new Option(tr("Model"), "model"), new Option(tr("Agent"), "agent"),
        new Option(tr("Workflow"), "workflow"));
      mode.value = selected;
      loadAgain.title = tr("Refresh");
      loadAgain.setAttribute("aria-label", loadAgain.title);
      model.setAttribute("aria-label", tr("Model"));
    }
    labels();
    function display() {
      const local = mode.value === "model", workflow = mode.value === "workflow";
      $("composer").classList.toggle("task-mode", active());
      $("composer").classList.toggle("external-mode", active() && !local);
      target.setAttribute("aria-label", tr(local ? "Connection" : workflow ? "Workflow" : "Agent"));
      persist.hidden = !view.overview?.task_cards || !external.includes(target.value) || mode.value !== "agent";
      permission.hidden = persist.hidden || !view.overview?.project_edits || !project();
      if (permission.hidden) permission.value = "read";
      permission.onchange();
      model.hidden = workflow || !active() || !target.value;
      model.placeholder = tr(local ? "Model" : "Use the CLI default");
      hint.textContent = tr(loading ? "Loading…" : local ? "Text only" : workflow ? "Review plan"
        : active() && permission.hidden ? "Read-only agent" : "");
      hint.hidden = !hint.textContent;
      loadAgain.hidden = !active() || loading;
    }
    function selectTarget() {
      native.checked = false;
      permission.value = "read";
      model.value = mode.value === "model" ? profiles.find(p => p.id === target.value)?.model || ""
        : defaultFor(target.value);
      display();
    }
    async function refresh(restore = false) {
      const version = ++generation;
      const choice = restore && choices.get(current);
      const saved = choice?.target || "";
      const value = choice?.model || "";
      const agent = mode.value === "agent";
      target.replaceChildren();
      if (agent) {
        for (const id of botIds) target.append(new Option(executors[id], id));
        target.value = saved || "freehand";
      }
      model.value = value;
      loading = target.disabled = model.disabled = true;
      display();
      try {
        if (mode.value === "workflow") {
          const result = await api("/api/workflow-templates");
          const query = project() ? "?" + new URLSearchParams({ cwd: project() }) : "";
          const savedFlows = supportsM4() ? await api(savedPath + query) : { templates: [] };
          if (generation !== version) return;
          const favorites = recall(favoritesKey, []);
          catalog = [...savedFlows.templates, ...result.templates];
          if (Array.isArray(favorites)) catalog.sort((a, b) => +favorites.includes(b.id) - +favorites.includes(a.id));
          target.append(new Option(tr("Select a workflow"), ""));
          for (const item of catalog) target.append(new Option(localized(item, "name") || item.name, item.id));
          target.value = saved;
        } else {
          const caps = await api("/api/task-executors");
          if (generation !== version) return;
          if (agent) {
            for (const option of target.options) {
              if (option.value === "freehand") continue;
              if (!caps.tools.some(t => t.id === option.value && t.execution === "read_only")) {
                option.disabled = true;
                option.text += " · " + tr("Unavailable");
              }
            }
          } else {
            profiles = caps.connections.filter(p => p.supported);
            selectConnection(target, profiles, saved, caps.active_connection);
            if (!profiles.length && !saved) target.append(new Option(tr("Unavailable"), ""));
          }
        }
        selectTarget();
        if (saved && target.value === saved) model.value = value;
      } catch (failure) {
        if (version === generation) {
          if (agent) {
            for (const option of target.options) option.disabled = option.value !== "freehand";
          }
          notice(failure.message);
        }
      } finally {
        if (version === generation) {
          loading = target.disabled = model.disabled = false;
          display();
        }
      }
    }
    function rememberChoice() {
      choices.set(current, { mode: mode.value, target: target.value, model: model.value });
    }
    mode.onchange = () => {
      choices.set(current, { mode: mode.value });
      void refresh();
    };
    target.onchange = () => {
      selectTarget();
      rememberChoice();
    };
    model.oninput = rememberChoice;
    addEventListener("freehand-language", () => {
      labels();
      if (!row.hidden) void refresh(true);
    });
    function sync() {
      row.hidden = !enabled();
      if (row.hidden) {
        ++generation;
        current = null;
        switchThread(null);
        display();
      } else if (current !== scope()) {
        current = scope();
        switchThread(current);
        mode.value = choices.get(current)?.mode || "agent";
        void refresh(true);
      }
    }
    async function submit(text) {
      if (view.images.length || view.files.length) {
        return notice(tr("Remove attachments or switch to Freehand."));
      }
      if (view.overview?.workflow_error) return notice(compatibility());
      if (loading) return notice(tr("Loading…"));
      if (!target.value || target.selectedOptions[0]?.disabled) {
        if (mode.value === "model" && !profiles.length) return openSettings("account");
        return notice(tr(mode.value === "workflow" ? "Select a workflow" : "Unavailable"));
      }
      const source = view.session, folder = project(), original = input.value, location = scope();
      view.sending = true;
      try {
        let task;
        if (mode.value === "workflow") {
          const item = catalog.find(t => t.id === target.value);
          const ref = item.preset ? { template: item.preset.template, version: item.preset.version,
            tree: item.preset.tree } : templateRef(item);
          const cwd = folder || await chooseTemplateProject();
          if (!cwd || scope() !== location) return;
          const key = draftKey(cwd, source) + ":composer:" + item.id;
          const saved = recall(key, null);
          const initial = saved?.composerGoal === text ? saved : { ...item.preset, goal: text, composerGoal: text };
          task = await templateDraft(cwd, folder ? source : null, ref, "", initial, key);
        } else {
          const local = mode.value === "model";
          if (local && !model.value.trim()) return model.focus();
          const propose = !permission.hidden && permission.value === "propose";
          const goal = propose ? text + "\n\n" + instruction.textContent : text;
          task = await create({ ...taskLocation(folder, source), goal, model: model.value.trim(),
            propose_edits: propose, inline: true, native: !persist.hidden && native.checked,
            executor: local ? "model" : target.value, connection: local ? target.value : null });
        }
        if (!task || scope() !== location || currentTask) return;
        if (original === input.value) { setInput(""); grow(); }
        permission.value = "read";
        permission.onchange();
        appendCard(task.id);
      } catch (failure) { notice(failure.message); }
      finally { view.sending = false; }
    }
    return { sync, active, submit };
  }

  const composer = taskComposer();
  const controls = () => {
    composer.sync();
    // Pending runs do not poll. Approval may happen in the detail view or another window.
    for (const card of feed.querySelectorAll('.task-card[data-status="pending"]')) {
      const id = card.dataset.id;
      const groups = Object.values(view.overview?.task_groups || {});
      const task = groups.flatMap(group => group.items).find(item => item.id === id);
      if (task && task.status !== "pending") {
        delete card.dataset.status;
        void show(id, card);
      }
    }
    bots.hidden = !enabled();
    if (desktop) {
      $("new-conversation").hidden = !enabled();
      document.querySelector(".rail-bots").hidden = !enabled();
    }
    fromChat.hidden = !enabled();
    if (desktop) {
      fromChat.title = tr("New task");
      fromChat.setAttribute("aria-label", fromChat.title);
      const st = view.state;
      meter.hidden = !view.session || !st?.context_window;
      if (!meter.hidden) {
        const used = Math.min(100, Math.round(100 * (st.context_tokens || 0) / st.context_window));
        meter.style.setProperty("--used", used + "%");
        meter.title = tr("Context") + " · " + used + "%";
        meter.setAttribute("aria-label", meter.title);
      }
    }
    related.hidden = !enabled() || !view.session
      || !group(view.state?.project).items.some((task) => task.source === view.session);
  };
  addEventListener("freehand-state", controls);
  window.freehandTasks = { enabled, composer, newMenu, projectStatus, runningOnly, forProject, groupRows, appendHistory,
    searchRows, controls, close, pendingTasks, reviewRows, templateLibrary, applyTemplate, agentSettings };
  controls();
})();
