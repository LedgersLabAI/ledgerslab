"""Every way an agent starts or changes something is listed in
docs/agent-entry-points.md, with the gate that covers it (#297)."""
import ast
import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/agent-entry-points.md"
VERBS = {"POST", "PUT", "PATCH", "DELETE"}
SENDERS = {"transport", "_transport", "_call", "urlopen"}      # a request, whatever its method
FILES = {"write_text", "write_bytes", "unlink", "rmtree", "mkdir", "makedirs", "rename", "symlink", "symlink_to",
         "rmdir", "copytree", "copyfile", "copy2", "extractall", "chmod", "touch"}
OS_PROCESS = {"system", "popen", "kill", "killpg", "fork", "forkpty"}


def effects(call: ast.Call, process_names=frozenset()) -> set[str]:
    """What one call can change, as far as its text shows."""
    name = ast.unparse(call.func)
    last = name.rsplit(".", 1)[-1]
    values = [*call.args, *(k.value for k in call.keywords)]
    words = {n.value for v in values for n in ([v, *v.elts] if isinstance(v, (ast.List, ast.Tuple)) else [v])
             if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    first = values[0].value if values and isinstance(values[0], ast.Constant) else None
    found = set()
    if words & VERBS or last in {"Request", *SENDERS} and first not in ("GET", "HEAD") or (
            last == "write" and len(call.args) > 1 and first not in ("GET", "HEAD")):
        # An agent's own checkout has a write(path, text) of its own.
        found.add("file" if last == "write" and re.search(r"(^|\.)ws\.write$", name) else "request")
    if (name.startswith("subprocess.") or name in process_names
            or name.startswith("os.") and (last in OS_PROCESS or last.startswith(("exec", "spawn", "posix_spawn")))):
        found.add("process")
    if "push" in words:
        found.add("push")
    if last in FILES or name in ("os.remove", "os.replace", "shutil.move", "shutil.copy") or _opens_to_write(call, name):
        found.add("file")
    if last == "connect" and name.split(".")[0] in ("sqlite3", "psycopg", "psycopg2"):
        found.add("database")
    return found


def _opens_to_write(call, name):
    if name not in ("open", "os.fdopen", "io.open") and not name.endswith(".open"):
        return False
    at = 0 if name.endswith(".open") and name != "io.open" else 1
    mode = next((k.value for k in call.keywords if k.arg == "mode"), call.args[at] if len(call.args) > at else None)
    if mode is None:
        return False
    return not isinstance(mode, ast.Constant) or bool(set(str(mode.value)) & set("wax+")) and len(str(mode.value)) < 4


def scan(source: str, file: str) -> dict:
    """{(file, function): Counter of effects} for one module."""
    found, tree = {}, ast.parse(source)
    process_names = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                     and n.module in ("subprocess", "os") for a in n.names
                     if n.module == "subprocess" or a.name in OS_PROCESS or a.name.startswith("exec")}
    for n in ast.walk(tree):            # def build(run=subprocess.run): calling run starts a process
        if isinstance(n, ast.arguments):
            named = [*zip(n.args[len(n.args) - len(n.defaults):], n.defaults), *zip(n.kwonlyargs, n.kw_defaults)]
            process_names |= {a.arg for a, d in named if d and ast.unparse(d).startswith("subprocess.")}

    def walk(node, scope):
        for child in ast.iter_child_nodes(node):
            inner = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            if isinstance(child, ast.Call):
                for kind in effects(child, process_names):
                    found.setdefault((file, ".".join(scope) or "(module)"), Counter())[kind] += 1
            walk(child, [*scope, child.name] if inner else scope)
    walk(tree, [])
    return found


def in_code() -> dict:
    out = {}
    for path in sorted((ROOT / "runtime").rglob("*.py")):
        out |= scan(path.read_text(), path.relative_to(ROOT / "runtime").as_posix())
    return out


