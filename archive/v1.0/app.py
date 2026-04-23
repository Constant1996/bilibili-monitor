"""
只读版 Bilibili 评论查看 Web App - 后端服务
架构：后端低频抓取 + 本地缓存，前端只读展示
"""

import json
import os
import time
import logging
from datetime import datetime
from contextlib import asynccontextmanager

import requests
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from apscheduler.schedulers.background import BackgroundScheduler

# ============ 日志配置 ============
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("bili-monitor")

# ============ B站 Cookie 配置 ============
# 【重要】请将下面的占位符替换为你自己的 B站 Cookie 值
# 获取方式：电脑浏览器登录 bilibili.com → F12 开发者工具 → Network →
# 随便点一个请求 → Headers → Cookie，全部复制过来
BILIBILI_COOKIE = "SESSDATA=c8aa4fa7%2C1792383375%2C0f8cc%2A41CjAJ9T_oiQ_FY7s2dRMFa30w_-FTiABO3wHm0oM02t5HeJThjhRO8K1nUdgGOJOd3hoSVnhMUnF5d1pMWUlMN2dsZG1XcmdLY1Njc2ZGa2EwR1ZiMnE5SXN4clg1T1NZQTdLNldtcV9pZ2p4TlpSQndRNl8zbHhYamwzdk95QzVWWTFMM0tiamJ3IIEC; bili_jct=a3a113bbe9d76d5e9b619264fbe08c33; DedeUserID=155570010; DedeUserID__ckMd5=2a8e9218bbf1480e; buvid3=55C8927C-D6D6-F272-F014-C8EB3ADBEDEB80951infoc; buvid4=7410AE03-CC8E-8CEA-CB70-8F9407311E7754076-025031315-BBrUpxNjX2Im755xtxJcLQ%3D%3D; buvid_fp=19496ef332e76cd41b1a374d4ff37b1c; sid=ea6tcwq1; b_nut=1773566080; LIVE_BUVID=AUTO5517481431903724; bili_ticket=eyJhbGciOiJIUzI1NiIsImtpZCI6InMwMyIsInR5cCI6IkpXVCJ9.eyJleHAiOjE3NzcwOTA1NzQsImlhdCI6MTc3NjgzMTMxNCwicGx0IjotMX0.zCXFlY1uGAsJdoVzqFbzAAXHKY3bXcjC-s8WlCNxGlk; CURRENT_FNVAL=4048; CURRENT_QUALITY=80; PVID=1; _uuid=2CA1010462-C3D8-E10F3-4FBB-31107CBCFA2277018infoc; b_lsid=EC226770_19DB5A7052E; bili_ticket_expires=1777090514; bp_t_offset_155570010=1194007067271102464; browser_resolution=1470-831; bsource=share_source_copy_link; enable_feed_channel=ENABLE; enable_web_push=DISABLE; header_theme_version=OPEN; home_feed_column=5; rpdid=|(u~J~mmJk))0J'u~~YlYmJ|); share_source_origin=COPY; theme-avatar-tip-show=SHOWED; theme-switch-show=SHOWED; theme-tip-show=SHOWED; bmg_af_switch=1; bmg_src_def_domain=i0.hdslb.com"

# 【重要】要监控的视频 BV 号列表，可添加多个
VIDEO_LIST = [
    "BV1xZoxBZE37",
]

# ============ 缓存与安全配置 ============
CACHE_FILE = "comments_cache.json"
FETCH_INTERVAL_HOURS = 2  # 每2小时抓取一次，安全红线
BILIBILI_API_COMMENT = "https://api.bilibili.com/x/v2/reply"

scheduler = BackgroundScheduler()


