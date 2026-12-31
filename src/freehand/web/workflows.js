(() => {
  const { tr } = window.freehandI18n;
  const active = (status) => status === "running" || status === "stopping";
  const labels = { running: "Running", stopping: "Stopping…", completed: "Completed", failed: "Failed",
    stopped: "Stopped", unconfirmed: "Status unconfirmed" };
  const executors = { demo: "Offline example", model: "Model only", freehand: "Freehand", codex: "Codex",
    claude: "Claude Code", pi: "Pi", opencode: "OpenCode" };
  const external = ["codex", "claude", "pi", "opencode"];
  const group = (project) => view.overview?.task_groups?.[project || ""] || { items: [], active: 0, count: 0 };
  const enabled = () => Boolean(desktop && view.overview?.workflows === 1);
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
    row.append(icon("file"), el("span", "name raw", task.title), el("span", "meta", tr(labels[task.status])));
    row.title = task.project || tr("No project");
    return row;
  }

  function pendingTasks() {
    if (!enabled()) return [];
    return Object.values(view.overview?.task_groups || {}).flatMap(({ items }) => items)
      .filter((task) => task.review_since)
      .sort((a, b) => b.review_since - a.review_since);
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
    const shown = runningOnly(project) ? running : [...pending, ...running, ...recent];
    return shown.map((task) => ({ date: task.review_since || task.created,
      priority: task.review_since ? 0 : active(task.status) ? 1 : 3,
      draw: () => taskRow(task) }));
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

  async function draft(project, source = null, selection = "") {
    const key = `workfreehand.draft:${JSON.stringify([project, source])}`;
    const previous = recall(key, {}) || {};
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
      mode.value = Object.hasOwn(executors, previous.executor) ? previous.executor : profiles.length ? "model" : "demo";
      profile.append(...profiles.map((p) => option(p.id, p.name)));
      const wanted = previous.connection || capable.active_connection;
      if (profiles.some((p) => p.id === wanted)) profile.value = wanted;
      const defaultModel = () => profiles.find((p) => p.id === profile.value)?.model || "";
      model.value = external.includes(previous.executor) ? defaultModel() : previous.model || defaultModel();
      externalModel.value = external.includes(previous.executor) ? previous.model || "" : "";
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
        const unavailable = Boolean(mode.selectedOptions[0]?.disabled);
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
      mode.addEventListener("change", () => { externalModel.value = ""; sync(); remember(); });
      profile.addEventListener("change", () => { model.value = defaultModel(); sync(); remember(); });
      const probes = el("details"), items = el("ul", "workflow-probes");
      const drawProbes = (tools) => items.replaceChildren(...tools.map((tool) => {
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
          drawProbes(tools);
        }
        catch (error) { items.replaceChildren(el("li", "", error.message)); }
        finally { probe.disabled = false; }
      });
      drawProbes(capable.tools);
      probes.append(el("summary", "", "External agent availability"), items, probe);
      const error = el("div", "workflow-error");
      error.setAttribute("role", "alert");
      sync();
      form.append(field("Task goal", goal), field("Materials", materials), field("Executor", mode), modelFields,
        externalField, describe, probes, preview, error, run);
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
    if (task) void show(task.id);
  }

  async function show(id) {
    const selected = ++showSequence;
    currentTask = id;
    if (view.drawer) closeDrawer();
    const heading = el("h1", "raw", "Task details"), context = el("span", "muted raw");
    heading.tabIndex = -1;
    const panel = el("div", "workflow-panel"), status = el("p", "muted");
    status.setAttribute("role", "status");
    const goal = el("p", "workflow-goal raw"), out = el("pre", "workflow-output raw"), usage = el("p", "muted");
    const materials = el("details", "workflow-preview"), materialText = el("pre", "workflow-preview-text raw");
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
    actions.append(stop, button("Back to conversation", () => {
      close();
      input.focus();
    }));
    panel.append(context, heading, actions, status, goal, materials, toolStatus, out, usage);
    taskView.replaceChildren(panel);
    taskView.hidden = false;
    main.classList.add("workflow-open");
    heading.focus({ preventScroll: true });
    drawSessions();
    let after = 0, text = "", failed = false;
    function render(task) {
      const model = task.result.actual_model || task.model;
      const executor = tr(executors[task.executor] || task.executor);
      status.textContent = [tr(labels[task.status]), executor, model].filter(Boolean).join(" · ");
      heading.textContent = task.title;
      context.textContent = task.project || tr("No project");
      goal.textContent = task.goal;
      materials.hidden = !task.materials;
      materialText.textContent = task.materials || "";
      for (const evt of task.events) {
        if (evt.seq <= after) continue;
        after = evt.seq;
        if (evt.kind === "text") text += evt.text;
        if (evt.kind === "tool") {
          toolStatus.hidden = false;
          toolStatus.textContent = tr("Tool $1", evt.name);
        }
      }
      out.textContent = task.result.output ?? text;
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
      stop.hidden = !active(task.status);
      stop.disabled = task.status === "stopping";
      if (task.source && !panel.querySelector(".workflow-source")) panel.append(button("Open source conversation",
        () => guard(openSession)(task.source), "btn workflow-source"));
    }
    while (selected === showSequence && panel.isConnected) {
      let task;
      try { task = await api(`/api/tasks/${id}?after=${after}`); }
      catch (error) {
        status.textContent = error.message;
        if (error.httpStatus === 404) break;
        failed = true;
      }
      if (selected !== showSequence || !panel.isConnected) break;
      if (task) {
        failed = false;
        render(task);
        if (!active(task.status)) {
          if (task.review_since && !document.hidden) {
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
  const controls = () => {
    fromChat.hidden = !enabled();
    related.hidden = !enabled() || !view.session
      || !group(view.state?.project).items.some((task) => task.source === view.session);
  };
  addEventListener("freehand-state", controls);
  window.freehandTasks = { enabled, newMenu, projectStatus, runningOnly, forProject, appendHistory, searchRows,
    controls, close, pendingTasks, reviewRows };
  controls();
})();
