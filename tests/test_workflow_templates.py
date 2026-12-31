"""M2 draft plans are bound to a saved template version and validated without running agents."""
import pytest

from freehand import workflow_templates
from freehand.workflow_executors import TaskError
import test_server
from test_workflows import goal

client = test_server.client


def test_templates_bind_inputs_without_creating_a_task(client):
    status, data = client.request("/api/workflow-templates")
    assert status == 200
    templates = data["templates"]
    assert len(templates) == 4
    for template in templates:
        body = {"template": template["id"], "version": template["version"],
                "goal": "Review the sample", "materials": "Selected excerpt", "nodes": []}
        status, plan = client.request("/api/workflow-templates/plan", body)
        assert status == 200
        assert plan["nodes"] == template["nodes"]
        assert plan["inputs"] == {"goal": "Review the sample", "materials": "Selected excerpt"}
        assert client.request("/api/tasks", goal(template=template["id"]))[0] == 409
    assert client.request("/api/workflow-templates/plan", {"template": "code-review", "version": 2})[0] == 404
    assert client.request("/api/workflow-templates/plan", body, token=False)[0] == 403
    assert client.request("/api/tasks?all=1")[1]["items"] == []
    assert not client.request("/api/ping")[1]["busy"]


@pytest.mark.parametrize("problem", ["depth", "parent cycle", "dependency cycle", "missing parent",
                                     "missing dependency", "required node", "exactly one root"])
def test_invalid_plan_is_rejected(problem):
    template = workflow_templates.catalog()[0]
    nodes, depth = template["nodes"], template["max_depth"]
    required = {node["id"] for node in nodes}
    if problem == "depth":
        depth = 1
    elif problem == "parent cycle":
        nodes[1]["parent"], nodes[2]["parent"] = nodes[2]["id"], nodes[1]["id"]
    elif problem == "dependency cycle":
        nodes[1]["dependencies"] = [nodes[0]["id"]]
    elif problem == "missing parent":
        nodes[1]["parent"] = "missing"
    elif problem == "missing dependency":
        nodes[1]["dependencies"] = ["missing"]
    elif problem == "required node":
        nodes[1]["required"] = False
    elif problem == "exactly one root":
        nodes[1]["parent"] = None
    with pytest.raises(TaskError, match=problem):
        workflow_templates.validate_plan(nodes, depth, required=required)
