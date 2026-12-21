// TypeScript compiler API extractor: resolved local import graph + public contracts.
// Usage: node tools/architecture/ts_analyze.mjs <repo-root>
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const root = path.resolve(process.argv[2] || ".");
const clientDir = path.join(root, "client-macos");
const tsPath = path.join(clientDir, "node_modules", "typescript");
if (!fs.existsSync(tsPath)) {
  console.log(JSON.stringify({ errors: ["TypeScript compiler not found at client-macos/node_modules/typescript"], files: [], imports: [], contracts: {} }));
  process.exit(3);
}
const require = createRequire(path.join(clientDir, "package.json"));
const ts = require(tsPath);
const configPath = path.join(clientDir, "tsconfig.json");
const read = ts.readConfigFile(configPath, ts.sys.readFile);
if (read.error) {
  console.log(JSON.stringify({ errors: [ts.flattenDiagnosticMessageText(read.error.messageText, "\n")], files: [], imports: [], contracts: {} }));
  process.exit(3);
}
const parsed = ts.parseJsonConfigFileContent(read.config, ts.sys, clientDir);
const options = { ...parsed.options, noEmit: true };
const program = ts.createProgram(parsed.fileNames, options);
const checker = program.getTypeChecker();
const host = ts.createCompilerHost(options);

const errors = [];
for (const diag of [...program.getSyntacticDiagnostics()]) {
  errors.push(ts.flattenDiagnosticMessageText(diag.messageText, "\n"));
}

const rel = (p) => path.relative(root, p).split(path.sep).join("/");
const files = [];
const imports = [];
const contracts = {};
const externalImports = [];

function normTypeText(text) {
  return text.replace(/\s+/g, " ").replace(/\s*([<>,\[\]|])\s*/g, "$1").trim();
}

function moduleNameFor(file) {
  const r = rel(file);
  return r;
}

for (const sf of program.getSourceFiles()) {
  if (sf.isDeclarationFile) continue;
  const file = sf.fileName;
  if (!file.startsWith(path.join(clientDir, "src"))) continue;
  const fileRel = rel(file);
  files.push({ file: fileRel, module: fileRel });
  const refs = [];
  const addRef = (node, spec) => {
    const pos = sf.getLineAndCharacterOfPosition(node.getStart(sf));
    refs.push({ spec, line: pos.line + 1 });
  };
  const walkImports = (node) => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
      if (node.moduleSpecifier && ts.isStringLiteralLike(node.moduleSpecifier)) {
        addRef(node, node.moduleSpecifier.text);
      }
    } else if (ts.isImportEqualsDeclaration(node)) {
      const mr = node.moduleReference;
      if (ts.isExternalModuleReference(mr) && mr.expression && ts.isStringLiteralLike(mr.expression)) {
        addRef(node, mr.expression.text);
      }
    } else if (ts.isCallExpression(node)) {
      const expr = node.expression;
      const first = node.arguments && node.arguments[0];
      const isDynamic = expr.kind === ts.SyntaxKind.ImportKeyword;
      const isRequire = ts.isIdentifier(expr) && expr.text === "require";
      if ((isDynamic || isRequire) && first && ts.isStringLiteralLike(first)) {
        addRef(node, first.text);
      }
    }
    ts.forEachChild(node, walkImports);
  };
  walkImports(sf);
  for (const imp of refs) {
    const spec = imp.spec;
    const pos = { line: imp.line - 1 };
    const resolved = ts.resolveModuleName(spec, file, options, host).resolvedModule;
    if (!resolved) {
      if (spec.startsWith(".")) {
        if (!/\.(css|scss|less|svg|png|jpg|jpeg|webp|woff2?)$/i.test(spec)) {
          errors.push(`${fileRel}: cannot resolve local import ${spec}`);
        }
      } else {
        externalImports.push({ from: fileRel, module: spec, line: pos.line + 1 });
      }
      continue;
    }
    const target = resolved.resolvedFileName;
    if (target.startsWith(path.join(clientDir, "src"))) {
      imports.push({ from: fileRel, to: rel(target), specifier: spec, line: pos.line + 1 });
    } else {
      externalImports.push({ from: fileRel, module: spec, line: pos.line + 1 });
    }
  }
}

// Public contract: exported interfaces / type aliases under client-macos/src/types
function visitStatements(sf, cb) {
  const visit = (node) => {
    cb(node);
    ts.forEachChild(node, visit);
  };
  visit(sf);
}

for (const sf of program.getSourceFiles()) {
  const file = sf.fileName;
  if (!file.startsWith(path.join(clientDir, "src")) || sf.isDeclarationFile) continue;
  const fileRel = rel(file);
  visitStatements(sf, (node) => {
    if (!ts.isInterfaceDeclaration(node) && !ts.isTypeAliasDeclaration(node) && !ts.isEnumDeclaration(node)) return;
    const exported = node.modifiers?.some((m) => m.kind === ts.SyntaxKind.ExportKeyword);
    if (!exported) return;
    const sym = node.symbol;
    if (!sym) return;
    const name = node.name.text;
    if (ts.isInterfaceDeclaration(node)) {
      const members = {};
      for (const m of node.members) {
        if (ts.isPropertySignature(m) && m.name) {
          const pname = m.name.getText(sf).replace(/^['"]|['"]$/g, "");
          members[pname] = {
            type: normTypeText(m.type ? m.type.getText(sf) : "any"),
            optional: !!m.questionToken,
          };
        } else if (ts.isMethodSignature(m) && m.name) {
          const pname = m.name.getText(sf);
          members[pname] = { type: normTypeText(m.getText(sf)), optional: !!m.questionToken, method: true };
        }
      }
      const extendsList = (node.heritageClauses || []).flatMap((h) => h.types.map((t) => normTypeText(t.getText(sf))));
      contracts[`ts.${name}`] = { kind: "interface", file: fileRel, members, extends: extendsList };
    } else if (ts.isTypeAliasDeclaration(node)) {
      let typeText = normTypeText(node.type.getText(sf));
      if (ts.isUnionTypeNode(node.type) && node.type.types.every((t) => ts.isLiteralTypeNode(t) && ts.isStringLiteral(t.literal))) {
        const values = node.type.types.map((t) => t.literal.text);
        contracts[`ts.${name}`] = { kind: "union", file: fileRel, values };
      } else {
        contracts[`ts.${name}`] = { kind: "alias", file: fileRel, type: typeText };
      }
    } else if (ts.isEnumDeclaration(node)) {
      contracts[`ts.${name}`] = {
        kind: "enum",
        file: fileRel,
        values: node.members.map((m) => m.name.getText(sf)),
      };
    }
  });
}

// Also include @tauri-apps package boundary imports for G5 check.
const result = {
  errors,
  files,
  imports: imports.sort((a, b) => (a.from + a.line).localeCompare(b.from + b.line)),
  external_imports: externalImports,
  contracts,
  typescript_version: ts.version,
};
console.log(JSON.stringify(result));
process.exit(errors.length ? 3 : 0);
