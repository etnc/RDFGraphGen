# RDFGraphGen logo

The mark is a small RDF graph caught mid-generation: its left side is still a
template (dotted edges, open nodes), its right side is generated data (solid
edges, filled nodes). That is what the tool does: SHACL shapes in, RDF graphs out.

## Files in this folder

| File | What it is |
|---|---|
| `logo-signal-on-light.png` | Full logo for light backgrounds, 1600 px wide. Used by the project README. |
| `logo-signal-on-dark.png` | Full logo for dark backgrounds, 1600 px wide. Used by the project README. |
| `svg/logo-*.svg` | Full logo (mark and name), vector. |
| `svg/mark-*.svg` | The mark on its own, vector. |
| `svg/icon-signal.svg`, `svg/icon-graphite.svg` | Square app icon / avatar tile. |

The SVGs have the name converted to shapes, so no font is needed. They are the
originals: for a PNG at any size, export from them, for example

```bash
rsvg-convert -w 512 svg/mark-signal-on-light.svg -o mark-512.png
```

or open them in Inkscape, Figma or Illustrator.

The logo and the mark each come in six versions:

| Version | Use it on |
|---|---|
| `signal-on-light` | White or light backgrounds. **The default.** |
| `signal-on-dark` | Dark backgrounds. |
| `graphite-on-light` | Light backgrounds where colour isn't wanted (papers, greyscale slides). |
| `graphite-on-dark` | Dark backgrounds, no colour. |
| `black` | One-colour print. |
| `white` | One colour on a dark or Signal background. |

## Showing the logo in a README

Switches between the light and dark version with GitHub's theme:

```html
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/etnc/RDFGraphGen/main/docs/logo/logo-signal-on-dark.png">
    <img alt="RDFGraphGen" src="https://raw.githubusercontent.com/etnc/RDFGraphGen/main/docs/logo/logo-signal-on-light.png" width="420">
  </picture>
</p>
```

## Colours

| Name | Hex | Role |
|---|---|---|
| Signal | `#E8461B` | Generated graph, on light backgrounds; app icon background |
| Signal, on dark | `#FF7646` | Generated graph, on dark backgrounds |
| Template grey | `#949BA6` | Template edges and open nodes, on light |
| Template grey, on dark | `#6D7480` | Template edges and open nodes, on dark |
| Signal tint | `#FFC2AD` | Template part when the mark sits on Signal |
| Graphite | `#16181D` | Name; graph in the colourless version |
| Off-white | `#F2F3F5` | Name on dark backgrounds |

The logo reads well in white on Signal, but small white text on Signal does not
have enough contrast: keep body text off the orange.

## Typeface

Outfit SemiBold (600), letter spacing −1%. Free on Google Fonts:
https://fonts.google.com/specimen/Outfit

## A few rules

- **Clear space:** leave at least the height of the capital letters free on every side.
- **Minimum size:** the full logo 120 px wide on screen (25 mm in print); the mark alone 20 px.
- Keep the two-tone idea: grey template, coloured graph. Don't colour the template part orange.
- Don't stretch, rotate, outline or add shadows or gradients.
