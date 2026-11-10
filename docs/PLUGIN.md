# 编写一个 SWS Studio 测量内核（插件）

内核 = 一个 `Engine` 子类，输入一条三分量波形 + 窗 + 频带，输出 `list[Measurement]`。

## 最小示例

把下面保存为 `~/.config/swsstudio/engines/my_engine.py`（或 `$SWSSTUDIO_ENGINES_DIR/my_engine.py`）：

```python
import numpy as np
from swsstudio.core.engines.base import Engine, MeasureRequest
from swsstudio.core.models import Measurement

class ZeroEngine(Engine):
    id = "zero_demo"
    name = "插件示例（恒零）"
    version = "0.1"
    kind = "测量内核"
    capabilities = ("manual_window",)

    def measure(self, req: MeasureRequest) -> list[Measurement]:
        req.report(0.2, "示例内核")
        return [Measurement(engine=self.id, variant="demo", mode="window",
                            status="ok", phi_deg=0.0, dt_s=0.0,
                            window=req.window, band=req.band,
                            artifacts={"t": np.arange(10.0),
                                       "fast": np.zeros(10), "slow": np.zeros(10)})]

ENGINES = [ZeroEngine]
```

启动 GUI 后「内核」下拉框会自动出现「插件示例（恒零）」，无需改主代码。

## 约定

- `id` 全局唯一；`name` 给用户看；`capabilities` 是自由标签（如 `auto`/`surface`/`multi_row`）。
- `measure()` **绝不抛异常**：失败返回 `status="error"` 的 Measurement，`note` 写原因。
- 状态枚举：`ok` / `null` / `no_measure` / `error` / `timeout`（`核心 models.DECISION_*` 是判定，不是测量状态）。
- φ 自正北顺时针、折到 `[0,180)`；δt 单位秒。
- 用 `req.report(fraction, message)` 报进度（0–1），`req.is_cancelled()` 检查取消。
- 可视化数据放 `artifacts`：`t`、`e/n`（滤波后）、`e_raw/n_raw`（原始）、`fast/slow/slow_aligned`、
  `e_rec/n_rec`（校正后重建）、`surface/phis/lag_s`（EV 类目标函数面）。缺失的按需忽略。
- 不要在 worker 线程里首次 `import scipy`/`obspy`（PySide6 下会触发 import 死锁）；在模块顶层 import。
- 依赖外部程序时：用 `self.config` 里的路径（`mfast_bin` 等）或环境变量，不要硬编码；
  调用前用 `available()` 自检可执行文件，并在临时目录里工作（**绝不原地改输入 SAC**）。
