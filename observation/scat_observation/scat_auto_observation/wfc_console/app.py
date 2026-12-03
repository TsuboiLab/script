"""From scat_auto_observation: uv run --with nicegui ... wfc_console/app.py"""
import numpy as np
import json
import argparse
import asyncio
import base64
from io import BytesIO
import sys
import threading
from datetime import datetime, timedelta
from tempfile import NamedTemporaryFile
from collections import deque
from pathlib import Path

from astropy.io import fits
from astropy.coordinates import EarthLocation, SkyCoord, TETE, get_body
from astropy.time import Time
from astropy.utils import iers
from nicegui import app, ui

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Some observation checkouts keep Master2018 helper modules in the sibling test project.
helpers = ROOT.parent / 'scat_auto_observation_test' / 'test_20260917'
if helpers.is_dir():
    sys.path.append(str(helpers))

from wfc_console.frames import preview
from wfc_console.feature_help import pointing_help, tracking_help
from wfc_console.sample_analysis import analyze_sample, sample_wcs, position_summary
from wfc_console.pointing import coordinate
from wfc_console.observation_workflows import ObservationSession, acquire_target, guide_prerequisite
from wfc_console.wfc_stream import JST, WfcStream
from src.auto_guide import GuideService, load_config

WFC_CAMERA_INDEX = 0
WFC_EXPOSURE_SEC = 0.5
WFC_GAIN = 450
WFC_SOLVER = 'Windows (ansvr)'
# SCAT, 中央大学後楽園キャンパス屋上（北緯35°42′30″、東経139°44′54″）。
OBSERVATORY = EarthLocation.from_geodetic('139d44m54s', '35d42m30s')

SAMPLES = ROOT / 'pictures' / '03_wide_field_images'
wfc = WfcStream(SAMPLES)
CENTER_FILE = Path(__file__).with_name('wfc_center.json')
session = ObservationSession()
live = False
guide = None
journal = deque(maxlen=30)
journal_lock = threading.Lock()


def record(line):
    with journal_lock:
        journal.append(f"{datetime.now(JST):%Y-%m-%d %H:%M:%S} JST　{line}")


def advance_handoff():
    if live:
        session.advance_handoff(guide, record)


