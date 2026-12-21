package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/format"
	"go/parser"
	"go/printer"
	"go/token"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

type Import struct {
	Path string `json:"path"`
	Line int    `json:"line"`
}

type Call struct {
	Callee string `json:"callee"`
	Line   int    `json:"line"`
}

type Write struct {
	File   string `json:"file"`
	Pkg    string `json:"pkg"`
	Symbol string `json:"symbol"`
	Line   int    `json:"line"`
	Kind   string `json:"kind"`
	Target string `json:"target"`
	Detail string `json:"detail"`
}

type Function struct {
	Pkg    string `json:"pkg"`
	Symbol string `json:"symbol"`
	File   string `json:"file"`
	Line   int    `json:"line"`
	Calls  []Call `json:"calls"`
}

type FileInfo struct {
	File     string   `json:"file"`
	Pkg      string   `json:"pkg"`
	Imports  []Import `json:"imports"`
	Function []string `json:"functions"`
}

type Contract struct {
	Kind   string                 `json:"kind"`
	File   string                 `json:"file"`
	Fields map[string]any         `json:"fields,omitempty"`
	Value  string                 `json:"value,omitempty"`
	Values []string               `json:"values,omitempty"`
	Extra  map[string]interface{} `json:"extra,omitempty"`
}

type Result struct {
	Module     string              `json:"module"`
	ModuleDir  string              `json:"module_dir"`
	Files      []FileInfo          `json:"files"`
	Functions  []Function          `json:"functions"`
	Writes     []Write             `json:"writes"`
	Contracts  map[string]Contract `json:"contracts"`
	ParseError string              `json:"parse_error,omitempty"`
}

var sqlRe = regexp.MustCompile(`(?i)\b(INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM|CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?|ALTER\s+TABLE)\s+([a-zA-Z_][\w.]*)`)
var copyRe = regexp.MustCompile(`(?is)\bCOPY\b.*?\bTO\s+'([^']+)'`)

func normalize(s string) string {
	return strings.Join(strings.Fields(s), " ")
}

func exprText(fset *token.FileSet, e ast.Node) string {
	var buf bytes.Buffer
	_ = printer.Fprint(&buf, fset, e)
	return normalize(buf.String())
}

func receiverName(fn *ast.FuncDecl) string {
	if fn.Recv == nil || len(fn.Recv.List) == 0 {
		return ""
	}
	t := fn.Recv.List[0].Type
	if star, ok := t.(*ast.StarExpr); ok {
		t = star.X
	}
	if id, ok := t.(*ast.Ident); ok {
		return id.Name
	}
	if ix, ok := t.(*ast.IndexExpr); ok {
		if id, ok := ix.X.(*ast.Ident); ok {
			return id.Name
		}
	}
	return ""
}

