
# Sandbox install skill

Check `reports/recon.json#installed`. If `true`, skip this block. Otherwise
run `recon.json#install_cmd`
(`npm ci` / `pnpm install --frozen-lockfile` / `yarn install --immutable` /
`bun install --frozen-lockfile`) from the project root, then set
`installed: true` in `recon.json` and copy it back to the host.

If your task adds new packages to `package.json` *after* install, do **not**
re-run the full install — the targeted `npm install <pkg>` / `pnpm add`
already installed them. Just copy back `package.json` + the lockfile.