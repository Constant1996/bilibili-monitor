#!/usr/bin/env python3
"""
生成BiliPulse专属logo插画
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
BiliPulse专属logo，融合B站小电视+脉冲波形元素，
B站二次元可爱圆润风格，无尖锐棱角，
赛博玻璃态质感，通透有高光，边缘带粉色外发光，
主色#FB7299B站粉，搭配同色系渐变，少量蓝色点缀，
体现监控、脉冲、实时数据的含义，
插画风格，饱满的图标质感，不是简笔画线条，
256x256px高清，背景100%完全透明，无任何白底、白边，
完美抗锯齿，深色背景下无白色像素，
风格和B站官方图标完全统一。
"""

# 请求参数
payload = {
    "model": MODEL,
    "prompt": prompt,
    "size": "2048x2048",  # 生成高分辨率再缩放，保证清晰度
    "response_format": "b64_json",
    "quality": "100",
    "details": "ultra",
    "num_images": 1
}

headers = {
    "Content-Type": "application/json",
    "Authorization": f"Bearer {API_KEY}"
}

def generate_logo():
    try:
        print("正在调用Seedream API生成BiliPulse logo...")
        # 发送请求
        response = requests.post(API_URL, json=payload, headers=headers, timeout=120)
        print(f"响应状态码: {response.status_code}")
        response.raise_for_status()

        # 解析响应
        result = response.json()
        image_b64 = result["data"][0]["b64_json"]
        image_data = base64.b64decode(image_b64)

        # 输出路径
        output_path = "/Users/constant/Downloads/MG/mg内训/B站后台监控/static/icon_bilipulse_logo.png"

        # 调整尺寸为256x256px，保持透明背景
        image = Image.open(BytesIO(image_data))
        image = image.convert("RGBA")  # 确保是RGBA模式，保留透明通道
        image = image.resize((256, 256), Image.Resampling.LANCZOS)
        image.save(output_path, "PNG", optimize=True)

        print(f"✅ BiliPulse logo生成成功！")
        print(f"📁 保存路径: {output_path}")
        print(f"📐 尺寸: 256x256px")
        print(f"🎨 样式: #FB7299粉色玻璃态B站小电视+脉冲logo")
        print(f"💾 文件大小: {os.path.getsize(output_path)} bytes")
        return True

    except Exception as e:
        print(f"❌ 生成失败：{str(e)}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"错误详情：{e.response.text}")
        return False

if __name__ == "__main__":
    generate_logo()
