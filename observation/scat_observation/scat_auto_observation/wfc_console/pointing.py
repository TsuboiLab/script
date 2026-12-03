"""WFC pointing procedure. Existing import paths remain available."""
import math
import numpy as np
from astropy.io import fits
from astropy import units as u

from wfc_console.astrometry import ansvr_bash, coordinate, correction_offsets, solve_image, solver_prefix
from wfc_console.mount import check_stop, move_and_settle


def run_loop(target, center, folder, move, capture, solve, stop, report,
             tolerance=30, attempts=5, fallback_tolerance=40):
    if len(center) != 2 or not all(math.isfinite(v) and v >= 0 for v in center):
        raise ValueError('校正済みの鏡筒中心を指定してください')
    command = target
    previous = None
    waypoint = None
    waypoint_used = False
    def measure(path, hint):
        check_stop(stop)
        capture(path)
        check_stop(stop)
        header = fits.getheader(path)
        if not (center[0] < header['NAXIS1'] and center[1] < header['NAXIS2']):
            raise ValueError('校正した鏡筒中心が撮像範囲外です')
        wcs = solve(path, hint)
        if not wcs.has_celestial:
            raise ValueError('天球WCSを取得できませんでした')
        measured = wcs.celestial.pixel_to_world(*center).icrs
        tx, ty = wcs.celestial.world_to_pixel(target)
        residual = np.array([float(tx) - center[0], float(ty) - center[1]])
        if not np.isfinite(residual).all() or not measured.separation(target).arcsec <= 5 * 3600:
            raise ValueError('WFCの残差を有効な範囲で測定できません')
        return measured, residual

    for i in range(1, attempts + 1):
        check_stop(stop)
        if waypoint is not None:
            report(f'{i}/{attempts}　MoTへ中間座標を送信・整定待ち　RA {waypoint.ra.deg:.5f}°　Dec {waypoint.dec.deg:.5f}°')
            move(waypoint)
            check_stop(stop)
            waypoint = None
        report(f'{i}/{attempts}　MoTへ座標送信・移動と整定待ち　RA {command.ra.deg:.5f}°　Dec {command.dec.deg:.5f}°')
        move(command)
        check_stop(stop)
        for pair in range(2):
            report(f'{i}/{attempts}　WFC撮像・ソルブ（1枚目）')
            first, a = measure(folder / f'frame_{i}_check.fits', command)
            report(f'{i}/{attempts}　WFC撮像・ソルブ（2枚目）')
            second, b = measure(folder / f'frame_{i}.fits', command)
            if np.max(np.abs(a - b)) <= tolerance / 2:
                break
            report(f'{i}/{attempts}　測定差が大きい（ΔX {a[0]-b[0]:+.1f} px、ΔY {a[1]-b[1]:+.1f} px）')
        else:
            report('未収束：同じ位置で撮像した2枚の測定が一致しません')
            return False
        east, north = correction_offsets(first, second)
        measured = first.spherical_offsets_by(east / 2, north / 2)
        error = measured.separation(target).arcsec
        residual = (a + b) / 2
        dx, dy = residual
        report(f'{i}/{attempts}　2枚の平均残差　ΔX {dx:+.1f} px　ΔY {dy:+.1f} px　離角 {error:.1f}″')
        check_stop(stop)
        if previous is not None:
            old_command, old_measured, old_residual = previous
            sent = correction_offsets(old_command, command)
            actual = correction_offsets(old_measured, measured)
            report(f'{i}/{attempts}　補正応答：指令 東{sent[0].arcsec:+.1f}″ 北{sent[1].arcsec:+.1f}″ ／ '
                   f'実測 東{actual[0].arcsec:+.1f}″ 北{actual[1].arcsec:+.1f}″ ／ '
                   f'残差 ({old_residual[0]:+.1f}, {old_residual[1]:+.1f}) → ({dx:+.1f}, {dy:+.1f}) px')
        if np.max(np.abs(a)) <= tolerance and np.max(np.abs(b)) <= tolerance:
            return tolerance
        if previous is not None and np.max(np.abs(residual)) >= np.max(np.abs(old_residual)):
            sent_distance = math.hypot(sent[0].arcsec, sent[1].arcsec)
            actual_distance = math.hypot(actual[0].arcsec, actual[1].arcsec)
            if (not waypoint_used and i < attempts and sent_distance >= 20
                    and actual_distance <= min(10, .2 * sent_distance)):
                # Approach the same final command from the direction of the original correction.
                waypoint = command.spherical_offsets_by(
                    (-180 * sent[0].arcsec / sent_distance) * u.arcsec,
                    (-180 * sent[1].arcsec / sent_distance) * u.arcsec,
                )
                waypoint_used = True
                report(f'{i}/{attempts}　画像上の移動が小さいため、中間座標（補正先から約3分角）経由で1回だけ再導入')
                continue
            report('通常補正を停止：2枚で確認した残差が縮まりませんでした')
            break
        if i == attempts:
            report(f'通常補正を停止：最大{attempts}回に達しました')
            break
        previous = command, measured, residual
        east, north = correction_offsets(measured, target)
        command = command.spherical_offsets_by(east, north)
        report(f'{i}/{attempts}　補正座標を計算　RA {command.ra.deg:.5f}°　Dec {command.dec.deg:.5f}°')
    report(f'最終確認：X/Y各±{fallback_tolerance:g} pxで新しいWFC画像を2枚測定')
    _, a = measure(folder / 'fallback_check.fits', command)
    _, b = measure(folder / 'fallback_final.fits', command)
    check_stop(stop)
    report(f'最終確認の残差：1枚目 ({a[0]:+.1f}, {a[1]:+.1f}) px ／ 2枚目 ({b[0]:+.1f}, {b[1]:+.1f}) px')
    if (np.max(np.abs(a - b)) <= tolerance / 2
            and max(np.max(np.abs(a)), np.max(np.abs(b))) <= fallback_tolerance):
        return fallback_tolerance
    report(f'未収束：±{fallback_tolerance:g} pxでの最終確認に合格しませんでした')
    return False
