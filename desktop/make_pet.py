"""生成桌宠默认形象: 透明背景 512x512 气泡小生物(眼睛/微笑/腮红/高光)."""
from PIL import Image, ImageDraw

S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)


def grad_bubble(cx, cy, r, c1, c2, steps=64):
    """径向渐变气泡: 中心亮→边缘深, 带柔和描边."""
    for i in range(steps, 0, -1):
        t = i / steps
        col = (int(c1[0] + (c2[0] - c1[0]) * t),
               int(c1[1] + (c2[1] - c1[1]) * t),
               int(c1[2] + (c2[2] - c1[2]) * t), 255)
        d.ellipse([cx - r * t, cy - r * t, cx + r * t, cy + r * t], fill=col)
    # 柔和描边
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(70, 100, 190, 120), width=4)


# 身体: 蓝紫渐变气泡, 略扁圆像一小团云
grad_bubble(256, 290, 200, (140, 175, 250, 255), (74, 96, 175, 255))
d.ellipse([70, 250, 442, 400], fill=(140, 175, 250, 255))  # 下盘加宽

# 高光
d.ellipse([150, 160, 230, 215], fill=(240, 246, 255, 210))

# 眼睛: 白底 + 深瞳 + 高光点
for ex in (196, 316):
    d.ellipse([ex - 26, 250, ex + 26, 310], fill=(255, 255, 255, 255))
    d.ellipse([ex - 13, 268, ex + 13, 306], fill=(35, 42, 60, 255))
    d.ellipse([ex - 5, 274, ex + 4, 286], fill=(255, 255, 255, 255))

# 微笑: 圆弧
d.arc([216, 300, 296, 372], start=15, end=165, fill=(35, 42, 60, 255), width=7)

# 腮红
d.ellipse([140, 320, 184, 348], fill=(247, 150, 168, 110))
d.ellipse([330, 320, 374, 348], fill=(247, 150, 168, 110))

# 头顶呆毛
d.line([256, 96, 244, 140], fill=(120, 150, 230, 255), width=10)
d.line([256, 96, 274, 136], fill=(120, 150, 230, 255), width=10)

import os
os.makedirs("../web/assets", exist_ok=True)
img.save("../web/assets/pet-default.png")
print("pet-default.png", img.size)
