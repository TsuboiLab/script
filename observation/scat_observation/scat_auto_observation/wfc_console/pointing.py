"""WFC pointing procedure. Existing import paths remain available."""
import math
from astropy.io import fits

from wfc_console.astrometry import ansvr_bash, coordinate, correction_offsets, solve_image, solver_prefix
from wfc_console.mount import check_stop, move_and_settle


def run_loop(target, center, folder, move, capture, solve, stop, report,
             tolerance=30, attempts=3):
    if len(center) != 2 or not all(math.isfinite(v) and v >= 0 for v in center):
        raise ValueError('校正済みの鏡筒中心を指定してください')
    command = target
    for i in range(1, attempts + 1):
        check_stop(stop)
        report(f'{i}/{attempts}　導入 RA {command.ra.deg:.5f}°　Dec {command.dec.deg:.5f}°')
        move(command)
        check_stop(stop)
        path = folder / f'frame_{i}.fits'
        capture(path)
        check_stop(stop)
        header = fits.getheader(path)
        if not (center[0] < header['NAXIS1'] and center[1] < header['NAXIS2']):
            raise ValueError('校正した鏡筒中心が撮像範囲外です')
        wcs = solve(path, command)
        if not wcs.has_celestial:
            raise ValueError('天球WCSを取得できませんでした')
        measured = wcs.celestial.pixel_to_world(*center).icrs
        error = measured.separation(target).arcsec
        if not math.isfinite(error) or error > 5 * 3600:
            raise ValueError('鏡筒中心の解が探索半径5度の範囲外です')
        report(f'実測 RA {measured.ra.deg:.5f}°　Dec {measured.dec.deg:.5f}°　残差 {error:.1f}″')
        check_stop(stop)
        if error <= tolerance:
            if i >= 2:
                return True
            report('初回は許容内。同一指令で再導入し、次のWFC画像で確認します')
            continue
        east, north = correction_offsets(measured, target)
        command = command.spherical_offsets_by(east, north)
    return False
