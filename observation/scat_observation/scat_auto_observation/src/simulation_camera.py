import time

import numpy as np


class SimulationCamera:
    def __init__(self, config):
        self.c = config
        self.cooling = False
        self.temperature = 20.0
        self.position = np.array([142., 102.])
        self.rng = np.random.default_rng(42)

    def connect(self): pass
    def prepare(self, cancel):
        self.set_ccd_temperature(self.c['temperature_c'])

    def set_ccd_temperature(self, target):
        self.cooling = True
        self.temperature = float(target)
    def disconnect(self): pass

    def flat(self):
        image = np.full((240, 320), 1000.)
        image[30:210, 158:163] = 100
        return image

    def capture(self):
        time.sleep(self.c['exposure_sec'])
        yy, xx = np.indices((240, 320))
        image = 100 + self.rng.normal(0, 2, (240, 320)) + 3000 * np.exp(-((xx-self.position[0])**2+(yy-self.position[1])**2)/8)
        image[30:210, 158:163] -= 60
        return image

    def send(self, ra, dec):
        self.position += np.linalg.solve(np.array(self.c['matrix']), [ra, dec])
