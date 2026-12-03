import time

from wfc_console.astrometry import coordinate

# WFCの短辺はサンプルWCSと実機画素数から約1.85度。端に余裕を取る。
CAPTURE_RADIUS_ARCSEC = 0.8 * 3600
SETTLE_DRIFT_ARCSEC = 10


def check_stop(stop):
    if stop.is_set():
        raise InterruptedError('導入を中断しました')


def move_and_settle(command, sender, reader, stop, *, report=None, status_update=None):
    initial = reader.read_position()
    initial_position = coordinate((15 * initial['ra_j2000_hours']) % 360, initial['dec_j2000_deg'])
    check_stop(stop)
    sender.send_target(command.ra.hour, command.dec.deg)
    deadline = time.monotonic() + 120
    stable_since = None
    anchor = None
    # 同一座標への再指令では状態変化が起きないことがある。
    response_seen = initial.get('status') == 'track' and initial_position.separation(command).arcsec <= 60
    last_report = float('-inf')
    detail = '座標サンプルなし'
    while time.monotonic() < deadline:
        check_stop(stop)
        p = reader.read_position()
        measured = coordinate((15 * p['ra_j2000_hours']) % 360, p['dec_j2000_deg'])
        distance = measured.separation(command).arcsec
        tracking = str(p['status']).lower() == 'track'
        raw = p.get('raw', {})
        previous_raw = initial.get('raw', {})
        if p.get('status') != initial.get('status') or measured.separation(initial_position).arcsec > 1:
            response_seen = True
        # 未確認の状態コードは正常と断定しない。通信状態が変化したら整定を取り直す。
        communication = raw.get('ComStat')
        if tracking and response_seen and distance <= CAPTURE_RADIUS_ARCSEC:
            if anchor is None or anchor[1] != communication or measured.separation(anchor[0]).arcsec > SETTLE_DRIFT_ARCSEC:
                stable_since = time.monotonic()
                anchor = measured, communication
            if time.monotonic() - stable_since >= 3:
                if report is not None and distance > 60:
                    report(f'指令との差 {distance:.1f}″（目安60″超）。整定を確認したためWFCで測定します')
                return
        else:
            stable_since = None
            anchor = None
        if status_update is not None or report is not None:
            now = time.monotonic()
            elapsed = max(0., now - (deadline - 120))
            stable = now - stable_since if stable_since is not None else 0.
            dome = raw.get('DomRotDir')
            dome_text = f'{dome:.2f}°' if dome is not None else '不明'
            detail = (
                f'MoT到達待ち {elapsed:.1f}/120秒｜状態 {p["status"]} '
                f'(TelStat={p.get("tel_stat", "不明")})｜'
                f'実測 RA {measured.ra.deg:.5f}° Dec {measured.dec.deg:+.5f}°｜'
                f'指令との差 {distance:.1f}″（撮像上限 {CAPTURE_RADIUS_ARCSEC:g}″）｜整定 {stable:.1f}/3秒｜'
                f'応答変化 {"確認" if response_seen else "待ち"}・通信コード {communication}（送信前 {previous_raw.get("ComStat")}）｜'
                f'ドーム方位 {dome_text}・状態コード {raw.get("DomRtSt", "不明")}'
            )
            if status_update is not None:
                status_update(detail)
            if report is not None and now - last_report >= 5:
                report(detail)
                last_report = now
        stop.wait(.3)
    raise TimeoutError(f'MoTの指令座標への到達・追尾復帰を確認できませんでした｜{detail}')
