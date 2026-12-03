"""Photometry of WFC samples. Array origin is the top left in the preview."""
from time import perf_counter
from astropy.wcs.utils import fit_wcs_from_points
from subprocess import TimeoutExpired
import tempfile
import shutil
from wfc_console.pointing import correction_offsets, solve_image
import hashlib
import json
from pathlib import Path

import numpy as np
import sep
from astropy import units as u
from astropy.coordinates import SkyCoord, search_around_sky
from astropy.io import fits
from astropy.stats import sigma_clipped_stats
from astropy.wcs import WCS
from PIL import ImageDraw

from src.guide_photometry import annular_flux
from wfc_console.frames import preview

CALIBRATIONS = Path(__file__).with_name('sample_calibrations')
MATCH_RADIUS = 15 * u.arcsec


def measure(image, obj, saturation):
    x, y = 4 * obj['x'] + 1.5, 4 * obj['y'] + 1.5
    radius = max(12, 16 * obj['a'])
    extent = int(np.ceil(radius + 18))
    h, w = image.shape
    x0, y0 = max(0, int(x) - extent), max(0, int(y) - extent)
    stamp = image[y0:int(y)+extent+1, x0:int(x)+extent+1].astype(float)
    yy, xx = np.ogrid[:stamp.shape[0], :stamp.shape[1]]
    r = np.hypot(xx+x0-x, yy+y0-y)
    aperture = r <= radius
    ring = stamp[(r >= radius+5) & (r < radius+17)]
    sky = sigma_clipped_stats(ring)[0]
    flags = []
    if min(x, y, w-1-x, h-1-y) < radius:
        flags.append('画像端')
    if obj['flag'] & sep.OBJ_MERGED:
        flags.append('分離像')
    if saturation is not None and np.any(stamp[aperture] >= saturation):
        flags.append('サチュレーション・見かけ幅')
    # Measure the outer half-maximum crossing of the azimuthal mean profile.
    bins = (r[aperture] / 2).astype(int)
    counts = np.bincount(bins)
    profile = np.bincount(bins, stamp[aperture]-sky) / np.maximum(counts, 1)
    peak = np.argmax(profile)
    half = profile[peak] / 2
    crossings = np.flatnonzero(profile[peak+1:] <= half)
    width = None
    if crossings.size and half > 0 and '画像端' not in flags:
        right = peak + 1 + crossings[0]
        left = right - 1
        frac = (profile[left] - half) / (profile[left] - profile[right])
        width = round(float(2 * (2*left + 1 + 2*frac)), 2)
    if width is None and not flags:
        flags.append('幅未測定')
    gross = bg = noise = flux = None
    if width is not None:
        counts = annular_flux(image, x, y, width, 2., 2., 3.)
        if counts:
            flux, gross, bg = (round(counts[key], 2) for key in ('flux', 'gross', 'bg'))
            noise = round(counts['noise'], 3)
        elif '画像端' not in flags:
            flags.append('背景環が画像端')
    return dict(x=round(float(x), 2), y=round(float(y), 2), flux=flux, gross=gross, bg=bg, noise=noise,
                fwhm=width, quality='・'.join(flags) or '—', ra=None, dec=None,
                name='未照合', separation=None)


def assign_coordinates(rows, wcs, catalog):
    if not rows:
        return
    sky = wcs.celestial.pixel_to_world([r['x'] for r in rows], [r['y'] for r in rows]).icrs
    for row, pos in zip(rows, sky):
        row.update(ra=round(float(pos.ra.deg), 6), dec=round(float(pos.dec.deg), 6))
    if not catalog:
        return
    stars = SkyCoord([s[0] for s in catalog], [s[1] for s in catalog], unit='deg')
    catalog_x, catalog_y = wcs.celestial.world_to_pixel(stars)
    pairs = [(i, int(j)) for i, row in enumerate(rows) if row['fwhm']
             for j in np.flatnonzero(np.hypot(catalog_x - row['x'], catalog_y - row['y']) <= row['fwhm'])]
    if not pairs:
        return
    src, ref = np.asarray(pairs).T
    n_src = np.bincount(src, minlength=len(rows))
    n_ref = np.bincount(ref, minlength=len(stars))
    candidates = [[] for _ in rows]
    for i, j in pairs:
        if n_src[i] == n_ref[j] == 1:
            rows[i].update(name=catalog[j][2], separation=round(float(sky[i].separation(stars[j]).arcsec), 2))
        else:
            candidates[i].append(catalog[j][2])
    for row, names in zip(rows, candidates):
        if names:
            row['name'] = '候補重複：' + ' / '.join(dict.fromkeys(names))


