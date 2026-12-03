import tomllib
from pathlib import Path

import numpy as np
from .base__client_sender import MoTSender


def load_config(path):
    path = Path(path).resolve()
    with path.open('rb') as f:
        c = tomllib.load(f)
    c['_config_path'] = str(path)
    for key in ('flat_path', 'output_path'):
        c[key] = str(path.parent / c[key])
    if c['guide_slit_mode'] not in ('science', 'reference'):
        raise ValueError('guide_slit_mode は science または reference')
    roi = c['guide_slit_roi']
    if len(roi) != 4 or any(type(v) is not int for v in roi) or not (0 <= roi[0] < roi[2] and 0 <= roi[1] < roi[3]):
        raise ValueError('guide_slit_roi は [x0,y0,x1,y1] を指定してください')
    for key in ('exposure_sec', 'exposure_timeout_sec', 'cooling_timeout_sec',
                'temperature_tolerance_c', 'threshold_sigma', 'max_target_jump_px'):
        if not np.isfinite(c[key]) or c[key] <= 0:
            raise ValueError(f'{key} は正の有限値を指定してください')
    if not np.isfinite(c['max_correction']) or c['max_correction'] < 0:
        raise ValueError('max_correction は0以上の有限値を指定してください')
    for key in ('settle_sec', 'deadband_px'):
        if not np.isfinite(c[key]) or c[key] < 0:
            raise ValueError(f'{key} は0以上を指定してください')
    if type(c.get('matrix_min_samples', 5)) is not int or not 3 <= c.get('matrix_min_samples', 5) <= 5:
        raise ValueError('matrix_min_samples は3〜5の整数を指定してください')
    if not np.isfinite(c.get('matrix_step_scale', .35)) or not 0 < c.get('matrix_step_scale', .35) <= 1:
        raise ValueError('matrix_step_scale は0より大きく1以下を指定してください')
    if not np.isfinite(c.get('pixel_scale_arcsec', 0.4)) or c['pixel_scale_arcsec'] <= 0:
        raise ValueError('pixel_scale_arcsec は正の有限値を指定してください')
    if not np.isfinite(c.get('max_gain_abs', 10.0)) or c.get('max_gain_abs', 10.0) <= 0:
        raise ValueError('max_gain_abs は正の有限値を指定してください')
    if not np.isfinite(c.get('declination_deg', 0.0)) or not -90 <= c.get('declination_deg', 0.0) <= 90:
        raise ValueError('declination_deg は-90〜90度を指定してください')
    if not np.isfinite(c.get('azimuth_deg', 0.0)) or not 0 <= c.get('azimuth_deg', 0.0) < 360:
        raise ValueError('azimuth_deg は0〜360度未満を指定してください')
    if not np.isfinite(c['temperature_c']):
        raise ValueError('temperature_c が不正です')
    c.setdefault('gain_ra', c['gain'])
    c.setdefault('gain_dec', c['gain'])
    # gain は補正量の倍率なので、正負を含む任意の有限値を受け付ける。
    # 符号反転は自動改善OFF時もユーザーが直接指定できるようにする。
    if not np.isfinite(c['gain_ra']) or not np.isfinite(c['gain_dec']) or not 0 <= c['adaptive_rate'] <= .2:
        raise ValueError('gain_ra/gain_dec は任意の有限値、adaptive_rate は [0,0.2]')
    if type(c['target_brightness_rank']) is not int or not 1 <= c['target_brightness_rank'] <= 5:
        raise ValueError('target_brightness_rank は1～5')
    m = np.asarray(c['matrix'], dtype=float)
    if m.shape != (2, 2) or not np.isfinite(m).all() or abs(np.linalg.det(m)) < 1e-9:
        raise ValueError('matrix は可逆な有限値の2×2行列を指定してください')
    MoTSender(c['mot_host'], c['mot_port'], c['mot_timeout_sec'], c['mot_expected_response'])
    c.setdefault('mot_enabled', True)  # Preserve existing configurations.
    for key in ('simulation', 'mot_enabled', 'calibration_confirmed'):
        if type(c[key]) is not bool:
            raise ValueError(f'{key} は true または false を指定してください')
    if type(c.get('auto_gain_enabled', True)) is not bool:
        raise ValueError('auto_gain_enabled は true または false を指定してください')
    if not c['simulation'] and c['mot_enabled'] and not c['calibration_confirmed']:
        raise ValueError('実機には calibration_confirmed の設定が必要です')
    return c
