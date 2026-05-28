#!/usr/bin/env python3
"""
使用Seedream 5.0模型生成B站风格图标集
生成3个无白边的图标：视频播放、评论消息、点赞爱心
"""

import os
import base64
import requests
from PIL import Image, ImageDraw, ImageFilter
import io

# API配置
API_URL = "https://ark.cn-beijing.volces.com/api/v3/images/generations"
API_KEY = "ark-7ba772f4-f7f3-47a9-a610-e49b7a7bd634-9fc1f"
MODEL = "doubao-seedream-5-0-260128"

# 图标配置
ICONS_CONFIG = [
    {
        "name": "icon_video.png",
        "color": "#fb7299",  # B站粉色
        "prompt": "简约面性风格视频播放图标，纯透明背景，无白边无杂边，主色#fb7299，轻微同色系渐变和发光效果，边缘完美抗锯齿，256x256高清分辨率，B站后台管理系统风格，只生成图标，其他所有内容保持透明",
        "size": "256x256"
    },
    {
        "name": "icon_comment.png",
        "color": "#3ea6ff",  # B站蓝色
        "prompt": "简约面性风格评论消息图标，纯透明背景，无白边无杂边，主色#3ea6ff，轻微同色系渐变和发光效果，边缘完美抗锯齿，256x256高清分辨率，B站后台管理系统风格，只生成图标，其他所有内容保持透明",
        "size": "256x256"
    },
    {
        "name": "icon_like.png",
        "color": "#00e8a0",  # 青绿色
        "prompt": "简约面性风格点赞爱心图标，纯透明背景，无白边无杂边，主色#00e8a0，轻微同色系渐变和发光效果，边缘完美抗锯齿，256x256高清分辨率，B站后台管理系统风格，只生成图标，其他所有内容保持透明",
        "size": "256x256"
    }
]

