import numpy as np
from astropy.io import fits
from PIL import Image, ImageDraw
from src.base__point_detector import point_sources


def preview(image, marks=(), *, center=None):
    height, width = image.shape
    stride = max(1, (width + 999) // 1000)
    data = np.asarray(image[::stride, ::stride], dtype=float)
    low, high = np.percentile(data, [1, 99.8])
    gray = np.clip((data - low) * 255 / max(1., high - low), 0, 255).astype('uint8')
    frame = Image.fromarray(gray).convert('RGB')
    pen = ImageDraw.Draw(frame)
    if center is not None and 0 <= center[0] < width and 0 <= center[1] < height:
        x, y = (value / stride for value in center)
        for line in ((x-18, y, x+18, y), (x, y-18, x, y+18)):
            pen.line(line, fill='black', width=5)
            pen.line(line, fill='yellow', width=2)
    for x, y, color in marks:
        x, y = x / stride, y / stride
        pen.ellipse((x-6, y-6, x+6, y+6), outline=color, width=2)
    return frame


def inspect_sample(path):
    image = fits.getdata(path)
    h, w = image.shape
    # Aggregate 4x4 pixels for full-field guide-source detection, then map
    # centroids back to the original zero-based coordinate system.
    binned = image[:h//4*4, :w//4*4].reshape(h//4, 4, w//4, 4).mean(axis=(1, 3))
    sources = [(4*p['x']+1.5, 4*p['y']+1.5) for p in point_sources(binned)]
    return preview(image, [(x, y, 'cyan') for x, y in sources]), sources
