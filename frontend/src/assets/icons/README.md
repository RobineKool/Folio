# Asset icons

Both interfaces use `../../AssetBrand.tsx` and `../../assetBrands.ts`. Imported image
URLs are never used. Viewing holdings sends no logo requests to third parties.

## Original small catalog

The 12 top-level SVG files were downloaded 2026-09-24 from
[Simple Icons](https://github.com/simple-icons/simple-icons/tree/develop/icons).
They retain [CC0-1.0](CC0-1.0.txt). Only their static paths are used. Brand names
and trademarks remain with their owners. Local Microsoft/Oracle/Amazon drawings,
stablecoin identifiers and generic fund/cash symbols remain available as fallbacks.

## Expanded stock catalog

The `stocks/` directory is a separate finite cache: 614 stock tickers in the
2026-11-17 snapshot, including the S&P 500 and Nasdaq-100 lists and 96 extra tickers.
See [coverage and maintenance](../../../../docs/maintenance/stock-icons.md),
[artwork notices](stocks/NOTICE.md), [universe](stocks/universe.json),
[provenance](stocks/manifest.json) and [source overrides](stocks/overrides.json).
Do not apply the Simple Icons license to this whole directory.

`../../stockLogos.ts` imports validated local SVG/WebP files as separate Vite assets.
Only stock-category assets use the expanded catalog, avoiding collisions with
crypto tokens and funds. A recognized icon hint is considered before the symbol.
`EQ_` prefixes, Berkshire A/B separators, BF.B and PBR.A separators are normalized
for presentation only; stored symbols and quote mappings stay unchanged. TSMC maps
to TSM. Historical ticker GOLD is deliberately not mapped to Barrick (now B).

Artwork is rendered through `<img>`, never injected as SVG HTML. SVG scripts,
external references, event handlers and XML entities are rejected by the importer;
embedded raster wrappers are decoded and saved as WebP. Broken cached images fall
back to ticker text. Unknown new-interface stocks display ticker text; other
unknown assets retain their existing generic/issuer fallbacks.

This is an offline snapshot, not an automatic promise of coverage for future
constituents, arbitrary securities, funds, crypto tokens or international markets.
