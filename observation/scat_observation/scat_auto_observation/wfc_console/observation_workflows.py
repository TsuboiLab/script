"""Observation procedures callable without a browser or a NiceGUI session."""
from contextlib import closing
from pathlib import Path
import shutil
import tempfile
import threading

import numpy as np
from astropy.io import fits

from wfc_console.astrometry import coordinate, solve_image, solver_prefix
from wfc_console.mount import move_and_settle
from wfc_console.pointing import run_loop
from wfc_console.sample_analysis import pointing_view, solve_sample, unsolved_view
from wfc_console.wfc_stream import archive_frame
from src.base__client_sender import MoTSender
from src.base__nishimura_controler import NishimuraController


def guide_prerequisite(service):
    snap = service.snapshot() if service else {}
    if not snap.get('connected'):
        return 'カメラ電源ONでスリットカメラを接続してください。'
    if snap.get('state') == 'エラー':
        return snap.get('error') or 'カメラを切断して再接続してください。'
    if not snap.get('cooling'):
        return '冷却ONを押してください。'
    temp = snap.get('temperature')
    if temp is None or not np.isfinite(temp) or abs(temp - service.c['temperature_c']) > service.c['temperature_tolerance_c']:
        return f"設定温度 {service.c['temperature_c']} ℃ への到達を待っています。"
    if snap.get('state') != '連続撮像中':
        return '校正中です。' if snap.get('state') == '校正中' else 'ループ撮像ONを押してください。'
    image = snap.get('image')
    if image is None:
        return '最初の撮像フレームを待っています。'
    if snap.get('slit') is None or tuple(snap.get('slit_shape', ())) != image.shape:
        return 'スリット検出、または保存スリット適用を実行してください。'
    if not snap.get('calibration_ready') or 'tracking_matrix_deg_per_pix' not in service.c or tuple(service.c.get('tracking_calibration_shape', ())) != image.shape:
        return '追尾校正を実行してください。'
    return ''


def acquire_target(ra, dec, x, y, label, solver, *, wfc, folder, config, stop, record, publish, status_update=None):
    target = coordinate(ra, dec)
    size = wfc.size
    if size is None:
        raise ValueError('先にWFCカメラ接続を押してください')
    if not shutil.which(solver_prefix(solver)[0]):
        raise ValueError('選択したソルバーを起動できません')
    cfg = config
    if cfg['simulation'] or not cfg['mot_enabled']:
        raise ValueError('.config の実機モードとMoT送信設定を確認してください')
    sender = MoTSender(cfg['mot_host'], cfg['mot_port'], cfg['mot_timeout_sec'], cfg['mot_expected_response'])
    with closing(NishimuraController()) as reader, tempfile.TemporaryDirectory(dir=folder) as tmp:
        if not (0 <= x < size[0] and 0 <= y < size[1]):
            raise ValueError(f'中心画素がWFC撮像サイズ {size} の範囲外です')
        session = Path(tmp)
        measurements = []
        def solve_and_display(path, hint):
            publish(None)
            try:
                wcs = solve_image(path, hint, solver)
            except Exception as exc:
                publish(unsolved_view(path, exc))
                raise
            publish(pointing_view(path, target, (x, y), wcs))
            measurements.append(wcs.celestial.pixel_to_world(x,y).separation(target).arcsec)
            return wcs
        ok = run_loop(target, (x, y), session,
                      lambda cmd: move_and_settle(cmd, sender, reader, stop, report=record, status_update=status_update),
                      lambda path: wfc.capture_after_settle(path, stop),
                      solve_and_display, stop, record)
        if not ok:
            return None
        iteration = max(int(path.stem.split('_')[1]) for path in session.glob('frame_*.fits')
                        if path.stem.split('_')[1].isdigit())
        final = session / 'fallback_final.fits'
        saved = archive_frame(final if final.exists() else session / f'frame_{iteration}.fits', folder, label)
        record(f'完了画像保存　{saved}')
        record(f'導入完了（X/Y各±{ok:g} px以内）')
        return iteration, measurements[-1], ok


def measure_file(path, target, center, backend):
    hdr = fits.getheader(path)
    if center == (None, None):
        center = ((hdr['NAXIS1']-1)/2, (hdr['NAXIS2']-1)/2)
        origin = '画像中央を仮の鏡筒中心として使用'
    elif None in center:
        raise ValueError('中心X/Yは両方を入力するか、両方を空欄にしてください')
    else:
        origin = '入力した鏡筒中心を使用'
    if not (0 <= center[0] < hdr['NAXIS1'] and 0 <= center[1] < hdr['NAXIS2']):
        raise ValueError('鏡筒中心が画像外です')
    try:
        wcs, elapsed = solve_sample(path, target, backend)
    except Exception as exc:
        return unsolved_view(path, exc)
    frame, caption, rows = pointing_view(path, target, center, wcs)
    return frame, f'{origin}　{caption}　実機方式 solve-field {elapsed:.3f}秒', rows

class ObservationSession:
    """One shared observation per console process. Transitions run on the event loop."""

    def __init__(self):
        self.busy = threading.Lock()
        self.stop = threading.Event()
        self.completed = ''
        self.awaiting_guide = False
        self.latest_pointing = None
        self.pointing_status = ''

    def begin_pointing(self, guide):
        if guide and guide.snapshot()['state'] not in (
            '未接続', '準備完了', '追尾終了', '連続撮像中', '追尾中', '追尾開始中'
        ):
            return False
        if not self.busy.acquire(False):
            return False
        self.stop.clear()
        self.latest_pointing = None
        self.awaiting_guide = False
        self.completed = ''
        return True

    def publish_pointing(self, result):
        self.latest_pointing = result

    def finish_pointing(self, result):
        if not result or self.stop.is_set():
            return False
        iteration, residual, *criteria = result
        tolerance = criteria[0] if criteria else 30
        self.completed = f'✓ 導入完了　WFC実測残差 {residual:.1f}″（X/Y各±{tolerance:g} px以内、導入{iteration}回）'
        self.awaiting_guide = True
        return True

    def advance_handoff(self, guide, report):
        if not self.awaiting_guide or self.busy.locked() or guide_prerequisite(guide):
            return
        self.awaiting_guide = False
        guide.start()
        report('自動追尾開始' if guide.tracking_event.is_set() else '追尾開始保留：カメラ状態を確認してください')
