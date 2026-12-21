import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const sonarRequire = createRequire(require.resolve("eslint-plugin-sonarjs/package.json"));
const ts = sonarRequire("typescript");
const files = JSON.parse(readFileSync(0, "utf8"));
const result = Object.create(null);

for (const file of files) {
  const source = ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.Latest);
  const spans = [];
  visit(source, []);
  result[file] = spans;

  function visit(node, scope) {
    if (ts.isClassLike(node)) {
      scope = [...scope, node.name?.text ?? node.parent?.name?.getText(source) ?? ""];
      const first = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
      const last = source.getLineAndCharacterOfPosition(node.end - 1).line + 1;
      spans.push([first, last, scope]);
    } else if (ts.isFunctionLike(node) || ts.isModuleDeclaration(node)) {
      scope = [...scope, node.name?.getText(source) ?? ""];
    }
    ts.forEachChild(node, (child) => visit(child, scope));
  }
}

process.stdout.write(JSON.stringify(result));
