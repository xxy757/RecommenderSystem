#!/usr/bin/env python3
"""Executable local/CI architecture gate for StockAdvisor (XUE-23).

Exit codes:
  0  pass (registered old debt is reported but does not fail)
  2  architecture violation (new dependency edge/path, unauthorized write,
     contract break, temporal rule violation)
  3  check could not complete (missing compiler/tool, parse error, unresolved
     local import, unknown layer/table, runtime probe failure)
  4  governance error in manifest/exceptions/contracts snapshot/spec sync
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

THIS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(THIS_DIR))
from common import Diagnostic, EXIT_GOVERNANCE, EXIT_OK, EXIT_UNCHECKABLE, EXIT_VIOLATION, normalize_type  # noqa: E402
import runtime_guard  # noqa: E402
import extract_python  # noqa: E402


TABLE_WRITE_KINDS = {"sql_write", "orm_add", "orm_delete", "orm_update", "orm_upsert", "sql_unparsed", "sql_dynamic"}


def run_cmd(cmd: List[str], cwd: Optional[Path] = None, env: Optional[Dict[str, str]] = None) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def classify(layer_map: Dict[str, List[str]], ident: str, lang: str) -> Optional[str]:
    for layer, patterns in layer_map.items():
        for pat in patterns:
            if lang == "python":
                if ident == pat or ident.startswith(pat + "."):
                    return layer
            elif lang == "go":
                if ident == pat or ident.startswith(pat + "/"):
                    return layer
            else:  # ts file paths
                if ident == pat or ident.startswith(pat):
                    return layer
    return None


def load_extractors(root: Path, diags: List[Diagnostic]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    # Python AST extractor (in-process module entry point for exact same interpreter).
    try:
        rc, out, err = run_cmd([sys.executable, str(THIS_DIR / "extract_python.py"), str(root)])
    except Exception as exc:  # pragma: no cover
        rc, out, err = 1, "", str(exc)
    py = None
    if rc == 0:
        try:
            py = json.loads(out)
        except Exception as exc:
            diags.append(Diagnostic("G1-PY-EXTRACT", "unable", "G1-PY-AST", f"invalid Python extractor JSON: {exc}"))
    else:
        try:
            data = json.loads(out)
            errs = data.get("errors", [])
            msg = "; ".join(f"{e.get('file')}: {e.get('error')}" for e in errs[:8]) or err.strip()[:800]
        except Exception:
            msg = (err or out).strip()[:800]
        diags.append(Diagnostic("G1-PY-EXTRACT", "unable", "G1-PY-AST", f"Python AST extraction failed rc={rc}: {msg}"))

    # Go: actual package graph via go list plus Go AST extractor for files/symbols/contracts.
    go = None
    graph = None
    go_dir = root / "server-go"
    if not (go_dir / "go.mod").exists():
        diags.append(Diagnostic("G1-GO-MISSING", "unable", "G1-GO-PKG", "server-go/go.mod not found"))
    else:
        rc, out, err = run_cmd(["go", "run", str(THIS_DIR / "go_extract.go"), str(go_dir)], cwd=root)
        if rc == 0:
            try:
                go = json.loads(out)
            except Exception as exc:
                diags.append(Diagnostic("G1-GO-EXTRACT", "unable", "G1-GO-AST", f"invalid Go extractor JSON: {exc}"))
        else:
            diags.append(Diagnostic("G1-GO-EXTRACT", "unable", "G1-GO-AST", f"Go AST extraction failed rc={rc}: {(err or out).strip()[:800]}"))
        rc, out, err = run_cmd(["go", "list", "-json", "./..."], cwd=go_dir)
        if rc == 0:
            try:
                dec = json.JSONDecoder()
                idx = 0
                pkgs = []
                buf = out.lstrip()
                while buf:
                    obj, end = dec.raw_decode(buf)
                    pkgs.append(obj)
                    buf = buf[end:].lstrip()
                graph = {p.get("ImportPath"): p for p in pkgs}
                for ip, p in graph.items():
                    if p.get("Error"):
                        diags.append(Diagnostic("G1-GO-LIST", "unable", "G1-GO-PKG", f"go list error for {ip}: {p.get('Error')}"))
            except Exception as exc:
                diags.append(Diagnostic("G1-GO-LIST", "unable", "G1-GO-PKG", f"cannot parse go list JSON: {exc}"))
        else:
            diags.append(Diagnostic("G1-GO-LIST", "unable", "G1-GO-PKG", f"go list failed rc={rc}: {(err or out).strip()[:800]}"))

    # TypeScript compiler API resolver.
    ts = None
    rc, out, err = run_cmd(["node", str(THIS_DIR / "ts_analyze.mjs"), str(root)], cwd=root)
    try:
        data = json.loads(out) if out.strip() else None
    except Exception:
        data = None
    if data is not None:
        ts = data
        if ts.get("errors"):
            for msg in ts["errors"][:8]:
                diags.append(Diagnostic("G1-TS-EXTRACT", "unable", "G1-TS-RESOLVE", str(msg)))
    if rc != 0 and ts is None:
        diags.append(Diagnostic("G1-TS-EXTRACT", "unable", "G1-TS-RESOLVE", f"TypeScript resolver failed rc={rc}: {(err or out).strip()[:800]}"))
    return py, go, graph, ts


# ---------------------------------------------------------------------------
# dependency graph
# ---------------------------------------------------------------------------
def edge_exempt(manifest: Dict[str, Any], analyzer: str, src: str, dst: str, file: str) -> Optional[Dict[str, Any]]:
    for ex in manifest.get("dependency_exceptions", []):
        if ex.get("analyzer") != analyzer or ex.get("from") != src or ex.get("to") != dst:
            continue
        if ex.get("file") and ex.get("file") != file:
            continue
        return ex
    return None


def build_dependency_edges(py: Dict[str, Any], go: Dict[str, Any], graph: Optional[Dict[str, Any]], ts: Dict[str, Any], diags: List[Diagnostic], root: Path, manifest: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    layers = manifest["layers"]
    edges: Dict[str, List[Dict[str, Any]]] = {"python": [], "go": [], "ts": []}

    # Python local module imports.
    py_modules = {f["module"] for f in py.get("files", [])}
    for f in (py.get("files") or []):
        src_mod = f["module"]
        if src_mod == "app" and not f.get("imports"):
            continue
        src_layer = classify(layers["python"], src_mod, "python")
        if src_mod == "app":
            src_layer = "entry"
        if src_layer is None:
            diags.append(Diagnostic("G1-PY-UNCLASSIFIED", "unable", "G1-MANIFEST-LAYER", f"Python source module {src_mod} has no registered layer", file=f["file"]))
            continue
        for imp in (f.get("imports") or []):
            target = imp.get("target", "")
            candidates: List[str] = []
            if target in py_modules:
                candidates.append(target)
            else:
                for name in imp.get("names", []):
                    sub = f"{target}.{name}" if target else name
                    if sub in py_modules and name != "*":
                        candidates.append(sub)
            if not candidates:
                if target.startswith("app") or target.startswith("agents") or target.startswith("research"):
                    diags.append(Diagnostic("G1-PY-UNRESOLVED", "unable", "G1-PY-IMPORT", f"cannot resolve local Python import {target} from {f['file']}:{imp.get('line')}", file=f["file"], line=imp.get("line", 0)))
                continue
            for dst_mod in candidates:
                dst_layer = classify(layers["python"], dst_mod, "python")
                if dst_layer is None:
                    diags.append(Diagnostic("G1-PY-UNCLASSIFIED", "unable", "G1-MANIFEST-LAYER", f"Python target module {dst_mod} has no registered layer", file=f["file"], line=imp.get("line", 0)))
                    continue
                edges["python"].append({
                    "from": src_mod, "to": dst_mod, "from_layer": src_layer, "to_layer": dst_layer,
                    "file": f["file"], "line": imp.get("line", 0), "raw": imp.get("raw", ""),
                    "key": f"{src_mod}->{dst_mod}",
                })

    # Go package graph from go list, concrete import file edges from Go AST.
    go_mod = go.get("module") if go else ""
    if go and go.get("parse_error"):
        diags.append(Diagnostic("G1-GO-PARSE", "unable", "G1-GO-AST", f"Go parse error: {go['parse_error']}"))
    ast_pkg_imports: Dict[str, Set[str]] = {}
    for fi in ((go or {}).get("files") or []):
        pkg = fi["pkg"]
        for imp in (fi.get("imports") or []):
            target = imp["path"]
            if go_mod and (target == go_mod or target.startswith(go_mod + "/")):
                ast_pkg_imports.setdefault(pkg, set()).add(target)
    if go and graph is not None and go_mod:
        for ip, p in graph.items():
            expected = {im for im in p.get("Imports", []) if im == go_mod or im.startswith(go_mod + "/")}
            got = ast_pkg_imports.get(ip, set())
            if expected != got:
                diags.append(Diagnostic("G1-GO-GRAPH", "unable", "G1-GO-PKG", f"go list imports and Go AST imports disagree for {ip}: go list={sorted(expected)} ast={sorted(got)}"))
    for fi in ((go or {}).get("files") or []):
        pkg = fi["pkg"]
        src_layer = classify(layers["go"], pkg, "go")
        if src_layer is None:
            diags.append(Diagnostic("G1-GO-UNCLASSIFIED", "unable", "G1-MANIFEST-LAYER", f"Go package {pkg} has no registered layer", file=fi["file"]))
            continue
        for imp in (fi.get("imports") or []):
            target = imp["path"]
            if not go_mod or not (target == go_mod or target.startswith(go_mod + "/")):
                continue
            dst_layer = classify(layers["go"], target, "go")
            if dst_layer is None:
                diags.append(Diagnostic("G1-GO-UNCLASSIFIED", "unable", "G1-MANIFEST-LAYER", f"Go target package {target} has no registered layer", file=fi["file"], line=imp["line"]))
                continue
            edges["go"].append({
                "from": pkg, "to": target, "from_layer": src_layer, "to_layer": dst_layer,
                "file": fi["file"], "line": imp["line"], "raw": f"import {target}",
                "key": f"{pkg}|{fi['file']}->{target}",
            })

    # TS resolved modules.
    if ts:
        for imp in (ts.get("imports") or []):
            src_file = imp["from"]
            dst_file = imp["to"]
            src_layer = classify(layers["ts"], src_file, "ts")
            dst_layer = classify(layers["ts"], dst_file, "ts")
            if src_layer is None:
                diags.append(Diagnostic("G1-TS-UNCLASSIFIED", "unable", "G1-MANIFEST-LAYER", f"TypeScript module {src_file} has no registered layer", file=src_file, line=imp.get("line", 0)))
                continue
            if dst_layer is None:
                diags.append(Diagnostic("G1-TS-UNCLASSIFIED", "unable", "G1-MANIFEST-LAYER", f"TypeScript target {dst_file} has no registered layer", file=src_file, line=imp.get("line", 0)))
                continue
            edges["ts"].append({
                "from": src_file, "to": dst_file, "from_layer": src_layer, "to_layer": dst_layer,
                "file": src_file, "line": imp.get("line", 0), "raw": f"import {imp.get('specifier', dst_file)}",
                "key": f"{src_file}->{dst_file}",
            })
    return edges


def check_dependencies(manifest: Dict[str, Any], baseline: Dict[str, Any], edges: Dict[str, List[Dict[str, Any]]], diags: List[Diagnostic]) -> None:
    baseline_by = baseline.get("edges", {})
    for rule in manifest.get("dependency_rules", []):
        analyzer = rule["analyzer"]
        edge_list = edges.get(analyzer, [])
        base_set = set(baseline_by.get(analyzer, []))
        for e in edge_list:
            e["exempt"] = edge_exempt(manifest, analyzer, e["from"], e["to"], e["file"])
            e["baseline"] = e["key"] in base_set
        from_layers = set(rule["from"])
        forbid_layers = set(rule["forbid"])
        mode = rule.get("mode", "direct")

        def edge_from_layer(e: Dict[str, Any], layers: Set[str]) -> bool:
            return (e["from_layer"] in layers) and (e["to_layer"] in forbid_layers)

        if mode == "direct":
            for e in edge_list:
                if edge_from_layer(e, from_layers):
                    debt_key = f"{rule['id']}:{e['from']}->{e['to']}:{e['file']}"
                    if e["exempt"]:
                        diags.append(Diagnostic("OLD-DEBT-DEP", "debt", rule["id"], f"registered old dependency {e['from']} -> {e['to']} ({e['file']}:{e['line']})", ticket=e["exempt"].get("ticket", ""), symbol=f"{e['from']} -> {e['to']}", path=[e["from"], e["to"]], file=e["file"], line=e["line"]))
                    else:
                        diags.append(Diagnostic("G1-DEP-DIRECT", "violation", rule["id"], f"forbidden direct dependency {e['from']} -> {e['to']} ({e['raw']}); owner={rule.get('owner')}; fix={rule.get('exit')}", ticket=rule.get("ticket", ""), symbol=f"{e['from']} -> {e['to']}", path=[e["from"], e["to"]], file=e["file"], line=e["line"]))
            continue

        # Transitive path checking on the actual local module/package/file graph.
        from collections import deque
        adj: Dict[str, List[Dict[str, Any]]] = {}
        rev: Dict[str, List[Dict[str, Any]]] = {}
        node_layer: Dict[str, str] = {}
        for e in edge_list:
            adj.setdefault(e["from"], []).append(e)
            rev.setdefault(e["to"], []).append(e)
            node_layer[e["from"]] = e["from_layer"]
            node_layer[e["to"]] = e["to_layer"]

        start_nodes = sorted({e["from"] for e in edge_list if e["from_layer"] in from_layers})
        forbid_nodes = {n for n, lay in node_layer.items() if lay in forbid_layers}

        def shortest_from_starts(goal: str) -> Optional[Tuple[List[str], List[Dict[str, Any]]]]:
            q = deque()
            seen: Set[str] = set()
            for st in start_nodes:
                q.append((st, [st], []))
                seen.add(st)
            while q:
                n, nodes, used = q.popleft()
                if n == goal:
                    return nodes, used
                for e in adj.get(n, []):
                    to = e["to"]
                    if to in seen:
                        continue
                    seen.add(to)
                    q.append((to, nodes + [to], used + [e]))
            return None

        def shortest_to_forbidden(source: str) -> Optional[Tuple[List[str], List[Dict[str, Any]]]]:
            if source in forbid_nodes:
                return [source], []
            q = deque([(source, [source], [])])
            seen = {source}
            while q:
                n, nodes, used = q.popleft()
                for e in adj.get(n, []):
                    to = e["to"]
                    if to in forbid_nodes:
                        return nodes + [to], used + [e]
                    if to in seen:
                        continue
                    seen.add(to)
                    q.append((to, nodes + [to], used + [e]))
            return None

        def can_reach_forbidden() -> Set[str]:
            seen = set(forbid_nodes)
            q = list(forbid_nodes)
            while q:
                n = q.pop()
                for e in rev.get(n, []):
                    if e["from"] not in seen:
                        seen.add(e["from"])
                        q.append(e["from"])
            return seen

        # 1. New violation: a non-baseline edge lying on any source->forbidden path.
        can_forbid = can_reach_forbidden()
        reported_edges: Set[int] = set()
        for e in edge_list:
            if e["baseline"]:
                continue
            if e["to"] not in can_forbid:
                continue
            p1 = shortest_from_starts(e["from"])
            if p1 is None:
                continue
            p2 = shortest_to_forbidden(e["to"])
            if p2 is None:
                continue
            nodes = p1[0][:-1] + [e["from"], e["to"]] + p2[0][1:]
            used = p1[1] + [e] + p2[1]
            rid_key = id(e)
            if rid_key in reported_edges:
                continue
            reported_edges.add(rid_key)
            chain = " -> ".join(nodes)
            msg = f"forbidden transitive dependency chain: {chain}; new edge {e['from']} -> {e['to']} ({e['file']}:{e['line']}, {e['raw']}); owner={rule.get('owner')}; fix={rule.get('exit')}"
            diags.append(Diagnostic("G1-DEP-TRANSITIVE", "violation", rule["id"], msg, ticket=rule.get("ticket", ""), symbol=chain, path=nodes, file=e["file"], line=e["line"]))

        # 2. Direct edges from a protected source layer to a forbidden layer are
        # violations unless their exact edge is registered as old debt.
        for e in edge_list:
            if e["from_layer"] in from_layers and e["to_layer"] in forbid_layers:
                if e["exempt"]:
                    continue
                if e["baseline"]:
                    continue  # baseline vintage edge without exemption: flagged below if path unregistered
                # non-baseline direct edge already reported above when both reach checks pass
                if id(e) in reported_edges:
                    continue
                chain = f"{e['from']} -> {e['to']}"
                diags.append(Diagnostic("G1-DEP-DIRECT", "violation", rule["id"], f"forbidden direct dependency {chain} ({e['file']}:{e['line']}); owner={rule.get('owner')}; fix={rule.get('exit')}", ticket=rule.get("ticket", ""), symbol=chain, path=[e["from"], e["to"]], file=e["file"], line=e["line"]))

        # 3. Old debt display: paths over baseline edges that include a registered
        # exemption are reported without failing; uncover unregistered baseline paths.
        q = deque()
        seen_paths: Set[str] = set()
        for st in start_nodes:
            q.append((st, [st], []))
        reported_debt: Set[str] = set()
        reported_uncovered: Set[str] = set()
        while q:
            n, nodes, used = q.popleft()
            if len(used) > 12:
                continue
            for e in adj.get(n, []):
                if not e["baseline"]:
                    continue
                nxt = e["to"]
                new_nodes = nodes + [nxt]
                key = "->".join(new_nodes)
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                new_used = used + [e]
                if e["to_layer"] in forbid_layers:
                    if any(x["exempt"] for x in new_used):
                        if key not in reported_debt:
                            reported_debt.add(key)
                            ex = next(x["exempt"] for x in new_used if x["exempt"])
                            diags.append(Diagnostic("OLD-DEBT-DEP", "debt", rule["id"], f"registered old dependency chain {key.replace('->', ' -> ')}", ticket=ex.get("ticket", ""), symbol=key.replace("->", " -> "), path=new_nodes, file=new_used[0]["file"], line=new_used[0]["line"]))
                    else:
                        if key not in reported_uncovered:
                            reported_uncovered.add(key)
                            diags.append(Diagnostic("G1-DEP-TRANSITIVE", "violation", rule["id"], f"unregistered baseline dependency chain {key.replace('->', ' -> ')}; owner={rule.get('owner')}; fix={rule.get('exit')}", ticket=rule.get("ticket", ""), symbol=key.replace("->", " -> "), path=new_nodes, file=new_used[0]["file"], line=new_used[0]["line"]))
                else:
                    q.append((nxt, new_nodes, new_used))

def check_external(manifest: Dict[str, Any], py: Dict[str, Any], go: Dict[str, Any], ts: Dict[str, Any], diags: List[Diagnostic]) -> None:
    for rule in manifest.get("external_rules", []):
        analyzer = rule["analyzer"]
        forbids = rule.get("forbid", [])
        allowed = rule.get("allowed", {})
        if analyzer == "python":
            for f in (py.get("files") or []):
                src_mod = f["module"]
                allowed_here = []
                for key, vals in allowed.items():
                    if src_mod == key or src_mod.startswith(key + "."):
                        allowed_here.extend(vals)
                for imp in (f.get("imports") or []):
                    target = imp.get("target", "")
                    for forb in forbids:
                        if target == forb or target.startswith(forb + "."):
                            if not any(target == a or target.startswith(a + ".") for a in allowed_here):
                                diags.append(Diagnostic("G5-EXTERNAL", "violation", rule["id"], f"{src_mod} imports restricted capability {target}; owner={rule.get('owner')}; fix={rule.get('exit')}", ticket=rule.get("ticket", ""), symbol=f"{src_mod} -> {target}", path=[src_mod, target], file=f["file"], line=imp.get("line", 0)))
        elif analyzer == "go":
            for fi in go.get("files", []):
                pkg = fi["pkg"]
                allowed_here = allowed.get(pkg, [])
                for imp in (fi.get("imports") or []):
                    target = imp["path"]
                    for forb in forbids:
                        if target == forb or target.startswith(forb + "/"):
                            if not any(target == a or target.startswith(a + "/") for a in allowed_here):
                                diags.append(Diagnostic("G5-EXTERNAL", "violation", rule["id"], f"Go package {pkg} imports restricted capability {target}; owner={rule.get('owner')}; fix={rule.get('exit')}", ticket=rule.get("ticket", ""), symbol=f"{pkg} -> {target}", path=[pkg, target], file=fi["file"], line=imp["line"]))
        elif analyzer == "ts":
            for imp in (ts.get("external_imports") or []):
                target = imp["module"]
                for forb in forbids:
                    if target == forb or target.startswith(forb + "/"):
                        diags.append(Diagnostic("G5-EXTERNAL", "violation", rule["id"], f"client module imports restricted capability {target}; owner={rule.get('owner')}; fix={rule.get('exit')}", ticket=rule.get("ticket", ""), symbol=f"{imp['from']} -> {target}", path=[imp["from"], target], file=imp["from"], line=imp.get("line", 0)))


def _table_owner_match(spec: Optional[Dict[str, Any]], analyzer: str, ident: str) -> bool:
    if not spec:
        return False
    for owner in spec.get(analyzer, []) or []:
        if ident == owner or ident.startswith(owner + ".") or ident.startswith(owner + ":"):
            return True
    return False


def _lookup_table_spec(manifest: Dict[str, Any], table: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    owners = manifest.get("table_owners", {})
    if table in owners:
        return table, owners[table]
    for pat, spec in owners.items():
        if "*" in pat:
            pre, _, post = pat.partition("*")
            if table.startswith(pre) and table.endswith(post):
                return pat, spec
    return None


def check_writes(manifest: Dict[str, Any], py: Dict[str, Any], go: Dict[str, Any], diags: List[Diagnostic]) -> None:
    helpers = set(manifest.get("table_write_helpers", []))
    class_to_table: Dict[str, str] = {}
    for f in (py.get("files") or []):
        for table, info in (f.get("orm") or {}).items():
            class_to_table[info.get("class", "")] = table

    def table_exception(analyzer: str, table: str, symbol: str) -> Optional[Dict[str, Any]]:
        for ex in manifest.get("table_exceptions", []):
            if ex.get("analyzer") == analyzer and ex.get("table") == table and ex.get("symbol") == symbol:
                return ex
        return None

    # Python table / ORM writes.
    for f in (py.get("files") or []):
        for w in (f.get("writes") or []):
            kind = w["kind"]
            sym = w["symbol"]
            if kind not in TABLE_WRITE_KINDS:
                continue
            if sym in helpers and w["target"] in ("model", "<dynamic>", "<unparsed>"):
                continue
            target = w["target"]
            table = None
            if kind.startswith("orm"):
                table = class_to_table.get(target)
                if table is None:
                    diags.append(Diagnostic("G2-ORM-UNRESOLVED", "unable", "G2-WRITE-TABLE", f"cannot resolve ORM write target {target!r} at {sym} ({w['file']}:{w['line']})", file=w["file"], line=w["line"]))
                    continue
            elif kind == "sql_write":
                table = target
            else:
                diags.append(Diagnostic("G2-SQL-DYNAMIC", "unable", "G2-WRITE-TABLE", f"dynamic/unparsed SQL write at {sym} ({w['file']}:{w['line']}): {w['detail']}", file=w["file"], line=w["line"]))
                continue
            lookup = _lookup_table_spec(manifest, table)
            if lookup is None:
                diags.append(Diagnostic("G2-TABLE-UNKNOWN", "violation", "G2-WRITE-TABLE", f"write to unregistered table {table} by {sym} ({w['file']}:{w['line']})", ticket=manifest.get("write_ticket", "XUE-25"), symbol=sym, file=w["file"], line=w["line"]))
                continue
            _, spec = lookup
            if _table_owner_match(spec, "python", w["module"]) or sym in spec.get("python_symbols", []):
                continue
            ex = table_exception("python", table, sym)
            if ex:
                diags.append(Diagnostic("OLD-DEBT-TABLE", "debt", "G2-WRITE-TABLE", f"registered legacy write to {table} by {sym} ({w['file']}:{w['line']})", ticket=ex.get("ticket", ""), symbol=sym, file=w["file"], line=w["line"]))
            else:
                diags.append(Diagnostic("G2-TABLE-WRITE", "violation", "G2-WRITE-TABLE", f"unauthorized write to {table} by {sym} ({w['file']}:{w['line']}); fix={manifest.get('write_exit', 'register dataset writer and route through repository/publish interface')}", ticket=manifest.get("write_ticket", "XUE-25"), symbol=sym, file=w["file"], line=w["line"]))

    # Go SQL writes.
    for w in (go.get("writes") or []):
        if w["kind"] != "sql_write":
            continue
        table = w["target"]
        lookup = _lookup_table_spec(manifest, table)
        if lookup is None:
            diags.append(Diagnostic("G2-TABLE-UNKNOWN", "violation", "G2-WRITE-TABLE", f"write to unregistered table {table} by {w['symbol']} ({w['file']}:{w['line']})", ticket=manifest.get("write_ticket", "XUE-25"), symbol=w["symbol"], file=w["file"], line=w["line"]))
            continue
        _, spec = lookup
        if _table_owner_match(spec, "go", w["pkg"]):
            continue
        ex = table_exception("go", table, w["symbol"])
        if ex:
            diags.append(Diagnostic("OLD-DEBT-TABLE", "debt", "G2-WRITE-TABLE", f"registered legacy write to {table} by {w['symbol']} ({w['file']}:{w['line']})", ticket=ex.get("ticket", ""), symbol=w["symbol"], file=w["file"], line=w["line"]))
        else:
            diags.append(Diagnostic("G2-TABLE-WRITE", "violation", "G2-WRITE-TABLE", f"unauthorized write to {table} by {w['symbol']} ({w['file']}:{w['line']})", ticket=manifest.get("write_ticket", "XUE-25"), symbol=w["symbol"], file=w["file"], line=w["line"]))

    # File writes / directory changes / process launch ownership by exact symbol.
    allowed_files: Dict[str, Dict[str, Any]] = {}
    for item in manifest.get("file_writer_owners", []):
        allowed_files[f"{item['analyzer']}:{item['symbol']}"] = item

    def check_file_site(analyzer: str, symbol: str, file: str, line: int, kind: str, target: str) -> None:
        key = f"{analyzer}:{symbol}"
        if key in allowed_files:
            return
        diags.append(Diagnostic("G2-FILE-WRITE", "violation", "G2-WRITE-FILE", f"unauthorized file/data write ({kind}) via {symbol} target={target[:120]} ({file}:{line}); fix=register dataset writer entry in tools/architecture/manifest.json", ticket=manifest.get("write_ticket", "XUE-25"), symbol=symbol, file=file, line=line))

    for f in (py.get("files") or []):
        for w in (f.get("writes") or []):
            if w["kind"] in TABLE_WRITE_KINDS:
                continue
            check_file_site("python", w["symbol"], w["file"], w["line"], w["kind"], w["target"])
    for w in (go.get("writes") or []):
        if w["kind"] == "sql_write":
            continue
        check_file_site("go", w["symbol"], w["file"], w["line"], w["kind"], w["target"])


def _norm_field_value(v: Any) -> Any:
    if isinstance(v, dict):
        out = {}
        for k, val in v.items():
            if k == "type" and isinstance(val, str):
                out[k] = normalize_type(val)
            elif k == "file":
                continue
            else:
                out[k] = val
        return out
    return v


def check_contracts(manifest: Dict[str, Any], snapshot: Dict[str, Any], py: Dict[str, Any], go: Dict[str, Any], ts: Dict[str, Any], diags: List[Diagnostic]) -> None:
    live: Dict[str, Dict[str, Any]] = {}
    for f in (py.get("files") or []):
        for name, info in (f.get("schemas") or {}).items():
            live[f"python.schema.{name}"] = {"kind": "schema", "file": info.get("file", f["file"]), "fields": info.get("fields", {})}
        for table, info in (f.get("orm") or {}).items():
            live[f"python.orm.{table}"] = {"kind": "orm", "file": info.get("file", f["file"]), "fields": info.get("fields", {}), "class": info.get("class", "")}
    for key, val in (go.get("contracts") or {}).items():
        live[key] = val
    for key, val in (ts.get("contracts") or {}).items():
        live[key] = val

    baseline = snapshot.get("contracts", {})
    ticket = manifest.get("contract_ticket", "XUE-23")

    def report(code: str, key: str, msg: str, file: str, **kw: Any) -> None:
        diags.append(Diagnostic(code, "violation", "G3-CONTRACT", f"{key}: {msg}", ticket=ticket, symbol=key, file=file, **kw))

    for key, old in baseline.items():
        if key not in live:
            report("G3-CONTRACT-REMOVED", key, "protected public contract was removed", old.get("file", ""))
            continue
        cur = live[key]
        file = cur.get("file", old.get("file", ""))
        if old.get("kind") != cur.get("kind"):
            report("G3-CONTRACT-KIND", key, f"contract kind changed {old.get('kind')} -> {cur.get('kind')}", file)
            continue
        kind = old.get("kind")
        if kind in ("schema", "orm", "struct", "interface"):
            old_fields = old.get("fields") or old.get("members") or {}
            cur_fields = cur.get("fields") or cur.get("members") or {}
            for fname, fval in old_fields.items():
                if fname not in cur_fields:
                    report("G3-CONTRACT-FIELD-REMOVED", key, f"field {fname} was removed", file)
                    continue
                ov = _norm_field_value(fval)
                cv = _norm_field_value(cur_fields[fname])
                if ov != cv:
                    report("G3-CONTRACT-FIELD-CHANGED", key, f"field {fname} changed {ov} -> {cv}", file)
            for fname, fval in cur_fields.items():
                if fname in old_fields:
                    continue
                required = False
                if kind == "schema":
                    required = bool(fval.get("required")) and not bool(fval.get("optional"))
                elif kind == "interface":
                    required = not bool(fval.get("optional"))
                elif kind == "orm":
                    required = not bool(fval.get("nullable"))
                elif kind == "struct":
                    required = "omitempty" not in str(fval.get("tag", ""))
                if required:
                    report("G3-CONTRACT-REQUIRED-ADDED", key, f"new required field {fname} was added: {fval}", file)
                else:
                    diags.append(Diagnostic("INFO-CONTRACT-ADD", "info", "G3-CONTRACT", f"{key}: compatible optional field added: {fname}", ticket=ticket, symbol=key, file=file))
            if kind == "interface":
                old_ext = old.get("extends", [])
                cur_ext = cur.get("extends", [])
                if old_ext != cur_ext:
                    report("G3-CONTRACT-EXTENDS", key, f"extends changed {old_ext} -> {cur_ext}", file)
        elif kind in ("alias", "formula", "const"):
            if _norm_field_value({"v": old.get("value", old.get("type"))}) != _norm_field_value({"v": cur.get("value", cur.get("type"))}):
                ov = str(old.get("value", old.get("type")))[:180]
                cv = str(cur.get("value", cur.get("type")))[:180]
                report("G3-CONTRACT-VALUE-CHANGED", key, f"protected value changed {ov} -> {cv}", file)
        elif kind in ("union", "enum"):
            ov = list(old.get("values", []))
            cv = list(cur.get("values", []))
            if ov != cv:
                missing = [v for v in ov if v not in cv]
                added = [v for v in cv if v not in ov]
                if missing:
                    report("G3-CONTRACT-ENUM-REMOVED", key, f"contract values removed/renamed: {missing} (was {ov}, now {cv})", file)
                if added and kind == "union":
                    report("G3-CONTRACT-ENUM-ADDED", key, f"string union values changed/additive value may break exhaustive consumers: {added}", file)
    # Additive new contracts: report info, do not fail (not a break of existing contract).
    for key in sorted(set(live) - set(baseline)):
        diags.append(Diagnostic("INFO-CONTRACT-NEW", "info", "G3-CONTRACT", f"new public contract {key} not yet in snapshot", ticket=ticket, symbol=key, file=live[key].get("file", "")))


def _get_path(obj: Any, dotted: str) -> Tuple[bool, Any]:
    cur = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def check_shared_samples(manifest: Dict[str, Any], snapshot: Dict[str, Any], root: Path, diags: List[Diagnostic]) -> None:
    contracts = snapshot.get("contracts", {})
    for sample_rule in manifest.get("shared_samples", []) or []:
        sid = sample_rule.get("id", "shared-sample")
        rel_path = sample_rule.get("path", "")
        sample_path = root / rel_path
        if not sample_path.exists():
            diags.append(Diagnostic("G6-SHARED-SAMPLE", "governance", "G3-SHARED-SAMPLE", f"shared sample {sid} missing: {rel_path}", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
            continue
        try:
            sample = json.loads(sample_path.read_text(encoding="utf-8"))
        except Exception as exc:
            diags.append(Diagnostic("G3-SAMPLE-JSON", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid} is not valid JSON: {exc}", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
            continue
        env_key = sample_rule.get("envelope_contract", "")
        data_key = sample_rule.get("data_contract", "")
        go_key = sample_rule.get("go_contract", "")
        env_contract = contracts.get(env_key, {})
        data_contract = contracts.get(data_key, {})
        go_contract = contracts.get(go_key, {})
        if not env_contract or not data_contract or not go_contract:
            diags.append(Diagnostic("G3-SAMPLE-CONTRACT", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid} references missing contract snapshot ({env_key}/{data_key}/{go_key})", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
            continue
        env_members = env_contract.get("members", {})
        data_members = data_contract.get("members", {})
        go_fields = go_contract.get("fields", {})
        go_json_fields = set()
        go_json_by_name: Dict[str, Dict[str, Any]] = {}
        for go_name, spec in go_fields.items():
            m = re.search(r'json:"([^",]+)', str((spec or {}).get("tag", "")))
            if m:
                go_json_fields.add(m.group(1))
                go_json_by_name[m.group(1)] = {"go_name": go_name, "type": (spec or {}).get("type", "")}
        ts_data_fields = set(data_members.keys())
        if go_json_fields != ts_data_fields:
            diags.append(Diagnostic("G3-SAMPLE-CONTRACT", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid}: Go {go_key} JSON fields {sorted(go_json_fields)} != TS {data_key} members {sorted(ts_data_fields)}", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
        if not isinstance(sample, dict):
            diags.append(Diagnostic("G3-SAMPLE-SHAPE", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid} envelope must be an object", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
            continue
        env_fields = set(sample.keys())
        expected_env = set(env_members.keys())
        if env_fields != expected_env:
            diags.append(Diagnostic("G3-SAMPLE-ENVELOPE", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid} envelope fields {sorted(env_fields)} != TS contract {sorted(expected_env)} (channel/time/data field rename?)", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
        if sample.get("channel") != sample_rule.get("channel"):
            diags.append(Diagnostic("G3-SAMPLE-CHANNEL", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid} channel {sample.get('channel')!r} != expected {sample_rule.get('channel')!r}", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
        if not isinstance(sample.get("time"), str) or not sample.get("time"):
            diags.append(Diagnostic("G3-SAMPLE-TIME", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid} requires non-empty RFC3339 time string", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
        data = sample.get("data")
        if not isinstance(data, dict):
            diags.append(Diagnostic("G3-SAMPLE-DATA", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid} data must be an object", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
            continue
        data_fields = set(data.keys())
        required_ts_fields = {k for k, spec in data_members.items() if not (spec or {}).get("optional")}
        unknown_data_fields = sorted(data_fields - ts_data_fields)
        missing_req_fields = sorted(required_ts_fields - data_fields)
        if unknown_data_fields or missing_req_fields:
            diags.append(Diagnostic("G3-SAMPLE-DATA", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid} data fields mismatch TS {data_key} (unknown={unknown_data_fields}, missing_required={missing_req_fields})", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
        # Field type compatibility between sample JSON and Go/TS declared contracts.
        for fname, spec in data_members.items():
            if fname not in data:
                continue
            val = data.get(fname)
            tstype = str((spec or {}).get("type", ""))
            if tstype == "number" and (isinstance(val, bool) or not isinstance(val, (int, float))):
                diags.append(Diagnostic("G3-SAMPLE-TYPE", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid}: data.{fname} expected number, got {type(val).__name__}", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
            if tstype == "string" and not isinstance(val, str):
                diags.append(Diagnostic("G3-SAMPLE-TYPE", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid}: data.{fname} expected string, got {type(val).__name__}", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
            go_spec = go_json_by_name.get(fname)
            if go_spec:
                gtype = str(go_spec.get("type", ""))
                if gtype in ("float64", "int", "int64") and (isinstance(val, bool) or not isinstance(val, (int, float))):
                    diags.append(Diagnostic("G3-SAMPLE-TYPE", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid}: data.{fname} expected Go {gtype}, got {type(val).__name__}", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
                if gtype == "string" and not isinstance(val, str):
                    diags.append(Diagnostic("G3-SAMPLE-TYPE", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid}: data.{fname} expected Go string, got {type(val).__name__}", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
        for unit in sample_rule.get("units", []) or []:
            ok, val = _get_path(sample, unit.get("path", ""))
            if not ok:
                diags.append(Diagnostic("G3-SAMPLE-UNIT", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid}: missing unit field {unit.get('path')}", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
                continue
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                diags.append(Diagnostic("G3-SAMPLE-UNIT", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid}: {unit.get('path')} must be numeric", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))
                continue
            lo, hi = unit.get("min"), unit.get("max")
            if (lo is not None and val < lo) or (hi is not None and val > hi):
                diags.append(Diagnostic("G3-SAMPLE-UNIT", "violation", "G3-SHARED-SAMPLE", f"shared sample {sid}: {unit.get('path')}={val} outside {unit.get('unit')} bounds [{lo}, {hi}]", ticket=sample_rule.get("ticket", ""), symbol=sid, file=rel_path))


def check_temporal(manifest: Dict[str, Any], py: Dict[str, Any], diags: List[Diagnostic]) -> None:
    exceptions = manifest.get("temporal_exceptions", [])
    for rule in manifest.get("temporal_rules", []):
        rid = rule["id"]
        kind = rule["kind"]
        if kind == "db_date_derivation":
            pat = re.compile(rule.get("name_pattern", ""), re.I)
            for f in (py.get("files") or []):
                for fn in (f.get("functions") or []):
                    if not pat.search(fn["name"]):
                        continue
                    if not any(ev.get("kind") == "db_query" for ev in fn.get("events", [])):
                        continue
                    sym = fn["symbol"]
                    ex = next((x for x in exceptions if x.get("rule") == rid and x.get("symbol") == sym), None)
                    if ex:
                        diags.append(Diagnostic("OLD-DEBT-TIME", "debt", rid, f"registered legacy DB-derived trade date in {sym} ({fn['file']}:{fn['line']})", ticket=ex.get("ticket", ""), symbol=sym, file=fn["file"], line=fn["line"]))
                    else:
                        diags.append(Diagnostic("G4-TIME-DATE", "violation", rid, f"DB query used to derive trading date in {sym}; owner={rule.get('owner')}; fix={rule.get('exit')}", ticket=rule.get("ticket", ""), symbol=sym, file=fn["file"], line=fn["line"]))
        elif kind == "implicit_latest_model":
            for f in (py.get("files") or []):
                for fn in (f.get("functions") or []):
                    sym = fn["symbol"]
                    hits = []
                    for ev in (fn.get("events") or []):
                        if ev.get("kind") == "load_model":
                            kwargs = ev.get("kwargs", [])
                            if ev.get("argc", 0) == 0 and "model_path" not in kwargs:
                                hits.append((ev.get("line", fn["line"]), "load_model() without explicit model path"))
                        if ev.get("kind") == "glob" and "model" in str(ev.get("arg", "")) and "*.pkl" in str(ev.get("arg", "")):
                            hits.append((ev.get("line", fn["line"]), f"latest model glob {ev.get('arg')}"))
                    for line, reason in hits:
                        ex = next((x for x in exceptions if x.get("rule") == rid and x.get("symbol") == sym), None)
                        if ex:
                            diags.append(Diagnostic("OLD-DEBT-TIME", "debt", rid, f"registered implicit latest-model load in {sym}: {reason} ({fn['file']}:{line})", ticket=ex.get("ticket", ""), symbol=sym, file=fn["file"], line=line))
                        else:
                            diags.append(Diagnostic("G4-TIME-MODEL", "violation", rid, f"implicit latest-model load in {sym}: {reason}; owner={rule.get('owner')}; fix={rule.get('exit')}", ticket=rule.get("ticket", ""), symbol=sym, file=fn["file"], line=line))


def validate_governance(manifest: Dict[str, Any], manifest_path: Path, baseline: Dict[str, Any], snapshot: Dict[str, Any], root: Path, diags: List[Diagnostic]) -> None:
    def gov(code: str, rule: str, msg: str, **kw: Any) -> None:
        diags.append(Diagnostic(code, "governance", rule, msg, **kw))

    tickets = manifest.get("tickets", {})
    if not tickets:
        gov("G6-MANIFEST", "G6-SYNC", "manifest.tickets is empty")
    for tid, t in tickets.items():
        if not isinstance(t, dict) or not t.get("url"):
            gov("G6-TICKET", "G6-SYNC", f"ticket {tid} missing URL")
    layers = manifest.get("layers", {})
    rule_ids = set()
    for tr in manifest.get("temporal_rules", []):
        tid = tr.get("id", "")
        if not tid or tid in rule_ids:
            gov("G6-RULE", "G6-SYNC", f"duplicate or missing temporal rule id: {tid}")
        rule_ids.add(tid)
        if tr.get("ticket") not in tickets or not tr.get("owner") or not tr.get("exit"):
            gov("G6-RULE", "G6-SYNC", f"temporal rule {tid} needs known ticket, owner and exit")
    for rule in manifest.get("dependency_rules", []):
        rid = rule.get("id", "")
        if not rid or rid in rule_ids:
            gov("G6-RULE", "G6-SYNC", f"duplicate or missing dependency rule id: {rid}")
        rule_ids.add(rid)
        if rule.get("ticket") not in tickets:
            gov("G6-RULE", "G6-SYNC", f"rule {rid} references unknown ticket {rule.get('ticket')}")
        if not rule.get("owner") or not rule.get("exit"):
            gov("G6-RULE", "G6-SYNC", f"rule {rid} needs owner and exit condition")
        if rule.get("analyzer") not in layers:
            gov("G6-RULE", "G6-SYNC", f"rule {rid} unknown analyzer {rule.get('analyzer')}")
            continue
        known = set(layers[rule["analyzer"]].keys())
        for side in ("from", "forbid"):
            vals = rule.get(side, [])
            if not isinstance(vals, list) or not vals:
                gov("G6-RULE", "G6-SYNC", f"rule {rid} missing {side} layers")
            for v in vals:
                if v not in known:
                    gov("G6-RULE", "G6-SYNC", f"rule {rid} {side} references unknown layer {v}")

    def check_exact_identity(value: str, field: str, where: str) -> None:
        if not value or "*" in value or "?" in value:
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} {field} must be an exact identity without wildcard: {value!r}")

    for table, owners in manifest.get("table_owners", {}).items():
        for symbol in owners.get("python_symbols", []):
            check_exact_identity(table, "table", "symbol-level owner")
            check_exact_identity(symbol, "symbol", f"writer of {table}")
            if ":" not in symbol or owners.get("ticket") not in tickets:
                gov("G6-OWNER", "G6-SYNC", f"writer of {table} must name a symbol and known ticket")
    for ex in manifest.get("dependency_exceptions", []):
        where = f"dependency exception {ex.get('from')}->{ex.get('to')}"
        if ex.get("rule") not in rule_ids:
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} references unknown rule {ex.get('rule')}")
        if ex.get("ticket") not in tickets or not ex.get("exit"):
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} requires known ticket and exit condition")
        if ex.get("analyzer") not in layers:
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} unknown analyzer")
        for fld in ("from", "to", "file"):
            if fld == "file" and not ex.get(fld):
                continue
            check_exact_identity(str(ex.get(fld, "")), fld, where)
        if "line" in ex:
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} must not pin source line numbers")
        if ex.get("file") and not (root / ex["file"]).exists():
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} references missing file {ex['file']}")
    for ex in manifest.get("table_exceptions", []):
        where = f"table exception {ex.get('table')}:{ex.get('symbol')}"
        check_exact_identity(str(ex.get("table", "")), "table", where)
        check_exact_identity(str(ex.get("symbol", "")), "symbol", where)
        if ex.get("ticket") not in tickets or not ex.get("exit"):
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} requires known ticket and exit condition")
        if ":" not in str(ex.get("symbol", "")):
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} symbol must include module:function/class identity")
        if "line" in ex:
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} must not pin source line numbers")
    for ex in manifest.get("temporal_exceptions", []):
        where = f"temporal exception {ex.get('symbol')}"
        check_exact_identity(str(ex.get("symbol", "")), "symbol", where)
        if ex.get("rule") not in rule_ids:
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} unknown rule")
        if ex.get("ticket") not in tickets or not ex.get("exit"):
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} requires known ticket and exit condition")
        if "line" in ex:
            gov("G6-EXCEPTION", "G6-SYNC", f"{where} must not pin source line numbers")
    for item in manifest.get("file_writer_owners", []):
        where = f"file writer owner {item.get('symbol')}"
        check_exact_identity(str(item.get("symbol", "")), "symbol", where)
        if item.get("ticket") not in tickets or not item.get("exit"):
            gov("G6-OWNER", "G6-SYNC", f"{where} requires known ticket and exit condition")
        if ":" not in str(item.get("symbol", "")):
            gov("G6-OWNER", "G6-SYNC", f"{where} symbol must include module:function/class identity")
    if baseline.get("format") != 1:
        gov("G6-BASELINE", "G6-SYNC", "dependency baseline missing or unsupported format")
    if snapshot.get("format") != 1:
        gov("G6-CONTRACT", "G6-SYNC", "contracts snapshot missing or unsupported format")
    if snapshot.get("version") != manifest.get("version"):
        gov("G6-CONTRACT", "G6-SYNC", f"contracts snapshot version {snapshot.get('version')} != manifest version {manifest.get('version')}")
    spec_path = root / manifest.get("spec_path", "")
    if not spec_path.exists():
        gov("G6-SPEC", "G6-SYNC", f"architecture checks spec missing: {manifest.get('spec_path')}")
    else:
        text = spec_path.read_text(encoding="utf-8")
        for needle in ("增量架构约束", "A1", "A2"):
            if needle not in text:
                gov("G6-SPEC", "G6-SYNC", f"architecture checks spec missing scenario/requirement marker: {needle}")


def main() -> int:
    ap = argparse.ArgumentParser(description="StockAdvisor architecture gate (XUE-23)")
    ap.add_argument("--root", default=".", help="repository root")
    ap.add_argument("--manifest", default=str(THIS_DIR / "manifest.json"))
    ap.add_argument("--json", action="store_true", help="emit JSON report")
    ap.add_argument("--no-runtime", action="store_true", help="skip temp-DB runtime probe (not for CI)")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    manifest_path = Path(args.manifest).resolve()
    diags: List[Diagnostic] = []

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(json.dumps({"exit_code": EXIT_GOVERNANCE, "diagnostics": [{"code": "G6-MANIFEST", "severity": "governance", "rule": "G6-SYNC", "message": f"cannot load manifest: {exc}"}]}, ensure_ascii=False, indent=2))
        return EXIT_GOVERNANCE
    contracts_path = root / manifest.get("contracts_file", "tools/architecture/contracts.json")
    baseline_path = root / manifest.get("edge_baseline_file", "tools/architecture/dependency_baseline.json")
    try:
        snapshot = json.loads(contracts_path.read_text(encoding="utf-8"))
    except Exception as exc:
        snapshot = {}
        diags.append(Diagnostic("G6-CONTRACT", "governance", "G6-SYNC", f"cannot load contracts snapshot {contracts_path}: {exc}"))
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    except Exception as exc:
        baseline = {}
        diags.append(Diagnostic("G6-BASELINE", "governance", "G6-SYNC", f"cannot load dependency baseline {baseline_path}: {exc}"))

    validate_governance(manifest, manifest_path, baseline, snapshot, root, diags)

    py, go, graph, ts = load_extractors(root, diags)
    if py and go and graph is not None and ts:
        edges = build_dependency_edges(py, go, graph, ts, diags, root, manifest)
        check_dependencies(manifest, baseline, edges, diags)
        check_external(manifest, py, go, ts, diags)
        check_writes(manifest, py, go, diags)
        if snapshot:
            check_contracts(manifest, snapshot, py, go, ts, diags)
            check_shared_samples(manifest, snapshot, root, diags)
        check_temporal(manifest, py, diags)

    runtime_info: Dict[str, Any] = {}
    if not args.no_runtime and py and go and ts and (root / "app").is_dir():
        runtime_info = runtime_guard.run_probe(root, manifest_path)
        if not runtime_info.get("ok"):
            diags.append(Diagnostic("G2-RUNTIME-GUARD", "unable", "G2-RUNTIME", f"temporary SQLite runtime authorization probe failed: {json.dumps(runtime_info, ensure_ascii=False)[:900]}"))

    # Deduplicate identical diagnostic tuples.
    seen = set()
    unique: List[Diagnostic] = []
    for d in diags:
        key = (d.code, d.severity, d.rule, d.ticket, d.symbol, tuple(d.path), d.file, d.line, d.message)
        if key in seen:
            continue
        seen.add(key)
        unique.append(d)
    diags = unique
    severities = {d.severity for d in diags}
    if "governance" in severities:
        code = EXIT_GOVERNANCE
    elif "unable" in severities:
        code = EXIT_UNCHECKABLE
    elif "violation" in severities:
        code = EXIT_VIOLATION
    else:
        code = EXIT_OK
    report = {
        "exit_code": code,
        "root": str(root),
        "manifest_version": manifest.get("version"),
        "counts": {
            "violation": sum(1 for d in diags if d.severity == "violation"),
            "governance": sum(1 for d in diags if d.severity == "governance"),
            "unable": sum(1 for d in diags if d.severity == "unable"),
            "debt": sum(1 for d in diags if d.severity == "debt"),
            "info": sum(1 for d in diags if d.severity == "info"),
        },
        "runtime": runtime_info,
        "diagnostics": [d.as_dict() for d in diags],
        "limitations": manifest.get("limitations", []),
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"architecture gate: exit={code} violations={report['counts']['violation']} unable={report['counts']['unable']} governance={report['counts']['governance']} debt={report['counts']['debt']}")
        for d in diags:
            if d.severity in ("violation", "unable", "governance"):
                loc = f" [{d.file}:{d.line}]" if d.file else ""
                chain = f" chain={' -> '.join(d.path)}" if d.path else ""
                print(f"  {d.severity.upper()} {d.code} rule={d.rule} ticket={d.ticket or '-'} symbol={d.symbol or '-'}{loc}{chain}\n    {d.message}")
        debt = [d for d in diags if d.severity == "debt"]
        if debt:
            print(f"  old debt preserved: {len(debt)} registered item(s)")
        if runtime_info:
            print(f"  runtime temp-db probe: ok={runtime_info.get('ok')} allowed={runtime_info.get('allowed_write')} denied_unowned={runtime_info.get('denied_unowned')} denied_wrong_table={runtime_info.get('denied_wrong_table')}")
        for lim in manifest.get("limitations", []):
            print(f"  scope: {lim}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
