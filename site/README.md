# canongraph.app

The public website: Astro, built to static files in `dist/`. Node 20.3+.

```bash
npm ci
npm run dev        # http://localhost:4321
npm run build      # → dist/ (syncs ../CHANGELOG.md and ../legal/*.md into content/ first, when present)
```

## Settings — `site.config.json`

| Key | Meaning |
|---|---|
| `owner`, `repo` | The public GitHub repo whose Releases carry the app. The Download button links its latest release's `.dmg` (resolved at build time from the GitHub API, SHA-256 from the asset's digest or a `.sha256`/`SHA256SUMS` asset, version from the release's `latest.json`). If nothing is found it links `https://github.com/<owner>/<repo>/releases/latest`, which GitHub resolves when clicked. |
| `domain` | Custom domain, written to `dist/CNAME`. Set to `""` to serve from `https://<owner>.github.io/<repo>/` (the base path is handled automatically). |
| `notarized` | `true` once releases are Developer-ID signed and notarized. While `false`, the Download page explains what to do when macOS warns about the app. |

Each can be overridden at build time: `SITE_OWNER`, `SITE_REPO`, `SITE_DOMAIN`, `SITE_NOTARIZED`. `SITE_OFFLINE=1` skips the release lookup.

## Content

- `content/` holds copies of `CHANGELOG.md` and `legal/{PRIVACY,THIRD_PARTY_NOTICES}.md`. `npm run build` refreshes them from the source repo when those files exist; commit the copies so the site also builds on its own. A missing legal file shows a placeholder.
- `docs/DEVELOPER-GUIDE.md` is the one source of the Developers page.
- Pictures: `src/assets/shots/` come from the app's preview with invented data. `npm run og` regenerates `public/og.png`.

## Deploying (GitHub Pages)

Nothing is published by a push or a release. When the owner decides to publish:

1. In the public repository, set **Settings, Pages, Source** to **GitHub Actions**.
2. Start the workflow by hand: **Actions, site, Run workflow**. Run it again after each app release, so
   the Download button points at the new file.

`deploy/site.yml` is a copy of the workflow for serving the site from another repository.
