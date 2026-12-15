import { promises as fs } from "node:fs";

const readFile = fs.readFile;
fs.readFile = async function readStrykerSetup(file, options) {
  const source = await readFile.call(this, file, options);
  const path = String(file).replaceAll("\\", "/");
  if (
    typeof source !== "string" ||
    !path.includes("/@stryker-mutator/vitest-runner/") ||
    !path.endsWith("/stryker-setup.js")
  ) {
    return source;
  }
  // No hits means empty coverage, not that coverage analysis was disabled.
  return source.replaceAll(
    "meta.mutantCoverage = ns.mutantCoverage;",
    "meta.mutantCoverage = ns.mutantCoverage ?? { static: {}, perTest: {} };",
  );
};