def sample_wcs(path, header):
    wcs = WCS(header)
    catalog = []
    description = '天球WCSなし'
    sidecar = CALIBRATIONS / (path.stem + '.json')
    if sidecar.is_file():
        data = json.loads(sidecar.read_text(encoding='utf-8'))
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if data['sha256'] == digest:
            wcs = WCS(fits.Header(data['header']))
            catalog = data['catalog']
            description = f"サンプル校正WCS・検証残差 RMS {data['check_rms']:.1f}″"
    if not catalog and wcs.has_celestial:
        description = 'FITSヘッダーのWCS・対応星表なし'
    return wcs, catalog, description


def detect_sources(image, sigma):
    h, w = image.shape
    binned = image[:h//4*4, :w//4*4].reshape(h//4, 4, w//4, 4).mean(axis=(1, 3), dtype=np.float32)
    background = sep.Background(binned)
    objects = sep.extract(binned-background.back(), sigma, err=background.rms(), minarea=7)
    objects = objects[(objects['b'] > .85) & (objects['a'] < 3.5*objects['b'])]
    return objects


def position_summary(target, actual=None, origin='鏡筒中心'):
    target_text = '未指定' if target is None else f'RA {target.ra.deg:.6f}°　Dec {target.dec.deg:+.6f}°'
    lines = [f'導入座標　{target_text}']
    if actual is None or target is None:
        return '\n'.join(lines + [f'実座標（{origin}）　未測定', '必要なズレ補正量　未測定'])
    east, north = correction_offsets(actual, target)
    return '\n'.join(lines + [f'実座標（{origin}）　RA {actual.ra.deg:.6f}°　Dec {actual.dec.deg:+.6f}°',
        f'必要なズレ補正量　東 {east.arcsec:+.1f}″　北 {north.arcsec:+.1f}″　離角 {actual.separation(target).arcsec:.1f}″'])


def source_rows(image, header, objects):
    saturation = header.get('SATURATE')
    if saturation is None and np.issubdtype(image.dtype, np.integer):
        saturation = np.iinfo(image.dtype).max
    rows = sorted((measure(image, obj, saturation) for obj in objects), key=lambda r: -r['flux'] if r['flux'] is not None else np.inf)
    # 明るい検出から順に、その中心の3 FWHM以内にある暗い重複を除く。
    if rows:
        xy = np.array([(row['x'], row['y']) for row in rows])
        excluded = np.zeros(len(rows), dtype=bool)
        for i, row in enumerate(rows):
            if not excluded[i] and row['fwhm']:
                dx, dy = (xy[i+1:] - xy[i]).T
                excluded[i+1:] |= np.hypot(dx, dy) <= 3 * row['fwhm']
        rows = [row for row, skip in zip(rows, excluded) if not skip]
    for i, row in enumerate(rows, 1):
        row['id'] = i
    return rows


def label_rows(frame, rows, width):
    pen = ImageDraw.Draw(frame)
    stride = max(1, (width+999)//1000)
    for r in rows:
        pen.text((r['x']/stride+5, r['y']/stride-8), str(r['id']), fill='white', stroke_width=1, stroke_fill='black')
    return frame


def pointing_view(path, target, center, wcs):
    image, header = fits.getdata(path, header=True)
    height, width = image.shape
    objects = detect_sources(image, 10)
    rows = source_rows(image, header, objects)
    _, catalog, _ = sample_wcs(path, header)
    assign_coordinates(rows, wcs, catalog)
    xs = np.array([row['x'] for row in rows])
    ys = np.array([row['y'] for row in rows])
    marks = [(x, y, 'cyan') for x, y in zip(xs, ys)]
    tx, ty = wcs.celestial.world_to_pixel(target)
    status = '目標は視野外'
    if 0 <= tx < width and 0 <= ty < height:
        sky = wcs.celestial.pixel_to_world(xs, ys)
        distances = sky.separation(target).arcsec
        radii = np.array([row['fwhm'] or 0 for row in rows])
        hits = np.flatnonzero((radii > 0) & (np.hypot(xs-tx, ys-ty) <= radii))
        status = '目標付近に点源なし'
        if len(hits) == 1:
            k = hits[0]
            marks.append((xs[k], ys[k], 'lime'))
            status = f'目標付近に点源1個（目標との差 {distances[k]:.1f}″）'
        elif len(hits) > 1:
            status = f'目標付近に点源{len(hits)}個・識別保留'
    frame = preview(image, marks)
    pen = ImageDraw.Draw(frame)
    stride = max(1, (width+999)//1000)
    cx, cy = (v/stride for v in center)
    pen.rectangle((cx-8, cy-8, cx+8, cy+8), outline='yellow', width=2)
    if 0 <= tx < width and 0 <= ty < height:
        x, y = tx/stride, ty/stride
        pen.line((x-10,y,x+10,y), fill='magenta', width=2)
        pen.line((x,y-10,x,y+10), fill='magenta', width=2)
    residual = wcs.celestial.pixel_to_world(*center).separation(target).arcsec
    result = '許容内' if residual <= 30 else '許容外'
    return label_rows(frame, rows, width), position_summary(target, wcs.celestial.pixel_to_world(*center).icrs) + f'\n{path.name}　鏡筒中心の残差 {residual:.1f}″（{result}）　{status}', rows


def solve_sample(path, hint, backend):
    with tempfile.TemporaryDirectory() as folder:
        local = Path(folder) / path.name
        shutil.copyfile(path, local)
        started = perf_counter()
        wcs = solve_image(local, hint, backend)
        elapsed = perf_counter() - started
        if not wcs.has_celestial:
            raise ValueError('天球WCSを取得できませんでした')
        return wcs, elapsed


def failure_reason(exc):
    if isinstance(exc, TimeoutExpired):
        return f'ソルバーが制限時間 {exc.timeout} 秒以内に終了しませんでした'
    return str(exc).strip() or type(exc).__name__


def unsolved_view(path, exc):
    image, header = fits.getdata(path, header=True)
    objects = detect_sources(image, 10)
    marks = [(4*o['x']+1.5, 4*o['y']+1.5, 'orange') for o in objects]
    rows = source_rows(image, header, objects)
    return label_rows(preview(image, marks), rows, image.shape[1]), f'{path.name}　点源候補 {len(marks)} 個　導入補正失敗（WCS解析）：{failure_reason(exc)}', rows


def analyze_sample(path, sigma=10, hint=None, backend=None, on_position=None, loaded_fits=None):
    started = perf_counter()
    if not np.isfinite(sigma) or sigma < 2 or not float(sigma).is_integer():
        raise ValueError('検出しきい値は2σ以上の整数を指定してください')
    image, header = loaded_fits if loaded_fits is not None else fits.getdata(path, header=True)
    h, w = image.shape
    objects = detect_sources(image, sigma)
    rows = source_rows(image, header, objects)
    stage = 'WCS解析'
    try:
        wcs, catalog, description = sample_wcs(path, header)
        if backend is not None:
            if hint is None:
                raise ValueError('導入RA/Decが未入力です')
            wcs, elapsed = solve_sample(path, hint, backend)
            description = f'実機方式 solve-field {elapsed:.3f}秒（探索半径5°）'
        elif catalog:
            fit_start = perf_counter()
            # Use the archived solution only to find tentative star correspondences.
            refs = SkyCoord([v[0] for v in catalog], [v[1] for v in catalog], unit='deg')
            xy = np.array([(r['x'], r['y']) for r in rows]).reshape(-1, 2)
            anchors = []
            if len(xy):
                seed = wcs.pixel_to_world(*xy.T)
                a, b, _, _ = search_around_sky(seed, refs, MATCH_RADIUS)
                unique = (np.bincount(a)[a] == 1) & (np.bincount(b)[b] == 1)
                anchors = a[unique]
            if len(anchors) >= 6 and np.linalg.matrix_rank(xy[anchors]-xy[anchors].mean(axis=0)) == 2:
                wcs = fit_wcs_from_points(xy[anchors].T, refs[b[unique]], sip_degree=3 if len(anchors)>=24 else None)
                description = f'WCS再推定 {perf_counter()-fit_start:.3f}秒（基準星 {len(anchors)} 個）'
            else:
                wcs = WCS(naxis=2)
                description = (f'基準星不足：一意に照合できた星は {len(anchors)} 個（6個以上必要）' if len(anchors) < 6 else '基準星の配置が一直線でWCSを求められません')
        if wcs.has_celestial:
            stage = '天球座標への変換・星表照合'
            convert_start = perf_counter()
            assign_coordinates(rows, wcs, catalog)
            description += f'　座標変換＋照合 {perf_counter()-convert_start:.3f}秒'
        if on_position is not None and wcs.has_celestial:
            stage = '中心座標・補正量の計算'
            if hint is None:
                raise ValueError('導入RA/Decが未入力です')
            actual = wcs.celestial.pixel_to_world((w-1)/2, (h-1)/2).icrs
            on_position(position_summary(hint, actual, 'サンプル画像中央'))
    except Exception as exc:
        description = f'{stage}失敗：{failure_reason(exc)}'
        if stage != '中心座標・補正量の計算':
            for row in rows:
                row.update(ra=None, dec=None, name='未照合', separation=None)
    frame = preview(image)
    draw = ImageDraw.Draw(frame)
    stride = max(1, (w+999)//1000)
    for i, row in enumerate(rows, 1):
        row['id'] = i
        x, y = row['x']/stride, row['y']/stride
        color = '#4deadc' if row['separation'] is not None else '#ffbc66'
        draw.ellipse((x-4, y-4, x+4, y+4), outline=color)
        draw.text((x+5, y-8), str(i), fill=color, stroke_width=1, stroke_fill='black')
    return frame, rows, description + f'　解析全体 {perf_counter()-started:.3f}秒'

