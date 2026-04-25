"""
BiliPulse Web App v2.2 - 后端服务
功能：视频列表 + 多页评论抓取 + 已回复标记 + 评论回复 + 最新评论聚合
"""

import json
import os
import time
import logging
from datetime import datetime
from contextlib import asynccontextmanager

import requests
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from apscheduler.schedulers.background import BackgroundScheduler

# ============ 加载 .env ============
load_dotenv()

# ============ 日志配置 ============
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("bili-monitor")

# ============ 配置读取 ============
BILIBILI_COOKIE = os.getenv("BILIBILI_COOKIE", "").strip()
MAX_COMMENT_PAGES = int(os.getenv("MAX_COMMENT_PAGES", "5"))
VIDEO_LIST = [b.strip() for b in os.getenv("VIDEO_LIST", "").split(",") if b.strip()]

# 抓取间隔：优先读分钟，兼容旧版小时配置
FETCH_INTERVAL_MINUTES = int(os.getenv("FETCH_INTERVAL_MINUTES", "10"))
if "FETCH_INTERVAL_MINUTES" not in os.environ and "FETCH_INTERVAL_HOURS" in os.environ:
    FETCH_INTERVAL_MINUTES = int(os.getenv("FETCH_INTERVAL_HOURS", "2")) * 60

if not BILIBILI_COOKIE:
    logger.warning("⚠️  .env 中未配置 BILIBILI_COOKIE，请参考 .env.example")

# ============ 常量 ============
CACHE_FILE = "comments_cache.json"
BILIBILI_API_COMMENT = "https://api.bilibili.com/x/v2/reply"
BILIBILI_API_REPLY = "https://api.bilibili.com/x/v2/reply/add"
BILIBILI_API_VIDEO_INFO = "https://api.bilibili.com/x/web-interface/view"
BILIBILI_API_MY_VIDEOS = "https://api.bilibili.com/x/space/wbi/arc/search"

scheduler = BackgroundScheduler()


def _get_headers(bvid=None):
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0.0.0 Safari/537.36",
        "Cookie": BILIBILI_COOKIE,
    }
    if bvid:
        headers["Referer"] = f"https://www.bilibili.com/video/{bvid}"
    else:
        headers["Referer"] = "https://www.bilibili.com/"
    return headers


def _get_csrf():
    for pair in BILIBILI_COOKIE.split(";"):
        pair = pair.strip()
        if pair.startswith("bili_jct="):
            return pair.split("=", 1)[1]
    return ""


def _get_dede_userid():
    for pair in BILIBILI_COOKIE.split(";"):
        pair = pair.strip()
        if pair.startswith("DedeUserID="):
            return pair.split("=", 1)[1]
    return ""


MY_UID = _get_dede_userid()


# ============ 视频列表 ============

def _video_from_view_api(bvid: str, headers) -> dict | None:
    try:
        resp = requests.get(
            f"{BILIBILI_API_VIDEO_INFO}?bvid={bvid}",
            headers=headers,
            timeout=10,
        )
        info = resp.json()
        if info.get("code") != 0:
            logger.warning(f"获取视频信息失败 {bvid}: {info.get('message')}")
            return None
        d = info["data"]
        return {
            "bvid": d.get("bvid", bvid),
            "title": d.get("title", ""),
            "cover": (d.get("pic", "") or "").replace("http://", "https://"),
            "play": d.get("stat", {}).get("view", 0),
            "comment_count": d.get("stat", {}).get("reply", 0),
            "like_count": d.get("stat", {}).get("like", 0),
            "created": d.get("ctime", 0),
            "length": d.get("duration", 0),
            "description": d.get("desc", ""),
        }
    except Exception as e:
        logger.error(f"获取视频信息异常 {bvid}: {e}")
        return None


def _fallback_videos(headers) -> list:
    bvids = list(VIDEO_LIST)
    cache = load_cache()
    for bvid in (cache.get("comments_by_video") or {}).keys():
        if bvid not in bvids:
            bvids.append(bvid)

    if not bvids:
        logger.warning("没有可用的 bvid（.env 未配置 VIDEO_LIST 且缓存为空）")
        return []

    videos = []
    for bvid in bvids:
        v = _video_from_view_api(bvid, headers)
        if v:
            videos.append(v)
        time.sleep(1)
    logger.info(f"通过 fallback 获取到 {len(videos)} 个视频信息")
    return videos


