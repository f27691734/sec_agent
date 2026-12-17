"use strict";

// Use the pinned skill's path/JSON guards without invoking its full-audit CLI.
// Both arguments are server-created directories. No module is loaded from source.
const [dir, repo, standards] = process.argv.slice(2);
const api = require(dir + "/validate-coverage-ledger.cjs");
const { runStandards } = require(dir + "/standards-coverage.cjs");
process.exitCode = runStandards({
  repo, standards, plan: !standards, scope: [], parent: "coordinator",
}, api);
