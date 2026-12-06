"""Reproducible full-frame compositing with CAD-visible product coverage."""


class LayerError(ValueError):
    pass


def composite(background, product, foreground, mask, frame, *, shadow=None):
    try:
        from PIL import Image, ImageChops
    except ImportError as exc:
        raise LayerError("Pillow is required for same-camera product placement") from exc

    def load(path, *, require_alpha=False):
        with Image.open(path) as image:
            if image.size != frame or (require_alpha and image.mode != "RGBA"):
                raise LayerError("use the same native frame for all layers, with real RGBA product/foreground")
            return image.convert("RGBA")

    base = load(background)
    if base.getchannel("A").getextrema() != (255, 255):
        raise LayerError("background must be opaque")
    layer = load(product, require_alpha=True)
    visibility = Image.frombytes("L", frame, mask)
    alpha = layer.getchannel("A")
    if alpha.getextrema() != (0, 255):
        raise LayerError("product layer must have real transparent and opaque pixels")
    binary_alpha = alpha.point(lambda x: 255 if x >= 128 else 0)
    missing = ImageChops.subtract(visibility, binary_alpha)
    if missing.getbbox():
        raise LayerError("placed product layer does not cover the locked, visible CAD footprint")
    layer.putalpha(ImageChops.multiply(alpha, visibility))
    if shadow is not None:
        base.alpha_composite(load(shadow, require_alpha=True))
    base.alpha_composite(layer)
    if foreground:
        above = load(foreground, require_alpha=True)
        covered = ImageChops.multiply(above.getchannel("A"), visibility).point(lambda x: 255 if x >= 128 else 0)
        if covered.getbbox():
            raise LayerError("foreground hides product pixels visible in the locked projection")
        base.alpha_composite(above)
    return base
