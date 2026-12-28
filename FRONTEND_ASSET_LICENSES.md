# Frontend Asset Licenses

`LICENSE` (MIT) covers Haneka's own source. It says nothing about the fonts, icon
artwork and animation library the renderer bundles — and those carry the
third-party obligations that actually decide whether a build may be distributed.
This file is the ledger for that second half.

Machine-readable inventory: `licenses/font-manifest.json`.
Enforced by: `scripts/check-frontend-licenses.py` (also wired into `scripts/check`
as `frontend-licenses`). Run `--strict` before publishing a build.

Status legend: **CLEARED** (obligation met, evidence on disk) · **DOCUMENTED**
(obligation met by notice/attribution) · **NEEDS-LICENSE** (open, blocks release).

## 1. Animation — GSAP

GSAP 3.15.0 is pinned in the workspace as a Dashboard dependency and a
`@nous-research/ui` peer. Its package declares the [GSAP Standard
License](https://gsap.com/community/standard-license/). It was absent from the
desktop and Dashboard Vite dependency reports inspected in this audit.
Check the actual output for any build that starts bundling it, and retain
its upstream notices if it ships.

## 2. Fonts

Desktop uses Stardos Stencil for the wordmark and the fallback boot page.
The Dashboard and server-rendered sign-in pages share Six Caps via
`web/public/fonts/`. The terminal continues to use JetBrains Mono.
Each redistributed font and its OFL evidence are listed in the manifest.

Collapse, Mondwest, and Rules Compressed/Expanded were removed from Haneka's
font sources. The Haneka pack hook rejects those filenames and Neuebit in
the renderer, Dashboard, or Webapp payload, including stale build artifacts.

### `@nous-research/ui` 0.19.1

The [versioned npm record](https://registry.npmjs.org/@nous-research%2fui/0.19.1)
declares MIT and records source commit
`ac8b1af14d5e92bd14d77b1297282198bc2c9022`. The [published
tarball](https://registry.npmjs.org/@nous-research/ui/-/ui-0.19.1.tgz) was
checked against its SHA-512 integrity field. None of its 355 entries is
a license, copyright or notice file by name. Its README points to
`NousResearch/design-language`, but the repository returned “Repository
not found” for this audit, so the package-specific copyright notice and
full license text remain unverified. Obtain those from the publisher for
this version. Do not substitute the Haneka Agent repository's notice.

The package archive contains third-party fonts. Haneka uses the code and
global styles, omits the package's font stylesheet, and supplies its own
fonts. The package metadata does not establish redistribution rights for
the upstream font files.

## 3. Other frontend licences with obligations

- **`@novnc/novnc` 1.7.0** — MPL-2.0. File-level copyleft: unmodified files stay
  MPL, no project-wide effect. Notices ship under `licenses/novnc` in the desktop
  resources. **DOCUMENTED.**
- **`@vscode/codicons` 0.0.45** — code MIT, icon artwork CC-BY-4.0. Attribution
  ships under `licenses/codicons`. **DOCUMENTED.**
- **KaTeX fonts** (`KaTeX_*.woff2`, generated into the build) — MIT, bundled by
  the math renderer. **CLEARED.**
- **Python-side copyleft extras** are out of scope here; see
  `THIRD_PARTY_LICENSES.md`.

## 4. Packaging obligation

MIT clause: _"the above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software."_ The packaged
app therefore carries `LICENSE`, `NOTICE` and `THIRD_PARTY_LICENSES.md` in its
resources, asserted by R7 of the guard.

## 5. What this file does **not** solve

- **Trademark / authorship**: the macOS About panel and the Windows publisher identity
  still read "Nous Research" (`apps/desktop/electron/main.ts:1813`,
  `apps/desktop/product-identity.cjs:98`, `apps/desktop/scripts/set-exe-identity.mjs:91`).
  MIT permits the attribution, but a commercial hasu build should not present
  another party as its author. Tracked in the internal release checklist; changing the
  Windows publisher requires Haneka's own code-signing certificate.
- **Package attribution**: the font check verifies the manifest and its local
  evidence. It does not resolve the outstanding package-specific attribution
  record described above.
