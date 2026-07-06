"""Generate packaging/echotrans.ico (multi-size) with PIL — no binary assets in repo."""
from pathlib import Path

from PIL import Image, ImageDraw

ACCENT = (109, 94, 245, 255)
BG = (10, 10, 15, 255)


def draw(size: int) -> Image.Image:
    s = size / 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=int(14 * s), fill=BG)
    d.rounded_rectangle([24 * s, 10 * s, 40 * s, 36 * s], radius=int(8 * s), fill=ACCENT)
    d.arc([16 * s, 24 * s, 48 * s, 50 * s], start=0, end=180, fill=ACCENT, width=max(2, int(4 * s)))
    d.line([32 * s, 50 * s, 32 * s, 56 * s], fill=ACCENT, width=max(2, int(4 * s)))
    d.line([23 * s, 56 * s, 41 * s, 56 * s], fill=ACCENT, width=max(2, int(4 * s)))
    return img


if __name__ == "__main__":
    out = Path(__file__).parent / "echotrans.ico"
    imgs = [draw(s) for s in (16, 24, 32, 48, 64, 128, 256)]
    imgs[-1].save(out, sizes=[(i.width, i.height) for i in imgs], append_images=imgs[:-1])
    print(f"wrote {out}")
