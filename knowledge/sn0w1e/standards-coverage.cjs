"use strict";

// The standards dimension is streamed alongside (not embedded in) the existing
// bounded JSON ledger. Rebuild its expected rows independently of agent output.
const fs = require("node:fs");
const path = require("node:path");
const { createHash } = require("node:crypto");
const { TextDecoder, isDeepStrictEqual } = require("node:util");
const { openTarget, readOpen } = require("./target-files.cjs");
const { openWithoutFollowing } = require("./safe-open.cjs");

const RULES = Array.from({ length: 10 }, (_, i) => "SC-ORG-" + String(i + 1).padStart(2, "0"));
const BLOCK_LINES = 400;
const MAX_FILE_BYTES = 16 * 1024 * 1024;
const MAX_ROW_BYTES = 1024 * 1024;
const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const object = value => !!value && typeof value === "object" && !Array.isArray(value);
const exact = (value, fields) => object(value) && Object.keys(value).length === fields.length &&
  fields.every(key => Object.hasOwn(value, key));

class CoverageError extends Error {}
function check(ok, message) {
  if (!ok) throw new CoverageError(message);
}

function* inventory(root, prefix, scope, api) {
  const dir = path.join(root, prefix);
  check(fs.lstatSync(dir).isDirectory(), "source directory changed");
  const names = fs.readdirSync(dir, { encoding: "buffer" }).map(name => utf8.decode(name)).sort();
  for (const name of names) {
    if (name.toLowerCase() === ".git") continue;
    const rel = prefix ? prefix + "/" + name : name;
    if (scope.length && !scope.some(p => p === rel || p.startsWith(rel + "/") || rel.startsWith(p + "/"))) continue;
    check(api.isSafeRelativePath(rel), "unsupported source path in inventory");
    const stat = fs.lstatSync(path.join(root, rel));
    if (stat.isDirectory()) {
      yield* inventory(root, rel, scope, api);
      continue;
    }
    const opened = openTarget(root, rel);
    if (opened.skip) {
      yield { path: rel, gap: opened.skip };
      continue;
    }
    let data;
    try {
      data = readOpen(opened.fd, opened.size, MAX_FILE_BYTES);
    } finally {
      fs.closeSync(opened.fd);
    }
    if (data.skip) {
      yield { path: rel, gap: data.skip };
      continue;
    }
    const file = { path: rel, sha256: digest(data.buffer) };
    if (!data.buffer.length) {
      yield { ...file, empty: true };
      continue;
    }
    let text;
    try {
      text = utf8.decode(data.buffer);
    } catch {
      yield { ...file, classification: "non-utf8" };
      continue;
    }
    if (text.includes("\0")) {
      yield { ...file, classification: "contains-nul" };
      continue;
    }
    // Count physical lines, including blank and comment lines. A terminal
    // newline terminates the last line and does not create an extra one.
    let lines = /[\r\n]$/.test(text) ? 0 : 1;
    for (let i = 0; i < text.length; i++) {
      if (text[i] === "\n" || (text[i] === "\r" && text[i + 1] !== "\n")) lines++;
    }
    for (let start = 1; start <= lines; start += BLOCK_LINES) {
      yield { ...file, start, end: Math.min(lines, start + BLOCK_LINES - 1) };
    }
  }
}

