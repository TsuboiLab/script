import time

from wfc_console.astrometry import coordinate


def check_stop(stop):
    if stop.is_set():
        raise InterruptedError('導入を中断しました')


def move_and_settle(command, sender, reader, stop):
    reader.read_position()  # Verify telemetry access before sending.
    check_stop(stop)
    sender.send_target(command.ra.hour, command.dec.deg)
    deadline = time.monotonic() + 120
    stable_since = None
    while time.monotonic() < deadline:
        check_stop(stop)
        p = reader.read_position()
        measured = coordinate((15 * p['ra_j2000_hours']) % 360, p['dec_j2000_deg'])
        if str(p['status']).lower() == 'track' and measured.separation(command).arcsec <= 60:
            if stable_since is None:
                stable_since = time.monotonic()
            if time.monotonic() - stable_since >= 3:
                return
        else:
            stable_since = None
        stop.wait(.3)
    raise TimeoutError('MoTの指令座標への到達・追尾復帰を確認できませんでした')