func main() {
	root := "server-go"
	if len(os.Args) > 1 {
		root = os.Args[1]
	}
	absRoot, err := filepath.Abs(root)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(3)
	}
	modPath := ""
	if raw, err := os.ReadFile(filepath.Join(absRoot, "go.mod")); err == nil {
		for _, line := range strings.Split(string(raw), "\n") {
			line = strings.TrimSpace(line)
			if strings.HasPrefix(line, "module ") {
				modPath = strings.TrimSpace(strings.TrimPrefix(line, "module "))
				break
			}
		}
	}
	res := Result{Module: modPath, ModuleDir: root, Files: []FileInfo{}, Functions: []Function{}, Writes: []Write{}, Contracts: map[string]Contract{}}
	fset := token.NewFileSet()
	var paths []string
	_ = filepath.Walk(absRoot, func(path string, info os.FileInfo, err error) error {
		if err != nil {
			return err
		}
		if info.IsDir() {
			if info.Name() == "vendor" || strings.HasPrefix(info.Name(), ".") {
				return filepath.SkipDir
			}
			return nil
		}
		if strings.HasSuffix(path, ".go") && !strings.HasSuffix(path, "_test.go") {
			paths = append(paths, path)
		}
		return nil
	})
	sort.Strings(paths)
	for _, path := range paths {
		rel, _ := filepath.Rel(absRoot, path)
		relSlash := filepath.ToSlash(rel)
		dir := filepath.ToSlash(filepath.Dir(rel))
		pkgImport := modPath
		if dir != "." {
			pkgImport = modPath + "/" + dir
		}
		f, err := parser.ParseFile(fset, path, nil, 0)
		if err != nil {
			res.ParseError = fmt.Sprintf("%s: %v", relSlash, err)
			continue
		}
		fi := FileInfo{File: "server-go/" + relSlash, Pkg: pkgImport, Imports: []Import{}, Function: []string{}}
		for _, imp := range f.Imports {
			p, _ := strconv.Unquote(imp.Path.Value)
			fi.Imports = append(fi.Imports, Import{Path: p, Line: fset.Position(imp.Pos()).Line})
		}
		for _, decl := range f.Decls {
			if gen, ok := decl.(*ast.GenDecl); ok {
				if strings.HasSuffix(pkgImport, "/internal/model") {
					parseContracts(fset, fi.File, gen, res.Contracts)
				}
				continue
			}
			fn, ok := decl.(*ast.FuncDecl)
			if !ok {
				continue
			}
			recv := receiverName(fn)
			name := fn.Name.Name
			if recv != "" {
				name = recv + "." + name
			}
			symbol := pkgImport + ":" + name
			fi.Function = append(fi.Function, name)
			function := Function{Pkg: pkgImport, Symbol: symbol, File: fi.File, Line: fset.Position(fn.Pos()).Line, Calls: []Call{}}
			seenTargets := map[string]bool{}
			ast.Inspect(fn, func(n ast.Node) bool {
				switch x := n.(type) {
				case *ast.CallExpr:
					if x.Fun != nil {
						callee := exprText(fset, x.Fun)
						function.Calls = append(function.Calls, Call{Callee: callee, Line: fset.Position(x.Pos()).Line})
						last := callee
						if ix := strings.LastIndex(last, "."); ix >= 0 {
							last = last[ix+1:]
						}
						switch last {
						case "WriteFile", "Create", "CreateTemp", "OpenFile", "MkdirAll", "Mkdir", "Remove", "RemoveAll", "Rename":
							detail := exprText(fset, x)
							kind := "file_write"
							if last == "MkdirAll" || last == "Mkdir" {
								kind = "dir_create"
							} else if last == "Remove" || last == "RemoveAll" {
								kind = "file_delete"
							} else if last == "Rename" {
								kind = "file_rename"
							}
							res.Writes = append(res.Writes, Write{
								File: fi.File, Pkg: pkgImport, Symbol: symbol, Line: fset.Position(x.Pos()).Line,
								Kind: kind, Target: detail, Detail: detail,
							})
						case "Command", "CommandContext":
							detail := exprText(fset, x)
							res.Writes = append(res.Writes, Write{
								File: fi.File, Pkg: pkgImport, Symbol: symbol, Line: fset.Position(x.Pos()).Line,
								Kind: "process_exec", Target: detail, Detail: detail,
							})
						}
					}
				case *ast.BasicLit:
					if x.Kind == token.STRING {
						s, err := strconv.Unquote(x.Value)
						if err == nil {
							ms := sqlRe.FindAllStringSubmatch(s, -1)
							for _, m := range ms {
								target := m[2]
								if strings.EqualFold(target, "SET") || strings.EqualFold(target, "VALUES") {
									continue
								}
								if ix := strings.LastIndex(target, "."); ix >= 0 {
									target = target[ix+1:]
								}
								key := fmt.Sprintf("%s|%s", target, m[1])
								if seenTargets[key] {
									continue
								}
								seenTargets[key] = true
								res.Writes = append(res.Writes, Write{
									File: fi.File, Pkg: pkgImport, Symbol: symbol, Line: fset.Position(x.Pos()).Line,
									Kind: "sql_write", Target: target, Detail: normalize(s)[:min(len(normalize(s)), 300)],
								})
							}
							for _, m := range copyRe.FindAllStringSubmatch(s, -1) {
								res.Writes = append(res.Writes, Write{
									File: fi.File, Pkg: pkgImport, Symbol: symbol, Line: fset.Position(x.Pos()).Line,
									Kind: "file_copy", Target: m[1], Detail: normalize(s)[:min(len(normalize(s)), 300)],
								})
							}
						}
					}
				}
				return true
			})
			res.Functions = append(res.Functions, function)
			if strings.HasSuffix(pkgImport, "/internal/indicators") {
				switch fn.Name.Name {
				case "computeSentimentV1":
					var buf bytes.Buffer
					_ = format.Node(&buf, fset, fn)
					res.Contracts["go.formula.market.sentiment.v1"] = Contract{
						Kind: "formula", File: fi.File, Value: normalize(buf.String()),
					}
				case "computeSentimentV2":
					var buf bytes.Buffer
					_ = format.Node(&buf, fset, fn)
					res.Contracts["go.formula.market.sentiment.v2"] = Contract{
						Kind: "formula", File: fi.File, Value: normalize(buf.String()),
					}
				}
			}
		}
		res.Files = append(res.Files, fi)
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetEscapeHTML(false)
	_ = enc.Encode(res)
	if res.ParseError != "" {
		os.Exit(3)
	}
}

func parseContracts(fset *token.FileSet, file string, gen *ast.GenDecl, contracts map[string]Contract) {
	for _, spec := range gen.Specs {
		switch sp := spec.(type) {
		case *ast.TypeSpec:
			if st, ok := sp.Type.(*ast.StructType); ok && sp.Name.IsExported() {
				fields := map[string]any{}
				if st.Fields != nil {
					for _, field := range st.Fields.List {
						tag := ""
						if field.Tag != nil {
							tag, _ = strconv.Unquote(field.Tag.Value)
						}
						ft := exprText(fset, field.Type)
						for _, nm := range field.Names {
							if nm.IsExported() {
								fields[nm.Name] = map[string]any{"type": ft, "tag": tag}
							}
						}
					}
				}
				contracts["go.model."+sp.Name.Name] = Contract{Kind: "struct", File: file, Fields: fields}
			}
		case *ast.ValueSpec:
			for i, nm := range sp.Names {
				if !nm.IsExported() {
					continue
				}
				typeName := ""
				if id, ok := sp.Type.(*ast.Ident); ok {
					typeName = id.Name
				}
				if i < len(sp.Values) {
					v := exprText(fset, sp.Values[i])
					contracts["go.const."+typeName+"."+nm.Name] = Contract{Kind: "const", File: file, Value: v}
				}
			}
		}
	}
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}
