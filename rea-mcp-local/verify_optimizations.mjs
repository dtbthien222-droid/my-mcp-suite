import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { loadRustAccel } from "./dist/native/rustAccelLoader.js";
import { detectVendors } from "./dist/domain/javascript/javascriptStaticAnalysisHelpers.js";
import { parseNativeAotPe } from "./dist/domain/native/nativeAotPe.js";
import { parseNativeAotPe as parseNativeAotPeOrig } from "file:///C:/Users/Th28/AppData/Local/npm-cache/_npx/af752b90495482d7/node_modules/rea-agents/dist/domain/native/nativeAotPe.js";

const FIXTURES =
  "C:\\Users\\Th28\\.gemini\\antigravity\\brain\\3a4f9849-e696-480e-bc94-e5b68ba7a2f8\\scratch\\rea_bench_fixtures";

// 1. Rust addon loads and passes smoke tests
const rust = loadRustAccel();
assert.ok(rust !== null, "Rust napi-rs addon should load");
assert.equal(
  rust.sha256HexFast(Buffer.from("hello")),
  createHash("sha256").update("hello").digest("hex"),
);
assert.deepEqual(
  detectVendors("__webpack_require__ React.createElement"),
  ["webpack", "React"],
);
const estreeRaw = rust.parseJsOxcEstreeJson("const x = 1; export default x;", "test.js");
assert.ok(typeof estreeRaw === "string" && estreeRaw.includes("\"VariableDeclaration\""));

// 2. NativeAOT PE parser parity against original npx implementation
const peBytes = await readFile(`${FIXTURES}\\sample_nativeaot.exe`);
const peSha = createHash("sha256").update(peBytes).digest("hex");
const origPe = parseNativeAotPeOrig(peBytes, peSha, 262144);
const optPe = parseNativeAotPe(peBytes, peSha, 262144);
assert.equal(optPe.summary.status, origPe.summary.status);
assert.equal(optPe.summary.header_address, origPe.summary.header_address);
assert.equal(optPe.summary.method_tables, origPe.summary.method_tables);
assert.deepEqual(optPe.summary.types, origPe.summary.types);
assert.deepEqual(optPe.summary.frozen_strings, origPe.summary.frozen_strings);
assert.deepEqual(optPe.summary.derived_overlay, origPe.summary.derived_overlay);

// 3. Before/After summary equivalence for analyze_javascript_application
const readJson = async (p) => JSON.parse((await readFile(p, "utf8")).replace(/^\uFEFF/, ""));
const beforeJson = await readJson(
  "C:\\Users\\Th28\\.gemini\\antigravity\\brain\\3a4f9849-e696-480e-bc94-e5b68ba7a2f8\\scratch\\rea_before.json",
);
const afterJson = await readJson(
  "C:\\Users\\Th28\\.gemini\\antigravity\\brain\\3a4f9849-e696-480e-bc94-e5b68ba7a2f8\\scratch\\rea_after_final.json",
);
assert.deepEqual(afterJson.mcp.run1_summary.statistics, beforeJson.mcp.run1_summary.statistics);
assert.deepEqual(afterJson.mcp.run1_summary.electron, beforeJson.mcp.run1_summary.electron);
assert.equal(afterJson.mcp.tool_count, beforeJson.mcp.tool_count);

console.log("ALL REA VERIFICATION CHECKS PASSED");
