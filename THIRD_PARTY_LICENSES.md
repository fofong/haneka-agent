# Third-Party Licenses

Haneka Agent is distributed under the MIT License (see `LICENSE`), matching its
upstream Hermes Agent. The core dependency set is MIT/Apache/permissive.

## Frontend

Production renderer and dashboard builds generate `renderer-licenses.md` and
`dashboard-licenses.md`, respectively, for the dependencies identified by Vite.
The desktop package also ships the following upstream notices:

- **noVNC 1.7.0**, Copyright (C) 2022 The noVNC authors. Its core is licensed
  under MPL-2.0. Haneka Agent bundles the unmodified npm source with its renderer.
  The [matching npm source archive](https://registry.npmjs.org/@novnc/novnc/-/novnc-1.7.0.tgz)
  includes the original source files and notices. The desktop resources retain
  the upstream notices under `licenses/novnc`.
- **Codicons 0.0.45**, by Microsoft Corporation. The icons are licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) and the code under
  MIT. Haneka Agent uses the upstream font artwork and applies styling in the renderer.
  See the [versioned npm package](https://www.npmjs.com/package/@vscode/codicons/v/0.0.45)
  and `licenses/codicons` in the desktop resources.
- **JetBrains Mono**, Copyright 2020 The JetBrains Mono Project Authors,
  under the [SIL Open Font License 1.1](https://github.com/JetBrains/JetBrainsMono/blob/v2.304/OFL.txt).
  The full text ships beside the dashboard fonts and in desktop resources.
- **Stardos Stencil**, Copyright 2011 Vernon Adams, under the SIL Open
  Font License 1.1. The desktop wordmark's Latin bold WOFF2 is
  copied unchanged from [Fontsource 5.3.0](https://registry.npmjs.org/@fontsource/stardos-stencil/-/stardos-stencil-5.3.0.tgz).
  The full text ships in the desktop resources and browser renderer.
- **Six Caps**, Copyright 2010 Vernon Adams, under the SIL Open Font License
  1.1. The dashboard's condensed heading font and license are copied from
  [Fontsource 5.3.0](https://registry.npmjs.org/@fontsource/six-caps/-/six-caps-5.3.0.tgz).

## Optional Python dependencies

The copyleft Python packages below are **opt-in extras**: they are pulled in
only when the user explicitly
installs the corresponding extra (e.g. `pip install "haneka-agent[piper]"`), and
a default installation does **not** contain them.

## Copyleft optional dependencies

| Package               | Version (uv.lock) | License                           | Purpose                                            | Extra / origin                                                            |
| --------------------- | ----------------- | --------------------------------- | -------------------------------------------------- | ------------------------------------------------------------------------- |
| `piper-tts`           | 1.8.0             | GPL-3.0-or-later                  | Local neural text-to-speech voice                  | opt-in extra `piper` (pyproject `piper = [...]`)                          |
| `phonemizer-fork`     | 3.3.2             | GPL-3.0-or-later                  | Grapheme-to-phoneme conversion used by piper       | transitive dependency of `piper-tts` (arrives only via the `piper` extra) |
| `pilk`                | 0.2.4             | GPL-3.0                           | SILK codec (WhatsApp voice-note encode/decode)     | opt-in extra `silk` (pyproject `silk = [...]`)                            |
| `edge-tts`            | 7.3.1             | LGPL-3.0-only                     | Microsoft Edge online TTS voice                    | opt-in extra `edge-tts` (pyproject `edge-tts = [...]`)                    |
| `python-telegram-bot` | 22.8              | LGPL-3.0-only                     | Telegram gateway adapter                           | opt-in extra `telegram` (pyproject `telegram = [...]`)                    |
| `num2words`           | 0.5.14            | LGPL (upstream declares GNU LGPL) | Number-to-words spelling used in speech formatting | transitive dependency of `piper-tts` (arrives only via the `piper` extra) |

License identities were checked against each package's PyPI metadata at the
pinned versions above.

## Obligations and distribution notes

- **Default installs are unaffected.** None of the packages above is in the
  base dependency set; they install only when the user opts into the named
  extra. Users who install and run them locally exercise their own GPL/LGPL
  rights; no source-availability obligation is triggered by mere use.
- **Bundled/redistributed builds.** If you ship a build that bundles any of
  these packages (installer bundles, container images, desktop app bundles,
  vendored wheels), you must, per GPL-3.0 / LGPL-3.0:
  - include the full license text of each bundled copyleft package alongside
    the distribution;
  - for GPL-3.0 packages (`piper-tts`, `phonemizer-fork`, `pilk`): provide or
    offer the complete corresponding source code;
  - for LGPL-3.0 packages (`edge-tts`, `python-telegram-bot`, `num2words`):
    provide the (L)GPL license text, preserve notices, and permit
    re-linking/replacement of the (L)LGPL components (for pure-Python packages
    this generally means shipping them as separate, replaceable modules and
    supplying their source).
- **Full license texts.** The canonical texts are available from the projects
  below and MUST be attached in full to any bundled release:
  - `piper-tts`: <https://github.com/rhasspy/piper> (GPL-3.0-or-later)
  - `phonemizer-fork`: <https://github.com/bootphon/phonemizer> (GPL-3.0-or-later)
  - `pilk`: <https://github.com/yihlelch/pilk> (GPL-3.0)
  - `edge-tts`: <https://github.com/rany2/edge-tts> (LGPL-3.0-only)
  - `python-telegram-bot`: <https://github.com/python-telegram-bot/python-telegram-bot> (LGPL-3.0-only)
  - `num2words`: <https://github.com/savoirfairelinux/num2words> (LGPL)
  - GNU license texts: <https://www.gnu.org/licenses/gpl-3.0.txt>,
    <https://www.gnu.org/licenses/lgpl-3.0.txt>

## Upstream attribution

See `NOTICE` for the upstream MIT attribution and the Haneka modification
copyright notice.
