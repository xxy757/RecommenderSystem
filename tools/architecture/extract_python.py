"""Python AST extractor: imports, public contracts and write sites."""
from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


SCHEMA_ROOTS = {"BaseModel"}
HTTP_METHODS = {"get", "post", "put", "delete", "patch"}


def _norm(text: str) -> str:
    text = re.sub(r"\s+", " ", text.strip())
    return re.sub(r"\s*([<>,\[\]|])\s*", r"\1", text)


def _base_names(node: ast.ClassDef) -> List[str]:
    out: List[str] = []
    for b in node.bases:
        if isinstance(b, ast.Name):
            out.append(b.id)
        elif isinstance(b, ast.Attribute):
            out.append(b.attr)
        elif isinstance(b, ast.Subscript):
            out.append(ast.unparse(b.value))
    return out


def _call_name(node: ast.Call) -> str:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        left = _dotted(node.value)
        return f"{left}.{node.attr}" if left else node.attr
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    return ""


def _const_str(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
    return None


def _is_write_mode(mode: str) -> bool:
    return any(ch in mode for ch in ("w", "a", "x", "+"))


def _annotation(node: Optional[ast.AST]) -> str:
    if node is None:
        return ""
    return _norm(ast.unparse(node))


def _optional_annotation(ann: str) -> bool:
    return bool(re.search(r"(^|\|)Optional\[|\|\s*None$|None\s*\|", ann or ""))


class FileExtractor(ast.NodeVisitor):
    def __init__(self, path: Path, root: Path, source: str):
        self.path = path
        self.relpath = str(path.resolve().relative_to(root.resolve()))
        self.source = source
        self.stack: List[str] = []
        self.functions: List[Dict[str, Any]] = []
        self.imports: List[Dict[str, Any]] = []
        self.raw_writes: List[Dict[str, Any]] = []
        self.schemas: Dict[str, Any] = {}
        self.orm: Dict[str, Any] = {}
        self.models: Dict[str, str] = {}
        self.local_paths: Dict[str, str] = {}
        self.local_models: Dict[str, str] = {}
        self._func_stack: List[Dict[str, Any]] = []

    # -- helpers -----------------------------------------------------------
    def _symbol(self) -> str:
        return ".".join(self.stack) if self.stack else "<module>"

    def _module(self) -> str:
        rel = Path(self.relpath).with_suffix("")
        parts = list(rel.parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(parts)

    def _add_write(self, node: ast.AST, kind: str, target: str, detail: str, **extra: Any) -> None:
        self.raw_writes.append({
            "file": self.relpath,
            "module": self._module(),
            "symbol": f"{self._module()}:{self._symbol()}",
            "simple_symbol": self._symbol(),
            "line": getattr(node, "lineno", 0),
            "kind": kind,
            "target": target,
            "detail": detail[:300],
            **extra,
        })

    def _resolve_local_path(self, text: str) -> str:
        """Expand simple local path variables (bounded, deterministic)."""
        seen = set()
        for _ in range(5):
            changed = False
            for name, expr in self.local_paths.items():
                if name in seen:
                    continue
                if re.search(rf"\b{re.escape(name)}\b", text):
                    new = re.sub(rf"\b{re.escape(name)}\b", expr, text)
                    if new != text:
                        text = new
                        changed = True
                        seen.add(name)
            if not changed:
                break
        return text

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and re.search(
            r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|DELETE\s+FROM|UPDATE\s+[A-Za-z_]|CREATE\s+TABLE|COPY\s*\()", node.value, re.I
        ):
            self._scan_sql(node, node.value)
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append({
                "source": self.relpath,
                "module": self._module(),
                "target": alias.name,
                "kind": "import",
                "names": [alias.asname or alias.name],
                "line": node.lineno,
                "raw": f"import {alias.name}",
            })
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level:
            pkg_parts = self._module().split(".")
            if self.relpath.endswith("__init__.py"):
                base_parts = pkg_parts
            else:
                base_parts = pkg_parts[:-1]
            up = node.level - 1
            if up > len(base_parts):
                base_parts = []
            elif up:
                base_parts = base_parts[:-up]
            target = ".".join(base_parts + ([node.module] if node.module else []))
        else:
            target = node.module or ""
        self.imports.append({
            "source": self.relpath,
            "module": self._module(),
            "target": target,
            "kind": "from",
            "names": [a.name for a in node.names],
            "line": node.lineno,
            "raw": f"from {target} import {', '.join(a.name for a in node.names)}",
        })
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.stack.append(node.name)
        bases = _base_names(node)
        fields: Dict[str, Any] = {}
        table_name = None
        for stmt in node.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                name = stmt.targets[0].id
                if name == "__tablename__" and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                    table_name = stmt.value.value
                val = _const_str(stmt.value)
                if val is not None:
                    fields[name] = val
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fname = stmt.target.id
                ann = _annotation(stmt.annotation)
                default = stmt.value
                if any(b.endswith("BaseModel") or b in SCHEMA_ROOTS for b in bases):
                    optional = _optional_annotation(ann) or (default is not None and isinstance(default, ast.Constant) and default.value is None)
                    fields[fname] = {
                        "type": ann,
                        "optional": optional,
                        "required": default is None,
                    }
        if any(b in SCHEMA_ROOTS or b.endswith("BaseModel") for b in bases):
            self.schemas[node.name] = {"file": self.relpath, "fields": fields}
        if table_name:
            # ORM columns may be Assign or AnnAssign with mapped_column.
            for stmt in node.body:
                target_name = None
                value = None
                ann = ""
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    target_name = stmt.target.id
                    value = stmt.value
                    ann = _annotation(stmt.annotation)
                elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                    target_name = stmt.targets[0].id
                    value = stmt.value
                if target_name and isinstance(value, ast.Call) and _call_name(value) == "mapped_column":
                    ctype = ""
                    nullable = not ann or _optional_annotation(ann)
                    primary_key = False
                    if value.args:
                        ctype = _norm(ast.unparse(value.args[0]))
                    for kw in value.keywords:
                        if kw.arg == "nullable" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, bool):
                            nullable = kw.value.value
                        if kw.arg == "primary_key" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, bool):
                            primary_key = kw.value.value
                    if not ctype and ann:
                        ctype = ann.replace("Optional[", "")[:-1] if ann.startswith("Optional[") and ann.endswith("]") else ann
                        ctype = ctype.replace(" | None", "").strip()
                    fields[target_name] = {"type": ctype, "nullable": nullable, "primary_key": primary_key}
                elif target_name and isinstance(value, ast.Call) and _call_name(value) == "Column":
                    ctype = _norm(ast.unparse(value.args[0])) if value.args else ann
                    nullable = True
                    primary_key = False
                    for kw in value.keywords:
                        if kw.arg == "nullable" and isinstance(kw.value, ast.Constant):
                            nullable = bool(kw.value.value)
                        elif kw.arg == "primary_key" and isinstance(kw.value, ast.Constant):
                            primary_key = bool(kw.value.value)
                    fields[target_name] = {"type": ctype, "nullable": nullable, "primary_key": primary_key}
            self.orm[table_name] = {
                "file": self.relpath,
                "class": node.name,
                "fields": fields,
                "constrained": bool(node.body),
            }
            self.models[node.name] = table_name
        self.generic_visit(node)
        self.stack.pop()

    # -- function scope ----------------------------------------------------
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node)

    def _visit_func(self, node: Any) -> None:
        self.stack.append(node.name)
        saved = dict(self.local_paths)
        saved_models = dict(self.local_models)
        # collect simple path and model constructor assignments in this function
        for sub in ast.walk(node):
            if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                name = sub.targets[0].id
                try:
                    expr = ast.unparse(sub.value)
                except Exception:
                    expr = ""
                if expr and any(tok in expr for tok in ("MODEL_DIR", "DATA_DIR", "Path", "/", "ROOT", "folder", "file", "path", "tmp")):
                    self.local_paths.setdefault(name, expr)
                if isinstance(sub.value, ast.Call):
                    cname = _call_name(sub.value)
                    if cname and cname[:1].isupper():
                        self.local_models[name] = cname
                elif isinstance(sub.value, ast.Name) and sub.value.id[:1].isupper():
                    self.local_models[name] = sub.value.id
        fn = {
            "name": node.name,
            "symbol": f"{self._module()}:{self._symbol()}",
            "file": self.relpath,
            "line": node.lineno,
            "args": [a.arg for a in node.args.args],
            "events": [],
        }
        self.functions.append(fn)
        self._func_stack.append(fn)
        self.generic_visit(node)
        self._func_stack.pop()
        self.local_paths = saved
        self.local_models = saved_models
        self.stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        fname = _call_name(node)
        dotted = _dotted(node.func)
        if self._func_stack:
            ev: Dict[str, Any] = {"name": dotted or fname, "line": node.lineno}
            if dotted or fname:
                lowered = (dotted or fname)
                if any(tok in lowered for tok in ("query", "execute", "executemany")):
                    ev["kind"] = "db_query"
                if fname == "glob" and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    ev["kind"] = "glob"
                    ev["arg"] = node.args[0].value
                if fname == "load_model":
                    ev["kind"] = "load_model"
                    ev["argc"] = len(node.args)
                    ev["kwargs"] = [k.arg for k in node.keywords]
                if ev.get("kind"):
                    self._func_stack[-1]["events"].append(ev)
        # ORM / SQLAlchemy write calls
        if isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr in ("add", "add_all", "merge") and "session" in ast.unparse(node.func.value):
                targets = []
                for arg in node.args:
                    if isinstance(arg, ast.Name):
                        targets.append(self.local_models.get(arg.id, f"<orm-ref:{arg.id}>"))
                    elif isinstance(arg, ast.Call):
                        cname = _call_name(arg)
                        if cname and cname[:1].isupper():
                            targets.append(cname)
                        else:
                            targets.append("<orm>")
                    else:
                        targets.append("<orm>")
                for t in targets or ["<orm>"]:
                    self._add_write(node, "orm_add", t, ast.unparse(node))
            elif attr == "delete" and (isinstance(node.func.value, ast.Call) or "query" in ast.unparse(node.func.value)):
                q = ast.unparse(node.func.value)
                m = re.search(r"(?:query|select)\((\w+)", q)
                if m:
                    self._add_write(node, "orm_delete", m.group(1), ast.unparse(node))
                else:
                    self._add_write(node, "orm_delete", "<orm>", ast.unparse(node))
            elif attr == "update" and isinstance(node.func.value, (ast.Call, ast.Attribute)):
                q = ast.unparse(node.func.value)
                m = re.search(r"(?:query|update)\((\w+)", q)
                if m:
                    self._add_write(node, "orm_update", m.group(1), ast.unparse(node))
                elif "query(" in q or "filter" in q:
                    self._add_write(node, "orm_update", "<orm>", ast.unparse(node))
            elif attr in ("write_text", "write_bytes"):
                path_text = self._resolve_local_path(ast.unparse(node.func.value))
                self._add_write(node, "file_write", path_text, ast.unparse(node))
            elif attr == "mkdir":
                path_text = self._resolve_local_path(ast.unparse(node.func.value))
                self._add_write(node, "dir_create", path_text, ast.unparse(node))
            elif attr in ("unlink", "rmdir", "remove") and (attr != "remove" or bool(node.args)):
                path_text = self._resolve_local_path(ast.unparse(node.func.value))
                if attr == "remove" and node.args:
                    path_text = self._resolve_local_path(ast.unparse(node.args[0]))
                self._add_write(node, "file_delete", path_text, ast.unparse(node))
            elif attr == "makedirs":
                path_text = self._resolve_local_path(ast.unparse(node.args[0])) if node.args else "<unknown>"
                self._add_write(node, "dir_create", path_text, ast.unparse(node))
            elif attr in ("replace", "rename"):
                receiver = ast.unparse(node.func.value)
                if len(node.args) == 1 and any(tok in receiver.lower() for tok in ("tmp", "file", "path", "folder", "dest", "target")):
                    path_text = ast.unparse(node)
                    self._add_write(node, "file_rename", path_text, ast.unparse(node))
                elif len(node.args) == 2 and dotted in ("os.replace", "os.rename"):
                    path_text = ast.unparse(node)
                    self._add_write(node, "file_rename", path_text, ast.unparse(node))
            elif attr in ("copy", "copy2", "copyfile", "copyfileobj", "move", "rmtree"):
                self._add_write(node, "file_copy", ast.unparse(node), ast.unparse(node))
            elif attr in ("to_csv", "to_parquet", "to_json"):
                arg0 = ast.unparse(node.args[0]) if node.args else "<unknown>"
                path_text = self._resolve_local_path(arg0)
                self._add_write(node, "dataframe_write", path_text, ast.unparse(node))
            elif attr == "save":
                path_text = self._resolve_local_path(ast.unparse(node.args[0])) if node.args else "<unknown>"
                self._add_write(node, "file_write", path_text, ast.unparse(node))
            elif attr == "open":
                mode = "r"
                if node.args:
                    mode = _const_str(node.args[0]) or "<dynamic>"
                for kw in node.keywords:
                    if kw.arg == "mode":
                        mode = _const_str(kw.value) or "<dynamic>"
                if mode == "<dynamic>" or _is_write_mode(mode):
                    path_text = self._resolve_local_path(ast.unparse(node.func.value))
                    self._add_write(node, "file_open", path_text, ast.unparse(node))
            elif attr == "add" and ("logger" in ast.unparse(node.func.value) or "log" in ast.unparse(node.func.value)):
                if node.args:
                    path_text = self._resolve_local_path(ast.unparse(node.args[0]))
                    if "stderr" not in path_text and "stdout" not in path_text:
                        self._add_write(node, "file_log", path_text, ast.unparse(node))
            elif attr == "write" and isinstance(node.func.value, ast.Attribute):
                # sqlite/duckdb write? usually .execute; handled via SQL literals
                pass
            elif attr in ("execute", "executemany", "executescript", "execute_sql"):
                sql_arg = node.args[0] if node.args else None
                sql = _const_str(sql_arg) if sql_arg is not None else None
                if sql is None and isinstance(sql_arg, ast.Call) and _call_name(sql_arg) in ("text", "exec_driver_sql") and sql_arg.args:
                    sql = _const_str(sql_arg.args[0])
                if sql:
                    self._scan_sql(node, sql)
                else:
                    dumped = ast.unparse(node)
                    if "COPY (" in dumped and " TO " in dumped:
                        self._add_write(node, "file_copy", "<copy-sql>", dumped)
                    elif any(tok in dumped for tok in ("INSERT", "UPDATE", "DELETE", "CREATE TABLE")):
                        self._add_write(node, "sql_dynamic", "<dynamic>", dumped)
        elif fname == "open" and isinstance(node.func, ast.Name):
            mode = "<unknown>"
            if len(node.args) >= 2:
                mode = _const_str(node.args[1]) or "<dynamic>"
            for kw in node.keywords:
                if kw.arg == "mode":
                    mode = _const_str(kw.value) or "<dynamic>"
            if mode == "<unknown>":
                mode = "r"
            if mode == "<dynamic>" or (mode not in ("<unknown>", "r", "rb") and _is_write_mode(mode)):
                path_text = self._resolve_local_path(ast.unparse(node.args[0])) if node.args else "<unknown>"
                self._add_write(node, "file_open", path_text, ast.unparse(node))
        elif fname == "open" and isinstance(node.func, ast.Attribute):
            # Path.open(mode)
            mode = "r"
            if len(node.args) >= 1:
                mode = _const_str(node.args[0]) or "<dynamic>"
            for kw in node.keywords:
                if kw.arg == "mode":
                    mode = _const_str(kw.value) or "<dynamic>"
            if mode == "<dynamic>" or _is_write_mode(mode):
                path_text = self._resolve_local_path(ast.unparse(node.func.value))
                self._add_write(node, "file_open", path_text, ast.unparse(node))
        elif dotted in ("logger.add",) or (isinstance(node.func, ast.Attribute) and node.func.attr == "add" and "logger" in ast.unparse(node.func.value)):
            if node.args:
                path_text = self._resolve_local_path(ast.unparse(node.args[0]))
                if "stderr" not in path_text and "stdout" not in path_text:
                    self._add_write(node, "file_log", path_text, ast.unparse(node))
        elif dotted in ("os.makedirs", "os.mkdir"):
            path_text = self._resolve_local_path(ast.unparse(node.args[0])) if node.args else "<unknown>"
            self._add_write(node, "dir_create", path_text, ast.unparse(node))
        elif dotted in ("os.remove", "os.unlink", "os.rmdir"):
            path_text = ast.unparse(node.args[0]) if node.args else "<unknown>"
            self._add_write(node, "file_delete", path_text, ast.unparse(node))
        elif dotted in ("os.replace", "os.rename"):
            path_text = ast.unparse(node)
            self._add_write(node, "file_rename", path_text, ast.unparse(node))
        elif dotted in ("shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.copyfileobj", "shutil.move", "shutil.rmtree"):
            self._add_write(node, "file_copy", ast.unparse(node), ast.unparse(node))
        elif fname == "upsert" and len(node.args) >= 2:
            model = _dotted(node.args[1]).split(".")[-1]
            self._add_write(node, "orm_upsert", model, ast.unparse(node))
        elif fname in ("sqlite_insert", "sqlite_update", "sqlite_delete") and node.args:
            self._add_write(node, "orm_upsert", _dotted(node.args[0]).split(".")[-1], ast.unparse(node))
        # scan SQL literal args passed to any call (skip duplicate for execute handled above)
        if fname not in ("execute", "executemany", "executescript", "execute_sql"):
            for arg in node.args:
                sql = _const_str(arg)
                if sql and re.search(r"\b(INSERT|UPDATE|DELETE|CREATE\s+TABLE|COPY)\b", sql, re.I):
                    self._scan_sql(node, sql)
        self.generic_visit(node)

    def _scan_sql(self, node: ast.AST, sql: str) -> None:
        # Multiple statements possible; report each write target.
        pat = re.compile(
            r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM|CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?)\s+([A-Za-z_][\w.]*)",
            re.I,
        )
        found = False
        for m in pat.finditer(sql):
            target = m.group(1).split(".")[-1]
            if target.upper() in ("OR", "INTO", "SET", "VALUES"):
                continue
            kind = "sql_read" if not re.search(r"\b(INSERT|UPDATE|DELETE|CREATE)\b", sql, re.I) else "sql_write"
            self._add_write(node, kind, target, sql)
            found = True
        for m in re.finditer(r"\bCOPY\s+.*?\s+TO\s+'([^']+)'", sql, re.I | re.S):
            self._add_write(node, "file_copy", m.group(1), sql)
            found = True
        if not found and re.search(r"\bCOPY\b", sql, re.I):
            self._add_write(node, "file_copy", "<copy-sql>", sql)
        elif not found and re.search(r"\b(INSERT|UPDATE|DELETE|CREATE\s+TABLE)\b", sql, re.I):
            self._add_write(node, "sql_unparsed", "<unparsed>", sql)


