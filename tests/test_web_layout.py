"""The simplified navigation keeps project tools reachable, including in narrow windows; no model APIs."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import test_web_e2e as e2e
import test_workbench as wb
from freehand import session, workflow_templates
from test_web_workbench import start

chrome_page = e2e.chrome_page
client = wb.client
TEMPLATE_COUNT = len(workflow_templates.catalog())


def menu_item(page, label):
    page.eval("[...document.querySelectorAll('.pop button')].find(b => "
              "(b.querySelector('.menu-label') || b).textContent === "
              + json.dumps(label) + ").click()")


def workspace_menu(page):
    page.eval("document.querySelector('.workspace-menu').click()")
    page.wait_for("Boolean(document.querySelector('.pop [role=menuitem]'))")


def pointer(page, x, y, kind):
    page.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1})


def click_at(page, x, y):
    pointer(page, x, y, "mousePressed")
    pointer(page, x, y, "mouseReleased")


def click_control(page, selector):
    x, y = page.eval("(() => {const r = document.querySelector(" + json.dumps(selector)
                     + ").getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]})()")
    click_at(page, x, y)


def press_enter(page):
    page.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter",
                                         "windowsVirtualKeyCode": 13, "text": "\r"})
    page.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter",
                                         "windowsVirtualKeyCode": 13})


def assert_three_header_icons(page):
    assert page.eval("(() => {const buttons = [...document.querySelectorAll('.head-tools button')]; "
                     "const boxes = buttons.map(b => b.getBoundingClientRect()); "
                     "return buttons.length === 3 && buttons.every(b => b.checkVisibility() && !b.textContent) "
                     "&& boxes.every(b => b.width === 30 && b.height === 30 && b.top === boxes[0].top) "
                     "&& boxes[1].left - boxes[0].right === boxes[2].left - boxes[1].right "
                     "&& boxes[2].right <= innerWidth && $('title').getBoundingClientRect().right <= boxes[0].left})()")


def test_desktop_workspace_docks_its_sidebar_and_file_panel(client, chrome_page):
    page = chrome_page
    page.set_viewport(1200, 800)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.wait_for("document.querySelector('.drawer-tabs .on')?.dataset.panel === 'files'")
    page.wait_for("getComputedStyle($('drawer')).transform === 'none'")
    assert page.eval("document.querySelector('.desktop-wordmark').checkVisibility()")
    assert page.eval("document.title.endsWith('WorkFreeHand')")
    assert page.eval("""!document.querySelector('.workspace-rail').checkVisibility() &&
        $('projects').nextElementSibling === $('conversations') &&
        $('new-conversation').closest('.create-actions') &&
        document.querySelectorAll('.drawer-tabs button[aria-label] svg').length === 4 &&
        document.querySelector('.workspace-create').checkVisibility() &&
        $('head').offsetHeight === document.querySelector('#drawer > header').offsetHeight""")
    assert page.eval("""(() => {
        const side = $('side').getBoundingClientRect();
        const main = document.querySelector('main').getBoundingClientRect();
        const drawer = $('drawer').getBoundingClientRect();
        return !$('side').inert && side.right === main.left && main.right === drawer.left && drawer.right === innerWidth;
    })()""")

    click_control(page, "#hide-side")
    assert page.eval("""$('side').inert && document.querySelector('.workspace-rail').offsetWidth === 50 &&
        document.querySelectorAll('.workspace-rail button').length === 8""")
    click_control(page, ".workspace-rail button:nth-child(6)")
    assert page.eval("!$('side').inert && !document.querySelector('.workspace-rail').checkVisibility()")
    page.set_viewport(1100, 800)
    assert page.eval("$('side').inert && $('menu').checkVisibility() && !$('drawer').hidden")
    page.eval("$('menu').click()")
    assert page.eval("!$('side').inert && document.querySelector('main').inert")
    page.eval("$('scrim').click()")
    assert page.eval("$('side').inert && !$('drawer').hidden && !document.querySelector('main').inert")
    assert not page.exceptions


def test_desktop_sidebar_compact_width_and_task_menu(client, chrome_page):
    from test_no_project import record

    page = chrome_page
    page.set_viewport(1280, 800)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": """
        window.freehandDesktop = {platform: 'darwin'};
        localStorage.setItem('freehand.appearance', JSON.stringify({
            language: 'zh', font: 'system', size: 14, density: 'comfortable'
        }));
    """})
    sid = wb.create(client, True)
    record(client.hub.controller(sid).dir, "Loose conversation")
    start(page, client, sid)
    page.wait_for("$('conversations-heading').innerText.includes('最近会话')")
    assert page.eval("!$('project-list').childElementCount && $('add-project').checkVisibility()")
    for key, width in [("End", 400), ("Home", 220)]:
        page.eval("document.querySelector('.resize-side').dispatchEvent("
                  f"new KeyboardEvent('keydown', {{key:'{key}'}}))")
        assert page.eval(f"$('side').offsetWidth === {width} && recall('freehand.sideWidth') === {width}")
    assert page.eval("""[...document.querySelectorAll('#side .primary-nav, #sessions, #side .brand')]
        .every(el => el.scrollWidth <= el.clientWidth)""")
    click_control(page, "#new-conversation")
    page.wait_for("document.querySelector('.pop')?.innerText.includes('新建任务')")
    menu_item(page, "新建任务")
    page.wait_for("dialog.open && Boolean(document.querySelector('.workflow-form textarea'))")
    assert not page.exceptions


def test_desktop_task_from_conversation_can_be_reopened_from_its_project(client, chrome_page):
    from test_no_project import record

    page = chrome_page
    page.set_viewport(1280, 800)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    sid = wb.create(client)
    record(client.hub.controller(sid).dir, "Review")
    start(page, client, sid)
    page.eval("freehandLanguage('en')")
    page.wait_for("document.querySelector('.workflow-from-chat')?.checkVisibility()")
    assert page.eval("""document.querySelector('.workflow-from-chat svg') &&
        document.querySelector('.chat-location .branch') &&
        document.querySelector('.chat-location').innerText.includes('Mac') &&
        !$('hint').checkVisibility() && getComputedStyle($('send')).borderRadius === '50%'""")
    page.eval("document.querySelector('.workflow-from-chat').click()")
    page.wait_for("Boolean(document.querySelector('.workflow-form textarea'))")
    page.eval("""const form = document.querySelector('form.workflow-form');
        form.querySelector('select').value = 'demo';
        form.querySelector('select').dispatchEvent(new Event('change'));
        form.querySelector('textarea').value = 'Review the sample change';
        form.requestSubmit();""")
    page.wait_for("document.querySelector('.workflow-output')?.textContent.includes('No files were read')")
    page.wait_for("document.querySelector('.workflow-panel [role=status]')?.textContent.includes('Completed')")
    page.wait_for("Boolean(document.querySelector('#project-list .workflow-row'))")
    assert page.eval("""document.querySelector('#project-list .task-group > .row') &&
        !document.querySelector('#project-list .workflow-row').checkVisibility()""")
    click_control(page, "#project-list .task-toggle")
    page.eval("document.querySelector('.task-toggle').focus(); drawSessions()")
    assert page.eval("""document.activeElement.matches('.task-toggle[aria-expanded=true]') &&
        document.querySelector('#project-list .workflow-row').checkVisibility()""")
    page.eval("""[...document.querySelectorAll('.workflow-actions button')]
        .find(button => button.textContent === 'Back to conversation').click();
        document.querySelector('#project-list .workflow-row').click();""")
    page.wait_for("document.querySelector('.workflow-output')?.textContent.includes('This example verifies')")
    page.eval("document.querySelector('.workflow-source').click()")
    page.wait_for(f"view.session === {json.dumps(sid)} && document.querySelector('.workflow-view').hidden")
    project_add = '#project-list [aria-label="New conversation or task"]'
    page.eval(f"document.querySelector({json.dumps(project_add)}).click()")
    menu_item(page, "New task")
    page.wait_for("dialog.open && Boolean(document.querySelector('.workflow-form textarea'))")
    page.eval("""const draftGoal = document.querySelector('.workflow-form textarea');
        draftGoal.value = 'Keep this draft';
        draftGoal.dispatchEvent(new Event('input', { bubbles: true }));
        dialog.close();""")
    page.wait_for("!dialog.open")
    assert page.eval("document.querySelectorAll('#project-list .workflow-row').length") == 1
    page.eval(f"document.querySelector({json.dumps(project_add)}).click()")
    menu_item(page, "New task")
    page.wait_for("dialog.open && document.querySelector('.workflow-form textarea')?.value === 'Keep this draft'")
    assert not page.exceptions


@pytest.mark.parametrize(("language", "model_placeholder", "tool_label"), [
    ("en", "Use the CLI default", "Tool read"),
    ("zh", "使用 CLI 默认模型", "工具 read"),
])
def test_desktop_task_selects_external_executor_and_shows_its_tools(
    client, chrome_page, monkeypatch, tmp_path, language, model_placeholder, tool_label
):
    from freehand import workflows
    from test_workflows import fake_cli

    fake_cli(monkeypatch, tmp_path, """
import json, sys
assert sys.argv[1:] == ['pi', 'fixture/model']
assert sys.stdin.read() == 'Review the project'
print(json.dumps({'type': 'tool_execution_start', 'toolName': 'read'}))
print(json.dumps({'type': 'agent_end', 'messages': [
    {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Reviewed by Pi'}],
     'model': 'actual-fixture', 'stopReason': 'stop', 'usage': {'input': 5, 'output': 2}}
]}))
""")
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "pi" if name == "pi" else None)
    run = workflows.subprocess.run

    def cli_probe(args, **kwargs):
        if args[0] != "pi":
            return run(args, **kwargs)
        if args[-1] == "--version":
            output = b"1.2.3"
        elif args[-1] == "--help":
            output = b"pi auth <command> --mode --print"
        else:
            assert args[1:] == ["auth", "check", "--model", "fixture/model", "--json", "--no-refresh"]
            output = b'{"status": "ready"}'
        return workflows.subprocess.CompletedProcess(args, 0, output)

    monkeypatch.setattr(workflows.subprocess, "run", cli_probe)
    page = chrome_page
    page.set_viewport(1280, 800)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval(f"freehandLanguage({json.dumps(language)}); document.querySelector('.workflow-from-chat').click()")
    page.wait_for("dialog.open && Boolean(dialog.querySelector('select option[value=pi]:not(:disabled)'))")
    assert page.eval("dialog.querySelector('input[placeholder]').placeholder") == model_placeholder
    page.eval("""const form = dialog.querySelector('form.workflow-form');
        const mode = form.querySelector('select');
        mode.value = 'pi';
        mode.dispatchEvent(new Event('change'));
        form.querySelector('input[placeholder]').value = 'fixture/model';
        form.querySelector('textarea').value = 'Review the project';
        const probes = form.querySelector('details');
        probes.open = true;
        probes.querySelector('button').click();""")
    credentials = "已检测到本机凭据" if language == "zh" else "Local credentials detected"
    page.wait_for("document.querySelector('.workflow-probes').textContent.includes("
                  + json.dumps(credentials + " · fixture/model") + ")")
    page.eval("dialog.querySelector('form').requestSubmit()")
    page.wait_for("document.querySelector('.workflow-output')?.textContent === 'Reviewed by Pi'")
    assert page.eval("document.querySelector('.workflow-tool').textContent") == tool_label
    assert page.eval("document.querySelector('.workflow-panel [role=status]').textContent.includes('Pi · actual-fixture')")
    assert not page.exceptions


def test_desktop_task_keeps_unavailable_executor_in_draft(client, chrome_page, monkeypatch):
    from freehand import workflows

    monkeypatch.setattr(workflows, "agent_binary", lambda name: "/installed/opencode" if name == "opencode" else None)
    run = workflows.subprocess.run

    def version(args, **kwargs):
        if args == ["/installed/opencode", "--version"]:
            return workflows.subprocess.CompletedProcess(args, 0, stdout=b"2.7.0\n")
        return run(args, **kwargs)

    monkeypatch.setattr(workflows.subprocess, "run", version)
    page = chrome_page
    page.set_viewport(1280, 800)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en'); document.querySelector('.workflow-from-chat').click()")
    page.wait_for("dialog.open && Boolean(dialog.querySelector('select option[value=opencode]:not(:disabled)'))")
    page.eval("""const form = dialog.querySelector('form.workflow-form');
        const mode = form.querySelector('select');
        mode.value = 'opencode';
        mode.dispatchEvent(new Event('change'));
        const model = form.querySelector('input[placeholder="Use the CLI default"]');
        model.value = 'fixture/model';
        model.dispatchEvent(new Event('input', {bubbles: true}));
        dialog.close();""")
    monkeypatch.setattr(workflows, "agent_binary", lambda _: None)
    page.eval("document.querySelector('.workflow-from-chat').click()")
    page.wait_for("dialog.open && dialog.querySelector('select')?.value === 'opencode'")
    assert page.eval("dialog.querySelector('.workflow-form button[type=submit]').disabled")
    assert page.eval("dialog.querySelector('input[placeholder=\"Use the CLI default\"]').value") == "fixture/model"
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "/installed/opencode" if name == "opencode" else None)
    page.eval("dialog.querySelector('details').open = true; dialog.querySelector('details button').click()")
    page.wait_for("dialog.querySelector('.workflow-probes').textContent.includes('Unsupported version')")
    assert page.eval("dialog.querySelector('select').value") == "opencode"
    assert page.eval("dialog.querySelector('.workflow-form button[type=submit]').disabled")
    assert not page.exceptions


def test_desktop_task_history_loads_older_project_tasks(client, chrome_page):
    tasks = client.hub.tasks
    project = str(client.hub.cwd)
    with tasks.connect() as db:
        db.executemany("""INSERT INTO tasks VALUES (?, ?, ?, 'completed', ?, ?, NULL, '{}', '{}')""", [
            (f"00000000-0000-0000-0000-{i:012d}", project, i, tasks.owner, f"Review {i}") for i in range(61)
        ])
    page = chrome_page
    page.set_viewport(1280, 800)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en')")
    page.wait_for("[...document.querySelectorAll('#project-list button')].some(b => b.textContent === 'View tasks')")
    assert page.eval("""!document.querySelector('#project-list .task-group > .row') &&
        !document.querySelector('#project-list .workflow-row').checkVisibility()""")
    page.eval("[...document.querySelectorAll('#project-list button')].find(b => b.textContent === 'View tasks').click()")
    page.wait_for("document.querySelectorAll('.workflow-panel .workflow-row').length === 60")
    page.eval("document.querySelector('.workflow-panel button.all').click()")
    page.wait_for("document.querySelectorAll('.workflow-panel .workflow-row').length === 61")
    assert page.eval("document.querySelector('.workflow-panel .workflow-row:last-child .name').textContent") == "Review 0"
    assert not page.eval("Boolean(document.querySelector('.workflow-panel button.all'))")
    assert not page.exceptions


def test_desktop_task_two_project_review_materials_and_stop(client, chrome_page, monkeypatch, tmp_path):
    from freehand import workflows
    from test_workflows import fake_cli

    project_a = str(client.hub.cwd)
    folder_b = tmp_path / "second-project"
    folder_b.mkdir()
    project_b = str(folder_b.resolve())
    session.set_trust(folder_b, False)
    sid_a = wb.create(client)
    sid_b = client.request("/api/sessions", {"cwd": project_b})[1]["id"]
    release = tmp_path / "finish-second-task"
    expected = "Review B\n\nMaterials:\nSelected B evidence"
    fake_cli(monkeypatch, tmp_path, f"""
