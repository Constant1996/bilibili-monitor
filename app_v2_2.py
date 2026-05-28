"""
BiliPulse Web App v2.2 - 后端服务
功能：视频列表 + 多页评论抓取 + 已回复标记 + 评论回复 + 最新评论聚合
"""

import json
import os
import time
import logging
import hashlib
import urllib.parse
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
BILIBILI_API_COMMENT = "https://api.bilibili.com/x/v2/reply/main"
BILIBILI_API_REPLY_DETAIL = "https://api.bilibili.com/x/v2/reply/reply"
BILIBILI_API_REPLY = "https://api.bilibili.com/x/v2/reply/add"
BILIBILI_API_VIDEO_INFO = "https://api.bilibili.com/x/web-interface/view"
BILIBILI_API_MY_VIDEOS = "https://api.bilibili.com/x/space/wbi/arc/search"

scheduler = BackgroundScheduler()

# ============ 全局状态 ============
# Cookie状态：True=正常，False=已失效，None=未检测
_cookie_status = None
_cookie_status_message = ""

# ============ WBI 签名 ============
# B站 wbi 接口需要签名，否则返回 -403
# 参考：https://github.com/SocialSisterYi/bilibili-API-collect/blob/master/docs/misc/sign/wbi.md

WBI_MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
]

_wbi_keys_cache = {"img_key": "", "sub_key": "", "fetched_at": 0}


def _get_mixin_key(orig: str) -> str:
    return "".join(orig[i] for i in WBI_MIXIN_KEY_ENC_TAB)[:32]


def _fetch_wbi_keys() -> tuple:
    """从 B站 主页获取 wbi 签名密钥，缓存10分钟"""
    global _wbi_keys_cache
    now = time.time()
    if _wbi_keys_cache["img_key"] and (now - _wbi_keys_cache["fetched_at"]) < 600:
        return _wbi_keys_cache["img_key"], _wbi_keys_cache["sub_key"]

    try:
        # 先请求B站主页，从JS里提取wbi keys
        resp = requests.get(
            "https://www.bilibili.com",
            headers=_get_headers(),
            timeout=10,
        )
        html = resp.text
        # 匹配wbi的img和sub url
        import re
        img_match = re.search(r'img_url:\s*"([^"]+)"', html)
        sub_match = re.search(r'sub_url:\s*"([^"]+)"', html)

        if not img_match or not sub_match:
            # 尝试从nav接口获取
            resp = requests.get(
                "https://api.bilibili.com/x/web-interface/nav",
                headers=_get_headers(),
                timeout=10,
            )
            data = resp.json()
            # 检测Cookie状态
            _check_cookie_status(data)
            if data.get("code") != 0:
                logger.warning(f"获取 wbi keys 失败: {data.get('message')}")
                return "", ""
            wbi_img = data.get("data", {}).get("wbi_img", {})
            img_url = wbi_img.get("img_url", "")
            sub_url = wbi_img.get("sub_url", "")
        else:
            img_url = img_match.group(1)
            sub_url = sub_match.group(1)

        # 提取文件名（去掉扩展名）作为 key
        img_key = img_url.rsplit("/", 1)[-1].split(".")[0] if img_url else ""
        sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0] if sub_url else ""
        _wbi_keys_cache = {
            "img_key": img_key,
            "sub_key": sub_key,
            "fetched_at": now,
        }
        logger.info(f"wbi keys 获取成功: img_key={img_key[:8]}...")
        return img_key, sub_key
    except Exception as e:
        logger.error(f"获取 wbi keys 异常: {e}")
        return "", ""


def _sign_wbi_params(params: dict) -> dict:
    """对请求参数进行 wbi 签名"""
    img_key, sub_key = _fetch_wbi_keys()
    if not img_key or not sub_key:
        return params

    mixin_key = _get_mixin_key(img_key + sub_key)
    wts = int(time.time())
    params["wts"] = wts

    # 按键名排序拼接
    query = urllib.parse.urlencode(
        {k: v for k, v in sorted(params.items())}
    )
    wbi_sign = hashlib.md5((query + mixin_key).encode()).hexdigest()
    params["w_rid"] = wbi_sign
    return params

