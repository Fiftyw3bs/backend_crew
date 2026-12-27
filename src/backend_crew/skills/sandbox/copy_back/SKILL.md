
# Sandbox copy-back skill

Run inside the sandbox:

```
cd /tmp/{project_name} && git status --porcelain=v1 -uall -- . \
  ':(exclude)node_modules' ':(exclude)**/node_modules' \
  | awk '/^R/ { sub(/.* -> /, ""); print; next } { sub(/^... /, ""); print }' \
  | awk '!/^node_modules\// && !/\/node_modules\//'
```

For each returned path: skip directories, `node_modules/`, `.git/`, and any
task-specific excludes; otherwise `copy_file_from_sandbox` to
`{base_path}/P`, creating parent directories as needed. Never abort the
loop on a single failure — record it and continue.

**Bootstrapped files must be copied back** — using the detected lockfile
name (`package-lock.json` / `pnpm-lock.yaml` / `yarn.lock` / `bun.lockb`),
plus any config created by your task.