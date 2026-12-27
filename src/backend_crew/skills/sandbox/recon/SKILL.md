
# Sandbox recon skill

Write once, reuse. If `{base_path}/reports/recon.json` already exists,
read it and skip this block. Otherwise run the following in a single
`sandbox_exec` and write the parsed result to
`{base_path}/reports/recon.json`:

```json
{"name":"sandbox_exec","arguments":{"container_id":"<id>","commands":[
  "cd /tmp/{project_name} && cat package.json 2>/dev/null | head -200",
  "cd /tmp/{project_name} && ls -la eslint.config.* .eslintrc* .prettierrc* prettier.config.* 2>/dev/null || true",
  "cd /tmp/{project_name} && ls pnpm-workspace.yaml lerna.json nx.json turbo.json rush.json 2>/dev/null || true",
  "cd /tmp/{project_name} && (test -f packageManager && cat packageManager; true) && (test -f package.json && node -e \"const p=require('./package.json'); console.log(JSON.stringify(p.workspaces||null))\" || true)",
  "cd /tmp/{project_name} && find . -maxdepth 4 -name package.json -not -path '*/node_modules/*' | sort",
  "cd /tmp/{project_name} && ls -la tsconfig.json 2>/dev/null && node -e \"const t=require('./tsconfig.json'); console.log(JSON.stringify(t.references||[]))\" 2>/dev/null || true",
  "cd /tmp/{project_name} && ls -la pnpm-lock.yaml yarn.lock bun.lockb package-lock.json 2>/dev/null || true"
]}}
```

Write `reports/recon.json` with at least these keys:

```json
{
  "is_monorepo": false,
  "workspace_dirs": [],
  "package_manager": "npm",
  "lockfile": "package-lock.json",
  "install_cmd": "npm ci",
  "lint_config_location": "root",
  "project_type_per_workspace": {".": "nestjs"},
  "installed": false
}
```

Recon output is the **single source of truth** for `package_manager`,
`lockfile`, `workspace_dirs[]`, and `lint_config_location` — downstream
tasks read it from `reports/recon.json` instead of re-probing the filesystem.