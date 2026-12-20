"""Representative selection for recordings from a trusted screenshot adapter."""

import hashlib
import io

from PIL import Image


def fingerprint(data):
    with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
        if im.width * im.height > 16_000_000 or im.is_animated:
            raise ValueError("unsupported capture")
        sample = im.convert("RGB").resize((9, 8))
        rgb = sample.resize((1, 1)).getpixel((0, 0))
        pixels = sample.convert("L").tobytes()
        bits = sum(
            (pixels[i] > pixels[i + 1]) << j
            for j, i in enumerate(i for i in range(72) if i % 9 != 8)
        )
        return dict(
            digest=hashlib.sha256(data).hexdigest(),
            size=list(im.size),
            color=list(rgb),
            bits=bits,
        )


def similar(a, b, threshold):
    if a["digest"] == b["digest"]:
        return True
    return (
        a["size"] == b["size"]
        and max(abs(x - y) for x, y in zip(a["color"], b["color"], strict=True)) <= 4
        and (a["bits"] ^ b["bits"]).bit_count() <= threshold
    )