function* plan(opts, api) {
  const root = fs.realpathSync(opts.repo);
  const scope = [...new Set(opts.scope)].sort();
  check(scope.every(p => api.isSafeRelativePath(p) && !p.split("/").some(s => s.toLowerCase() === ".git")),
    "expected repository-relative scope paths");
  const policy = fs.readFileSync(path.join(__dirname, "SECURITY-STANDARDS.md"));
  const ids = [...utf8.decode(policy).matchAll(/^## (SC-ORG-\d+) /gm)].map(match => match[1]);
  check(isDeepStrictEqual(ids, RULES), "missing, reordered or duplicate policy sections");
  yield { policy_sha256: digest(policy), scope, rules: RULES };
  const missing = new Set(scope);
  for (const row of inventory(root, "", scope, api)) {
    for (const p of missing) if (row.path === p || row.path.startsWith(p + "/")) missing.delete(p);
    yield row;
  }
  check(!missing.size, "scope includes a missing or empty path");
}

// One bounded object at a time. Never echo a source line, submitted value,
// parser exception, or diagnostic supplied by the target.
function* readRows(file, api) {
  const fd = openWithoutFollowing(file, { label: "standards" });
  try {
    const chunk = Buffer.alloc(65536);
    let tail = "";
    const decoder = new TextDecoder("utf-8", { fatal: true });
    for (;;) {
      const n = fs.readSync(fd, chunk, 0, chunk.length, null);
      const rows = (tail + decoder.decode(chunk.subarray(0, n), { stream: !!n })).split("\n");
      tail = n ? rows.pop() : "";
      check(tail.length <= MAX_ROW_BYTES, "oversized standards row");
      for (const line of rows) {
        if (!n && line === "") break;
        check(Buffer.byteLength(line) <= MAX_ROW_BYTES, "oversized standards row");
        api.preflightJsonText(line);
        yield JSON.parse(line);
      }
      if (!n) return;
    }
  } finally {
    fs.closeSync(fd);
  }
}

function validate(opts, api) {
  const rows = readRows(opts.standards, api);
  const totals = {
    files: 0, completed_files: 0, lines: 0, completed_lines: 0, blocks: 0,
    checks: 0, completed_checks: 0, deviations: 0, gaps: 0, empty: 0, non_text: 0,
    pass: 0, fail: 0, uncertain: 0, not_applicable: 0, pending: 0,
  };
  const prose = v => typeof v === "string" && v.length <= 4096 && api.hasVisibleProse(v);
  const owner = v => api.isSafeAgentId(v) && v !== opts.parent;
  let number = 0;
  let diagnostics = 0;
  function gap(reason) {
    if (++diagnostics <= 100) console.error("Standards row " + number + ": " + reason);
  }
  let fileComplete = false;
  try {
    for (const expected of plan(opts, api)) {
      const row = rows.next().value;
      const where = "standards row " + (++number);
      check(object(row), where + ": missing row");
      const { agent_id, checks, verified_by, non_text_reason, ...identity } = row;
      check(isDeepStrictEqual(identity, expected), where + ": inventory, policy or range mismatch");
      if (!expected.start) {
        if (expected.classification && prose(non_text_reason)) {
          check(exact(row, [...Object.keys(expected), "non_text_reason"]), where + ": unexpected fields");
          totals.non_text++;
        } else {
          check(isDeepStrictEqual(row, expected), where + ": unexpected metadata");
          if (expected.gap || expected.classification) {
            totals.gaps++;
            gap("source unavailable or file classification unresolved");
          }
          if (expected.empty) totals.empty++;
        }
        continue;
      }
      check(!Object.hasOwn(row, "non_text_reason"), where + ": text cannot be excluded");
      if (expected.start === 1) {
        fileComplete = true;
        totals.files++;
        totals.completed_files++;
      }
      totals.blocks++;
      const length = expected.end - expected.start + 1;
      totals.lines += length;
      totals.checks += RULES.length;
      const assigned = Object.hasOwn(row, "checks") || Object.hasOwn(row, "agent_id");
      if (assigned) {
        check(owner(agent_id) && object(checks) && Object.keys(checks).every(id => RULES.includes(id)),
          where + ": invalid owner or rules");
      }
      let complete = true;
      let review = false;
      for (const id of RULES) {
        if (!assigned || !Object.hasOwn(checks, id)) {
          gap(id + " missing");
          totals.pending++;
          complete = false;
          continue;
        }
        const c = checks[id];
        const at = where + " " + id;
        check(exact(c, ["status", "basis", "deviations", "missing"]) && prose(c.basis) &&
          Array.isArray(c.deviations) && Array.isArray(c.missing) && c.missing.every(prose),
          at + ": expected status, basis, deviations and missing facts");
        const seen = new Set();
        for (const d of c.deviations) {
          check(exact(d, ["line", "fact"]) && Number.isInteger(d.line) &&
            d.line >= expected.start && d.line <= expected.end && prose(d.fact),
            at + ": invalid deviation or line outside block");
          const key = JSON.stringify([d.line, d.fact]);
          check(!seen.has(key), at + ": duplicate deviation");
          seen.add(key);
        }
        totals.deviations += c.deviations.length;
        if (c.status === "pending") {
          gap(id + " pending");
          complete = false;
        } else {
          const allowed = c.deviations.length ? ["fail"] :
            c.missing.length ? ["uncertain"] : ["pass", "not_applicable"];
          check(allowed.includes(c.status), at + ": status conflicts with evidence");
          totals.completed_checks++;
        }
        if (c.deviations.length || c.missing.length) review = true;
        totals[c.status]++;
      }
      if (Object.hasOwn(row, "verified_by")) {
        check(assigned && owner(verified_by) && verified_by !== agent_id, where + ": invalid independent verifier");
      } else if (review) {
        gap("independent review missing");
        totals.gaps++;
      }
      if (complete) totals.completed_lines += length;
      else if (fileComplete) {
        fileComplete = false;
        totals.completed_files--;
      }
    }
    check(rows.next().done, "unexpected or duplicate standards row");
  } finally {
    rows.return();
  }
  if (!totals.files) {
    console.error("No reviewable text files in scope");
    totals.gaps++;
  }
  return totals;
}

function runStandards(opts, api) {
  try {
    if (opts.plan) {
      for (const row of plan(opts, api)) console.log(JSON.stringify(row));
      return 0;
    }
    const totals = validate(opts, api);
    console.log("Standards coverage: " + JSON.stringify(totals));
    check(!totals.pending && !totals.gaps, "incomplete standards coverage or independent review");
    return 0;
  } catch (error) {
    console.error("FAIL:", error instanceof CoverageError ? error.message : "cannot safely read standards data or source");
    return 1;
  }
}

module.exports = { runStandards };
