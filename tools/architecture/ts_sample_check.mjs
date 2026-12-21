// Compile a shared sample JSON against the real TS public contracts.
// Usage: node tools/architecture/ts_sample_check.mjs <client-dir> <sample-json>
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { createRequire } from "node:module";

const clientDir = path.resolve(process.argv[2] || ".");
const samplePath = path.resolve(process.argv[3] || "");
const tsPath = path.join(clientDir, "node_modules", "typescript");
if (!fs.existsSync(tsPath) || !fs.existsSync(samplePath)) {
  console.error("missing TypeScript compiler or sample JSON");
  process.exit(3);
}
const require = createRequire(path.join(clientDir, "package.json"));
const ts = require(tsPath);
const sample = JSON.parse(fs.readFileSync(samplePath, "utf8"));
const generated = path.join(clientDir, "src", "__arch_shared_sample_check.ts");
const lit = JSON.stringify(sample, null, 2);
const source = `import type { WSEnvelope, SentimentPoint } from "./types/api";\n\nexport const sharedSample: WSEnvelope<SentimentPoint> = ${lit};\nexport const blink_rate: number = sharedSample.data.blink_rate;\nexport const sentiment_score: number | null = sharedSample.data.sentiment_score;\n`;
fs.writeFileSync(generated, source, "utf8");
try {
  const options = {
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.ESNext,
    moduleResolution: ts.ModuleResolutionKind.Bundler,
    strict: true,
    noEmit: true,
    skipLibCheck: true,
    allowImportingTsExtensions: true,
    types: [],
  };
  const apiFile = path.join(clientDir, "src", "types", "api.ts");
  const program = ts.createProgram([apiFile, generated], options);
  const diags = [
    ...program.getSyntacticDiagnostics(),
    ...program.getSemanticDiagnostics(),
  ].filter((d) => d.file && (d.file.fileName === generated || d.file.fileName === apiFile));
  if (diags.length > 0) {
    for (const d of diags) {
      const pos = d.file ? d.file.getLineAndCharacterOfPosition(d.start || 0) : { line: 0, character: 0 };
      console.error(`${path.relative(clientDir, d.file.fileName)}:${pos.line + 1}:${pos.character + 1} ${ts.flattenDiagnosticMessageText(d.messageText, "\n")}`);
    }
    process.exit(2);
  }
  console.log(JSON.stringify({ ok: true, sample: samplePath, ts_version: ts.version }));
} finally {
  try { fs.unlinkSync(generated); } catch {}
}
