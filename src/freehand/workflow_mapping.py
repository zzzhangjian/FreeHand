"""Bounded data selection and predicate evaluation for designer nodes."""
from __future__ import annotations

import ast
import json
import keyword
import math
import operator
import re

from freehand.workflow_executors import OUTPUT_LIMIT, TaskError

COMPARISONS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Gt: operator.gt, ast.GtE: operator.ge,
               ast.Lt: operator.lt, ast.LtE: operator.le,
               ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}
LITERALS = {"true": True, "false": False, "null": None}


def predicate(text, names):
    if not isinstance(text, str) or not 0 < len(text) <= 512 or not text.isprintable():
        raise TaskError("Enter an expression of 1–512 characters.")
    try:
        root = ast.parse(text.strip(), mode="eval").body
    except (SyntaxError, ValueError, RecursionError):
        raise TaskError("Invalid condition syntax.") from None
    if sum(1 for _ in ast.walk(root)) > 100:
        raise TaskError("Condition is too complex.")
    if not (isinstance(root, (ast.Name, ast.Compare, ast.BoolOp))
            or isinstance(root, ast.Constant) and type(root.value) is bool
            or isinstance(root, ast.UnaryOp) and isinstance(root.op, ast.Not)):
        raise TaskError("Condition must return a boolean.")
    for part in ast.walk(root):
        if isinstance(part, ast.Name):
            if part.id not in names and part.id not in LITERALS:
                raise TaskError("Unknown condition variable: " + part.id)
        elif isinstance(part, ast.Constant):
            if not isinstance(part.value, (str, int, float, type(None))):
                raise TaskError("Invalid condition literal.")
            if isinstance(part.value, float) and not math.isfinite(part.value):
                raise TaskError("Invalid numeric literal.")
        elif not isinstance(part, (ast.Load, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
                                   ast.Compare, ast.List, *COMPARISONS)):
            raise TaskError("Only comparisons, membership and boolean conditions are supported.")
    return root


def evaluate(text, values):
    def boolean(value):
        if type(value) is not bool:
            raise TaskError("Condition must return a boolean.")
        return value

    def visit(node):
        if isinstance(node, ast.Name):
            return values.get(node.id, LITERALS.get(node.id))
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.List):
            return [visit(item) for item in node.elts]
        if isinstance(node, ast.UnaryOp):
            value = visit(node.operand)
            if isinstance(node.op, ast.Not):
                return not boolean(value)
            if type(value) not in (float, int):
                raise TaskError("Expected a number.")
            return -value
        if isinstance(node, ast.BoolOp):
            test = all if isinstance(node.op, ast.And) else any
            return test(boolean(visit(part)) for part in node.values)
        left = visit(node.left)
        for op, other in zip(node.ops, node.comparators):
            right = visit(other)
            if isinstance(left, bool) != isinstance(right, bool) and not isinstance(op, (ast.In, ast.NotIn)):
                raise TaskError("Cannot compare a boolean to a non-boolean.")
            if not COMPARISONS[type(op)](left, right):
                return False
            left = right
        return True

    try:
        return boolean(visit(predicate(text, values)))
    except (TypeError, RecursionError):
        raise TaskError("Incompatible condition operands.") from None


def validate(node):
    for side in ("inputs", "outputs"):
        if side not in node:
            continue
        fields = node[side]
        if node.get("kind") and (side == "outputs" or "expression" not in node):
            raise TaskError("This control node does not support that mapping.")
        if not isinstance(fields, dict) or not 1 <= len(fields) <= 12:
            raise TaskError("Use 1–12 named fields per mapping.")
        sources = {"output"} if side == "outputs" else {"goal", "materials", *node["dependencies"]}
        for alias, path in fields.items():
            if (not re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,47}", alias) or keyword.iskeyword(alias)
                    or alias in LITERALS):
                raise TaskError("Invalid mapping name.")
            if (not isinstance(path, str) or len(path) > 256 or path.split(".")[0] not in sources
                    or not re.fullmatch(r"[\w-]+(?:\.[\w-]+){0,12}", path)):
                raise TaskError("Select a valid source and JSON field path.")
    if "expression" in node:
        predicate(node["expression"], node.get("inputs", {}))


def select(fields, sources):
    values = {}
    for alias, path in fields.items():
        source, *parts = path.split(".")
        try:
            value = sources[source]
            if parts:
                value = json.loads(value)
            for field in parts:
                if isinstance(value, list) and field.isdecimal():
                    value = value[int(field)]
                elif isinstance(value, dict):
                    value = value[field]
                else:
                    raise KeyError
            values[alias] = value
        except (ValueError, TypeError, KeyError, IndexError, RecursionError):
            raise TaskError(f"Cannot map {alias} from {path}. Check the JSON and field path.") from None
    try:
        encoded = json.dumps(values, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, RecursionError):
        raise TaskError("Invalid JSON mapping result.") from None
    if len(encoded) > OUTPUT_LIMIT:
        raise TaskError("Mapped data exceeds the workflow output limit.")
    return values
