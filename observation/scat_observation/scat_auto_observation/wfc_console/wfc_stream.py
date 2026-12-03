from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import re
import shutil
import tempfile
import threading
import time

from astropy.io import fits
from wfc_console.wfc_camera import open_camera

JST = timezone(timedelta(hours=9))


def archive_frame(source, folder, label):
    utc = datetime.fromisoformat(fits.getval(source, 'DATE-OBS')).replace(tzinfo=timezone.utc)
    stamp = utc.astimezone(JST)
    night = folder / (stamp-timedelta(hours=15)).strftime('%Y-%m-%d')
    night.mkdir(exist_ok=True)
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', label).strip(' .') or 'target'
    dest = night / f'{stamp:%Y%m%d_%H%M%S_%f}_{safe}.fits'
    with tempfile.NamedTemporaryFile(dir=night, suffix='.part', delete=False) as stream:
        partial = Path(stream.name)
    try:
        shutil.copyfile(source, partial)
        os.rename(partial, dest)
    finally:
        partial.unlink(missing_ok=True)
    return dest


class WfcStream:
    def __init__(self, folder, camera=open_camera):
        self.folder = folder
        self.camera = camera
        self.latest = folder / 'wfc_latest.fits'
        self.lock = threading.Condition()
        self.stop = threading.Event()
        self.thread = None
        self.size = None
        self.status = '未接続'
        self.started = 0.
        self.frames = 0
        self.exposure = 0.

    def connect(self, sdk, index, exposure, gain):
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise RuntimeError('WFCは使用中です')
            self.exposure = exposure
            self.stop.clear()
            self.started, self.frames = 0., 0
            self.status = '接続中'
            self.thread = threading.Thread(target=self._worker, args=(sdk,index,exposure,gain), daemon=True)
            self.thread.start()

    def _worker(self, sdk, index, exposure, gain):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.folder) as tmp, self.camera(sdk,index,exposure,gain,self.stop) as (size,capture):
                path = Path(tmp) / 'frame.fits'
                with self.lock:
                    self.size = size
                    self.status = '連続撮像中'
                while not self.stop.is_set():
                    started = time.monotonic()
                    capture(path)
                    # On Windows an external FITS viewer may briefly hold the file open.
                    with self.lock:
                        try:
                            os.replace(path, self.latest)
                        except PermissionError:
                            path.unlink()
                            self.status = '最新画像の更新待ち（ファイル使用中）'
                            self.lock.notify_all()
                            continue
                        self.status = '連続撮像中' 
                        self.started = started
                        self.frames += 1
                        self.lock.notify_all()
        except Exception as exc:
            self.status = f'WFCエラー　{exc}'
        finally:
            with self.lock:
                self.size = None
                if self.stop.is_set():
                    self.status = '未接続'
                self.lock.notify_all()

    def capture_after_settle(self, path, cancelled):
        after = time.monotonic()
        deadline = after + 2 * self.exposure + 65
        with self.lock:
            while self.started < after:
                if time.monotonic() > deadline:
                    raise TimeoutError('整定後のWFC画像更新がタイムアウトしました　' + self.status)
                if self.size is None or self.stop.is_set() or cancelled.is_set():
                    raise RuntimeError('WFC撮像を継続できません　' + self.status)
                self.lock.wait(.2)
            shutil.copyfile(self.latest, path)

    def disconnect(self):
        self.stop.set()
        if self.thread:
            self.thread.join(5)
