import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const sonarRequire = createRequire(require.resolve("eslint-plugin-sonarjs/package.json"));
const ts = sonarRequire("typescript");
const files = JSON.parse(readFileSync(0, "utf8"));
const result = Object.create(null);

for (const file of files) {
  const source = ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true);
  const classes = [];
  const functions = [];
  const signatures = [];
  visit(source, [], []);
  result[file] = [classes, functions.concat(signatures)];

  function line(position) {
    return source.getLineAndCharacterOfPosition(position).line + 1;
  }

  function visit(node, scope, owner) {
    if (ts.isClassLike(node)) {
      scope = owner = [...scope, node.name?.text ?? node.parent?.name?.getText(source) ?? ""];
      classes.push([line(node.getStart(source)), line(node.end - 1), owner]);
    } else if (ts.isFunctionLike(node)) {
      if (node.body) record(functions, node, owner);
      else if (isOverloadSignature(node)) record(signatures, node, null);
      scope = [...scope, node.name?.getText(source) ?? ""];
    } else if (ts.isModuleDeclaration(node)) {
      scope = [...scope, node.name?.getText(source) ?? ""];
    }
    ts.forEachChild(node, (child) => visit(child, scope, owner));
  }

  function record(rows, node, owner) {
    const name = functionName(node, source);
    if (name === undefined) return;
    const first = line((node.name ?? node).getStart(source));
    rows.push([first, line(node.end - 1), name, owner]);
  }
}

function isOverloadSignature(node) {
  return ts.isFunctionDeclaration(node) || ts.isMethodDeclaration(node)
    || ts.isConstructorDeclaration(node);
}

function functionName(node, source) {
  if (ts.isConstructorDeclaration(node)) return "constructor";
  if (!node.name) return bindingName(node, source);
  const name = node.name.getText(source);
  if (ts.isGetAccessorDeclaration(node)) return `get ${name}`;
  if (ts.isSetAccessorDeclaration(node)) return `set ${name}`;
  return name;
}

function bindingName(node, source) {
  let parent = node.parent;
  while (parent && (
    ts.isParenthesizedExpression(parent) || ts.isAsExpression(parent)
    || ts.isSatisfiesExpression(parent) || ts.isTypeAssertionExpression(parent)
    || ts.isNonNullExpression(parent)
  )) {
    parent = parent.parent;
  }
  return parent?.name?.getText(source);
}

process.stdout.write(JSON.stringify(result));