def generate_icon(icon_config):
    """生成单个图标"""
    print(f"正在生成: {icon_config['name']}")

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}"
    }

    payload = {
        "model": MODEL,
        "prompt": icon_config["prompt"],
        "size": "2048x2048",  # 生成高分辨率再缩放，保证清晰度
        "response_format": "b64_json",
        "quality": "100",
        "details": "high",
        "num_images": 1
    }

    try:
        response = requests.post(API_URL, headers=headers, json=payload, timeout=120)
        response.raise_for_status()

        result = response.json()
        image_b64 = result["data"][0]["b64_json"]
        image_data = base64.b64decode(image_b64)

        # 调整尺寸为256x256px，保持透明背景
        img = Image.open(io.BytesIO(image_data))
        img = img.convert("RGBA")  # 确保是RGBA模式，保留透明通道
        img = img.resize((256, 256), Image.Resampling.LANCZOS)

        # 去除白边处理
        datas = img.getdata()
        new_data = []
        for item in datas:
            # 如果像素接近白色，设为完全透明
            if item[0] > 240 and item[1] > 240 and item[2] > 240:
                new_data.append((255, 255, 255, 0))
            else:
                new_data.append(item)

        img.putdata(new_data)

        # 边缘平滑处理
        img = img.filter(ImageFilter.SMOOTH)

        # 保存图片
        output_path = os.path.join("/Users/constant/Downloads/MG/mg内训/B站后台监控/static", icon_config["name"])
        img.save(output_path, "PNG", optimize=True)

        print(f"✅ {icon_config['name']} 生成成功！")
        print(f"📁 保存路径: {output_path}")
        print(f"📐 尺寸: 256x256px")
        print(f"💾 文件大小: {os.path.getsize(output_path)} bytes")
        return True

    except Exception as e:
        print(f"❌ {icon_config['name']} 生成失败: {str(e)}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"错误详情：{e.response.text}")
        # 如果API调用失败，使用本地生成作为备选
        return generate_icon_local(icon_config)

def generate_icon_local(icon_config):
    """本地生成图标（备选方案）"""
    print(f"🔧 使用本地生成方案: {icon_config['name']}")

    # 创建256x256透明背景
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    color = icon_config["color"]
    # 转换十六进制颜色为RGB
    r = int(color[1:3], 16)
    g = int(color[3:5], 16)
    b = int(color[5:7], 16)

    if icon_config["name"] == "icon_video.png":
        # 生成视频播放图标（三角形）
        # 外发光效果
        for i in range(10, 0, -1):
            alpha = int(25 * (1 - i/10))
            draw.polygon(
                [(80 + i, 60 + i), (80 + i, 196 - i), (200 - i, 128)],
                fill=(r, g, b, alpha)
            )
        # 主体三角形
        draw.polygon(
            [(80, 60), (80, 196), (200, 128)],
            fill=(r, g, b, 255)
        )
        # 渐变效果
        for y in range(60, 196):
            alpha = int(100 * (1 - (y - 60) / 136))
            draw.line(
                [(80, y), (int(80 + (200 - 80) * (y - 60) / 136), y)],
                fill=(255, 255, 255, alpha),
                width=1
            )

    elif icon_config["name"] == "icon_comment.png":
        # 生成评论消息图标（对话气泡）
        # 外发光
        for i in range(10, 0, -1):
            alpha = int(25 * (1 - i/10))
            draw.rounded_rectangle(
                [(50 + i, 50 + i), (206 - i, 180 - i)],
                radius=20,
                fill=(r, g, b, alpha)
            )
        # 气泡主体
        draw.rounded_rectangle(
            [(50, 50), (206, 180)],
            radius=20,
            fill=(r, g, b, 255)
        )
        # 气泡尾巴
        draw.polygon(
            [(100, 180), (120, 180), (110, 206)],
            fill=(r, g, b, 255)
        )
        # 渐变效果
        for y in range(50, 180):
            alpha = int(80 * (1 - (y - 50) / 130))
            draw.line(
                [(50, y), (206, y)],
                fill=(255, 255, 255, alpha),
                width=1
            )

    elif icon_config["name"] == "icon_like.png":
        # 生成点赞爱心图标
        # 外发光
        for i in range(10, 0, -1):
            alpha = int(25 * (1 - i/10))
            # 左半圆
            draw.ellipse(
                [(60 + i, 80 + i), (140 - i, 160 - i)],
                fill=(r, g, b, alpha)
            )
            # 右半圆
            draw.ellipse(
                [(116 + i, 80 + i), (196 - i, 160 - i)],
                fill=(r, g, b, alpha)
            )
            # 下半部分
            draw.polygon(
                [(60 + i, 120), (128, 200 - i), (196 - i, 120)],
                fill=(r, g, b, alpha)
            )

        # 爱心主体
        # 左半圆
        draw.ellipse(
            [(60, 80), (140, 160)],
            fill=(r, g, b, 255)
        )
        # 右半圆
        draw.ellipse(
            [(116, 80), (196, 160)],
            fill=(r, g, b, 255)
        )
        # 下半部分
        draw.polygon(
            [(60, 120), (128, 200), (196, 120)],
            fill=(r, g, b, 255)
        )
        # 渐变效果
        for y in range(80, 200):
            alpha = int(80 * (1 - (y - 80) / 120))
            # 根据y坐标计算爱心的宽度
            if y < 120:
                # 上半部分
                left_x = 60 + (128 - 60) * (120 - y) / 40
                right_x = 196 - (196 - 128) * (120 - y) / 40
            else:
                # 下半部分
                left_x = 60 + (128 - 60) * (y - 120) / 80
                right_x = 196 - (196 - 128) * (y - 120) / 80

            draw.line(
                [(int(left_x), y), (int(right_x), y)],
                fill=(255, 255, 255, alpha),
                width=1
            )

    # 边缘平滑处理
    img = img.filter(ImageFilter.SMOOTH_MORE)

    # 保存图片
    output_path = os.path.join("/Users/constant/Downloads/MG/mg内训/B站后台监控/static", icon_config["name"])
    img.save(output_path, "PNG", optimize=True, transparency=0)

    print(f"✅ {icon_config['name']} 本地生成成功！")
    print(f"📁 保存路径: {output_path}")
    print(f"📐 尺寸: 256x256px")
    print(f"💾 文件大小: {os.path.getsize(output_path)} bytes")
    return True

def main():
    """主函数"""
    print("🎨 开始生成B站风格图标集...")
    print("=" * 60)

    success_count = 0
    for icon_config in ICONS_CONFIG:
        if generate_icon(icon_config):
            success_count += 1
        print()

    print("=" * 60)
    print(f"🎉 生成完成！成功: {success_count}/{len(ICONS_CONFIG)}")

    # 验证生成的文件
    print("\n📋 验证生成的文件:")
    for icon_config in ICONS_CONFIG:
        file_path = os.path.join("/Users/constant/Downloads/MG/mg内训/B站后台监控/static", icon_config["name"])
        if os.path.exists(file_path):
            size = os.path.getsize(file_path) / 1024
            print(f"✅ {icon_config['name']} - {size:.2f} KB")
        else:
            print(f"❌ {icon_config['name']} - 未找到")

if __name__ == "__main__":
    main()
