"""Draws every Quadrahelm logo file from one source: Inter Tight 600's own outlines and one flat blue square.

Run from the repository root (needs fonttools and brotli):
    python3 runtime/tower_assets/logos/quadrahelm/make.py
The Ledgers Lab logo in the side-by-side files is copied as it is from ledgerslab.svg and ledgerslab-light.svg.
link-preview.png is link-preview.svg drawn by a browser, because link previews don't take SVG. After a change, run from this folder:
    chromium --headless --screenshot=link-preview.png --window-size=1200,630 --hide-scrollbars link-preview.svg
and put the SVG's new SHA-256 in tests/test_team.py, which fails until then.
"""
import pathlib
import re

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

HERE = pathlib.Path(__file__).resolve().parent
FONT = TTFont(HERE.parents[1] / "fonts" / "inter-tight-latin-600-normal.woff2")
BLUE, PAPER, INK, VOID = "#7B93FF", "#F6F6F3", "#0E1130", "#08090A"
SQUARE, GAP, TRACKING = .30, .10, -.04          # in ems: the square's side, its distance from the letters, letter spacing
GLYPHS, CMAP, EM = FONT.getGlyphSet(), FONT.getBestCmap(), FONT["head"].unitsPerEm


def bounds(char):
    pen = BoundsPen(GLYPHS)
    GLYPHS[CMAP[ord(char)]].draw(pen)
    return pen.bounds


LOW, TOP = bounds("Q")[1], max(bounds("Q")[3], bounds("d")[3])


def art(text, ink):
    """The letters and the square, baseline at 0, y pointing up. Returns the drawing and its width."""
    pen, x, right = SVGPathPen(GLYPHS, lambda v: f"{v:.0f}"), -bounds(text[0])[0], 0
    for char in text:
        GLYPHS[CMAP[ord(char)]].draw(TransformPen(pen, (1, 0, 0, 1, x, 0)))
        right = x + bounds(char)[2]
        x += FONT["hmtx"][CMAP[ord(char)]][0] + TRACKING * EM
    at, side = right + GAP * EM, SQUARE * EM
    return (f'<path fill="{ink}" d="{pen.getCommands()}"/>'
            f'<rect x="{at:.0f}" y="0" width="{side:.0f}" height="{side:.0f}" fill="{BLUE}"/>'), at + side


def svg(box, body, label="Quadrahelm"):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}" role="img" aria-label="{label}">{body}</svg>\n'


def plain(text, ink):
    body, width = art(text, ink)
    return svg(f"0 0 {width:.0f} {TOP - LOW:.0f}", f'<g transform="translate(0 {TOP:.0f}) scale(1 -1)">{body}</g>')


def icon(ink, ground, share):
    """The short form on a tile. `share` is how much of the tile's width it fills."""
    body, width = art("Q", ink)
    k = 512 * share / width
    return svg("0 0 512 512", f'<rect width="512" height="512" rx="114" fill="{ground}"/><g transform="translate('
               f'{(512 - width * k) / 2:.2f} {256 + bounds("Q")[3] / 2 * k:.2f}) scale({k:.5f} {-k:.5f})">{body}</g>')


def link_preview():
    """The short form on the picture a shared link shows. It sits in the middle
    square, because WhatsApp and others may crop the picture to a square."""
    body, width = art("Q", PAPER)
    k = 400 / width
    return svg("0 0 1200 630", f'<rect width="1200" height="630" fill="{VOID}"/><g transform="translate('
               f'{(1200 - width * k) / 2:.2f} {315 + (TOP + LOW) / 2 * k:.2f}) scale({k:.5f} {-k:.5f})">{body}</g>')


def pair(ink, company):
    """Ledgers Lab, a thin line, Quadrahelm (AJ's choice A, 31 December 2026)."""
    source = (HERE.parent / company).read_text()
    inner = re.search(r"<svg[^>]*>(.*)</svg>", source, re.S).group(1).strip()
    body, width = art("Quadrahelm", ink)
    k = 28.8 / (TOP - LOW)
    start = 210.07 + 22 + 1 + 22
    return svg(f"0 0 {start + width * k:.2f} 36", f'<g>{inner}</g><rect x="232.07" y="0" width="1" height="36" fill="{ink}" opacity=".45"/>'
               f'<g transform="translate({start:.2f} {3.6 + TOP * k:.2f}) scale({k:.5f} {-k:.5f})">{body}</g>', "Ledgers Lab, Quadrahelm")


FILES = {
    "word-on-dark.svg": plain("Quadrahelm", PAPER), "word-on-light.svg": plain("Quadrahelm", INK),
    "short-on-dark.svg": plain("Q", PAPER), "short-on-light.svg": plain("Q", INK),
    "icon-dark.svg": icon(PAPER, VOID, .60), "icon-light.svg": icon(INK, PAPER, .60), "tab-icon.svg": icon(PAPER, VOID, .78),
    "with-ledgers-lab-on-dark.svg": pair(PAPER, "ledgerslab-light.svg"), "with-ledgers-lab-on-light.svg": pair(INK, "ledgerslab.svg"),
    "link-preview.svg": link_preview(),
}

if __name__ == "__main__":
    for name, text in FILES.items():
        (HERE / name).write_text(text)
