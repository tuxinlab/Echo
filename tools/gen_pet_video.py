"""桌宠动作视频一条龙: 宠物照片 → VLM 分析生成提示词 → 清影图生视频 → 下载 mp4

用 config.yaml 里已配置的 GLM api_key:
  - 第一步用配置的视觉模型(glm-5.3-flash 等)分析照片, 生成"身份锁定"提示词
  - 第二步调智谱清影 CogVideoX 图生视频 API(注意: 视频生成按条计费,
    走标准端点 open.bigmodel.cn/api/paas/v4, 与 coding 端点不同)

用法(项目根目录):
  python tools/gen_pet_video.py --photo 我的猫.png --action idle
  python tools/gen_pet_video.py --photo 我的猫.png --action click --quality speed
  # 生成后接着做精灵表:
  python tools/make_pet_sheet.py --action idle=pet_gen/idle.mp4 --out spritesheet.webp --meta pet.json
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from echo.config import load_config  # noqa: E402

STD_BASE = "https://open.bigmodel.cn/api/paas/v4"  # 清影 API 在标准端点, 非 coding 端点

# 各动作的视频提示词模板: {desc} 为 VLM 提取的外观描述
ACTION_PROMPTS = {
    "idle": "原地轻微呼吸起伏, 偶尔眨眼, 尾巴轻轻摇摆, 无缝循环动作",
    "click": "开心地歪头, 尾巴快速摇摆几下, 然后回到原来的姿势",
    "drag": "身体微微拉伸晃动, 四肢悬空轻轻摆动",
    "sleep": "慢慢趴下闭眼睡觉, 只有呼吸起伏",
}
FIXED = ("全程固定镜头, 固定机位原地拍摄, 禁止推拉摇移、变焦、镜头晃动、画面缩放, "
         "角色全身完整不出画, 动作轻微幅度小, 首尾帧衔接自然可无缝循环, "
         "纯白背景, 无阴影无文字无水印, 保持毛色五官外形完全不变, 2-4秒短动作")


def vlm_prompt(cfg, photo: Path, action: str, api_base: str, api_key: str) -> str:
    """用配置的视觉模型分析照片, 输出身份锁定的视频提示词."""
    b64 = base64.b64encode(photo.read_bytes()).decode()
    mime = "image/png" if photo.suffix.lower() == ".png" else "image/jpeg"
    body = {
        "model": cfg.llm.vision_model or cfg.llm.model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url",
                 "image_url": {"url": f"data:{mime};base64,{b64}"}},
                {"type": "text",
                 "text": "用一句话描述这只动物的品种、毛色、五官特征和当前姿态, "
                         "40字以内, 直接输出描述, 不要任何前缀。"},
            ],
        }],
        "temperature": 0.3,
    }
    r = httpx.post(f"{api_base}/chat/completions", json=body,
                   headers={"Authorization": f"Bearer {api_key}"}, timeout=60)
    r.raise_for_status()
    desc = (r.json()["choices"][0]["message"]["content"] or "").strip()
    if "：" in desc:  # 模型偶尔带"这是XX："前缀, 只留描述本体
        desc = desc.split("：", 1)[1].strip()
    print(f"[VLM] 外观描述: {desc}")
    return f"参考图中的{desc}, {ACTION_PROMPTS.get(action, ACTION_PROMPTS['idle'])}, {FIXED}"


def gen_video(api_key: str, prompt: str, photo: Path, model: str,
              quality: str, out: Path) -> None:
    """清影图生视频: 提交任务 → 轮询 → 下载 mp4."""
    b64 = base64.b64encode(photo.read_bytes()).decode()
    mime = "image/png" if photo.suffix.lower() == ".png" else "image/jpeg"
    body = {
        "model": model,
        "prompt": prompt,
        "image_url": f"data:{mime};base64,{b64}",
        "quality": quality,
        "with_audio": False,
        "size": "1080x1080",
        "fps": 30,
    }
    r = httpx.post(f"{STD_BASE}/videos/generations", json=body,
                   headers={"Authorization": f"Bearer {api_key}"}, timeout=60)
    if r.status_code != 200:
        sys.exit(f"[错误] 视频任务提交失败 HTTP {r.status_code}: {r.text[:300]}\n"
                 f"  (提示: 视频生成走标准端点按条计费, coding 套餐 key 若无视频权限会在此报错)")
    task_id = r.json()["id"]
    print(f"[视频] 任务已提交: {task_id} (模型 {model}/{quality}), 轮询中…")

    deadline = time.time() + 600
    while time.time() < deadline:
        time.sleep(6)
        p = httpx.get(f"{STD_BASE}/async-result/{task_id}",
                      headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
        data = p.json()
        status = data.get("task_status", "")
        if status == "SUCCESS":
            url = data["video_result"][0]["url"]
            out.parent.mkdir(parents=True, exist_ok=True)
            with httpx.stream("GET", url, timeout=120) as v, open(out, "wb") as f:
                for chunk in v.iter_bytes():
                    f.write(chunk)
            print(f"✓ 视频已下载: {out} ({out.stat().st_size // 1024} KB)")
            return
        if status in ("FAIL", "FAILED"):
            sys.exit(f"[错误] 视频生成失败: {json.dumps(data, ensure_ascii=False)[:300]}")
        print("  …处理中")
    sys.exit("[错误] 轮询超时(10分钟), 可稍后用任务 id 手动查询")


def main() -> None:
    ap = argparse.ArgumentParser(description="宠物照片 → 动作视频(清影 API, 一条龙)")
    ap.add_argument("--photo", required=True, help="宠物照片(png/jpg)")
    ap.add_argument("--action", default="idle", choices=list(ACTION_PROMPTS),
                    help="动作: idle 待机 / click 互动 / drag 拖拽 / sleep 睡觉")
    ap.add_argument("--out", default="", help="输出 mp4 路径, 默认 pet_gen/<action>.mp4")
    ap.add_argument("--model", default="cogvideox-3", help="清影模型")
    ap.add_argument("--quality", default="speed", choices=["speed", "quality"],
                    help="speed 快且便宜, quality 更细腻(更贵)")
    ap.add_argument("--config", default="config.yaml", help="Echo 配置(取 api_key/视觉模型)")
    ap.add_argument("--api-key", default="", help="覆盖 config 里的 api_key")
    args = ap.parse_args()

    photo = Path(args.photo)
    if not photo.exists():
        sys.exit(f"[错误] 照片不存在: {photo}")
    cfg = load_config(args.config)
    api_key = args.api_key or cfg.llm.api_key
    if not api_key:
        sys.exit("[错误] config.yaml 未配置 llm.api_key")

    print(f"[1/3] VLM({cfg.llm.vision_model or cfg.llm.model}) 分析照片…")
    prompt = vlm_prompt(cfg, photo, args.action, cfg.llm.base_url, api_key)
    print(f"[2/3] 生成提示词: {prompt}")
    out = Path(args.out) if args.out else Path("pet_gen") / f"{args.action}.mp4"
    print(f"[3/3] 清影生成 {args.action} 动作视频…")
    gen_video(api_key, prompt, photo, args.model, args.quality, out)
    print(f"\n下一步 → 精灵表(可多次生成不同 action 后合并):\n"
          f"  python tools/make_pet_sheet.py --action {args.action}={out} "
          f"--out spritesheet.webp --meta pet.json")


if __name__ == "__main__":
    main()
