import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree


def annular_flux(image, x, y, width, aperture, inner, outer):
    """Return aperture counts and a local sky estimate; distances are in FWHM."""
    radius = outer * width
    h, w = image.shape
    if min(x, y, w - 1 - x, h - 1 - y) < radius:
        return None
    left, top = int(np.ceil(x-radius)), int(np.ceil(y-radius))
    patch = image[top:int(y+radius)+1, left:int(x+radius)+1]
    yy, xx = np.ogrid[:patch.shape[0], :patch.shape[1]]
    r = np.hypot(xx+left-x, yy+top-y)
    inside = r <= aperture * width
    ring = patch[(r > inner * width) & (r <= radius)]
    if not ring.size or not inside.any():
        return None
    gross = float(patch[inside].sum(dtype=float))
    bg = float(ring.mean() * inside.sum())
    return dict(flux=gross-bg, gross=gross, bg=bg, noise=float(ring.std()))


def radial_width(signal, x, y):
    """Diameter at the first outward half-peak crossing of the radial profile."""
    limit = min(x, y, signal.shape[1]-1-x, signal.shape[0]-1-y)
    angles = np.arange(32) * (2*np.pi/32)
    dx, dy = np.cos(angles), np.sin(angles)
    start = 0
    peak = 0.
    previous = 0.
    while start / 2 < limit:
        radii = np.arange(start, min(start+32, int(2*limit)+1)) * .5
        yy = y + radii[:, None]*dy
        xx = x + radii[:, None]*dx
        profile = ndi.map_coordinates(signal, [yy, xx], order=1).mean(axis=1)
        for radius, intensity in zip(radii, profile):
            peak = max(peak, intensity)
            if peak > 0 and intensity <= peak/2 < previous:
                return 2*(radius-.5 + .5*(previous-peak/2)/(previous-intensity))
            previous = intensity
        start += 32
    return None


def isolated_photometry(image, signal, centers):
    if not centers:
        return []
    tree = cKDTree(centers)
    rows = []
    for x, y in centers:
        width = radial_width(signal, x, y)
        if width is None or len(tree.query_ball_point((x,y), 2.5*width)) != 1:
            continue
        counts = annular_flux(image, x, y, width, 2.5, 3., 4.)
        if counts and counts['flux'] > 0:
            rows.append(dict(x=x, y=y, fwhm=width, **counts))
    return sorted(rows, key=lambda item: item['flux'], reverse=True)
