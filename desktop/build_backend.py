"""构建后端 sidecar: PyInstaller onedir → src-tauri/binaries/, 供桌面壳随启停拉起.

用法(仓库根): uv run python desktop/build_backend.py
产物:
  desktop/src-tauri/binaries/echo-backend.exe                              ← Rust dev 查找名
  desktop/src-tauri/binaries/echo-backend-x86_64-pc-windows-msvc.exe       ← tauri externalBin 打包名
  desktop/src-tauri/binaries/_internal/                                    ← PyInstaller 运行时(两者共用)
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent          # desktop/
ROOT = HERE.parent                              # 仓库根
BIN = HERE / "src-tauri" / "binaries"
TRIPLE = "x86_64-pc-windows-msvc"               # Windows MSVC 目标三元组(tauri build 约定)


def main() -> None:
    # GitHub 托管 Windows 机的 stdout 是 cp1252, 中文日志会直接 UnicodeEncodeError
    # (首次 tag 构建 T50 时已踩坑); 与 main.py 入口自动切 UTF-8 同思路, 构建工具自己强制
    import io

    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if sys.platform != "win32":
        raise SystemExit("当前只支持 Windows 构建(其余平台待 CI 扩展)")
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--distpath", str(HERE / "dist"),
        "--workpath", str(HERE / "build"),
        str(HERE / "backend.spec"),
    ]
    print("[build-backend]", " ".join(cmd))
    subprocess.run(cmd, check=True, cwd=ROOT)

    src = HERE / "dist" / "echo-backend"
    if not (src / "echo-backend.exe").exists():
        raise SystemExit("PyInstaller 产物缺失: dist/echo-backend/echo-backend.exe")
    onefile = HERE / "dist" / "echo-backend-onefile.exe"
    if not onefile.exists():
        raise SystemExit("PyInstaller 产物缺失: dist/echo-backend-onefile.exe")

    BIN.mkdir(parents=True, exist_ok=True)
    # 1) onedir: Rust dev 查找名(启动快, 改代码迭代用); _internal 必须与 exe 同目录
    shutil.copy2(src / "echo-backend.exe", BIN / "echo-backend.exe")
    dst_internal = BIN / "_internal"
    if dst_internal.exists():
        shutil.rmtree(dst_internal)
    shutil.copytree(src / "_internal", dst_internal)
    # 2) onefile: NSIS 安装包的 externalBin(单 exe 自包含, 规避 resources 布局错位)
    shutil.copy2(onefile, BIN / f"echo-backend-{TRIPLE}.exe")
    total = (sum(f.stat().st_size for f in dst_internal.rglob("*"))
             + (src / "echo-backend.exe").stat().st_size + onefile.stat().st_size)
    print(f"[build-backend] 完成 → {BIN} (共 ~{total / 1_048_576:.0f} MB)")


if __name__ == "__main__":
    main()
