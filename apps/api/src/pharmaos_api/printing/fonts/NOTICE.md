# Bundled glyph notice

`printing/glyphs.py` is a **generated** table of 1-bit glyph masks. No font
binary is committed or shipped: the table is the only font-derived artefact in
this repository, so the OFL requirement that the Font Software (the `.ttf`
files) is not sold on its own is met by construction.

## Fonts the masks were rasterised from

| Font | Version | Copyright | Source |
| --- | --- | --- | --- |
| Noto Sans Arabic Regular | 2.005 (ttfautohint 1.8.3) | Copyright 2015-2020 Google LLC. All Rights Reserved. | https://github.com/notofonts/arabic |
| Noto Sans Arabic Bold | 2.005 (ttfautohint 1.8.3) | Copyright 2015-2020 Google LLC. All Rights Reserved. | https://github.com/notofonts/arabic |
| Noto Sans Regular | 2.004 (ttfautohint 1.8.3) | Copyright 2015 Google LLC. All Rights Reserved. | https://github.com/notofonts/latin-greek-cyrillic |
| Noto Sans Bold | 2.004 (ttfautohint 1.8.3) | Copyright 2015 Google LLC. All Rights Reserved. | https://github.com/notofonts/latin-greek-cyrillic |

Licence: **SIL Open Font License 1.1**, full text in `OFL.txt` in this
directory. The fonts are redistributable inside a commercial product; the
masks derived from them carry the same licence.

## Reproducing the table

```sh
python apps/api/tools/build_arabic_glyphs.py            # verify the committed table
python apps/api/tools/build_arabic_glyphs.py --write    # regenerate it
```

The generator is a build-time tool only (needs Pillow and fontTools); the API
runtime is pure standard-library and never touches a font file. Running it
without `--write` re-rasterises and compares against the committed table, so a
font upgrade cannot slip in silently. Current table digest:
`bccb84afcef8e07a4b7e8f5f152bf626be9a4cd6154b122eaeeeb2d749386242`.
