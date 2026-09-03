"""内置桌宠打包: vscode-pets(MIT) 按动作拆分的 8fps GIF → Echo 多行精灵表 web/pets/<id>/.

素材来源 github.com/tonybaloney/vscode-pets (MIT License), 仅做格式重打包;
其 dog(狗)系列素材为 CC BY-ND 4.0(禁止演绎), 不收录。用法:
    python tools/build_builtin_pets.py --src /tmp/vscode-pets/media --out web/pets
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
try:  # 管线模块在新旧布局间迁移: echo/pet/sheet.py 与 echo/pet_sheet.py 都支持
    from echo.pet.sheet import extract_frames, pack  # noqa: E402
except ImportError:
    from echo.pet_sheet import extract_frames, pack  # noqa: E402

# vscode-pets GIF 动作后缀 → Echo 动作名(click 单次播放, 其余循环; pack 内约定)
ACTION_MAP = {
    "idle": "idle",
    "walk": "walk",
    "walk_fast": "run",
    "swipe": "click",
    "lie": "lie",
    "with_ball": "ball",
}
SIZE = 96  # 输出帧格尺寸(NEAREST 放大, 像素风保持锐利)

PETS = [
    ("chicken-brown", "小鸡", "chicken", "brown"),
    ("crab-red", "螃蟹", "crab", "red"),
    ("fox-red", "小狐狸", "fox", "red"),
    ("horse-brown", "小马", "horse", "brown"),
    ("panda-black", "熊猫", "panda", "black"),
    ("rubber-duck", "小黄鸭", "rubber-duck", "yellow"),
]


def union_normalize(rows: list[tuple[str, list[Image.Image]]], size: int):
    """跨全部动作联合 bbox 裁剪(各行动画同一坐标系), NEAREST 等比放大, 底部居中入方格."""
    all_frames = [f for _, fs in rows for f in fs]
    boxes = [b for b in (f.getbbox() for f in all_frames) if b]
    if not boxes:
        raise ValueError("素材帧全部为空")
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
    out = []
    for name, frames in rows:
        fixed = []
        for f in frames:
            c = (f.crop((left, top, right, bottom)) if f.getbbox()
                 else Image.new("RGBA", (right - left, bottom - top), (0, 0, 0, 0)))
            s = size / max(c.width, c.height)
            c = c.resize((max(1, round(c.width * s)), max(1, round(c.height * s))), Image.NEAREST)
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            canvas.paste(c, ((size - c.width) // 2, size - c.height), c)
            fixed.append(canvas)
        out.append((name, fixed))
    return out


def build_pet(pid: str, label: str, folder: str, color: str, src: Path, out: Path) -> dict:
    work = out / ".work" / pid
    rows = []
    for suffix, name in ACTION_MAP.items():
        gif = src / folder / f"{color}_{suffix}_8fps.gif"
        if not gif.exists():
            continue
        frames = [Image.open(p) for p in extract_frames(gif, 8, work / suffix)]
        # 不做 dedupe: 原素材的重复帧是刻意的停帧节奏, 去掉会让动作变快
        if frames:
            rows.append((name, frames))
    if not rows:
        raise ValueError(f"{pid}: 未找到任何动作素材")
    rows = union_normalize(rows, SIZE)
    sheet, meta = pack(rows, SIZE)

    dest = out / pid
    dest.mkdir(parents=True, exist_ok=True)
    sheet.save(dest / "sheet.webp", "WEBP", lossless=True, method=6)
    (dest / "pet.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    idle = rows[0][1]
    idle[len(idle) // 2].save(dest / "preview.webp", "WEBP", quality=90)
    shutil.rmtree(out / ".work", ignore_errors=True)
    kb = (dest / "sheet.webp").stat().st_size // 1024
    acts = " ".join(f"{a['name']}x{a['frames']}" for a in meta["actions"])
    print(f"  {pid} ({label}): {acts} → {kb}KB")
    return {"id": pid, "name": label, "actions": [a["name"] for a in meta["actions"]]}


def main() -> None:
    ap = argparse.ArgumentParser(description="打包内置桌宠素材")
    ap.add_argument("--src", default="/tmp/vscode-pets/media", help="vscode-pets media 目录")
    ap.add_argument("--out", default=str(ROOT / "web" / "pets"), help="输出目录")
    args = ap.parse_args()
    src, out = Path(args.src), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    index = []
    print(f"打包 {len(PETS)} 只内置宠物 ← {src}")
    for pid, label, folder, color in PETS:
        index.append(build_pet(pid, label, folder, color, src, out))
    (out / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "CREDITS.md").write_text(
        "# 内置桌宠素材来源与许可\n\n"
        "- 来源: [tonybaloney/vscode-pets](https://github.com/tonybaloney/vscode-pets)"
        " (MIT License), 感谢原作者与各素材作者\n"
        "- 本项目仅将其按动作 GIF 重打包为多行精灵表(webp), 未修改像素内容\n"
        "- dog(狗)系列素材为 CC BY-ND 4.0(禁止演绎), 依许可条款未收录\n",
        encoding="utf-8")
    print(f"完成 → {out} (index.json: {len(index)} 只)")


if __name__ == "__main__":
    main()
