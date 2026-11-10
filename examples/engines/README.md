# 插件示例

`example_engine.py` 演示最小可用测量内核，两条路线试用：

```bash
# 1. 临时目录（推荐先这样验证）
mkdir -p ~/.config/swsstudio/engines
cp examples/engines/example_engine.py ~/.config/swsstudio/engines/
./run.sh
# 工具栏「内核」里应出现「Zero（插件示例）」；选中后按 Space 无副作用地测一条。

# 2. 环境变量（多目录，冒号分隔）
SWSSTUDIO_ENGINES_DIR="$PWD/examples/engines" ./run.sh
```

排查：

- 启动日志（`--log`）会打印 `external engine loaded: ...` 或失败原因；
- 插件导入失败只记日志、不影响主程序启动（这是刻意设计）；
- 插件文件里**不要**在 `measure()` 内首次 import scipy/obspy（Qt 线程 import 锁会崩溃，
  请放模块顶层）。

完整契约见仓库根 `docs/PLUGIN.md`。
