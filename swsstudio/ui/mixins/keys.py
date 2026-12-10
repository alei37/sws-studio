"""键盘与快捷键：app 级事件过滤器安装、按键分发（方向键微调 / 快捷键）。"""
from __future__ import annotations

from PySide6.QtCore import (
    QEvent,
    Qt,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QWidget,
)
from ...core.models import (
    DECISION_CYCLE,
    DECISION_FAIL,
    DECISION_FLAG,
    DECISION_PASS,
)


class KeysMixin:
    """MainWindow 的键盘/快捷键相关行为。"""

    def _install_shortcuts(self) -> None:
        """⚠ 快捷键**不再**用 QShortcut —— 全部挪到 app 级事件过滤器。

        原因有二：
        1) QShortcut 分不清修饰键（装 "Left" 时 Ctrl+Left / Shift+Left 也会触发它），
           没法做「标注模式微调 / 测量模式切记录」；
        2) QShortcut 会抢走文本框的按键 —— 在备注框里按 "1" 会直接判定合格并跳下一条。
        真正实现在 :meth:`_handle_key_event`（见 :meth:`_resolve_key_action`）。
        """
        return

    def _remember_current_window(self) -> None:
        """显式把当前窗存成默认窗（相对 S 拾取）。"""
        s_pick = getattr(self, "current_s_pick", None)
        if s_pick is None:
            self.status_left.setText("当前记录没有 S 拾取，无法把窗设为默认")
            return
        try:
            s0, s1 = self.wave_panel.get_window()
        except Exception:  # noqa: BLE001
            return
        # pre = 「S 之前多少秒」（正数），post = 「S 之后多少秒」——
        # 写反过一次（s0 - s_pick 恒为负 ⇒ pre 变 0），配置里的默认窗就废了
        self.cfg.default_window_pre = max(0.0, float(s_pick) - float(s0))
        self.cfg.default_window_post = max(0.1, float(s1) - float(s_pick))
        self._save_config(silent=True)
        self.status_left.setText(
            f"已把当前窗设为默认：S{s0 - s_pick:+.2f} … S{s1 - s_pick:+.2f} s")

    def _measure_with_mfast(self) -> None:
        """Ctrl+M：用 MFAST 生产链重测当前记录（EV 自动预览只是快核，口径不同）。"""
        if getattr(self, "_measure_thread", None) is not None:
            self.status_left.setText("上一次测量还在运行…（结束后自动补测当前记录）")
            self._auto_pending = True
            return
        if "mfast" not in self.engine_combo.itemData(0) and \
                "mfast" not in [self.engine_combo.itemData(i)
                                for i in range(self.engine_combo.count())]:
            self.status_left.setText("当前没有可用的 MFAST 内核")
            return
        idx = [self.engine_combo.itemData(i) for i in range(self.engine_combo.count())].index("mfast")
        self.engine_combo.setCurrentIndex(idx)
        self.run_measure("mfast")

    def _on_f_key(self) -> None:
        """``F``：标注模式 = 在快波起跳 / 慢波起跳之间切换；测量模式 = 不合格。"""
        if self._annotate_mode():
            which = self.annotate_panel.toggle_point()
            self.status_left.setText(
                f"当前待标点：{'快波起跳 A' if which == 'A' else '慢波起跳 B'}")
        else:
            self.set_decision(DECISION_FAIL)

    def _install_key_filter(self) -> None:
        """装 app 级事件过滤器（方向键 / Ctrl+Z）。整个进程只装一次。"""
        # _KeyFilter 与它的两个全局变量留在 main_window（避免模块级循环依赖），
        # 这里运行时取一下：行为与原来完全一致（全局变量仍在 main_window 命名空间）。
        from .. import main_window as _mw

        app = QApplication.instance()
        if app is None:
            return
        if _mw._KEY_FILTER is None or _mw._KEY_FILTER_APP is not app:
            _mw._KEY_FILTER = _mw._KeyFilter(app)
            _mw._KEY_FILTER_APP = app
        # 幂等：同一个过滤器重复安装不会叠加（关窗时摘掉过，这里补回来）
        app.installEventFilter(_mw._KEY_FILTER)
        _mw._KEY_FILTER.set_window(self)

    def _space_measure(self) -> None:
        """Space：只有测量模式才触发测量（标注模式不测量）。"""
        if self._annotate_mode():
            self.status_left.setText("标注模式：Space 不触发测量")
            return
        self.run_measure()

    @staticmethod
    def _focus_is_text_editor(widget: QWidget | None = None) -> bool:
        """当前焦点是不是「会吃字符」的控件（文本框 / 数字框 / 可编辑下拉）。

        快捷键统一在 app 级事件过滤器里处理 ⇒ 打字时绝不能被判合格/不合格。
        （原来的 QShortcut 会在备注框里按下 "1" 就直接判定 + 跳下一条。）
        """
        fw = QApplication.focusWidget()
        if fw is None:
            fw = widget            # 离屏测试里可能没有焦点控件，用事件接收者兜底
        if fw is None:
            return False
        if isinstance(fw, (QLineEdit, QAbstractSpinBox)):
            return True
        if isinstance(fw, QComboBox):
            return bool(fw.isEditable())
        cls = fw.metaObject().className()
        return cls in ("QTextEdit", "QPlainTextEdit")

    def _resolve_key_action(self, key: int, ctrl: bool, shift: bool):
        """把一次按键映射成动作（返回可调用对象；None = 不处理这个键）。"""
        # ---- 方向键：测量模式切记录；标注模式微调当前点（Ctrl 仍切记录）----
        if key == Qt.Key.Key_Left:
            if self._annotate_mode() and not ctrl:
                delta = -(0.1 if shift else 0.01)
                return lambda: self._nudge_current_point(delta)
            return lambda: self.move_record(-1)
        if key == Qt.Key.Key_Right:
            if self._annotate_mode() and not ctrl:
                delta = 0.1 if shift else 0.01
                return lambda: self._nudge_current_point(delta)
            return lambda: self.move_record(1)
        # ---- 带 Ctrl 的组合键 ----
        if ctrl:
            if key == Qt.Key.Key_Z:
                return self.undo_decision
            if key == Qt.Key.Key_M:
                return self._measure_with_mfast
            return None
        # ---- 普通键 ----
        if key == Qt.Key.Key_Space:
            fw = QApplication.focusWidget()
            if isinstance(fw, QComboBox):
                return None          # 让下拉框自己弹出
            return self._space_measure
        if key in (Qt.Key.Key_1, Qt.Key.Key_P):
            return lambda: self.set_decision(DECISION_PASS)
        if key == Qt.Key.Key_2:
            return lambda: self.set_decision(DECISION_FAIL)
        if key in (Qt.Key.Key_3, Qt.Key.Key_U):
            return lambda: self.set_decision(DECISION_FLAG)
        if key == Qt.Key.Key_4:
            return lambda: self.set_decision(DECISION_CYCLE)
        if key == Qt.Key.Key_N:
            return self.next_unjudged
        if key == Qt.Key.Key_Question:
            return self.show_help_dialog
        if key == Qt.Key.Key_G:
            return self.show_event_map
        if key == Qt.Key.Key_F:
            return self._on_f_key
        if key == Qt.Key.Key_W:
            return lambda: self.wave_panel.focus_window()
        if key == Qt.Key.Key_R:
            return lambda: self.wave_panel.reset_zoom()
        return None

    def _handle_key_event(self, obj, event) -> bool:
        """app 级事件过滤器：**全部快捷键 + 方向键**（不再用 QShortcut）。

        为什么不用 QShortcut：它分不清修饰键（装 "Left" 时 Ctrl+Left / Shift+Left
        也会触发它），而且会抢走文本框的按键（在备注框里按 "1" 就直接判定合格）。

        测量模式：←/→ 切记录（与 v0.7 完全一致 —— 原来的 QShortcut 对任何修饰键都触发）。
        标注模式：←/→ 微调当前点 ±0.01 s（Shift ±0.1 s）；Ctrl+←/→ 仍切记录；
                  Ctrl+Z 撤销（焦点在文本框时交给文本框自己的撤销）。
        """
        if event is None or event.type() != QEvent.Type.KeyPress:
            return False
        if not (isinstance(obj, QWidget) and obj.window() is self):
            return False
        if event is self._last_key_event:
            return True        # 同一按键事件向父控件传播的副本 —— 忽略
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        fw = QApplication.focusWidget()
        # 备注框：Esc / Enter 交回表格（保留已输入内容）；Ctrl+1/2/3 放行做判定
        if fw is getattr(self, "comment_edit", None) and key in (
                Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.table.setFocus()
            return True
        # 焦点在文本框 / 数字框 ⇒ 放行给控件（打字不能触发判定！）
        # 例外：Ctrl+1/2/3 是「带备注提交」的显式组合键
        if self._focus_is_text_editor():
            if not (ctrl and key in (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3,
                                     Qt.Key.Key_4)):
                return False
        if ctrl and key in (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4):
            decision = {Qt.Key.Key_1: DECISION_PASS, Qt.Key.Key_2: DECISION_FAIL,
                        Qt.Key.Key_3: DECISION_FLAG, Qt.Key.Key_4: DECISION_CYCLE}[key]
            self._last_key_event = event
            try:
                self.set_decision(decision)
            finally:
                self._last_key_event = None
            return True
        action = self._resolve_key_action(key, ctrl, shift)
        if action is None:
            return False
        # 真正消费（return True）之前才记 event —— 免得没吃掉的按键被当成"处理过"
        self._last_key_event = event
        try:
            action()
        finally:
            self._last_key_event = None
        return True