def extract_file(path: Path, root: Path) -> Dict[str, Any]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    ex = FileExtractor(path, root, source)
    ex.visit(tree)
    seen_w = set()
    writes = []
    for w in ex.raw_writes:
        key = (w.get("kind"), w.get("target"), w.get("line"), w.get("symbol"))
        if key in seen_w:
            continue
        seen_w.add(key)
        writes.append(w)
    return {
        "file": ex.relpath,
        "module": ex._module(),
        "functions": ex.functions,
        "imports": ex.imports,
        "writes": writes,
        "schemas": ex.schemas,
        "orm": ex.orm,
        "models": ex.models,
        "lines": len(source.splitlines()),
    }


def main() -> int:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "usage: extract_python.py ROOT [PATHS...]"}))
        return 2
    root = Path(sys.argv[1]).resolve()
    targets = sys.argv[2:]
    files: List[Path] = []
    if targets:
        for t in targets:
            p = (root / t) if not Path(t).is_absolute() else Path(t)
            if p.is_file():
                files.append(p)
            elif p.is_dir():
                files.extend(sorted(p.rglob("*.py")))
    else:
        excluded_top = {"tests", "tools", "openspec", "docs", "data", "models", "dist",
                        "build", "target", "client-macos", "server-go", ".venv", "venv",
                        "node_modules", ".git"}
        excluded_any = {"__pycache__", ".venv", "venv", "node_modules", "site-packages", ".git", "generated", "gen"}
        candidates = []
        candidates.extend(sorted(root.glob("app/**/*.py")))
        candidates.extend(sorted(root.glob("agents/**/*.py")))
        candidates.extend(sorted(root.glob("research/**/*.py")))
        candidates.extend(sorted(root.glob("*.py")))
        for p in candidates:
            try:
                rel_parts = p.resolve().relative_to(root).parts
            except ValueError:
                continue
            if rel_parts and rel_parts[0] in excluded_top:
                continue
            if any(part in excluded_any for part in rel_parts):
                continue
            if p.name.endswith(("_generated.py", ".generated.py")):
                continue
            if p not in files:
                files.append(p)
    out = []
    errors = []
    for p in files:
        if any(part in ("__pycache__", ".venv", "node_modules", "generated", "gen") for part in p.parts):
            continue
        if p.name.endswith(("_generated.py", ".generated.py")):
            continue
        try:
            out.append(extract_file(p, root))
        except SyntaxError as exc:
            errors.append({"file": str(p.relative_to(root)), "error": f"SyntaxError: {exc}"})
        except Exception as exc:
            errors.append({"file": str(p.relative_to(root)), "error": f"{type(exc).__name__}: {exc}"})
    print(json.dumps({"files": out, "errors": errors}, ensure_ascii=False))
    return 0 if not errors else 3


if __name__ == "__main__":
    raise SystemExit(main())