def commands() -> set[str]:
    """Every command of python -m runtime, and every other module that runs by itself."""
    tree, at, out = ast.parse((ROOT / "runtime/__main__.py").read_text()), {}, set()
    loops = {id(c): [e.elts[0].value for e in n.iter.elts if isinstance(e, ast.Tuple)] for n in ast.walk(tree)
             if isinstance(n, ast.For) and isinstance(n.iter, ast.Tuple) for c in ast.walk(n)}
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr in ("add_parser", "add_subparsers")]
    target = {id(n.value): n.targets[0].id for n in ast.walk(tree)
              if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
    for call in sorted(calls, key=lambda c: c.lineno):
        above = at.get(ast.unparse(call.func.value), "")
        names = [""] if call.func.attr == "add_subparsers" else (
            [call.args[0].value] if isinstance(call.args[0], ast.Constant) else loops[id(call)])
        for name in names:
            full = f"{above} {name}".strip()
            if name:
                out.add(full)
            if id(call) in target:
                at[target[id(call)]] = full
    for path in (ROOT / "runtime").rglob("*.py"):
        if path.stem != "__main__" and "tower_assets" not in path.parts and re.search(r"^if __name__ ==", path.read_text(), re.M):
            out.add(".".join(path.relative_to(ROOT).with_suffix("").parts))
    return out


def posts() -> set[str]:
    """Every address the dashboard server takes a POST on."""
    tree = ast.parse((ROOT / "runtime/tower.py").read_text())
    found = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
             and n.name in ("_post", "_jarvis_post", "_team_api", "_workspace_api", "_login")]
    return {n.value for f in found for n in ast.walk(f) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and re.fullmatch(r"/(api/[a-z/-]+[a-z]|log(in|out))", n.value)}


def listed(heading: str) -> dict[str, list[str]]:
    """{first cell: the other cells} of the table under a heading of the document."""
    part = DOC.read_text().split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    rows = [[c.strip() for c in line.strip("|").split("|")] for line in part.splitlines() if line.startswith("| `")]
    out = {row[0]: row[1:] for row in rows}
    assert len(out) == len(rows), "a row is listed twice"
    return out


def test_every_place_that_changes_something_is_listed():
    code = {f"`{file}` `{where}`": ", ".join(f"{k} {n}" for k, n in sorted(kinds.items()))
            for (file, where), kinds in in_code().items()}
    table = {place: cells[0] for place, cells in listed("What the code can change").items()}
    assert table == code, ("docs/agent-entry-points.md must list every place in runtime/ that changes something. "
                           "Add or correct its row, with the gate that covers it.")


def test_every_way_to_start_is_listed():
    assert set(listed("Workflows")) == {f"`{p.name}`" for p in (ROOT / ".github/workflows").glob("*.y*ml")}
    assert set(listed("Commands")) == {f"`{c}`" for c in commands()}
    assert set(listed("Dashboard addresses")) == {f"`{a}`" for a in posts()}


def test_every_row_names_a_gate_that_is_explained():
    gates = set(listed("Gates"))
    used = set()
    for heading in ("Workflows", "Commands", "Dashboard addresses", "What the code can change"):
        for place, cells in listed(heading).items():
            named = {f"`{g.strip('` ')}`" for g in cells[-1].split(",")}
            assert named <= gates, f"{place} names an unknown gate"
            used |= named
    assert used == gates


@pytest.mark.parametrize("line, kind", [
    ('gh.write("POST", "/pulls", {})', "request"),
    ('client.write(method, path, body)', "request"),
    ('self.transport(method, url, headers, body, 30)', "request"),
    ('requests.request(url=u, method="DELETE")', "request"),
    ('subprocess.Popen(["x"])', "process"),
    ('sh(["docker", "build"])', "process"),
    ('os.execv(a, b)', "process"),
    ('ws._git("push", "origin", "b")', "push"),
    ('open(path, "w")', "file"),
    ('path.open(mode="a")', "file"),
    ('shutil.rmtree(folder)', "file"),
    ('sqlite3.connect(path)', "database"),
])
def test_a_new_write_is_found(line, kind):
    found = scan(f"from subprocess import run as sh\ndef new():\n    {line}\n", "new.py")
    assert found == {("new.py", "new"): {kind: 1}}


def test_reading_is_not_counted():
    assert scan('def f():\n    open(p)\n    open(p, "rb")\n    gh.get("/pulls")\n'
                '    self._call("GET", u)\n    out.write(text)\n', "x.py") == {}


def test_what_the_scan_misses_is_what_the_document_says():
    """Each of these is named under "What this can't see"."""
    for line in ('getattr(subprocess, name)(args)', 'send = gh.write\n    send("post", path)',
                 'eval(text)', 'db.execute("DELETE FROM t")'):
        assert scan(f"def f():\n    {line}\n", "x.py") == {}, line
