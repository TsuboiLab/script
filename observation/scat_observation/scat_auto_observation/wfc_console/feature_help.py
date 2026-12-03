from pathlib import Path

from nicegui import ui


def feature_help(name, image, manual_title, manual, overview_title, overview, details):
    with ui.dialog() as dialog, ui.card().classes('guide-dialog'):
        with ui.row().classes('w-full items-center justify-between'):
            ui.label(name + ' ガイド').classes('text-xl font-bold')
            ui.button('閉じる', icon='close', on_click=dialog.close).props('flat dense')
        with ui.tabs().classes('w-full') as sections:
            algorithm = ui.tab('処理ロジック')
            instructions = ui.tab('取扱説明書')
        with ui.tab_panels(sections, value=algorithm).classes('w-full'):
            with ui.tab_panel(algorithm):
                with ui.element('section').classes('guide-reading').props('tabindex=0 aria-label=解説本文'):
                    ui.label(overview_title).classes('text-lg font-bold')
                    with ui.element('ol').classes('guide-flow'):
                        for icon, title, summary in overview:
                            with ui.element('li'):
                                ui.icon(icon).classes('text-teal-8 text-2xl')
                                ui.label(title).classes('font-bold')
                                ui.label(summary)
                    for title, explanation, formula, interpretation in details:
                        with ui.column().classes('w-full gap-2 py-4'):
                            ui.separator()
                            ui.label(title).classes('text-lg font-bold')
                            ui.label(explanation)
                            ui.label(formula).classes('w-full bg-teal-1 rounded p-3 font-mono whitespace-pre-line')
                            ui.label(interpretation)
            with ui.tab_panel(instructions):
                with ui.element('section').classes('guide-reading').props('tabindex=0 aria-label=解説本文'):
                    ui.label(manual_title).classes('text-lg font-bold')
                    ui.image(Path(__file__).with_name(image)).props('fit=contain').classes('w-full')
                    ui.label('画面例はオフライン時の表示です。実機モードで操作できます。').classes('text-sm text-grey-8')
                    for number, (button, location, instruction) in enumerate(manual, 1):
                        with ui.column().classes('w-full gap-1 py-3'):
                            ui.label(f'{number}. {button}').classes('text-lg font-bold')
                            ui.label(location).classes('text-sm font-bold text-teal-9')
                            ui.label(instruction)
                    if name == '自動導入':
                        with ui.expansion('補足：WFCサンプルで動作を確認する', icon='image').classes('w-full'):
                            ui.label('「サンプルで確認」を開きます。Capellaの画像なら目標にもCapellaを選び、「選択中のサンプルで導入残差を測定」を押します。中心X/Yを両方空欄にすると画像中央を使います。観測機器への指令は送りません。')
                            ui.label('保存校正のボタンでは添付のWCSを読み込みます。solve-fieldの所要時間を見るときは導入残差の測定を選んでください。')
    with ui.row().classes('w-full justify-end'):
        ui.button('使い方・解説', icon='info', on_click=dialog.open).props('flat no-caps')


