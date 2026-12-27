"""
Extracts self-contained runtime bundles for each deployable unit.

Self-healing strategy, in order:
  1. Build with a fallback chain:
       workspace-filter build → package-dir build → npx known tool →
       npx inferred framework tool → tsc direct → skip if dist/ exists
  2. Extract bundle (pnpm deploy / manual copy + install).
  3. Copy any `prisma/` schema into the bundle if absent.
  4. Classify native binaries into {musl, glibc, host_incompatible}.
  5. Repair host_incompatible:
       - Prisma  → `PRISMA_CLI_BINARY_TARGETS=linux-musl-openssl-3.0.x`
                   `npx prisma@<ver> generate`; then remove darwin/.dylib/.dll
       - other   → `npm rebuild --build-from-source=false <module>`
  6. Re-scan. Only if host_incompatible remains → mark skippable.
  7. Resolve entry file with an extended fallback list.
  8. Pick base image: alpine for musl-only, bookworm-slim for glibc-only.
  9. Write a 5-line Dockerfile.

Every attempt is recorded in `fix_attempts[]` so the report shows what was
tried and what worked.
"""
import json
import os
import re
import shutil
import subprocess

from crewai.tools import BaseTool


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

NATIVE_EXTENSIONS = (".node", ".so", ".dylib", ".dll")

ENTRY_FILE_FALLBACKS = (
    "dist/main.js", "dist/index.js", "dist/app.js", "dist/server.js",
    "dist/src/main.js", "dist/src/index.js",
    "build/main.js", "build/index.js",
    "lib/main.js", "lib/index.js",
    "out/main.js", "out/index.js",
    "main.js", "index.js", "server.js", "app.js",
    ".next/standalone/server.js",
)

BUILD_OUTPUT_DIRS = ("dist", "build", "out", "lib", ".next")

BUILD_TOOL_MAP = {
    "nest": "@nestjs/cli",
    "tsc": "typescript",
    "vite": "vite",
    "tsup": "tsup",
    "next": "next",
    "webpack": "webpack",
    "rollup": "rollup",
    "swc": "@swc/cli",
    "esbuild": "esbuild",
    "babel": "@babel/cli",
}

PRISMA_TARGET = "linux-musl-openssl-3.0.x"
HOST_PLATFORM_MARKERS = ("darwin", ".dylib", ".dll")

DEFAULT_TIMEOUT = 1800  # 30 min


# ---------------------------------------------------------------------------
# Package / file helpers
# ---------------------------------------------------------------------------

def _read_pkg_json(pkg_dir):
    path = os.path.join(pkg_dir, "package.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _has_build_script(pkg_json):
    return "build" in (pkg_json.get("scripts") or {})


def _has_build_output(pkg_dir):
    return any(
        os.path.isdir(os.path.join(pkg_dir, sub)) for sub in BUILD_OUTPUT_DIRS
    )


def _detect_tool_version(pkg_json, root_pkg_json, tool_pkg):
    for src in (pkg_json, root_pkg_json):
        for section in ("devDependencies", "dependencies"):
            v = (src.get(section) or {}).get(tool_pkg)
            if v:
                clean = re.sub(r"^[\^~>=<]+", "", v.strip())
                if clean and clean[0].isdigit():
                    return clean
    return ""


def _extract_tool(build_script):
    for binary, pkg in BUILD_TOOL_MAP.items():
        if re.search(rf"\b{re.escape(binary)}\b", build_script):
            return (binary, pkg)
    return None


def _has_prisma(pkg_json, root_pkg_json):
    for pkg in (pkg_json, root_pkg_json):
        deps = {**(pkg.get("dependencies") or {}),
                **(pkg.get("devDependencies") or {})}
        if "@prisma/client" in deps or "prisma" in deps:
            return True
    return False


def _run(cmd, cwd, timeout, env=None):
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env,
    )


# ---------------------------------------------------------------------------
# Build chain
# ---------------------------------------------------------------------------

def _infer_build_commands(pkg_json, pkg_dir):
    """Framework-detected fallback build commands (run from pkg_dir)."""
    cmds = []
    deps = {**(pkg_json.get("dependencies") or {}),
            **(pkg_json.get("devDependencies") or {})}

    if "@nestjs/core" in deps or "@nestjs/cli" in deps:
        cmds.append(["npx", "--yes", "@nestjs/cli@latest", "build"])

    tsconfig_build = os.path.join(pkg_dir, "tsconfig.build.json")
    if os.path.isfile(tsconfig_build):
        cmds.append(["npx", "--yes", "typescript@latest",
                     "tsc", "-p", "tsconfig.build.json"])
    elif os.path.isfile(os.path.join(pkg_dir, "tsconfig.json")):
        cmds.append(["npx", "--yes", "typescript@latest",
                     "tsc", "-p", "tsconfig.json"])

    if "next" in deps:
        cmds.append(["npx", "--yes", "next@latest", "build"])
    if "vite" in deps:
        cmds.append(["npx", "--yes", "vite@latest", "build"])
    if "tsup" in deps:
        cmds.append(["npx", "--yes", "tsup@latest"])

    return cmds


