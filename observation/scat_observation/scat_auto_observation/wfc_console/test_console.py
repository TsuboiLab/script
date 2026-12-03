import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from frames import inspect_sample
from pointing import coordinate, move_and_settle, run_loop
from src.auto_guide import GuideService, load_config


class ConsoleTests(unittest.TestCase):
    def test_guide_aperture_and_rank(self):
        from src.base__point_detector import point_sources
        yy, xx = np.indices((150, 200))
        image = np.full(xx.shape, 400., dtype=float)
        for x, y, sigma, peak in [(45,65,2,1100), (125,70,3,800)]:
            image += peak*np.exp(-((xx-x)**2+(yy-y)**2)/(2*sigma**2))
        sources = point_sources(image)
        self.assertEqual(len(sources), 2)
        for source, sigma, peak in zip(sources, (3,2), (800,1100)):
            width = source['fwhm']
            self.assertAlmostEqual(width, 2.355*sigma, delta=.35)
            r = np.hypot(xx-source['x'], yy-source['y'])
            aperture = r <= 2.5*width
            bg = image[(r>3*width) & (r<=4*width)].mean()*aperture.sum()
            self.assertAlmostEqual(source['bg'], bg)
            self.assertAlmostEqual(source['flux'], image[aperture].sum()-bg)
        self.assertAlmostEqual(sources[0]['x'], 125, places=1)
        service = GuideService.__new__(GuideService)
        service.lock = threading.Lock()
        service.c = dict(threshold_sigma=5, target_brightness_rank=1)
        service.data = dict(state='連続撮像中')
        service.set_target_rank(2)
        pos, _ = service._detect_target(image)
        np.testing.assert_allclose(pos, [45,65], atol=.1)

    def test_guide_neighbor_exclusion(self):
        from src.base__point_detector import point_sources
        yy, xx = np.indices((100, 120))
        image = sum(900*np.exp(-((xx-x)**2+(yy-50)**2)/8) for x in [36,44,90])
        stars = point_sources(image+150.)
        self.assertEqual(len(stars), 1)
        self.assertAlmostEqual(stars[0]['x'], 90, places=1)

    def test_sample_photometry_and_sky(self):
        from sample_analysis import analyze_sample
        for name in ('Capella_00077', 'Pollux_00001'):
            path = ROOT / 'pictures' / '03_wide_field_images' / (name + '.fits')
            _, rows, _ = analyze_sample(path, 3)
            _, weak, _ = analyze_sample(path, 2)
            identified = [r for r in rows if r['separation'] is not None]
            self.assertGreater(len(weak), len(rows))
            self.assertGreater(len(identified), 10)
            self.assertIn(name.split('_')[0], rows[0]['name'])
            self.assertTrue(all(np.isfinite([r['ra'], r['dec']]).all() for r in rows))
            self.assertTrue(all(np.isfinite(r['separation']) and r['separation'] >= 0 for r in identified))
            print(name, 'sources', len(rows), 'matched', len(identified), 'at 2 sigma', len(weak))

    def test_solver_failure_keeps_detections(self):
        from sample_analysis import analyze_sample
        path = ROOT / 'pictures' / '03_wide_field_images' / 'Capella_00077.fits'
        positions = []
        with patch('sample_analysis.solve_image', side_effect=ValueError('星表に一致する解なし')):
            frame, rows, summary = analyze_sample(path, 10, coordinate(79,46), 'PATH', positions.append)
        self.assertIn('WCS解析失敗：星表に一致する解なし', summary)
        self.assertGreater(len(rows), 0)
        self.assertGreater(frame.width, 0)
        self.assertTrue(all(r['ra'] is None and r['separation'] is None for r in rows))
        self.assertFalse(positions)

    def test_fk5_wcs_correction(self):
        from pointing import correction_offsets
        from sample_analysis import position_summary
        w = WCS(naxis=2)
        w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
        w.wcs.radesys, w.wcs.equinox = 'FK5', 2000
        w.wcs.crval, w.wcs.crpix, w.wcs.cdelt = [79,46], [1,1], [.001,.001]
        actual = w.pixel_to_world(0,0).icrs
        target = coordinate(79.01,45.99)
        east, north = correction_offsets(actual, target)
        self.assertGreater(east.arcsec, 0)
        self.assertLess(north.arcsec, 0)
        self.assertLess(actual.spherical_offsets_by(east, north).separation(target).arcsec, 1e-6)
        self.assertIn('必要なズレ補正量', position_summary(target, actual))

    def test_real_solver_sample(self):
        from sample_analysis import analyze_sample
        path = ROOT / 'pictures' / '03_wide_field_images' / 'Capella_00077.fits'
        hint = coordinate(79.172, 45.998)
        w = WCS(naxis=2)
        w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
        w.wcs.crval, w.wcs.crpix, w.wcs.cdelt = [10, 5], [1, 1], [.001, .001]
        with patch('sample_analysis.solve_image', return_value=w) as solve:
            _, rows, text = analyze_sample(path, 10, hint, 'PATH')
        copied, received, backend = solve.call_args.args
        self.assertNotEqual(copied, path)
        self.assertFalse(copied.exists())
        self.assertIs(received, hint)
        self.assertEqual(backend, 'PATH')
        self.assertAlmostEqual(rows[0]['ra'], w.pixel_to_world(rows[0]['x'],rows[0]['y']).ra.deg, places=5)
        self.assertIn('solve-field', text)

    def test_wfc_storage(self):
        from contextlib import contextmanager
        from wfc_stream import WfcStream, archive_frame
        @contextmanager
        def camera(*args):
            def capture(path):
                time.sleep(.015)
                fits.writeto(path, np.ones((6,8),np.uint16), fits.Header({'DATE-OBS':'2026-11-26T00:00:00.000000'}))
            yield (8,6), capture
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stream = WfcStream(folder, camera)
            stream.connect('test',0,.015,1)
            try:
                with stream.lock:
                    self.assertTrue(stream.lock.wait_for(lambda: stream.frames >= 1, 4))
                final = folder/'confirmed.fits'
                stream.capture_after_settle(final, threading.Event())
                saved = archive_frame(final,folder,'UX Ari')
                self.assertEqual(saved.relative_to(folder).as_posix(), '2026-11-25/20261126_090000_000000_UX Ari.fits')
                self.assertEqual(saved.read_bytes(),final.read_bytes())
                fits.setval(final,'DATE-OBS',value='2026-11-26T06:00:00.000000')
                self.assertEqual(archive_frame(final,folder,'RA10_Dec+5').parent.name,'2026-11-26')
                self.assertTrue(stream.latest.is_file())
            finally:
                stream.disconnect()
            self.assertIsNone(stream.size)

    def test_high_threshold(self):
        from sample_analysis import analyze_sample
        path = ROOT / 'pictures' / '03_wide_field_images' / 'Capella_00077.fits'
        _, bright, _ = analyze_sample(path, 12)
        self.assertGreater(len(bright), 0)
        _, empty, _ = analyze_sample(path, 10000)
        self.assertEqual(empty, [])
        for invalid in (1, np.nan, np.inf):
            with self.assertRaises(ValueError):
                analyze_sample(path, invalid)

    def test_gaussian_width_and_flux(self):
        from sample_analysis import measure
        yy, xx = np.mgrid[:151, :151]
        star = 100 + 50*np.exp(-((xx-75)**2+(yy-75)**2)/(2*5**2))
        obj = dict(x=(75-1.5)/4, y=(75-1.5)/4, a=1.5, flag=0)
        row = measure(star, obj, None)
        self.assertAlmostEqual(row['fwhm'], 2.355*5, delta=.8)
        r = np.hypot(xx-75, yy-75)
        inside = r <= 2*row['fwhm']
        ring = star[(r > 2*row['fwhm']) & (r <= 3*row['fwhm'])]
        self.assertAlmostEqual(row['gross'], star[inside].sum(), delta=.01)
        self.assertAlmostEqual(row['bg'], ring.mean()*inside.sum(), delta=.01)
        self.assertAlmostEqual(row['noise'], ring.std(), delta=.001)
        self.assertAlmostEqual(row['flux'], row['gross'] - row['bg'], delta=.02)

    def test_conflicting_matches(self):
        from sample_analysis import assign_coordinates
        w = WCS(naxis=2)
        w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
        w.wcs.crval, w.wcs.crpix, w.wcs.cdelt = [10, 5], [1, 1], [.001, .001]
        rows = [dict(x=0, y=0)]
        assign_coordinates(rows, w, [(10, 5, 'A'), (10.001, 5, 'B')])
        self.assertEqual(rows[0]['name'], '候補重複')

    def test_actual_guide_frames(self):
        for name in ('Capella_00077.fits', 'Pollux_00001.fits'):
            with self.subTest(name=name):
                path = ROOT / 'pictures' / '03_wide_field_images' / name
                image, sources = inspect_sample(path)
                self.assertGreater(len(sources), 0)
                print(name, 'candidates', len(sources), 'brightest', sources[0])
                self.assertLessEqual(image.width, 1000)
                x, y = map(round, sources[0])
                data = fits.getdata(path)
                self.assertTrue(64 <= x < data.shape[1]-64 and 64 <= y < data.shape[0]-64)
                # inspect_sample identifies stars on a 4x4 averaged frame.
                # Apply its isolation criterion at the same sampling and threshold.
                xb, yb = int(x/4), int(y/4)
                cut = data[4*(yb-48):4*(yb+48), 4*(xb-48):4*(xb+48)]
                patch_image = cut.reshape(96,4,96,4).mean(axis=(1,3))
                config = load_config(ROOT / '.config_example')
                config.update(simulation=True, threshold_sigma=5, target_brightness_rank=1)
                guide = GuideService(config)
                try:
                    pos, _ = guide._detect_target(patch_image)
                    moved, _ = guide._detect_target(np.roll(patch_image, (2, 3), axis=(0, 1)))
                    np.testing.assert_allclose(moved - pos, [3, 2], atol=.3)
                finally:
                    guide.close()
                    guide.thread.join(3)

    def loop(self, behavior, attempts=3):
        target = coordinate(359.99, 45)
        center = (15, 12)
        self.moves = []
        self.stop = threading.Event()

        def capture(path):
            fits.writeto(path, np.zeros((32, 32), np.uint8))

        def solve(path, command):
            wcs = WCS(naxis=2)
            wcs.wcs.crpix = [16, 13]
            wcs.wcs.cdelt = [-.001, .001]
            wcs.wcs.ctype = ['RA---TAN', 'DEC--TAN']
            if behavior == 'unsolved':
                raise ValueError('unsolved')
            if behavior == 'cancel':
                self.stop.set()
            actual = target if behavior in ('fixed', 'waypoint_recovers') else command
            wcs.wcs.crval = [(actual.ra.deg + .06) % 360, actual.dec.deg - .02]
            if behavior == 'fallback':
                wcs.wcs.crval = [target.ra.deg, target.dec.deg - .035]
            if behavior == 'already_centered' or (behavior == 'waypoint_recovers' and len(self.moves) == 4):
                wcs.wcs.crval = [target.ra.deg, target.dec.deg]
            return wcs

        with tempfile.TemporaryDirectory() as folder:
            return run_loop(target, center, Path(folder), self.moves.append, capture, solve,
                            self.stop, lambda line: None, attempts=attempts)

    def test_second_confirmation(self):
        self.assertTrue(self.loop('already_centered'))
        self.assertEqual(len(self.moves), 1)

    def test_guide_handoff(self):
        import app as console
        service = Mock()
        service.c = dict(temperature_c=0, temperature_tolerance_c=1, tracking_matrix_deg_per_pix=[[1,0],[0,1]], tracking_calibration_shape=(12,12))
        snapshot = dict(connected=True, state='連続撮像中', cooling=True, temperature=0, slit=[6,6], slit_shape=(12,12), calibration_ready=True, image=np.zeros((12,12)))
        service.snapshot.return_value = snapshot
        with patch.multiple(console, live=True, guide=service), patch.object(console.session, 'awaiting_guide', True):
            for key, value in [('connected',False),('cooling',False),('temperature',8),('slit',None),('calibration_ready',False)]:
                with patch.dict(snapshot,{key:value}):
                    console.advance_handoff()
                    service.start.assert_not_called()
            console.advance_handoff()
            console.advance_handoff()
            service.start.assert_called_once()

    def test_convergence_across_ra_zero(self):
        self.assertTrue(self.loop('offset'))
        self.assertEqual(len(self.moves), 2)

    def test_no_convergence(self):
        self.assertFalse(self.loop('fixed'))
        self.assertEqual(len(self.moves), 4)
        self.assertAlmostEqual(self.moves[1].separation(self.moves[2]).arcsec, 180., places=3)
        self.assertLess(self.moves[1].separation(self.moves[3]).arcsec, 1e-7)

    def test_waypoint_can_recover_a_stalled_correction(self):
        self.assertTrue(self.loop('waypoint_recovers'))
        self.assertEqual(len(self.moves), 4)

    def test_fallback_confirms_without_an_extra_move(self):
        self.assertEqual(self.loop('fallback', attempts=1), 40)
        self.assertEqual(len(self.moves), 1)

    def test_failed_solution_and_cancellation(self):
        for behavior, error in [('unsolved', ValueError), ('cancel', InterruptedError)]:
            with self.assertRaises(error):
                self.loop(behavior)
            self.assertEqual(len(self.moves), 1)

    def test_mount_units(self):
        sender, reader = Mock(), Mock()
        reader.read_position.return_value = dict(status='track', ra_j2000_hours=6, dec_j2000_deg=-4)
        with patch('mount.time.monotonic', side_effect=[0, 1, 1, 2, 3, 6]):
            move_and_settle(coordinate(90, -4), sender, reader, Mock(is_set=lambda: False))
        ra, dec = sender.send_target.call_args.args
        self.assertAlmostEqual(ra, 6)
        self.assertAlmostEqual(dec, -4)

    def test_science_sequence_cancellation_preserves_frames(self):
        from src.science_imaging import capture_series
        stop = threading.Event()
        camera = Mock()
        camera.capture.return_value = np.ones((3, 4), np.uint16)
        def save(image, exposure, output_dir, filename_base, overwrite):
            frame = Path(output_dir) / (filename_base + '.fits')
            fits.writeto(frame, image, overwrite=overwrite)
            stop.set()
            return frame
        camera.save_fits.side_effect = save
        with tempfile.TemporaryDirectory() as folder:
            files = [Path(folder)/name for name in ('first.fits','second.fits')]
            saved = capture_series(camera, files, .5, stop, lambda _: None)
            self.assertEqual(saved, files[:1])
            np.testing.assert_array_equal(fits.getdata(files[0]), camera.capture.return_value)
            self.assertFalse(files[1].exists())
            with self.assertRaises(FileExistsError):
                capture_series(camera, files, .5, stop, lambda _: None)
            camera.capture.assert_called_once_with(.5)

    def test_session_rejects_overlapping_pointing(self):
        from wfc_console.observation_workflows import ObservationSession
        session = ObservationSession()
        self.assertTrue(session.begin_pointing(None))
        self.assertFalse(session.begin_pointing(None))
        session.stop.set()
        self.assertFalse(session.finish_pointing((2, 1.0)))
        self.assertFalse(session.awaiting_guide)
        session.busy.release()
        self.assertTrue(session.begin_pointing(None))
        self.assertTrue(session.finish_pointing((2, 1.0)))
        self.assertTrue(session.awaiting_guide)
        session.busy.release()

    def test_ui_sample_button(self):
        from playwright.sync_api import expect, sync_playwright
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        app = Path(__file__).with_name('app.py')
        server = subprocess.Popen([sys.executable, '-B', str(app), '--no-browser', '--port', str(port)])
        try:
            for _ in range(100):
                self.assertIsNone(server.poll())
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=.2):
                        break
                except OSError:
                    time.sleep(.15)
            with sync_playwright() as engine:
                browser = engine.chromium.launch()
                page = browser.new_page()
                page.goto(f'http://127.0.0.1:{port}/')
                page.get_by_text('オフライン', exact=True).wait_for()
                page.get_by_label('座標解析方式').click()
                page.get_by_role('option', name='保存校正で再推定').click()
                correct = page.get_by_role('button', name='導入補正を実施')
                self.assertTrue(correct.is_disabled())
                page.get_by_role('button', name='画像読み込み').click()
                page.get_by_text('導入補正待ち', exact=True).wait_for()
                correct.click()
                page.get_by_text('導入補正の計算完了', exact=True).wait_for()
                page.get_by_role('columnheader', name='光量＋BG [ADU]', exact=True).wait_for()
                self.assertEqual(page.get_by_label('検出閾値t（光量>BGのt倍）').input_value(), '10')
                page.get_by_role('columnheader', name='FWHM [px]').wait_for()
                page.locator('img[src*="_nicegui"]').last.wait_for()
                page.get_by_role('tab', name='自動導入').click()
                panel = page.locator('.nicegui-tab-panel').filter(has=page.get_by_role('button', name='自動導入を開始', exact=True))
                panel.get_by_role('button', name='使い方・解説').click()
                popup = page.get_by_role('dialog')
                popup.get_by_text('自動導入 ガイド', exact=True).wait_for()
                popup.get_by_role('tab', name='取扱説明書').click()
                popup.get_by_text('観測を始める', exact=True).wait_for()
                popup.get_by_role('tab', name='処理ロジック').click()
                popup.get_by_text('鏡筒が実際に向いた座標を測る', exact=True).wait_for()
                popup.get_by_role('button', name='閉じる').click()
                self.assertTrue(page.get_by_label('赤経［度］', exact=True).is_disabled())
                page.get_by_role('button', name='手入力', exact=True).click()
                expect(page.get_by_label('赤経［度］', exact=True)).to_be_enabled()
                page.get_by_role('button', name='候補から選択', exact=True).click()
                page.get_by_label('候補リスト').click()
                page.get_by_role('option', name='フレア星').click()
                page.get_by_text('UX Ari　V* UX Ari', exact=False).wait_for()
                page.get_by_label('候補リスト').click()
                page.get_by_role('option', name='その他リスト').click()
                page.get_by_text('WR 140　HD 193793', exact=False).wait_for()
                self.assertFalse(page.get_by_role('button', name='保存校正でサンプル天体を画像で確認（送信なし）').is_visible())
                page.get_by_text('サンプルで確認', exact=True).click()
                page.get_by_role('button', name='保存校正でサンプル天体を画像で確認（送信なし）').click()
                page.get_by_text('サンプル・画像中央を仮の鏡筒中心として表示', exact=False).wait_for()
                page.get_by_role('columnheader', name='FWHM [px]').wait_for()
                self.assertTrue(page.get_by_role('button', name='自動導入を開始').is_disabled())
                page.get_by_role('tab', name='自動追尾').click()
                panel = page.locator('.nicegui-tab-panel').filter(has=page.get_by_role('button', name='追尾開始', exact=True))
                panel.get_by_role('button', name='使い方・解説').click()
                popup = page.get_by_role('dialog')
                popup.get_by_text('自動追尾 ガイド', exact=True).wait_for()
                popup.get_by_role('tab', name='取扱説明書').click()
                popup.get_by_text('カメラを準備する', exact=True).wait_for()
                article = popup.locator('.guide-reading').filter(has_text='カメラを準備する')
                article.hover()
                page.mouse.wheel(0, 5000)
                page.wait_for_function("() => [...document.querySelectorAll('.guide-reading')].some(e => e.scrollTop > 0 && e.scrollTop + e.clientHeight >= e.scrollHeight - 2)")
                expect(popup.get_by_role('button', name='閉じる')).to_be_in_viewport()

                popup.get_by_role('tab', name='処理ロジック').click()
                popup.get_by_text('スリットに星像を合わせ続ける', exact=True).wait_for()
                popup.get_by_role('button', name='閉じる').click()
                self.assertTrue(page.get_by_role('button', name='追尾開始', exact=True).is_disabled())
                browser.close()
        finally:
            server.terminate()
            server.wait(10)


if __name__ == '__main__':
    unittest.main()
