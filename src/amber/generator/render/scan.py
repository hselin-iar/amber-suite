"""augraphy scan noise over a page image -> PNG.

augraphy draws from the global `random`, `numpy.random` and OpenCV RNGs, so the call seeds all
three from `seed` under a lock and restores the Python and numpy states afterwards (OpenCV's
state cannot be read back; it is reseeded on every call). The augmentations are a fixed
subset, `SCAN_AUGMENTATIONS`, applied in order without `AugraphyPipeline`: the pipeline writes
every input to `./augraphy_cache/` and some augmentations read that cache back (state across
calls), `default_augraphy_pipeline` raises for some seeds on Python 3.12, its `Scribbles`
downloads fonts, and `BadPhotoCopy` trips a numba assertion. The PNG carries no metadata
chunks (no time, no software tag).
Byte-identical output is guaranteed on one platform and dependency lock; pixel maths may differ
across CPU architectures.
"""

from __future__ import annotations

import random
import threading
from typing import TYPE_CHECKING, Any

from amber.generator.seed import derive_seed

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = ["SCAN_AUGMENTATIONS", "scan_noise"]

SCAN_AUGMENTATIONS: tuple[tuple[str, float], ...] = (
    ("InkBleed", 0.5),
    ("LowInkRandomLines", 0.3),
    ("NoiseTexturize", 0.5),
    ("BrightnessTexturize", 0.5),
    ("SubtleNoise", 0.7),
    ("DirtyDrum", 0.3),
    ("LightingGradient", 0.3),
    ("Gamma", 0.5),
    ("Jpeg", 0.5),
)
"""(augraphy class, probability), applied in this order."""
_PDF_DPI = 150
_LOCK = threading.Lock()


def scan_noise(png_or_pdf_page_image: bytes, seed: int) -> bytes:
    """Apply seeded scan noise to a page image (PNG/JPEG, or the first page of a PDF)."""
    image = _decode(png_or_pdf_page_image)
    # Imported before seeding: importing augraphy draws from the global RNGs.
    import augraphy  # noqa: F401  # pyright: ignore[reportMissingTypeStubs, reportUnusedImport]
    import cv2
    import numpy as np

    derived = derive_seed(seed, "scan_noise") % 2**32
    with _LOCK:
        py_state = random.getstate()
        np_state = np.random.get_state()
        try:
            random.seed(derived)
            np.random.seed(derived)
            cv2.setRNGSeed(derived % 2**31)
            noisy = _apply(image)
        finally:
            random.setstate(py_state)
            np.random.set_state(np_state)
    ok, encoded = cv2.imencode(
        ".png", np.ascontiguousarray(noisy), [cv2.IMWRITE_PNG_COMPRESSION, 6]
    )
    if not ok:
        raise ValueError("could not encode the noisy page as PNG")
    return encoded.tobytes()


def _apply(image: NDArray[np.uint8]) -> NDArray[np.uint8]:
    import augraphy  # pyright: ignore[reportMissingTypeStubs]
    import numpy as np

    for name, p in SCAN_AUGMENTATIONS:
        step: Any = getattr(augraphy, name)(p=p)
        out = step(image)  # an augmentation returns None when its probability draw skips it
        if out is not None:
            image = np.asarray(out, dtype=np.uint8)
    return image


def _decode(data: bytes) -> NDArray[np.uint8]:
    import cv2
    import numpy as np

    if data.startswith(b"%PDF-"):
        return _rasterise_first_page(data)
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("scan_noise needs a PNG/JPEG page image or a PDF")
    return np.asarray(image, dtype=np.uint8)


def _rasterise_first_page(data: bytes) -> NDArray[np.uint8]:
    import cv2
    import numpy as np
    import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]

    pdf = pdfium.PdfDocument(data)
    try:
        if len(pdf) == 0:
            raise ValueError("scan_noise got a PDF with no pages (no image to scan)")
        page: Any = pdf[0]
        rgb = np.asarray(page.render(scale=_PDF_DPI / 72).to_numpy(), dtype=np.uint8)
    finally:
        pdf.close()
    return np.asarray(cv2.cvtColor(rgb[:, :, :3], cv2.COLOR_RGB2BGR), dtype=np.uint8)
