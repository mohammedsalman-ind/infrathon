"""Apply ExitGuard's contract fixes to the output of Synapse local Auto."""

import ast
from copy import deepcopy

from scripts.workflow import PROJECTS


def _function_args(route: ast.FunctionDef, method: str, module: ast.Module) -> ast.arguments:
    if method == "GET":
        return deepcopy(route.args)
    model_name = route.args.args[0].annotation
    if not isinstance(model_name, ast.Name):
        raise ValueError("Expected a Pydantic request model for the ticket endpoint.")
    model = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == model_name.id)
    fields = [node for node in model.body if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)]
    args = ast.parse("def f(): pass").body[0].args
    for field in fields:
        args.args.append(ast.arg(arg=field.target.id, annotation=deepcopy(field.annotation)))
        default = field.value
        if isinstance(default, ast.Call) and isinstance(default.func, ast.Name) and default.func.id == "Field":
            default = default.args[0] if default.args else next(
                (kw.value for kw in default.keywords if kw.arg == "default"), None,
            )
        if default is not None:
            args.defaults.append(deepcopy(default))
        elif args.defaults:
            raise ValueError("Expected required request fields to precede optional fields.")
    return args


def _route_path(tool: ast.FunctionDef) -> str:
    url = next(
        (statement.value for statement in tool.body if isinstance(statement, ast.Assign)
         and any(isinstance(target, ast.Name) and target.id == "url" for target in statement.targets)),
        None,
    )
    if not isinstance(url, ast.JoinedStr) or "ENDPOINT_BASE_URL" not in ast.unparse(url.values[0]):
        raise ValueError(f"Unrecognized Synapse URL in {tool.name}.")
    return "".join(part.value if isinstance(part, ast.Constant) else "{" + ast.unparse(part.value) + "}"
                   for part in url.values[1:])


def _request_call(tool: ast.FunctionDef) -> ast.Call:
    calls = [node for node in ast.walk(tool) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
             and node.func.value.id == "requests"]
    if len(calls) != 1 or calls[0].func.attr not in {"get", "post"}:
        raise ValueError(f"Expected one GET or POST request in the Synapse tool {tool.name}.")
    return calls[0]


def _tool_decorator(node: ast.AST) -> ast.Call | None:
    if isinstance(node, ast.FunctionDef):
        return next((dec for dec in node.decorator_list if isinstance(dec, ast.Call)
                     and ast.unparse(dec.func) == "mcp.tool"), None)
    return None


def prepare_generated(source: str, project: str, endpoints: dict[str, str]) -> str:
    """Validate selected routes and repair request filters, body fields, and FastMCP output typing."""
    original = ast.parse(source)
    service = ast.parse((PROJECTS[project] / "main.py").read_text(encoding="utf-8"))
    routes = {node.name: node for node in service.body if isinstance(node, ast.FunctionDef)}
    seen = set()
    for tool in original.body:
        decorator = _tool_decorator(tool)
        if decorator is None:
            continue
        request = _request_call(tool)
        method = request.func.attr.upper()
        path = _route_path(tool)
        endpoint = f"{method} {path}"
        if endpoint not in endpoints or endpoint in seen:
            raise ValueError(f"Unexpected or repeated Synapse endpoint {endpoint}.")
        seen.add(endpoint)
        name = endpoints[endpoint]
        route = routes[name]
        tool.name = name
        description = ast.get_docstring(route)
        decorator.keywords = [kw for kw in decorator.keywords if kw.arg != "name"
                              and (not description or kw.arg != "description")]
        decorator.keywords.insert(0, ast.keyword(arg="name", value=ast.Constant(name)))
        if description:
            decorator.keywords.append(ast.keyword(arg="description", value=ast.Constant(description)))
        tool.args = _function_args(route, method, service)
        tool.returns = ast.Name(id="Any", ctx=ast.Load())

        request.keywords = [kw for kw in request.keywords if kw.arg not in {"params", "json", "timeout"}]
        fields = [arg.arg for arg in tool.args.args if "{" + arg.arg + "}" not in path]
        if fields:
            values = ast.Dict(keys=[ast.Constant(field) for field in fields],
                              values=[ast.Name(id=field, ctx=ast.Load()) for field in fields])
            request.keywords.append(ast.keyword(arg="params" if method == "GET" else "json", value=values))
        request.keywords.append(ast.keyword(arg="timeout", value=ast.Constant(15)))
        tool.body = [statement for statement in tool.body if not (
            isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "payload"
                                                      for target in statement.targets)
        )]

    if seen != set(endpoints):
        raise ValueError(f"Synapse omitted selected endpoints {sorted(set(endpoints) - seen)}.")
    typing_import = next(node for node in original.body if isinstance(node, ast.ImportFrom) and node.module == "typing")
    if not any(alias.name == "Literal" for alias in typing_import.names):
        typing_import.names.append(ast.alias(name="Literal"))
    return ast.unparse(ast.fix_missing_locations(original)) + "\n"
