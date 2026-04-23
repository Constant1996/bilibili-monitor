"""生成 PWA 图标（纯色占位符图标，后续可替换为自定义图标）"""
from PIL import Image, ImageDraw

def create_icon(size, path):
    img = Image.new('RGBA', (size, size), (10, 10, 10, 255))
    draw = ImageDraw.Draw(img)
    # 画一个简单的 "B" 字母图标
    margin = size // 6
    draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=size // 8,
        fill=(0, 255, 156, 255),
    )
    # 内部深色方块
    inner = margin + size // 10
    draw.rounded_rectangle(
        [inner, inner, size - inner, size - inner],
        radius=size // 12,
        fill=(10, 10, 10, 255),
    )
    # 中间字母
    font_size = size // 3
    try:
        from PIL import ImageFont
        font = ImageFont.truetype("/System/Library/Fonts/Monaco.ttf", font_size)
    except Exception:
        font = ImageFont.load_default()
    text = "B"
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (size - tw) // 2
    y = (size - th) // 2 - bbox[1]
    draw.text((x, y), text, fill=(0, 255, 156, 255), font=font)
    img.save(path)
    print(f"Created {path} ({size}x{size})")

if __name__ == "__main__":
    create_icon(192, "static/icons/icon-192.png")
    create_icon(512, "static/icons/icon-512.png")
