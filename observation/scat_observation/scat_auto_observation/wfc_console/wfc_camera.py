from contextlib import contextmanager
import time
import os
from pathlib import Path
from datetime import datetime, timezone

import numpy as np
from astropy.io import fits


@contextmanager
def open_camera(sdk, index, exposure, gain, stop):
    import zwoasi as asi
    try:
        installed = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'ASIStudio' / 'ASICamera2.dll'
        asi.init(sdk or os.environ.get('ZWO_ASI_LIB') or (str(installed) if installed.is_file() else None))
    except (OSError, asi.ZWO_Error) as exc:
        raise RuntimeError(f"ZWO SDKを読み込めません。実機PCで64ビット版ASICamera2.dllをSDKの検索パスに配置してください（{exc}）") from exc
    camera = asi.Camera(index)
    try:
        # The center calibration must use this same full-frame, unflipped ROI.
        camera.set_roi(start_x=0, start_y=0, bins=1, image_type=asi.ASI_IMG_RAW16)
        camera.set_control_value(asi.ASI_FLIP, 0)
        camera.set_control_value(asi.ASI_GAIN, gain)
        camera.set_control_value(asi.ASI_EXPOSURE, round(exposure * 1_000_000))
        width, height, _, _ = camera.get_roi_format()

        def capture(path):
            utc = datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','')
            camera.start_exposure()
            deadline = time.monotonic() + exposure + 30
            while camera.get_exposure_status() == asi.ASI_EXP_WORKING:
                if stop.wait(.05) or time.monotonic() > deadline:
                    camera.stop_exposure()
                    raise RuntimeError('WFC露出を中断しました')
            if camera.get_exposure_status() != asi.ASI_EXP_SUCCESS:
                raise RuntimeError('WFC露出に失敗しました')
            data = np.frombuffer(camera.get_data_after_exposure(), np.uint16)
            header = fits.Header({'DATE-OBS': utc, 'TIMESYS': 'UTC', 'EXPTIME': exposure, 'GAIN': gain, 'XBINNING': 1, 'YBINNING': 1})
            fits.writeto(path, data.reshape(height, width), header)
        yield (width, height), capture
    finally:
        camera.close()
