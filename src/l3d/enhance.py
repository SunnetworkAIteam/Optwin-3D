"""Enhance a close-up of a part for people to look at.

Board photos are often small, so a little chip covers only a few dozen pixels. Blowing that up plainly gives a
blur; this chain gives a cleaner, crisper view using only OpenCV:

1. a light denoise first, so enlarging does not also enlarge JPEG noise and sensor grain;
2. Lanczos enlargement up to ``MAX_SCALE``;
3. local contrast (CLAHE on lightness only, so colors stay true);
4. an edge-aware sharpen sized to the enlargement.

The result is for viewing only. It cannot recover detail the camera never captured, and it never feeds
measurements (those come from the original photo), which is why the app labels it "enhanced".
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

TARGET_SIDE_PX = 640  # enlarge until the longer side reaches this
ENHANCE_MAX_INPUT_PX = 420  # bigger close-ups are shrunk first: they are sharp already and denoising is slow
MAX_SCALE = 4.0  # beyond this, enlarging only adds smoothness
DENOISE_STRENGTH = 4  # fastNlMeans h; small, so fine text survives
CLAHE_CLIP = 1.8
SHARPEN_AMOUNT = 0.75


def enhance(img: Image.Image) -> tuple[Image.Image, float]:
    """Return the enhanced close-up and the enlargement factor that was applied."""
    bgr = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]
    if min(h, w) >= 8:
        bgr = cv2.fastNlMeansDenoisingColored(bgr, None, DENOISE_STRENGTH, DENOISE_STRENGTH, 7, 21)
    scale = max(1.0, min(MAX_SCALE, TARGET_SIDE_PX / max(1, max(h, w))))
    if scale > 1:
        bgr = cv2.resize(bgr, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_LANCZOS4)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    lab[..., 0] = cv2.createCLAHE(clipLimit=CLAHE_CLIP, tileGridSize=(4, 4)).apply(lab[..., 0])
    bgr = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    sigma = 0.8 + 0.35 * scale  # wider detail band when the image was enlarged more
    soft = cv2.GaussianBlur(bgr, (0, 0), sigma)
    bgr = cv2.addWeighted(bgr, 1 + SHARPEN_AMOUNT, soft, -SHARPEN_AMOUNT, 0)
    return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)), scale