import json, sys, time
from pathlib import Path
prompt = sys.stdin.read()
if prompt == {expected!r}:
    while not Path({str(release)!r}).exists():
        time.sleep(0.02)
    print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": "B finished"}}}}))
    print(json.dumps({{"type": "turn.completed"}}))
else:
    assert prompt == "Review A"
    time.sleep(45)
""")
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "codex" if name == "codex" else None)
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, sid_a)
    page.eval("freehandLanguage('en')")

    def open_task_form():
        page.eval("document.querySelector('.workflow-from-chat').click()")
        page.wait_for("dialog.open && Boolean(dialog.querySelector('.workflow-form'))")

    def set_goal(goal):
        page.eval(f"""(() => {{const form = dialog.querySelector('form');
            form.querySelector('select').value = 'codex';
            form.querySelector('select').dispatchEvent(new Event('change'));
            const goal = form.querySelector('textarea');
            goal.value = {json.dumps(goal)};
            goal.dispatchEvent(new Event('input', {{bubbles: true}}));}})()""")

    def open_chat(sid):
        page.eval(f"openSession({json.dumps(sid)})")
        page.wait_for(f"view.session === {json.dumps(sid)} && document.querySelector('.workflow-view').hidden")

    open_task_form()
    set_goal("Review A")
    page.eval("dialog.querySelector('form').requestSubmit()")
    page.wait_for("!document.querySelector('.workflow-view').hidden")
    open_chat(sid_a)
    open_task_form()
    set_goal("Keep A's next draft")
    page.eval("dialog.close()")

    open_chat(sid_b)
    page.eval("""const line = el('p', 'say', 'Selected B evidence');
        log.append(line);
        const range = document.createRange();
        range.selectNodeContents(line);
        window.getSelection().removeAllRanges();
        window.getSelection().addRange(range);
        document.querySelector('.workflow-from-chat').dispatchEvent(new PointerEvent('pointerdown'));""")
    open_task_form()
    set_goal("Review B")
    assert page.eval("dialog.querySelector('.workflow-materials').value") == "Selected B evidence"
    page.eval("dialog.querySelector('.workflow-preview').open = true")
    assert page.eval("dialog.querySelector('.workflow-preview .muted').textContent") == "Codex"
    assert page.eval("dialog.querySelector('.workflow-preview pre').textContent") == expected
    page.eval("dialog.querySelector('form').requestSubmit()")
    page.wait_for("!document.querySelector('.workflow-view').hidden")
    groups = client.request("/api/state")[1]["task_groups"]
    assert groups[project_a]["active"] == groups[project_b]["active"] == 1
    task_a, task_b = (groups[project]["items"][0]["id"] for project in (project_a, project_b))

    open_chat(sid_a)
    page.eval(f"view.folded.add({json.dumps(project_b)}); drawSessions()")
    release.touch()
    page.wait_for("document.querySelector('.proj:not(.open) .workflow-review')?.textContent.includes('1')")
    page.wait_for("document.querySelector('#inbox .badge.unread')?.textContent === '1'")
    page.eval("document.querySelector('#inbox').click()")
    page.wait_for("Boolean(document.querySelector('.workflow-inbox-review [data-task]'))")
    assert page.eval("document.querySelector('.workflow-inbox-review [data-task]').dataset.task") == task_b
    page.eval("document.querySelector('.workflow-inbox-review [data-task]').click()")
    page.wait_for("document.querySelector('.workflow-output')?.textContent === 'B finished'")
    page.wait_for("document.querySelector('#inbox .badge.unread').hidden")
    assert client.request(f"/api/tasks/{task_b}")[1]["materials"] == "Selected B evidence"
    assert client.request(f"/api/tasks/{task_b}")[1]["review_since"] is None

    open_chat(sid_a)
    open_task_form()
    assert page.eval("dialog.querySelector('textarea').value") == "Keep A's next draft"
    page.eval("dialog.close()")
    page.eval(f"document.querySelector('[data-task={json.dumps(task_a)}]').click()")
    page.wait_for("document.querySelector('.workflow-actions button:first-child')?.checkVisibility()")
    page.eval("document.querySelector('.workflow-actions button:first-child').click()")
    page.wait_for("document.querySelector('.workflow-panel [role=status]')?.textContent.includes('Stopped')")
    result = client.request(f"/api/tasks/{task_a}")[1]
    assert [e["status"] for e in result["events"] if e["kind"] == "status"] == ["running", "stopping", "stopped"]
    assert result["review_since"] is None
    assert not page.exceptions


@pytest.mark.parametrize("language", ["en", "zh"])
def test_workflow_cards_fit_all_templates(client, chrome_page, language):
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval(f"freehandLanguage('{language}'); void openSettings('workflows')")
    page.wait_for(f"document.querySelectorAll('.flow-card').length === {TEMPLATE_COUNT}")
    title = "通用任务分工" if language == "zh" else "General task division"
    assert page.eval("document.querySelector('[data-template=task-division] .flow-card strong').textContent") == title
    for width in (390, 1280):
        for expanded in (False, True):
            page.eval(f"document.querySelectorAll('.workflow-template').forEach(c => c.open = {json.dumps(expanded)})")
            page.set_viewport(width, 850)
            assert page.eval("""[...document.querySelectorAll('.flow-card')].filter(card => {
                const graph = card.querySelector('.flow-preview');
                const nodes = [...graph.querySelectorAll('.flow-node')];
                const paths = [...graph.querySelectorAll('path')];
                const lines = card.parentNode.querySelectorAll('.workflow-template-nodes li');
                const tips = paths.filter(p => p.getAttribute('d')).map(path => {
                    const p = path.getPointAtLength(path.getTotalLength());
                    return [p.x, p.y].join();
                });
                return new Set(tips).size !== paths.length || !nodes.at(-1).classList.contains('flow-lead') ||
                    nodes.some((n, i) => !lines[i].textContent.startsWith(n.textContent)) ||
                    card.scrollWidth > card.clientWidth || graph.scrollWidth > graph.clientWidth ||
                    nodes.some(n => !n.clientWidth || n.scrollWidth > n.clientWidth ||
                        n.scrollHeight > n.clientHeight) ||
                    paths.length < nodes.length - 1 || paths.some(p => !p.getAttribute('d') || p.getTotalLength() < 15);
            }).map(card => card.parentNode.dataset.template)""") == []


def test_desktop_task_template_favorites_and_apply_preserve_draft(client, chrome_page):
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en'); document.querySelector('.workflow-from-chat').click()")
    page.wait_for("dialog.open && Boolean(dialog.querySelector('.workflow-form'))")
    page.eval("""(() => {
        const goal = dialog.querySelector('textarea');
        const materials = dialog.querySelector('.workflow-materials');
        goal.value = 'Keep the current goal';
        materials.value = 'Keep the selected source';
        materials.dispatchEvent(new Event('input', {bubbles: true}));
        dialog.close();
        void openSettings('workflows');
    })()""")
    page.wait_for(f"document.querySelectorAll('.workflow-template').length === {TEMPLATE_COUNT}")
    page.eval("""(() => {
        const select = (id) => document.querySelector('.workflow-template[data-template="' + id + '"]');
        for (const id of ['code-review', 'feature-delivery']) select(id).querySelector('button:nth-child(2)').click();
        document.querySelector('.workflow-template-library .wb-tabs button:nth-child(2)').click();
        select('feature-delivery').querySelector('button:nth-child(3)').click();
    })()""")
    assert page.eval("Array.from(document.querySelectorAll('.workflow-template'), n => n.dataset.template)") == [
        "feature-delivery", "code-review"]
    page.eval("document.querySelector('.workflow-template[data-template=code-review] button').click()")
    page.wait_for("dialog.open && Boolean(dialog.querySelector('.workflow-plan-draft'))")
    assert page.eval("Array.from(dialog.querySelectorAll('textarea'), n => n.value)") == [
        "Keep the current goal", "Keep the selected source"]
    assert page.eval("dialog.querySelectorAll('.workflow-template-nodes li').length") == 3
    page.eval("dialog.querySelector('form').requestSubmit()")
    page.wait_for("!dialog.open")
    assert client.request("/api/tasks?all=1")[1]["items"] == []
    page.eval("document.querySelector('.workflow-from-chat').click()")
    page.wait_for("dialog.open && Boolean(dialog.querySelector('.workflow-plan-draft'))")
    assert page.eval("dialog.getAttribute('aria-label')") == "Multi-angle code review"
    assert not page.exceptions


def test_desktop_task_cross_project_approval_revision(client, chrome_page, tmp_path):
    from fakes import FakeResponses
    from test_workflows import goal

    other = tmp_path / "approval-project"
    other.mkdir()
    fake = FakeResponses([])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none",
                                "model": "gpt-test"})
        session.set_trust(other, False)
        session.set_trust(client.hub.cwd, False)
        body = goal(cwd=str(other.resolve()), executor="model", template="code-review", version=1,
                    approval="auto", model="gpt-test", connection="current", materials="manual excerpt")
        old = client.request("/api/tasks", body)[1]
        assert old["status"] == "pending"
        page = chrome_page
        page.call("Page.addScriptToEvaluateOnNewDocument", {
            "source": "window.freehandDesktop = {platform: 'darwin'};",
        })
        start(page, client, wb.create(client))
        page.eval("freehandLanguage('en')")
        page.wait_for("document.querySelector('#inbox .badge.unread')?.textContent === '1'")
        page.eval("document.querySelector('#inbox').click()")
        page.wait_for("Boolean(document.querySelector('.workflow-inbox-review [data-task]'))")
        page.eval("document.querySelector('.workflow-inbox-review [data-task]').click()")
        page.wait_for("document.querySelector('.workflow-approval')?.textContent.includes('Manual review required')")
        page.eval("document.querySelectorAll('.workflow-approval button')[1].click()")
        page.wait_for("dialog.open && Boolean(dialog.querySelector('.workflow-plan-draft'))")
        assert page.eval("dialog.querySelector('[name=approval]').value") == "ask"
        assert page.eval("dialog.querySelectorAll('textarea')[1].value") == body["materials"]
        page.eval("dialog.querySelector('textarea').value = 'Revised review'")
        page.eval("[...dialog.querySelectorAll('button')].find(b => b.textContent === 'Run review').click()")
        page.wait_for("document.querySelector('.workflow-goal')?.textContent === 'Revised review'"
                      " && Boolean(document.querySelector('.workflow-approval button'))")
        page.eval("document.querySelectorAll('.workflow-approval button')[2].click()")
        page.wait_for("document.querySelector('.workflow-approval')?.textContent.includes('Rejected')")
        tasks = client.request("/api/tasks?all=1")[1]["items"]
        assert len(tasks) == 2
        assert all(t["status"] == "rejected" and t["project"] == body["cwd"] for t in tasks)
        assert not fake.requests and not page.exceptions
    finally:
        fake.close()


def test_desktop_task_code_review_uses_previewed_patch_and_displays_nodes(client, chrome_page):
    from fakes import FakeResponses, say

    cwd = client.hub.cwd
    wb.git(cwd, "init")
    sample = cwd / "code.txt"
    sample.write_text("old\n")
    wb.git(cwd, "add", "code.txt")
    wb.git(cwd, "commit", "-m", "Start code review sample")
    sample.write_text("new\n")
    fake = FakeResponses([[say("First finding")], [say("Second finding")], [say("Review with both findings")]])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none",
                                "model": "gpt-test"})
        session.set_trust(cwd, False)
        page = chrome_page
        page.call("Page.addScriptToEvaluateOnNewDocument", {
            "source": "window.freehandDesktop = {platform: 'darwin'};",
        })
        start(page, client, wb.create(client))
        page.eval("freehandLanguage('en'); void openSettings('workflows')")
        page.wait_for("Boolean(document.querySelector('[data-template=code-review]'))")
        page.eval("document.querySelector('[data-template=code-review] button').click()")
        page.wait_for("dialog.open && Boolean(dialog.querySelector('.workflow-plan-draft'))")
        page.eval("""(() => {
            const form = dialog.querySelector('form');
            form.querySelector('textarea').value = 'Review the sample change';
            [...form.querySelectorAll('button')].find(b => b.textContent === 'Load current diff').click();
        })()""")
        page.wait_for("dialog.querySelectorAll('textarea')[1].value.includes('+new')")
        assert client.request("/api/tasks?all=1")[1]["items"] == []
        page.eval("[...dialog.querySelectorAll('button')].find(b => b.textContent === 'Run review').click()")
        page.wait_for("Boolean(document.querySelector('.workflow-approval button'))")
        assert not fake.requests
        page.wait_for("freehandTasks.pendingTasks()[0]?.status === 'pending'")
        page.eval("document.querySelector('.workflow-approval button').click()")
        page.wait_for("document.querySelector('.workflow-view .workflow-output')?.textContent"
                      " === 'Review with both findings'")
        assert page.eval("document.querySelectorAll('.workflow-review-nodes details').length") == 3
        assert page.eval("[...document.querySelectorAll('.workflow-review-nodes summary')]"
                         ".every(n => n.textContent.includes('Completed'))")
        assert len(client.request("/api/tasks?all=1")[1]["items"]) == 1
        assert len(fake.requests) == 3
        assert all("+new" in str(request["input"]) and request["tools"] == [] for request in fake.requests)
        assert sample.read_text() == "new\n"
        assert not page.exceptions
    finally:
        fake.close()


def test_mark_unread_survives_sidebar_refresh_until_reviewed_or_opened(client, chrome_page):
    from test_no_project import record

    page = chrome_page
    sid, other = wb.create(client, True), wb.create(client, True)
    record(client.hub.controller(sid).dir, "Review notes", 1)
    record(client.hub.controller(other).dir, "Prepare slides", 2)
    start(page, client, sid)
    row = f"document.querySelector('[data-menu=\"session:{sid}\"]').closest('.row')"
    page.eval("$('more').click()")
    menu_item(page, "Mark as unread")
    page.eval("loadOverview()")
    assert page.eval(f"{row}.matches('.current.unread') && Boolean({row}.querySelector('.dot.unread'))")
    assert page.eval("document.querySelector('#inbox .badge.unread').textContent") == "1"
    page.eval("$('inbox').click()")
    page.wait_for("document.querySelector('.act-tabs .on')?.dataset.filter === 'unread' && "
                  f"document.querySelector('.act-card')?.dataset.id === {sid!r}")
    page.eval(f"{row}.querySelector('button').click(); freehandLanguage('zh')")
    assert page.eval("document.querySelector('#inbox .badge.unread').title") == "待查看：1"
    assert page.eval("[...document.querySelectorAll('.pop button')].map(b => b.textContent)") == [
        "重命名", "置顶", "归档", "导出…", "删除"]
    page.eval("closeMenus(); document.querySelector('.act-review').click()")
    assert page.eval("document.querySelector('.act-tabs .on .count').textContent") == ""
    assert page.eval("!document.querySelector('.act-card:not(.leaving)')")
    page.eval("freehandLanguage('en')")
    assert page.eval(f"!{row}.classList.contains('unread') && $('inbox').classList.contains('quiet-nav')")
    page.eval(f"document.querySelector('[data-menu=\"session:{other}\"]').closest('.row').click()")
    page.wait_for(f"view.session === {other!r}")
    order = "[...document.querySelectorAll('#conversation-list .row .name')].map(n => n.textContent)"
    assert page.eval(order) == ["Prepare slides", "Review notes"]
    page.eval(f"{row}.querySelector('button').click()")
    menu_item(page, "Mark as unread")
    assert page.eval(f"{row}.matches('.unread')")
    assert page.eval(order) == ["Prepare slides", "Review notes"]
    page.eval(f"{row}.click()")
    page.wait_for(f"view.session === {sid!r} && !{row}.matches('.unread')")
    assert page.eval("$('inbox').classList.contains('quiet-nav')")
    assert not page.exceptions


def test_menu_triggers_toggle_with_real_pointer_and_keyboard_events(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    for selector in ["#more", ".workspace-menu", "#model"]:
        for _ in range(2):
            click_control(chrome_page, selector)
            chrome_page.wait_for("Boolean(document.querySelector('.pop'))")
            click_control(chrome_page, selector)
            assert chrome_page.eval("!document.querySelector('.pop')")
            assert chrome_page.eval(f"document.querySelector({json.dumps(selector)}).getAttribute('aria-expanded')") \
                == "false"
        press_enter(chrome_page)
        chrome_page.wait_for("Boolean(document.querySelector('.pop'))")
        chrome_page.eval(f"document.querySelector({json.dumps(selector)}).focus()")
        press_enter(chrome_page)
        assert chrome_page.eval("!document.querySelector('.pop')")
    click_control(chrome_page, "#more")
    assert chrome_page.eval("[...document.querySelectorAll('.pop button')].map(b => b.textContent)") == [
        "Rename", "Pin to the top", "Mark as unread", "Archive", "More actions…", "Delete"]
    menu_item(chrome_page, "More actions…")
    assert {"Undo those changes", "Go back to an earlier message", "Look inside the model's context",
            "Copy the last reply", "Copy working directory", "Export as Markdown", "Export as a web page"} <= set(
        chrome_page.eval("[...document.querySelectorAll('.pop button')].map(b => b.textContent)"))
    click_control(chrome_page, "#more")
    assert chrome_page.eval("!document.querySelector('.pop')")
    workspace_menu(chrome_page)
    click_control(chrome_page, "#input")
    assert chrome_page.eval("!document.querySelector('.pop')")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_menu_focus_is_quiet_for_pointer_and_visible_for_keyboard(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)

    def focus_style():
        return chrome_page.eval("(() => { const s = getComputedStyle(document.activeElement); "
                                "return {outline: s.outlineStyle, color: s.outlineColor, "
                                "background: s.backgroundColor, border: s.borderTopColor} })()")

    for theme, neutral in [("light", "rgb(92, 92, 101)"), ("dark", "rgb(164, 164, 173)")]:
        chrome_page.eval(f"applyTheme({json.dumps(theme)})")
        click_control(chrome_page, "#input")
        chrome_page.call("Input.insertText", {"text": "draft"})
        for selector in ["#more", ".workspace-menu"]:
            click_control(chrome_page, selector)
            chrome_page.wait_for("document.activeElement.matches('.pop')")
            assert focus_style()["outline"] == "none"
            e2e._press(chrome_page, "ArrowDown", 40)
            assert chrome_page.eval("document.activeElement.matches('.pop [role=menuitem]:focus-visible')")
            assert focus_style()["outline"] == "none"
            assert focus_style()["background"] != "rgba(0, 0, 0, 0)"
            e2e._press(chrome_page, "Escape", 27)
            assert chrome_page.eval(f"document.activeElement === document.querySelector({json.dumps(selector)})")
            assert focus_style()["outline"] == "solid"
            assert focus_style()["color"] == neutral
            press_enter(chrome_page)
            chrome_page.wait_for("document.activeElement.matches('.pop')")
            assert focus_style()["outline"] == "none"
            click_control(chrome_page, selector)
            assert chrome_page.eval("!document.querySelector('.pop')")
            assert focus_style()["outline"] == "none"
        click_control(chrome_page, "#model")
        chrome_page.wait_for("document.activeElement.matches('.pop.models input')")
        assert focus_style()["outline"] == "none"
        assert focus_style()["border"] == neutral
        click_control(chrome_page, "#model")
        assert chrome_page.eval("!document.querySelector('.pop')")
        assert focus_style()["outline"] == "none"
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_panel_opens_immediately_and_ignores_closed_or_outdated_requests(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.eval("window.changesFetch = fetch; window.changesReplies = []; "
                     "window.fetch = (url, opts) => String(url).includes('/changes') "
                     "? new Promise(resolve => changesReplies.push(resolve)) : changesFetch(url, opts); "
                     "keep('freehand.panelTab', 'changes')")
    click_control(chrome_page, ".panel-toggle")
    assert chrome_page.eval("!$('drawer').hidden && $('drawer-body').textContent === 'Loading changes…'")
    assert chrome_page.eval("document.querySelector('.panel-toggle').getAttribute('aria-pressed')") == "true"
    click_control(chrome_page, ".panel-toggle")
    chrome_page.eval("changesReplies.splice(0).forEach(done => done(new Response(JSON.stringify({files:[]}))))")
    assert chrome_page.eval("$('drawer').hidden")
    click_control(chrome_page, ".panel-toggle")
    chrome_page.eval("freehandPanels.openPanel('files')")
    chrome_page.eval("changesReplies.splice(0).forEach(done => done(new Response(JSON.stringify({files:[]}))))")
    assert chrome_page.eval("Boolean(document.querySelector('.workbench[data-section=files]'))")
    chrome_page.eval("closeDrawer(); keep('freehand.panelTab', 'changes')")
    click_control(chrome_page, ".panel-toggle")
    chrome_page.eval("changesReplies.splice(0).forEach(done => done(new Response("
                     "JSON.stringify({error:'Changes unavailable'}), {status:503})))")
    chrome_page.wait_for("$('drawer-body').textContent.includes('Changes unavailable')")
    click_control(chrome_page, "#drawer-body button")
    chrome_page.eval("changesReplies.splice(0).forEach(done => done(new Response(JSON.stringify({files:[]}))))")
    chrome_page.wait_for("$('drawer-body').textContent.includes('No file has changed')")
    chrome_page.eval("window.fetch = changesFetch; closeDrawer(); keep('freehand.panelTab', 'old-panel')")
    click_control(chrome_page, ".panel-toggle")
    assert chrome_page.eval("Boolean(document.querySelector('.workbench[data-section=files]'))")
    chrome_page.eval("clearSession(); view.cwd = null; keep('freehand.panelTab', 'changes'); "
                     "dispatchEvent(new Event('freehand-state'))")
    click_control(chrome_page, ".panel-toggle")
    assert chrome_page.eval("!$('drawer').hidden && Boolean(document.querySelector('.workbench[data-section=files]'))")
    assert chrome_page.eval("$('drawer-body').textContent.includes('Start a conversation')")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_settings_dismisses_only_a_complete_backdrop_click(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1440, 900)
    chrome_page.eval("window.settingsFinished = false; "
                     "void openSettings('appearance').then(() => { settingsFinished = true })")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.settings .card select'))")
    x, y = chrome_page.eval("(() => {const r = dialog.getBoundingClientRect(); return [r.left + 5, r.top + 5]})()")
    click_at(chrome_page, x, y)
    assert chrome_page.eval("dialog.open")
    pointer(chrome_page, x, y, "mousePressed")
    chrome_page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 4, "y": 4, "buttons": 1})
    pointer(chrome_page, 4, 4, "mouseReleased")
    assert chrome_page.eval("dialog.open")
    chrome_page.eval("void confirmDialog('Test confirmation', 'Keep settings open underneath', 'Continue')")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.stacked[open]'))")
    click_at(chrome_page, 4, 4)
    assert chrome_page.eval("dialog.open && !document.querySelector('dialog.stacked')")
    click_at(chrome_page, 4, 4)
    chrome_page.wait_for("!dialog.open && settingsFinished")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_header_has_three_aligned_icons_with_and_without_a_project(client, chrome_page):
    project = wb.create(client)
    conversation = wb.create(client, True)
    start(chrome_page, client, project)
    for sid in [project, conversation]:
        chrome_page.eval(f"openSession({json.dumps(sid)})")
        chrome_page.eval("setChanges({files:[{path:'example.txt'}], label:'Current turn'})")
        for width, height in [(1440, 900), (800, 700), (390, 700), (320, 620)]:
            chrome_page.set_viewport(width, height)
            assert_three_header_icons(chrome_page)
        workspace_menu(chrome_page)
        assert chrome_page.eval("document.querySelector('.overview-changes .overview-hint').textContent") == "1 file"
        menu_item(chrome_page, "Terminal")
        chrome_page.wait_for("!document.querySelector('.termdock').hidden")
        workspace_menu(chrome_page)
        menu_item(chrome_page, "Hide terminal")
        assert chrome_page.eval("document.querySelector('.termdock').hidden")
        chrome_page.set_viewport(1440, 900)
        chrome_page.eval("document.querySelector('.panel-toggle').click()")
        chrome_page.wait_for("!$('drawer').hidden")
        assert_three_header_icons(chrome_page)
        assert chrome_page.eval("document.querySelector('.panel-toggle').getAttribute('aria-pressed')") == "true"
        chrome_page.eval("document.querySelector('.panel-toggle').click(); clearSession()")
        assert_three_header_icons(chrome_page)
        assert chrome_page.eval("$('more').disabled && view.changes === null")
        if sid == project:
            chrome_page.eval("keep('freehand.panelTab', 'changes'); document.querySelector('.panel-toggle').click()")
            chrome_page.wait_for("Boolean(document.querySelector('.workbench[data-section=files]'))")
            chrome_page.eval("closeDrawer()")
    assert not chrome_page.exceptions


def test_projects_toggle_and_add_button_are_separate_keyboard_controls(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    page.set_viewport(1440, 900)
    assert page.eval("!$('add-project').parentElement.closest('button, [role=button]')")
    page.eval("document.querySelector('#projects .side-head [aria-expanded]').focus()")
    press_enter(page)
    assert page.eval("$('projects').classList.contains('folded') && document.activeElement.ariaExpanded === 'false'")
    e2e._press(page, " ", 32)
    assert page.eval("!$('projects').classList.contains('folded') && document.activeElement.ariaExpanded === 'true'")
    e2e._press(page, "Tab", 9)
    assert page.eval("document.activeElement === $('add-project')")


def test_sidebar_section_titles_and_add_buttons_share_alignment(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1440, 900)
    chrome_page.eval("$('input').focus()")
    assert chrome_page.eval("$('conversations').hidden")              # no heading over an empty list
    chrome_page.eval("const now = Date.now() / 1000; view.overview.no_project = {...view.overview.no_project, "
                     "sessions: [{id: 'loose', title: 'A loose one', updated: now, asked: now}], count: 1}; "
                     "drawSessions()")
    assert not chrome_page.eval("$('conversations').hidden")
    for language in ["en", "zh"]:
        chrome_page.eval(f"freehandLanguage({json.dumps(language)})")
        assert chrome_page.eval("(() => {const titles = [...document.querySelectorAll("
                                "'section:not([hidden]) > .side-head h2')]"
                                ".map(e => e.getBoundingClientRect()); "
                                "const add = [$('new-conversation'), $('add-project')]; "
                                "const boxes = add.map(e => e.getBoundingClientRect()); "
                                "return titles[0].left === titles[1].left && boxes[0].right === boxes[1].right "
                                "&& boxes.every((b,i) => Math.abs(b.top + b.height/2 "
                                "- titles[i].top - titles[i].height/2) < 1) "
                                "&& add.every(e => e.checkVisibility({checkOpacity:true}))})()")
    x, y = chrome_page.eval("(() => {const r = $('conversations-heading').getBoundingClientRect(); "
                            "return [r.x + r.width / 2, r.y + r.height / 2]})()")
    chrome_page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    assert chrome_page.eval("document.querySelectorAll('#conversations .side-tools button').length") == 1
    assert chrome_page.eval("!$('search') && !$('conversations-menu')")
    chrome_page.eval("$('new-conversation').click()")
    chrome_page.wait_for("view.session === null && view.cwd === null")
    assert not chrome_page.exceptions


def test_sidebar_search_accessible_name_includes_its_visible_label(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    root = page.call("DOM.getDocument")["root"]["nodeId"]
    button = page.call("DOM.querySelector", {"nodeId": root, "selector": "#quick"})["nodeId"]
    for language in ("ru", "en", "zh"):
        page.eval(f"freehandLanguage('{language}')")
        label = page.eval("$('quick').innerText")
        tree = page.call("Accessibility.getPartialAXTree", {"nodeId": button, "fetchRelatives": False})
        name = tree["nodes"][0]["name"]["value"]
        assert label and "".join(label.split()) in "".join(name.split())


def test_sidebar_search_and_inbox_are_reachable_without_project_tabs(client, chrome_page):
    sid = wb.create(client, True)
    start(chrome_page, client, sid)
    chrome_page.eval("$('quick').click()")
    chrome_page.wait_for("Boolean(document.querySelector('.palette-search'))")
    e2e._press(chrome_page, "Escape", 27)
    chrome_page.eval("$('inbox').click()")
    chrome_page.wait_for("Boolean(document.querySelector('.workbench[data-section=tasks]'))")
    assert chrome_page.eval("$('inbox').getAttribute('aria-current')") == "page"
    assert chrome_page.eval("document.querySelector('.drawer-tabs').hidden")
    chrome_page.eval("closeDrawer(); $('quick').click()")
    chrome_page.eval("[...document.querySelectorAll('.palette-option')].find(b => "
                     "b.querySelector('.name').textContent === 'Filter sessions').click()")
    assert chrome_page.eval("document.activeElement.id") == "find"
    assert chrome_page.eval("$('inbox').hasAttribute('aria-current')") is False
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_workspace_menu_retains_git_editor_scripts_and_panels(client, chrome_page):
    sid = wb.create(client)
    cwd = client.hub.cwd
    wb.git(cwd, "init", "-b", "main")
    (cwd / "notes.md").write_text("First draft\n")
    wb.git(cwd, "add", ".")
    wb.git(cwd, "commit", "-m", "Initial")
    (cwd / "notes.md").write_text("Updated draft\n")
    start(chrome_page, client, sid)
    chrome_page.eval("freehandPanels.refresh({pr:false})")
    workspace_menu(chrome_page)
    labels = chrome_page.eval("[...document.querySelectorAll('.pop button')]"
                              ".map(b => (b.querySelector('.menu-label') || b).textContent)")
    # one flat list, no "More tools…"; the web preview is a tab of the side panel, not repeated here
    assert labels == ["Files", "Changes", "Terminal", "Open in VS Code", "Commit", "Git actions…", "Project scripts…"]
    mark = ".overview-editor svg.fi-vscode"
    assert chrome_page.eval(f"getComputedStyle(document.querySelector('{mark}')).color") in (
        "rgb(26, 133, 212)", "rgb(105, 177, 255)")                      # VS Code's blue, light or dark theme
    menu_item(chrome_page, "Git actions…")
    assert "Commit all changes…" in chrome_page.eval("document.querySelector('.pop').textContent")
    menu_item(chrome_page, "Open the Git panel")
    chrome_page.wait_for("Boolean(document.querySelector('.git-files'))")
    assert chrome_page.eval("document.querySelector('.git-selection').hidden")
    chrome_page.eval("document.querySelector('.git-options').click()")
    assert {"Fetch", "Pull", "Push", "Stash (including untracked)", "Pop stash"} <= set(chrome_page.eval(
        "[...document.querySelectorAll('.pop button')].map(b => b.textContent)"))
    e2e._press(chrome_page, "Escape", 27)
    chrome_page.eval("document.querySelector('.git-files input[type=checkbox]').click()")
    assert chrome_page.eval("document.querySelector('.git-selection').checkVisibility()")
    chrome_page.eval("document.querySelector('.git-selection button').click()")
    chrome_page.wait_for("[...document.querySelectorAll('.git-files button')].some(b => b.textContent === 'Staged')")
    assert wb.git(cwd, "diff", "--cached", "--name-only").strip() == "notes.md"
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Files")
    chrome_page.wait_for("Boolean(document.querySelector('.workbench[data-section=files]'))")
    chrome_page.eval("closeDrawer(); window.openedEditor = null; "
                     "freehandWorkbench.editor = async path => {openedEditor = path}")
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Open in VS Code")
    assert chrome_page.eval("openedEditor") == "."
    chrome_page.eval("localStorage.setItem('freehand.editor', JSON.stringify('cursor'))")
    workspace_menu(chrome_page)
    assert not chrome_page.eval("document.querySelector('.overview-editor svg.fi-vscode')")
    menu_item(chrome_page, "Open in Cursor")
    assert chrome_page.eval("openedEditor") == "."
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Project scripts…")
    menu_item(chrome_page, "Add script…")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.scripts .script-row'))")
    chrome_page.eval("(() => {const inputs = document.querySelectorAll('.script-row input'); "
                     "inputs[0].value='Quick check'; inputs[1].value='printf layout-script-ok'; "
                     "inputs[0].dispatchEvent(new Event('input')); inputs[1].dispatchEvent(new Event('input')); "
                     "document.querySelector('dialog.scripts .primary').click()})()")
    chrome_page.wait_for("!dialog.open && $('toasts').textContent.includes('Scripts saved')")
    chrome_page.eval("freehandPanels.refresh({pr:false})")
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Project scripts…")
    menu_item(chrome_page, "Quick check")
    chrome_page.wait_for("document.querySelector('.terminal-screen').textContent.includes('layout-script-ok')")
    chrome_page.eval("freehandPanels.terminal.hide()")
    # The same overview stays usable in narrow windows.
    chrome_page.set_viewport(390, 844)
    workspace_menu(chrome_page)
    assert "Git actions…" in chrome_page.eval("document.querySelector('.pop').textContent")
    assert "Commit" in chrome_page.eval("document.querySelector('.pop').textContent")
    e2e._press(chrome_page, "Escape", 27)
    assert chrome_page.eval("document.activeElement.matches('.workspace-menu')")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_start_page_keeps_project_and_composer_together_without_suggestions(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1440, 960)
    chrome_page.eval("clearSession(); view.overview.ready = true; log.replaceChildren(welcome())")
    assert chrome_page.eval("document.querySelector('.welcome .ideas')") is None
    assert chrome_page.eval("document.querySelector('.welcome .where').firstElementChild.outerHTML").count("<svg") == 1
    assert chrome_page.eval("input.value") == ""
    assert chrome_page.eval("view.session") is None
    assert chrome_page.eval("(() => {const w = document.querySelector('.welcome').getBoundingClientRect(); "
                            "const c = $('composer').getBoundingClientRect(); "
                            "return c.top >= w.bottom && c.top - w.bottom < 65 && c.bottom < innerHeight - 100})()")
    for width, height in [(1100, 800), (800, 700), (390, 700), (320, 620)]:
        chrome_page.set_viewport(width, height)
        assert chrome_page.eval("document.documentElement.scrollWidth <= innerWidth")
        assert chrome_page.eval("$('composer').getBoundingClientRect().bottom <= innerHeight")
        assert chrome_page.eval("$('title').getBoundingClientRect().right <= "
                                "document.querySelector('.head-tools').getBoundingClientRect().left")
        assert chrome_page.eval("$('send').getBoundingClientRect().right <= innerWidth")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_long_workspace_menu_and_script_editor_fit_small_windows(client, chrome_page):
    sid = wb.create(client)
    items = [{"name": f"Project check {i}", "command": "true", "setup": False} for i in range(30)]
    assert client.request("/api/workbench/scripts", {"session": sid, "items": items})[0] == 200
    start(chrome_page, client, sid)
    chrome_page.eval("freehandPanels.refresh({pr:false})")
    chrome_page.set_viewport(390, 600)
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Project scripts…")
    assert chrome_page.eval("(() => {const m = document.querySelector('.pop'); "
                            "return m.scrollHeight > m.clientHeight && m.getBoundingClientRect().bottom <= innerHeight"
                            " && m.getBoundingClientRect().right <= innerWidth})()")
    chrome_page.wait_for("document.activeElement.matches('.pop')")
    e2e._press(chrome_page, "ArrowUp", 38)
    assert chrome_page.eval("document.activeElement.textContent") == "Edit scripts…"
    press_enter(chrome_page)
    chrome_page.wait_for("Boolean(document.querySelector('dialog.scripts[open]'))")
    assert chrome_page.eval("document.querySelector('.script-row').scrollWidth <= "
                            "document.querySelector('.script-row').clientWidth")
    assert chrome_page.eval("document.querySelector('.script-list').scrollHeight > "
                            "document.querySelector('.script-list').clientHeight")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_grouped_settings_mobile_picker_shortcuts_and_chinese_labels(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.eval("void openSettings('appearance')")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.settings .card select'))")
    assert chrome_page.eval("document.querySelectorAll('.settings-group').length") == 3
    assert chrome_page.eval("[...document.querySelectorAll('.settings-select option')].map(o => o.value)") == [
        "defaults", "appearance", "shortcuts", "account", "context", "mcp", "skills", "usage",
        "workspaces", "trash", "about"]
    # the keys have a page of their own, each shortcut a row with its keys to press
    chrome_page.eval("document.querySelector('.settings nav button[data-tab=shortcuts]').click()")
    chrome_page.wait_for("Boolean(document.querySelector('.keys-button'))")
    assert chrome_page.eval("document.querySelector('.keys-button').checkVisibility()")
    chrome_page.eval("document.querySelector('.settings nav button[data-tab=appearance]').click()")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.settings select[aria-label=Language]'))")
    chrome_page.eval("(() => {const s = document.querySelector('dialog.settings select[aria-label=Language]'); "
                     "s.value='zh'; s.dispatchEvent(new Event('change'))})()")
    chrome_page.wait_for("$('quick').textContent.includes('搜索') && input.placeholder.includes('问个问题')")
    assert chrome_page.eval("document.querySelector('.workspace-menu').getAttribute('aria-label')") == "工作区总览"
    chrome_page.set_viewport(390, 700)
    assert chrome_page.eval("document.querySelector('.settings-select').checkVisibility()")
    assert not chrome_page.eval("document.querySelector('dialog.settings nav').checkVisibility()")
    chrome_page.eval("(() => {const s = document.querySelector('.settings-select'); s.value='trash'; "
                     "s.dispatchEvent(new Event('change'))})()")
    chrome_page.wait_for("Boolean(document.querySelector('.workbench[data-section=trash]'))")
    assert chrome_page.eval("$('dialog').scrollWidth <= $('dialog').clientWidth")
    assert chrome_page.eval("$('dialog').getBoundingClientRect().bottom <= innerHeight")
    chrome_page.eval("document.querySelector('.settings-close').click()")
    assert not chrome_page.eval("dialog.open")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_sidebar_resize_handle_hover_shows_only_a_thin_line(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1440, 900)
    x, y = chrome_page.eval("(() => {const r = document.querySelector('.resize-side').getBoundingClientRect(); "
                            "return [r.x + r.width / 2, r.y + r.height / 2]})()")
    chrome_page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    chrome_page.wait_for("getComputedStyle(document.querySelector('.resize-side'), '::after').opacity === '1'")
    style = chrome_page.eval("(() => {const h = document.querySelector('.resize-side'); "
                             "return [getComputedStyle(h).backgroundColor, "
                             "getComputedStyle(h, '::after').width]})()")
    assert style == ["rgba(0, 0, 0, 0)", "1px"]
    assert not chrome_page.exceptions


def test_the_composer_keeps_to_the_column_of_the_text_at_every_width(client, chrome_page):
    start(chrome_page, client, wb.create(client))
    chrome_page.eval("show({type:'user', n:0, text:'Hi'}); show({type:'text', delta:'A reply. '.repeat(60)}); "
                     "show({type:'turn_end', status:'done'})")
    chrome_page.wait_for("Boolean(log.querySelector('.say'))")
    for width in (1440, 900, 390):
        chrome_page.set_viewport(width, 844)
        edges = chrome_page.eval("[log.querySelector('.say'), $('composer')].map(n => n.getBoundingClientRect())"
                                 ".map(b => [Math.round(b.left), Math.round(b.right)])")
        assert edges[0] == edges[1], width
        assert edges[1][0] + edges[1][1] == width or width > 760        # a phone's margins are the same on both sides
    assert not chrome_page.exceptions


def new_shortcut_contrast(page):
    page.wait_for("!$('new').getAnimations({subtree: true}).some(a => a instanceof CSSTransition)")
    return page.eval("""(() => {
      const button = $('new'), key = button.querySelector('kbd');
      if (!key.checkVisibility() || !key.textContent) throw Error('Missing New conversation shortcut');
      // Composite the translucent hover/press background over the sidebar before measuring the text.
      const ctx = document.createElement('canvas').getContext('2d');
      function paint(color) {
        ctx.fillStyle = color;
        ctx.fillRect(0, 0, 1, 1);
        const [r, g, b] = Array.from(ctx.getImageData(0, 0, 1, 1).data, c => c / 255)
          .map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
        return .2126 * r + .7152 * g + .0722 * b;
      }
      paint(getComputedStyle($('side')).backgroundColor);
      const bg = paint(getComputedStyle(button).backgroundColor), fg = paint(getComputedStyle(key).color);
      return (Math.max(bg, fg) + .05) / (Math.min(bg, fg) + .05);
    })()""")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_new_shortcut_contrast_on_hover_press_and_selection(client, chrome_page, theme):
    page = chrome_page
    session.save_setting("web_theme", theme)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'win32'}"})
    start(page, client, wb.create(client))
    page.wait_for(f"document.documentElement.dataset.theme === '{theme}'")
    assert page.eval("!$('new').hasAttribute('aria-current')")
    assert new_shortcut_contrast(page) >= 4.5
    assert page.eval("getComputedStyle($('new').querySelector('kbd')).color === "
                     "getComputedStyle($('quick').querySelector('kbd')).color")
    x, y = page.eval("(() => {const r = $('new').getBoundingClientRect(); return [r.x + 12, r.y + 12]})()")
    pointer(page, x, y, "mouseMoved")
    page.wait_for("$('new').matches(':hover')")
    assert new_shortcut_contrast(page) >= 4.5
    pointer(page, x, y, "mousePressed")
    try:
        assert page.eval("$('new').matches(':active')")
        assert new_shortcut_contrast(page) >= 4.5
    finally:
        pointer(page, x, y, "mouseReleased")
    page.wait_for("$('new').getAttribute('aria-current') === 'page'")
    pointer(page, 4, 4, "mouseMoved")
    page.wait_for("!$('new').matches(':hover')")
    assert new_shortcut_contrast(page) >= 4.5


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_new_shortcut_contrast_during_keyboard_press_with_system_theme(client, chrome_page, scheme):
    page = chrome_page
    session.save_setting("web_theme", "system")
    page.call("Emulation.setEmulatedMedia", {"features": [
        {"name": "prefers-color-scheme", "value": scheme}, {"name": "prefers-reduced-motion", "value": "reduce"},
    ]})
    start(page, client, wb.create(client))
    page.wait_for("!document.documentElement.hasAttribute('data-theme')")
    page.eval("$('new').focus()")
    space = {"key": " ", "code": "Space", "windowsVirtualKeyCode": 32}
    page.call("Input.dispatchKeyEvent", {"type": "keyDown", **space})
    try:
        assert page.eval("$('new').matches(':active:not(:hover):not([aria-current])')")
        assert new_shortcut_contrast(page) >= 4.5
    finally:
        page.call("Input.dispatchKeyEvent", {"type": "keyUp", **space})
    page.wait_for("$('new').getAttribute('aria-current') === 'page'")
    assert new_shortcut_contrast(page) >= 4.5


def test_grey_words_can_be_read_on_every_surface_of_both_themes():
    css = (Path(__file__).parents[1] / "src/freehand/web/app.css").read_text(encoding="utf-8")

    def light(colour):
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in parts]
        return .2126 * r + .7152 * g + .0722 * b

    blocks = [css[css.index(start):] for start in (":root {", "@media (prefers-color-scheme: dark)",
                                                   ':root[data-theme="dark"] {')]
    for block in blocks:
        colour = {name: re.search(rf"--{name}: (#[0-9a-f]{{6}})", block).group(1)
                  for name in ("bg", "side", "raised", "muted", "faint")}
        for words in ("muted", "faint"):
            for ground in ("bg", "side", "raised"):
                dim, bright = sorted((light(colour[words]), light(colour[ground])))
                assert (bright + .05) / (dim + .05) >= 4.5, (words, ground, colour)


def test_type_and_corners_come_from_one_scale():
    web = Path(__file__).parents[1] / "src/freehand/web"
    for sheet in sorted(web.glob("*.css")):
        css = re.sub(r"/\*.*?\*/", "", sheet.read_text(encoding="utf-8"), flags=re.S)
        assert re.findall(r"font-size: *[\d.]+px|font: (?:[a-z\d]+ )*[\d.]+px", css) == [], sheet.name
        corners = re.findall(r"border(?:-\w+-\w+)?-radius: ([^;}]+)", css)
        # up to 3px is the shape of a small mark (a bar, a legend's square), not a corner
        assert [c for c in corners if any(float(n) > 3 for n in re.findall(r"([\d.]+)px", c))] == [], sheet.name


def test_long_names_give_way_and_leave_what_is_beside_them_whole(client, chrome_page):
    sid = wb.create(client)
    cwd = client.hub.cwd
    branch = "feature/" + "-".join(["checkout-redesign-with-new-rounding"] * 3)
    folders = ["src", "components-for-the-storefront-checkout-" * 3 + "end"]
    path = "/".join(folders + ["apply_discount.py"])
    wb.git(cwd, "init", "-b", branch)
    (cwd / path).parent.mkdir(parents=True)
    (cwd / path).write_text("rate = 1\n")
    wb.git(cwd, "add", ".")
    wb.git(cwd, "commit", "-m", "Initial")
    (cwd / path).write_text("rate = 2\n")
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1280, 800)
    chrome_page.eval("freehandPanels.refresh({pr:false})")
    chrome_page.eval("freehandPanels.openPanel('git')")
    chrome_page.wait_for("Boolean(document.querySelector('.git-files .file-base'))")
    chrome_page.eval("document.documentElement.style.setProperty('--drawer-width', '340px')")     # its narrowest
    chrome_page.wait_for("Math.round($('drawer').getBoundingClientRect().width) === 340")
    # The entrance transform moves the controls past the viewport without changing the drawer's width.
    chrome_page.wait_for("!$('drawer').getAnimations().some(a => a.animationName === 'drawer-in')")
    cut = "((n) => n.scrollWidth > n.clientWidth)"
    look = chrome_page.eval(f"""(() => {{
      const row = document.querySelector('.git-files .file-name'), q = (css) => row.querySelector(css);
      const head = document.querySelector('.git-branch b'), chip = document.querySelector('#composer .chip.branch');
      return {{base: q('.file-base').textContent, dir: q('.file-dir').textContent, hint: row.title,
        folders: {cut}(q('.file-dir')), name: {cut}(q('.file-base')),
        heading: [{cut}(head), head.title], chip: [{cut}(chip.querySelector('span')), chip.title.split('\\n')[0]],
        close: $('drawer-close').getBoundingClientRect().right <= innerWidth,
        tools: $('drawer-tools').getBoundingClientRect().right <= $('drawer-close').getBoundingClientRect().left}};
    }})()""")
    # a path gives up its folders, not the name that tells one row from the next; the whole of it is in the hint
    assert (look["dir"] + look["base"], look["hint"]) == (path, path)
    assert look["folders"] and not look["name"]
    # the branch is cut with a mark wherever it is shown, and named in full in the hint
    assert look["heading"] == [True, branch] and look["chip"] == [True, branch]
    # the tabs give way before the panel's own controls leave the window
    assert look["close"] and look["tools"]
    # over the diff the path takes the lines it needs, and a name that fits on one is not broken in two
    chrome_page.wait_for("Boolean(document.querySelector('#drawer .d-file > summary > span'))")
    head = chrome_page.eval("""(() => {
      const span = document.querySelector('#drawer .d-file > summary > span'), icon = span.previousElementSibling;
      const lines = (node) => { const r = document.createRange(); r.selectNodeContents(node);
        return new Set([...r.getClientRects()].map((box) => Math.round(box.top))).size; };
      const parts = [...span.childNodes].filter((n) => n.nodeType === 3);
      return {text: span.textContent, lines: lines(span), name: lines(parts[parts.length - 1]), first: lines(parts[0]),
        beside: Math.abs(icon.getBoundingClientRect().top - span.getClientRects()[0].top) < 6};
    })()""")
    assert head["text"] == path and head["lines"] > 1
    assert (head["first"], head["name"], head["beside"]) == (1, 1, True)
    chrome_page.eval("freehandPanels.openPanel('files')")
    for name in folders:
        chrome_page.wait_for("[...document.querySelectorAll('.file-row .file-name')]"
                             f".some(b => b.textContent === {json.dumps(name)})")
        chrome_page.eval("[...document.querySelectorAll('.file-row .file-name')]"
                         f".find(b => b.textContent === {json.dumps(name)}).click()")
    chrome_page.wait_for(f"document.querySelector('.wb-breadcrumb .crumb:disabled')?.textContent === "
                         f"{json.dumps(folders[-1])}")
    # the folder being looked at is longer than the panel: it ends in a mark, inside the row
    assert chrome_page.eval(f"""(() => {{
      const here = document.querySelector('.wb-breadcrumb .crumb:disabled'), bar = here.parentElement;
      return {cut}(here) && here.getBoundingClientRect().right <= bar.getBoundingClientRect().right + 1;
    }})()""")
    assert not chrome_page.exceptions



def test_desktop_task_configures_mixed_review_and_retains_draft(client, chrome_page, tmp_path, monkeypatch):
    from fakes import FakeResponses, say
    from freehand import workflows
    from test_workflows import fake_cli

    fake_cli(monkeypatch, tmp_path, """
