#!/usr/bin/env python3
"""
生成B站风格青绿色点赞图标
使用Seedream 5.0文生图API
"""
import requests
import base64
import os
from PIL import Image
from io import BytesIO

# API配置
API_URL = "https://ark.cn-beijing.volces.com/api/v3/images/generations"
API_KEY = "ark-7ba772f4-f7f3-47a9-a610-e49b7a7bd634-9fc1f"
MODEL = "doubao-seedream-5-0-260128"

# 生成提示词 - 严格匹配用户需求
prompt = """
标准圆润大拇指点赞图标，翘起的大拇指+下方四根手指，和参考图造型完全一致，
B站二次元可爱风格，圆角光滑，没有尖锐棱角，
主色#00E8A0青绿色，带同色系柔和外发光，玻璃态通透质感，
有轻微渐变和高光增强立体感，没有多余元素，
插画风格，饱满的图标质感，不是简笔画线条，
256x256px高清，背景100%完全透明，无任何白底、白边，
完美抗锯齿，深色背景下无白色像素。
"""

# 请求参数
payload = {
    "model": MODEL,
    "prompt": prompt,
    "size": "2048x2048",  # 生成高分辨率再缩放，保证清晰度
    "response_format": "b64_json",
    "quality": "100",
    "details": "high",
    "num_images": 1
}

headers = {
    "Content-Type": "application/json",
    "Authorization": f"Bearer {API_KEY}"
}

def generate_icon():
    try:
        print("正在调用Seedream API生成点赞图标...")
        # 发送请求
        response = requests.post(API_URL, json=payload, headers=headers, timeout=120)
        print(f"响应状态码: {response.status_code}")
        response.raise_for_status()

        # 解析响应
        result = response.json()
        image_b64 = result["data"][0]["b64_json"]
        image_data = base64.b64decode(image_b64)

        # 输出路径
        output_path = "/Users/constant/Downloads/MG/mg内训/B站后台监控/static/点赞图标_文生图版.png"

        # 调整尺寸为256x256px，保持透明背景
        image = Image.open(BytesIO(image_data))
        image = image.convert("RGBA")  # 确保是RGBA模式，保留透明通道
        image = image.resize((256, 256), Image.Resampling.LANCZOS)
        image.save(output_path, "PNG", optimize=True)

        print(f"✅ 点赞图标生成成功！")
        print(f"📁 保存路径: {output_path}")
        print(f"📐 尺寸: 256x256px")
        print(f"🎨 样式: #00E8A0青绿色玻璃态点赞图标")
        print(f"💾 文件大小: {os.path.getsize(output_path)} bytes")
        return True

    except Exception as e:
        print(f"❌ 生成失败：{str(e)}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"错误详情：{e.response.text}")
        return False

if __name__ == "__main__":
    generate_icon()
