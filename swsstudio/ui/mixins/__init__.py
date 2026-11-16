"""MainWindow 的 mixin 集合（v0.13 结构拆分，纯搬移不改行为）。

主窗口按职责拆成 6 个 mixin：

- ``records.py``  记录表：扫描/加载/过滤/去重/选中/波形重绘
- ``measure.py``  测量链：频带/内核/自动测量/线程/判定
- ``annotate.py`` 标注模式：模式切换/标注点/撤销/保存/导出
- ``queue.py``    核验队列：载入/应用/导出
- ``settings.py`` 设置与主题：配置读写/主题切换
- ``keys.py``     键盘：app 级事件过滤器 + 按键分发

共享常量（模式名、修饰键掩码、LOG）放在这里：mixin 不反向 import
``main_window``（否则循环依赖）。
"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt

# 与 main_window 同名 logger（同一个 logger 对象 ⇒ 日志输出不变）
LOG = logging.getLogger("swsstudio.ui.main_window")

MODE_MEASURE = "measure"
MODE_ANNOTATE = "annotate"
#: 检查 MFAST：读盘上生产结果 + .clustxy 逐窗真值表 ⇒ 看窗口稳定性 + 目标函数
MODE_CHECK = "check"
#: EV 手动：强制 EV 快核，手动拖窗重算（不读 MFAST 历史）
MODE_EV = "ev"

# 修饰键位掩码（PySide6 6.9 的 Qt 枚举不是 IntEnum ⇒ 取 .value 当整数用）
SHIFT_MOD = int(Qt.KeyboardModifier.ShiftModifier.value)
CTRL_MOD = int(Qt.KeyboardModifier.ControlModifier.value)

# 连续同类改动在撤销栈里合并成一步（spin/note/conf/type/margin/null/nudge）
_ANNO_COALESCE_TAGS = frozenset({"type", "spin_a", "spin_b", "margin",
                                 "conf", "note", "null", "nudge"})

__all__ = [
    "LOG", "MODE_MEASURE", "MODE_ANNOTATE", "MODE_CHECK", "MODE_EV",
    "SHIFT_MOD", "CTRL_MOD",
    "_ANNO_COALESCE_TAGS",
]