import json, sys
assert sys.argv[1:] == ["codex", "chief"]
prompt = sys.stdin.read()
if "Assign a specific" in prompt:
    result = {"correctness":"inspect errors", "coverage":"check tests"}
else:
    assert "first finding" in prompt and "second finding" in prompt
    result = {"accept":"mixed result"}
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":json.dumps(result)}}))
print(json.dumps({"type":"turn.completed"}))
""")
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "codex" if name == "codex" else None)
    fake = FakeResponses([[say("first finding")], [say("second finding")]])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none",
                                "model": "gpt-test"})
        session.set_trust(client.hub.cwd, False)
        page = chrome_page
        page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform:'darwin'};"})
        start(page, client, wb.create(client))
        page.eval("freehandLanguage('en'); void openSettings('workflows')")
        page.wait_for("Boolean(document.querySelector('[data-template=code-review]'))")
        page.eval("document.querySelector('[data-template=code-review] button').click()")
        page.wait_for("dialog.open && dialog.querySelectorAll('.workflow-route').length === 3")
        page.eval("""(() => {
            const form = dialog.querySelector('form');
            form.querySelector('textarea').value = 'Review this change';
            form.querySelectorAll('textarea')[1].value = 'example patch';
            for (const [role, model] of [['lead','chief'], ['correctness','inspector'], ['coverage','tester']]) {
                const mode = form.querySelector('[name=' + role + ']');
                mode.value = role === 'lead' ? 'codex' : 'model';
                mode.dispatchEvent(new Event('change', {bubbles: true}));
                mode.closest('fieldset').querySelector('input').value = model;
            }
            form.requestSubmit();
        })()""")
        page.wait_for("!dialog.open")
        page.eval("document.querySelector('.workflow-from-chat').click()")
        page.wait_for("dialog.open && dialog.querySelectorAll('.workflow-route').length === 3")
        assert page.eval("[...dialog.querySelectorAll('fieldset input')].map(i=>i.value)") == [
            "chief", "inspector", "tester"]
        page.eval("[...dialog.querySelectorAll('button')].find(b => b.textContent === 'Run review').click()")
        page.wait_for("Boolean(document.querySelector('.workflow-approval button'))")
        card = page.eval("document.querySelector('.workflow-approval').textContent")
        assert all(name in card for name in ("Codex", "chief", "inspector", "tester", "read project files"))
        assert not fake.requests
        page.eval("document.querySelector('.workflow-approval button').click()")
        page.wait_for("document.querySelector('.workflow-view .workflow-output')?.textContent === 'mixed result'")
        assert sorted(request["model"] for request in fake.requests) == ["inspector", "tester"]
        assert not page.exceptions
    finally:
        fake.close()


@pytest.mark.parametrize("template,depth,count", [("task-division", 2, 3), ("feature-delivery", 3, 6),
                                                   ("draft-review", 2, 5)])
def test_desktop_task_runs_other_templates(client, chrome_page, template, depth, count, tmp_path):
    from repl_driver import wait_until
    from fakes import FakeResponses, say
    from test_workflow_delivery import ACCEPT, BUILD, DELEGATE, PASS, PATCH, PLAN, repo

    if template == "feature-delivery":
        repo(client)
        steps = [PLAN, "spec", BUILD, PATCH, PASS, "tested", PASS, ACCEPT]
    elif template == "task-division":
        proposal = '{"focus":{"first":"updated focus","second":"compare"},"routes":{"first":"first","second":"second"}}'
        steps = ['{"first":"research","second":"compare"}', proposal, DELEGATE, "two", "child output", "one", ACCEPT]
    else:
        steps = ['{"draft":"write","review":"critique","revise":"correct","verify":"check"}',
                 "initial draft", "checklist", "revision", PASS, ACCEPT]
    fake = FakeResponses([[say(s)] for s in steps])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none",
                                "model": "gpt-test"})
        session.set_trust(client.hub.cwd, False)
        page = chrome_page
        page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform:'darwin'};"})
        start(page, client, wb.create(client))
        page.eval("freehandLanguage('en'); void openSettings('workflows')")
        page.wait_for(f"Boolean(document.querySelector('[data-template={template}]'))")
        page.eval(f"document.querySelector('[data-template={template}] button').click()")
        page.wait_for(f"dialog.open && dialog.querySelectorAll('.workflow-route').length === {count}")
        levels = page.eval("[...dialog.querySelectorAll('.workflow-route')].map(e=>+e.dataset.depth)")
        assert max(levels) == depth
        if template == "task-division":
            page.eval("dialog.querySelector('[name=review]').click()")
            page.eval("dialog.querySelector('[name=locks]').click()")
            page.eval("dialog.querySelector('[name=delegate][value=first]').click()")
            page.eval("dialog.querySelector('[name=parallel]').value = 1")
            count += 1
        page.eval("dialog.querySelector('textarea').value = 'Complete this goal'")
        page.eval("[...dialog.querySelectorAll('button')].find(b => b.textContent === 'Run workflow').click()")
        page.wait_for("Boolean(document.querySelector('.workflow-approval button'))")
        assert not fake.requests
        page.eval("document.querySelector('.workflow-approval button').click()")
        if template == "task-division":
            page.wait_for("Boolean(document.querySelector('.workflow-revision textarea'))")
            assert page.eval("document.querySelector('.workflow-revision select').disabled")
            assert page.eval("document.querySelector('.workflow-permissions select').value") == "ask"
            assert len(fake.requests) == 1
            page.eval("document.querySelector('.workflow-revision input').value = 'change first focus'")
            page.eval("document.querySelector('.workflow-revision button').click()")
            page.wait_for("document.querySelector('.workflow-revision textarea')?.value === 'updated focus'")
            assert len(fake.requests) == 2
            page.eval("document.querySelector('.workflow-revision button[type=submit]').click()")
        page.wait_for("document.querySelector('.workflow-view .workflow-output')?.textContent === 'final result'")
        assert page.eval("document.querySelectorAll('.workflow-view [data-node]').length") == count
        if template == "task-division":
            assert "updated focus" in str(fake.requests[2]["input"])
            child = "document.querySelector('.workflow-view [data-node=first-child]')"
            assert page.eval(child + ".dataset.depth") == "3"
            assert "independent calculation" in page.eval(child + ".textContent")
            assert "child output" in page.eval(child + ".textContent")
            page.eval("document.querySelector('.run-node[data-key=first-child]').click()")
            assert "child output" in page.eval("document.querySelector('.run-inspector').textContent")
            assert page.eval("!!document.querySelector('.run-canvas path[data-from=first-child][data-to=first]')")
            counter = "document.querySelector('.workflow-delegation-count').textContent"
            assert page.eval(counter) == "Delegated subtasks · 1"
            page.eval("""(() => {
                const box = document.querySelector('.workflow-view .workflow-preset');
                box.open = true;
                box.querySelector('input').value = 'Saved roles';
                box.querySelector('form').requestSubmit();
            })()""")
            page.wait_for("!document.querySelector('.workflow-view .workflow-preset').open")
            saved = client.request("/api/workflow-templates/saved")[1]["templates"][0]
            assert saved["name"] == "Saved roles" and "delegates" not in saved["preset"]
        assert page.eval("document.querySelector('.workflow-progress').value") == count
        assert f"{len(steps)} / 16" in page.eval("document.querySelector('.workflow-approval').textContent")
        page.eval("document.querySelector('.workflow-navigation button').click()")
        page.wait_for(f"document.querySelectorAll('.workflow-view [data-node][open]').length === {count}")
        page.wait_for("document.querySelector('.workflow-navigation button').ariaExpanded === 'true'")
        page.eval("document.querySelector('.workflow-navigation button').click()")
        page.eval("const jump = document.querySelector('.workflow-jump'); jump.selectedIndex = 2;"
                  "jump.dispatchEvent(new Event('change'))")
        assert page.eval("document.activeElement.matches('[data-node][open] > summary')")
        if template == "feature-delivery":
            assert page.eval("document.querySelector('.workflow-view [data-node=test]').dataset.depth") == "3"
            assert page.eval("document.querySelector('.workflow-view [data-node=implement] button').textContent"
                             ".includes('v1.patch')")
            downloads = tmp_path / "downloads"
            downloads.mkdir()
            page.call("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(downloads)})
            page.eval("document.querySelector('.workflow-view [data-node=implement] button').click()")
            wait_until(lambda: list(downloads.glob("workflow-*-v1.patch")), timeout=5)
            assert next(downloads.glob("workflow-*-v1.patch")).read_text() == PATCH
            page.wait_for("document.querySelectorAll('.delivery-review > details').length === 2")
            assert "checks passed" in page.eval("document.querySelector('.delivery-review').textContent")
            if page.eval("Boolean(view.overview.project_edits)"):
                session.set_trust(client.hub.cwd, True)
                sample = client.hub.cwd / "sample.txt"
                page.eval("document.querySelector('.delivery-review .edit-preview').click()")
                page.wait_for("document.querySelector('.delivery-review').innerText.includes('Local changes')")
                assert sample.read_text() == "local edits\n"
                sample.write_text("old\n")
                page.eval("document.querySelector('.delivery-review .edit-preview').click()")
                page.wait_for("document.querySelector('.delivery-review .edit-add')?.textContent.includes('candidate')")
                page.eval("document.querySelector('.delivery-review .edit-apply').click()")
                page.wait_for("dialog.open")
                page.eval("dialog.querySelector('.row .danger').click()")
                page.wait_for("document.querySelector('.delivery-progress').textContent.includes('Applied 1')")
                assert sample.read_text() == "candidate\n"
            page.eval("""document.querySelector('.delivery-review textarea').value = 'Handle empty input';
                document.querySelector('.request-revision').click()""")
            page.wait_for("dialog.open && dialog.querySelectorAll('.workflow-route').length === 6")
            materials = page.eval("dialog.querySelectorAll('textarea')[1].value")
            assert "Handle empty input" in materials and PATCH in materials
            page.eval("[...dialog.querySelectorAll('button')].find(b => b.textContent === 'Run workflow').click()")
            page.wait_for("Boolean(document.querySelector('.workflow-approval button'))")
            assert len(fake.requests) == len(steps)
        assert not page.exceptions
    finally:
        fake.close()


def test_desktop_task_suggests_templates_from_goal_only(client, chrome_page):
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.wait_for("document.querySelector('.workflow-from-chat')?.checkVisibility()")
    page.eval("document.querySelector('.workflow-from-chat').click()")
    page.wait_for("Boolean(document.querySelector('.workflow-form textarea'))")
    page.eval("""const [goal, materials] = document.querySelectorAll('form.workflow-form textarea');
        materials.value = 'batch debug';
        goal.value = 'organize work';
        goal.dispatchEvent(new Event('input', {bubbles: true}));""")
    page.wait_for("Boolean(document.querySelector('[data-suggestion=task-division]'))")
    page.eval("""const inputGoal = document.querySelector('form.workflow-form textarea');
        inputGoal.value = '给订单页加 CSV 导出，补测试并做独立审查';
        inputGoal.dispatchEvent(new Event('input', {bubbles: true}));""")
    assert page.eval("[...document.querySelectorAll('[data-suggestion]')].map(b=>b.dataset.suggestion)") == [
        "feature-delivery", "code-review"]
    page.eval("document.querySelector('[data-suggestion=feature-delivery]').click()")
    page.wait_for("Boolean(document.querySelector('.workflow-plan-draft textarea'))")
    assert page.eval("[...document.querySelectorAll('.workflow-plan-draft textarea')].slice(0,2).map(t=>t.value)") == [
        "给订单页加 CSV 导出，补测试并做独立审查", "batch debug"]


def test_desktop_task_copy_edit_reuse_template(client, chrome_page):
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en'); void openSettings('workflows')")
    page.wait_for("Boolean(document.querySelector('[data-template=feature-delivery] .workflow-preset'))")
    page.eval("""(() => {
        const editor = document.querySelector('[data-template=feature-delivery] .workflow-preset');
        editor.open = true;
        editor.querySelector('input').value = 'Reusable delivery';
        editor.querySelector('form').requestSubmit();
    })()""")
    page.wait_for("document.querySelector('[data-template] summary').textContent.includes('Reusable delivery')")
    page.eval("""(() => {
        const editor = document.querySelector('[data-template] .workflow-preset');
        editor.open = true;
        editor.querySelector('[name=calls]').value = 12;
        editor.querySelector('form').requestSubmit();
    })()""")
    page.wait_for("document.querySelector('[data-template] summary').textContent.includes('v2')")
    page.eval("document.querySelector('[data-template] button').click()")
    page.wait_for("Boolean(dialog.querySelector('.workflow-plan-draft'))")
    assert page.eval("dialog.querySelector('[name=calls]').value") == "12"
    assert page.eval("dialog.querySelector('[name=approval]').value") == "ask"
    assert page.eval("dialog.querySelectorAll('.workflow-route[data-depth=\"3\"]').length") > 0
    assert not page.exceptions


def test_desktop_task_tree_edit_copy_move_and_reopen(client, chrome_page, request):
    from test_workflow_m3 import PLAN, ACCEPT, responses

    fake = responses(PLAN, "subtotal", "audit one", "audit two", "first", ACCEPT)
    request.addfinalizer(fake.close)
    session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none",
                            "model": "gpt-test"})
    session.set_trust(client.hub.cwd, False)
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en'); void openSettings('workflows')")
    page.wait_for("Boolean(document.querySelector('[data-template=task-division] .workflow-tree-editor'))")
    assert page.eval(f"""document.querySelectorAll('.flow-card .flow-preview').length === {TEMPLATE_COUNT} &&
        [...document.querySelectorAll('.flow-preview')].every(graph =>
            graph.querySelector('path') && graph.querySelector('.flow-node').getBoundingClientRect().width > 0)""")
    page.eval("""const t = document.querySelector('[data-template=task-division]');
        t.open = true;
        const editor = t.querySelector('.workflow-preset');
        editor.open = true;
        editor.querySelector('input').value = 'Audit tree';
        const inside = selector => editor.querySelector(selector);
        const action = text => [...editor.querySelectorAll('.workflow-actions button')]
            .find(button => button.textContent === text).click();
        inside('[data-key=first]').click();
        action('Add child');
        const role = inside('input[type=text]');
        role.value = 'Audit amounts';
        role.dispatchEvent(new Event('input'));
        const dragNode = (from, to) => {
            const dataTransfer = new DataTransfer();
            const src = inside('[data-key=' + from + ']'), dest = inside('[data-key=' + to + ']');
            for (const type of ['dragstart', 'dragover', 'drop', 'dragend']) {
                const target = ['dragstart', 'dragend'].includes(type) ? src : dest;
                target.dispatchEvent(new DragEvent(type, {dataTransfer, cancelable: true}));
            }
        };
        dragNode('second', 'extra1');
        dragNode('extra1', 'second');""")
    assert page.eval("inside('.flow-board').querySelectorAll('path').length") == 4
    assert page.eval("inside('input[value=second]').checked")
    assert page.eval("inside('input[value=first]').disabled")
    assert page.eval("inside('[data-key=extra1]').dataset.depth") == "3"
    page.eval("action('Copy')")
    assert page.eval("inside('input[value=second]').checked")
    page.eval("""const parentPicker = inside('select[name=parent]');
        parentPicker.value = 'lead';
        parentPicker.dispatchEvent(new Event('change'));
        action('Add sibling')""")
    assert page.eval("inside('[data-key=extra2]').dataset.depth") == "2"
    assert page.eval("inside('[data-key=extra3]').dataset.depth") == "2"
    page.eval("action('Remove'); inside('form').requestSubmit()")
    page.wait_for("document.querySelector('[data-template] summary').textContent.includes('Audit tree')")
    assert "Audit amounts" in page.eval("document.querySelector('[data-template] [data-key=extra1]').textContent")
    page.eval("document.querySelector('[data-template] button').click()")
    page.wait_for("Boolean(dialog.querySelector('.workflow-plan-draft'))")
    assert page.eval("dialog.querySelectorAll('.workflow-route').length") == 5
    assert page.eval("dialog.querySelector('[data-node=extra1]').dataset.depth") == "3"
    page.eval("dialog.querySelector('form').requestSubmit()")
    page.wait_for("!dialog.open")
    page.eval("document.querySelector('.workflow-from-chat').click()")
    page.wait_for("dialog.open && Boolean(dialog.querySelector('[data-node=extra2]'))")
    page.eval("""dialog.querySelector('textarea').value = 'Check invoice amounts';
        dialog.querySelector('[name=parallel]').value = 1;
        [...dialog.querySelectorAll('button')].find(b => b.textContent === 'Run workflow').click()""")
    page.wait_for("!dialog.open || dialog.querySelector('.workflow-error')?.textContent")
    assert not page.eval("dialog.querySelector('.workflow-error')?.textContent")
    page.wait_for("Boolean(document.querySelector('.workflow-approval button'))")
    assert not fake.requests
    page.eval("document.querySelector('.workflow-approval button').click()")
    page.wait_for("document.querySelector('.workflow-view .workflow-output')?.textContent === 'final result'")
    assert page.eval("document.querySelector('.workflow-progress').value") == 5
    assert "Audit amounts" in str(fake.requests[2]["input"]) and "subtotal" in str(fake.requests[2]["input"])
    assert len(fake.requests) == 6
    assert not page.exceptions


def test_desktop_task_retry_and_history_switch(client, chrome_page, request):
    from test_workflow_m3 import PLAN, ACCEPT, responses
    from test_workflow_delivery import start as launch, finish

    fake = responses(PLAN, "retained evidence", " ", "replacement", ACCEPT)
    request.addfinalizer(fake.close)
    task = finish(client, launch(client, fake, "task-division", approval="full", limits={"parallel": 1}))
    session.set_trust(client.hub.cwd, False)
    assert task["status"] == "failed"
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en')")
    page.wait_for("Boolean(document.querySelector('#project-list .workflow-row'))")
    page.eval("document.querySelector('#project-list .workflow-row').click()")
    page.wait_for("Boolean(document.querySelector('[data-action=retry]'))")
    assert page.eval("document.querySelector('.run-node[aria-pressed=true]').dataset.status") == "failed"
    assert page.eval("document.querySelector('.run-canvas [role=alert]').textContent")
    assert page.eval("document.querySelector('.run-node[data-key=lead]').dataset.status") == "blocked"
    page.eval("document.querySelector('[data-action=retry]').click()")
    page.wait_for("Boolean(document.querySelector('.workflow-approval button'))")
    assert len(fake.requests) == 3
    assert page.eval("document.querySelector('.workflow-run-history').options.length") == 2
    page.eval("document.querySelector('.workflow-approval button').click()")
    page.wait_for("document.querySelector('.workflow-output')?.textContent === 'final result'")
    assert "Reused results" in page.eval("document.querySelector('[data-node=first]').textContent")
    assert "Reused results" in page.eval("document.querySelector('.run-node[data-key=first]').textContent")
    assert page.eval("document.querySelector('.run-canvas [role=alert]').hidden")
    page.eval("""const runs = document.querySelector('.workflow-run-history');
        runs.selectedIndex = 0; runs.dispatchEvent(new Event('change'));""")
    page.wait_for("document.querySelector('.workflow-view [role=status]')?.textContent.includes('Failed')")
    assert page.eval("document.querySelector('.run-node[data-key=second]').dataset.status") == "failed"
    page.eval("""const again = document.querySelector('.workflow-run-history');
        again.selectedIndex = 1; again.dispatchEvent(new Event('change'));""")
    page.wait_for("document.querySelector('.workflow-output')?.textContent === 'final result'")
    assert len(fake.requests) == 5
    assert not page.exceptions


def test_desktop_task_legacy_service_keeps_library_readable(client, chrome_page, monkeypatch):
    overview = client.hub.overview

    def legacy(*args, **kwargs):
        data = overview(*args, **kwargs)
        data.pop("workflow_revision")
        return data

    monkeypatch.setattr(client.hub, "overview", legacy)
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform:'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en'); void openSettings('workflows')")
    page.wait_for("Boolean(document.querySelector('.workflow-compatibility'))")
    assert page.eval("document.querySelectorAll('.workflow-template').length") == TEMPLATE_COUNT
    assert not page.eval("Boolean(document.querySelector('.workflow-tree-editor'))")
    assert not page.exceptions


def test_desktop_task_favorite_keyboard_at_narrow_width(client, chrome_page):
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform:'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en'); void openSettings('workflows')")
    page.wait_for("Boolean(document.querySelector('[data-template=task-division]'))")
    page.eval("""document.querySelector('[data-template=task-division] button:nth-child(2)').click();
        dialog.close()""")
    page.wait_for("!dialog.open")
    page.eval("document.querySelector('.workflow-from-chat').click()")
    page.wait_for("Boolean(dialog.querySelector('[data-favorite=task-division]'))")
    page.set_viewport(800, 620)
    page.eval("dialog.querySelector('[data-favorite=task-division]').focus()")
    press_enter(page)
    page.wait_for("Boolean(dialog.querySelector('.workflow-plan-draft'))")
    assert page.eval("dialog.scrollWidth <= dialog.clientWidth + 1")
    assert not page.exceptions


def test_desktop_conversation_tabs_and_bot_drafts(client, chrome_page):
    page = chrome_page
    page.set_viewport(1440, 860)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    first, second = wb.create(client), wb.create(client)
    start(page, client, first)
    page.wait_for("document.querySelectorAll('.bot-entry').length === 5 && "
                  "!document.querySelector('.workspace-bots').hidden")
    page.eval("$('input').value = 'first draft'; $('input').dispatchEvent(new Event('input'))")
    page.eval(f"void openSession('{second}')")
    page.wait_for("document.querySelectorAll('.conversation-tabs [data-session]').length === 2")
    click_control(page, ".tab-pick")
    page.wait_for(f"view.session === '{first}' && $('input').value === 'first draft'")
    click_control(page, ".head-context .tab-close")
    page.wait_for(f"view.session === '{second}' && !document.querySelector('.session-tab')")
    assert client.request(f"/api/sessions/{first}")[0] == 200
    click_control(page, ".bots-toggle")
    for bot, expected in [("pi", ""), ("codex", ""), ("pi", "review")]:
        click_control(page, f'[data-bot="{bot}"]')
        page.wait_for("$('dialog').open && Boolean(document.querySelector('.workflow-form select'))")
        assert page.eval("document.querySelector('.workflow-form select').value") == bot
        assert page.eval("document.querySelector('.workflow-form textarea').value") == expected
        page.eval("""var botField = document.querySelector('.workflow-form textarea');
            botField.value = 'review';
            botField.dispatchEvent(new Event('input', {bubbles:true})); $('dialog').close()""")
        page.wait_for("!$('dialog').open")
    assert not page.exceptions


def test_desktop_agent_settings_apply_to_bots_and_new_workflows(client, chrome_page):
    page = chrome_page
    page.set_viewport(1440, 860)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('zh-CN')")
    click_control(page, ".bots-toggle")
    page.wait_for("document.querySelector('.bots-configure')?.checkVisibility()")
    click_control(page, ".bots-configure")
    page.wait_for("Boolean(document.querySelector('.agent-settings input[name=pi]'))")
    page.eval("""(() => {
        const form = document.querySelector('.agent-settings');
        form.querySelector('.switch').click();
        form.elements.pi.value = 'fixture/model';
        form.elements.parallel.value = 1;
        form.elements.lead.value = 'model';
        form.requestSubmit();
    })()""")
    page.wait_for("document.querySelector('[data-bot=freehand]').hidden")
    page.eval("dialog.close()")
    click_control(page, "[data-bot=pi]")
    page.wait_for("dialog.open && Boolean(dialog.querySelector('.workflow-form select'))")
    assert page.eval("dialog.querySelector('.workflow-form input[placeholder]').value") == "fixture/model"
    page.eval("dialog.close(); void openSettings('workflows')")
    page.wait_for(f"document.querySelectorAll('.workflow-template').length === {TEMPLATE_COUNT}")
    page.eval("document.querySelector('.workflow-template[data-template=code-review] button').click()")
    page.wait_for("dialog.open && Boolean(dialog.querySelector('.workflow-plan-draft'))")
    assert page.eval("dialog.querySelector('[name=parallel]').value") == "1"
    assert page.eval("dialog.querySelector('[name=approval]').value") == "ask"
    assert page.eval("dialog.querySelector('[name=lead]').value") == "model"
    page.eval("dialog.close(); void openSettings('agents')")
    page.wait_for("document.querySelector('.agent-settings input[name=pi]')?.value === 'fixture/model'")
    page.eval("document.querySelector('.agent-settings .workflow-actions button[type=button]').click()")
    page.wait_for("document.querySelector('.agent-settings input[name=pi]')?.value === ''")
    assert page.eval("!document.querySelector('[data-bot=freehand]').hidden")
    assert not page.exceptions


def test_desktop_workflow_designer_pan_zoom_and_save_layout(client, chrome_page):
    page = chrome_page
    page.set_viewport(1440, 860)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en'); void openSettings('workflows')")
    page.wait_for("Boolean(document.querySelector('.open-designer'))")
    page.eval("""const design = card => {
        card.open = true;
        card.querySelector('.open-designer').click();
    }; design(document.querySelector('[data-template=task-division]'))""")
    page.wait_for("document.querySelector('.workflow-designer[open]')?.getAnimations().length === 0")
    page.eval("""const canvas = () => document.querySelector('.designer-viewport');
        const firstNode = () => canvas().querySelector('[data-key=first]');
        const stage = () => canvas().querySelector('.flow-stage').style.transform""")
    before = page.eval("stage()")
    click_control(page, ".designer-tools button")
    assert page.eval("stage()") != before
    before = page.eval("stage()")

    def drag(x, y, dx, dy):
        pointer(page, x, y, "mousePressed")
        for i in range(1, 5):
            page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x + dx * i / 4, "y": y + dy * i / 4,
                                                   "button": "left", "buttons": 1})
        pointer(page, x + dx, y + dy, "mouseReleased")

    drag(*page.eval("[canvas().getBoundingClientRect().x+20, canvas().getBoundingClientRect().y+20]"), 35, 30)
    assert page.eval("stage()") != before
    old = page.eval("firstNode().style.left")
    drag(*page.eval("(() => {const r = firstNode().getBoundingClientRect(); return [r.x+40, r.y+15]})()"), -60, 20)
    moved = page.eval("firstNode().style.left")
    assert moved != old
    page.eval("""const transfer = new DataTransfer();
        const port = firstNode().querySelector('.flow-port');
        const second = canvas().querySelector('[data-key=second]');
        port.dispatchEvent(new DragEvent('dragstart', {bubbles:true, dataTransfer:transfer}));
        second.dispatchEvent(new DragEvent('drop', {bubbles:true, dataTransfer:transfer}));""")
    assert page.eval("canvas().querySelectorAll('path').length") == 3
    page.eval("""const designerForm = document.querySelector('.workflow-designer form');
        designerForm.querySelector('input').value = 'Design layout';
        designerForm.requestSubmit()""")
    page.wait_for("!document.querySelector('.workflow-designer') && "
                  f"document.querySelectorAll('.flow-card').length === {TEMPLATE_COUNT + 1}")
    page.eval("design(document.querySelector('.flow-cards > details'))")
    assert page.eval("firstNode().style.left") == moved
    assert page.eval("canvas().querySelectorAll('path').length") == 3
    page.wait_for("document.querySelector('.workflow-designer[open]')?.getAnimations().length === 0")
    click_control(page, ".designer-tools button:last-child")
    assert page.eval("firstNode().style.left") == old
    assert not page.exceptions


def test_desktop_designer_component_palette(client, chrome_page):
    page = chrome_page
    page.set_viewport(1360, 830)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en'); void openSettings('workflows')")
    page.wait_for("Boolean(document.querySelector('.open-designer'))")
    page.eval("""const designerCard = document.querySelector('[data-template=task-division]');
        designerCard.open = true;
        designerCard.querySelector('.open-designer').click()""")
    page.wait_for("document.querySelector('.workflow-designer[open]')?.getAnimations().length === 0")
    page.eval("""const studio = document.querySelector('.workflow-designer');
        const canvas = studio.querySelector('.designer-viewport');
        const palette = kind => studio.querySelector('[data-component=' + kind + ']');
        const dropComponent = kind => {
            const dataTransfer = new DataTransfer(), rect = canvas.getBoundingClientRect();
            palette(kind).dispatchEvent(new DragEvent('dragstart', {dataTransfer}));
            canvas.dispatchEvent(new DragEvent('drop', {dataTransfer, clientX: rect.x+80, clientY: rect.y+90}));
        };
        dropComponent('parallel');
        palette('join').click()""")
    assert page.eval("canvas.querySelectorAll('.flow-node').length") == 6
    assert page.eval("studio.querySelectorAll('.workflow-dependencies input:checked').length") == 2
    assert page.eval("palette('condition').disabled")
    page.eval("""studio.querySelector('form input').value = 'Parallel pair';
        studio.querySelector('form').requestSubmit()""")
    page.wait_for("!document.querySelector('.workflow-designer') && "
                  f"document.querySelectorAll('.flow-card').length === {TEMPLATE_COUNT + 1}")
    page.eval("""document.querySelector('[data-template=task-division] .open-designer').click()""")
    page.wait_for("Boolean(document.querySelector('.designer-viewport'))")
    page.eval("""const panel = document.querySelector('.workflow-designer');
        panel.querySelector('[data-component=condition]').click();
        const rule = panel.querySelector('[name=contains]');
        rule.value = 'audit';
        rule.dispatchEvent(new Event('input'));
        panel.querySelector('[data-component=join]').click();
        panel.querySelector('form input').value = 'Audit choice';
        panel.querySelector('form').requestSubmit()""")
    page.wait_for(f"document.querySelectorAll('.flow-card').length === {TEMPLATE_COUNT + 2}")
    tree = client.request("/api/workflow-templates/saved")[1]["templates"][0]["preset"]["tree"]
    assert tree["added"][0]["contains"] == "audit"
    assert tree["dependencies"]["extra4"] == ["extra2", "extra3"]
    assert not page.exceptions


def test_desktop_designer_named_fields_and_predicate(client, chrome_page):
    page = chrome_page
    page.set_viewport(1400, 860)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('zh-CN'); void openSettings('workflows')")
    page.wait_for("Boolean(document.querySelector('.open-designer'))")
    page.eval("""const editFlow = item => {
        item.open = true;
        item.querySelector('.open-designer').click();
    };
    editFlow(document.querySelector('[data-template=task-division]'));
    const inDesigner = selector => document.querySelector('.workflow-designer ' + selector);
    const setFlowField = (ctrl, value) => {
        ctrl.value = value;
        ctrl.dispatchEvent(new Event(ctrl.tagName === 'SELECT' ? 'change' : 'input', {bubbles:true}));
    };
    const mapFlowField = (side, alias, source, path) => {
        const group = '[data-mapping=' + side + '] ';
        inDesigner(group + '> button').click();
        setFlowField(inDesigner(group + '[name=alias]'), alias);
        setFlowField(inDesigner(group + 'select'), source);
        setFlowField(inDesigner(group + '[name=path]'), path);
    };
    inDesigner('[data-component=task]').click();
    mapFlowField('outputs', 'score', 'output', 'items.0.score');
    inDesigner('[data-component=condition]').click();
    inDesigner('.workflow-dependencies input[value=extra1]').click();
    setFlowField(inDesigner('[name=conditionMode]'), 'expression');
    setFlowField(inDesigner('[name=expression]'), 'score >= 80 and score <= 100');
    mapFlowField('inputs', 'score', 'extra1', 'score');
    inDesigner('form input').value = 'Score test';
    inDesigner('form').requestSubmit()""")
    page.wait_for(f"document.querySelectorAll('.flow-card').length === {TEMPLATE_COUNT + 1}")
    page.eval("editFlow(document.querySelector('.flow-cards > details')); inDesigner('[data-key=extra2]').click()")
    assert page.eval("inDesigner('[name=expression]').value") == "score >= 80 and score <= 100"
    assert page.eval("inDesigner('[data-mapping=inputs] select').value") == "extra1"
    page.eval("inDesigner('[data-key=extra1]').click()")
    assert page.eval("inDesigner('[name=path]').value") == "items.0.score"
    assert not page.exceptions


def test_desktop_run_canvas_follows_events_and_keeps_selection(client, chrome_page):
    import threading
    from fakes import FakeResponses, say
    from test_workflow_delivery import start as launch, ACCEPT
    from test_workflow_m3 import PLAN

    release = threading.Event()

    def pause(request):
        assert release.wait(20)
        return [say("second report")]

    fake = FakeResponses([[say(PLAN)], [say("first report")], pause, [say(ACCEPT)]])
    try:
        launch(client, fake, "task-division", approval="full", limits={"parallel": 1})
        session.set_trust(client.hub.cwd, False)
        page = chrome_page
        page.set_viewport(1300, 820)
        page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform:'darwin'};"})
        start(page, client, wb.create(client))
        page.eval("freehandLanguage('en')")
        page.wait_for("Boolean(document.querySelector('#project-list .workflow-row'))")
        page.eval("document.querySelector('#project-list .workflow-row').click()")
        page.wait_for("document.querySelector('.run-node[data-key=second]')?.dataset.status === 'running'")
        assert page.eval("document.querySelector('.run-node[aria-pressed=true]').dataset.key") == "second"
        assert page.eval("document.querySelector('.workflow-progress').value") == 1
        page.eval("document.querySelector('.run-node[data-key=first]').click()")
        assert "first report" in page.eval("document.querySelector('.run-inspector').textContent")
        page.eval("document.querySelector('.run-canvas .designer-tools button').click()")
        scale = page.eval("document.querySelector('.run-canvas output').textContent")
        release.set()
        page.wait_for("document.querySelector('.run-node[data-key=lead]')?.dataset.status === 'completed'")
        assert page.eval("document.querySelector('.run-canvas output').textContent") == scale
        assert page.eval("document.querySelector('.run-node[aria-pressed=true]').dataset.key") == "first"
        page.eval("document.querySelector('.run-inspector button').click()")
        assert "final result" in page.eval("document.querySelector('.run-inspector').textContent")
        assert page.eval("document.querySelector('.workflow-progress').value") == 3
        assert not page.exceptions
    finally:
        release.set()
        fake.close()


def test_desktop_run_canvas_skipped_path_and_join(client, chrome_page):
    from test_workflow_delivery import start as launch, finish, ACCEPT
    from test_workflow_m3 import PLAN, responses
    from test_workflow_presets import condition_tree

    fake = responses(PLAN, "one", "two", "selected", ACCEPT)
    try:
        task = finish(client, launch(client, fake, "task-division", tree=condition_tree("Deliver"), approval="full"))
        assert task["status"] == "completed"
        session.set_trust(client.hub.cwd, False)
        page = chrome_page
        page.set_viewport(990, 720)
        page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform:'darwin'};"})
        start(page, client, wb.create(client))
        page.eval("freehandLanguage('en')")
        page.wait_for("Boolean(document.querySelector('#project-list .workflow-row'))")
        page.eval("document.querySelector('#project-list .workflow-row').click()")
        page.wait_for("Boolean(document.querySelector('.run-node[data-key=extra3][data-status=skipped]'))")
        assert page.eval("document.querySelectorAll('.run-node').length") == 7
        assert page.eval("document.querySelector('.workflow-progress').value") == 7
        assert page.eval("!!document.querySelector('.run-canvas path[data-from=extra3][data-status=skipped]')")
        page.eval("document.querySelector('.run-node[data-key=extra4]').click()")
        assert "Matched route" in page.eval("document.querySelector('.run-inspector').textContent")
        page.eval("document.querySelector('.run-canvas .designer-tools button:last-child').click()")
        assert page.eval("!!document.querySelector('.run-large') && !document.querySelector('.run-canvas .flow-port')")
        assert not page.exceptions
    finally:
        fake.close()


def test_desktop_task_deleted_connection_requires_explicit_replacement(client, chrome_page, monkeypatch):
    from freehand import workflows

    data = {"connections": [{"id": "old", "name": "Original", "model": "first", "supported": True},
                            {"id": "new", "name": "Other", "model": "second", "supported": True}],
            "active_connection": "old", "tools": [], "freehand": False}
    monkeypatch.setattr(workflows, "capabilities", lambda: data)
    page = chrome_page
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'darwin'};"})
    start(page, client, wb.create(client))
    page.eval("""const openDraftForm = () => document.querySelector('.workflow-from-chat').click();
        const destination = () => dialog.querySelectorAll('select')[1];
        const submitTask = () => dialog.querySelector('.workflow-form button[type=submit]');
        const editGoal = () => {
            const goal = dialog.querySelector('textarea');
            goal.value = 'Review';
            goal.dispatchEvent(new Event('input', {bubbles:true}));
        }; openDraftForm()""")
    page.wait_for("dialog.open && destination()?.value === 'old'")
    page.eval("editGoal(); dialog.close()")
    data["connections"].pop(0)
    data["active_connection"] = "new"
    for _ in range(2):
        page.eval("openDraftForm()")
        page.wait_for("dialog.open && destination()?.value === 'old'")
        assert page.eval("submitTask().disabled && destination().selectedOptions[0].disabled")
        page.eval("editGoal(); dialog.close()")
    page.eval("openDraftForm()")
    page.wait_for("dialog.open && destination()?.value === 'old'")
    page.eval("destination().value = 'new'; destination().dispatchEvent(new Event('change', {bubbles:true}))")
    assert page.eval("!submitTask().disabled")
    assert not page.exceptions


def start_picker(page, client, mode):
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform:'darwin'};"})
    start(page, client, wb.create(client))
    page.wait_for("document.querySelector('.execution-picker')?.checkVisibility()")
    page.eval("""freehandLanguage('en');
        const [modePicker, targetPicker] = document.querySelectorAll('.execution-picker select');
        modePicker.value = """ + json.dumps(mode) + """;
        modePicker.dispatchEvent(new Event('change'))""")
    page.wait_for("!targetPicker.disabled")


def test_composer_external_followup_without_model(client, chrome_page, monkeypatch, tmp_path):
    from freehand import workflows
    from test_workflows import fake_cli

    fake_cli(monkeypatch, tmp_path, """
