"""绘制程序自己的书本图标（构建资源，不依赖外部图片）。"""
from pathlib import Path
from PIL import Image, ImageDraw

image = Image.new("RGBA", (256, 256))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((8, 8, 248, 248), radius=52, fill="#2563eb")
draw.polygon([(43, 65), (119, 79), (119, 202), (43, 188)], fill="#ffffff")
draw.polygon([(137, 79), (213, 65), (213, 188), (137, 202)], fill="#dbeafe")
for offset in (0, 26, 52):
    draw.line([(58, 97 + offset), (104, 105 + offset)], fill="#93b4ed", width=7)
    draw.line([(152, 105 + offset), (198, 97 + offset)], fill="#93b4ed", width=7)
target = Path(__file__).resolve().parents[1] / "packaging" / "app.ico"
image.save(target, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
print(target)
