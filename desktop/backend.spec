# -*- mode: python ; coding: utf-8 -*-
"""Echo 后端冻结 spec: onedir 模式, 供 Tauri sidecar 随桌面壳启停.

构建(仓库根): uv run python desktop/build_backend.py
产物: desktop/src-tauri/binaries/echo-backend.exe + _internal/
     (build_backend.py 会额外复制一份带 target-triple 后缀的 exe 供 tauri externalBin 打包)

排除 mem0/qdrant: 桌面内置档用内置 local 记忆引擎即可, 用户想要 mem0
生态时走「自定义后端」自己部署 —— 工厂在导入失败时会自动回退 local。
"""
a = Analysis(
    ["../main.py"],
    pathex=[".."],
    binaries=[],
    datas=[
        ("../web", "web"),                       # 后端照常托管 web/, 手机/浏览器直连内置后端也能用
        ("../config.example.yaml", "."),         # 冷启动自举模板
    ],
    hiddenimports=[
        # 动态导入的模块静态分析扫不到, 必须点名
        "aiosqlite",                               # sqlalchemy 方言运行时才 import
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.websockets_impl",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
    ],
    excludes=[
        "mem0", "qdrant_client", "ollama",       # 记忆可选档: 内置档不背这套依赖
        "tkinter",
        # rembg 的 ML 全家桶(~230MB): 惰性 import 仍会被静态分析拉进来。
        # 内置档用色键抠图回退(avatar/sheet 管线自带), AI 抠图留给自部署档
        "rembg", "onnxruntime", "scipy", "numba", "llvmlite",
        "skimage", "pymatting", "pooch",
        "babel",                                  # 全量 locale 数据; 缺了走正则抽取回退
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="echo-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,        # 保住日志; 窗口隐藏由 Rust 侧 CREATE_NO_WINDOW 负责
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="echo-backend",
)

# onefile 单文件档: 供 NSIS 安装包作 externalBin —— 单 exe 自包含, 不存在
# "_internal 必须紧挨 exe"的布局问题(tauri resources 会带子路径前缀, 装不同侧)。
# 代价是每次启动要自解压几秒, Rust 侧就绪轮询(最长 20s)已覆盖。
onefile = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="echo-backend-onefile",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)
