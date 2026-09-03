"""生成 Echo 应用图标源图 (1024x1024): 深色圆角底 + 蓝/紫气泡."""
from PIL import Image, ImageDraw

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 深色圆角底
d.rounded_rectangle([0, 0, S, S], radius=220, fill=(15, 17, 21, 255))


def bubble(cx, cy, r, c1, c2, steps=60):
    """径向渐变气泡: 中心亮 → 边缘深."""
    for i in range(steps, 0, -1):
        t = i / steps
        col = tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))
        d.ellipse([cx - r * t, cy - r * t, cx + r * t, cy + r * t], fill=col)


# 主气泡 (蓝) + 副气泡 (紫)
bubble(430, 470, 300, (122, 162, 247, 255), (52, 80, 160, 255))
bubble(720, 700, 170, (157, 124, 216, 255), (74, 52, 120, 255))
bubble(760, 300, 90, (200, 210, 255, 255), (110, 130, 210, 255))

# 高光
d.ellipse([300, 260, 420, 360], fill=(240, 246, 255, 200))

img.save("icon-source.png")
print("icon-source.png 生成完成", img.size)
