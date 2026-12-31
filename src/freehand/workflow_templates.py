"""Versioned built-in workflow templates and structural checks for draft plans."""
from __future__ import annotations

from copy import deepcopy
import re

from freehand import workflow_mapping
from freehand.workflow_executors import TaskError


def node(key: str, role: str, role_zh: str, parent: str | None, *dependencies: str) -> dict:
    return {"id": key, "role": role, "role_zh": role_zh, "parent": parent,
            "dependencies": list(dependencies), "required": True}


BUILT_INS = {
    ("code-review", 1): {
        "keywords_zh": ["审查", "审阅", "代码评审"],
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
        "keywords_zh": ["实现", "新增", "开发", "添加", "导出"],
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
        "keywords_zh": ["起草", "撰写", "润色", "写稿"],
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
    ("bug-fix", 1): {
        "keywords_zh": ["排查", "修复", "故障", "崩溃", "报错"],
        "name": "Troubleshoot and fix", "name_zh": "故障排查与修复", "max_depth": 2,
        "example": "Reproduce a defect, compare causes and check the same case after a minimal patch.",
        "example_zh": "复现故障，交叉验证原因，应用最小补丁后复测同一用例。",
        "nodes": [
            node("lead", "Incident lead", "排障负责人", None, "test"),
            node("reproduce", "Reproduction", "复现", "lead"),
            node("cause", "Root cause", "根因分析", "lead", "reproduce"),
            node("alternative", "Alternative hypothesis", "替代假设验证", "lead", "reproduce"),
            node("implement", "Minimal patch", "最小修复", "lead", "cause", "alternative"),
            node("test", "Regression check", "回归验证", "lead", "implement"),
        ],
    },
    ("research", 1): {
        "keywords_zh": ["调研", "核验", "查证"],
        "name": "Research and verification", "name_zh": "调研与核验", "max_depth": 2,
        "example": "Research two subtopics and cross-check sources, conflicts and gaps.",
        "example_zh": "并行调研两个子题，核对来源、冲突与证据缺口。",
        "nodes": [
            node("lead", "Research lead", "调研负责人", None, "verify"),
            node("topic_a", "Topic A", "子题甲", "lead"),
            node("topic_b", "Topic B", "子题乙", "lead"),
            node("verify", "Source verification", "来源核验", "lead", "topic_a", "topic_b"),
        ],
    },
    ("debate", 1): {
        "keywords_zh": ["权衡", "取舍", "对比", "辩论", "选型"],
        "name": "Compare proposals", "name_zh": "多方案辩论", "max_depth": 2,
        "example": "Develop competing proposals, challenge both and recommend one against shared criteria.",
        "example_zh": "独立提出方案，交叉质疑，按统一标准给出取舍建议。",
        "nodes": [
            node("lead", "Moderator", "裁决", None, "challenge_a", "challenge_b"),
            node("a", "Proposal A", "方案甲", "lead"),
            node("b", "Proposal B", "方案乙", "lead"),
            node("challenge_a", "Challenge A", "质疑甲", "lead", "a", "b"),
            node("challenge_b", "Challenge B", "质疑乙", "lead", "a", "b"),
        ],
    },
    ("batch", 1): {
        "keywords_zh": ["批量", "逐行", "每一行"],
        "name": "Batch processing", "name_zh": "批量处理与汇总", "max_depth": 2,
        "example": "Enter one item per line in Materials (2–100 items). Results retain input order.",
        "example_zh": "材料中每行输入一项（2–100 项），并行处理后按原顺序汇总。",
        "nodes": [
            node("lead", "Batch coordinator", "批量汇总", None, "odd", "even"),
            node("odd", "Odd items", "奇数项", "lead"),
            node("even", "Even items", "偶数项", "lead"),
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


def extend_tree(plan, tree):
    """Only additive changes can be made to a built-in graph's required steps."""
    if not isinstance(tree, dict) or set(tree) != {"added", "dependencies"}:
        raise TaskError("Invalid task tree.")
    added, edges = tree["added"], tree["dependencies"]
    nodes = plan["nodes"]
    if not isinstance(added, list) or len(nodes) + len(added) > 8 or not isinstance(edges, dict):
        raise TaskError("Invalid dependencies or too many nodes.")
    indexed = {item["id"]: item for item in nodes}
    for item in nodes:
        item["base_dependencies"] = item["dependencies"].copy()
    for item in added:
        if not isinstance(item, dict) or not {"id", "role", "parent"} <= item.keys():
            raise TaskError("Invalid custom node.")
        key, role, parent = item["id"], item["role"], item["parent"]
        if (not isinstance(key, str) or not re.fullmatch(r"extra[1-8]", key) or key in indexed
                or not isinstance(parent, str) or not isinstance(role, str) or not role.strip()
                or len(role) > 200 or not role.isprintable()):
            raise TaskError("Invalid custom node ID, parent or role.")
        extra = {k: v for k, v in item.items() if k not in ("id", "role", "parent")}
        mappings = {k: extra.pop(k) for k in ("inputs", "outputs") if k in extra}
        if extra:
            if extra.get("kind") == "condition":
                if set(extra) not in ({"kind", "contains"}, {"kind", "expression"}):
                    raise TaskError("Select one condition mode.")
                if "contains" in extra:
                    text = extra["contains"]
                    if not isinstance(text, str) or not text.strip() or len(text) > 200 or not text.isprintable():
                        raise TaskError("Enter a condition of 1–200 printable characters.")
            elif set(extra) == {"gate", "when"}:
                if not isinstance(extra["gate"], str) or type(extra["when"]) is not bool:
                    raise TaskError("Invalid conditional branch.")
            elif extra != {"kind": "join"}:
                raise TaskError("Invalid control node.")
            if parent != "lead":
                raise TaskError("Control nodes and conditional branches must belong to the lead.")
        indexed[key] = {**node(key, role, role, parent), "custom": True, **extra, **mappings}
    for item in added:
        if item["parent"] not in indexed:
            raise TaskError("The plan references a missing parent.")
        parent = indexed[item["parent"]]
        if parent.get("kind") or "gate" in parent:
            raise TaskError("Control nodes and conditional branches cannot own subtasks.")
        parent["dependencies"].append(item["id"])
        if "gate" in item:
            if indexed.get(item["gate"], {}).get("kind") != "condition":
                raise TaskError("Invalid condition reference.")
            indexed[item["id"]]["dependencies"].append(item["gate"])
    for key, deps in edges.items():
        if (key not in indexed or not isinstance(deps, list) or len(deps) > 8
                or any(not isinstance(dep, str) or dep not in indexed for dep in deps)):
            raise TaskError("Invalid dependency reference.")
        current = indexed[key]["dependencies"]
        indexed[key]["dependencies"] = list(dict.fromkeys(current + deps))
    for item in indexed.values():
        workflow_mapping.validate(item)
        if item.get("kind") == "join" and len(item["dependencies"]) < 2:
            raise TaskError("A join needs at least two distinct inputs.")
        if item.get("kind") == "condition":
            choices = {branch["when"] for branch in added if branch.get("gate") == item["id"]}
            if choices != {True, False}:
                raise TaskError("A condition requires both outcomes.")
    validate_plan(list(indexed.values()), 3, required=set(indexed))
    ordered = []

    def walk(parent, depth):
        for item in indexed.values():
            if item["parent"] == parent:
                ordered.append(item)
                plan["max_depth"] = max(plan["max_depth"], depth)
                walk(item["id"], depth + 1)

    walk(None, 1)
    plan.update(nodes=ordered, tree=deepcopy(tree))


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
    if "tree" in body:
        extend_tree(plan, body["tree"])
    plan["inputs"] = {"goal": goal, "materials": materials}
    return plan