def fetch_my_videos() -> list:
    mid = MY_UID
    headers = _get_headers()
    if not mid:
        logger.warning("Cookie 中没有 DedeUserID，使用 fallback")
        return _fallback_videos(headers)

    try:
        resp = requests.get(
            BILIBILI_API_MY_VIDEOS,
            params={"mid": mid, "ps": 50, "pn": 1},
            headers=headers,
            timeout=10,
        )
        data = resp.json()
        if data.get("code") != 0:
            logger.warning(f"获取视频列表失败（{data.get('message')}），使用 fallback")
            return _fallback_videos(headers)

        vlist = data.get("data", {}).get("list", {}).get("vlist") or []
        if not vlist:
            logger.warning("wbi 接口返回空列表，使用 fallback")
            return _fallback_videos(headers)

        videos = []
        for v in vlist:
            videos.append({
                "bvid": v.get("bvid", ""),
                "title": v.get("title", ""),
                "cover": (v.get("pic", "") or "").replace("http://", "https://"),
                "play": v.get("play", 0),
                "comment_count": v.get("comment", 0),
                "like_count": v.get("favorites", 0),
                "created": v.get("created", 0),
                "length": v.get("length", ""),
                "description": v.get("description", ""),
            })
        return videos
    except Exception as e:
        logger.error(f"获取视频列表异常: {e}，使用 fallback")
        return _fallback_videos(headers)


# ============ 评论抓取（分页 + 已回复标记） ============

def _parse_reply(r: dict, bvid: str, video_title: str, video_cover: str,
                 is_sub: bool = False, parent: dict = None) -> dict:
    uid = str(r.get("member", {}).get("mid", ""))
    comment = {
        "id": r.get("rpid"),
        "uid": uid,
        "username": r.get("member", {}).get("uname", "匿名"),
        "avatar": (r.get("member", {}).get("avatar", "") or "").replace("http://", "https://"),
        "content": r.get("content", {}).get("message", ""),
        "like": r.get("like", 0),
        "ctime": r.get("ctime", 0),
        "time_text": datetime.fromtimestamp(r.get("ctime", 0)).strftime("%Y-%m-%d %H:%M"),
        "video_bvid": bvid,
        "video_title": video_title,
        "video_cover": video_cover,
        "is_self": bool(MY_UID) and uid == MY_UID,
    }
    if is_sub and parent is not None:
        comment["is_sub"] = True
        comment["parent_id"] = parent.get("rpid")
        comment["parent_username"] = parent.get("member", {}).get("uname", "")
    return comment


def fetch_comments_for_video(bvid: str) -> list:
    headers = _get_headers(bvid)

    try:
        info_resp = requests.get(
            f"{BILIBILI_API_VIDEO_INFO}?bvid={bvid}",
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

    comments = []
    main_by_id = {}

    for page in range(1, MAX_COMMENT_PAGES + 1):
        try:
            resp = requests.get(
                BILIBILI_API_COMMENT,
                params={"type": 1, "oid": aid, "pn": page, "ps": 20, "sort": 2},
                headers=headers,
                timeout=10,
            )
            data = resp.json()
            if data.get("code") != 0:
                logger.warning(f"获取评论失败 {bvid} p{page}: {data.get('message')}")
                break

            replies = data.get("data", {}).get("replies") or []
            if not replies:
                break

            for r in replies:
                main = _parse_reply(r, bvid, video_title, video_cover)
                main["self_replied"] = False
                main_by_id[main["id"]] = main
                comments.append(main)

                for sr in (r.get("replies") or []):
                    sub = _parse_reply(sr, bvid, video_title, video_cover,
                                       is_sub=True, parent=r)
                    comments.append(sub)
                    if sub["is_self"]:
                        main["self_replied"] = True

            if len(replies) < 20:
                break
            time.sleep(1)
        except Exception as e:
            logger.error(f"获取评论异常 {bvid} p{page}: {e}")
            break

    logger.info(f"视频 {bvid}: 共 {len(comments)} 条评论（含回复）")
    return comments


def fetch_all_comments():
    logger.info("开始抓取 B站评论...")
    videos = fetch_my_videos()
    if not videos:
        logger.warning("没有获取到视频，跳过本次抓取")
        return

    all_comments = {}
    for v in videos:
        bvid = v["bvid"]
        logger.info(f"正在抓取视频 {bvid}：{v['title']}")
        all_comments[bvid] = fetch_comments_for_video(bvid)
        time.sleep(3)

    cache_data = {
        "last_update": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "comments_by_video": all_comments,
    }
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache_data, f, ensure_ascii=False, indent=2)

    total = sum(len(v) for v in all_comments.values())
    logger.info(f"抓取完成，共 {total} 条评论，缓存已更新")


