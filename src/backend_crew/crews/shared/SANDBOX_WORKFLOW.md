
# Standard Sandbox Workflow

Every fixer task that uses the sandbox MCP MUST follow this recipe exactly.

## 1. Reuse or create the container

- If `{base_path}/container_id.txt` exists and is non-empty, read it
  as `<container_id>` and skip to §2.
- Otherwise:
  - `sandbox_initialize` with image `timbru31/node-alpine-git:latest`.
  - `copy_project` with `local_src_dir = ./{project_name}`.
    (Ignore the expected `failed to extract tar archive: command exited
    with code 2` error — it is benign.)
  - Verify: `sandbox_exec "ls -la /tmp/{project_name}"` — `src/` or
    `package.json` must be visible.
  - Persist:
    - inside sandbox: `echo <id> > /tmp/{base_path}/container_id.txt`
    - back to host: `copy_file_from_sandbox /tmp/{base_path}/container_id.txt
      → {base_path}/container_id.txt`

## 2. Prefix every shell command

All `sandbox_exec` commands that operate on the project MUST be prefixed:

```
cd /tmp/{project_name} && <command>
```

## 3. Enumerate modified files

```
cd /tmp/{project_name} &&
git status --porcelain=v1 -uall -- . \
    ':(exclude)node_modules' ':(exclude)**/node_modules' \
  | awk '
      /^R/ { sub(/.* -> /, ""); print; next }
      { sub(/^... /, ""); print }
    ' \
  | awk '!/^node_modules\// && !/\/node_modules\//'
```

Result: one relative path per line.

## 4. Copy back each file

For each path `P` from §3:

1. Skip if `P` is empty, a directory, starts with `node_modules/` or
   `.git/`, or is gitignored.
2. `copy_file_from_sandbox`
   - `container_id = <id>`
   - `sandbox_file_path = /tmp/{base_path}/P`
   - `local_dest_dir = {base_path}/<parent-of-P>`
3. On failure: append `{path, error}` to `failures[]` and **continue** —
   never abort the batch.
4. Record `P` in `modified_files[]`.

## 5. Lifecycle

- Do **not** stop the sandbox in intermediate stages — the next stage
  reuses it via `container_id.txt`.
- Stop the sandbox (`sandbox_stop`) only in the **last** stage of the
  pipeline, then truncate `{base_path}/container_id.txt`.