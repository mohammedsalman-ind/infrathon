"""Classify each live tool with HTTP evidence from Synapse artifacts."""

import ast
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any


_HTTP_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"})
_REQUEST_HELPERS = {"request", "_request", "call_api", "_call_api", "_api_request", "http_request"}
_HTTP_RECEIVERS = {"requests", "httpx", "client", "session"}


@dataclass(frozen=True)
class Classification:
    access: str
    evidence: str
    warning: str | None = None


def _literal_method(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        value = node.value.upper()
        if value in _HTTP_METHODS:
            return value
    return None


def _http_call(node: ast.Call) -> str | None:
    target = node.func
    if isinstance(target, ast.Attribute):
        name = target.attr
        method = name.upper()
        is_http = isinstance(target.value, ast.Name) and target.value.id in _HTTP_RECEIVERS
        if is_http and method in _HTTP_METHODS and name == name.lower():
            return method
        if not is_http:
            return None
    elif isinstance(target, ast.Name):
        name = target.id
    else:
        return None
    if name in _REQUEST_HELPERS:
        for keyword in node.keywords:
            if keyword.arg == "method":
                return _literal_method(keyword.value)
        if node.args:
            return _literal_method(node.args[0])
    return None


def source_methods(path: Path) -> dict[str, set[str]]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, SyntaxError, UnicodeError):
        return {}
    methods = {}
    for function in tree.body:
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        verbs = {
            method for node in ast.walk(function)
            if isinstance(node, ast.Call) and (method := _http_call(node))
        }
        if verbs:
            methods[function.name] = verbs
    return methods


def _cache_records(value: Any, method: str | None = None):
    if isinstance(value, list):
        for child in value:
            yield from _cache_records(child, method)
    elif isinstance(value, dict):
        raw_method = value.get("method") or value.get("httpMethod") or value.get("http_method") or value.get("verb")
        if isinstance(raw_method, str) and raw_method.upper() in _HTTP_METHODS:
            method = raw_method.upper()
        name = next(
            (value[key] for key in (
                "handler", "handler_name", "handlerName", "function", "function_name", "functionName",
                "suggested_tool_name", "handler_qualname", "operationId", "operation_id",
                "toolName", "tool_name", "name",
            ) if isinstance(value.get(key), str)),
            None,
        )
        if name and method:
            yield name, method
        for key, child in value.items():
            match = re.match(r"^([A-Za-z]+)(?:\s+/.*)?$", key)
            keyed_method = match.group(1).upper() if match else ""
            yield from _cache_records(child, keyed_method if keyed_method in _HTTP_METHODS else None)


def cache_methods(path: Path) -> dict[str, set[str]]:
    try:
        content = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    methods: dict[str, set[str]] = {}
    for name, method in _cache_records(content):
        methods.setdefault(name, set()).add(method)
    return methods


def classify(name: str, source: set[str] | None = None, cache: set[str] | None = None) -> Classification:
    source = source or set()
    cache = cache or set()
    methods = source | cache
    read_name = name.startswith(("list_", "get_"))
    evidence = ", ".join(sorted(methods)) if methods else "tool name fallback"
    if len(methods) > 1:
        return Classification("write", evidence, f"{name}: conflicting HTTP evidence ({evidence}).")
    if methods:
        is_read = methods == {"GET"}
        if is_read != read_name:
            return Classification("write", evidence, f"{name}: HTTP evidence ({evidence}) differs from the tool name.")
        return Classification("read" if is_read else "write", evidence)
    return Classification("read" if read_name else "write", evidence)