def pointing_help():
    feature_help('自動導入', 'pointing_guide.png', '観測を始める', [
        ('「候補から選択」または「手入力」を押す', '導入する天体', '候補から選ぶ場合はリストと天体名を選び、赤経・赤緯を確認します。手入力では両方を度で入力します。'),
        ('「鏡筒中心・固定撮像条件」を開く', '導入する天体の下', 'WFCはカメラ0、露出0.5秒、ゲイン450、Windows ansvr固定です。中心X/Yには全画面・1×1・反転なしで校正した鏡筒中心を入力します。'),
        ('「WFCカメラ接続・連続撮像」を押す', 'WFC 操作', '広視野カメラを接続します。撮像枚数が増え、「自動導入を開始」が有効になることを確認します。'),
        ('「自動導入を開始」を押す', 'WFC 操作', '実機の望遠鏡が移動します。「導入結果」で目標座標、実座標、補正量を確認します。画像の番号は直下の星情報表に対応します。'),
        ('完了表示を確認する', '画面上部', '緑の導入完了表示が出ると自動追尾に切り替わります。準備待ちの案内があれば、その操作を行います。途中で以降の導入を止めるときは「以降の導入を中断」を押します。'),
    ], '鏡筒が実際に向いた座標を測る', [
        ('my_location','指令 → 撮像','目標へ移動し、安定したらWFC画像を取得。'),
        ('grid_on','画像 → 天球','星野を解き、鏡筒中心の画素を実座標に変換。'),
        ('replay','残差 → 次の動作','毎回2枚を測定。両方がX/Y各±30 px以内で完了。未達時は±40 pxで再確認。'),
    ], [
        ('画像から何がわかるか','CCDの1画素に記録される値は星の光と空・検出器の背景を合わせたカウントです。X/Yは画像左上を原点とする画素位置です。星像の半値全幅（FWHM）は、背景を引いたピークの半分の高さで測る直径です。','正味光量 = 円内のカウントの和 − 円内の画素数 × 背景環の平均カウント','WFCでは半径2 FWHMの円で星を測り、半径2〜3 FWHMの環で背景を見積もります。単位はADUです。例えば円内が計14000 ADU、100画素、背景が1画素40 ADUなら正味光量は10000 ADUです。'),
        ('座標変換と星の同定を区別する','同じ星でもカメラを回転させればX/Yは変わります。星の並びを既知の星図に合わせると、画素の向き・縮尺・視野中心を含む変換WCSが得られます。','(x, y) [px] → WCS → (赤経, 赤緯) [度] → 星表との離角 [秒角]','右側の色付き列を順に読みます。赤経は天球の経度、赤緯は緯度に相当します。WCSがあれば未同定の点にも座標が付きます。星表と15秒角以内で一対一に対応したときだけ星名を付けます。1度は3600秒角です。'),
        ('1. 指令への到達を確認する','最初の指令 C₁ は入力目標 T。MoTが返す座標と状態を読み、揺れが収まってから撮像します。','C₁ = T\n状態 = track かつ 指令との離角 ≤ 60″ が3秒継続','これは撮像を始める条件です。導入完了は後段でWFCの実測から判定します。到達待ちは最大120秒です。'),
        ('2. 星野を解いて鏡筒中心を測る','solve-fieldに今回の指令座標と探索半径5°を渡し、FITS画像に対応するWCSを取得します。','Mᵢ = WCSᵢ(x中心, y中心)','Mᵢ が今回の実座標です。中心は利用者が校正した画素です。中心が撮像範囲外、または天球WCSを取得できない場合は補正を中止します。'),
        ('3. 球面上でずれを測る','目標と実座標をICRSにそろえ、天球上の離角ρと、実座標から見た目標の東・北オフセットを求めます。','cos ρ = sin δᴹ sin δᵀ + cos δᴹ cos δᵀ cos(αᵀ − αᴹ)\n(東, 北) = Mᵢ.spherical_offsets_to(T)','αは赤経、δは赤緯です。式は球面離角の定義で、実装ではAstropyのseparationを使います。残差が非有限または5°を超える場合は停止します。'),
        ('4. 指令を補正し、新しい画像で検証する','X/Yのどちらかが許容範囲を外れた場合、直前の指令へ東・北オフセットを球面上で加えます。','Cᵢ₊₁ = Cᵢ.spherical_offsets_by(東, 北)\n完了条件：2枚とも |ΔX| ≤ 30 px かつ |ΔY| ≤ 30 px','2枚の測定差が大きければ同じ位置で撮り直します。残差が縮む間は最大5回まで続けます。通常補正で未達なら、同じ位置で2枚を撮り直し、X/Y各±40 pxで最終確認します。'),
    ])


