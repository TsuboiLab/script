import numpy as np
from .base__point_detector import pixel_offset


class Correction:
    """固定した度/pixel行列と、4連続の応答で調整するgain。"""
    def __init__(self, config):
        self.c = config
        self.previous = None
        self.gains = np.ones(2)
        self.crossings = np.zeros(2, dtype=int)
        self.retreats = np.zeros(2, dtype=int)
        self.last_needs_correction = False
        self.last_distance_px = 0.0

    def calculate(self, position, slit):
        matrix = np.asarray(self.c['tracking_matrix_deg_per_pix'], dtype=float)
        error = pixel_offset(position, slit)
        residual = matrix @ error
        if not self.c.get('auto_gain_enabled', True):
            self.gains = np.array([self.c['gain_ra'], self.c['gain_dec']], dtype=float)
            self.crossings[:] = self.retreats[:] = 0
        elif self.previous is not None:
            previous_position, sent = self.previous
            before = matrix @ pixel_offset(previous_position, slit)
            # 混合行列でRA/Dec残差へ変換してから、各軸の通過と遠ざかりを判定。
            active = np.abs(sent) > 1e-9
            crossed = active & (before * residual < 0)
            away = active & ~crossed & (np.abs(residual) > np.abs(before) + 1e-9)
            self.crossings = np.where(crossed, self.crossings + 1, 0)
            self.retreats = np.where(away, self.retreats + 1, 0)
            self.gains[self.crossings >= 4] *= 0.8
            self.gains[self.retreats >= 4] *= 1.05
            self.crossings[self.crossings >= 4] = 0
            self.retreats[self.retreats >= 4] = 0
            self.gains = np.clip(self.gains, -self.c.get('max_gain_abs', 10.), self.c.get('max_gain_abs', 10.))
        self.previous = None
        self.last_distance_px = float(np.linalg.norm(error))
        self.last_needs_correction = bool(np.any(np.abs(error) > 10.))
        if not self.last_needs_correction:
            return error, np.zeros(2)
        # 行列は度/pixel、client_senderのguideは秒角。変換はここで一度だけ。
        command = residual * 3600. * self.gains
        if self.c['max_correction'] > 0:
            command *= min(1., self.c['max_correction'] / max(np.max(np.abs(command)), 1e-12))
        return error, command