def fetch_comments_for_video(bvid: str, page: int = 1) -> list:
    """抓取单个视频的评论"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0.0.0 Safari/537.36",
        "Referer": f"https://www.bilibili.com/video/{bvid}",
        "Cookie": BILIBILI_COOKIE,
    }

    # 先获取 aid
    try:
        info_resp = requests.get(
            f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}",
            headers=headers,
            timeout=10,
        )
        info_data = info_resp.json()
        if info_data.get("code") != 0:
            logger.warning(f"获取视频信息失败 {bvid}: {info_data.get('message')}")
            return []
        aid = info_data["data"]["aid"]
        video_title = info_data["data"]["title"]
        video_cover = (info_data["data"].get("pic", "") or "").replace("http://", "https://")
    except Exception as e:
        logger.error(f"获取视频信息异常 {bvid}: {e}")
        return []

    # 获取评论
    comments = []
    try:
        resp = requests.get(
            BILIBILI_API_COMMENT,
            params={"type": 1, "oid": aid, "pn": page, "ps": 20, "sort": 2},
            headers=headers,
            timeout=10,
        )
        data = resp.json()
        if data.get("code") != 0:
            logger.warning(f"获取评论失败 {bvid}: {data.get('message')}")
            return []

        replies = data.get("data", {}).get("replies") or []
        for r in replies:
            parent_id = r.get("rpid")
            comment = {
                "id": parent_id,
                "username": r.get("member", {}).get("uname", "匿名"),
                "avatar": (r.get("member", {}).get("avatar", "") or "").replace("http://", "https://"),
                "content": r.get("content", {}).get("message", ""),
                "like": r.get("like", 0),
                "ctime": r.get("ctime", 0),
                "time_text": datetime.fromtimestamp(r.get("ctime", 0)).strftime(
                    "%Y-%m-%d %H:%M"
                ),
                "video_bvid": bvid,
                "video_title": video_title,
                "video_cover": video_cover,
            }
            comments.append(comment)

            # 获取子评论（回复）
            sub_replies = r.get("replies") or []
            for sr in sub_replies:
                sub_comment = {
                    "id": sr.get("rpid"),
                    "username": sr.get("member", {}).get("uname", "匿名"),
                    "avatar": (sr.get("member", {}).get("avatar", "") or "").replace("http://", "https://"),
                    "content": sr.get("content", {}).get("message", ""),
                    "like": sr.get("like", 0),
                    "ctime": sr.get("ctime", 0),
                    "time_text": datetime.fromtimestamp(sr.get("ctime", 0)).strftime(
                        "%Y-%m-%d %H:%M"
                    ),
                    "video_bvid": bvid,
                    "video_title": video_title,
                    "video_cover": video_cover,
                    "is_sub": True,
                    "parent_id": parent_id,
                    "parent_username": r.get("member", {}).get("uname", ""),
                }
                comments.append(sub_comment)

    except Exception as e:
        logger.error(f"获取评论异常 {bvid}: {e}")

    return comments


def fetch_all_comments():
    """抓取所有视频的评论并更新缓存"""
    logger.info("开始抓取 B站评论...")
    all_comments = []

    for bvid in VIDEO_LIST:
        if bvid == "BV1xxxxxxxxxx":
            logger.warning(f"跳过未配置的 BV 号: {bvid}")
            continue
        logger.info(f"正在抓取视频 {bvid} 的评论...")
        comments = fetch_comments_for_video(bvid)
        all_comments.extend(comments)
        time.sleep(3)  # 请求间间隔3秒，降低风控风险

    all_comments.sort(key=lambda x: x.get("ctime", 0), reverse=True)

    cache_data = {
        "last_update": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(all_comments),
        "comments": all_comments,
    }

    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache_data, f, ensure_ascii=False, indent=2)

    logger.info(f"抓取完成，共 {len(all_comments)} 条评论，缓存已更新")


def load_cache() -> dict:
    """读取本地缓存"""
    if not os.path.exists(CACHE_FILE):
        return {
            "last_update": "暂无数据，等待首次抓取...",
            "total": 0,
            "comments": [],
        }
    with open(CACHE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


# ============ Lifespan (替代已弃用的 on_event) ============

@asynccontextmanager
async def lifespan(app):
    scheduler.add_job(
        fetch_all_comments,
        "interval",
        hours=FETCH_INTERVAL_HOURS,
        id="fetch_comments",
        replace_existing=True,
    )
    scheduler.start()
    logger.info(f"定时任务已启动，每 {FETCH_INTERVAL_HOURS} 小时抓取一次")
    fetch_all_comments()
    yield
    scheduler.shutdown()
    logger.info("定时任务已停止")


# ============ FastAPI 应用 ============

app = FastAPI(title="B站评论监控", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")


# ============ API 路由 ============

@app.get("/api/comments")
async def get_comments():
    """前端唯一的数据接口：仅读取本地缓存，绝不实时访问B站"""
    return load_cache()


@app.post("/api/refresh")
async def manual_refresh():
    """手动触发抓取（慎用，仅供测试）"""
    fetch_all_comments()
    return {"status": "ok", "message": "手动刷新完成"}


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.get("/manifest.json")
async def manifest():
    return FileResponse("static/manifest.json", media_type="application/json")


@app.get("/sw.js")
async def service_worker():
    return FileResponse("static/sw.js", media_type="application/javascript")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