import json, sys
text = sys.stdin.read()
assert sys.argv[1:] == ['pi', 'fixture/model']
if text == 'first question':
    answer = 'first answer'
else:
    assert text.startswith('second question') and 'first question' in text and 'first answer' in text
    answer = 'second answer'
print(json.dumps({'type': 'agent_end', 'messages': [
    {'role': 'assistant', 'content': [{'type': 'text', 'text': answer}], 'stopReason': 'stop'}
]}))
""")
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "pi" if name == "pi" else None)
    page = chrome_page
    start_picker(page, client, "agent")
    page.eval("view.overview.ready = false; clearSession()")
    page.wait_for("!view.session && !targetPicker.disabled && Boolean(targetPicker.querySelector('option[value=pi]'))")
    page.eval("""targetPicker.value = 'pi';
        targetPicker.dispatchEvent(new Event('change'));
        document.querySelector('.execution-picker input').value = 'fixture/model';
        setInput('first question'); grow(); $('composer').requestSubmit()""")
    page.wait_for("Boolean(document.querySelector('.task-reply textarea'))")
    assert not page.eval("dialog.open")
    page.eval("""const reply = document.querySelector('.task-reply textarea');
        reply.value = 'second question'; reply.dispatchEvent(new Event('input')); reply.form.requestSubmit()""")
    page.wait_for("document.querySelector('.task-card:last-child .workflow-output')?.textContent === 'second answer'")
    assert page.eval("document.querySelectorAll('.task-card').length === 2 && $('composer').checkVisibility()")
    assert page.eval("!document.querySelector('.task-card').open")
    page.eval("document.querySelector('.task-card:last-child .card-details').click()")
    page.wait_for("document.querySelector('.workflow-view .workflow-output')?.textContent === 'second answer'")
    page.eval("freehandTasks.close(); document.querySelector('.task-card:last-child .card-hide').click()")
    assert page.eval("document.querySelectorAll('.task-card').length === 1 && $('composer').checkVisibility()")
    assert not page.exceptions


def test_composer_model_and_workflow(client, chrome_page):
    from fakes import FakeResponses, say

    fake = FakeResponses([[say("Text reply")]])
    try:
        session.write_settings({"provider": "openai-responses", "api_base": fake.url + "/v1", "auth": "none",
                                "model": "gpt-test"})
        page = chrome_page
        session.set_trust(client.hub.cwd, False)
        start_picker(page, client, "model")
        page.eval("setInput('Only text'); grow(); $('composer').requestSubmit()")
        page.wait_for("document.querySelector('.workflow-output')?.textContent === 'Text reply'")
        assert fake.requests[0]["tools"] == []
        page.eval("const originalSession = view.session; clearSession()")
        page.wait_for("!view.session && !document.querySelector('.task-card')")
        page.eval("void openSession(originalSession)")
        page.wait_for("document.querySelector('.task-card .workflow-output')?.textContent === 'Text reply'")
        page.eval("""modePicker.value = 'workflow';
            modePicker.dispatchEvent(new Event('change'))""")
        page.wait_for("!targetPicker.disabled && Boolean(targetPicker.querySelector('option[value=task-division]'))")
        page.eval("""targetPicker.value = 'task-division'; targetPicker.dispatchEvent(new Event('change'));
            setInput('Plan my project'); grow(); $('composer').requestSubmit()""")
        page.wait_for("dialog.open && dialog.querySelector('textarea')?.value === 'Plan my project'")
        page.eval("[...dialog.querySelectorAll('button')].find(b => b.textContent === 'Run workflow').click()")
        page.wait_for("Boolean(document.querySelector('.workflow-approval button'))")
        assert page.eval("document.querySelectorAll('.task-card').length === 2 && $('composer').checkVisibility()")
        assert page.eval("document.querySelector('.task-card:last-child .workflow-progress').max > 1")
        page.eval("document.querySelector('.task-card:last-child .card-details').click()")
        page.wait_for("Boolean(document.querySelector('.workflow-view .workflow-approval button'))")
        page.eval("document.querySelector('.workflow-view .workflow-approval button:last-child').click()")
        page.wait_for("document.querySelector('.workflow-view [role=status]')?.textContent.includes('Rejected')")
        page.eval("freehandTasks.close()")
        page.wait_for("document.querySelector('.task-card:last-child')?.dataset.status === 'rejected'")
        assert not page.eval("Boolean(document.querySelector('.task-card:last-child .workflow-approval button'))")
        page.set_viewport(480, 720)
        assert page.eval("""(() => {
            const feed = document.querySelector('.task-feed');
            return feed.scrollWidth <= feed.clientWidth && feed.clientHeight > 0 && $('composer').checkVisibility();
        })()""")
        assert len(fake.requests) == 1
        assert not page.exceptions
    finally:
        fake.close()


def test_composer_inline_stop(client, chrome_page, monkeypatch, tmp_path):
    from freehand import workflows
    from test_workflows import fake_cli

    fake_cli(monkeypatch, tmp_path, """
