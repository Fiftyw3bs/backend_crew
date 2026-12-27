// ts-resolve-refs.mjs
// Usage: node ts-resolve-refs.mjs <project-root> < /tmp/errors.json > /tmp/errors-with-refs.json
//
// Resolves, per tsc error, the source files that declare the types named in the
// error message. All output paths are normalized to project-root-relative so the
// report stays meaningful on the host and matches recon.json#workspace_dirs[].
import ts from 'typescript';
import fs from 'fs';
import path from 'path';

const projectRoot = path.resolve(process.argv[2] || process.cwd());
const tsconfigPath = path.join(projectRoot, 'tsconfig.json');
const input = JSON.parse(fs.readFileSync(0, 'utf-8'));

function passthrough(reason) {
  console.error(`ts-resolve-refs: ${reason}; passing through`);
  console.log(JSON.stringify(input, null, 2));
  process.exit(0);
}

if (!fs.existsSync(tsconfigPath)) passthrough(`no tsconfig at ${tsconfigPath}`);
const configFile = ts.readConfigFile(tsconfigPath, ts.sys.readFile);
if (configFile.error) {
  passthrough(`tsconfig read error: ${ts.flattenDiagnosticMessageText(configFile.error.messageText, '\n')}`);
}
const parsedConfig = ts.parseJsonConfigFileContent(
  configFile.config, ts.sys, path.dirname(tsconfigPath),
);
const program = ts.createProgram(parsedConfig.fileNames, parsedConfig.options);

// -------- path helpers ----------------------------------------------------
function toProjectRelative(p) {
  if (!p) return p;
  const abs = path.isAbsolute(p) ? p : path.resolve(projectRoot, p);
  const rel = path.relative(projectRoot, abs);
  return rel.startsWith('..') ? p : rel;
}

function findSourceFile(filePath) {
  if (!filePath) return null;
  const candidates = [filePath];
  const abs = path.isAbsolute(filePath) ? filePath : path.resolve(projectRoot, filePath);
  if (!candidates.includes(abs)) candidates.push(abs);

  for (const c of candidates) {
    const sf = program.getSourceFile(c);
    if (sf) return sf;
  }
  // realpath fallback (symlinked workspaces, macOS /private/tmp, etc.)
  for (const c of candidates) {
    try {
      const real = fs.realpathSync(c);
      if (real !== c) {
        const sf = program.getSourceFile(real);
        if (sf) return sf;
      }
    } catch { /* ignore */ }
  }
  return null;
}

// -------- import map ------------------------------------------------------
function getImports(sf) {
  const imports = new Map();
  for (const stmt of sf.statements) {
    if (!ts.isImportDeclaration(stmt) || !stmt.importClause) continue;
    const module = stmt.moduleSpecifier.text;
    const bindings = stmt.importClause.namedBindings;
    if (!bindings) continue;
    if (ts.isNamedImports(bindings)) {
      for (const el of bindings.elements) {
        imports.set(el.name.text, { module, isNamespace: false });
      }
    } else if (ts.isNamespaceImport(bindings)) {
      imports.set(bindings.name.text, { module, isNamespace: true });
    }
  }
  return imports;
}

// -------- type-name extraction --------------------------------------------
const PRIMITIVES = new Set([
  'string', 'number', 'boolean', 'any', 'unknown', 'void',
  'null', 'undefined', 'never', 'object', 'symbol', 'bigint',
  'true', 'false',
]);
const BUILTINS = new Set([
  'Array', 'ReadonlyArray', 'Record', 'Map', 'Set', 'WeakMap', 'WeakSet',
  'Promise', 'Partial', 'Readonly', 'Required', 'Pick', 'Omit',
  'Exclude', 'Extract', 'NonNullable', 'ReturnType', 'Parameters',
  'InstanceType', 'ConstructorParameters', 'Awaited',
]);

function extractTypeNames(message) {
  const names = new Set();
  const patterns = [
    /Type '([^']+)' is not assignable to type '([^']+)'/,
    /Property '([^']+)' does not exist on type '([^']+)'/,
    /Argument of type '([^']+)' is not assignable to parameter of type '([^']+)'/,
    /'([^']+)' is missing in type '([^']+)'/,
    /Cannot find name '([^']+)'/,
    /Cannot find module '([^']+)'/,
    /but required in type '([^']+)'/,   // "…missing in type X but required in type Y"
  ];
  for (const p of patterns) {
    const m = message.match(p);
    if (!m) continue;
    for (const g of m.slice(1)) {
      for (const part of g.split(/[<>,]/)) {
        const bare = part.trim().split('.').pop();
        if (!bare) continue;
        if (PRIMITIVES.has(bare) || BUILTINS.has(bare)) continue;
        if (bare.startsWith('{') || bare.startsWith('[') || bare.startsWith('"')) continue;
        names.add(bare);
      }
    }
  }
  return [...names];
}

// -------- main ------------------------------------------------------------
let noSourceFile = 0;
let relatedCount = 0;

const out = input.map((err) => {
  const normalizedFile = toProjectRelative(err.file);
  const sf = findSourceFile(err.file);
  if (!sf) {
    noSourceFile += 1;
    return { ...err, file: normalizedFile, related_files: [] };
  }

  if (err.rule === 'TS2307' || err.rule === 'TS2792') {
    const m = err.message.match(/Cannot find module '([^']+)'/);
    if (m && m[1].startsWith('.')) {
      const parentDir = path.dirname(sf.fileName);   // absolute — inside program
      try {
        err.directory_listing = {
          path: toProjectRelative(parentDir),
          entries: fs.readdirSync(parentDir),
        };
      } catch { /* ignore */ }
    }
    return { ...err, file: normalizedFile, related_files: [] };
  }

  const imports = getImports(sf);
  const names = extractTypeNames(err.message);
  const related = new Set();

  for (const name of names) {
    const imp = imports.get(name);
    if (!imp) continue;
    const resolved = ts.resolveModuleName(
      imp.module, sf.fileName, parsedConfig.options, ts.sys,
    ).resolvedModule;
    if (resolved?.resolvedFileName) {
      related.add(toProjectRelative(resolved.resolvedFileName));
    }
  }

  if (related.size > 0) relatedCount += 1;
  return { ...err, file: normalizedFile, related_files: [...related] };
});

console.error(
  `ts-resolve-refs: ${out.length} errors; ${relatedCount} with related_files; ` +
  `${noSourceFile} source files not found in program`
);
console.log(JSON.stringify(out, null, 2));