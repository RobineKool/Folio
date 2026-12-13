# Offline stock artwork notices

Snapshot assembled 2026-11-17 for identifying portfolio instruments in Folio.
All brand names, logos and trademarks remain with their respective owners.
Folio is independent; inclusion does not imply affiliation or endorsement.
The application MIT license does not relicense these assets.

## LogoAPI.sh

Most files are a selected, finite cache from [LogoAPI.sh](https://logoapi.sh/).
The [terms reviewed on 2026-11-17](https://logoapi.sh/terms) permit app/site use and
caching for company identification. This collection is not the entire provider
catalog and is not intended to build or feed a competing logo service.

The provider combines open artwork, official brand pages, Wikimedia files and
issuer favicons. Its [public repository](https://github.com/logoapi/logo-api) and
the full CDN catalog do not have identical license coverage. Do not describe the
entire downloaded collection as MIT or CC0. Brand-specific rights remain applicable.

## Wikimedia Commons

The Berkshire A/B and Marriott files were obtained from:

- [Berkshire Hathaway.svg](https://commons.wikimedia.org/wiki/File:Berkshire_Hathaway.svg)
- [Marriott International.svg](https://commons.wikimedia.org/wiki/File:Marriott_International.svg)

Their file pages designate the simple text logos as public domain (PD-textlogo).
That copyright designation does not remove trademark rights. The source URL and
designation are retained in each affected manifest entry.

## Ticker labels

Twelve instruments use their ticker as text. The public catalog includes artwork from LogoAPI.sh and the Wikimedia records above.

## Processing and provenance

SVG geometry and colors are preserved after removing XML declarations/comments
and rejecting active/external content. Raster images, including single-image SVG
wrappers, are converted to lossless WebP with a maximum dimension of 128 pixels.
Provider letter tiles, transparent/solid tracking pixels and missing images do
not count toward coverage. Some official website favicons are only 16 pixels and
remain lower resolution than vector artwork.

PDD uses the Pinduoduo operating-brand favicon; different share classes of one
issuer may intentionally share artwork. Mappings and artwork can change after
this snapshot and should be rechecked during maintenance.

The installer preserves this notice, the provenance manifest, the universe and
source overrides under its project license notices. The app loads compiled local
image files only; it does not contact these websites to render user holdings.