def _run_build_chain(base_path, pkg_dir, pkg_json, root_pkg_json,
                     pkg_name, package_manager, timeout, fix_attempts):
    """Try to build with every available strategy. Returns None on success."""
    build_script = (pkg_json.get("scripts") or {}).get("build")
    if not build_script:
        return None  # no build needed

    attempts = []

    # 1. workspace-filter build
    if package_manager == "pnpm":
        attempts.append((["pnpm", "--filter", pkg_name, "run", "build"], base_path))
    elif package_manager == "yarn":
        attempts.append((["yarn", "workspace", pkg_name, "run", "build"], base_path))
    else:
        attempts.append((["npm", "-w", pkg_name, "run", "build"], base_path))

    # 2. package-dir build
    if package_manager == "pnpm":
        attempts.append((["pnpm", "run", "build"], pkg_dir))
    elif package_manager == "yarn":
        attempts.append((["yarn", "run", "build"], pkg_dir))
    else:
        attempts.append((["npm", "run", "build"], pkg_dir))

    # 3. npx known tool with pinned version
    tool = _extract_tool(build_script)
    if tool:
        binary, tool_pkg = tool
        version = _detect_tool_version(pkg_json, root_pkg_json, tool_pkg)
        spec = f"{tool_pkg}@{version}" if version else tool_pkg
        attempts.append(
            (["npx", "--yes", "--package", spec, binary, "build"], pkg_dir)
        )

    # 4. inferred framework tools
    for cmd in _infer_build_commands(pkg_json, pkg_dir):
        attempts.append((cmd, pkg_dir))

    for cmd, cwd in attempts:
        try:
            r = _run(cmd, cwd=cwd, timeout=timeout)
        except subprocess.TimeoutExpired:
            fix_attempts.append(f"{' '.join(cmd)}: timed out")
            continue
        except Exception as e:
            fix_attempts.append(f"{' '.join(cmd)}: {e}")
            continue
        if r.returncode == 0:
            fix_attempts.append(f"build OK: {' '.join(cmd)}")
            return None
        short = (r.stderr or r.stdout or "").strip().splitlines()
        tail = short[-1] if short else "(no output)"
        fix_attempts.append(f"{' '.join(cmd)}: exit {r.returncode}: {tail[:200]}")

    return "all build strategies failed"


# ---------------------------------------------------------------------------
# Native binary detection & repair
# ---------------------------------------------------------------------------

def _classify_native_binaries(bundle_dir):
    """Return {'musl': [], 'glibc': [], 'host_incompatible': []}."""
    buckets = {"musl": [], "glibc": [], "host_incompatible": []}
    nm = os.path.join(bundle_dir, "node_modules")
    if not os.path.isdir(nm):
        return buckets
    for dirpath, _dirs, filenames in os.walk(nm):
        for f in filenames:
            if not f.endswith(NATIVE_EXTENSIONS):
                continue
            rel = os.path.relpath(os.path.join(dirpath, f), bundle_dir)
            fl = f.lower()
            if "musl" in fl:
                buckets["musl"].append(rel)
            elif any(m in fl for m in HOST_PLATFORM_MARKERS):
                buckets["host_incompatible"].append(rel)
            elif fl.endswith(".so") or "linux" in fl:
                buckets["glibc"].append(rel)
            else:
                # Unknown platform → treat as host-incompatible
                buckets["host_incompatible"].append(rel)
    return buckets


def _ensure_prisma_schema_in_bundle(bundle_dir, pkg_dir, fix_attempts):
    """pnpm deploy may not copy prisma/; ensure it's there before generate."""
    src = os.path.join(pkg_dir, "prisma")
    dst = os.path.join(bundle_dir, "prisma")
    if os.path.isdir(src) and not os.path.isdir(dst):
        try:
            shutil.copytree(src, dst)
            fix_attempts.append("copied prisma/ into bundle")
        except Exception as e:
            fix_attempts.append(f"failed to copy prisma/: {e}")