# 视频列表内存缓存，避免每次 /api/videos 都重新抓取
_videos_cache = {"videos": [], "updated_at": 0}


def _get_headers(bvid=None):
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/124.0.0.0 Safari/537.36",
        "Cookie": BILIBILI_COOKIE,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate, br",
        "Origin": "https://www.bilibili.com",
        "DNT": "1",
        "Connection": "keep-alive",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-site",
        "TE": "trailers",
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


def _check_cookie_status(data: dict) -> bool:
    """检查API返回结果中的Cookie状态，返回True表示Cookie正常，False表示失效"""
    global _cookie_status, _cookie_status_message

    code = data.get("code", 0)
    message = data.get("message", "")

    # B站权限错误码：-401=未登录，-403=权限不足（通常是Cookie失效），-101=账号未登录
    if code in [-401, -403, -101] or "未登录" in message or "权限不足" in message or "登录已过期" in message:
        _cookie_status = False
        _cookie_status_message = f"Cookie已失效（错误码：{code}，{message}），请重新获取Cookie更新到.env文件"
        logger.error(f"⚠️ {_cookie_status_message}")
        return False

    # 其他错误不影响Cookie状态判断
    _cookie_status = True
    _cookie_status_message = "Cookie状态正常"
    return True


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
            "favorite_count": d.get("stat", {}).get("favorite", 0),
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
        videos = []
        pn = 1
        while True:
            params = {"mid": mid, "ps": 50, "pn": pn}
            params = _sign_wbi_params(params)
            resp = requests.get(
                BILIBILI_API_MY_VIDEOS,
                params=params,
                headers=headers,
                timeout=10,
            )
            data = resp.json()
            # 检测Cookie状态
            _check_cookie_status(data)
            if data.get("code") != 0:
                logger.warning(f"获取视频列表第{pn}页失败（{data.get('message')}），使用 fallback")
                return _fallback_videos(headers)

            vlist = data.get("data", {}).get("list", {}).get("vlist") or []
            if not vlist:
                break  # 已经拉完所有页

            for v in vlist:
                videos.append({
                    "bvid": v.get("bvid", ""),
                    "title": v.get("title", ""),
                    "cover": (v.get("pic", "") or "").replace("http://", "https://"),
                    "play": v.get("play", 0),
                    "comment_count": v.get("comment", 0),
                    "like_count": v.get("like", 0),
                    "favorite_count": v.get("favorites", 0),
                    "created": v.get("created", 0),
                    "length": v.get("length", ""),
                    "description": v.get("description", ""),
                })

            # 如果当前页返回少于50条，说明已经是最后一页
            if len(vlist) < 50:
                break
            pn += 1

        if not videos:
            logger.warning("wbi 接口返回空列表，使用 fallback")
            return _fallback_videos(headers)

        # 对所有视频使用单视频详情接口更新实时统计数据，保证数据准确性
        headers = _get_headers()
        for i, video in enumerate(videos):
            bvid = video["bvid"]
            try:
                realtime_data = _video_from_view_api(bvid, headers)
                if realtime_data:
                    # 只更新统计字段，保持其他信息不变
                    video["play"] = realtime_data["play"]
                    video["comment_count"] = realtime_data["comment_count"]
                    video["like_count"] = realtime_data["like_count"]
                    video["favorite_count"] = realtime_data["favorite_count"]
                    video["created"] = realtime_data["created"]
                time.sleep(0.5)  # 降低请求频率，避免被限流
            except Exception as e:
                logger.warning(f"更新视频 {bvid} 实时数据失败: {e}")
                # 失败则使用原有数据，不影响整体功能

        return videos
    except Exception as e:
        logger.error(f"获取视频列表异常: {e}，使用 fallback")
        return _fallback_videos(headers)


