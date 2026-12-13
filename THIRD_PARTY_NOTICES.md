# Third-party notices

The application source, original Folio SVG scene, SDK, examples and official adapter source are licensed under [MIT](LICENSE). The following third-party items retain their own licenses; the project license does not replace them.

| Item | Location | License and source |
| --- | --- | --- |
| Barlow Condensed ExtraBold Italic | `frontend/src/assets/folio/BarlowCondensed-ExtraBoldItalic.ttf` | SIL OFL 1.1, Copyright 2017 The Barlow Project Authors. Complete [license](frontend/src/assets/folio/OFL-BarlowCondensed.txt); [upstream](https://github.com/jpt/barlow). Unmodified font. |
| Noto Sans SC | `frontend/src/assets/fonts/noto-sans-sc/*.woff` | SIL OFL 1.1, Copyright 2014-2021 Adobe, with Reserved Font Name "Source". Complete [license](frontend/src/assets/fonts/noto-sans-sc/OFL.txt); [upstream](https://github.com/notofonts/noto-cjk). Split into unicode-range subsets without changing any glyph; see the [font notes](frontend/src/assets/fonts/noto-sans-sc/README.md). |
| Simple Icons SVG artwork | `frontend/src/assets/icons/*.svg` | [CC0 1.0](frontend/src/assets/icons/CC0-1.0.txt); [upstream license](https://github.com/simple-icons/simple-icons/blob/develop/LICENSE.md). See the [asset inventory](frontend/src/assets/icons/README.md). |
| Offline stock logos | `frontend/src/assets/icons/stocks/*.{svg,webp}` | Selected LogoAPI.sh cache and individually identified Wikimedia files. These are not covered by Folio's MIT license or by a blanket CC0 grant. See [stock artwork notices](frontend/src/assets/icons/stocks/NOTICE.md) and the [per-file provenance and hashes](frontend/src/assets/icons/stocks/manifest.json). |
| Rust crates linked into historical protocol 1/2 parsers | `backend/adapters/official-src/Cargo.lock` | Historical notices remain in [THIRD_PARTY_LICENSES.txt](backend/adapters/official-src/THIRD_PARTY_LICENSES.txt) and the original signed test archives. These are retired execution formats. |
| Rust crates linked into protocol 3 connectors | `backend/connector_v3/packages/*/Cargo.lock` | Each signed connector includes its pinned crate notices in `THIRD_PARTY_LICENSES.txt`. The installer also preserves the bundled connectors' exact signed license and notice text under `_internal/licenses/connectors/<package-id>/`. The optional Bybit archive retains its own notices. The SDK and connector code use MIT; locked third-party crates retain their own notices. |

Brand names and logos identify financial instruments and services. Their trademarks remain with their respective owners; this project is independent and does not imply endorsement.

The optional browser reader uses Playwright (Apache-2.0); the Windows desktop reader uses UIAutomation for Python (Apache-2.0) and comtypes (MIT). Microsoft Edge and the uSMART client are separately installed third-party applications, are not distributed in this source archive, and retain their own terms.

Source installations obtain Python and JavaScript dependencies from the versions in `requirements.lock.txt` and `frontend/package-lock.json`. Their license files remain in the installed distributions. The Windows installer bundles Python, dependencies, the Playwright driver (including its Node runtime), Tcl/Tk and the compiled frontend. Full notices and a component inventory are preserved under the installed `_internal/licenses/` directory; Python's combined license includes the Tcl/Tk notices. Playwright's driver also retains its own license and third-party notices. Edge and the uSMART client are not bundled.

The Windows package is built with [PyInstaller](https://pyinstaller.org/) (GPL-2.0-or-later with its bootloader distribution exception) and [Inno Setup](https://jrsoftware.org/isinfo.php) (see its [license](https://jrsoftware.org/files/is/license.txt)). The application remains MIT-licensed; these build tools do not replace the individual dependencies' licenses. Build instructions are in [Windows installer maintenance](docs/maintenance/windows-installer.md).

The decorative ocean/prism scene is original vector artwork. It has no downloaded character art, stock photographs or video. See [visual asset notes](frontend/src/assets/folio/README.md).
