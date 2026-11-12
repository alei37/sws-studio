"""不撑宽布局的单行标签：文字整体交给 QLabel 绘制，超宽时由 QLabel 自行裁剪。

为什么需要它：``QLabel`` 的 ``minimumSizeHint`` 等于整行文字宽度（即使 ``setWordWrap(True)``，
在纵向空间受限的布局里也会为了放下换行后的文字而**增大最小宽度**）。右侧面板里几个长标签
（标题 / 真值 / 操作提示 / 结果页提示）因此把右栏最小宽度顶到 ~379 px，导致左右分隔条
往左拖时提前卡住。

做法：只把 ``minimumSizeHint`` 压到 0 宽（+ ``QSizePolicy.Preferred``），文字不做任何改写
—— 宽度够就整行显示，不够就被 QLabel 裁掉；完整文字放进 tooltip。

⚠ 不要在 ``resizeEvent`` 里改写 ``QLabel`` 的显示文字来实现省略号：那会改变 ``sizeHint``，
触发「越窄 → 文字越短 → sizeHint 越小 → 更窄」的反馈环，标签会被压成几像素（实测真值标签
塌到 7 px）。
"""
from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QLabel, QSizePolicy


class ElideLabel(QLabel):
    """单行标签：不参与最小宽度计算（宽度不够时由 QLabel 裁剪显示）。"""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self.setWordWrap(False)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.setToolTip(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt 命名
        super().setText(text)
        self.setToolTip(text)

    # --- 尺寸：最小宽度固定 0，sizeHint 按文字（上限 360 px）-------------
    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt 命名
        return QSize(0, self.fontMetrics().height())

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 命名
        fm = self.fontMetrics()
        text = self.text() or " "
        return QSize(min(360, fm.horizontalAdvance(text) + 6), fm.height())


#: 兼容旧名（代码里先叫 HintLabel）
HintLabel = ElideLabel