def home():
    ui.colors(primary='#135971', secondary='#327368')
    ui.add_css("""body{background:#f1f5f7;color:#163346}.nicegui-content{max-width:1480px;margin:auto;padding:18px;gap:12px}.q-header{background:#103649}.q-tab-panels{border:1px solid #d3e1e6;border-radius:14px;box-shadow:0 3px 15px #183c5010}.q-tab-panel{padding:20px}.q-btn{border-radius:8px}.q-field{max-width:100%}.q-table__container{border:1px solid #d3e1e6;border-radius:10px}.q-table thead{background:#edf4f6}.q-tab--active{color:#116d78}""")
    ui.add_css(""".guide-dialog{width:min(880px,94vw);max-width:94vw!important;height:min(90dvh,920px);max-height:90dvh;overflow:hidden;display:flex;flex-direction:column;flex-wrap:nowrap}.guide-dialog>.q-tab-panels{flex:1 1 0;min-height:0}.guide-dialog>.q-tabs,.guide-dialog>.nicegui-row{flex:none}.guide-dialog .q-tab-panel{height:100%;padding:0}.guide-reading{height:100%;overflow-y:auto;overscroll-behavior:contain;padding:16px;touch-action:pan-y}.guide-flow{list-style:none;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:22px;padding:0;margin:10px 0 22px}.guide-flow li{position:relative;background:#eff6f6;border-radius:10px;padding:12px;display:grid;align-content:start;gap:4px}.guide-flow li+li:before{content:'→';position:absolute;left:-18px;top:40%;color:#317178}@media(max-width:600px){.guide-flow{grid-template-columns:1fr}.guide-flow li+li:before{content:'↓';left:50%;top:-22px}}""")
    ui.add_css('.track-layout{display:grid;width:100%;grid-template-columns:minmax(0,1.5fr) minmax(310px,1fr);gap:18px;align-items:start}@media(max-width:760px){.track-layout{grid-template-columns:minmax(0,1fr)}}')
    ui.add_css("""
    .observing.q-tab-panel{padding:8px 12px}
    .observing .point-pane{padding:10px;gap:6px}
    .observing .q-btn{font-size:13px;min-height:32px;padding:3px 10px}
    .observing .q-field{font-size:14px}
    .observing .q-field__bottom{display:none}
    .observing .q-field--with-bottom{padding-bottom:0}
    .observing .q-item{min-height:36px}
    .observing .text-xl,.observing .text-lg{font-size:16px;line-height:1.4}
    .observing .q-table__middle{max-height:23vh;overflow:auto}
    .observing .q-table thead th{position:sticky;top:0;background:#edf4f6;z-index:1}
    .observing .guide-controls{gap:6px}
    .switch-line{display:grid;grid-template-columns:minmax(90px,1fr) auto;align-items:center;gap:3px 8px;width:100%;padding:5px 8px;border:1px solid #d3e1e6;border-radius:7px}
    .switch-line .nicegui-row,.guide-actions .nicegui-row{gap:5px}
    .switch-line>[role=status],.switch-line>.items-center{grid-column:1/-1}
    .switch-line .q-field{max-width:135px}
    .observing [role=status]:empty{display:none}
    .guide-actions{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));width:100%;gap:5px}
    .guide-actions .q-btn{width:100%}
    @media(min-width:821px){
      .observing .track-layout{grid-template-columns:minmax(0,1.35fr) minmax(365px,1fr);gap:12px}
      .observing .track-layout .q-img{height:clamp(155px,46vh,460px);aspect-ratio:auto!important}
      .observing .point-layout .bg-black{height:clamp(120px,29vh,330px);aspect-ratio:auto!important}
    }
    """)
    with ui.header().classes('items-center justify-between'):
        ui.label('SCAT 観測コンソール').classes('text-xl font-bold')
        ui.label('実機モード' if live else 'オフライン')
    success = ui.label().classes('w-full rounded-lg bg-green-8 text-white text-lg font-bold px-4 py-3').props('role=status')
    success.set_visibility(False)
    with ui.tabs().classes('w-full') as tabs:
        sample = ui.tab('WFC サンプル')
        pointing = ui.tab('自動導入')
        tracking = ui.tab('自動追尾')
    with ui.tab_panels(tabs, value=sample).classes('w-full'):
        with ui.tab_panel(sample):
            files = sorted(p.name for p in SAMPLES.glob('*.fits') if p != wfc.latest)
            with ui.row().classes('items-end'):
                choice = ui.select(files, value=next(iter(files), None), label='WFC 画像').classes('w-72')
                threshold = ui.number('検出閾値t（光量>BGのt倍）', value=10, min=2, step=1)
                load_button = ui.button('画像読み込み')
                button = ui.button('導入補正を実施')
                button.disable()
            with ui.row().classes('items-center'):
                spinner = ui.spinner(size='md')
                spinner.set_visibility(False)
                status = ui.label('画像読み込み待ち').props('role=status aria-live=polite')
            loaded_name = loaded_fits = plain_image = None
            processing = False
            real_mode = '実機方式（solve-field）'
            mode = ui.select([real_mode, '保存校正で再推定'], value=real_mode, label='座標解析方式')
            def default_hint():
                if not choice.value:
                    return None, None
                path = SAMPLES / choice.value
                hdr = fits.getheader(path)
                _, catalog, _ = sample_wcs(path, hdr)
                return next((star[:2] for star in catalog if star[2].startswith(hdr.get('OBJECT', '')+' (HIP')), (None,None))
            initial = default_hint()
            positions = ui.label(position_summary(coordinate(*initial) if initial[0] is not None else None, origin='サンプル画像中央')).classes('whitespace-pre-line font-mono')
            with ui.row().bind_visibility_from(mode, 'value', backward=lambda v: v == real_mode):
                hint_ra = ui.number('導入RA［度］', value=initial[0])
                hint_dec = ui.number('導入Dec［度］', value=initial[1])
                ui.label('Windows ansvr').classes('text-sm text-grey-8')
            def update_hint():
                hint_ra.value, hint_dec.value = default_hint()
            choice.on_value_change(update_hint)
            info = ui.label('検出時の光量は背景差し引き後の検出信号、BGは4×4平均画像から推定した局所背景ノイズのRMSです。')
            sample_image = ui.image().classes('w-full max-w-5xl').props('fit=contain')
            ui.label('画像の番号は表の番号に対応します。水色は一意に照合できた天体、橙は未照合・候補重複です。')
            fields = [('id', '番号'), ('x', 'X [px]'), ('y', 'Y [px]'), ('flux', '正味光量 [ADU]'), ('gross', '光量＋BG [ADU]'),
                      ('bg', '円内推定BG [ADU]'), ('noise', '環内BGノイズ [ADU/画素]'),
                      ('fwhm', 'FWHM [px]'), ('ra', 'RA [deg]'), ('dec', 'Dec [deg]'),
                      ('name', '天体名・星表ID'), ('separation', '照合距離 [″]'), ('quality', '測定注記')]
            sky_keys = {'ra', 'dec', 'name', 'separation'}
            fields.sort(key=lambda pair: pair[0] in sky_keys)
            def source_table():
                columns = [dict(name=k, field=k, label=v, sortable=True, align='left',
                                classes='sky-value' if k in sky_keys else '') for k, v in fields]
                result = ui.table(columns=columns, rows=[], row_key='id', pagination=15).classes('w-full source-table')
                result.add_slot('header', r'''<q-tr :props="props">
                    <th colspan="9" class="text-left">画像からの測定</th>
                    <th colspan="2" class="sky-value text-left">WCS座標変換</th>
                    <th colspan="2" class="sky-value text-left">星表照合</th>
                  </q-tr><q-tr :props="props"><q-th v-for="col in props.cols" :key="col.name"
                    :props="props" :class="col.classes">{{ col.label }}</q-th></q-tr>''')
                return result
            ui.add_css('.source-table .sky-value{background:#edf7f6;color:#175455}.source-table thead tr:first-child th{font-size:12px;letter-spacing:.04em}.observing .source-table thead tr:first-child th{position:static}')
            table = source_table()
            ui.label('X/Yは元画像の左上が原点です。半径2 FWHMの円内を積算し、半径2〜3 FWHMの環の平均値×円内画素数を引きます。'
                     'FWHMは動径平均の半値全幅です。サチュレーションした星像は見かけの幅、測定不能は空欄です。'
                     'RA/Decは校正済みWCSで候補位置を変換した値です。ノイズにも座標が付きます。星表照合半径は15秒角です。')
            def reset_sample():
                try:
                    selected = coordinate(float(hint_ra.value), float(hint_dec.value))
                except (TypeError, ValueError):
                    selected = None
                positions.set_text(position_summary(selected, origin='サンプル画像中央'))
                table.rows = []
                ready = loaded_name == choice.value and loaded_fits is not None
                sample_image.set_visibility(ready)
                if ready:
                    sample_image.set_source(plain_image)
                button.set_enabled(ready and not processing)
                status.set_text('導入補正待ち' if ready else '画像読み込み待ち')
                info.set_text('サンプルの補正量を計算します（架台への送信なし）。')
            choice.on_value_change(reset_sample)
            for control in (threshold, mode, hint_ra, hint_dec):
                control.on_value_change(reset_sample)
            def working(active):
                nonlocal processing
                processing = active
                spinner.set_visibility(active)
                for control in (load_button, choice, threshold, mode, hint_ra, hint_dec):
                    control.set_enabled(not active)
                button.set_enabled(not active and loaded_fits is not None and loaded_name == choice.value)
            def read_preview(path):
                data = fits.getdata(path, header=True)
                return data, preview(data[0])
            async def load_sample():
                nonlocal loaded_name, loaded_fits, plain_image
                if processing:
                    return
                loaded_name = loaded_fits = plain_image = None
                reset_sample()
                working(True)
                status.set_text('FITS画像を読み込み中…')
                try:
                    name = choice.value
                    loaded_fits, plain_image = await asyncio.to_thread(read_preview, SAMPLES / name)
                    loaded_name = name
                    reset_sample()
                except Exception as exc:
                    status.set_text('画像読み込み失敗')
                    info.set_text(str(exc))
                finally:
                    working(False)
            load_button.on_click(load_sample)
            async def inspect():
                if processing or loaded_fits is None or loaded_name != choice.value:
                    return
                reset_sample()
                working(True)
                status.set_text('導入補正を計算中…')
                choice.disable()
                for control in (threshold, mode, hint_ra, hint_dec):
                    control.disable()
                try:
                    name = choice.value
                    info.set_text('星像検出・WCS解析・補正量計算を実行しています。')
                    real = mode.value == real_mode
                    hint = coordinate(float(hint_ra.value), float(hint_dec.value)) if hint_ra.value is not None and hint_dec.value is not None else None
                    summaries = []
                    image, rows, summary = await asyncio.to_thread(analyze_sample, SAMPLES / name, float(threshold.value), hint, WFC_SOLVER if real else None, summaries.append, loaded_fits)
                    if summaries:
                        positions.set_text(summaries[0])
                    sample_image.set_source(image)
                    sample_image.set_visibility(True)
                    table.rows = rows
                    count = sum(r['separation'] is not None for r in rows)
                    status.set_text('導入補正の計算完了' if summaries else '導入補正失敗・下記の理由を確認してください')
                    info.set_text(f'{name}　候補 {len(rows)} 個・星表一致 {count} 個　{summary}')
                except Exception as exc:
                    reset_sample()
                    status.set_text('導入補正失敗')
                    info.set_text(str(exc))
                finally:
                    working(False)
            button.on_click(inspect)
            if not files:
                load_button.disable()
                button.disable()
                info.set_text(f'FITSがありません　{SAMPLES}')
        with ui.tab_panel(pointing).classes('observing'):
            pointing_help()
            ui.add_css(""".point-layout{display:grid;width:100%;grid-template-columns:minmax(280px,0.85fr) minmax(360px,1.5fr);gap:20px;align-items:start}.point-pane{border:1px solid #d3e1e6;border-radius:12px;padding:18px;width:100%;min-width:0}.point-layout .q-field{min-width:0}.point-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;width:100%}@media(max-width:820px){.point-layout{grid-template-columns:minmax(0,1fr)}.point-pane{padding:12px}}""")
            with ui.element('div').classes('point-layout'):
                setup = ui.column().classes('point-pane gap-3')
                monitor = ui.column().classes('point-pane gap-3')
            with setup:
                ui.label('導入する天体').classes('text-lg font-bold')
                catalog = json.loads(Path(__file__).with_name('targets.json').read_text('utf8'))['targets']
                catalog.extend(
                    dict(group='planet', name=name, id=body)
                    for name, body in [('水星', 'mercury'), ('金星', 'venus'), ('火星', 'mars'),
                                       ('木星', 'jupiter'), ('土星', 'saturn'), ('天王星', 'uranus'), ('海王星', 'neptune')]
                )
                input_mode = ui.toggle(['候補から選択','手入力'], value='候補から選択')
                with ui.column().classes('w-full gap-2').bind_visibility_from(input_mode,'value',backward=lambda v:v=='候補から選択'):
                    group = ui.select({'bright':'明るい星（V ≤ 3）','flare':'フレア星','standard':'標準星','planet':'惑星','other':'その他リスト'}, value='flare', label='候補リスト').props('dense').classes('w-full')
                    pick = ui.select([], label='天体名', with_input=True).props('dense').classes('w-full')
                with ui.element('div').classes('point-fields'):
                    ra = ui.number('赤経［度］', min=0, max=360)
                    dec = ui.number('赤緯［度］', min=-90, max=90)
                target_note = ui.label().classes('text-sm text-grey-8')
            def select_target():
                manual = input_mode.value == '手入力'
                ra.set_enabled(manual)
                dec.set_enabled(manual)
                if manual:
                    target_note.set_text('赤経・赤緯を度で入力してください。')
                elif pick.value is not None:
                    star = catalog[pick.value]
                    if star['group'] == 'planet':
                        now = datetime.now(JST)
                        instant = Time(now)
                        instant.delta_ut1_utc = 0.0
                        with iers.conf.set_temp('auto_download', False):
                            body = get_body(star['id'], instant, OBSERVATORY, ephemeris='builtin')
                            # Convert the observer's direction, without its finite distance,
                            # to the fixed axes used by the MoT absolute coordinate command.
                            direction = SkyCoord(ra=body.ra, dec=body.dec,
                                                 frame=body.frame.replicate_without_data()).icrs
                        ra.value, dec.value = direction.ra.deg, direction.dec.deg
                        target_note.set_text(f"{star['name']}　中央大・後楽園での概算座標　{now:%H:%M:%S} JST")
                        return
                    ra.value, dec.value = star['ra'], star['dec']
                    now = datetime.now(JST)
                    instant = Time(now)
                    # 分単位の目安では UT1 ≈ UTC としてオフラインで計算する。
                    instant.delta_ut1_utc = 0.0
                    with iers.conf.set_temp('auto_download', False):
                        apparent = coordinate(star['ra'], star['dec']).transform_to(TETE(obstime=instant))
                        lst = instant.sidereal_time('apparent', longitude=OBSERVATORY.lon)
                    hours = (apparent.ra.hour - lst.hour) % 24
                    transit = now + timedelta(hours=hours / 1.00273790935)
                    height = 90 - abs(OBSERVATORY.lat.deg - apparent.dec.deg)
                    target_note.set_text(f"{star['name']}　{star['id']}　ICRS J2000　中央大・後楽園の次回南中 {transit:%m/%d %H:%M} JST・高度 約{height:.1f}°")
            def fill_targets():
                options = {i: (r['name'] if r['group'] == 'planet' else f"{r['name']}　V {r['V']}")
                           for i, r in sorted(enumerate(catalog), key=lambda item: item[1]['name'])
                           if r['group'] == group.value and (r['group'] == 'planet' or r['dec'] > -54.3)}
                initial = next((i for i in options if catalog[i]['name'] in ('Capella','UX Ari','WR 140')),next(iter(options)))
                pick.set_options(options, value=initial)
                select_target()
            group.on_value_change(fill_targets)
            pick.on_value_change(select_target)
            input_mode.on_value_change(select_target)
            fill_targets()
            with setup:
                settings = ui.expansion('鏡筒中心・固定撮像条件', icon='tune').classes('w-full')
                with settings:
                    ui.label(f'ZWO ASI #{WFC_CAMERA_INDEX} · {WFC_EXPOSURE_SEC} 秒 · ゲイン {WFC_GAIN} · Windows ansvr').classes('text-sm')
                    ui.label('校正済み鏡筒中心（全画面・1×1・反転なし、左上が0）').classes('text-sm')
                    with ui.element('div').classes('point-fields'):
                        center = {}
                        if CENTER_FILE.exists():
                            try:
                                center = json.loads(CENTER_FILE.read_text(encoding='utf-8'))
                            except (OSError, ValueError) as exc:
                                record(f'鏡筒中心の読込失敗　{exc}')
                        x = ui.number('中心 X［px］', min=0, value=center.get('x'))
                        y = ui.number('中心 Y［px］', min=0, value=center.get('y'))
                    center_note = ui.label('仮の中心：FITS画像中央。導入前に校正値を入力して更新してください。').classes('text-sm')
                    center_note.set_visibility(center.get('provisional', False))

                    def save_center():
                        width, height = wfc.size or (5496, 3672)
                        if x.value is None or y.value is None or not (0 <= x.value < width and 0 <= y.value < height):
                            ui.notify('画像内の中心X/Yを入力してください', type='warning')
                            return
                        temporary = None
                        try:
                            with NamedTemporaryFile(mode='w', encoding='utf-8', dir=CENTER_FILE.parent, delete=False) as stream:
                                temporary = Path(stream.name)
                                json.dump({'x': x.value, 'y': y.value}, stream, indent=2)
                            temporary.replace(CENTER_FILE)
                        except OSError as exc:
                            record(f'鏡筒中心の保存失敗　{exc}')
                            ui.notify(str(exc), type='negative')
                            return
                        finally:
                            if temporary is not None:
                                temporary.unlink(missing_ok=True)
                        record(f'鏡筒中心を更新　X={x.value:g}, Y={y.value:g} px')
                        center_note.set_visibility(False)
                        ui.notify('鏡筒中心を保存しました')

                    ui.button('更新', on_click=save_center)
            with monitor:
                ui.label('WFC 操作').classes('text-lg font-bold')
                camera_status = ui.label('WFC 未接続').classes('text-sm')
                activity = ui.label('導入待機中').classes('text-sm whitespace-pre-line').props('role=status')
                with ui.row().classes('items-center'):
                    crosshair = ui.switch('鏡筒中心の十字', value=True)
                    popup = ui.dialog()
                    ui.button(icon='open_in_full', on_click=popup.open).props('flat round aria-label="WFC画像を拡大"').tooltip('WFC画像を拡大')
                with popup, ui.card().style('width: min(94vw, 132vh); max-width: none'):
                    ui.button(icon='close', on_click=popup.close).props('flat round aria-label="閉じる"').classes('self-end')
                    popup_image = ui.element('img').classes('block w-full bg-black object-contain').style('aspect-ratio: 5496 / 3672; max-height: 78vh').props('alt="WFC拡大画像"')
                with ui.row().classes('items-center gap-2'):
                    camera_button = ui.button('WFCカメラ接続・連続撮像', icon='videocam').props('outline')
                    start = ui.button('自動導入を開始', icon='my_location')
                    abort = ui.button('以降の導入を中断', on_click=session.stop.set).props('outline color=negative')
                    disconnect_button = ui.button('WFC切断').props('flat')
                # The compact .bg-black rule is for result panels, not the live feed.
                live_image = ui.element('img').classes('block object-contain').style(
                    'aspect-ratio: 1.4791; width: 100%; height: auto; background: black'
                ).props('alt="WFCライブ画像"')
                if not live:
                    ui.label('オフラインモード · 実機操作は --live 起動で有効になります。').classes('text-sm text-grey-8')
            with setup:
                ui.separator()
                ui.label('導入結果').classes('text-lg font-bold')
                evidence = ui.label(position_summary(None)).classes('whitespace-pre-line font-mono text-sm')
                visual = ui.image().classes('w-full').props('fit=contain')
                visual.set_visibility(False)
                legend = ui.label('黄の四角：鏡筒中心　紫の十字：目標　水色：点源　緑：目標付近の単独候補').classes('text-sm')
                legend.set_visibility(False)
                stars_table = source_table()
                stars_table.set_visibility(False)
                progress = ui.label().classes('text-sm text-teal-9').props('role=status')
                with ui.expansion('操作ログ', icon='history').classes('w-full'):
                    history = ui.label().classes('whitespace-pre-line font-mono text-sm')
            seen = None
            def show_result(result):
                frame_image, caption, rows = result
                stars_table.rows = rows
                stars_table.set_visibility(True)
                visual.set_visibility(True)
                legend.set_visibility(True)
                visual.set_source(frame_image)
                evidence.set_text(caption)
            async def start_pointing():
                if not live or not session.begin_pointing(guide):
                    ui.notify('進行中の準備・校正・導入が完了してから開始してください')
                    return
                visual.set_visibility(False)
                legend.set_visibility(False)
                stars_table.set_visibility(False)
                evidence.set_text('導入結果待ち')
                try:
                    if x.value is None or y.value is None:
                        settings.open()
                        raise ValueError('鏡筒中心の校正値 X/Y を入力してください')
                    if input_mode.value != '手入力' and pick.value is not None and catalog[pick.value]['group'] == 'planet':
                        select_target()
                    if ra.value is None or dec.value is None:
                        raise ValueError('目標の赤経・赤緯を両方入力してください')
                    args = (float(ra.value), float(dec.value), float(x.value), float(y.value),
                            catalog[pick.value]['name'] if input_mode.value != '手入力' else f'RA{ra.value:.6f}_Dec{dec.value:+.6f}', WFC_SOLVER)
                    def report_pointing(message):
                        if '　MoTへ中間座標' in message:
                            session.pointing_status = message.split('　', 1)[0] + '　中間座標へ移動中'
                        elif '　MoTへ' in message:
                            session.pointing_status = message.split('　', 1)[0] + '　鏡筒を移動中'
                        elif '　WFC撮像・ソルブ' in message:
                            session.pointing_status = message
                        elif '　2枚の平均残差' in message:
                            session.pointing_status = message.split('　', 1)[0] + '　残差を確認中'
                        elif message.startswith(('導入開始', '導入完了', '未収束', 'スリット追尾', '最終確認：')):
                            session.pointing_status = message
                        record(message)

                    def update_pointing_status(message):
                        session.pointing_status = message.split('｜', 1)[0]

                    report_pointing('導入開始')
                    if guide and guide.snapshot()['state'] in ('連続撮像中', '追尾中', '追尾開始中'):
                        report_pointing('スリット追尾を休止・送信済みの補正完了を待機中')
                        guide.pause_for_pointing()
                        for _ in range(240):
                            if session.stop.is_set():
                                raise InterruptedError('導入を中断しました')
                            if guide.guide_idle.is_set():
                                break
                            if guide.snapshot()['state'] in ('エラー', '停止中', '追尾終了', '未接続'):
                                raise RuntimeError('スリット撮像が中断されました')
                            await asyncio.sleep(.25)
                        else:
                            raise TimeoutError('スリット追尾の休止確認がタイムアウトしました')
                        if guide.snapshot().get('error', '').startswith('送信結果不明'):
                            raise RuntimeError('直前の追尾補正の完了を確認できませんでした')
                    result = await asyncio.to_thread(acquire_target, *args, wfc=wfc, folder=SAMPLES,
                                                     config=load_config(ROOT / '.config'), stop=session.stop,
                                                     record=report_pointing, publish=session.publish_pointing,
                                                     status_update=update_pointing_status)
                    if session.finish_pointing(result):
                        tabs.set_value(tracking)
                except (TypeError, ValueError, OSError, RuntimeError) as exc:
                    session.pointing_status = f'導入停止　{exc}'
                    record(session.pointing_status)
                except Exception as exc:
                    session.pointing_status = f'導入失敗　{exc}'
                    record(session.pointing_status)
                finally:
                    session.busy.release()
            start.on_click(start_pointing)
            def connect_wfc():
                if live and not session.busy.locked():
                    try:
                        wfc.connect(None, WFC_CAMERA_INDEX, WFC_EXPOSURE_SEC, WFC_GAIN)
                        record('WFC接続・連続撮像を要求')
                    except Exception as exc:
                        record(f'WFC接続失敗　{exc}')
                        ui.notify(str(exc), type='negative')
            camera_button.on_click(connect_wfc)
            async def disconnect_wfc():
                if live and not session.busy.locked():
                    await asyncio.to_thread(wfc.disconnect)
                    record('WFC切断を要求')
            disconnect_button.on_click(disconnect_wfc)
            last_camera_state = None
            last_image = None

            def update_log():
                nonlocal seen
                nonlocal last_camera_state
                if wfc.status != last_camera_state:
                    last_camera_state = wfc.status
                    if live:
                        record(f'WFC　{last_camera_state}')
                abort.set_visibility(live and session.busy.locked())
                running = wfc.thread is not None and wfc.thread.is_alive()
                camera_button.set_enabled(live and not running and not session.busy.locked())
                disconnect_button.set_enabled(live and running and not session.busy.locked())
                start.set_enabled(live and wfc.size is not None and not session.busy.locked())
                camera_status.set_text(f'ZWO ASI WFC　{wfc.status}　{wfc.frames}枚')
                activity.set_text(session.pointing_status or '導入待機中')
                result = session.latest_pointing
                if result is not seen:
                    seen = result
                    if result is not None:
                        show_result(result)
                    else:
                        visual.set_visibility(False)
                        legend.set_visibility(False)
                        stars_table.set_visibility(False)
                        evidence.set_text('撮像・ソルブ待ち')
                with journal_lock:
                    progress.set_text(journal[-1] if journal else '')
                    history.set_text('\n'.join(journal))
            ui.timer(.5, update_log)

            def read_live_image(center):
                with fits.open(wfc.latest, memmap=False) as hdus:
                    image = preview(hdus[0].data, center=center)
                    height, width = hdus[0].data.shape
                buffer = BytesIO()
                image.save(buffer, format='JPEG', quality=90)
                return 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii'), width, height

            async def update_live_image():
                nonlocal last_image
                center = (x.value, y.value) if crosshair.value and None not in (x.value, y.value) else None
                key = (wfc.started, wfc.frames, center, popup.value)
                if not wfc.frames or key == last_image:
                    return
                try:
                    image, width, height = await asyncio.to_thread(read_live_image, center)
                except OSError:
                    return  # Windowsでファイル切替と重なった場合は次回更新で再読込。
                # Decode before changing the visible image, keeping its layout and pixels in place.
                try:
                    updated = await ui.run_javascript(f'''
                        const next = new Image();
                        next.src = {json.dumps(image)};
                        await next.decode();
                        for (const id of {json.dumps([live_image.id, popup_image.id] if popup.value else [live_image.id])}) {{
                            const element = getElement(id);
                            const target = element?.$el ?? element;
                            if (target) {{
                                if (id === {popup_image.id}) target.style.aspectRatio = '{width} / {height}';
                                target.src = next.src;
                            }}
                        }}
                        return true;
                    ''', timeout=5)
                except TimeoutError:
                    return
                if updated:
                    last_image = key

            if live:
                ui.timer(.25, update_live_image)
        with ui.tab_panel(tracking).classes('observing'):
            tracking_help()
            handoff = ui.label().classes('text-base font-bold text-teal-9').props('role=status')
            def cancel_handoff():
                session.awaiting_guide = False
            cancel = ui.button('追尾の自動開始を解除', on_click=cancel_handoff).props('flat')
            cancel.set_visibility(False)
            with ui.row().classes('w-full items-center rounded-lg bg-teal-1 px-4 py-2'):
                ui.icon('sensors').classes('text-teal-8')
                state = ui.label('未接続' if live else 'オフライン · 実機操作は無効です').classes('font-bold')
                temperature = ui.label(f"実測 — ℃ ／ 設定 {load_config(ROOT / '.config')['temperature_c']} ℃").classes('ml-auto')
            with ui.element('div').classes('track-layout'):
                with ui.column().classes('point-pane gap-3'):
                    ui.label('撮像画像').classes('text-xl font-bold')
                    frame = ui.element('img').classes('block w-full object-contain').style('aspect-ratio: 3 / 2; background: black').props('alt="スリットライブ画像"')
                    ui.label('黄：固定スリット　赤：追尾星　緑：校正点').classes('text-sm')
                    metrics = ui.label('ピクセルずれ・RA/Dec補正量　撮像待ち').classes('font-mono')
                    with ui.expansion('画像輝度ヒストグラム', icon='bar_chart').classes('w-full'):
                        histogram = ui.echart({'xAxis': {'type':'category'}, 'yAxis': {}, 'series':[{'type':'bar','data':[]}]}).classes('w-full h-44')
                controls = ui.column().classes('point-pane guide-controls')
            config = guide.c if guide else load_config(ROOT / '.config')
            pending = {}
            buttons = {}
            reports = {}
            pairs = [('カメラ接続','connect','disconnect'), ('カメラ冷却','cool','cool_off'),
                     ('ループ撮像','start_capture','stop')]
            labels = {'detect_slit_position':'スリット検出','use_initial_slit':'保存スリット適用',
                      'detect_target_position':'星像検出','calibrate_tracking':'追尾校正',
                      'start':'追尾開始','stop_tracking':'追尾停止','update_temperature':'温度を適用'}
            for caption, on, off in pairs:
                labels.update({on:caption+' ON', off:caption+' OFF'})

            def guide_action(method):
                global guide
                if not live or session.busy.locked():
                    return
                try:
                    if guide is None:
                        guide = GuideService(load_config(ROOT / '.config'))
                        guide.set_target_rank(rank.value)
                    if method in ('stop','stop_tracking','disconnect','cool_off'):
                        cancel_handoff()
                    before = guide.snapshot()
                    if method == 'update_temperature':
                        value = float(setpoint.value)
                        if not np.isfinite(value):
                            raise ValueError('目標温度を入力してください')
                        guide.publish(temperature_error='', applied_temperature_c=None)
                        guide.update_temperature(value)
                    elif method == 'cool':
                        guide.cool(float(setpoint.value))
                    else:
                        guide.publish(error='')
                        getattr(guide, method)()
                    if method in ('stop','disconnect'):
                        for interrupted in list(pending):
                            reports[interrupted].set_text(labels[interrupted]+'：中断')
                            del pending[interrupted]
                    pending[method] = before
                    for _, on, off in pairs:
                        if method in (on, off):
                            pending.pop(off if method == on else on, None)
                    reports[method].set_text(labels[method]+'：処理中')
                    refresh()
                except Exception as exc:
                    reports[method].set_text(f'{labels[method]}：{exc}')

            def guide_button(method, caption):
                element = ui.button(caption, on_click=lambda: guide_action(method)).props('outline')
                buttons[method] = element
                element.set_enabled(live and method == 'connect')
                return element

            with controls:
                for title, on, off in pairs:
                    with ui.element('div').classes('switch-line'):
                        ui.label(title).classes('font-bold')
                        with ui.row():
                            guide_button(on,'ON').props(f'aria-label="{labels[on]}"')
                            guide_button(off,'OFF').props(f'aria-label="{labels[off]}"')
                        reports[on] = reports[off] = ui.label().props('role=status')
                        if on == 'cool':
                            with ui.row().classes('items-center'):
                                setpoint = ui.number('目標温度［℃］', value=config['temperature_c'],step=.5).props('dense')
                                guide_button('update_temperature','温度を適用')
                            reports['update_temperature'] = ui.label().props('role=status')
                ui.label('位置検出・校正').classes('text-lg font-bold')
                def select_rank(event):
                    if guide and event.value is not None:
                        guide.set_target_rank(event.value)
                rank = ui.select(list(range(1,6)), value=config['target_brightness_rank'], label='追尾星の明るさ順位',
                                 on_change=select_rank).props('dense').classes('w-full')
                saved_label = ui.label('スリット最終保存：'+str(config.get('slit_saved_at','日時記録なし')))
                with ui.element('div').classes('guide-actions'):
                    for method in ('detect_slit_position','use_initial_slit','detect_target_position','calibrate_tracking'):
                        with ui.row().classes('items-center'):
                            guide_button(method,labels[method])
                            reports[method] = ui.label().props('role=status')
                calibration = ui.label().classes('text-teal-9 font-bold').props('role=status')
                ui.label('追尾操作').classes('text-lg font-bold')
                with ui.row():
                    guide_button('start','追尾開始')
                    guide_button('stop_tracking','追尾停止').props('color=negative')
                reports['start'] = reports['stop_tracking'] = ui.label().props('role=status')
            last = None
            async def refresh():
                nonlocal last
                success.set_text(session.completed)
                success.set_visibility(bool(session.completed))
                cancel.set_visibility(session.awaiting_guide)
                if session.awaiting_guide and live and not session.busy.locked():
                    prompt = guide_prerequisite(guide)
                    handoff.set_text('追尾開始待ち　' + prompt if prompt else '追尾開始中')

                else:
                    handoff.set_text('')
                if guide is None:
                    return
                s = guide.snapshot()
                phase = s['state']
                rank.set_enabled(live and phase not in ('校正中','追尾中','追尾開始中'))
                if rank.value != guide.c['target_brightness_rank']:
                    rank.value = guide.c['target_brightness_rank']
                connected, cooling = s['connected'], s['cooling']
                capturing = phase in ('連続撮像中','校正中','追尾中')
                ready = phase in ('準備完了','追尾終了')
                enabled = dict(connect=phase in ('未接続','エラー'),disconnect=connected,
                    cool=ready and not cooling,cool_off=connected and (cooling or phase=='冷却中'),
                    update_temperature=connected and (cooling or phase=='冷却中'),
                    start_capture=ready,stop=capturing,detect_slit_position=phase=='連続撮像中',
                    detect_target_position=phase=='連続撮像中',use_initial_slit=connected and (ready or phase=='連続撮像中'),
                    calibrate_tracking=phase=='連続撮像中',start=connected and (ready or phase=='連続撮像中'),
                    stop_tracking=phase in ('追尾開始中','追尾中'))
                active = dict(connect=connected,disconnect=not connected,cool=cooling,cool_off=not cooling,
                              start_capture=capturing, stop=not capturing)
                done = dict(connect=connected and ready,disconnect=phase=='未接続',
                    cool=cooling and phase!='冷却中',cool_off=not cooling and phase!='冷却中',
                    start_capture=capturing and s['frame']>pending.get('start_capture',{}).get('frame',-1),
                    stop=ready,use_initial_slit=s.get('slit_origin')=='保存済み初期値',
                    detect_slit_position=s.get('slit_checked',0)>pending.get('detect_slit_position',{}).get('slit_checked',0),
                    detect_target_position=s.get('source_checked',0)>pending.get('detect_target_position',{}).get('source_checked',0),
                    calibrate_tracking=s.get('calibration_ready') and phase!='校正中',
                    start=phase=='追尾中',stop_tracking=phase!='追尾中',
                    update_temperature=s.get('applied_temperature_c') is not None)
                for method in list(pending):
                    err = s.get('temperature_error' if method=='update_temperature' else 'error')
                    if err or done[method] or (not connected and phase=='未接続' and method!='connect'):
                        result = err or ('完了' if done[method] else '中断')
                        reports[method].set_text(f'{labels[method]}：{result}')
                        del pending[method]
                for method, element in buttons.items():
                    element.set_enabled(live and not session.busy.locked() and enabled[method] and method not in pending)
                    if method in active:
                        selected = active[method]
                        element.props(f'aria-pressed="{str(selected).lower()}"' + (' color=teal-8' if selected else ' outline'), remove='outline' if selected else 'color')
                state.set_text(f"{phase}　フレーム {s['frame']}　{s.get('error', '')}")
                temp = s.get('temperature')
                temperature.set_text(f"実測 {temp if temp is not None else '—'} ℃ ／ 設定 {guide.c['temperature_c']} ℃")
                saved_label.set_text('スリット最終保存：'+str(guide.c.get('slit_saved_at','日時記録なし')))
                progress_text = s.get('calibration_progress','基準撮像')
                calibration.set_text(f"追尾校正 {progress_text}　{s.get('imaging_state','')}" if phase=='校正中' else
                                     ('追尾校正 完了' if s.get('calibration_ready') else ''))
                key = (s['frame'], str(s.get('slit')), str(s.get('target')), str(s.get('calibration_points')))
                if s['image'] is not None and key != last:
                    marks = [(*s[k], c) for k, c in [('slit', 'yellow'), ('target', 'red')] if s.get(k) is not None]
                    marks.extend((x,y,'lime') for x,y in s.get('calibration_points', []))
                    def render_slit():
                        buffer = BytesIO()
                        preview(s['image'], marks).save(buffer, format='JPEG', quality=90)
                        source = 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')
                        return source, np.histogram(s['image'], bins=48)

                    source, (counts, edges) = await asyncio.to_thread(render_slit)
                    height, width = s['image'].shape
                    try:
                        await ui.run_javascript(f'''
                            const element = getElement({frame.id});
                            const target = element?.$el ?? element;
                            const next = new Image();
                            next.src = {json.dumps(source)};
                            await next.decode();
                            if (target) {{
                                target.style.aspectRatio = '{width} / {height}';
                                target.src = next.src;
                            }}
                        ''', timeout=5)
                    except TimeoutError:
                        return
                    histogram.options['xAxis']['data'] = np.round(edges[:-1], 1).tolist()
                    histogram.options['series'][0]['data'] = counts.tolist()
                    histogram.update()
                    metrics.set_text(f"ピクセルずれ {s.get('offset', '—')} px　RA/Dec補正 {s.get('correction', '—')} 秒角")
                    last = key
            ui.timer(.5, refresh)


def shutdown():
    session.stop.set()
    wfc.disconnect()
    if guide:
        guide.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--port', type=int, default=8080)
    args = parser.parse_args()
    live = args.live
    if live and sys.platform == 'win32':
        import ctypes
        import subprocess

        shell = ctypes.windll.shell32
        if not shell.IsUserAnAdmin():
            elevate = shell.ShellExecuteW
            elevate.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
            elevate.restype = ctypes.c_void_p
            arguments = subprocess.list2cmdline([str(Path(__file__).resolve()), *sys.argv[1:]])
            result = elevate(None, 'runas', sys.executable, arguments, str(ROOT), 0)
            if not result or result <= 32:
                sys.exit(f'WFCコンソールの管理者起動に失敗しました（ShellExecute={result}）')
            sys.exit(0)
    if live:
        app.timer(.5, advance_handoff)
    app.on_shutdown(shutdown)
    ui.run(home, title='SCAT 観測コンソール', host='127.0.0.1', port=args.port, reload=False,
           show=not args.no_browser)