def _find_prisma_schema(bundle_dir):
    for cand in (
        os.path.join(bundle_dir, "prisma", "schema.prisma"),
        os.path.join(bundle_dir, "schema.prisma"),
        os.path.join(bundle_dir, "node_modules", ".prisma", "client",
                     "schema.prisma"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def _fix_prisma_native(bundle_dir, pkg_json, root_pkg_json, timeout, fix_attempts):
    """Regenerate @prisma/client for linux-musl, then remove host engines."""
    schema = _find_prisma_schema(bundle_dir)
    if not schema:
        fix_attempts.append("prisma-fix: no schema.prisma found")
        return False

    version = _detect_tool_version(pkg_json, root_pkg_json, "prisma")
    spec = f"prisma@{version}" if version else "prisma"

    env = os.environ.copy()
    env["PRISMA_CLI_BINARY_TARGETS"] = PRISMA_TARGET
    env["PRISMA_SKIP_POSTINSTALL_GENERATE"] = "1"

    cmd = [
        "npx", "--yes", "--package", spec,
        "prisma", "generate", "--schema", schema,
    ]
    try:
        r = _run(cmd, cwd=bundle_dir, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        fix_attempts.append("prisma-fix: timed out")
        return False

    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        msg = tail[-1] if tail else "(no output)"
        fix_attempts.append(f"prisma-fix: generate failed: {msg[:200]}")
        return False

    # Remove host-specific engines
    removed = []
    for base in (
        os.path.join(bundle_dir, "node_modules", ".prisma", "client"),
        os.path.join(bundle_dir, "node_modules", "@prisma", "client"),
    ):
        if not os.path.isdir(base):
            continue
        for f in os.listdir(base):
            if any(m in f.lower() for m in HOST_PLATFORM_MARKERS):
                try:
                    os.remove(os.path.join(base, f))
                    removed.append(f)
                except OSError:
                    pass

    fix_attempts.append(
        f"prisma-fix: generated for {PRISMA_TARGET}, "
        f"removed host engines: {removed or 'none'}"
    )
    return True


def _fix_generic_native(bundle_dir, bins, timeout, fix_attempts):
    """Try `npm rebuild` for non-Prisma native modules."""
    modules = set()
    for p in bins:
        parts = p.split(os.sep)
        if "node_modules" in parts:
            i = parts.index("node_modules")
            if i + 1 < len(parts):
                name = parts[i + 1]
                if name.startswith("@") and i + 2 < len(parts):
                    name = name + "/" + parts[i + 2]
                modules.add(name)

    fixed = []
    for mod in modules:
        try:
            r = _run(["npm", "rebuild", "--build-from-source=false", mod],
                     cwd=bundle_dir, timeout=600)
            if r.returncode == 0:
                fixed.append(mod)
        except Exception:
            pass

    if fixed:
        fix_attempts.append(f"npm-rebuild: {fixed}")
    else:
        fix_attempts.append(f"npm-rebuild: no module fixed ({sorted(modules)})")
    return fixed


# ---------------------------------------------------------------------------
# Entry file resolution
# ---------------------------------------------------------------------------

def _resolve_entry_file(bundle_dir, requested):
    if requested and os.path.isfile(os.path.join(bundle_dir, requested)):
        return requested
    for candidate in ENTRY_FILE_FALLBACKS:
        if os.path.isfile(os.path.join(bundle_dir, candidate)):
            return candidate

    pkg = _read_pkg_json(bundle_dir)
    main = pkg.get("main")
    if main and os.path.isfile(os.path.join(bundle_dir, main)):
        return main

    exports = pkg.get("exports")
    if isinstance(exports, str) and os.path.isfile(os.path.join(bundle_dir, exports)):
        return exports
    if isinstance(exports, dict):
        for key in (".", "./index.js", "./main"):
            v = exports.get(key)
            if isinstance(v, str) and os.path.isfile(os.path.join(bundle_dir, v)):
                return v

    for sub in BUILD_OUTPUT_DIRS:
        d = os.path.join(bundle_dir, sub)
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if name.endswith(".js"):
                    return os.path.join(sub, name)
    return None


# ---------------------------------------------------------------------------
# Dockerfile
# ---------------------------------------------------------------------------

def _dockerfile_for(port, entry_file, base_image):
    return (
        f"FROM {base_image}\n"
        "WORKDIR /app\n"
        "COPY . .\n"
        "ENV NODE_ENV=production\n"
        f"EXPOSE {port}\n"
        f'CMD ["node", "{entry_file}"]\n'
    )


# ---------------------------------------------------------------------------
# Bundle extraction
# ---------------------------------------------------------------------------

def _extract_bundle_to_dir(bundle_dir, pkg_dir, package_manager, pkg_name, timeout):
    if os.path.isdir(bundle_dir):
        shutil.rmtree(bundle_dir)
    os.makedirs(bundle_dir, exist_ok=True)

    if package_manager == "pnpm":
        r = _run(
            ["pnpm", "--filter", pkg_name, "deploy", "--prod", bundle_dir],
            cwd=os.path.dirname(pkg_dir) if False else _workspace_root(pkg_dir),
            timeout=timeout,
        )
        if r.returncode != 0:
            raise RuntimeError(
                f"pnpm deploy failed (exit {r.returncode}): "
                f"{(r.stderr or r.stdout)[-800:]}"
            )
    else:
        shutil.copy2(
            os.path.join(pkg_dir, "package.json"),
            os.path.join(bundle_dir, "package.json"),
        )
        for sub in BUILD_OUTPUT_DIRS + ("prisma",):
            src = os.path.join(pkg_dir, sub)
            if os.path.isdir(src):
                shutil.copytree(src, os.path.join(bundle_dir, sub),
                                dirs_exist_ok=True)
        install_cmd = (
            ["yarn", "install", "--production", "--ignore-scripts"]
            if package_manager == "yarn"
            else ["npm", "install", "--omit=dev", "--ignore-scripts"]
        )
        r = _run(install_cmd, cwd=bundle_dir, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(
                f"{package_manager} install failed (exit {r.returncode}): "
                f"{(r.stderr or r.stdout)[-800:]}"
            )


def _workspace_root(pkg_dir):
    cur = os.path.abspath(pkg_dir)
    while cur != "/":
        if (os.path.isfile(os.path.join(cur, "pnpm-workspace.yaml"))
                or os.path.isfile(os.path.join(cur, "pnpm-lock.yaml"))
                or os.path.isfile(os.path.join(cur, "lerna.json"))
                or os.path.isfile(os.path.join(cur, "nx.json"))
                or os.path.isfile(os.path.join(cur, "turbo.json"))):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return pkg_dir


# ---------------------------------------------------------------------------
# Per-unit extraction
# ---------------------------------------------------------------------------

def _extract_one(base_path, package_manager, root_pkg_json, unit,
                 dest_root, timeout):
    pkg_name = unit.get("package_name") or ""
    pkg_path = unit.get("package_path") or ""
    requested_entry = unit.get("entry_file") or ""
    port = int(unit.get("port") or 3000)
    image_name = unit.get("image_name") or ""
    tag = unit.get("tag") or "latest"

    pkg_dir = os.path.join(base_path, pkg_path)
    sanitized = re.sub(r"[^A-Za-z0-9_.-]", "_", pkg_name or pkg_path)
    bundle_dir = os.path.join(dest_root, sanitized)

    result = {
        "package_name": pkg_name,
        "package_path": pkg_path,
        "bundle_dir": bundle_dir,
        "image_ref": f"{image_name}:{tag}" if image_name else "",
        "entry_file_used": "",
        "success": False,
        "skippable": False,
        "base_image": "",
        "fix_attempts": [],
        "error": "",
    }
    fx = result["fix_attempts"]

    # 1. Sanity
    if not os.path.isdir(pkg_dir):
        result["error"] = f"package_path '{pkg_path}' is not a directory under {base_path}"
        return result

    pkg_json = _read_pkg_json(pkg_dir)
    actual_name = pkg_json.get("name") or ""
    if actual_name and actual_name != pkg_name:
        result["package_name"] = actual_name
        pkg_name = actual_name
        fx.append(f"auto-corrected package_name to '{actual_name}'")

    if shutil.which(package_manager) is None:
        result["error"] = f"'{package_manager}' is not on PATH"
        return result

    # 2. Build with fallback chain
    if _has_build_script(pkg_json):
        build_err = _run_build_chain(
            base_path, pkg_dir, pkg_json, root_pkg_json,
            pkg_name, package_manager, timeout, fx,
        )
        if build_err:
            if _has_build_output(pkg_dir):
                fx.append(f"build failed but existing dist present — continuing")
            else:
                result["error"] = f"build failed: {build_err}"
                return result

    # 3. Extract
    try:
        _extract_bundle_to_dir(bundle_dir, pkg_dir, package_manager,
                               pkg_name, timeout)
        fx.append("bundle extracted")
    except Exception as e:
        result["error"] = str(e)
        return result

    # 4. Prisma schema for downstream generate
    if _has_prisma(pkg_json, root_pkg_json):
        _ensure_prisma_schema_in_bundle(bundle_dir, pkg_dir, fx)

    # 5. Native binary classification + repair
    native = _classify_native_binaries(bundle_dir)
    if native["host_incompatible"]:
        fx.append(
            f"found {len(native['host_incompatible'])} host-incompatible "
            f"binaries; attempting repair"
        )
        if _has_prisma(pkg_json, root_pkg_json):
            if _fix_prisma_native(bundle_dir, pkg_json, root_pkg_json,
                                  timeout, fx):
                native = _classify_native_binaries(bundle_dir)

        if native["host_incompatible"]:
            _fix_generic_native(bundle_dir, native["host_incompatible"],
                                timeout, fx)
            native = _classify_native_binaries(bundle_dir)

    if native["host_incompatible"]:
        result["error"] = (
            f"{len(native['host_incompatible'])} host-incompatible binaries "
            f"remain after repair: {native['host_incompatible'][:5]}. "
            f"See fix_attempts."
        )
        result["skippable"] = True
        return result

    # 6. Entry file (with inferred-build last resort)
    entry = _resolve_entry_file(bundle_dir, requested_entry)
    if entry is None:
        for cmd in _infer_build_commands(pkg_json, pkg_dir):
            fx.append(f"entry-fix: trying {' '.join(cmd)}")
            try:
                r = _run(cmd, cwd=pkg_dir, timeout=timeout)
                if r.returncode != 0:
                    continue
                _extract_bundle_to_dir(bundle_dir, pkg_dir,
                                       package_manager, pkg_name, timeout)
                entry = _resolve_entry_file(bundle_dir, requested_entry)
                if entry:
                    fx.append(f"entry-fix: build produced {entry}")
                    break
            except Exception:
                continue

        if entry is None:
            result["error"] = (
                f"no entry file found. Tried requested '{requested_entry}', "
                f"{list(ENTRY_FILE_FALLBACKS)}, package.json main/exports, "
                f"and {BUILD_OUTPUT_DIRS}/. Contents: "
                f"{sorted(os.listdir(bundle_dir))[:20]}"
            )
            return result

    result["entry_file_used"] = entry

    # 7. Pick base image based on remaining native binaries
    if native["glibc"] and not native["musl"]:
        base_image = "node:20-bookworm-slim"
    else:
        base_image = "node:20-alpine"
    result["base_image"] = base_image

    with open(os.path.join(bundle_dir, "Dockerfile"), "w",
              encoding="utf-8") as f:
        f.write(_dockerfile_for(port, entry, base_image))

    result["success"] = True
    return result


# ---------------------------------------------------------------------------
# Pure core
# ---------------------------------------------------------------------------

def extract_all_bundles_core(base_path, package_manager, units,
                             dest_root=None, timeout=DEFAULT_TIMEOUT):
    base_path = os.path.abspath(base_path)
    if dest_root is None:
        dest_root = os.path.join("/tmp", "deploy", os.path.basename(base_path))
    os.makedirs(dest_root, exist_ok=True)

    if package_manager not in ("pnpm", "yarn", "npm"):
        return {
            "bundles": [], "num_extracted": 0, "num_failed": 0,
            "all_success": False,
            "errors": [f"unsupported package_manager '{package_manager}'"],
        }

    root_pkg_json = _read_pkg_json(base_path)

    bundles = [
        _extract_one(base_path, package_manager, root_pkg_json, u,
                     dest_root, timeout)
        for u in units
    ]
    errors = [
        f"{b['package_name'] or b['package_path']}: {b['error']}"
        for b in bundles if not b["success"]
    ]
    n_ok = sum(1 for b in bundles if b["success"])
    return {
        "bundles": bundles,
        "num_extracted": n_ok,
        "num_failed": len(bundles) - n_ok,
        "all_success": bool(bundles) and n_ok == len(bundles),
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# CrewAI tool — builtin generics (no `from __future__ import annotations`)
# ---------------------------------------------------------------------------

class ExtractAllBundlesTool(BaseTool):
    name: str = "extract_all_bundles"
    description: str = (
        "Build and extract a self-contained runtime bundle for every "
        "deployable unit. The tool is self-healing: it builds with fallback "
        "strategies, regenerates Prisma clients for the target platform, "
        "rebuilds native modules, and only marks a unit as skippable when "
        "all repairs fail. Returns BundleExtractionReport JSON including "
        "fix_attempts[] per unit."
    )

    def _run(
        self,
        base_path: str,
        package_manager: str,
        units: list[dict],
        dest_root: str | None = None,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> str:
        return json.dumps(
            extract_all_bundles_core(
                base_path=base_path,
                package_manager=package_manager,
                units=units,
                dest_root=dest_root,
                timeout=timeout,
            ),
            indent=2,
        )


extract_all_bundles_tool = ExtractAllBundlesTool()