def get_videos_cached() -> list:
    """返回缓存的视频列表，缓存有效期2分钟，过期则后台刷新"""
    global _videos_cache
    now = time.time()
    # 如果有缓存，即使过期也先返回旧数据，后台异步刷新
    if _videos_cache["videos"]:
        # 缓存过期，后台异步刷新
        if (now - _videos_cache["updated_at"]) >= 120:
            scheduler.add_job(
                fetch_my_videos,
                "date",
                run_date=datetime.fromtimestamp(time.time()),
                id=f"refresh_videos_{int(time.time())}",
                replace_existing=True,
                misfire_grace_time=10
            )
        return _videos_cache["videos"]
    # 缓存为空，同步获取
    videos = fetch_my_videos()
    _videos_cache = {"videos": videos, "updated_at": now}
    return videos


# ============ 评论抓取（分页 + 已回复标记） ============

def _parse_reply(r: dict, oid: int, bvid: str, video_title: str, video_cover: str,
                 is_sub: bool = False, parent: dict = None) -> dict:
    uid = str(r.get("member", {}).get("mid", ""))
    comment = {
        "id": r.get("rpid"),
        "oid": oid,  # 视频aid，用于回复接口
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
        "is_sub": is_sub,  # 明确设置is_sub字段
    }
    if is_sub and parent is not None:
        comment["parent_id"] = parent.get("rpid")
        comment["parent_username"] = parent.get("member", {}).get("uname", "")
        # 对于楼中楼的回复，内容前面加上回复对象的用户名，方便显示
        comment["content"] = f"@{comment['parent_username']} {comment['content']}"
    return comment


def _fetch_sub_replies(aid: int, root_rpid: int, headers: dict, bvid: str, video_title: str, video_cover: str, parent: dict) -> list:
    """获取某条主评论下的所有楼中楼回复"""
    sub_replies = []
    page = 1
    while True:
        try:
            params = {
                "type": 1,
                "oid": aid,
                "root": root_rpid,
                "pn": page,
                "ps": 20,
                "sort": 0  # 0：按时间正序，1：按时间倒序
            }
            resp = requests.get(
                BILIBILI_API_REPLY_DETAIL,
                params=params,
                headers=headers,
                timeout=10,
            )
            data = resp.json()
            # 检测Cookie状态
            _check_cookie_status(data)
            if data.get("code") != 0:
                logger.warning(f"获取楼中楼回复失败 {root_rpid} p{page}: {data.get('message')}")
                break

            replies = data.get("data", {}).get("replies") or []
            if not replies:
                break

            for r in replies:
                sub = _parse_reply(r, aid, bvid, video_title, video_cover, is_sub=True, parent=parent)
                sub_replies.append(sub)

            if len(replies) < 20:
                break
            page += 1
            time.sleep(0.5)  # 降低请求频率
        except Exception as e:
            logger.error(f"获取楼中楼回复异常 {root_rpid} p{page}: {e}")
            break
    return sub_replies


def fetch_comments_for_video(bvid: str) -> list:
    headers = _get_headers(bvid)

    try:
        info_resp = requests.get(
            f"{BILIBILI_API_VIDEO_INFO}?bvid={bvid}",
            headers=headers,
            timeout=10,
        )
        info_data = info_resp.json()
        # 检测Cookie状态
        _check_cookie_status(info_data)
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
            params = {"type": 1, "oid": aid, "pn": page, "ps": 20, "sort": 2, "mode": 3}
            # 新的评论接口参数，mode=3表示按时间排序
            resp = requests.get(
                BILIBILI_API_COMMENT,
                params=params,
                headers=headers,
                timeout=10,
            )
            data = resp.json()
            # 检测Cookie状态
            _check_cookie_status(data)
            if data.get("code") != 0:
                logger.warning(f"获取评论失败 {bvid} p{page}: {data.get('message')}")
                break

            replies = data.get("data", {}).get("replies") or []
            if not replies:
                break

            for r in replies:
                main = _parse_reply(r, aid, bvid, video_title, video_cover)
                main["self_replied"] = False
                main_by_id[main["id"]] = main
                comments.append(main)

                # 获取该主评论下的所有楼中楼回复
                sub_replies = _fetch_sub_replies(aid, main["id"], headers, bvid, video_title, video_cover, r)
                if sub_replies:
                    logger.debug(f"主评论 {main['id']} 有 {len(sub_replies)} 条回复")
                for sr in sub_replies:
                    comments.append(sr)
                    if sr["is_self"]:
                        main["self_replied"] = True

            if len(replies) < 20:
                break
            time.sleep(3)
        except Exception as e:
            logger.error(f"获取评论异常 {bvid} p{page}: {e}")
            break

    logger.info(f"视频 {bvid}: 共 {len(comments)} 条评论（含回复）")
    return comments


