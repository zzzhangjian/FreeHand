"""Versioned built-in workflow templates and structural checks for draft plans."""
from __future__ import annotations

from copy import deepcopy

from freehand.workflow_executors import TaskError


def node(key: str, role: str, role_zh: str, parent: str | None, *dependencies: str) -> dict:
    return {"id": key, "role": role, "role_zh": role_zh, "parent": parent,
            "dependencies": list(dependencies), "required": True}


BUILT_INS = {
    ("code-review", 1): {
        "name": "Multi-angle code review", "name_zh": "多角度代码审查", "max_depth": 2,
        "example": "Review the current changes and cite evidence for each finding.",
        "example_zh": "审查当前改动，为每项发现提供证据。",
        "nodes": [
            node("lead", "Review lead", "审查负责人", None, "correctness", "coverage"),
            node("correctness", "Correctness reviewer", "正确性审查", "lead"),
            node("coverage", "Test coverage reviewer", "测试覆盖审查", "lead"),
        ],
    },
    ("task-division", 1): {
        "name": "General task division", "name_zh": "通用任务分工", "max_depth": 2,
        "example": "Break the goal into two independent work items and combine the results.",
        "example_zh": "拆出两个独立子任务并汇总结果。",
        "nodes": [
            node("lead", "Coordinator", "统筹", None, "first", "second"),
            node("first", "First contributor", "执行者一", "lead"),
            node("second", "Second contributor", "执行者二", "lead"),
        ],
    },
    ("feature-delivery", 1): {
        "name": "Feature delivery", "name_zh": "功能交付", "max_depth": 3,
        "example": "Deliver a change with test evidence and an independent review.",
        "example_zh": "交付功能改动、测试证据和独立审查结论。",
        "nodes": [
            node("lead", "Delivery lead", "交付负责人", None, "review"),
            node("requirements", "Requirements analyst", "需求分析", "lead"),
            node("build", "Implementation lead", "实现负责人", "lead", "test"),
            node("implement", "Developer", "开发", "build", "requirements"),
            node("test", "Test owner", "测试", "build", "implement"),
            node("review", "Independent reviewer", "独立审查", "lead", "build"),
        ],
    },
    ("draft-review", 1): {
        "name": "Draft and review", "name_zh": "生成与评审", "max_depth": 2,
        "example": "Draft a document and check the revision against the review feedback.",
        "example_zh": "起草文档，并核对修订版是否落实评审反馈。",
        "nodes": [
            node("lead", "Editorial lead", "编辑负责人", None, "verify"),
            node("draft", "Author", "起草", "lead"),
            node("review", "Independent reviewer", "独立评审", "lead", "draft"),
            node("revise", "Reviser", "修订", "lead", "review"),
            node("verify", "Verifier", "复核", "lead", "revise"),
        ],
    },
}


def catalog() -> list[dict]:
    return [deepcopy({"id": key, "version": version, **template}) for (key, version), template in BUILT_INS.items()]


def validate_plan(nodes: list[dict], max_depth: int, *, required: set[str]) -> None:
    indexed = {item["id"]: item for item in nodes}
    if len(indexed) != len(nodes) or not required <= {item["id"] for item in nodes if item["required"]}:
        raise TaskError("The plan has duplicate nodes or is missing a required node.")
    if sum(item["parent"] is None for item in nodes) != 1:
        raise TaskError("The plan must have exactly one root node.")
    for item in nodes:
        if item["parent"] is not None and item["parent"] not in indexed:
            raise TaskError("The plan references a missing parent.")
        if any(key not in indexed for key in item["dependencies"]):
            raise TaskError("The plan references a missing dependency.")

    def visit(key: str, edges, depths: dict[str, int], path: set[str], problem: str) -> int:
        if key in path:
            raise TaskError(problem)
        if key not in depths:
            path.add(key)
            depths[key] = 1 + max((visit(k, edges, depths, path, problem) for k in edges(indexed[key])), default=0)
            path.remove(key)
        return depths[key]

    def parents(item):
        return [item["parent"]] if item["parent"] is not None else []

    hierarchy, order = {}, {}
    for key in indexed:
        if visit(key, parents, hierarchy, set(), "The plan contains a parent cycle.") > max_depth:
            raise TaskError("The plan exceeds its maximum depth.")
        visit(key, lambda item: item["dependencies"], order, set(), "The plan contains a dependency cycle.")


def bind(body: dict) -> dict:
    key, version = body.get("template"), body.get("version")
    if not isinstance(key, str) or type(version) is not int:
        raise TaskError("Choose a valid workflow template.")
    template = BUILT_INS.get((key, version))
    if template is None:
        raise TaskError("This template version is unavailable.", 404)
    goal, materials = body.get("goal", ""), body.get("materials", "")
    if not isinstance(goal, str) or not isinstance(materials, str) or len(goal) + len(materials) > 32_000:
        raise TaskError("The goal and materials must be text and fit within 32000 characters.")
    plan = deepcopy({"id": key, "version": version, **template})
    required = {item["id"] for item in template["nodes"] if item["required"]}
    validate_plan(plan["nodes"], plan["max_depth"], required=required)
    plan["inputs"] = {"goal": goal, "materials": materials}
    return plan
