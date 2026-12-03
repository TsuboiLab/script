import math
import os
import shutil
import subprocess
from pathlib import Path

from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS


def coordinate(ra, dec):
    if not all(math.isfinite(v) for v in (ra, dec)) or not (0 <= ra < 360 and -90 <= dec <= 90):
        raise ValueError('RAは0以上360未満、Decは−90〜90度で指定してください')
    return SkyCoord(ra, dec, unit='deg', frame='icrs')


def correction_offsets(actual, target):
    # Transform first, then drop inherited FK5 equinox metadata on SkyCoord.
    origin = SkyCoord(actual.icrs.frame)
    destination = SkyCoord(target.icrs.frame)
    return origin.spherical_offsets_to(destination)


def ansvr_bash():
    return Path(os.environ.get('LOCALAPPDATA', '')) / 'SCAT' / 'astrometry-ansvr-0.22' / 'bin' / 'bash.exe'


def solver_prefix(solver):
    if solver == 'Windows (ansvr)':
        return [str(ansvr_bash()), '-c', 'export PATH=/bin:/usr/lib/lapack:/usr/lib/astrometry/bin; exec solve-field "$@"', 'solve-field']
    if solver == 'PATH':
        return ['solve-field']
    raise ValueError(f'未対応のソルバー環境：{solver}')


def solve_image(path, hint, solver):
    # A unique run directory prevents stale WCS files from being reused.
    prefix = solver_prefix(solver)
    if not shutil.which(prefix[0]):
        raise FileNotFoundError(f'{prefix[0]} が見つかりません')
    result = subprocess.run([*prefix, '--no-plots', '--overwrite', '--downsample', '2',
                             '--ra', str(hint.ra.deg), '--dec', str(hint.dec.deg),
                             '--radius', '5', path.name], cwd=path.parent, timeout=120,
                            capture_output=True, text=True, errors='replace')
    if result.returncode or not path.with_suffix('.solved').exists():
        raise ValueError(f'プレートソルブ失敗: {result.stderr[-500:] or result.stdout[-500:]}')
    return WCS(fits.getheader(path.with_suffix('.wcs')))


