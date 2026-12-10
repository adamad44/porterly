"""Generate the Assistant PWA icons and portrait iPhone launch artwork with Pillow."""
import sys
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw


# The same gradient and shapes feed the SVG and raster artwork.
STOPS = [(0, "#233059"), (0.48, "#3750aa"), (1, "#3275ef")]
SPLASH_SIZES = [(390, 844), (393, 852), (402, 874), (430, 932), (440, 956)]


def stars(size, maskable):
    inset = 0.83 if maskable else 1
    return [
        (0.48 * size, 0.54 * size, 0.29 * size * inset, "#ffffff"),
        ((0.48 + 0.23 * inset) * size, (0.54 - 0.24 * inset) * size, 0.09 * size * inset, "#dce8ff"),
    ]


def sparkle(cx, cy, radius):
    """Four cubic arcs from the top point clockwise around the star."""
    arc = ((0, -1), (0.16, -0.38), (0.38, -0.16), (1, 0))
    for quarter in range(4):
        points = []
        for x, y in arc:
            for _ in range(quarter):
                x, y = -y, x
            points.append((cx + radius * x, cy + radius * y))
        yield points


def palette(length):
    stops = [(offset, ImageColor.getrgb(colour)) for offset, colour in STOPS]
    colours = []
    for i in range(length):
        t = i / (length - 1)
        left, right = next((a, b) for a, b in zip(stops, stops[1:], strict=False) if t <= b[0])
        fraction = (t - left[0]) / (right[0] - left[0])
        colours.append(tuple(round(a + (b - a) * fraction) for a, b in zip(left[1], right[1], strict=False)))
    return colours


def render(size, maskable=False):
    resolution = size * 3
    colours = palette(resolution * 2 - 1)
    background = Image.new("RGB", (resolution, resolution))
    background.putdata([c for y in range(resolution) for c in colours[y:y + resolution]])

    draw = ImageDraw.Draw(background)
    for cx, cy, radius, colour in stars(resolution, maskable):
        border = []
        for arc in sparkle(cx, cy, radius):
            for sample in range(41):
                t = sample / 40
                weights = ((1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t ** 2, t ** 3)
                border.append(tuple(sum(weight * p[axis] for weight, p in zip(weights, arc, strict=False)) for axis in (0, 1)))
        draw.polygon(border, fill=colour)
    return background.resize((size, size), Image.Resampling.LANCZOS)


def svg():
    def point(p):
        return f"{p[0]:g} {p[1]:g}"

    gradient = "".join(f'<stop offset="{t:g}" stop-color="{colour}"/>' for t, colour in STOPS)
    paths = []
    for cx, cy, radius, colour in stars(100, False):
        arcs = list(sparkle(cx, cy, radius))
        path = "M" + point(arcs[0][0]) + "".join("C" + " ".join(map(point, arc[1:])) for arc in arcs) + "Z"
        paths.append(f'<path d="{path}" fill="{colour}"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
            '<defs><linearGradient id="g" x1="0%" y1="0%" x2="100%" y2="100%">'
            f'{gradient}</linearGradient></defs>'
            '<rect width="100" height="100" fill="url(#g)"/>'
            + "".join(paths) + "</svg>\n")


def save_splashes(out):
    size = 88 * 3
    icon = render(size)
    mask = Image.new("L", (size * 3, size * 3))
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, size * 3 - 1, size * 3 - 1), radius=round(size * 3 * 0.23), fill=255,
    )
    mask = mask.resize((size, size), Image.Resampling.LANCZOS)
    for width, height in SPLASH_SIZES:
        pixels = (width * 3, height * 3)
        position = ((pixels[0] - size) // 2, (pixels[1] - size) // 2)
        for scheme, colour in [("light", "#ffffff"), ("dark", "#000000")]:
            artwork = Image.new("RGB", pixels, colour)
            artwork.paste(icon, position, mask)
            artwork.save(out / f"splash-{width}x{height}-{scheme}.png", optimize=True)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for name, size, maskable in [
        ("apple-touch-icon.png", 180, False), ("icon-192.png", 192, False), ("icon-512.png", 512, False),
        ("icon-maskable-512.png", 512, True), ("favicon-32.png", 32, False),
    ]:
        render(size, maskable).save(out / name, optimize=True)
    (out / "icon.svg").write_text(svg(), encoding="utf-8")
    save_splashes(out)