import json, sys, time
sys.stdin.read()
print(json.dumps({'type': 'tool_execution_start', 'toolName': 'read'}), flush=True)
time.sleep(30)
""")
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "pi" if name == "pi" else None)
    page = chrome_page
    start_picker(page, client, "agent")
    page.eval("""targetPicker.value = 'pi'; targetPicker.dispatchEvent(new Event('change'));
        setInput('Stop early'); grow(); $('composer').requestSubmit()""")
    page.wait_for("document.querySelector('.task-card .workflow-tool')?.textContent.includes('read')")
    page.eval("document.querySelector('.task-card .workflow-actions button').click()")
    page.wait_for("document.querySelector('.task-card')?.dataset.status === 'stopped'")
    assert page.eval("$('composer').checkVisibility() && !document.querySelector('.task-card .task-reply')")
    assert not page.exceptions


def test_composer_native_reload_and_context(client, chrome_page, monkeypatch, tmp_path):
    from freehand import workflow_executors, workflows
    from test_workflows import fake_cli

    original = workflow_executors.cli_args
    fake_cli(monkeypatch, tmp_path, """
import json, sys
prompt = sys.stdin.read()
assert prompt in ('original', 'continue') and '--no-session' not in sys.argv
assert sys.argv[-2] == ('--session-id' if prompt == 'original' else '--session')
msg = dict(role='assistant', content=[dict(type='text', text=prompt + ' reply')], stopReason='stop')
print(json.dumps(dict(type='agent_end', messages=[msg])))
""")
    entry = workflow_executors.cli_args("pi", None)[0]
    monkeypatch.setattr(workflow_executors, "cli_args", lambda name, model: [entry, *original(name, model)])
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "pi" if name == "pi" else None)
    page = chrome_page
    start_picker(page, client, "agent")
    sid = page.eval("view.session")
    page.eval("""targetPicker.value = 'pi'; targetPicker.dispatchEvent(new Event('change'));
        document.querySelector('.execution-picker .native-session input').click();
        setInput('original'); grow(); $('composer').requestSubmit()""")
    page.wait_for("document.querySelector('.task-reply .native-session input')?.checked")
    page.call("Page.navigate", {"url": "about:blank"})
    page.wait_for("location.href === 'about:blank'")
    start(page, client, sid)
    page.wait_for("document.querySelector('.task-reply .native-session input')?.checked")
    page.eval("""const reply = document.querySelector('.task-reply textarea');
        reply.value = 'continue'; reply.dispatchEvent(new Event('input')); reply.form.requestSubmit()""")
    page.wait_for("document.querySelector('.task-card:last-child .workflow-output')?.textContent === 'continue reply'")
    page.eval("""const picker = document.querySelector('.execution-picker select');
        picker.value = 'workflow'; picker.dispatchEvent(new Event('change'));
        setInput('Analyze'); document.querySelector('.task-card:last-child .card-context').click()""")
    assert page.eval("input.value.trim()") == "Analyze\n\n> continue\n> \n> continue reply"
    assert not page.exceptions
    page.wait_for("""(async () => {
        const { cards } = await api('/api/task-cards?' + new URLSearchParams({
            cwd: view.state.project, source: view.session
        }));
        return cards.length === 2 && !cards[0].expanded && cards[1].expanded;
    })()""")
    page.eval("document.querySelector('.task-card:last-child .card-hide').click()")
    page.wait_for("""(async () => {
        const { cards } = await api('/api/task-cards?' + new URLSearchParams({
            cwd: view.state.project, source: view.session
        }));
        return cards.length === 1 && !cards[0].expanded;
    })()""")
    page.call("Page.navigate", {"url": "about:blank"})
    page.wait_for("location.href === 'about:blank'")
    start(page, client, sid)
    page.wait_for("document.querySelector('.task-card .workflow-output')?.textContent === 'original reply'")
    assert page.eval("document.querySelectorAll('.task-card').length === 1")
    assert not page.eval("document.querySelector('.task-card').open")
    assert not page.exceptions


def test_composer_project_edit_review(client, chrome_page, monkeypatch, tmp_path):
    from freehand import workflow_edits, workflows
    from test_workflows import fake_cli

    if not workflow_edits.SUPPORTED:
        pytest.skip("requires directory descriptors")
    file = client.hub.cwd / "example.txt"
    file.write_text("before")
    session.set_trust(client.hub.cwd, True)
    fake_cli(monkeypatch, tmp_path, """
