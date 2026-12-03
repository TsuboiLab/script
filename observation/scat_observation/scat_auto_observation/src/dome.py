"""Master2018 dome shutter and rotation controls."""
SHUTTER_BUTTONS = {
    'slit:open': ('ドーム', '開'), 'slit:close': ('ドーム', '閉'),
    'slit:stop': ('ドーム', '停止'),
}


def select_rotation_button(windows, pid, action, parent_of, rect_of, require_enabled=True):
    captions = {'dome:right': '右回転', 'dome:left': '左回転', 'dome:stop': '停止'}
    if action not in captions:
        raise ValueError(action)
    forms = [w for w in windows if w.pid == pid and w.class_name == 'TFormMenu'
             and w.visible and w.enabled]
    if len(forms) != 1:
        raise RuntimeError('MoTメインフォームを特定できません')
    buttons = [w for w in windows if w.pid == pid and w.class_name == 'TButton'
               and w.visible and parent_of(w.hwnd) == forms[0].hwnd]
    sides = []
    for caption in ('左回転', '右回転'):
        matches = [w for w in buttons if w.caption.strip() == caption]
        if len(matches) != 1:
            raise RuntimeError('回転ボタンが一意ではありません')
        sides.append(matches[0])
    left, right = [rect_of(w.hwnd) for w in sides]
    stops = [w for w in buttons if w.caption.strip() == '停止'
             and left[2] <= rect_of(w.hwnd)[0] < rect_of(w.hwnd)[2] <= right[0]
             and abs(rect_of(w.hwnd)[1] - left[1]) <= 3
             and abs(rect_of(w.hwnd)[1] - right[1]) <= 3]
    if len(stops) != 1:
        raise RuntimeError('左右回転の間にある停止ボタンを特定できません')
    chosen = {'dome:left': sides[0], 'dome:right': sides[1], 'dome:stop': stops[0]}[action]
    if require_enabled and not chosen.enabled:
        raise RuntimeError('対象回転ボタンは無効です')
    return chosen