def fetch_all_comments():
    global _videos_cache
    logger.info("开始抓取 B站评论...")
    videos = fetch_my_videos()
    _videos_cache = {"videos": videos, "updated_at": time.time()}
    if not videos:
        logger.warning("没有获取到视频，跳过本次抓取")
        return

    all_comments = {}
    for v in videos:
        bvid = v["bvid"]
        logger.info(f"正在抓取视频 {bvid}：{v['title']}")
        all_comments[bvid] = fetch_comments_for_video(bvid)
        time.sleep(5)  # 降低抓取频率，避免被限流，同时减少对服务性能的影响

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
    # 启动后延迟3秒执行首次抓取，避免阻塞服务启动
    scheduler.add_job(
        fetch_all_comments, "date",
        run_date=datetime.fromtimestamp(time.time() + 3),
        id="first_fetch", replace_existing=True,
    )
    scheduler.start()
    logger.info(f"定时任务已启动，每 {FETCH_INTERVAL_MINUTES} 分钟抓取一次")
    logger.info("服务启动完成，后台将自动开始首次抓取")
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
    videos = get_videos_cached()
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

@app.get("/api/user")
async def get_current_user():
    """获取当前登录用户信息"""
    try:
        resp = requests.get(
            "https://api.bilibili.com/x/web-interface/nav",
            headers=_get_headers(),
            timeout=10,
        )
        data = resp.json()
        # 检测Cookie状态
        _check_cookie_status(data)
        if data.get("code") != 0:
            return {
                "success": False,
                "message": data.get("message", "获取用户信息失败")
            }
        user_data = data.get("data", {})
        return {
            "success": True,
            "user": {
                "mid": user_data.get("mid"),
                "name": user_data.get("uname"),
                "avatar": user_data.get("face"),
                "level": user_data.get("level_info", {}).get("current_level"),
                "is_login": user_data.get("isLogin")
            }
        }
    except Exception as e:
        logger.error(f"获取用户信息失败: {e}")
        return {
            "success": False,
            "message": str(e)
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
        # 单个视频刷新，后台异步执行，不阻塞请求
        job_id = f"refresh_{bvid}_{int(time.time())}"
        scheduler.add_job(
            refresh_single_video,
            "date",
            run_date=datetime.fromtimestamp(time.time()),
            args=[bvid],
            id=job_id,
            replace_existing=True,
            misfire_grace_time=10
        )
        logger.info(f"已提交单个视频刷新任务: {bvid}")
        return {"status": "ok", "scope": "single", "bvid": bvid, "message": "刷新任务已后台执行"}
    # 全量刷新，后台异步执行，不阻塞请求
    job_id = f"refresh_all_{int(time.time())}"
    scheduler.add_job(
        fetch_all_comments,
        "date",
        run_date=datetime.fromtimestamp(time.time()),
        id=job_id,
        replace_existing=True,
        misfire_grace_time=10
    )
    logger.info("已提交全量刷新任务")
    return {"status": "ok", "scope": "all", "message": "全量刷新任务已后台执行"}


@app.get("/api/status")
async def get_system_status():
    """获取系统状态，包括Cookie有效性"""
    cache = load_cache()
    total_comments = sum(len(v) for v in cache.get("comments_by_video", {}).values())
    return {
        "cookie_status": _cookie_status,
        "cookie_message": _cookie_status_message,
        "last_update": cache.get("last_update", "--"),
        "total_comments": total_comments,
        "fetch_interval": FETCH_INTERVAL_MINUTES
    }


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