def load_cache() -> dict:
    if not os.path.exists(CACHE_FILE):
        return {
            "last_update": "暂无数据，等待首次抓取...",
            "comments_by_video": {},
        }
    with open(CACHE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def refresh_single_video(bvid: str):
    comments = fetch_comments_for_video(bvid)
    cache = load_cache()
    cache.setdefault("comments_by_video", {})[bvid] = comments
    cache["last_update"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    return len(comments)


# ============ 评论回复 ============

def reply_to_comment(oid: int, rpid: int, message: str) -> dict:
    csrf = _get_csrf()
    if not csrf:
        return {"code": -1, "message": "Cookie 中缺少 bili_jct，无法回复"}

    headers = _get_headers()
    headers["Content-Type"] = "application/x-www-form-urlencoded"

    data = {
        "type": 1,
        "oid": oid,
        "root": rpid,
        "parent": rpid,
        "message": message,
        "csrf": csrf,
        "csrf_token": csrf,
    }

    try:
        resp = requests.post(BILIBILI_API_REPLY, data=data, headers=headers, timeout=15)
        result = resp.json()
        if result.get("code") == 0:
            logger.info(f"回复成功: {message[:30]}")
            return {"code": 0, "message": "回复成功"}
        logger.warning(f"回复失败: {result.get('message')}")
        return {"code": result.get("code", -1), "message": result.get("message", "回复失败")}
    except Exception as e:
        logger.error(f"回复异常: {e}")
        return {"code": -1, "message": str(e)}


# ============ Lifespan ============

@asynccontextmanager
async def lifespan(app):
    scheduler.add_job(
        fetch_all_comments, "interval",
        minutes=FETCH_INTERVAL_MINUTES, id="fetch_comments", replace_existing=True,
    )
    scheduler.start()
    logger.info(f"定时任务已启动，每 {FETCH_INTERVAL_MINUTES} 分钟抓取一次")
    fetch_all_comments()
    yield
    scheduler.shutdown()
    logger.info("定时任务已停止")


# ============ FastAPI ============

app = FastAPI(title="BiliPulse", version="2.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/api/videos")
async def get_videos():
    videos = fetch_my_videos()
    cache = load_cache()
    by_video = cache.get("comments_by_video", {})
    for v in videos:
        items = by_video.get(v["bvid"], [])
        main = [c for c in items if not c.get("is_sub")]
        v["cached_main"] = len(main)
        v["cached_pending"] = sum(1 for c in main if not c.get("self_replied"))
    return {
        "videos": videos,
        "last_update": cache.get("last_update", "--"),
    }


@app.get("/api/comments/{bvid}")
async def get_comments(bvid: str):
    cache = load_cache()
    by_video = cache.get("comments_by_video", {})
    comments = by_video.get(bvid, [])
    return {
        "bvid": bvid,
        "last_update": cache.get("last_update", "--"),
        "total": len(comments),
        "comments": comments,
    }


@app.get("/api/recent")
async def get_recent_comments(limit: int = 20):
    """跨视频聚合最新评论，按 ctime 降序"""
    cache = load_cache()
    by_video = cache.get("comments_by_video", {})

    all_comments = []
    for bvid, comments in by_video.items():
        all_comments.extend(comments)

    all_comments.sort(key=lambda c: c.get("ctime", 0), reverse=True)
    recent = all_comments[:limit]

    return {
        "recent": recent,
        "last_update": cache.get("last_update", "--"),
    }


@app.post("/api/reply")
async def post_reply(payload: dict):
    bvid = (payload.get("bvid") or "").strip()
    rpid = payload.get("rpid")
    message = (payload.get("message") or "").strip()

    if not bvid or not rpid or not message:
        return {"code": -1, "message": "参数不完整（需要 bvid, rpid, message）"}
    if len(message) > 1000:
        return {"code": -1, "message": "回复内容过长（最多1000字）"}

    headers = _get_headers(bvid)
    try:
        info_resp = requests.get(
            f"{BILIBILI_API_VIDEO_INFO}?bvid={bvid}",
            headers=headers, timeout=10,
        )
        info_data = info_resp.json()
        if info_data.get("code") != 0:
            return {"code": -1, "message": f"获取视频信息失败: {info_data.get('message')}"}
        oid = info_data["data"]["aid"]
    except Exception as e:
        return {"code": -1, "message": f"获取视频 aid 失败: {e}"}

    result = reply_to_comment(int(oid), int(rpid), message)

    if result.get("code") == 0:
        bvid = payload.get("bvid")
        if bvid:
            try:
                refresh_single_video(bvid)
            except Exception as e:
                logger.error(f"回复后刷新缓存失败 {bvid}: {e}")

    return result


@app.post("/api/refresh")
async def manual_refresh(bvid: str = None):
    if bvid:
        try:
            n = refresh_single_video(bvid)
            return {"status": "ok", "scope": "single", "bvid": bvid, "total": n}
        except Exception as e:
            return {"status": "error", "message": str(e)}
    fetch_all_comments()
    return {"status": "ok", "scope": "all"}


@app.get("/")
async def index():
    return FileResponse("static/index_v2_2.html")


@app.get("/manifest.json")
async def manifest():
    return FileResponse("static/manifest_v2_2.json", media_type="application/json")


@app.get("/sw.js")
async def service_worker():
    return FileResponse("static/sw_v2_2.js", media_type="application/javascript")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
