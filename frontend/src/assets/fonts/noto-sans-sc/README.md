# Noto Sans SC

The new interface uses Noto Sans SC 2.004 (the variable font with weights 100 to 900) by Adobe and Google, distributed under the SIL Open Font License 1.1. The complete notice is in [OFL.txt](OFL.txt).

The files here are a modified version: the whole font is split into unicode-range subsets saved as WOFF, so a page downloads only the characters it shows. No glyphs are drawn or changed, and every character of the original font is kept in one of the slices. The interface refers to the family as `Folio Sans SC`; the Reserved Font Name "Source" is not used.

`frontend/scripts/build_cjk_font.py` regenerates the slices and `frontend/src/abyss/styles/fonts.css` from the original `NotoSansSC-VF.ttf`.