import json, sys
assert 'JSON' in sys.stdin.read()
changes = [dict(path="example.txt", old="before", new="after")]
msg = dict(role="assistant", content=[dict(type="text", text=json.dumps(changes))], stopReason="stop")
print(json.dumps(dict(type="agent_end", messages=[msg])))
""")
    monkeypatch.setattr(workflows, "agent_binary", lambda name: "pi" if name == "pi" else None)
    page = chrome_page
    start_picker(page, client, "agent")
    page.eval("""targetPicker.value = 'pi'; targetPicker.dispatchEvent(new Event('change'));
        const access = document.querySelector('.edit-permission')""")
    assert page.eval("access.checkVisibility() && access.value === 'read'")
    page.eval("""access.value = 'propose'; access.dispatchEvent(new Event('change'));
        setInput('Edit example'); grow(); $('composer').requestSubmit()""")
    page.wait_for("Boolean(document.querySelector('.edit-preview'))")
    assert page.eval("access.value === 'read'")
    page.eval("document.querySelector('.edit-preview').click()")
    page.wait_for("document.querySelector('.edit-add')?.textContent.includes('after')")
    page.eval("document.querySelector('.edit-apply').click()")
    page.wait_for("dialog.open")
    page.eval("dialog.querySelector('.row button').click()")
    assert file.read_text() == "before"
    page.eval("document.querySelector('.edit-apply').click()")
    page.wait_for("dialog.open")
    page.eval("dialog.querySelector('.row .danger').click()")
    page.wait_for("document.querySelector('.edit-review').innerText.includes('Applied')")
    assert file.read_text() == "after"
    assert not page.exceptions
