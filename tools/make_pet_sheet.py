"""桌宠精灵表制作 CLI: 豆包/即梦/Kling 生成的宠物动作视频 → spritesheet + pet.json

多动作示例(单动作去掉一个 --action 即可):
  python tools/make_pet_sheet.py --action idle=idle.mp4 --action click=click.mp4 \
      --out spritesheet.webp --meta pet.json --size 192 --fps 8 --bg auto

输入源支持: mp4 等视频(需 ffmpeg 在 PATH)、.gif、帧图片目录。
抠背景: --bg rembg(需 pip install rembg, 宠物毛发最佳) | white | magenta | none
       auto = 有 rembg 用 rembg, 否则不抠(适合本来就透明的素材)。
生成后: 主窗口设置页 → 桌宠模式 → 动态形象 → 上传图集 + 导入 pet.json。
动作名约定: idle(必需, 循环)、click(单次互动)、drag(拖拽中循环), 其余名循环播放。
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from echo.pet import sheet as pet_sheet  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="宠物动作视频 → 桌宠精灵表 + pet.json")
    ap.add_argument("--action", action="append", required=True,
                    help="动作=素材, 可多次: --action idle=idle.mp4 --action click=click.gif")
    ap.add_argument("--out", default="spritesheet.webp", help="输出图集路径")
    ap.add_argument("--meta", default="pet.json", help="输出元数据路径")
    ap.add_argument("--size", type=int, default=192, help="单帧边长(正方形)")
    ap.add_argument("--fps", type=int, default=8, help="抽帧/默认播放帧率")
    ap.add_argument("--max-frames", type=int, default=32, help="每动作最多保留帧数(均匀抽样)")
    ap.add_argument("--bg", default="auto", choices=["auto", "rembg", "white", "magenta", "none"],
                    help="抠背景: auto=尽量 rembg, 否则不抠")
    args = ap.parse_args()

    actions: list[tuple[str, Path]] = []
    for spec in args.action:
        name, _, src = spec.partition("=")
        p = Path(src)
        if not p.exists():
            sys.exit(f"[错误] 素材不存在: {p}")
        actions.append((name or "idle", p))

    with tempfile.TemporaryDirectory() as td:
        rows = []
        for name, src in actions:
            print(f"[{name}] 处理: {src} (bg={args.bg})")
            try:
                frames = pet_sheet.extract_frames(src, args.fps, Path(td) / f"act_{name}")
                imgs = [pet_sheet.remove_bg(Image.open(p), pet_sheet.resolve_bg(args.bg))
                        for p in frames]
                imgs = pet_sheet.cap_frames(imgs, args.max_frames)
                imgs = pet_sheet.normalize(imgs, args.size)
                imgs = pet_sheet.dedupe(imgs) or imgs
            except pet_sheet.PipelineError as e:
                sys.exit(f"[错误] {e}")
            print(f"  {len(frames)} 帧 → 保留 {len(imgs)} 帧")
            rows.append((name, imgs))

    sheet, meta = pet_sheet.pack(rows, args.size)
    sheet.save(args.out, "WEBP", lossless=True)
    Path(args.meta).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n✓ {args.out} ({sheet.width}x{sheet.height}) + {args.meta}")
    print("  下一步: 主窗口设置页 → 桌宠模式 → 动态形象 → 上传图集 + 导入 pet.json")


if __name__ == "__main__":
    from PIL import Image
    main()
