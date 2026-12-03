"""本撮像カメラの所有者から呼ぶ露光列。UIや機器の接続先に依存しない。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import os


def capture_series(camera, destinations, exposure_sec, stop, report):
    """Capture and publish one complete FITS per requested path, retaining completed frames."""
    paths = [Path(path) for path in destinations]
    if not math.isfinite(exposure_sec) or exposure_sec <= 0:
        raise ValueError('露光時間は正の有限値を指定してください')
    if len(set(paths)) != len(paths) or any(path.exists() for path in paths):
        raise FileExistsError('本撮像の保存先が重複しています')
    saved = []
    for index, path in enumerate(paths, 1):
        if stop.is_set():
            break
        path.parent.mkdir(parents=True, exist_ok=True)
        report(f'本撮像 {index}/{len(paths)} 露光中')
        with TemporaryDirectory(dir=path.parent) as staging:
            image = camera.capture(exposure_sec)
            frame = camera.save_fits(image, exposure_sec, output_dir=staging,
                                     filename_base='frame', overwrite=False)
            # Publish a complete file without replacing a concurrent writer.
            os.link(frame, path)
        saved.append(path)
        report(f'本撮像 {index}/{len(paths)} 保存完了 {path.name}')
    return saved