def tracking_help():
    feature_help('自動追尾', 'tracking_guide.png', 'カメラを準備する', [
        ('「カメラ接続のON」を押す', 'カメラ準備', 'スリットカメラを接続します。画面上部の状態欄で接続結果を確認します。'),
        ('「カメラ冷却のON」を押す', 'カメラ準備', '冷却中も「目標温度［℃］」を変更して「温度を適用」を押せます。上部の実測温度と設定温度を確認し、設定温度の許容範囲に入るまで待ちます。'),
        ('「ループ撮像のON」を押す', 'カメラ準備', '「撮像画像」に最初のフレームが現れ、フレーム番号が更新されることを確認します。'),
        ('「スリット検出」を押す', '位置検出・校正', '画像で黄色の印を確認します。「スリット最終保存」で保存日時を確認できます。同じ画像サイズの保存済み基準位置を使う場合は「保存スリット適用」を押します。'),
        ('「星像検出」を押してから「追尾校正」を押す', '位置検出・校正', '「追尾星の明るさ順位」を選びます。初期値の1は背景を引いた積分光量が最大の候補です。「星像検出」を押し、赤い印が追尾したい星にあることを確認します。追尾校正では望遠鏡が実際に移動し、緑の校正点を記録します。進捗欄に移動回数と現在の処理を表示します。'),
        ('「追尾開始」を押す', '追尾操作', '単独運転はここから開始します。導入完了からの引き継ぎでは、準備が整うと自動で始まります。画像下のピクセルずれとRA/Dec補正量を確認します。'),
        ('「追尾停止」を押す', '追尾操作', '追尾を終了します。観測を終えるときは「ループ撮像のOFF」「カメラ冷却のOFF」「カメラ接続のOFF」を順に操作します。自動開始の待機中だけ解除したい場合は上部の「追尾の自動開始を解除」を押します。'),
    ], 'スリットに星像を合わせ続ける', [
        ('photo_camera','検出','画像から追尾星と固定スリットの位置を取得。'),
        ('straighten','変換','画素差を実測した校正行列で角度に変換。'),
        ('sync','相対補正','必要なときだけguide指令を送り、次の画像で再測定。'),
    ], [
        ('星像の幅を画素で測る','星から届く光は大気の揺らぎと光学系の影響で何画素にも広がります。背景の縞を除いた画像で局所的なピークを探し、周囲の正の信号で重み付けして中心を求めます。中心から外へ同じ半径の明るさを平均します。','I(r½) = Iピーク / 2　　FWHM = 2 r½ [px]','半値をまたぐ2点の間は直線で補間します。FWHMが4 pxなら半値になる半径は2 pxです。幅を測れない候補や背景環が画像の端で欠ける候補は順位付けから外します。'),
        ('星の光を足し、空の背景を引く','半径2.5 FWHMの円に別の検出中心が入る候補は、光が混ざるため除外します。残った候補の円内カウントを元画像から合計し、その外の環で1画素当たりの背景を測ります。','F = Σ円 I − N円 × 平均(I環)　[ADU]\n円：r ≤ 2.5 FWHM　　環：3 FWHM < r ≤ 4 FWHM','FWHMが4 pxなら円は半径10 px、背景環は12〜16 pxです。10〜12 pxには隙間を置きます。正味光量Fの大きい順に並べるので、中央1画素が最も明るい星と1位が異なる場合があります。'),
        ('1. 画像上で追尾星を選ぶ','適格な全候補を正味光量順に並べ、上位5個から指定順位を選びます。例えば順位2なら各フレームで2番目を選ぶため、星の光量順が入れ替われば選ばれる星も変わります。順位に届く数の候補がなければ補正を保留します。','e = (xスリット − x星, yスリット − y星)  [px]','e は星をスリットまで移すための画像上の変位です。幅・高さが変わった画像に以前の校正を適用しないよう、自動開始前に画像サイズを確認します。'),
        ('2. 8回の相対移動から軸の向きと倍率を校正する','RA負、Dec負、RA正、Dec正の順に各20″を2回ずつ指令し、各移動直前・直後の星像位置を測ります。初期点を含めて9点です。','Δpⱼ ≈ H · (uⱼ / 3600)　　H [px/度]\nM = H⁻¹　　M [度/px]','uⱼ は指令の2軸成分［秒角］。8組の実測に最小二乗法でHを当てはめます。非有限の応答や条件数が100を超える行列は採用しません。Mには画像の回転や軸の符号も含まれます。'),
        ('3. 10画素の判定と相対指令','XとYを別々に判定し、どちらかが10画素を超えた場合に補正します。gはRA・Dec各軸のゲインです。','max(|eₓ|, |eᵧ|) ≤ 10 → 指令なし\nr = M · e　[度]\nu = 3600 × (g ⊙ r)　[秒角]','⊙は成分ごとの積です。例えばずれが(8, 8) pxなら指令なし、(11, 0) pxなら補正対象です。上限が設定されているときは、最大軸が上限に収まるよう2軸を同じ倍率で縮小します。'),
        ('4. 補正後の応答を次の測定に反映する','guide相対指令を送り、実機の移動停止と恒星追尾への復帰を待ちます。自動ゲイン有効時は、実際に指令した軸の残差を次回の測定と比較します。','残差の符号反転が4回連続 → g ← 0.8g\n同じ側で残差の増大が4回連続 → g ← 1.05g','ゲインは設定上限で制限します。送信結果が不明な場合は追尾を停止し、同じ補正の二重送信を防ぎます。'),
    ])
