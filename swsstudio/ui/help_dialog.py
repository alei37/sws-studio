"""快捷键与交互式分析工作流说明（v0.17）。

不依赖主窗内部状态，方便以后把帮助内容扩成插件/教程页。
"""
from __future__ import annotations

from ..config import APP_NAME, APP_VERSION

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QTextBrowser,
                               QVBoxLayout)

#: 强引用打开的帮助窗（局部变量在无父窗/事件循环里会被回收，导致窗口一闪而过）
_HELP_DIALOGS: list = []


HELP_HTML = """
<h2>剪切波分裂：交互式分析工作流</h2>
<ol>
  <li><b>选记录</b>：左侧表格按台站/事件/期/判定/体检筛选；<code>←/→</code> 或「下一条未判」。</li>
  <li><b>定窗</b>：拖波形上的半透明窗；或一键「<b>MFAST 窗</b>」对到生产表自选窗，
      再「<b>S 窗</b>」回到默认 S 前后窗。</li>
  <li><b>测量</b>：<code>Space</code> 用当前内核测一次（默认 MFAST；EV 快核用于快速对比）。</li>
  <li><b>看结果</b>：质点运动 / 快慢波 / 目标函数 / 测量。<b>单击「测量」表的一行</b>
      可在历史 MFAST ↔ EV/重测之间切换显示，不会被重跑覆盖。</li>
  <li><b>判定</b>：<code>1</code> 合格、<code>2</code> 不合格、<code>3</code> 待复核、
      <code>4</code> 半周期跳跃（波峰与波谷对齐）；勾「判定后跳下一条」
      自动前进。</li>
</ol>

<h3>检查 MFAST（批量审核）</h3>
<ul>
  <li>真实数据扫描后后台自动体检；主表「体检」列给稳/可疑/不可信。</li>
  <li>「只看可疑」+「下一可疑」逐条过；右侧「稳定性」页给结论、生产窗星标和换窗散布。</li>
  <li>「目标函数」页只在切过去时才算 EV 面，避免拖慢日常检查。</li>
</ul>

<h3>快捷键</h3>
<table cellpadding="4">
<tr><td><code>Space</code></td><td>测量当前窗</td></tr>
<tr><td><code>← / →</code></td><td>上一条 / 下一条记录（标注模式微调点）</td></tr>
<tr><td><code>N</code></td><td>下一条未判定</td></tr>
<tr><td><code>1 / P</code></td><td>合格</td></tr>
<tr><td><code>2</code></td><td>不合格</td></tr>
<tr><td><code>3 / U</code></td><td>待复核</td></tr>
<tr><td><code>4</code></td><td>半周期跳跃（波峰与波谷对齐）</td></tr>
<tr><td><code>F</code></td><td>测量模式 = 不合格；标注模式 = 切换 A/B 点</td></tr>
<tr><td><code>W / R</code></td><td>聚焦测量窗 / 重置缩放</td></tr>
<tr><td><code>Ctrl + M</code></td><td>用 MFAST 生产链重测当前记录</td></tr>
<tr><td><code>Ctrl + Z</code></td><td>标注模式撤销</td></tr>
<tr><td><code>G</code></td><td>当前事件地图</td></tr>
<tr><td><code>?</code> / <code>F1</code></td><td>本帮助</td></tr>
</table>
<p style="color:#888">扩展：新内核放到 <code>swsstudio/core/engines/</code> 并在 registry 注册；
新页面/动作优先做成独立 widget/mixin，别继续堆进 MainWindow。</p>
"""


def show_help_dialog(parent=None) -> None:
    dlg = QDialog(parent)
    dlg.setWindowTitle("快捷键与工作流")
    dlg.resize(760, 680)
    lay = QVBoxLayout(dlg)
    view = QTextBrowser(dlg)
    view.setOpenExternalLinks(False)
    view.setHtml(HELP_HTML)
    lay.addWidget(view, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=dlg)
    buttons.button(QDialogButtonBox.Close).setText("关闭")
    buttons.rejected.connect(dlg.reject)
    buttons.accepted.connect(dlg.accept)
    lay.addWidget(buttons)
    dlg.setAttribute(Qt.WA_DeleteOnClose, True)
    _HELP_DIALOGS.append(dlg)

    def _forget(*_args):
        if dlg in _HELP_DIALOGS:
            _HELP_DIALOGS.remove(dlg)

    dlg.destroyed.connect(_forget)
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()


__all__ = ["show_help_dialog", "HELP_HTML"]
