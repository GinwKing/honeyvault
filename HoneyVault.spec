# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（单文件 exe）。

    python -m PyInstaller --noconfirm HoneyVault.spec

要点说明：
1. data/ 下的语料和预训练模型必须一起打进去——否则 exe 首次启动要现场训练
   马尔可夫模型，界面会卡好几秒，而且临时目录写不进去。
2. uvicorn 的路由（loops / protocols / lifespan）全是运行时字符串导入的，
   PyInstaller 静态分析看不到，必须显式声明，否则内嵌服务端起不来。
3. console=False：双击不弹黑框。代价是没有 stdout，所以 run_client.py 里
   额外接了日志和崩溃弹窗。
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH)
APP_NAME = "HoneyVault"

datas = [(str(ROOT / "data" / "corpus.txt"), "data")]
for model in sorted((ROOT / "data" / "models").glob("model_*.json")):
    datas.append((str(model), "data/models"))
# 窗口标题栏 / 任务栏图标用逐尺寸绘制的那几张 PNG（16/24/32/…/256）。
# 只打 logo_*.png，不整目录拷：icon.ico 已经是 exe 自身的图标资源，不必再进 _MEIPASS。
for png in sorted((ROOT / "assets").glob("logo_*.png")):
    datas.append((str(png), "assets"))
# 复选框勾选态由 QSS 的 image:url() 引用这张图，缺了会退化成实心方块
for png in sorted((ROOT / "assets").glob("check_*.png")):
    datas.append((str(png), "assets"))

hiddenimports = [
    "honeyvault.server.app",
    "anyio._backends._asyncio",
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
] + collect_submodules("uvicorn")

# 只用到 QtCore / QtGui / QtWidgets / QtSvg（QtSvg 用于渲染线性图标），其余排掉省体积
excludes = [
    "tkinter", "lib2to3",
    "numpy", "pandas", "matplotlib", "scipy", "PIL",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickControls2", "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DAnimation",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtSerialPort",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "PySide6.QtSvgWidgets",
    "PySide6.QtXml", "PySide6.QtConcurrent", "PySide6.QtDBus", "PySide6.QtUiTools",
]

a = Analysis(
    [str(ROOT / "run_client.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,            # UPX 压缩会破坏 Qt 的 DLL，务必关掉
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "icon.ico"),
)
