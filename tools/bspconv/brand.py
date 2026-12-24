"""Hamada's Mod logo for the menus (ui.pak's "logo" image), drawn here so the game carries no
other game's branding: a green rounded square with a white lowercase h, in the style of Garry's
Mod's square badge. 64x64, transparent.

The letter is drawn from shapes, so the logo does not depend on a desktop font being installed.

    python3 -m bspconv.brand logo.png     (writes a preview)
"""

import sys

from PIL import Image, ImageDraw, ImageFilter

GREEN_TOP = (142, 210, 66)
GREEN_BOTTOM = (76, 154, 34)
OUTLINE = (34, 86, 18)


def _draw_h(layer, s, fill):
    """A bold geometric lowercase h, centred on an s x s layer."""
    d = ImageDraw.Draw(layer)
    stroke = max(1, int(round(s * 0.105)))
    xl, xr = s * 0.315, s * 0.685
    top, bottom = s * 0.245, s * 0.755
    shoulder = s * 0.475
    cap = stroke / 2.0

    def line(points):
        d.line(points, fill=fill, width=stroke, joint="curve")
        for x, y in (points[0], points[-1]):
            d.ellipse([x - cap, y - cap, x + cap, y + cap], fill=fill)

    # Left stem, right stem, and the arch joining them.
    line([(xl, top), (xl, bottom)])
    line([(xr, shoulder), (xr, bottom)])
    p0, p1, p2, p3 = (xl, shoulder), (xl, s * 0.33), (xr, s * 0.33), (xr, shoulder)
    arch = []
    for i in range(25):
        t = i / 24.0
        u = 1.0 - t
        arch.append((u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
                     u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1]))
    line(arch)


def draw_logo(width=64, height=64):
    k = 4  # drawn big, then scaled down for smooth edges
    W, H = width * k, height * k
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # The badge: a green rounded square, like Garry's Mod's icon
    s = min(W, H) - 4 * k
    x0, y0 = (W - s) // 2, (H - s) // 2
    grad = Image.new("RGBA", (s, s))
    gd = ImageDraw.Draw(grad)
    for y in range(s):
        t = y / (s - 1)
        c = tuple(int(a + (b - a) * t) for a, b in zip(GREEN_TOP, GREEN_BOTTOM))
        gd.line([(0, y), (s, y)], fill=c + (255,))
    radius = s // 5
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=radius, fill=255)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 120), (x0, y0 + k), mask)
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(k)))
    img.paste(grad, (x0, y0), mask)

    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x0, y0, x0 + s - 1, y0 + s - 1], radius=radius,
                        outline=OUTLINE + (255,), width=k)
    # A faint top highlight keeps the flat badge from looking muddy at small menu sizes.
    inset = max(2 * k, s // 14)
    d.rounded_rectangle([x0 + inset, y0 + inset, x0 + s - 1 - inset, y0 + s - 1 - inset],
                        radius=max(1, radius - inset // 2), outline=(255, 255, 255, 46), width=k)

    # The lowercase h: white over a soft dark-green shadow.
    glyph = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    _draw_h(glyph, s, (18, 64, 8, 170))
    front = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    _draw_h(front, s, (255, 255, 255, 255))
    img.alpha_composite(glyph, (x0, y0 + k))
    img.alpha_composite(front, (x0, y0))
    return img.resize((width, height), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    draw_logo().save(sys.argv[1] if len(sys.argv) > 1 else "logo.png")
