# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data" / "peer_support"
MENTORS_PATH = DATA_DIR / "mentors.json"
QUESTIONS_PATH = DATA_DIR / "questions.json"
SESSIONS_PATH = DATA_DIR / "sessions.json"
REPORTS_PATH = DATA_DIR / "reports.json"
OFFERS_PATH = DATA_DIR / "offers.json"
AUDIO_DIR = DATA_DIR / "audio"

DEFAULT_HOST = os.getenv("PEER_SUPPORT_HOST") or os.getenv("HOST") or "0.0.0.0"
DEFAULT_PORT = int(os.getenv("PORT") or os.getenv("PEER_SUPPORT_PORT", "7870"))
SESSION_SECONDS = int(os.getenv("PEER_SESSION_SECONDS", "900"))
AUDIO_MAX_BYTES = int(os.getenv("PEER_AUDIO_MAX_BYTES", str(8 * 1024 * 1024)))

COMMUNICATION_MODES = {
    "text": "文字",
    "voice": "实时语音",
    "mixed": "文字+实时语音",
}

MATCH_TIMING = {
    "instant": "即时匹配",
    "scheduled": "预约匹配",
    "flexible": "即时或预约都可以",
}


TOPIC_GROUPS = {
    "具体问题": ["职场", "失恋", "家庭关系", "亲密关系", "学业考试", "城市生活", "自我成长"],
    "情绪": ["开心", "难过", "焦虑", "愤怒", "孤独", "兴奋", "迷茫"],
    "场景": ["游戏失败后", "喜欢的球队赢了", "刚搬到新城市", "加班后", "考试结束", "深夜睡不着", "周末无聊"],
}
ALL_CATEGORIES = [category for categories in TOPIC_GROUPS.values() for category in categories]

RISK_KEYWORDS = [
    "自杀",
    "轻生",
    "不想活",
    "杀了",
    "报复",
    "伤害自己",
    "伤害别人",
    "割腕",
    "吃药",
]

BOUNDARY_NOTE = (
    "这里是普通人的经历分享和同频陪聊，不是专家咨询，也不是心理、法律、医疗或投资建议。"
    "如果涉及自伤、暴力或紧急危险，请立刻联系当地紧急服务或可信任的人。"
)


def now_ts() -> int:
    return int(time.time())


def make_id(prefix: str, raw: str = "") -> str:
    seed = f"{prefix}:{raw}:{time.time()}:{os.getpid()}"
    return f"{prefix}_{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:12]}"


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def json_response(payload: Any, status: int = 200) -> tuple[int, bytes, str]:
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return status, body, "application/json; charset=utf-8"


def read_request_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    return json.loads(raw.decode("utf-8"))


def normalize_text(text: str) -> str:
    text = re.sub(r"\r\n?", "\n", text or "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def contains_risk(text: str) -> bool:
    return any(keyword in text for keyword in RISK_KEYWORDS)


def parse_audio_data_url(data_url: str) -> tuple[bytes, str, str]:
    match = re.match(r"^data:(audio/[a-zA-Z0-9.+-]+);base64,(.+)$", data_url or "", re.S)
    if not match:
        raise ValueError("音频数据格式不正确")
    mime_type = match.group(1)
    raw = base64.b64decode(match.group(2))
    if len(raw) > AUDIO_MAX_BYTES:
        raise ValueError("单条语音过大，请控制在 8MB 以内")
    extension_map = {
        "audio/webm": ".webm",
        "audio/ogg": ".ogg",
        "audio/mpeg": ".mp3",
        "audio/mp4": ".m4a",
        "audio/wav": ".wav",
        "audio/x-wav": ".wav",
    }
    return raw, mime_type, extension_map.get(mime_type, ".webm")


def media_content_type(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".webm": "audio/webm",
        ".ogg": "audio/ogg",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".wav": "audio/wav",
    }.get(suffix, "application/octet-stream")


def seed_mentors() -> list[dict[str, Any]]:
    return [
        {
            "id": "mentor_resign_success",
            "name": "匿名过来人 A",
            "headline": "裸辞 3 个月后转行成功",
            "experiences": ["裸辞", "转行", "空窗期", "简历重做"],
            "willing_topics": ["裸辞", "转行", "找工作焦虑"],
            "not_topics": ["借钱", "投资建议", "医疗诊断"],
            "story": "曾经在高压岗位裸辞，空窗 3 个月后转到产品运营。可以聊裸辞前准备、现金流和找工作节奏。",
            "helped": 28,
            "rating": 4.8,
            "tags": ["具体", "不鸡汤", "能讲失败"],
            "available_modes": ["text", "voice", "mixed"],
            "online": True,
        },
        {
            "id": "mentor_layoff_recover",
            "name": "匿名过来人 B",
            "headline": "被裁后 2 个月重新上岸",
            "experiences": ["被裁", "找工作", "谈赔偿", "面试"],
            "willing_topics": ["被裁", "找工作焦虑", "职场关系"],
            "not_topics": ["法律结论", "合同代审"],
            "story": "经历过突然被裁、重新投递、密集面试。能分享当时怎么稳住节奏和怎么准备面试。",
            "helped": 41,
            "rating": 4.7,
            "tags": ["现实", "节奏清楚", "不贩卖焦虑"],
            "available_modes": ["text", "mixed"],
            "online": True,
        },
        {
            "id": "mentor_transfer_pm",
            "name": "匿名过来人 C",
            "headline": "从销售转产品经理",
            "experiences": ["转行", "跨岗", "低起点", "作品集"],
            "willing_topics": ["转行", "找工作焦虑"],
            "not_topics": ["包过承诺", "付费课程推销"],
            "story": "从销售转岗到产品，经历过投递失败和低薪起步。适合聊转行判断、作品集和预期管理。",
            "helped": 19,
            "rating": 4.6,
            "tags": ["结构化", "愿意看简历", "坦诚"],
            "available_modes": ["text"],
            "online": False,
        },
        {
            "id": "mentor_manager_conflict",
            "name": "匿名过来人 D",
            "headline": "处理过领导打压和同事甩锅",
            "experiences": ["职场关系", "领导打压", "同事甩锅", "边界沟通"],
            "willing_topics": ["职场关系", "找工作焦虑"],
            "not_topics": ["站队撕逼", "人肉曝光"],
            "story": "经历过被领导否定、同事甩锅，后来通过记录证据、边界沟通和转组解决。",
            "helped": 34,
            "rating": 4.9,
            "tags": ["冷静", "具体话术", "边界感强"],
            "available_modes": ["text", "voice", "mixed"],
            "online": True,
        },
        {
            "id": "mentor_not_resign",
            "name": "匿名过来人 E",
            "headline": "差点裸辞，但最后内部转岗",
            "experiences": ["裸辞", "内部转岗", "职业选择", "情绪低谷"],
            "willing_topics": ["裸辞", "职场关系", "找工作焦虑"],
            "not_topics": ["替你做决定", "心理诊断"],
            "story": "曾经非常想裸辞，但最后先休假、谈转岗，再慢慢找机会。适合给你一个不冲动的反面视角。",
            "helped": 22,
            "rating": 4.5,
            "tags": ["谨慎", "反面样本", "不劝冲动"],
            "available_modes": ["text", "mixed"],
            "online": True,
        },
        {
            "id": "mentor_breakup_recover",
            "name": "匿名同路人 F",
            "headline": "从一段失恋里慢慢走出来",
            "experiences": ["失恋", "亲密关系", "难过", "孤独"],
            "willing_topics": ["失恋", "亲密关系", "难过", "孤独"],
            "not_topics": ["情感操控", "跟踪对方", "替你做决定"],
            "story": "经历过长关系结束后的反复和低谷。可以聊怎么熬过前几周、怎么减少反复联系和自责。",
            "helped": 36,
            "rating": 4.8,
            "tags": ["能共情", "不说教", "陪你梳理"],
            "available_modes": ["text", "voice", "mixed"],
            "online": True,
        },
        {
            "id": "mentor_family_boundary",
            "name": "匿名同路人 G",
            "headline": "长期处理家庭边界和亲子冲突",
            "experiences": ["家庭关系", "边界沟通", "焦虑", "愤怒"],
            "willing_topics": ["家庭关系", "焦虑", "愤怒"],
            "not_topics": ["法律结论", "极端对抗", "替你断绝关系"],
            "story": "经历过和父母长期拉扯，后来通过减少解释、设边界、搬出去住逐渐缓和。",
            "helped": 25,
            "rating": 4.7,
            "tags": ["边界感", "冷静", "现实"],
            "available_modes": ["text", "voice", "mixed"],
            "online": True,
        },
        {
            "id": "mentor_mood_listener",
            "name": "匿名同路人 H",
            "headline": "适合接住开心、难过和深夜情绪",
            "experiences": ["开心", "难过", "孤独", "深夜睡不着"],
            "willing_topics": ["开心", "难过", "孤独", "深夜睡不着", "周末无聊"],
            "not_topics": ["心理诊断", "自伤危机"],
            "story": "更像一个短时陪聊的人。可以听你讲今天发生了什么，也可以一起复盘为什么突然情绪上来。",
            "helped": 44,
            "rating": 4.9,
            "tags": ["接得住", "轻松", "不评判"],
            "available_modes": ["text", "voice", "mixed"],
            "online": True,
        },
        {
            "id": "mentor_game_after_loss",
            "name": "匿名同路人 I",
            "headline": "游戏输了也能一起吐槽复盘",
            "experiences": ["游戏失败后", "愤怒", "组队", "竞技游戏"],
            "willing_topics": ["游戏失败后", "愤怒", "周末无聊"],
            "not_topics": ["辱骂队友", "开挂", "人身攻击"],
            "story": "经常玩竞技游戏，懂那种连跪后的憋屈。可以一起吐槽，也可以聊怎么别被一局游戏带走心态。",
            "helped": 18,
            "rating": 4.6,
            "tags": ["同频", "能吐槽", "不拱火"],
            "available_modes": ["text", "voice", "mixed"],
            "online": True,
        },
        {
            "id": "mentor_football_fan",
            "name": "匿名同路人 J",
            "headline": "喜欢的球队赢了就想找人聊",
            "experiences": ["喜欢的球队赢了", "兴奋", "世界杯", "体育"],
            "willing_topics": ["喜欢的球队赢了", "兴奋", "开心", "世界杯"],
            "not_topics": ["地域攻击", "饭圈互骂"],
            "story": "球迷，懂那种比赛赢了睡不着、想找人回味关键球的兴奋感。",
            "helped": 12,
            "rating": 4.5,
            "tags": ["热闹", "同好", "会接梗"],
            "available_modes": ["text", "voice", "mixed"],
            "online": True,
        },
    ]


def seed_demo_questions(base_ts: int) -> list[dict[str, Any]]:
    return [
        {
            "id": "q_demo_game_loss",
            "created_at": base_ts - 10,
            "raw_text": "刚打完一把游戏连跪，自己打得挺尽力，但队友一直送，想找懂游戏的人直接语音吐槽几分钟。",
            "topic_type": "场景",
            "category": "游戏失败后",
            "context": "刚结束一局，情绪还在上头，不想听大道理。",
            "communication_mode": "voice",
            "communication_mode_label": mode_label("voice"),
            "match_timing": "instant",
            "match_timing_label": match_timing_label("instant"),
            "appointment_time": "",
            "bounty_note": "想即时语音吐槽 10 分钟，能接梗最好。",
            "prepared_questions": ["你有没有遇到过自己很 C 但队友很离谱的时候？", "你一般怎么把火气降下来，不继续上头排？"],
            "status": "open",
            "summary": "游戏连跪后想找懂的人一起吐槽降火",
            "clean_question": "我刚游戏连跪，有点破防，想找同样玩游戏的人直接语音吐槽几分钟。",
            "clarified_questions": ["你最近有没有类似连跪破防的局？", "你一般怎么判断继续排还是先停一下？", "怎么吐槽但不把自己越聊越气？"],
            "tags": ["游戏失败后", "愤怒", "即时语音", "同频吐槽"],
            "need_types": ["同样玩竞技游戏的人", "能一起吐槽但不拱火的人"],
            "risk_level": "low",
            "safety_note": "",
        },
        {
            "id": "q_demo_breakup_night",
            "created_at": base_ts - 20,
            "raw_text": "分手两周了，晚上总是忍不住想联系对方，想找一个走出来过的人聊聊。",
            "topic_type": "具体问题",
            "category": "失恋",
            "context": "白天还好，晚上容易反复。",
            "communication_mode": "mixed",
            "communication_mode_label": mode_label("mixed"),
            "match_timing": "flexible",
            "match_timing_label": match_timing_label("flexible"),
            "appointment_time": "今晚 22:30 或明天午休",
            "bounty_note": "希望对方别说教，能讲讲自己怎么熬过反复期。",
            "prepared_questions": ["你当时怎么忍住不反复联系？", "什么时候会发现自己真的在往前走？"],
            "status": "open",
            "summary": "分手后夜里反复，想找走出来过的人聊",
            "clean_question": "我分手两周，晚上总想联系对方，想和经历过的人聊聊怎么熬过反复期。",
            "clarified_questions": ["你当时最难熬的是哪一段？", "忍不住想联系时你做了什么？", "如果重来，你会避开什么坑？"],
            "tags": ["失恋", "难过", "孤独", "反复联系"],
            "need_types": ["经历过长关系结束的人", "能共情但不替人做决定的人"],
            "risk_level": "low",
            "safety_note": "",
        },
        {
            "id": "q_demo_layoff_anxiety",
            "created_at": base_ts - 30,
            "raw_text": "公司最近一直传裁员，我已经开始焦虑了，想找被裁过或者经历过动荡的人聊聊准备节奏。",
            "topic_type": "具体问题",
            "category": "职场",
            "context": "还没正式通知，但项目在收缩。",
            "communication_mode": "text",
            "communication_mode_label": mode_label("text"),
            "match_timing": "scheduled",
            "match_timing_label": match_timing_label("scheduled"),
            "appointment_time": "明天午休",
            "bounty_note": "想提前准备，不想被焦虑带着乱投。",
            "prepared_questions": ["真正被裁前有哪些信号？", "简历和面试应该先准备哪块？"],
            "status": "open",
            "summary": "担心被裁，想找经历过职场动荡的人聊准备节奏",
            "clean_question": "公司可能裁员，我很焦虑，想找经历过裁员或职场动荡的人聊聊该怎么提前准备。",
            "clarified_questions": ["你当时是怎么判断风险的？", "先准备简历还是先找内部机会？", "哪些准备后来真的有用？"],
            "tags": ["职场", "被裁", "找工作焦虑", "准备节奏"],
            "need_types": ["经历过被裁的人", "经历过内部转岗或找工作的人"],
            "risk_level": "low",
            "safety_note": "",
        },
        {
            "id": "q_demo_family_boundary",
            "created_at": base_ts - 40,
            "raw_text": "家里总是干涉我的选择，我每次沟通都会吵起来，想找处理过家庭边界的人聊聊。",
            "topic_type": "具体问题",
            "category": "家庭关系",
            "context": "不是想断绝关系，只是想少被控制一点。",
            "communication_mode": "mixed",
            "communication_mode_label": mode_label("mixed"),
            "match_timing": "scheduled",
            "match_timing_label": match_timing_label("scheduled"),
            "appointment_time": "周六下午",
            "bounty_note": "希望对方讲真实经历，不要一上来就劝我硬刚。",
            "prepared_questions": ["你怎么减少无效解释？", "怎么设边界又不把关系彻底弄僵？"],
            "status": "open",
            "summary": "家庭边界反复拉扯，想找处理过的人聊",
            "clean_question": "家里总干涉我的选择，我想和处理过家庭边界的人聊聊怎么沟通更不内耗。",
            "clarified_questions": ["你当时是怎么开始设边界的？", "哪些话术有效，哪些只会吵得更凶？", "怎么减少解释和自责？"],
            "tags": ["家庭关系", "边界沟通", "焦虑", "愤怒"],
            "need_types": ["经历过家庭边界拉扯的人", "能给现实做法的人"],
            "risk_level": "low",
            "safety_note": "",
        },
        {
            "id": "q_demo_football_win",
            "created_at": base_ts - 50,
            "raw_text": "喜欢的球队刚赢了关键比赛，太兴奋睡不着，想找同好一起回味一下。",
            "topic_type": "场景",
            "category": "喜欢的球队赢了",
            "context": "朋友都没看球，没人能接住这个兴奋点。",
            "communication_mode": "voice",
            "communication_mode_label": mode_label("voice"),
            "match_timing": "instant",
            "match_timing_label": match_timing_label("instant"),
            "appointment_time": "",
            "bounty_note": "想即时语音聊 10 分钟，复盘关键球。",
            "prepared_questions": ["你觉得今晚最燃的是哪一球？", "这场之后你看好后面的赛程吗？"],
            "status": "open",
            "summary": "球队赢了很兴奋，想找同好即时聊",
            "clean_question": "我喜欢的球队刚赢了关键比赛，兴奋得睡不着，想找同好语音聊一会儿。",
            "clarified_questions": ["你觉得今晚哪个瞬间最爽？", "这场赢在哪里？", "后面你最期待哪场？"],
            "tags": ["喜欢的球队赢了", "兴奋", "体育", "即时语音"],
            "need_types": ["同样看球的人", "能一起兴奋复盘的人"],
            "risk_level": "low",
            "safety_note": "",
        },
    ]


def seed_demo_offers(base_ts: int) -> list[dict[str, Any]]:
    offer_specs = [
        ("offer_demo_game_loss_1", "q_demo_game_loss", "mentor_game_after_loss", "voice", "现在", "我也经常玩竞技游戏，懂连跪后那种火气。可以先一起吐槽，再聊怎么别继续上头。", "准备聊最近一局我自己怎么止损的。"),
        ("offer_demo_game_loss_2", "q_demo_game_loss", "mentor_mood_listener", "voice", "现在", "我不一定比你懂游戏，但很能接住情绪，可以陪你把这口气吐出来。", "先听你讲完，不急着给建议。"),
        ("offer_demo_breakup_1", "q_demo_breakup_night", "mentor_breakup_recover", "mixed", "今晚 22:30", "我走过很长一段分手反复期，能聊忍不住联系和深夜崩溃那部分。", "会讲我当时怎么处理拉黑、复联和自责。"),
        ("offer_demo_breakup_2", "q_demo_breakup_night", "mentor_mood_listener", "mixed", "明天午休", "我适合做短时陪聊，不会一上来劝你放下，可以先陪你把晚上最难的点讲清楚。", "准备几个让情绪先落地的小问题。"),
        ("offer_demo_layoff_1", "q_demo_layoff_anxiety", "mentor_layoff_recover", "text", "明天午休", "我被裁后重新上岸过，可以聊裁员前信号、简历准备和面试节奏。", "可以按你的岗位帮你拆准备顺序。"),
        ("offer_demo_layoff_2", "q_demo_layoff_anxiety", "mentor_not_resign", "text", "今晚 21:00", "我当时差点裸辞，最后内部转岗。可以给你一个不冲动的视角。", "会先聊怎么判断真实风险。"),
        ("offer_demo_family_1", "q_demo_family_boundary", "mentor_family_boundary", "mixed", "周六下午", "我长期处理过家庭边界拉扯，能聊怎么少解释、怎么设边界。", "准备讲几句我用过的沟通话术。"),
        ("offer_demo_family_2", "q_demo_family_boundary", "mentor_manager_conflict", "mixed", "今晚 20:30", "我擅长边界沟通，虽然场景偏职场，但很多记录事实、减少争辩的方法能迁移。", "可以一起把你最容易吵起来的节点拆开。"),
        ("offer_demo_football_1", "q_demo_football_win", "mentor_football_fan", "voice", "现在", "我也是球迷，懂赢关键比赛后没人聊的憋闷，可以一起复盘关键球。", "准备聊最燃瞬间和后面赛程。"),
        ("offer_demo_football_2", "q_demo_football_win", "mentor_game_after_loss", "voice", "现在", "我主要玩游戏，但也懂赛后那种兴奋上头，能陪你语音聊爽点。", "不懂的球员我会直接问，不装懂。"),
    ]
    return [
        {
            "id": offer_id,
            "created_at": base_ts - idx,
            "question_id": question_id,
            "mentor_id": mentor_id,
            "status": "pending",
            "communication_mode": mode,
            "communication_mode_label": mode_label(mode),
            "available_time": available_time,
            "intro": intro,
            "prep_note": prep_note,
            "demo": True,
        }
        for idx, (offer_id, question_id, mentor_id, mode, available_time, intro, prep_note) in enumerate(offer_specs, start=1)
    ]


def seed_demo_sessions(base_ts: int, mentors_by_id: dict[str, dict[str, Any]], questions_by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    session_specs = [
        ("s_demo_game_loss_1", "q_demo_game_loss", "mentor_game_after_loss", "voice", "你先骂两句这局最离谱的点，我懂。聊完我们再看要不要继续排。"),
        ("s_demo_game_loss_2", "q_demo_game_loss", "mentor_mood_listener", "voice", "我先接住你的火气，不急着讲道理。你说最破防的是哪一波？"),
        ("s_demo_breakup_1", "q_demo_breakup_night", "mentor_breakup_recover", "mixed", "我当时也是晚上最容易反复。你可以先说今晚最想联系他的那个瞬间。"),
        ("s_demo_breakup_2", "q_demo_breakup_night", "mentor_mood_listener", "mixed", "你不用整理得很清楚，先把今晚最堵的那句话发出来就行。"),
        ("s_demo_layoff_1", "q_demo_layoff_anxiety", "mentor_layoff_recover", "text", "我可以按裁员信号、简历、投递节奏三块陪你拆，不会吓唬你。"),
        ("s_demo_layoff_2", "q_demo_layoff_anxiety", "mentor_not_resign", "text", "先别急着裸辞，我们可以一起判断是真风险还是情绪被传闻带走了。"),
        ("s_demo_family_1", "q_demo_family_boundary", "mentor_family_boundary", "mixed", "家庭边界这事很磨人。你可以先讲最近一次吵起来的具体场景。"),
        ("s_demo_family_2", "q_demo_family_boundary", "mentor_manager_conflict", "mixed", "我会更偏方法：少解释、留事实、设边界。你先说最卡的一句话是什么。"),
        ("s_demo_football_1", "q_demo_football_win", "mentor_football_fan", "voice", "赢关键比赛真的睡不着。先说今晚你觉得最燃的是哪一球？"),
        ("s_demo_football_2", "q_demo_football_win", "mentor_game_after_loss", "voice", "虽然我更偏游戏，但懂那种赢了想找人复盘的兴奋。来，先讲爽点。"),
    ]
    sessions: list[dict[str, Any]] = []
    for idx, (session_id, question_id, mentor_id, mode, opener) in enumerate(session_specs, start=1):
        question = questions_by_id.get(question_id)
        mentor = mentors_by_id.get(mentor_id)
        if not question or not mentor:
            continue
        created = base_ts - idx
        sessions.append(
            {
                "id": session_id,
                "created_at": created,
                "expires_at": base_ts + SESSION_SECONDS + idx * 30,
                "status": "active",
                "scheduled_time": "",
                "match_timing": question.get("match_timing", "instant"),
                "match_timing_label": match_timing_label(question.get("match_timing", "instant")),
                "question_id": question_id,
                "mentor_id": mentor_id,
                "communication_mode": mode,
                "communication_mode_label": mode_label(mode),
                "question": question,
                "mentor": mentor,
                "messages": [
                    {
                        "id": f"m_{session_id}_system",
                        "created_at": created,
                        "role": "system",
                        "text": f"测试即时轻聊已加载。当前沟通方式：{mode_label(mode)}。",
                        "type": "text",
                    },
                    {
                        "id": f"m_{session_id}_seeker",
                        "created_at": created + 1,
                        "role": "seeker",
                        "text": question.get("clean_question", question.get("raw_text", "")),
                        "type": "text",
                    },
                    {
                        "id": f"m_{session_id}_mentor",
                        "created_at": created + 2,
                        "role": "mentor",
                        "text": opener,
                        "type": "text",
                    },
                ],
                "rating": 0,
                "rating_comment": "",
                "demo": True,
            }
        )
    return sessions


class PeerSupportStore:
    def __init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not MENTORS_PATH.exists():
            write_json(MENTORS_PATH, seed_mentors())
        for path, default in [
            (QUESTIONS_PATH, []),
            (SESSIONS_PATH, []),
            (REPORTS_PATH, []),
            (OFFERS_PATH, []),
        ]:
            if not path.exists():
                write_json(path, default)
        self.ensure_demo_data()

    def ensure_demo_data(self) -> None:
        base_ts = now_ts()

        questions = self.questions()
        demo_questions = seed_demo_questions(base_ts)
        questions_by_id = {item.get("id"): idx for idx, item in enumerate(questions)}
        changed = False
        for question in demo_questions:
            existing_idx = questions_by_id.get(question["id"])
            if existing_idx is None:
                questions.append(question)
            else:
                questions[existing_idx] = question
            changed = True
        if changed:
            self.save_questions(questions)

        offers = self.offers()
        demo_offers = seed_demo_offers(base_ts)
        offers_by_id = {item.get("id"): idx for idx, item in enumerate(offers)}
        changed = False
        for offer in demo_offers:
            existing_idx = offers_by_id.get(offer["id"])
            if existing_idx is None:
                offers.append(offer)
            else:
                offers[existing_idx] = offer
            changed = True
        if changed:
            self.save_offers(offers)

        mentors_by_id = {mentor["id"]: mentor for mentor in self.mentors()}
        questions_by_id_payload = {question["id"]: question for question in self.questions()}
        sessions = self.sessions()
        demo_sessions = seed_demo_sessions(base_ts, mentors_by_id, questions_by_id_payload)
        sessions_by_id = {item.get("id"): idx for idx, item in enumerate(sessions)}
        changed = False
        for session in demo_sessions:
            existing_idx = sessions_by_id.get(session["id"])
            if existing_idx is None:
                sessions.append(session)
            else:
                sessions[existing_idx] = session
            changed = True
        if changed:
            self.save_sessions(sessions)

    def mentors(self) -> list[dict[str, Any]]:
        mentors = read_json(MENTORS_PATH, [])
        changed = False
        existing_ids = {mentor.get("id") for mentor in mentors}
        for seed in seed_mentors():
            if seed["id"] not in existing_ids:
                mentors.append(seed)
                changed = True
        for mentor in mentors:
            if "available_modes" not in mentor:
                mentor["available_modes"] = ["text", "mixed"]
                changed = True
        if changed:
            self.save_mentors(mentors)
        return mentors

    def save_mentors(self, mentors: list[dict[str, Any]]) -> None:
        write_json(MENTORS_PATH, mentors)

    def questions(self) -> list[dict[str, Any]]:
        return read_json(QUESTIONS_PATH, [])

    def save_questions(self, questions: list[dict[str, Any]]) -> None:
        write_json(QUESTIONS_PATH, questions)

    def sessions(self) -> list[dict[str, Any]]:
        return read_json(SESSIONS_PATH, [])

    def save_sessions(self, sessions: list[dict[str, Any]]) -> None:
        write_json(SESSIONS_PATH, sessions)

    def reports(self) -> list[dict[str, Any]]:
        return read_json(REPORTS_PATH, [])

    def save_reports(self, reports: list[dict[str, Any]]) -> None:
        write_json(REPORTS_PATH, reports)

    def offers(self) -> list[dict[str, Any]]:
        return read_json(OFFERS_PATH, [])

    def save_offers(self, offers: list[dict[str, Any]]) -> None:
        write_json(OFFERS_PATH, offers)

    def add_question(self, question: dict[str, Any]) -> dict[str, Any]:
        questions = self.questions()
        questions.append(question)
        self.save_questions(questions)
        return question

    def add_session(self, session: dict[str, Any]) -> dict[str, Any]:
        sessions = self.sessions()
        sessions.append(session)
        self.save_sessions(sessions)
        return session

    def update_session(self, session: dict[str, Any]) -> dict[str, Any]:
        sessions = self.sessions()
        for idx, item in enumerate(sessions):
            if item["id"] == session["id"]:
                sessions[idx] = session
                self.save_sessions(sessions)
                return session
        sessions.append(session)
        self.save_sessions(sessions)
        return session

    def update_question(self, question: dict[str, Any]) -> dict[str, Any]:
        questions = self.questions()
        for idx, item in enumerate(questions):
            if item["id"] == question["id"]:
                questions[idx] = question
                self.save_questions(questions)
                return question
        questions.append(question)
        self.save_questions(questions)
        return question

    def add_offer(self, offer: dict[str, Any]) -> dict[str, Any]:
        offers = self.offers()
        offers.append(offer)
        self.save_offers(offers)
        return offer

    def update_offer(self, offer: dict[str, Any]) -> dict[str, Any]:
        offers = self.offers()
        for idx, item in enumerate(offers):
            if item["id"] == offer["id"]:
                offers[idx] = offer
                self.save_offers(offers)
                return offer
        offers.append(offer)
        self.save_offers(offers)
        return offer

    def get_question(self, question_id: str) -> dict[str, Any] | None:
        return next((item for item in self.questions() if item["id"] == question_id), None)

    def get_mentor(self, mentor_id: str) -> dict[str, Any] | None:
        return next((item for item in self.mentors() if item["id"] == mentor_id), None)

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        return next((item for item in self.sessions() if item["id"] == session_id), None)

    def get_offer(self, offer_id: str) -> dict[str, Any] | None:
        return next((item for item in self.offers() if item["id"] == offer_id), None)


class QuestionStructurer:
    def structure(self, raw_text: str, topic_type: str, category: str, context: str) -> dict[str, Any]:
        raw_text = normalize_text(raw_text)
        context = normalize_text(context)
        topic_type = topic_type if topic_type in TOPIC_GROUPS else "具体问题"
        llm_result = self._structure_with_llm(raw_text, topic_type, category, context)
        if llm_result:
            return llm_result
        return self._structure_locally(raw_text, topic_type, category, context)

    def _structure_with_llm(self, raw_text: str, topic_type: str, category: str, context: str) -> dict[str, Any] | None:
        api_key = os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY")
        model = os.getenv("OPENAI_MODEL") or os.getenv("LLM_MODEL")
        base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        if not api_key or not model:
            return None

        prompt = f"""
你是“过来人/同路人”轻社交产品的问题整理器。请把用户混乱的表达整理成可以匹配普通人经历、当下情绪或场景同频者的结构化 JSON。
注意：这里不是专家咨询，也不是严肃问答；重点是普通人之间接地气的经历分享、情绪共鸣和短时轻聊。

沟通类型：{topic_type or "未选择"}
具体分类：{category or "未选择"}
用户补充细节：{context or "无"}
原始问题：{raw_text}

输出 JSON 字段：
summary: 一句话概括用户真正想找人聊什么
clean_question: 给过来人/同路人看的清晰表达
clarified_questions: 3-5 个适合开聊的问题或话题
tags: 3-6 个匹配标签
need_types: 需要匹配哪几类过来人、同路人或当下同频者
risk_level: low / medium / high
safety_note: 如果有风险，给出边界提醒；没有则为空字符串
""".strip()
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "你只输出 JSON，不要输出 Markdown。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))
            return json.loads(data["choices"][0]["message"]["content"])
        except Exception:
            return None

    def _structure_locally(self, raw_text: str, topic_type: str, category: str, context: str) -> dict[str, Any]:
        tags = self._extract_tags(raw_text, topic_type, category, context)
        risk = "high" if contains_risk(f"{raw_text}\n{context}") else "low"
        category_label = category if category in ALL_CATEGORIES else self._guess_category(raw_text)
        summary = self._summary(raw_text, category_label)
        clean_question = self._clean_question(topic_type, category_label, summary)
        clarified = self._clarified_questions(topic_type, category_label)
        return {
            "summary": summary,
            "clean_question": clean_question,
            "clarified_questions": clarified,
            "tags": tags,
            "need_types": self._need_types(topic_type, category_label),
            "risk_level": risk,
            "safety_note": BOUNDARY_NOTE if risk == "high" else "",
        }

    def _extract_tags(self, raw_text: str, topic_type: str, category: str, context: str) -> list[str]:
        text = f"{raw_text}\n{topic_type}\n{category}\n{context}"
        tags: list[str] = []
        keyword_map = {
            "职场": ["裸辞", "辞职", "离职", "转行", "被裁", "领导", "同事", "面试", "简历", "工作"],
            "裸辞": ["裸辞", "辞职", "离职", "不想干"],
            "转行": ["转行", "换行业", "跨行", "转岗"],
            "被裁": ["被裁", "裁员", "赔偿", "优化"],
            "职场关系": ["领导", "同事", "甩锅", "打压", "PUA", "职场关系"],
            "找工作焦虑": ["找工作", "面试", "简历", "投递", "空窗"],
            "失恋": ["失恋", "分手", "前任", "走出来", "复合"],
            "家庭关系": ["父母", "家庭", "亲戚", "边界", "催婚", "吵架"],
            "亲密关系": ["暧昧", "恋爱", "伴侣", "冷淡", "忽冷忽热"],
            "学业考试": ["考试", "考研", "挂科", "复习", "成绩"],
            "城市生活": ["搬家", "独居", "北漂", "沪漂", "新城市"],
            "开心": ["开心", "高兴", "好事", "分享"],
            "难过": ["难过", "委屈", "想哭", "失落"],
            "焦虑": ["焦虑", "慌", "担心", "压力"],
            "愤怒": ["愤怒", "生气", "气死", "烦"],
            "孤独": ["孤独", "没人说", "一个人", "无聊"],
            "兴奋": ["兴奋", "睡不着", "太爽", "赢了"],
            "游戏失败后": ["游戏", "输了", "连跪", "队友", "排位"],
            "喜欢的球队赢了": ["世界杯", "球队", "赢了", "进球", "比赛"],
            "刚搬到新城市": ["刚搬", "新城市", "不认识人", "租房"],
            "加班后": ["加班", "下班", "累", "通勤"],
            "考试结束": ["考试结束", "考完", "出分"],
            "深夜睡不着": ["深夜", "睡不着", "失眠"],
            "周末无聊": ["周末", "无聊", "没人约"],
        }
        for tag, words in keyword_map.items():
            if category == tag or any(word in text for word in words):
                tags.append(tag)
        if "钱" in text or "存款" in text:
            tags.append("现金流")
        if "后悔" in text:
            tags.append("后悔风险")
        if not tags:
            tags.append(category if category else topic_type)
        return list(dict.fromkeys(tags))[:6]

    def _guess_category(self, text: str) -> str:
        for category in ALL_CATEGORIES:
            if category in self._extract_tags(text, "具体问题", category, ""):
                return category
        return "具体问题"

    def _summary(self, raw_text: str, category: str) -> str:
        clean = re.sub(r"\s+", " ", raw_text).strip()
        clean = clean[:42] + ("..." if len(clean) > 42 else "")
        if clean:
            return clean
        return f"{category}这件事应该怎么判断"

    def _clean_question(self, topic_type: str, category: str, summary: str) -> str:
        if topic_type == "情绪":
            return f"我现在主要是「{summary}」这种状态，想找一个能接住这种情绪、愿意听我说几分钟的人。"
        if topic_type == "场景":
            return f"我刚经历了「{summary}」这个场景，想找一个同频的人即时聊聊、分享或吐槽一下。"
        return f"我正在遇到「{summary}」，想听听经历过类似情况的人当时怎么判断、踩过什么坑、如果重来会怎么做。"

    def _clarified_questions(self, topic_type: str, category: str) -> list[str]:
        templates = {
            "职场": ["你当时最先判断的关键点是什么？", "有哪些坑是事后才知道的？", "如果重来一次会怎么处理？", "我现在最该先做哪一步？"],
            "失恋": ["你当时最难熬的是哪个阶段？", "怎么减少反复联系和自责？", "什么信号说明自己在变好？", "哪些事当时做了反而更痛？"],
            "家庭关系": ["你当时怎么设边界？", "哪些话术能减少冲突？", "什么时候该少解释？", "怎么保护自己的情绪？"],
            "焦虑": ["你现在最担心的具体是什么？", "你希望对方听你说，还是帮你一起拆问题？", "有什么能让你今晚先稳定一点？"],
            "难过": ["你想先把发生的事讲出来吗？", "你希望被安慰还是被陪着沉默一会？", "这件事最刺痛你的点是什么？"],
            "开心": ["你最想分享哪个瞬间？", "这件事为什么对你这么重要？", "你想找人一起庆祝还是复盘？"],
            "游戏失败后": ["你是想吐槽队友，还是想复盘自己？", "最破防的是哪一局？", "要不要先聊几分钟降降火？"],
            "喜欢的球队赢了": ["你最想回味哪个瞬间？", "谁是你这场 MVP？", "你是想激情聊球还是找人一起庆祝？"],
        }
        if category in templates:
            return templates[category]
        if topic_type == "情绪":
            return ["你现在最强烈的感受是什么？", "你希望对方怎么陪你？", "这件事情最触动你的点是什么？", "聊完后你希望状态变成什么样？"]
        if topic_type == "场景":
            return ["这个场景刚发生了什么？", "你是想分享、吐槽还是复盘？", "你希望找同好还是找旁观者？", "聊完后你想继续还是自动消失？"]
        return ["你当时遇到过类似情况吗？", "你是怎么判断的？", "最有用的一步是什么？", "如果重来你会避开什么坑？"]

    def _need_types(self, topic_type: str, category: str) -> list[str]:
        mapping = {
            "职场": ["经历过类似职场选择的人", "能讲真实过程的人", "能给反面视角的人"],
            "失恋": ["从失恋里走出来的人", "能接住反复情绪的人", "不劝你立刻做决定的人"],
            "家庭关系": ["处理过家庭边界的人", "能讲沟通方法的人", "不鼓动极端对抗的人"],
            "游戏失败后": ["同样玩游戏的人", "能一起吐槽的人", "能帮你降火的人"],
            "喜欢的球队赢了": ["同队球迷", "愿意激情聊球的人", "能一起庆祝的人"],
        }
        if category in mapping:
            return mapping[category]
        if topic_type == "情绪":
            return ["能接住这种情绪的人", "愿意短时陪聊的人", "不评判的人"]
        if topic_type == "场景":
            return ["同频的人", "刚好懂这个场景的人", "可以即时分享的人"]
        return ["经历过类似问题的人", "能讲真实过程的人"]


class Matcher:
    def match(self, question: dict[str, Any], mentors: list[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
        tags = set(question.get("tags", []))
        category = question.get("category", "")
        communication_mode = normalize_mode(question.get("communication_mode", "text"))
        scored: list[tuple[float, dict[str, Any], list[str]]] = []
        for mentor in mentors:
            if not mentor_supports_mode(mentor, communication_mode):
                continue
            reasons: list[str] = []
            score = 0.0
            mentor_topics = set(mentor.get("willing_topics", []))
            mentor_exp = set(mentor.get("experiences", []))
            overlap = tags & (mentor_topics | mentor_exp)
            score += len(overlap) * 22
            if overlap:
                reasons.append(f"经历标签匹配：{'、'.join(sorted(overlap))}")
            if category and category in mentor_topics:
                score += 25
                reasons.append(f"愿意聊「{category}」")
            if mentor.get("online"):
                score += 10
                reasons.append("当前可接入")
            if communication_mode != "text":
                score += 8
                reasons.append(f"接受{mode_label(communication_mode)}沟通")
            score += float(mentor.get("rating", 0)) * 5
            score += min(10, int(mentor.get("helped", 0)) / 5)
            if not reasons:
                reasons.append("可提供一个不同视角")
            mentor_payload = dict(mentor)
            mentor_payload["match_score"] = round(score, 1)
            mentor_payload["match_reasons"] = reasons[:3]
            scored.append((score, mentor_payload, reasons))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:limit]]


class PeerSupportApp:
    def __init__(self) -> None:
        self.store = PeerSupportStore()
        self.structurer = QuestionStructurer()
        self.matcher = Matcher()

    def health(self) -> dict[str, Any]:
        sessions = self.store.sessions()
        reports = self.store.reports()
        completed = [item for item in sessions if item.get("status") == "closed"]
        helpful = [item for item in completed if item.get("rating", 0) >= 4]
        open_questions = [item for item in self.store.questions() if item.get("status", "open") == "open"]
        pending_offers = [item for item in self.store.offers() if item.get("status") == "pending"]
        return {
            "ok": True,
            "mentors": len(self.store.mentors()),
            "questions": len(self.store.questions()),
            "open_questions": len(open_questions),
            "pending_offers": len(pending_offers),
            "sessions": len(sessions),
            "completed": len(completed),
            "blocked_count": len(reports),
            "helpful_rate": round(len(helpful) / max(1, len(completed)), 2),
        }

    def create_question(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_text = normalize_text(payload.get("raw_text", ""))
        topic_type = payload.get("topic_type", "具体问题")
        topic_type = topic_type if topic_type in TOPIC_GROUPS else "具体问题"
        category = payload.get("category", "")
        context = normalize_text(payload.get("context", ""))
        communication_mode = normalize_mode(payload.get("communication_mode", "text"))
        match_timing = normalize_match_timing(payload.get("match_timing", "instant"))
        appointment_time = normalize_text(payload.get("appointment_time", ""))
        bounty_note = normalize_text(payload.get("bounty_note", ""))
        prepared_questions = split_tags(payload.get("prepared_questions", ""))
        if not raw_text:
            raise ValueError("请先写下你想聊什么")
        structured = self.structurer.structure(raw_text, topic_type, category, context)
        question = {
            "id": make_id("q", raw_text),
            "created_at": now_ts(),
            "raw_text": raw_text,
            "topic_type": topic_type,
            "category": category or structured.get("tags", [topic_type])[0],
            "context": context,
            "communication_mode": communication_mode,
            "communication_mode_label": mode_label(communication_mode),
            "match_timing": match_timing,
            "match_timing_label": match_timing_label(match_timing),
            "appointment_time": appointment_time,
            "bounty_note": bounty_note,
            "prepared_questions": prepared_questions,
            "status": "open",
            **structured,
        }
        matches = self.matcher.match(question, self.store.mentors(), limit=3)
        question["recommended_mentor_ids"] = [mentor["id"] for mentor in matches]
        self.store.add_question(question)
        return {"question": question, "matches": matches, "boundary_note": BOUNDARY_NOTE}

    def create_session(self, payload: dict[str, Any]) -> dict[str, Any]:
        question_id = payload.get("question_id", "")
        mentor_id = payload.get("mentor_id", "")
        requested_mode = payload.get("communication_mode", "")
        scheduled_time = normalize_text(payload.get("scheduled_time", ""))
        question = self.store.get_question(question_id)
        mentor = self.store.get_mentor(mentor_id)
        if not question:
            raise ValueError("这条想聊不存在")
        if not mentor:
            raise ValueError("过来人不存在")
        communication_mode = normalize_mode(requested_mode or question.get("communication_mode", "text"))
        if not mentor_supports_mode(mentor, communication_mode):
            raise ValueError(f"这位过来人暂不接受{mode_label(communication_mode)}沟通，请换一种方式或选择其他过来人")
        created = now_ts()
        scheduled_time = scheduled_time or question.get("appointment_time", "")
        match_timing = normalize_match_timing(question.get("match_timing", "instant"))
        status = "scheduled" if scheduled_time and match_timing in {"scheduled", "flexible"} else "active"
        session = {
            "id": make_id("s", f"{question_id}:{mentor_id}"),
            "created_at": created,
            "expires_at": created + SESSION_SECONDS,
            "status": status,
            "scheduled_time": scheduled_time,
            "match_timing": match_timing,
            "match_timing_label": match_timing_label(match_timing),
            "question_id": question_id,
            "mentor_id": mentor_id,
            "communication_mode": communication_mode,
            "communication_mode_label": mode_label(communication_mode),
            "question": question,
            "mentor": mentor,
            "messages": [
                {
                    "id": make_id("m", "system"),
                    "created_at": created,
                    "role": "system",
                    "text": (
                        f"{'预约轻聊已创建' if status == 'scheduled' else '15 分钟即时轻聊开始'}。"
                        f"当前沟通方式：{mode_label(communication_mode)}。"
                        f"{'预约时间：' + scheduled_time + '。' if scheduled_time else ''}"
                        "建议先讲经历，再讲判断，不替对方做决定。"
                    ),
                }
            ],
            "rating": 0,
            "rating_comment": "",
        }
        question["status"] = "matched"
        self.store.update_question(question)
        return {"session": self.store.add_session(session)}

    def open_questions(self) -> dict[str, Any]:
        offers = self.store.offers()
        mentors_by_id = {mentor["id"]: mentor for mentor in self.store.mentors()}
        open_items: list[dict[str, Any]] = []
        for question in self.store.questions():
            if question.get("status", "open") != "open":
                continue
            question_offers = []
            for offer in offers:
                if offer.get("question_id") != question["id"] or offer.get("status") != "pending":
                    continue
                mentor = mentors_by_id.get(offer.get("mentor_id", ""))
                item = dict(offer)
                item["mentor"] = mentor
                question_offers.append(item)
            open_items.append({**question, "offers": question_offers})
        open_items.sort(key=lambda item: item.get("created_at", 0), reverse=True)
        return {"questions": open_items}

    def demo_sessions(self) -> dict[str, Any]:
        sessions = [
            session
            for session in self.store.sessions()
            if session.get("demo") and str(session.get("id", "")).startswith("s_demo_")
        ]
        sessions.sort(key=lambda item: item.get("created_at", 0), reverse=True)
        return {"sessions": sessions[:10]}

    def trusted_mentors(self) -> dict[str, Any]:
        reported_session_ids = {item.get("session_id") for item in self.store.reports()}
        mentors_by_id = {mentor["id"]: mentor for mentor in self.store.mentors()}
        trusted: dict[str, dict[str, Any]] = {}
        for session in sorted(self.store.sessions(), key=lambda item: item.get("created_at", 0), reverse=True):
            if session.get("id") in reported_session_ids:
                continue
            mentor_id = session.get("mentor_id", "")
            mentor = mentors_by_id.get(mentor_id)
            if not mentor:
                continue
            rating = int(session.get("rating", 0) or 0)
            if session.get("status") == "closed" and rating and rating < 4:
                continue
            if mentor_id in trusted:
                continue
            item = dict(mentor)
            item["last_session_id"] = session.get("id", "")
            item["last_topic"] = session.get("question", {}).get("summary", "")
            item["last_chat_at"] = session.get("created_at", 0)
            item["relationship_label"] = "评价不错" if rating >= 4 else "最近聊过"
            if session.get("demo"):
                item["relationship_label"] = "可复聊测试"
            trusted[mentor_id] = item

        for mentor in self.store.mentors():
            if mentor.get("saved_by_user") and mentor["id"] not in trusted:
                item = dict(mentor)
                item["last_session_id"] = ""
                item["last_topic"] = "你手动保存的人"
                item["last_chat_at"] = 0
                item["relationship_label"] = "已保存"
                trusted[mentor["id"]] = item

        items = list(trusted.values())
        items.sort(key=lambda item: (item.get("last_chat_at", 0), item.get("rating", 0)), reverse=True)
        return {"mentors": items}

    def recent_records(self) -> dict[str, Any]:
        reported_session_ids = {item.get("session_id") for item in self.store.reports()}
        sessions = []
        for session in sorted(self.store.sessions(), key=lambda item: item.get("created_at", 0), reverse=True):
            if session.get("id") in reported_session_ids:
                continue
            sessions.append(session)
        return {"sessions": sessions[:20]}

    def create_offer(self, payload: dict[str, Any]) -> dict[str, Any]:
        question = self.store.get_question(payload.get("question_id", ""))
        mentor = self.store.get_mentor(payload.get("mentor_id", ""))
        if not question:
            raise ValueError("这条想聊不存在")
        if not mentor:
            raise ValueError("过来人不存在")
        proposed_mode = normalize_mode(payload.get("communication_mode", question.get("communication_mode", "text")))
        if not mentor_supports_mode(mentor, proposed_mode):
            raise ValueError(f"这位过来人/同路人暂时不聊{mode_label(proposed_mode)}")
        offer = {
            "id": make_id("offer", f"{question['id']}:{mentor['id']}"),
            "created_at": now_ts(),
            "question_id": question["id"],
            "mentor_id": mentor["id"],
            "status": "pending",
            "communication_mode": proposed_mode,
            "communication_mode_label": mode_label(proposed_mode),
            "available_time": normalize_text(payload.get("available_time", "")),
            "intro": normalize_text(payload.get("intro", "")) or "我有类似经历，可以聊聊当时怎么处理。",
            "prep_note": normalize_text(payload.get("prep_note", "")),
        }
        return {"offer": self.store.add_offer(offer), "mentor": mentor}

    def accept_offer(self, payload: dict[str, Any]) -> dict[str, Any]:
        offer = self.store.get_offer(payload.get("offer_id", ""))
        if not offer:
            raise ValueError("这个举手记录不存在")
        if offer.get("status") != "pending":
            raise ValueError("这个举手记录已经不可选择")
        offer["status"] = "accepted"
        offer["accepted_at"] = now_ts()
        self.store.update_offer(offer)
        session_payload = {
            "question_id": offer["question_id"],
            "mentor_id": offer["mentor_id"],
            "communication_mode": offer.get("communication_mode", "text"),
            "scheduled_time": payload.get("scheduled_time") or offer.get("available_time", ""),
        }
        session = self.create_session(session_payload)["session"]
        session["accepted_offer"] = offer
        self.store.update_session(session)
        return {"session": session, "offer": offer}

    def book_offer_for_me(self, payload: dict[str, Any]) -> dict[str, Any]:
        offer = self.store.get_offer(payload.get("offer_id", ""))
        if not offer:
            raise ValueError("这个举手记录不存在")
        if offer.get("status") != "pending":
            raise ValueError("这个举手记录当前不可约")
        source_question = self.store.get_question(offer.get("question_id", ""))
        mentor = self.store.get_mentor(offer.get("mentor_id", ""))
        if not source_question:
            raise ValueError("原想聊不存在")
        if not mentor:
            raise ValueError("过来人不存在")

        communication_mode = normalize_mode(
            payload.get("communication_mode")
            or offer.get("communication_mode")
            or source_question.get("communication_mode", "text")
        )
        if not mentor_supports_mode(mentor, communication_mode):
            raise ValueError(f"这位过来人/同路人暂时不聊{mode_label(communication_mode)}")

        personal_note = normalize_text(payload.get("personal_note", ""))
        prepared_questions = split_tags(payload.get("prepared_questions", ""))
        source_summary = source_question.get("summary") or source_question.get("raw_text", "")
        forked_question = dict(source_question)
        forked_question.update(
            {
                "id": make_id("q", f"book:{source_question['id']}:{mentor['id']}"),
                "created_at": now_ts(),
                "status": "open",
                "source_question_id": source_question["id"],
                "source_offer_id": offer["id"],
                "source_action": "我也想约这个人",
                "communication_mode": communication_mode,
                "communication_mode_label": mode_label(communication_mode),
                "recommended_mentor_ids": [mentor["id"]],
            }
        )
        if personal_note:
            forked_question["raw_text"] = personal_note
            forked_question["summary"] = personal_note[:42] + ("..." if len(personal_note) > 42 else "")
            forked_question["clean_question"] = f"我也有类似问题：{personal_note}"
            existing_context = normalize_text(forked_question.get("context", ""))
            forked_question["context"] = (
                f"{existing_context}\n\n我的补充：{personal_note}".strip()
                if existing_context
                else f"我的补充：{personal_note}"
            )
        else:
            forked_question["summary"] = f"我也想聊：{source_summary}"[:42]
            forked_question["clean_question"] = (
                "我也遇到类似情况，想单独约这位举手的人聊聊："
                f"{source_question.get('clean_question') or source_question.get('raw_text', '')}"
            )
        if prepared_questions:
            forked_question["prepared_questions"] = prepared_questions

        self.store.add_question(forked_question)
        session = self.create_session(
            {
                "question_id": forked_question["id"],
                "mentor_id": offer["mentor_id"],
                "communication_mode": communication_mode,
                "scheduled_time": payload.get("scheduled_time") or offer.get("available_time", ""),
            }
        )["session"]
        session["source_offer"] = offer
        session["source_question_id"] = source_question["id"]
        session["messages"].append(
            {
                "id": make_id("m", "book_offer_for_me"),
                "created_at": now_ts(),
                "role": "system",
                "text": "这是你从别人的想聊里看到合适的举手人后，单独发起的一次相似问题轻聊；不会占用原发布人的选择。",
            }
        )
        self.store.update_session(session)
        return {"session": session, "offer": offer, "question": forked_question}

    def add_message(self, payload: dict[str, Any]) -> dict[str, Any]:
        session = self.store.get_session(payload.get("session_id", ""))
        if not session:
            raise ValueError("轻聊不存在")
        text = normalize_text(payload.get("text", ""))
        role = payload.get("role", "seeker")
        if not text:
            raise ValueError("消息不能为空")
        message = {
            "id": make_id("m", text),
            "created_at": now_ts(),
            "role": role if role in {"seeker", "mentor", "system"} else "seeker",
            "text": text,
            "type": "text",
            "flagged": contains_risk(text),
        }
        session["messages"].append(message)
        if message["flagged"]:
            session["messages"].append(
                {
                    "id": make_id("m", "risk"),
                    "created_at": now_ts(),
                    "role": "system",
                    "text": BOUNDARY_NOTE,
                }
            )
        self.store.update_session(session)
        return {"session": session, "message": message}

    def add_audio_message(self, payload: dict[str, Any]) -> dict[str, Any]:
        session = self.store.get_session(payload.get("session_id", ""))
        if not session:
            raise ValueError("轻聊不存在")
        if normalize_mode(session.get("communication_mode", "text")) == "text":
            raise ValueError("当前轻聊是文字模式，不能发送语音")

        role = payload.get("role", "seeker")
        if role not in {"seeker", "mentor"}:
            role = "seeker"
        audio_bytes, mime_type, extension = parse_audio_data_url(payload.get("data_url", ""))
        session_dir = AUDIO_DIR / session["id"]
        session_dir.mkdir(parents=True, exist_ok=True)
        message_id = make_id("m", f"{session['id']}:{role}:audio")
        filename = f"{message_id}{extension}"
        audio_path = session_dir / filename
        audio_path.write_bytes(audio_bytes)
        duration = float(payload.get("duration", 0) or 0)
        message = {
            "id": message_id,
            "created_at": now_ts(),
            "role": role,
            "type": "audio",
            "text": payload.get("caption", "") or f"{mode_label(session.get('communication_mode', 'voice'))}留言",
            "audio_url": f"/media/{session['id']}/{filename}",
            "mime_type": mime_type,
            "duration": round(duration, 1),
            "flagged": False,
        }
        session["messages"].append(message)
        self.store.update_session(session)
        return {"session": session, "message": message}

    def get_session_state(self, session_id: str) -> dict[str, Any]:
        session = self.store.get_session(session_id)
        if not session:
            raise ValueError("轻聊不存在")
        return {"session": session}

    def update_call_signal(self, payload: dict[str, Any]) -> dict[str, Any]:
        session = self.store.get_session(payload.get("session_id", ""))
        if not session:
            raise ValueError("轻聊不存在")
        if normalize_mode(session.get("communication_mode", "text")) == "text":
            raise ValueError("当前轻聊是文字模式，不能开启实时语音")
        role = payload.get("role", "seeker")
        if role not in {"seeker", "mentor"}:
            raise ValueError("通话身份不正确")
        action = payload.get("action", "")
        call = session.setdefault(
            "call",
            {
                "status": "idle",
                "offer": None,
                "answer": None,
                "candidates": {"seeker": [], "mentor": []},
                "participants": {},
                "updated_at": now_ts(),
            },
        )
        call.setdefault("candidates", {"seeker": [], "mentor": []})
        call.setdefault("participants", {})

        if action == "reset":
            call.update(
                {
                    "status": "idle",
                    "offer": None,
                    "answer": None,
                    "candidates": {"seeker": [], "mentor": []},
                    "participants": {},
                    "updated_at": now_ts(),
                }
            )
        elif action == "join":
            call["participants"][role] = {"joined_at": now_ts()}
            call["status"] = "waiting" if len(call["participants"]) < 2 else "ready"
            call["updated_at"] = now_ts()
        elif action == "offer":
            call["offer"] = payload.get("description")
            call["status"] = "offer_sent"
            call["updated_at"] = now_ts()
        elif action == "answer":
            call["answer"] = payload.get("description")
            call["status"] = "connected"
            call["updated_at"] = now_ts()
        elif action == "candidate":
            candidate = payload.get("candidate")
            if candidate:
                call["candidates"].setdefault(role, []).append(
                    {
                        "id": make_id("ice", role),
                        "role": role,
                        "candidate": candidate,
                        "created_at": now_ts(),
                    }
                )
                call["updated_at"] = now_ts()
        elif action == "end":
            call["status"] = "ended"
            call["updated_at"] = now_ts()
        else:
            raise ValueError("未知通话信令动作")

        session["call"] = call
        self.store.update_session(session)
        return {"session": session, "call": call}

    def finish_session(self, payload: dict[str, Any]) -> dict[str, Any]:
        session = self.store.get_session(payload.get("session_id", ""))
        if not session:
            raise ValueError("轻聊不存在")
        session["status"] = "closed"
        session["closed_at"] = now_ts()
        session["rating"] = int(payload.get("rating", 0) or 0)
        session["rating_comment"] = normalize_text(payload.get("comment", ""))
        session["summary"] = self.summarize_session(session)
        self.store.update_session(session)
        return {"session": session}

    def summarize_session(self, session: dict[str, Any]) -> dict[str, Any]:
        user_lines = [m["text"] for m in session.get("messages", []) if m.get("role") == "seeker"]
        mentor_lines = [m["text"] for m in session.get("messages", []) if m.get("role") == "mentor"]
        next_steps = [
            "把对方讲到的经历拆成事实、判断、结果三部分，不直接照搬结论。",
            "给自己 24 小时缓冲，再做高成本决定。",
            "如果涉及合同、赔偿、医疗或心理危机，还是要找专业人士确认。",
        ]
        return {
            "user_focus": user_lines[-1] if user_lines else session.get("question", {}).get("summary", ""),
            "mentor_shared": mentor_lines[-1] if mentor_lines else "本次还没有过来人回复。",
            "next_steps": next_steps,
        }

    def create_mentor(self, payload: dict[str, Any]) -> dict[str, Any]:
        mentors = self.store.mentors()
        mentor = {
            "id": make_id("mentor", payload.get("headline", "")),
            "name": normalize_text(payload.get("name", "")) or "匿名过来人",
            "headline": normalize_text(payload.get("headline", "")) or "愿意分享真实经历",
            "experiences": split_tags(payload.get("experiences", "")),
            "willing_topics": split_tags(payload.get("willing_topics", "")),
            "not_topics": split_tags(payload.get("not_topics", "")),
            "story": normalize_text(payload.get("story", "")),
            "helped": 0,
            "rating": 4.5,
            "tags": ["新加入"],
            "available_modes": normalize_modes(payload.get("available_modes", ["text", "mixed"])),
            "online": bool(payload.get("online", True)),
            "saved_by_user": True,
        }
        mentors.append(mentor)
        self.store.save_mentors(mentors)
        return {"mentor": mentor}

    def report(self, payload: dict[str, Any]) -> dict[str, Any]:
        reports = self.store.reports()
        report = {
            "id": make_id("report", payload.get("session_id", "")),
            "created_at": now_ts(),
            "session_id": payload.get("session_id", ""),
            "reason": normalize_text(payload.get("reason", "")),
        }
        reports.append(report)
        self.store.save_reports(reports)
        return {"ok": True, "report": report}


def split_tags(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value or "")
    return [item.strip() for item in re.split(r"[,，、\n]", text) if item.strip()]


def normalize_mode(mode: str) -> str:
    mode = (mode or "text").strip()
    return mode if mode in COMMUNICATION_MODES else "text"


def normalize_modes(value: Any) -> list[str]:
    if isinstance(value, str):
        parts = split_tags(value)
    else:
        parts = [str(item).strip() for item in (value or []) if str(item).strip()]
    modes = [normalize_mode(item) for item in parts]
    modes = list(dict.fromkeys(modes))
    return modes or ["text"]


def mode_label(mode: str) -> str:
    return COMMUNICATION_MODES.get(normalize_mode(mode), "文字")


def normalize_match_timing(value: str) -> str:
    value = (value or "instant").strip()
    return value if value in MATCH_TIMING else "instant"


def match_timing_label(value: str) -> str:
    return MATCH_TIMING.get(normalize_match_timing(value), "即时匹配")


def mentor_supports_mode(mentor: dict[str, Any], mode: str) -> bool:
    mode = normalize_mode(mode)
    available = mentor.get("available_modes") or ["text", "mixed"]
    if mode == "mixed":
        return "mixed" in available or ("text" in available and "voice" in available)
    return mode in available or "mixed" in available


APP = PeerSupportApp()


INDEX_HTML = r"""
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>我想和你聊聊</title>
  <style>
    :root {
      --bg: #f7f5ff;
      --panel: rgba(255, 255, 255, 0.92);
      --panel-solid: #ffffff;
      --text: #222033;
      --muted: #77758a;
      --line: #e5e1f2;
      --accent: #7c4dff;
      --accent-dark: #5b35d5;
      --accent-2: #12b8c8;
      --accent-3: #ff6f91;
      --warn: #d94668;
      --soft: #f0ebff;
      --soft-2: #e9fbfb;
      --soft-warn: #fff0f4;
      --shadow: 0 10px 28px rgba(74, 58, 126, 0.10);
      --shadow-strong: 0 24px 70px rgba(74, 58, 126, 0.22);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: "Microsoft YaHei", "Segoe UI", Arial, sans-serif;
      background:
        linear-gradient(145deg, rgba(124, 77, 255, 0.10), rgba(18, 184, 200, 0.08) 38%, rgba(255, 111, 145, 0.08) 72%, rgba(247, 245, 255, 1)),
        var(--bg);
      color: var(--text);
      letter-spacing: 0;
    }
    header {
      height: 56px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      padding: 0 18px;
      border-bottom: 1px solid rgba(229, 225, 242, 0.78);
      background: rgba(255, 255, 255, 0.80);
      backdrop-filter: blur(14px);
      position: sticky;
      top: 0;
      z-index: 20;
    }
    h1 {
      margin: 0;
      font-size: 19px;
      font-weight: 900;
      background: linear-gradient(92deg, var(--accent-dark), var(--accent-2), #8a3ffc);
      -webkit-background-clip: text;
      background-clip: text;
      color: transparent;
    }
    .status {
      color: var(--accent-dark);
      font-size: 13px;
      border: 1px solid var(--line);
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.76);
      padding: 6px 10px;
      white-space: nowrap;
    }
    .app { min-height: calc(100vh - 56px); }
    nav {
      display: flex;
      gap: 8px;
      overflow-x: auto;
      border-bottom: 1px solid rgba(229, 225, 242, 0.72);
      background: rgba(255, 255, 255, 0.72);
      backdrop-filter: blur(14px);
      padding: 10px 16px;
      position: sticky;
      top: 56px;
      z-index: 19;
    }
    .nav-btn {
      width: auto;
      min-height: 40px;
      border: 1px solid transparent;
      background: transparent;
      color: var(--text);
      border-radius: 999px;
      font: inherit;
      text-align: center;
      padding: 0 14px;
      cursor: pointer;
      white-space: nowrap;
    }
    .nav-btn.active {
      background: linear-gradient(135deg, var(--accent), var(--accent-2));
      border-color: transparent;
      color: #fff;
      font-weight: 700;
      box-shadow: 0 8px 22px rgba(124, 77, 255, 0.22);
    }
    main { padding: 18px; max-width: 1360px; width: 100%; margin: 0 auto; }
    .view { display: none; }
    .view.active { display: block; }
    .grid-2 {
      display: grid;
      grid-template-columns: minmax(320px, 0.95fr) minmax(360px, 1.05fr);
      gap: 14px;
    }
    .grid-2.single-column { grid-template-columns: 1fr; }
    .grid-3 {
      display: grid;
      grid-template-columns: repeat(3, minmax(220px, 1fr));
      gap: 12px;
    }
    section, .panel {
      background: var(--panel);
      border: 1px solid rgba(229, 225, 242, 0.92);
      border-radius: 8px;
      min-width: 0;
      box-shadow: var(--shadow);
      backdrop-filter: blur(10px);
    }
    .panel-head {
      min-height: 46px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 12px 14px;
      border-bottom: 1px solid rgba(229, 225, 242, 0.80);
    }
    h2 { margin: 0; font-size: 15px; font-weight: 900; }
    h3 { margin: 0 0 8px; font-size: 14px; font-weight: 850; }
    .panel-body { padding: 14px; }
    label {
      display: block;
      font-size: 13px;
      font-weight: 700;
      margin: 0 0 7px;
    }
    textarea, input, select {
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 8px;
      font: inherit;
      color: var(--text);
      background: rgba(255, 255, 255, 0.94);
      padding: 10px 11px;
      outline: none;
    }
    textarea { min-height: 160px; resize: vertical; line-height: 1.55; }
    textarea:focus, input:focus, select:focus { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(124, 77, 255, 0.14); }
    .field { margin-bottom: 12px; }
    .row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    button {
      border: 1px solid transparent;
      border-radius: 999px;
      background: linear-gradient(135deg, var(--accent), var(--accent-2));
      color: #fff;
      min-height: 38px;
      padding: 0 13px;
      font: inherit;
      font-weight: 700;
      cursor: pointer;
      box-shadow: 0 8px 20px rgba(124, 77, 255, 0.18);
    }
    button.secondary {
      background: rgba(255, 255, 255, 0.86);
      color: var(--text);
      border-color: var(--line);
      box-shadow: none;
    }
    button.warn { background: linear-gradient(135deg, var(--warn), var(--accent-3)); }
    button.icon-btn {
      width: 30px;
      min-height: 30px;
      padding: 0;
      border-color: var(--line);
      background: rgba(255, 255, 255, 0.90);
      color: var(--muted);
      font-size: 18px;
      line-height: 1;
      box-shadow: none;
    }
    button:hover { transform: translateY(-1px); }
    button.icon-btn:hover { color: var(--warn); border-color: #ffd4df; background: var(--soft-warn); }
    button:disabled { opacity: 0.6; cursor: wait; }
    .toolbar { display: flex; flex-wrap: wrap; gap: 9px; align-items: center; margin-top: 10px; }
    .inspiration-chips {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 10px;
    }
    .inspiration-chip {
      width: auto;
      min-height: 30px;
      padding: 0 11px;
      background: rgba(255, 255, 255, 0.78);
      color: var(--accent-dark);
      border-color: var(--line);
      box-shadow: none;
      font-size: 12px;
      font-weight: 800;
    }
    .sub-tabs {
      display: inline-flex;
      gap: 6px;
      padding: 4px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.64);
      margin-bottom: 14px;
    }
    .sub-tab-btn {
      width: auto;
      min-height: 34px;
      padding: 0 12px;
      background: transparent;
      color: var(--text);
      border-color: transparent;
    }
    .sub-tab-btn.active {
      background: linear-gradient(135deg, var(--accent), var(--accent-2));
      color: #fff;
    }
    .my-panel { display: none; }
    .my-panel.active { display: block; }
    .hint { color: var(--muted); font-size: 12px; line-height: 1.5; }
    .badge {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      border-radius: 999px;
      padding: 0 9px;
      background: linear-gradient(135deg, var(--soft), var(--soft-2));
      color: var(--accent-dark);
      font-size: 12px;
      font-weight: 700;
    }
    .warn-box {
      background: linear-gradient(135deg, rgba(255, 240, 244, 0.96), rgba(233, 251, 251, 0.78));
      border: 1px solid #ffd4df;
      color: #773047;
      border-radius: 8px;
      padding: 10px;
      font-size: 13px;
      line-height: 1.5;
      margin-bottom: 12px;
    }
    .mentor-card, .question-card, .metric-card {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.92);
      padding: 12px;
      min-width: 0;
      box-shadow: 0 8px 24px rgba(74, 58, 126, 0.08);
    }
    .question-card.highlight {
      border-color: var(--accent);
      box-shadow: 0 0 0 3px rgba(124, 77, 255, 0.12);
    }
    .question-card.clickable {
      cursor: pointer;
      transition: border-color 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease;
    }
    .question-card.clickable:hover {
      border-color: #c4b7ff;
      box-shadow: 0 12px 30px rgba(74, 58, 126, 0.14);
      transform: translateY(-1px);
    }
    .mentor-card.clickable {
      cursor: pointer;
      transition: border-color 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease;
    }
    .mentor-card.clickable:hover {
      border-color: #c4b7ff;
      box-shadow: 0 12px 30px rgba(74, 58, 126, 0.14);
      transform: translateY(-1px);
    }
    .mentor-card.selected { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(124, 77, 255, 0.10); }
    .mentor-detail {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.72);
      padding: 12px;
      margin-bottom: 12px;
    }
    .mentor-detail-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(180px, 1fr));
      gap: 10px;
      margin-top: 10px;
    }
    .mentor-detail-block {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.88);
      padding: 10px;
      min-width: 0;
    }
    .demo-chat-list { display: grid; gap: 8px; }
    .demo-chat-item {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.92);
      padding: 10px;
    }
    .demo-chat-item button { width: 100%; margin-top: 8px; }
    .masonry-2 {
      column-count: 2;
      column-gap: 12px;
    }
    .masonry-2 > .feed-card {
      break-inside: avoid;
      margin: 0 0 12px;
    }
    .feed-card {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.94);
      min-width: 0;
      overflow: hidden;
      box-shadow: 0 10px 26px rgba(74, 58, 126, 0.10);
    }
    .feed-card.clickable {
      cursor: pointer;
      transition: border-color 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease;
    }
    .feed-card.clickable:hover {
      border-color: #c4b7ff;
      box-shadow: 0 14px 34px rgba(74, 58, 126, 0.16);
      transform: translateY(-1px);
    }
    .feed-card.highlight {
      border-color: var(--accent);
      box-shadow: 0 0 0 3px rgba(124, 77, 255, 0.12);
    }
    .feed-cover {
      min-height: 96px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 12px;
      padding: 12px;
      color: #241f3a;
      background: linear-gradient(135deg, #f1ecff, #e7fbff);
    }
    .feed-cover.scene { background: linear-gradient(135deg, #e7fbff, #fff2d9); }
    .feed-cover.mood { background: linear-gradient(135deg, #fff0f6, #ede9ff); }
    .feed-cover.question { background: linear-gradient(135deg, #eef9f4, #f3edff); }
    .feed-cover.voice { background: linear-gradient(135deg, #ecebff, #ddfbf8); }
    .feed-title {
      font-size: 17px;
      font-weight: 800;
      line-height: 1.35;
    }
    .feed-body { padding: 12px; }
    .feed-meta {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-top: 10px;
      color: var(--muted);
      font-size: 12px;
    }
    .advanced-fields {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.66);
      padding: 0;
      margin-bottom: 12px;
    }
    .advanced-fields summary {
      cursor: pointer;
      min-height: 40px;
      display: flex;
      align-items: center;
      padding: 0 12px;
      font-weight: 700;
      color: var(--text);
    }
    .advanced-fields[open] summary {
      border-bottom: 1px solid var(--line);
    }
    .advanced-fields-body { padding: 12px; }
    .quick-compose {
      position: relative;
    }
    .quick-compose textarea {
      min-height: 118px;
      padding-right: 12px;
      padding-bottom: 60px;
    }
    .quick-compose button {
      position: absolute;
      right: 10px;
      bottom: 10px;
    }
    .modal-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(31, 41, 51, 0.42);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 18px;
      z-index: 30;
    }
    .modal-backdrop.active { display: flex; }
    .modal {
      width: min(980px, 100%);
      max-height: min(86vh, 820px);
      overflow: auto;
      background: rgba(255, 255, 255, 0.96);
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: var(--shadow-strong);
      backdrop-filter: blur(18px);
    }
    .modal.chat-modal {
      width: min(1180px, 100%);
      max-height: min(90vh, 860px);
      overflow: hidden;
    }
    .modal-body { padding: 14px; }
    .tag {
      display: inline-flex;
      align-items: center;
      min-height: 22px;
      border-radius: 999px;
      padding: 0 8px;
      background: #f3efff;
      color: #4b3f77;
      margin: 4px 5px 0 0;
      font-size: 12px;
    }
    .result {
      white-space: pre-wrap;
      line-height: 1.6;
      font-size: 14px;
    }
    .wechat-chat {
      height: min(86vh, 820px);
      display: grid;
      grid-template-rows: auto auto minmax(260px, 1fr) auto;
      background: linear-gradient(180deg, rgba(247, 245, 255, 0.98), rgba(240, 248, 255, 0.94));
      overflow: hidden;
    }
    .chat-topbar {
      min-height: 62px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 14px;
      border-bottom: 1px solid var(--line);
      background: rgba(255, 255, 255, 0.72);
      backdrop-filter: blur(12px);
    }
    .chat-peer {
      min-width: 0;
      display: flex;
      align-items: center;
      gap: 10px;
    }
    .chat-peer > div:last-child {
      min-width: 0;
    }
    .chat-avatar, .message-avatar {
      width: 38px;
      height: 38px;
      flex: 0 0 auto;
      border-radius: 50%;
      display: grid;
      place-items: center;
      color: #fff;
      font-weight: 900;
      background: linear-gradient(135deg, var(--accent), var(--accent-2));
      box-shadow: 0 8px 20px rgba(124, 77, 255, 0.18);
    }
    .chat-top-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      justify-content: flex-end;
    }
    .chat-topic-strip {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 8px 14px;
      border-bottom: 1px solid var(--line);
      background: rgba(255, 255, 255, 0.48);
    }
    .chat-topic-strip .hint {
      white-space: nowrap;
    }
    .messages {
      min-height: 0;
      overflow: auto;
      border: 0;
      border-radius: 0;
      background:
        radial-gradient(circle at 18% 18%, rgba(124, 77, 255, 0.06), transparent 24%),
        radial-gradient(circle at 82% 12%, rgba(18, 184, 200, 0.07), transparent 24%),
        rgba(255, 255, 255, 0.42);
      padding: 16px 14px 12px;
    }
    .message-row {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin-bottom: 12px;
    }
    .message-row.seeker { flex-direction: row-reverse; }
    .message-row.system { justify-content: center; }
    .message-avatar {
      width: 32px;
      height: 32px;
      font-size: 12px;
      box-shadow: none;
    }
    .message-row.mentor .message-avatar { background: linear-gradient(135deg, var(--accent-3), var(--accent)); }
    .message-content {
      max-width: min(68%, 620px);
      min-width: 0;
    }
    .message-meta {
      margin: 0 0 4px;
      color: var(--muted);
      font-size: 12px;
    }
    .message-row.seeker .message-meta { text-align: right; }
    .message-bubble {
      border-radius: 8px;
      padding: 9px 11px;
      line-height: 1.55;
      white-space: pre-wrap;
      box-shadow: 0 8px 22px rgba(74, 58, 126, 0.08);
      word-break: break-word;
    }
    .message-row.seeker .message-bubble { background: linear-gradient(135deg, #efe9ff, #ddfbf8); }
    .message-row.mentor .message-bubble { background: rgba(255, 255, 255, 0.96); border: 1px solid var(--line); }
    .message-row.system .message-content { max-width: 88%; }
    .message-row.system .message-bubble { background: #f3efff; color: var(--muted); font-size: 13px; text-align: center; }
    .chat-compose {
      padding: 10px 14px 12px;
      border-top: 1px solid var(--line);
      background: rgba(255, 255, 255, 0.82);
      backdrop-filter: blur(12px);
    }
    .chat-tool-bar {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 8px;
    }
    .chat-tool-btn {
      min-height: 34px;
      padding: 7px 12px;
      background: rgba(255, 255, 255, 0.88);
      border: 1px solid var(--line);
      color: var(--text);
      box-shadow: none;
    }
    .chat-tool-btn.active {
      color: var(--primary);
      border-color: rgba(124, 77, 255, 0.35);
      background: #f3efff;
    }
    .chat-tool-drawer {
      margin-top: 8px;
      padding: 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.76);
      box-shadow: 0 10px 26px rgba(74, 58, 126, 0.06);
    }
    .chat-tool-drawer[hidden] { display: none; }
    .chat-identity-row {
      display: grid;
      grid-template-columns: minmax(120px, 0.8fr) minmax(120px, 0.8fr) minmax(160px, 1fr) minmax(120px, 0.8fr);
      gap: 10px;
    }
    .chat-identity-row.compact {
      grid-template-columns: minmax(120px, 0.8fr) minmax(120px, 0.8fr) minmax(120px, 0.8fr) minmax(0, 1fr);
    }
    .chat-identity-row label {
      font-size: 12px;
      margin-bottom: 5px;
    }
    .chat-identity-row select, .chat-identity-row input {
      min-height: 34px;
      padding: 7px 9px;
      font-size: 13px;
    }
    .chat-field-spacer {
      display: none;
    }
    .chat-input-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      gap: 10px;
      align-items: end;
    }
    .chat-input-row textarea {
      min-height: 46px;
      max-height: 130px;
      resize: vertical;
    }
    .chat-input-row button {
      min-width: 76px;
      min-height: 42px;
      margin-bottom: 2px;
    }
    .voice-panel, .call-panel {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.72);
      padding: 10px;
      margin: 0;
    }
    .voice-panel + .voice-panel, .call-panel + .voice-panel { margin-top: 8px; }
    .voice-panel[hidden], .call-panel[hidden] { display: none; }
    audio { width: 100%; margin-top: 6px; }
    .empty { color: var(--muted); text-align: center; padding: 36px 10px; }
    @media (max-width: 960px) {
      .masonry-2 { column-count: 2; }
      .grid-2, .grid-3, .chat-shell, .row { grid-template-columns: 1fr; }
      .chat-identity-row, .chat-identity-row.compact, .chat-input-row { grid-template-columns: 1fr; }
      header { height: auto; min-height: 56px; align-items: flex-start; flex-direction: column; padding: 12px; }
      nav { top: 0; }
    }
    @media (max-width: 520px) {
      .masonry-2 { column-count: 2; column-gap: 8px; }
      .masonry-2 > .feed-card { margin-bottom: 8px; }
      .feed-cover { min-height: 84px; padding: 10px; }
      .feed-title { font-size: 15px; }
      .feed-body { padding: 10px; }
      .modal-backdrop { padding: 8px; }
      .wechat-chat { height: min(92vh, 760px); }
      .chat-topbar, .chat-topic-strip { align-items: flex-start; }
      .chat-topic-strip { flex-direction: column; }
      .chat-topic-strip .hint { white-space: normal; }
      .message-content { max-width: 78%; }
    }
  </style>
</head>
<body>
  <header>
    <h1>我想和你聊聊</h1>
    <div class="status" id="status">正在加载</div>
  </header>
  <div class="app">
    <nav>
      <button class="nav-btn active" data-view="askView">发起想聊</button>
      <button class="nav-btn" data-view="chatView">即时轻聊</button>
      <button class="nav-btn" data-view="boardView">想聊广场</button>
      <button class="nav-btn" data-view="myView">我的</button>
    </nav>
    <main>
      <div class="view active" id="askView">
        <div class="grid-2 single-column">
          <section>
            <div class="panel-head">
              <h2>一句话发起想聊</h2>
              <span class="badge">先说想聊什么</span>
            </div>
            <div class="panel-body">
              <div class="warn-box">找一个经历过、正在经历、或者当下同频的人聊几句。这里不是专家咨询，涉及危险或高风险内容会提醒你找更合适的支持。</div>
              <div class="field">
                <label for="questionInput">你想聊什么（必填）</label>
                <div class="quick-compose">
                  <textarea id="questionInput" placeholder="例：我刚打游戏连跪，特别破防，想找个懂的人直接语音吐槽几分钟。"></textarea>
                  <button id="createQuestionBtn" type="button">开聊喽</button>
                </div>
                <div class="hint" id="questionInputHint">一句话就行，重点说清楚当下想找什么样的人聊。</div>
              </div>
              <div class="inspiration-chips" aria-label="灵感示例">
                <button class="inspiration-chip" type="button" data-inspiration="我刚打游戏连跪，特别破防，不想打字，想找个懂的人直接语音吐槽几分钟。">游戏破防</button>
                <button class="inspiration-chip" type="button" data-inspiration="我最近分手后晚上总是反复，很想找一个经历过的人聊聊怎么熬过去。">失恋反复</button>
                <button class="inspiration-chip" type="button" data-inspiration="我最近工作上很纠结，不知道要不要离职，想听听过来人的真实经历。">职场纠结</button>
              </div>
            </div>
          </section>
        </div>
        <div style="height:14px"></div>
        <section>
          <div class="panel-head">
            <h2>正在找人聊</h2>
            <span class="badge">最新发起</span>
          </div>
          <div class="panel-body">
            <div class="masonry-2" id="homeBoardPreview">
              <div class="empty">正在加载最近发起的想聊</div>
            </div>
          </div>
        </section>
      </div>

      <div class="modal-backdrop" id="matchSettingsModal" role="dialog" aria-modal="true" aria-labelledby="matchSettingsModalTitle">
        <div class="modal">
          <div class="panel-head">
            <div>
              <h2 id="matchSettingsModalTitle">编辑匹配设置和补充细节</h2>
              <div class="hint">先确认沟通类型、方式和时间；不确定的可以保持默认。</div>
            </div>
            <button id="closeMatchSettingsModalBtn" class="icon-btn" type="button" title="关闭匹配设置" aria-label="关闭匹配设置">×</button>
          </div>
          <form class="modal-body" id="matchSettingsForm">
            <div class="warn-box" id="matchSettingsAutoHint">你的一句话已经写好了。这里会先根据文字自动识别，确认后再整理并匹配。</div>
            <div class="row">
              <div class="field">
                <label for="topicType">沟通类型</label>
                <select id="topicType">
                  <option>具体问题</option>
                  <option>情绪</option>
                  <option>场景</option>
                </select>
              </div>
              <div class="field">
                <label for="category">具体分类</label>
                <select id="category"></select>
              </div>
            </div>
            <div class="field">
              <label for="communicationMode">希望的沟通方式</label>
              <select id="communicationMode">
                <option value="text">文字</option>
                <option value="voice">实时语音</option>
                <option value="mixed">文字+实时语音</option>
              </select>
              <div class="hint">只有双方都接受时才会开启实时语音；本地 MVP 可用两个浏览器标签分别模拟双方。</div>
            </div>
            <div class="row">
              <div class="field">
                <label for="matchTiming">匹配方式</label>
                <select id="matchTiming">
                  <option value="instant">即时匹配</option>
                  <option value="scheduled">预约匹配</option>
                  <option value="flexible">即时或预约都可以</option>
                </select>
              </div>
              <div class="field">
                <label for="appointmentTime">期望预约时间</label>
                <input id="appointmentTime" placeholder="例：今晚 22:00 / 明天午休 / 周六下午" />
              </div>
            </div>
            <div class="field">
              <label for="context">补充细节（选填）</label>
              <input id="context" placeholder="例：刚结束一局排位，队友一直送；我不想听大道理，只想先吐槽降火" />
              <div class="hint">只有复杂困惑、预约沟通、或者你怕对方误解时再填。</div>
            </div>
            <div class="field">
              <label for="preparedQuestions">提前准备的问题（选填）</label>
              <textarea id="preparedQuestions" style="min-height:92px" placeholder="适合具体困惑：每行一个问题，例如：&#10;1. 你当时怎么判断要不要分手？&#10;2. 如果重来一次会避开什么坑？"></textarea>
            </div>
            <div class="field">
              <label for="bountyNote">感谢/期待说明（选填）</label>
              <input id="bountyNote" placeholder="例：希望认真聊 30 分钟；会认真评价；后续愿意复聊" />
            </div>
            <div class="toolbar">
              <button id="confirmMatchSettingsBtn" type="submit">确认，开聊喽</button>
              <button id="cancelMatchSettingsBtn" class="secondary" type="button">返回修改</button>
            </div>
          </form>
        </div>
      </div>

      <div class="modal-backdrop" id="questionModal" role="dialog" aria-modal="true" aria-labelledby="questionModalTitle">
        <div class="modal">
          <div class="panel-head">
            <div>
              <h2 id="questionModalTitle">整理结果</h2>
              <div class="hint">确认表达和推荐的人，再决定要不要开始聊。</div>
            </div>
            <button id="closeQuestionModalBtn" class="icon-btn" type="button" title="关闭整理结果" aria-label="关闭整理结果">×</button>
          </div>
          <div class="modal-body">
            <div class="badge" id="riskBadge">等待发起</div>
            <div style="height:12px"></div>
            <div id="questionResult">
              <div class="empty">发起后，这里会显示整理后的表达和推荐的人。</div>
            </div>
            <div style="height:14px"></div>
            <div class="panel-head" style="padding:0 0 10px;border-bottom:0;min-height:auto">
              <h2>推荐同频的人</h2>
              <span class="badge">默认推荐 3 位</span>
            </div>
            <div class="grid-3" id="matchList">
              <div class="empty">还没有匹配结果。</div>
            </div>
          </div>
        </div>
      </div>

      <div class="modal-backdrop" id="homeQuestionModal" role="dialog" aria-modal="true" aria-labelledby="homeQuestionModalTitle">
        <div class="modal">
          <div class="panel-head">
            <div>
              <h2 id="homeQuestionModalTitle">想聊详情</h2>
              <div class="hint">先看这个想聊和举手的人，再决定直接聊还是去对应页面看看。</div>
            </div>
            <button id="closeHomeQuestionModalBtn" class="icon-btn" type="button" title="关闭想聊详情" aria-label="关闭想聊详情">×</button>
          </div>
          <div class="modal-body" id="homeQuestionDetail">
            <div class="empty">点击“正在找人聊”的卡片后，这里会展示详情。</div>
          </div>
        </div>
      </div>

      <div class="modal-backdrop" id="offerModal" role="dialog" aria-modal="true" aria-labelledby="offerModalTitle">
        <div class="modal">
          <div class="panel-head">
            <div>
              <h2 id="offerModalTitle">举手聊聊</h2>
              <div class="hint">写清楚你为什么适合聊这件事，发起人会根据这段介绍决定要不要找你。</div>
            </div>
            <button id="closeOfferModalBtn" class="icon-btn" type="button" title="关闭举手弹窗" aria-label="关闭举手弹窗">×</button>
          </div>
          <form class="modal-body" id="offerForm">
            <div id="offerQuestionPreview" class="warn-box">正在读取这条想聊。</div>
            <div class="row">
              <div class="field">
                <label for="offerMentorId">你的同频人 ID</label>
                <input id="offerMentorId" placeholder="例：mentor_game_after_loss" />
                <div class="hint">当前 MVP 还没有登录身份，先用同频人 ID 模拟你是谁。</div>
              </div>
              <div class="field">
                <label for="offerAvailableTime">你什么时候可以聊</label>
                <input id="offerAvailableTime" placeholder="例：现在 / 今晚 22:00 / 周六下午" value="现在" />
              </div>
            </div>
            <div class="field">
              <label for="offerCommunicationMode">你愿意怎么聊</label>
              <select id="offerCommunicationMode">
                <option value="text">文字</option>
                <option value="voice">实时语音</option>
                <option value="mixed">文字+实时语音</option>
              </select>
            </div>
            <div class="field">
              <label for="offerIntro">你的事迹 / 为什么你能聊这个</label>
              <textarea id="offerIntro" style="min-height:110px" placeholder="例：我之前也经历过类似情况，当时踩过哪些坑，后来怎么缓过来的。"></textarea>
            </div>
            <div class="field">
              <label for="offerPrepNote">准备说明</label>
              <textarea id="offerPrepNote" style="min-height:88px" placeholder="例：我会先听你把背景说完，再讲我的经历和当时的判断；不做专业建议。"></textarea>
            </div>
            <div class="toolbar">
              <button id="submitOfferBtn" type="submit">提交举手</button>
              <button class="secondary" id="cancelOfferBtn" type="button">取消</button>
            </div>
          </form>
        </div>
      </div>

      <div class="modal-backdrop" id="bookOfferModal" role="dialog" aria-modal="true" aria-labelledby="bookOfferModalTitle">
        <div class="modal">
          <div class="panel-head">
            <div>
              <h2 id="bookOfferModalTitle">我也想约这个人</h2>
              <div class="hint">这是你基于相似问题单独约 TA，不会占用原发布人的选择。</div>
            </div>
            <button id="closeBookOfferModalBtn" class="icon-btn" type="button" title="关闭约聊弹窗" aria-label="关闭约聊弹窗">×</button>
          </div>
          <form class="modal-body" id="bookOfferForm">
            <div id="bookOfferPreview" class="warn-box">正在读取这位举手的人。</div>
            <div class="row">
              <div class="field">
                <label for="bookOfferTime">你想什么时候聊</label>
                <input id="bookOfferTime" placeholder="例：现在 / 今晚 22:00 / 周六下午" value="现在" />
              </div>
              <div class="field">
                <label for="bookOfferMode">沟通方式</label>
                <select id="bookOfferMode">
                  <option value="text">文字</option>
                  <option value="voice">实时语音</option>
                  <option value="mixed">文字+实时语音</option>
                </select>
              </div>
            </div>
            <div class="field">
              <label for="bookOfferPersonalNote">你的相似情况 / 你的事迹</label>
              <textarea id="bookOfferPersonalNote" style="min-height:110px" placeholder="例：我也遇到过类似问题，现在卡在什么地方，为什么想找 TA 聊。"></textarea>
            </div>
            <div class="field">
              <label for="bookOfferQuestions">你想问的问题</label>
              <textarea id="bookOfferQuestions" style="min-height:88px" placeholder="每行一个问题。例：你当时第一步怎么判断？如果重来你会避开什么坑？"></textarea>
            </div>
            <div class="toolbar">
              <button id="submitBookOfferBtn" type="submit">确认约 TA</button>
              <button class="secondary" id="cancelBookOfferBtn" type="button">取消</button>
            </div>
          </form>
        </div>
      </div>

      <div class="view" id="boardView">
        <section>
          <div class="panel-head">
            <h2>想聊广场</h2>
            <span class="badge">具体问题 / 长聊 / 预约</span>
          </div>
          <div class="panel-body">
            <div class="warn-box">这里偏具体问题和预约长聊。把困惑提前放出来，让有类似经历的人“举手”；如果你看到别人问题下的举手人也很合适，可以单独约这个人聊，不占用原发起人的选择。</div>
            <div class="toolbar">
              <button id="refreshBoardBtn" class="secondary" type="button">刷新想聊广场</button>
            </div>
            <div style="height:12px"></div>
            <div id="boardList"></div>
          </div>
        </section>
      </div>

      <div class="view" id="chatView">
        <section>
          <div class="panel-head">
            <div>
              <h2>即时轻聊</h2>
              <div class="hint">更偏情绪、场景和当下共鸣；点“现在加入”后再进入沟通弹窗。</div>
            </div>
            <span class="badge">情绪 / 场景 / 语音</span>
          </div>
          <div class="panel-body">
            <div class="warn-box">这里适合刚发生、想马上找人接一下的场景：游戏连跪、深夜睡不着、突然很开心或很难过。具体问题和预约长聊可以去“想聊广场”。</div>
            <div style="height:12px"></div>
            <div class="masonry-2" id="demoChatList">
              <div class="empty" style="padding:18px 10px">正在加载可加入的人选</div>
            </div>
          </div>
        </section>
      </div>

      <div class="modal-backdrop" id="chatSessionModal" role="dialog" aria-modal="true" aria-labelledby="chatSessionModalTitle">
        <div class="modal chat-modal">
          <div class="wechat-chat">
            <div class="chat-topbar">
              <div class="chat-peer">
                <div class="chat-avatar" id="chatPeerAvatar">聊</div>
                <div>
                  <h2 id="chatSessionModalTitle"><span id="chatPeerName">即时沟通</span></h2>
                  <div class="hint" id="chatPeerMeta">点“现在加入”后开始轻聊。</div>
                </div>
              </div>
              <div class="chat-top-actions">
                <button id="openChatContextBtn" class="secondary" type="button">轻聊上下文</button>
                <span class="badge" id="timerBadge">未开始</span>
                <button id="closeChatSessionModalBtn" class="icon-btn" type="button" title="关闭即时沟通" aria-label="关闭即时沟通">×</button>
              </div>
            </div>
            <div class="chat-topic-strip">
              <span class="badge" id="chatTopicBadge">等待进入轻聊</span>
              <span class="hint">可匿名，也可用社区名展示自己。</span>
            </div>
            <div class="messages" id="messages"><div class="empty">暂无消息</div></div>
            <div class="chat-compose">
              <div class="chat-input-row">
                <textarea id="messageInput" placeholder="像微信聊天一样说就行，可以先讲现在的感受或你的经历。"></textarea>
                <button id="sendMessageBtn" type="button">发送</button>
              </div>
              <div class="chat-tool-bar">
                <button id="toggleVoiceToolsBtn" class="chat-tool-btn" type="button" aria-expanded="false">试试语音</button>
                <button id="toggleIdentityToolsBtn" class="chat-tool-btn" type="button" aria-expanded="false">身份：匿名</button>
                <button id="toggleReviewToolsBtn" class="chat-tool-btn" type="button" aria-expanded="false">评价</button>
              </div>
              <div class="chat-tool-drawer" id="chatVoiceTools" hidden>
                <div class="call-panel" id="callPanel" hidden>
                  <strong>实时语音</strong>
                  <div class="hint">用两个浏览器标签模拟双方：一个点“发起人加入”，另一个输入同一轻聊 ID 后点“同频的人加入”。</div>
                  <div class="row" style="margin-top:8px">
                    <input id="loadSessionInput" placeholder="输入轻聊 ID 加载同一通话" />
                    <button id="loadSessionBtn" class="secondary" type="button">加载轻聊</button>
                  </div>
                  <div class="toolbar">
                    <button id="joinSeekerCallBtn" class="secondary" type="button">发起人加入语音</button>
                    <button id="joinMentorCallBtn" class="secondary" type="button">同频的人加入语音</button>
                    <button id="endCallBtn" class="warn" type="button" disabled>挂断</button>
                  </div>
                  <div class="hint" id="callStatus">未进入通话</div>
                  <audio id="remoteAudio" autoplay playsinline controls></audio>
                </div>
                <div class="voice-panel" id="voicePanel" hidden>
                  <strong>语音留言备用</strong>
                  <div class="hint">实时通话之外，也可以留一段语音；录音只保存在本机 `data/peer_support/audio/`。</div>
                  <div class="toolbar">
                    <button id="startRecordBtn" class="secondary" type="button">开始录音</button>
                    <button id="stopRecordBtn" class="secondary" type="button" disabled>停止并发送</button>
                  </div>
                  <div class="hint" id="recordStatus">未录音</div>
                </div>
                <div class="empty" id="voiceUnavailableHint" hidden style="padding:16px 10px">当前轻聊是文字模式，暂时不需要语音。</div>
              </div>
              <div class="chat-tool-drawer" id="chatIdentityTools" hidden>
                <div class="chat-identity-row compact" id="chatIdentityRow">
                  <div>
                    <label for="messageRole">发送身份</label>
                    <select id="messageRole">
                      <option value="seeker">发起人</option>
                      <option value="mentor">过来人/同路人</option>
                    </select>
                  </div>
                  <div>
                    <label for="identityMode">展示方式</label>
                    <select id="identityMode">
                      <option value="anonymous">匿名</option>
                      <option value="community">社区名</option>
                    </select>
                  </div>
                  <div id="communityNameField" hidden>
                    <label for="communityNameInput">社区名</label>
                    <input id="communityNameInput" placeholder="例：不想上头的玩家" />
                  </div>
                  <div class="chat-field-spacer" aria-hidden="true"></div>
                </div>
              </div>
              <div class="chat-tool-drawer" id="chatReviewTools" hidden>
                <div class="chat-identity-row">
                  <div>
                    <label for="ratingSelect">结束评价</label>
                    <select id="ratingSelect">
                      <option value="5">很有帮助</option>
                      <option value="4">有帮助</option>
                      <option value="3">一般</option>
                      <option value="2">帮助不大</option>
                      <option value="1">没帮助</option>
                    </select>
                  </div>
                  <div class="chat-field-spacer" aria-hidden="true"></div>
                  <div class="chat-field-spacer" aria-hidden="true"></div>
                  <div class="toolbar">
                    <button id="finishSessionBtn" class="secondary" type="button">结束并评价</button>
                    <button id="reportBtn" class="warn" type="button">标记不舒服/不合适</button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="modal-backdrop" id="chatContextModal" role="dialog" aria-modal="true" aria-labelledby="chatContextModalTitle">
        <div class="modal">
          <div class="panel-head">
            <div>
              <h2 id="chatContextModalTitle">当前轻聊上下文</h2>
              <div class="hint">这里放本次谈话的主题、开聊问题和预约信息。</div>
            </div>
            <button id="closeChatContextModalBtn" class="icon-btn" type="button" title="关闭轻聊上下文" aria-label="关闭轻聊上下文">×</button>
          </div>
          <div class="modal-body" id="chatContextBody">
            <div class="empty">开始轻聊后，这里会展示上下文。</div>
          </div>
        </div>
      </div>

      <div class="view" id="myView">
        <section>
          <div class="panel-head">
            <div>
              <h2>我的</h2>
              <div class="hint">把“人”和“事”放在一起：想复聊找人，想回看找记录。</div>
            </div>
            <span class="badge">复聊关系 / 历史记录</span>
          </div>
          <div class="panel-body">
            <div class="sub-tabs">
              <button class="sub-tab-btn active" type="button" data-my-tab="people">值得复聊的人</button>
              <button class="sub-tab-btn" type="button" data-my-tab="records">聊过记录</button>
            </div>
            <div class="my-panel active" id="peoplePanel">
              <div class="grid-2 single-column">
                <section>
                  <div class="panel-head">
                    <h2>值得复聊的人</h2>
                    <span class="badge">评价不错 / 在线状态</span>
                  </div>
                  <div class="panel-body">
                    <div id="mentorList" class="grid-3"></div>
                  </div>
                </section>
              </div>
            </div>
            <div class="my-panel" id="recordsPanel">
              <div class="panel-head" style="padding:0 0 12px;border-bottom:0;min-height:auto">
                <div>
                  <h2>聊过记录</h2>
                  <div class="hint">按主题回看你最近聊过什么，也可以重新打开某次轻聊。</div>
                </div>
                <span class="badge">最近聊过的人和主题</span>
              </div>
              <div class="grid-3" id="metrics"></div>
              <div style="height:14px"></div>
              <div id="recentRecords" class="grid-3"></div>
            </div>
          </div>
        </section>
      </div>

      <div class="modal-backdrop" id="mentorDetailModal" role="dialog" aria-modal="true" aria-labelledby="mentorDetailModalTitle">
        <div class="modal">
          <div class="panel-head">
            <div>
              <h2 id="mentorDetailModalTitle">复聊人详情</h2>
              <div class="hint">看 TA 现在是否在线、适合聊什么，以及上次聊过什么。</div>
            </div>
            <button id="closeMentorDetailModalBtn" class="icon-btn" type="button" title="关闭复聊人详情" aria-label="关闭复聊人详情">×</button>
          </div>
          <div class="modal-body" id="mentorDetailBody">
            <div class="empty">点击值得复聊的人后，这里会展示详情。</div>
          </div>
        </div>
      </div>

      <div class="modal-backdrop" id="recordDetailModal" role="dialog" aria-modal="true" aria-labelledby="recordDetailModalTitle">
        <div class="modal">
          <div class="panel-head">
            <div>
              <h2 id="recordDetailModalTitle">轻聊记录详情</h2>
              <div class="hint">先看这次聊的时间、时长和主题，再决定要不要打开完整轻聊。</div>
            </div>
            <button id="closeRecordDetailModalBtn" class="icon-btn" type="button" title="关闭轻聊记录详情" aria-label="关闭轻聊记录详情">×</button>
          </div>
          <div class="modal-body" id="recordDetailBody">
            <div class="empty">点击聊过记录后，这里会展示详情。</div>
          </div>
        </div>
      </div>
    </main>
  </div>

  <script>
    const statusEl = document.getElementById('status');
    const questionResult = document.getElementById('questionResult');
    const matchList = document.getElementById('matchList');
    const matchSettingsModal = document.getElementById('matchSettingsModal');
    const closeMatchSettingsModalBtn = document.getElementById('closeMatchSettingsModalBtn');
    const matchSettingsForm = document.getElementById('matchSettingsForm');
    const matchSettingsAutoHint = document.getElementById('matchSettingsAutoHint');
    const questionModal = document.getElementById('questionModal');
    const closeQuestionModalBtn = document.getElementById('closeQuestionModalBtn');
    const homeQuestionModal = document.getElementById('homeQuestionModal');
    const closeHomeQuestionModalBtn = document.getElementById('closeHomeQuestionModalBtn');
    const homeQuestionDetail = document.getElementById('homeQuestionDetail');
    const chatSessionModal = document.getElementById('chatSessionModal');
    const closeChatSessionModalBtn = document.getElementById('closeChatSessionModalBtn');
    const offerModal = document.getElementById('offerModal');
    const closeOfferModalBtn = document.getElementById('closeOfferModalBtn');
    const offerForm = document.getElementById('offerForm');
    const offerQuestionPreview = document.getElementById('offerQuestionPreview');
    const bookOfferModal = document.getElementById('bookOfferModal');
    const closeBookOfferModalBtn = document.getElementById('closeBookOfferModalBtn');
    const bookOfferForm = document.getElementById('bookOfferForm');
    const bookOfferPreview = document.getElementById('bookOfferPreview');
    const homeBoardPreview = document.getElementById('homeBoardPreview');
    const boardList = document.getElementById('boardList');
    const riskBadge = document.getElementById('riskBadge');
    const mentorList = document.getElementById('mentorList');
    const mentorDetailModal = document.getElementById('mentorDetailModal');
    const closeMentorDetailModalBtn = document.getElementById('closeMentorDetailModalBtn');
    const mentorDetailBody = document.getElementById('mentorDetailBody');
    const recordDetailModal = document.getElementById('recordDetailModal');
    const closeRecordDetailModalBtn = document.getElementById('closeRecordDetailModalBtn');
    const recordDetailBody = document.getElementById('recordDetailBody');
    const chatPeerName = document.getElementById('chatPeerName');
    const chatPeerMeta = document.getElementById('chatPeerMeta');
    const chatPeerAvatar = document.getElementById('chatPeerAvatar');
    const chatTopicBadge = document.getElementById('chatTopicBadge');
    const chatContextModal = document.getElementById('chatContextModal');
    const closeChatContextModalBtn = document.getElementById('closeChatContextModalBtn');
    const chatContextBody = document.getElementById('chatContextBody');
    const toggleVoiceToolsBtn = document.getElementById('toggleVoiceToolsBtn');
    const toggleIdentityToolsBtn = document.getElementById('toggleIdentityToolsBtn');
    const toggleReviewToolsBtn = document.getElementById('toggleReviewToolsBtn');
    const chatVoiceTools = document.getElementById('chatVoiceTools');
    const chatIdentityTools = document.getElementById('chatIdentityTools');
    const chatReviewTools = document.getElementById('chatReviewTools');
    const chatIdentityRow = document.getElementById('chatIdentityRow');
    const identityMode = document.getElementById('identityMode');
    const communityNameField = document.getElementById('communityNameField');
    const communityNameInput = document.getElementById('communityNameInput');
    const demoChatList = document.getElementById('demoChatList');
    const questionInputHint = document.getElementById('questionInputHint');
    const messagesEl = document.getElementById('messages');
    const timerBadge = document.getElementById('timerBadge');
    const metricsEl = document.getElementById('metrics');
    const recentRecords = document.getElementById('recentRecords');
    const voicePanel = document.getElementById('voicePanel');
    const recordStatus = document.getElementById('recordStatus');
    const startRecordBtn = document.getElementById('startRecordBtn');
    const stopRecordBtn = document.getElementById('stopRecordBtn');
    const callPanel = document.getElementById('callPanel');
    const callStatus = document.getElementById('callStatus');
    const remoteAudio = document.getElementById('remoteAudio');
    const joinSeekerCallBtn = document.getElementById('joinSeekerCallBtn');
    const joinMentorCallBtn = document.getElementById('joinMentorCallBtn');
    const endCallBtn = document.getElementById('endCallBtn');
    const loadSessionInput = document.getElementById('loadSessionInput');
    const loadSessionBtn = document.getElementById('loadSessionBtn');
    const voiceUnavailableHint = document.getElementById('voiceUnavailableHint');

    const topicGroups = {
      '具体问题': ['职场', '失恋', '家庭关系', '亲密关系', '学业考试', '城市生活', '自我成长'],
      '情绪': ['开心', '难过', '焦虑', '愤怒', '孤独', '兴奋', '迷茫'],
      '场景': ['游戏失败后', '喜欢的球队赢了', '刚搬到新城市', '加班后', '考试结束', '深夜睡不着', '周末无聊']
    };

    let currentQuestion = null;
    let currentSession = null;
    let openQuestionsCache = [];
    let demoSessionsCache = [];
    let focusedQuestionId = '';
    let pendingOfferQuestionId = '';
    let pendingOfferCommunicationMode = 'text';
    let pendingBookOfferId = '';
    let pendingBookOfferOptions = {};
    let mentorsCache = [];
    let selectedMentorId = '';
    let recentSessionsCache = [];
    let lastSmartMatchText = '';
    let activeChatTool = '';
    let timerHandle = null;
    let mediaRecorder = null;
    let recordedChunks = [];
    let recordStartAt = 0;
    let peerConnection = null;
    let localStream = null;
    let callRole = '';
    let callPollHandle = null;
    let processedCandidateIds = new Set();

    function escapeHtml(value) {
      return String(value ?? '')
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#039;');
    }

    function showView(id) {
      document.querySelectorAll('.view').forEach(item => item.classList.toggle('active', item.id === id));
      document.querySelectorAll('.nav-btn').forEach(item => item.classList.toggle('active', item.dataset.view === id));
    }

    document.querySelectorAll('.nav-btn').forEach(btn => btn.addEventListener('click', () => showView(btn.dataset.view)));

    function showMyTab(tab) {
      document.querySelectorAll('.sub-tab-btn').forEach(item => item.classList.toggle('active', item.dataset.myTab === tab));
      document.getElementById('peoplePanel').classList.toggle('active', tab === 'people');
      document.getElementById('recordsPanel').classList.toggle('active', tab === 'records');
      localStorage.setItem('peerMyTab', tab);
      if (tab === 'records') loadDashboard().catch(err => alert(err.message));
    }

    document.querySelectorAll('.sub-tab-btn').forEach(btn => btn.addEventListener('click', () => showMyTab(btn.dataset.myTab)));

    function initMyTab() {
      const saved = localStorage.getItem('peerMyTab');
      showMyTab(saved === 'records' ? 'records' : 'people');
    }

    function openMatchSettingsModal() {
      const rawText = document.getElementById('questionInput').value.trim();
      if (!rawText) {
        document.getElementById('questionInput').focus();
        return alert('先写一句你想聊什么。');
      }
      applySmartMatchSettings(rawText);
      matchSettingsModal.classList.add('active');
    }

    function closeMatchSettingsModal() {
      matchSettingsModal.classList.remove('active');
    }

    function openQuestionModal() {
      questionModal.classList.add('active');
    }

    function closeQuestionModal() {
      questionModal.classList.remove('active');
    }

    function openHomeQuestionModal() {
      homeQuestionModal.classList.add('active');
    }

    function closeHomeQuestionModal() {
      homeQuestionModal.classList.remove('active');
    }

    function openOfferModal(questionId, communicationMode) {
      const question = openQuestionsCache.find(item => item.id === questionId);
      pendingOfferQuestionId = questionId;
      pendingOfferCommunicationMode = communicationMode || (question && question.communication_mode) || 'text';
      offerForm.reset();
      document.getElementById('offerAvailableTime').value = (question && question.appointment_time) || '现在';
      document.getElementById('offerCommunicationMode').value = pendingOfferCommunicationMode;
      offerQuestionPreview.innerHTML = question ? `
        <strong>${escapeHtml(question.summary)}</strong>
        <div class="hint" style="margin-top:6px">${escapeHtml(question.clean_question || question.raw_text)}</div>
        <div style="margin-top:8px">${tagsHtml((question.tags || []).slice(0, 4))}</div>
      ` : '正在读取这条想聊。';
      offerModal.classList.add('active');
      setTimeout(() => document.getElementById('offerMentorId').focus(), 30);
    }

    function closeOfferModal() {
      offerModal.classList.remove('active');
      pendingOfferQuestionId = '';
      pendingOfferCommunicationMode = 'text';
    }

    function openBookOfferModal(offerId, options = {}) {
      const found = findOfferById(offerId);
      const offer = options.offer || found.offer;
      const question = options.question || found.question;
      pendingBookOfferId = offerId;
      pendingBookOfferOptions = options || {};
      bookOfferForm.reset();
      document.getElementById('bookOfferTime').value = options.defaultTime || (offer && offer.available_time) || (question && question.appointment_time) || '现在';
      document.getElementById('bookOfferMode').value = (offer && offer.communication_mode) || (question && question.communication_mode) || 'text';
      document.getElementById('bookOfferQuestions').value = question && (question.prepared_questions || []).length
        ? question.prepared_questions.join('\n')
        : '';
      bookOfferPreview.innerHTML = offer ? `
        <strong>${escapeHtml(offer.mentor ? offer.mentor.name : '过来人/同路人')} · ${escapeHtml(offer.communication_mode_label || modeLabel(offer.communication_mode))}</strong>
        <div class="hint" style="margin-top:6px">${escapeHtml(offer.mentor ? offer.mentor.headline : '')}</div>
        <div class="result" style="margin-top:8px">${escapeHtml(offer.intro || '')}</div>
        ${question ? `<div class="hint" style="margin-top:8px">来自想聊：${escapeHtml(question.summary)}</div>` : ''}
      ` : '正在读取这位举手的人。';
      bookOfferModal.classList.add('active');
      setTimeout(() => document.getElementById('bookOfferPersonalNote').focus(), 30);
    }

    function closeBookOfferModal() {
      bookOfferModal.classList.remove('active');
      pendingBookOfferId = '';
      pendingBookOfferOptions = {};
    }

    function openMentorDetailModal() {
      mentorDetailModal.classList.add('active');
    }

    function closeMentorDetailModal() {
      mentorDetailModal.classList.remove('active');
    }

    function openRecordDetailModal() {
      recordDetailModal.classList.add('active');
    }

    function closeRecordDetailModal() {
      recordDetailModal.classList.remove('active');
    }

    function openChatContextModal() {
      renderChatContext();
      chatContextModal.classList.add('active');
    }

    function closeChatContextModal() {
      chatContextModal.classList.remove('active');
    }

    function openChatSessionModal() {
      if (currentSession && loadSessionInput) loadSessionInput.value = currentSession.id;
      closeChatToolDrawers();
      chatSessionModal.classList.add('active');
    }

    function closeChatSessionModal() {
      chatSessionModal.classList.remove('active');
      closeChatToolDrawers();
      if (peerConnection || localStream || callPollHandle) {
        if (currentSession && callRole) {
          endRealtimeCall().catch(() => cleanupCall(true));
        } else {
          cleanupCall(true);
        }
      }
    }

    function setChatToolDrawer(toolName) {
      activeChatTool = activeChatTool === toolName ? '' : toolName;
      const items = [
        ['voice', chatVoiceTools, toggleVoiceToolsBtn],
        ['identity', chatIdentityTools, toggleIdentityToolsBtn],
        ['review', chatReviewTools, toggleReviewToolsBtn],
      ];
      items.forEach(([name, drawer, button]) => {
        const active = activeChatTool === name;
        drawer.hidden = !active;
        button.classList.toggle('active', active);
        button.setAttribute('aria-expanded', String(active));
      });
      if (activeChatTool === 'voice') updateVoicePanel();
    }

    function closeChatToolDrawers() {
      activeChatTool = '';
      const items = [
        [chatVoiceTools, toggleVoiceToolsBtn],
        [chatIdentityTools, toggleIdentityToolsBtn],
        [chatReviewTools, toggleReviewToolsBtn],
      ];
      items.forEach(([drawer, button]) => {
        drawer.hidden = true;
        button.classList.remove('active');
        button.setAttribute('aria-expanded', 'false');
      });
    }

    async function api(path, options = {}) {
      const response = await fetch(path, options);
      const data = await response.json();
      if (!response.ok || data.error) throw new Error(data.error || '请求失败');
      return data;
    }

    function tagsHtml(tags) {
      return (tags || []).map(tag => `<span class="tag">${escapeHtml(tag)}</span>`).join('');
    }

    function modeLabel(mode) {
      return { text: '文字', voice: '实时语音', mixed: '文字+实时语音' }[mode] || '文字';
    }

    function modesLabel(modes) {
      return (modes || ['text']).map(modeLabel).join('、');
    }

    function formatTime(ts) {
      if (!ts) return '暂无';
      const date = new Date(Number(ts) * 1000);
      if (Number.isNaN(date.getTime())) return '暂无';
      return date.toLocaleString('zh-CN', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit'
      });
    }

    function formatChatTime(ts) {
      if (!ts) return '刚刚';
      const date = new Date(Number(ts) * 1000);
      if (Number.isNaN(date.getTime())) return '刚刚';
      return date.toLocaleTimeString('zh-CN', {
        hour: '2-digit',
        minute: '2-digit'
      });
    }

    function formatDuration(seconds) {
      const total = Math.max(0, Math.round(Number(seconds) || 0));
      const minutes = Math.floor(total / 60);
      const remainSeconds = total % 60;
      if (minutes <= 0) return `${remainSeconds} 秒`;
      return remainSeconds ? `${minutes} 分 ${remainSeconds} 秒` : `${minutes} 分钟`;
    }

    function sessionDurationSeconds(session) {
      if (!session) return 0;
      const start = Number(session.created_at || 0);
      const messageTimes = (session.messages || []).map(msg => Number(msg.created_at || 0)).filter(Boolean);
      const lastMessageAt = messageTimes.length ? Math.max(...messageTimes) : 0;
      const end = Number(session.closed_at || 0)
        || (session.status === 'closed' ? lastMessageAt : Number(session.expires_at || 0))
        || lastMessageAt
        || start;
      return Math.max(0, end - start);
    }

    function hasAny(text, words) {
      return words.some(word => text.includes(word));
    }

    function inferCategory(text) {
      const normalized = text.toLowerCase();
      const sceneRules = [
        ['游戏失败后', ['游戏', '王者', 'lol', '英雄联盟', '排位', '连跪', '队友', '输了', '输麻', '破防', '上头']],
        ['喜欢的球队赢了', ['世界杯', '球队', '赢了', '进球', '比赛', '球迷', '足球', '篮球', '主队']],
        ['刚搬到新城市', ['刚搬', '新城市', '租房', '搬家', '独居', '北漂', '沪漂']],
        ['加班后', ['加班', '下班', '通勤', '累炸', '累死']],
        ['考试结束', ['考试结束', '考完', '出分', '查分']],
        ['深夜睡不着', ['深夜', '睡不着', '失眠', '睡不着觉']],
        ['周末无聊', ['周末', '无聊', '没人约']]
      ];
      for (const [category, words] of sceneRules) {
        if (hasAny(normalized, words)) return { topicType: '场景', category };
      }

      const specificRules = [
        ['职场', ['工作', '职场', '领导', '同事', '裁员', '被裁', '离职', '裸辞', '转行', '面试', '简历', '绩效', '老板']],
        ['失恋', ['失恋', '分手', '前任', '复合', '断联', '不联系', '走出来']],
        ['家庭关系', ['父母', '家庭', '亲戚', '催婚', '吵架', '边界', '妈妈', '爸爸']],
        ['亲密关系', ['恋爱', '对象', '男朋友', '女朋友', '暧昧', '伴侣', '冷淡', '忽冷忽热']],
        ['学业考试', ['考试', '考研', '挂科', '学习', '成绩', '复习', '论文']],
        ['城市生活', ['搬家', '租房', '独居', '新城市', '合租', '室友']],
        ['自我成长', ['自我', '成长', '人生', '选择', '习惯', '改变', '迷茫']]
      ];
      for (const [category, words] of specificRules) {
        if (hasAny(normalized, words)) return { topicType: '具体问题', category };
      }

      const emotionRules = [
        ['开心', ['开心', '高兴', '好事', '分享一下']],
        ['难过', ['难过', '委屈', '想哭', '失落', '崩溃']],
        ['焦虑', ['焦虑', '慌', '担心', '压力', '紧张']],
        ['愤怒', ['愤怒', '生气', '气死', '烦死', '火大', '破防']],
        ['孤独', ['孤独', '一个人', '没人说', '没人聊']],
        ['兴奋', ['兴奋', '激动', '太爽', '爽爆', '睡不着']],
        ['迷茫', ['迷茫', '不知道', '纠结', '没方向']]
      ];
      for (const [category, words] of emotionRules) {
        if (hasAny(normalized, words)) return { topicType: '情绪', category };
      }

      return { topicType: '具体问题', category: '自我成长' };
    }

    function inferCommunicationMode(text) {
      if (hasAny(text, ['文字语音都行', '都可以', '都行', '文字和语音'])) return 'mixed';
      if (hasAny(text, ['语音', '电话', '通话', '连麦', '不想打字', '直接聊', '开麦'])) return 'voice';
      if (hasAny(text, ['打字', '文字', '不方便说话'])) return 'text';
      return 'text';
    }

    function inferMatchTiming(text) {
      if (hasAny(text, ['都可以', '都行', '随时', '看时间'])) return 'flexible';
      if (hasAny(text, ['明天', '后天', '今晚', '晚上', '下午', '上午', '中午', '周一', '周二', '周三', '周四', '周五', '周六', '周日', '周末', '预约', '几点'])) return 'scheduled';
      if (hasAny(text, ['现在', '马上', '立刻', '刚刚', '刚才', '刚', '此刻', '当下'])) return 'instant';
      return 'instant';
    }

    function inferAppointmentTime(text) {
      const patterns = [
        /(今天|今晚|明天|后天|周一|周二|周三|周四|周五|周六|周日|周末)[^，。,.；;]{0,12}?(\d{1,2}[:：点]\d{0,2})?/,
        /(上午|中午|下午|晚上|深夜)[^，。,.；;]{0,8}?(\d{1,2}[:：点]\d{0,2})?/,
        /\d{1,2}[:：]\d{2}/
      ];
      for (const pattern of patterns) {
        const match = text.match(pattern);
        if (match) return match[0].trim();
      }
      return '';
    }

    function defaultPreparedQuestions(topicType, category) {
      const templates = {
        '游戏失败后': '你也遇到过这种队友很离谱的局吗？\n你一般怎么把火气降下来，不继续上头？\n你是会继续排，还是先停一会？',
        '喜欢的球队赢了': '你最想回味哪个瞬间？\n你觉得这场谁最关键？\n你看好后面的赛程吗？',
        '失恋': '你当时怎么熬过最反复的阶段？\n你怎么忍住不联系对方？\n什么时候会感觉自己真的在变好？',
        '职场': '你当时第一步怎么判断？\n有哪些坑是事后才知道的？\n如果重来一次你会先做什么？',
        '家庭关系': '你当时怎么设边界？\n哪些话说了反而更容易吵起来？\n怎么保护自己的情绪？',
        '亲密关系': '你当时怎么判断对方的态度？\n哪些信号后来证明很重要？\n如果重来你会怎么沟通？',
        '焦虑': '你现在最担心的具体是什么？\n你希望对方先听你说，还是一起拆问题？\n聊完后希望状态变成什么样？',
        '难过': '你想先把发生的事讲出来吗？\n你希望被安慰还是被陪着？\n这件事最刺痛你的点是什么？',
        '愤怒': '最让你上火的是哪个点？\n你现在想吐槽，还是想降火？\n对方怎样回应会让你舒服一点？'
      };
      return templates[category] || (topicType === '情绪'
        ? '你现在最强烈的感受是什么？\n你希望对方怎么陪你？\n聊完后你希望状态变成什么样？'
        : topicType === '场景'
          ? '刚才发生了什么？\n你是想吐槽、分享还是复盘？\n你希望找同经历的人还是旁观者？'
          : '你遇到过类似情况吗？\n你当时怎么判断？\n如果重来一次会避开什么坑？');
    }

    function applySmartMatchSettings(rawText) {
      const text = rawText.trim();
      const textChanged = text !== lastSmartMatchText;
      const inferred = inferCategory(text);
      document.getElementById('topicType').value = inferred.topicType;
      updateCategoryOptions();
      document.getElementById('category').value = inferred.category;
      const mode = inferCommunicationMode(text);
      document.getElementById('communicationMode').value = mode;
      const timing = inferMatchTiming(text);
      document.getElementById('matchTiming').value = timing;
      const appointmentTime = inferAppointmentTime(text);
      if (textChanged || !document.getElementById('appointmentTime').value.trim()) {
        document.getElementById('appointmentTime').value = appointmentTime || (timing === 'scheduled' ? '待约定' : '');
      }
      if (textChanged || !document.getElementById('preparedQuestions').value.trim()) {
        document.getElementById('preparedQuestions').value = defaultPreparedQuestions(inferred.topicType, inferred.category);
      }
      matchSettingsAutoHint.innerHTML = `
        已自动识别：<strong>${escapeHtml(inferred.topicType)}</strong> · <strong>${escapeHtml(inferred.category)}</strong> · <strong>${escapeHtml(modeLabel(mode))}</strong> · <strong>${escapeHtml({ instant: '即时匹配', scheduled: '预约匹配', flexible: '即时或预约都可以' }[timing])}</strong>。你只需要确认，不合适再改。
      `;
      lastSmartMatchText = text;
      updateQuestionFormHint();
    }

    function feedCoverClass(item) {
      const topicType = item && item.topic_type ? item.topic_type : (item && item.question ? item.question.topic_type : '');
      const mode = item && item.communication_mode ? item.communication_mode : '';
      if (mode === 'voice' || mode === 'mixed') return 'voice';
      if (topicType === '场景') return 'scene';
      if (topicType === '情绪') return 'mood';
      return 'question';
    }

    function updateCategoryOptions() {
      const topicType = document.getElementById('topicType').value;
      const category = document.getElementById('category');
      category.innerHTML = (topicGroups[topicType] || topicGroups['具体问题'])
        .map(item => `<option>${escapeHtml(item)}</option>`)
        .join('');
      updateQuestionFormHint();
    }

    function updateQuestionFormHint() {
      const topicType = document.getElementById('topicType').value;
      if (topicType === '场景') {
        questionInputHint.textContent = '场景类可以很短：发生了什么、你想吐槽/共鸣/庆祝什么、希望文字还是语音。';
      } else if (topicType === '情绪') {
        questionInputHint.textContent = '情绪类不用讲完整故事，先写现在的感受和想被怎样接住。';
      } else {
        questionInputHint.textContent = '具体问题建议写清楚困惑本身；更多来龙去脉可以放到下方补充细节。';
      }
    }

    function updateQuestionFormMode() {
      updateQuestionFormHint();
    }

    function renderQuestion(data) {
      currentQuestion = data.question;
      riskBadge.textContent = currentQuestion.risk_level === 'high' ? '高风险提醒' : '普通轻聊';
      questionResult.innerHTML = `
        <div class="result"><strong>整理后的表达</strong>\n${escapeHtml(currentQuestion.clean_question)}</div>
        <div style="height:10px"></div>
        <div><strong>可以这样开聊</strong></div>
        <div class="result">${escapeHtml((currentQuestion.clarified_questions || []).map((q, i) => `${i + 1}. ${q}`).join('\n'))}</div>
        <div style="height:10px"></div>
        <div><strong>沟通类型</strong>：${escapeHtml(currentQuestion.topic_type || '具体问题')} · ${escapeHtml(currentQuestion.category || '')}</div>
        <div style="height:10px"></div>
        <div><strong>匹配方式</strong>：${escapeHtml(currentQuestion.match_timing_label || '即时匹配')}${currentQuestion.appointment_time ? ` · ${escapeHtml(currentQuestion.appointment_time)}` : ''}</div>
        <div style="height:10px"></div>
        <div><strong>希望沟通方式</strong>：${escapeHtml(currentQuestion.communication_mode_label || modeLabel(currentQuestion.communication_mode))}</div>
        ${currentQuestion.bounty_note ? `<div style="height:10px"></div><div><strong>感谢/期待说明</strong>：${escapeHtml(currentQuestion.bounty_note)}</div>` : ''}
        ${(currentQuestion.prepared_questions || []).length ? `<div style="height:10px"></div><div><strong>提前准备的问题</strong></div><div class="result">${escapeHtml(currentQuestion.prepared_questions.map((q, i) => `${i + 1}. ${q}`).join('\n'))}</div>` : ''}
        <div style="height:10px"></div>
        <div><strong>匹配标签</strong></div>
        <div>${tagsHtml(currentQuestion.tags)}</div>
        ${currentQuestion.safety_note ? `<div class="warn-box" style="margin-top:10px">${escapeHtml(currentQuestion.safety_note)}</div>` : ''}
      `;
      renderMatches(data.matches || []);
    }

    function renderMatches(matches) {
      if (!matches.length) {
        matchList.innerHTML = '<div class="empty">没有匹配结果。</div>';
        return;
      }
      matchList.innerHTML = matches.map(mentor => `
        <div class="mentor-card">
          <h3>${escapeHtml(mentor.name)} · ${mentor.online ? '在线' : '离线'}</h3>
          <div><strong>${escapeHtml(mentor.headline)}</strong></div>
          <div class="hint" style="margin-top:6px">${escapeHtml(mentor.story)}</div>
          <div style="margin-top:8px">${tagsHtml(mentor.experiences)}</div>
          <div class="hint" style="margin-top:8px">评分 ${mentor.rating} · 聊过 ${mentor.helped} 次 · 可聊 ${escapeHtml(modesLabel(mentor.available_modes))} · 匹配分 ${mentor.match_score}</div>
          <div class="result" style="font-size:13px;margin-top:8px">${escapeHtml((mentor.match_reasons || []).map(x => `- ${x}`).join('\n'))}</div>
          <button type="button" style="margin-top:10px" onclick="startSession('${mentor.id}')">${currentQuestion && currentQuestion.match_timing === 'scheduled' ? '预约和他聊' : '现在/预约轻聊'}</button>
        </div>
      `).join('');
    }

    async function loadBoard() {
      const data = await api('/api/questions/open');
      openQuestionsCache = data.questions || [];
      renderHomePreview(openQuestionsCache);
      renderBoard(openQuestionsCache);
    }

    function renderHomePreview(questions) {
      const items = (questions || []).slice(0, 6);
      if (!items.length) {
        homeBoardPreview.innerHTML = '<div class="empty">暂时没有人发起想聊。</div>';
        return;
      }
      homeBoardPreview.innerHTML = items.map(question => `
        <div class="feed-card clickable" role="button" tabindex="0" onclick="openHomeQuestionDetail('${escapeHtml(question.id)}')" onkeydown="handleHomeQuestionKey(event, '${escapeHtml(question.id)}')">
          <div class="feed-cover ${feedCoverClass(question)}">
            <div>
              <span class="badge">${escapeHtml(question.topic_type)}</span>
              <span class="badge">${escapeHtml(question.match_timing_label || '')}</span>
            </div>
            <div class="feed-title">${escapeHtml(question.summary)}</div>
          </div>
          <div class="feed-body">
            <div class="hint">${escapeHtml(question.clean_question || question.raw_text)}</div>
            <div style="margin-top:8px">${tagsHtml((question.tags || []).slice(0, 4))}</div>
            <div class="feed-meta"><span>${escapeHtml(question.category)}</span><span>♡ ${(question.offers || []).length} 人举手</span></div>
          </div>
        </div>
      `).join('');
    }

    window.handleHomeQuestionKey = function(event, questionId) {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      openHomeQuestionDetail(questionId);
    }

    window.openHomeQuestionDetail = function(questionId) {
      const question = openQuestionsCache.find(item => item.id === questionId);
      if (!question) return;
      const offers = question.offers || [];
      const directLabel = offers.length ? `直接聊：${offers[0].mentor ? offers[0].mentor.name : '第一个举手的人'}` : '直接聊';
      const goLabel = question.topic_type === '具体问题' || question.match_timing !== 'instant' ? '去广场看看' : '去即时轻聊';
      const offerHtml = offers.length ? offers.map(offer => `
        <div class="mentor-card" style="margin-top:10px">
          <h3>${escapeHtml(offer.mentor ? offer.mentor.name : '过来人/同路人')} · ${escapeHtml(offer.communication_mode_label || modeLabel(offer.communication_mode))}</h3>
          <div><strong>${escapeHtml(offer.mentor ? offer.mentor.headline : '')}</strong></div>
          <div class="hint" style="margin-top:6px">口碑：评分 ${escapeHtml(offer.mentor ? offer.mentor.rating : '-')} · 聊过 ${escapeHtml(offer.mentor ? offer.mentor.helped : '-')} 次 · ${offer.mentor && offer.mentor.online ? '在线' : '离线'}</div>
          <div class="result" style="margin-top:8px">${escapeHtml(offer.intro || '')}</div>
          ${offer.prep_note ? `<div class="hint">准备说明：${escapeHtml(offer.prep_note)}</div>` : ''}
          ${offer.available_time ? `<div class="hint">可聊时间：${escapeHtml(offer.available_time)}</div>` : ''}
        </div>
      `).join('') : '<div class="empty" style="padding:18px 10px">还没有人举手。</div>';
      homeQuestionDetail.innerHTML = `
        <div class="badge">${escapeHtml(question.topic_type)} · ${escapeHtml(question.category)}</div>
        <div class="badge" style="margin-left:6px">${escapeHtml(question.match_timing_label || '')}</div>
        <h2 style="margin-top:12px">${escapeHtml(question.summary)}</h2>
        <div class="result" style="margin-top:10px">${escapeHtml(question.clean_question || question.raw_text)}</div>
        <div style="margin-top:10px">${tagsHtml(question.tags)}</div>
        ${question.context ? `<div class="mentor-detail-block" style="margin-top:12px"><strong>补充细节</strong><div class="result" style="margin-top:6px">${escapeHtml(question.context)}</div></div>` : ''}
        ${(question.prepared_questions || []).length ? `<div class="mentor-detail-block" style="margin-top:12px"><strong>准备问题</strong><div class="result" style="margin-top:6px">${escapeHtml(question.prepared_questions.map((q, i) => `${i + 1}. ${q}`).join('\n'))}</div></div>` : ''}
        <div class="toolbar">
          <button type="button" onclick="directChatFromHomeQuestion('${escapeHtml(question.id)}')" ${offers.length ? '' : 'disabled'}>${escapeHtml(directLabel)}</button>
          <button class="secondary" type="button" onclick="goSeeHomeQuestion('${escapeHtml(question.id)}')">${escapeHtml(goLabel)}</button>
        </div>
        <div style="height:12px"></div>
        <div class="warn-box">过往匹配记录先展示举手人的评分、聊过次数和在线状态；被你标记不舒服或低评价的人，后续不会进入“同频的人”。</div>
        <div><strong>举手的人</strong></div>
        ${offerHtml}
      `;
      openHomeQuestionModal();
    }

    window.directChatFromHomeQuestion = async function(questionId) {
      const question = openQuestionsCache.find(item => item.id === questionId);
      if (!question) return;
      const offer = (question.offers || [])[0];
      if (!offer) return alert('这条想聊还没有人举手，可以先去看看详情。');
      const scheduled_time = question.match_timing === 'instant' ? '现在' : (offer.available_time || question.appointment_time || '现在');
      openBookOfferModal(offer.id, { defaultTime: scheduled_time, closeHome: true });
    }

    function findOfferById(offerId) {
      for (const question of openQuestionsCache || []) {
        const offer = (question.offers || []).find(item => item.id === offerId);
        if (offer) return { offer, question };
      }
      return { offer: null, question: null };
    }

    async function submitBookOfferForMe(event) {
      event.preventDefault();
      if (!pendingBookOfferId) return;
      const submitBtn = document.getElementById('submitBookOfferBtn');
      const scheduledInput = document.getElementById('bookOfferTime').value.trim() || '现在';
      const personalNote = document.getElementById('bookOfferPersonalNote').value.trim();
      const preparedQuestions = document.getElementById('bookOfferQuestions').value.trim();
      const communicationMode = document.getElementById('bookOfferMode').value;
      if (!personalNote) return alert('先写一下你的相似情况或你的事迹。');
      submitBtn.disabled = true;
      try {
        const data = await api('/api/offers/book', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            offer_id: pendingBookOfferId,
            scheduled_time: scheduledInput,
            personal_note: personalNote,
            prepared_questions: preparedQuestions,
            communication_mode: communicationMode
          })
        });
        currentSession = data.session;
        const shouldCloseHome = pendingBookOfferOptions.closeHome || homeQuestionModal.classList.contains('active');
        closeBookOfferModal();
        if (shouldCloseHome) closeHomeQuestionModal();
        renderSession();
        showView('chatView');
        openChatSessionModal();
        loadBoard();
        loadDashboard();
        statusEl.textContent = currentSession.status === 'scheduled' ? '已帮你约这个人' : '已进入轻聊';
      } finally {
        submitBtn.disabled = false;
      }
    }
    window.bookOfferForMe = openBookOfferModal;

    window.goSeeHomeQuestion = async function(questionId) {
      const question = openQuestionsCache.find(item => item.id === questionId);
      if (!question) return;
      closeHomeQuestionModal();
      if (question.topic_type === '具体问题' || question.match_timing !== 'instant') {
        focusedQuestionId = questionId;
        renderBoard(openQuestionsCache);
        showView('boardView');
        setTimeout(() => {
          const el = document.querySelector(`[data-question-id="${CSS.escape(questionId)}"]`);
          if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }, 50);
        return;
      }
      const session = demoSessionsCache.find(item => item.question && item.question.id === questionId);
      if (session) {
        await loadSessionById(session.id);
        return;
      }
      showView('chatView');
    }

    async function loadDemoSessions() {
      const data = await api('/api/sessions/demo');
      demoSessionsCache = data.sessions || [];
      renderDemoSessions(demoSessionsCache);
    }

    function renderDemoSessions(sessions) {
      const instantSessions = (sessions || []).filter(session => {
        const topicType = session.question ? session.question.topic_type : '';
        const mode = session.communication_mode || 'text';
        return mode !== 'text' && (topicType === '情绪' || topicType === '场景' || session.match_timing === 'instant');
      });
      if (!instantSessions.length) {
        demoChatList.innerHTML = '<div class="empty" style="padding:18px 10px">暂无可即时加入的人选。</div>';
        return;
      }
      demoChatList.innerHTML = instantSessions.map(session => `
        <div class="feed-card">
          <div class="feed-cover ${feedCoverClass(session)}">
            <div>
              <span class="badge">在线</span>
              <span class="badge">${escapeHtml(session.communication_mode_label || modeLabel(session.communication_mode))}</span>
            </div>
            <div class="feed-title">${escapeHtml(session.question ? session.question.summary : '即时轻聊')}</div>
          </div>
          <div class="feed-body">
            <div><strong>${escapeHtml(session.mentor ? session.mentor.name : '同频的人')}</strong></div>
            <div class="hint" style="margin-top:6px">${escapeHtml(session.mentor ? session.mentor.headline : '')}</div>
            <div class="feed-meta"><span>${escapeHtml(session.question ? session.question.category : '')}</span><span>马上加入</span></div>
            <button class="secondary" type="button" onclick="loadSessionById('${escapeHtml(session.id)}')">现在加入</button>
          </div>
        </div>
      `).join('');
    }

    function renderBoard(questions) {
      const boardQuestions = (questions || []).filter(question => question.topic_type === '具体问题' || question.match_timing !== 'instant');
      if (!boardQuestions.length) {
        boardList.innerHTML = '<div class="empty">暂时没有具体问题或预约长聊。你可以先发一个。</div>';
        return;
      }
      boardList.innerHTML = `<div class="masonry-2">${boardQuestions.map(question => {
        const offers = (question.offers || []).map(offer => `
          <div class="mentor-card" style="margin-top:10px">
            <h3>${escapeHtml(offer.mentor ? offer.mentor.name : '过来人/同路人')} · ${escapeHtml(offer.communication_mode_label || modeLabel(offer.communication_mode))}</h3>
            <div><strong>${escapeHtml(offer.mentor ? offer.mentor.headline : '')}</strong></div>
            <div class="result" style="margin-top:8px">${escapeHtml(offer.intro || '')}</div>
            ${offer.prep_note ? `<div class="hint">准备说明：${escapeHtml(offer.prep_note)}</div>` : ''}
            ${offer.available_time ? `<div class="hint">可聊时间：${escapeHtml(offer.available_time)}</div>` : ''}
            <button type="button" style="margin-top:8px" onclick="bookOfferForMe('${escapeHtml(offer.id)}')">我也想约这个人</button>
          </div>
        `).join('');
        return `
          <div class="feed-card ${question.id === focusedQuestionId ? 'highlight' : ''}" data-question-id="${escapeHtml(question.id)}">
            <div class="feed-cover ${feedCoverClass(question)}">
              <div>
                <span class="badge">${escapeHtml(question.topic_type)}</span>
                <span class="badge">${escapeHtml(question.match_timing_label || '')}</span>
              </div>
              <div class="feed-title">${escapeHtml(question.summary)}</div>
            </div>
            <div class="feed-body">
              <div class="result">${escapeHtml(question.clean_question || question.raw_text)}</div>
              <div style="margin-top:8px">${tagsHtml((question.tags || []).slice(0, 4))}</div>
              ${question.appointment_time ? `<div class="hint" style="margin-top:8px">期望时间：${escapeHtml(question.appointment_time)}</div>` : ''}
              ${question.bounty_note ? `<div class="hint">感谢/期待：${escapeHtml(question.bounty_note)}</div>` : ''}
              ${(question.prepared_questions || []).length ? `<div class="result" style="font-size:13px;margin-top:8px"><strong>准备问题</strong>\n${escapeHtml(question.prepared_questions.map((q, i) => `${i + 1}. ${q}`).join('\n'))}</div>` : ''}
              <div class="feed-meta"><span>${escapeHtml(question.category)}</span><span>${(question.offers || []).length} 人举手</span></div>
              <div class="toolbar">
                <button class="secondary" type="button" onclick="createOfferPrompt('${question.id}', '${question.communication_mode}')">我有类似经历，举手聊聊</button>
              </div>
              <div style="margin-top:8px"><strong>举手的人</strong></div>
              ${offers || '<div class="hint">还没有人举手。</div>'}
            </div>
          </div>
        `;
      }).join('')}</div>`;
    }

    window.createOfferPrompt = async function(questionId, communicationMode) {
      openOfferModal(questionId, communicationMode);
    }

    async function submitOffer(event) {
      event.preventDefault();
      if (!pendingOfferQuestionId) return;
      const mentorId = document.getElementById('offerMentorId').value.trim();
      const intro = document.getElementById('offerIntro').value.trim();
      const available_time = document.getElementById('offerAvailableTime').value.trim() || '现在';
      const prep_note = document.getElementById('offerPrepNote').value.trim();
      const communication_mode = document.getElementById('offerCommunicationMode').value;
      if (!mentorId) return alert('先填你的同频人 ID。');
      if (!intro) return alert('先写一下你的事迹，方便发起人判断你是否同频。');
      const submitBtn = document.getElementById('submitOfferBtn');
      submitBtn.disabled = true;
      try {
        await api('/api/offers', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            question_id: pendingOfferQuestionId,
            mentor_id: mentorId,
            communication_mode,
            intro,
            available_time,
            prep_note
          })
        });
        closeOfferModal();
        statusEl.textContent = '已举手，等发起人选择';
        loadBoard();
      } finally {
        submitBtn.disabled = false;
      }
    }

    window.acceptOffer = async function(offerId, availableTime) {
      const scheduled_time = prompt('确认时间。即时开始可填“现在”，也可以改成约定时间。', availableTime || '现在') || '';
      const data = await api('/api/offers/accept', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ offer_id: offerId, scheduled_time })
      });
      currentSession = data.session;
      renderSession();
      showView('chatView');
      openChatSessionModal();
      loadBoard();
      statusEl.textContent = currentSession.status === 'scheduled' ? '预约轻聊已创建' : '轻聊已开始';
    }

    async function createQuestion() {
      const raw_text = document.getElementById('questionInput').value;
      const topic_type = document.getElementById('topicType').value;
      const category = document.getElementById('category').value;
      const context = document.getElementById('context').value;
      const communication_mode = document.getElementById('communicationMode').value;
      const match_timing = document.getElementById('matchTiming').value;
      const appointment_time = document.getElementById('appointmentTime').value;
      const bounty_note = document.getElementById('bountyNote').value;
      const prepared_questions = document.getElementById('preparedQuestions').value;
      statusEl.textContent = '正在帮你找同频的人';
      const data = await api('/api/questions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ raw_text, topic_type, category, context, communication_mode, match_timing, appointment_time, bounty_note, prepared_questions })
      });
      renderQuestion(data);
      closeMatchSettingsModal();
      openQuestionModal();
      loadBoard();
      statusEl.textContent = '匹配完成';
    }

    window.startSession = async function(mentorId) {
      if (!currentQuestion) return alert('请先发起想聊');
      const data = await api('/api/sessions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question_id: currentQuestion.id, mentor_id: mentorId, communication_mode: currentQuestion.communication_mode, scheduled_time: currentQuestion.appointment_time })
      });
      currentSession = data.session;
      renderSession();
      showView('chatView');
      closeQuestionModal();
      openChatSessionModal();
      statusEl.textContent = '即时轻聊已开始';
    }

    function renderSession() {
      if (!currentSession) return;
      const mentor = currentSession.mentor || {};
      const question = currentSession.question || {};
      chatPeerName.textContent = mentor.name || '同频的人';
      chatPeerAvatar.textContent = (mentor.name || '聊').slice(-1);
      chatPeerMeta.textContent = `${mentor.headline || '轻聊中'} · ${currentSession.status === 'scheduled' ? '已预约' : currentSession.status === 'closed' ? '已结束' : '进行中'}`;
      chatTopicBadge.textContent = `${question.category || question.topic_type || '轻聊'} · ${currentSession.communication_mode_label || modeLabel(currentSession.communication_mode)}`;
      renderChatContext();
      updateIdentityControls(false);
      renderMessages();
      updateVoicePanel();
      startTimer();
    }

    function renderChatContext() {
      if (!currentSession) {
        chatContextBody.innerHTML = '<div class="empty">开始轻聊后，这里会展示上下文。</div>';
        return;
      }
      const question = currentSession.question || {};
      chatContextBody.innerHTML = `
        <div class="badge">${escapeHtml(question.topic_type || '轻聊')}</div>
        <div class="badge" style="margin-left:6px">${escapeHtml(question.category || '')}</div>
        <div class="badge" style="margin-left:6px">${escapeHtml(currentSession.communication_mode_label || modeLabel(currentSession.communication_mode))}</div>
        <h2 style="margin-top:12px">${escapeHtml(question.summary || '本次轻聊')}</h2>
        <div class="result" style="margin-top:10px">${escapeHtml(question.clean_question || question.raw_text || '')}</div>
        <div class="mentor-detail-grid">
          <div class="mentor-detail-block">
            <strong>轻聊状态</strong>
            <div class="hint" style="margin-top:6px">${escapeHtml(currentSession.status === 'scheduled' ? '已预约' : currentSession.status === 'closed' ? '已结束' : '进行中')}</div>
            <div class="hint" style="margin-top:6px">轻聊 ID：${escapeHtml(currentSession.id)}</div>
          </div>
          <div class="mentor-detail-block">
            <strong>聊天对象</strong>
            <div class="hint" style="margin-top:6px">${escapeHtml(currentSession.mentor ? currentSession.mentor.name : '同频的人')}</div>
            <div class="hint" style="margin-top:6px">${escapeHtml(currentSession.mentor ? currentSession.mentor.headline : '')}</div>
          </div>
          <div class="mentor-detail-block">
            <strong>预约信息</strong>
            <div class="hint" style="margin-top:6px">${currentSession.scheduled_time ? escapeHtml(currentSession.scheduled_time) : '即时轻聊'}</div>
          </div>
          <div class="mentor-detail-block">
            <strong>匹配标签</strong>
            <div style="margin-top:6px">${tagsHtml(question.tags || [])}</div>
          </div>
        </div>
        ${(question.clarified_questions || []).length ? `<div style="margin-top:12px"><strong>可以聊的话题</strong></div><div class="result" style="margin-top:6px">${escapeHtml(question.clarified_questions.map((q, i) => `${i + 1}. ${q}`).join('\n'))}</div>` : ''}
        ${(question.prepared_questions || []).length ? `<div style="margin-top:12px"><strong>提前准备的问题</strong></div><div class="result" style="margin-top:6px">${escapeHtml(question.prepared_questions.map((q, i) => `${i + 1}. ${q}`).join('\n'))}</div>` : ''}
      `;
    }

    function chatDisplayName(role) {
      if (role === 'system') return '系统';
      const useCommunity = identityMode.value === 'community';
      const communityName = communityNameInput.value.trim();
      if (role === 'seeker') return useCommunity ? (communityName || '我的社区名') : '匿名发起人';
      return useCommunity ? (currentSession && currentSession.mentor ? currentSession.mentor.name : '同频的人') : '匿名同频人';
    }

    function chatAvatarText(role) {
      const name = chatDisplayName(role);
      return role === 'system' ? '' : name.slice(-1);
    }

    function updateIdentityControls(shouldRender = true) {
      const useCommunity = identityMode.value === 'community';
      communityNameField.hidden = !useCommunity;
      chatIdentityRow.classList.toggle('compact', !useCommunity);
      toggleIdentityToolsBtn.textContent = useCommunity
        ? `身份：${communityNameInput.value.trim() || '社区名'}`
        : '身份：匿名';
      if (shouldRender) renderMessages();
    }

    function renderMessages() {
      const sessionMessages = currentSession ? (currentSession.messages || []) : [];
      if (!currentSession || !sessionMessages.length) {
        messagesEl.innerHTML = '<div class="empty">暂无消息</div>';
        return;
      }
      messagesEl.innerHTML = sessionMessages.map(msg => `
        <div class="message-row ${escapeHtml(msg.role)}">
          ${msg.role !== 'system' ? `<div class="message-avatar">${escapeHtml(chatAvatarText(msg.role))}</div>` : ''}
          <div class="message-content">
            ${msg.role !== 'system' ? `<div class="message-meta">${escapeHtml(chatDisplayName(msg.role))} · ${escapeHtml(formatChatTime(msg.created_at))}</div>` : ''}
            <div class="message-bubble">
              ${msg.type === 'audio'
                ? `<div>${escapeHtml(msg.text || '语音留言')}${msg.duration ? ` · ${escapeHtml(msg.duration)} 秒` : ''}</div><audio controls src="${escapeHtml(msg.audio_url)}"></audio>`
                : escapeHtml(msg.text)}
            </div>
          </div>
        </div>
      `).join('');
      messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    function updateVoicePanel() {
      if (!currentSession) {
        voicePanel.hidden = true;
        callPanel.hidden = true;
        voiceUnavailableHint.hidden = true;
        return;
      }
      const mode = currentSession.communication_mode || 'text';
      callPanel.hidden = mode === 'text';
      voicePanel.hidden = mode !== 'mixed';
      voiceUnavailableHint.hidden = mode !== 'text';
      loadSessionInput.value = currentSession.id || '';
    }

    function startTimer() {
      clearInterval(timerHandle);
      timerHandle = setInterval(() => {
        if (!currentSession) return;
        const remain = Math.max(0, currentSession.expires_at - Math.floor(Date.now() / 1000));
        const mm = String(Math.floor(remain / 60)).padStart(2, '0');
        const ss = String(remain % 60).padStart(2, '0');
        timerBadge.textContent = currentSession.status === 'closed' ? '已结束' : `${mm}:${ss}`;
      }, 500);
    }

    async function sendMessage() {
      if (!currentSession) return alert('请先开始轻聊');
      const text = document.getElementById('messageInput').value;
      const role = document.getElementById('messageRole').value;
      const data = await api('/api/sessions/message', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: currentSession.id, role, text })
      });
      currentSession = data.session;
      document.getElementById('messageInput').value = '';
      renderMessages();
    }

    async function startRecording() {
      if (!currentSession) return alert('请先开始轻聊');
      if ((currentSession.communication_mode || 'text') === 'text') return alert('当前轻聊是文字模式');
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        alert('当前浏览器不支持录音，请换用新版 Chrome 或 Edge。');
        return;
      }
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      recordedChunks = [];
      const mimeType = MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '';
      mediaRecorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      mediaRecorder.ondataavailable = event => {
        if (event.data && event.data.size > 0) recordedChunks.push(event.data);
      };
      mediaRecorder.onstop = async () => {
        stream.getTracks().forEach(track => track.stop());
        const blob = new Blob(recordedChunks, { type: mediaRecorder.mimeType || 'audio/webm' });
        const duration = (Date.now() - recordStartAt) / 1000;
        try {
          await sendAudioBlob(blob, duration);
        } catch (error) {
          startRecordBtn.disabled = false;
          stopRecordBtn.disabled = true;
          recordStatus.textContent = '语音发送失败';
          alert(error.message);
        }
      };
      recordStartAt = Date.now();
      mediaRecorder.start();
      startRecordBtn.disabled = true;
      stopRecordBtn.disabled = false;
      recordStatus.textContent = '正在录音';
    }

    async function stopRecording() {
      if (!mediaRecorder || mediaRecorder.state !== 'recording') return;
      stopRecordBtn.disabled = true;
      recordStatus.textContent = '正在发送语音';
      mediaRecorder.stop();
    }

    function blobToDataUrl(blob) {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = reject;
        reader.readAsDataURL(blob);
      });
    }

    async function sendAudioBlob(blob, duration) {
      const role = document.getElementById('messageRole').value;
      const data_url = await blobToDataUrl(blob);
      const data = await api('/api/sessions/audio', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: currentSession.id, role, data_url, duration })
      });
      currentSession = data.session;
      renderMessages();
      updateVoicePanel();
      startRecordBtn.disabled = false;
      stopRecordBtn.disabled = true;
      recordStatus.textContent = `已发送 ${duration.toFixed(1)} 秒语音`;
    }

    async function callSignal(action, extra = {}) {
      if (!currentSession) throw new Error('请先开始或加载轻聊');
      const data = await api('/api/sessions/call', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: currentSession.id, role: callRole || 'seeker', action, ...extra })
      });
      currentSession = data.session;
      return data.call;
    }

    async function loadSessionById(sessionId) {
      if (!sessionId) return alert('请输入轻聊 ID');
      const data = await api(`/api/sessions/state?session_id=${encodeURIComponent(sessionId)}`);
      currentSession = data.session;
      renderSession();
      showView('chatView');
      openChatSessionModal();
      statusEl.textContent = '已加载轻聊';
    }

    async function setupPeerConnection(role) {
      cleanupCall(false);
      callRole = role;
      processedCandidateIds = new Set();
      localStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      peerConnection = new RTCPeerConnection({
        iceServers: [{ urls: 'stun:stun.l.google.com:19302' }]
      });
      localStream.getTracks().forEach(track => peerConnection.addTrack(track, localStream));
      peerConnection.ontrack = event => {
        remoteAudio.srcObject = event.streams[0];
        callStatus.textContent = '已收到对方声音';
      };
      peerConnection.onicecandidate = event => {
        if (event.candidate) {
          callSignal('candidate', { candidate: event.candidate.toJSON() }).catch(() => {});
        }
      };
      peerConnection.onconnectionstatechange = () => {
        callStatus.textContent = `通话状态：${peerConnection.connectionState}`;
      };
      await callSignal('join');
      endCallBtn.disabled = false;
    }

    async function startRealtimeCall(role) {
      if (!currentSession) return alert('请先开始或加载轻聊');
      if ((currentSession.communication_mode || 'text') === 'text') return alert('当前轻聊是文字模式');
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        alert('当前浏览器不支持实时语音，请换用新版 Chrome 或 Edge。');
        return;
      }
      await setupPeerConnection(role);
      callStatus.textContent = role === 'seeker' ? '发起人已加入，正在创建通话邀请' : '过来人/同路人已加入，等待通话邀请';
      if (role === 'seeker') {
        await callSignal('reset');
        await callSignal('join');
        const offer = await peerConnection.createOffer();
        await peerConnection.setLocalDescription(offer);
        await callSignal('offer', { description: peerConnection.localDescription });
      }
      clearInterval(callPollHandle);
      callPollHandle = setInterval(() => refreshCallState().catch(() => {}), 1000);
      await refreshCallState();
    }

    async function refreshCallState() {
      if (!currentSession || !peerConnection || !callRole) return;
      const data = await api(`/api/sessions/state?session_id=${encodeURIComponent(currentSession.id)}`);
      currentSession = data.session;
      const call = currentSession.call || {};
      if (call.status === 'ended') {
        callStatus.textContent = '对方已挂断';
        cleanupCall(false);
        return;
      }
      if (callRole === 'mentor' && call.offer && !peerConnection.remoteDescription) {
        await peerConnection.setRemoteDescription(new RTCSessionDescription(call.offer));
        const answer = await peerConnection.createAnswer();
        await peerConnection.setLocalDescription(answer);
        await callSignal('answer', { description: peerConnection.localDescription });
        callStatus.textContent = '已接听，正在建立连接';
      }
      if (callRole === 'seeker' && call.answer && !peerConnection.remoteDescription) {
        await peerConnection.setRemoteDescription(new RTCSessionDescription(call.answer));
        callStatus.textContent = '对方已接听，正在建立连接';
      }
      await addRemoteCandidates(call);
    }

    async function addRemoteCandidates(call) {
      if (!peerConnection || !peerConnection.remoteDescription) return;
      const remoteRole = callRole === 'seeker' ? 'mentor' : 'seeker';
      const candidates = ((call.candidates || {})[remoteRole] || []);
      for (const item of candidates) {
        if (processedCandidateIds.has(item.id)) continue;
        processedCandidateIds.add(item.id);
        try {
          await peerConnection.addIceCandidate(new RTCIceCandidate(item.candidate));
        } catch (error) {
          console.warn('ICE candidate 添加失败', error);
        }
      }
    }

    async function endRealtimeCall() {
      if (currentSession && callRole) {
        await callSignal('end').catch(() => {});
      }
      cleanupCall(true);
    }

    function cleanupCall(updateStatus = true) {
      clearInterval(callPollHandle);
      callPollHandle = null;
      if (peerConnection) {
        peerConnection.close();
        peerConnection = null;
      }
      if (localStream) {
        localStream.getTracks().forEach(track => track.stop());
        localStream = null;
      }
      remoteAudio.srcObject = null;
      callRole = '';
      endCallBtn.disabled = true;
      if (updateStatus) callStatus.textContent = '通话已结束';
    }

    async function finishSession() {
      if (!currentSession) return alert('请先开始轻聊');
      const comment = prompt('可以写一句这次哪里有帮助，或者哪里没帮助。') || '';
      const rating = document.getElementById('ratingSelect').value;
      const data = await api('/api/sessions/finish', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: currentSession.id, rating, comment })
      });
      currentSession = data.session;
      renderSession();
      statusEl.textContent = '轻聊已结束并保存评价';
      loadDashboard();
    }

    async function reportSession() {
      if (!currentSession) return alert('请先开始轻聊');
      const reason = prompt('请写一下哪里让你不舒服、不合适，或有什么风险。') || '';
      if (!reason) return;
      await api('/api/reports', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: currentSession.id, reason })
      });
      statusEl.textContent = '已记录不舒服/不合适标记';
      loadDashboard();
    }

    async function loadMentors() {
      const data = await api('/api/mentors/trusted');
      mentorsCache = data.mentors || [];
      if (!mentorsCache.length) {
        mentorList.innerHTML = '<div class="empty">还没有评价不错或可复聊的人。聊完并给高评价后，会出现在这里。</div>';
        return;
      }
      mentorList.innerHTML = mentorsCache.map(mentor => `
        <div class="mentor-card clickable ${mentor.id === selectedMentorId ? 'selected' : ''}" data-mentor-id="${escapeHtml(mentor.id)}" role="button" tabindex="0" onclick="selectMentor('${escapeHtml(mentor.id)}')" onkeydown="handleMentorCardKey(event, '${escapeHtml(mentor.id)}')">
          <h3>${escapeHtml(mentor.name)} · ${mentor.online ? '在线' : '离线'}</h3>
          <div><strong>${escapeHtml(mentor.headline)}</strong></div>
          <div class="badge" style="margin-top:8px">${escapeHtml(mentor.relationship_label || '可复聊')}</div>
          ${mentor.last_topic ? `<div class="hint" style="margin-top:8px">上次聊：${escapeHtml(mentor.last_topic)}</div>` : ''}
          <div style="margin-top:8px">${tagsHtml((mentor.experiences || []).slice(0, 4))}</div>
          <div class="hint" style="margin-top:8px">评分 ${mentor.rating} · 聊过 ${mentor.helped} 次 · 可聊 ${escapeHtml(modesLabel(mentor.available_modes))}</div>
          <div class="hint" style="margin-top:8px">点击查看详情</div>
        </div>
      `).join('');
    }

    window.handleMentorCardKey = function(event, mentorId) {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      selectMentor(mentorId);
    }

    window.selectMentor = function(mentorId) {
      selectedMentorId = mentorId;
      renderMentorDetail(mentorId);
      mentorList.querySelectorAll('.mentor-card').forEach(card => card.classList.remove('selected'));
      const selected = Array.from(mentorList.querySelectorAll('.mentor-card'))
        .find(card => card.dataset.mentorId === mentorId);
      if (selected) selected.classList.add('selected');
    }

    function renderMentorDetail(mentorId) {
      const mentor = mentorsCache.find(item => item.id === mentorId);
      if (!mentor) {
        mentorDetailBody.innerHTML = '<div class="empty" style="padding:18px 10px">没有找到这个复聊人。</div>';
        openMentorDetailModal();
        return;
      }
      mentorDetailBody.innerHTML = `
        <div class="panel-head" style="padding:0 0 10px;border-bottom:0;min-height:auto">
          <div>
            <h2>${escapeHtml(mentor.name)} · ${mentor.online ? '在线' : '离线'}</h2>
            <div class="hint" style="margin-top:4px">${escapeHtml(mentor.id)}</div>
          </div>
          <span class="badge">${escapeHtml(modesLabel(mentor.available_modes))}</span>
        </div>
        <div><strong>${escapeHtml(mentor.headline)}</strong></div>
        <div class="warn-box" style="margin-top:10px;margin-bottom:0">
          当前状态：${mentor.online ? '在线，可以尝试即时聊' : '离线，更适合先预约'} · ${escapeHtml(mentor.relationship_label || '可复聊')}
        </div>
        ${mentor.last_topic ? `<div class="warn-box" style="margin-top:10px;margin-bottom:0">上次聊过：${escapeHtml(mentor.last_topic)} · ${mentor.last_chat_at ? `时间：${escapeHtml(formatTime(mentor.last_chat_at))}` : ''}</div>` : ''}
        <div class="result" style="margin-top:8px">${escapeHtml(mentor.story || '暂无经历简介')}</div>
        <div class="mentor-detail-grid">
          <div class="mentor-detail-block">
            <strong>目前想聊的话题</strong>
            <div style="margin-top:6px">${tagsHtml(mentor.willing_topics)}</div>
          </div>
          <div class="mentor-detail-block">
            <strong>经历标签</strong>
            <div style="margin-top:6px">${tagsHtml(mentor.experiences)}</div>
          </div>
          <div class="mentor-detail-block">
            <strong>预约和沟通</strong>
            <div class="hint" style="margin-top:6px">可聊方式：${escapeHtml(modesLabel(mentor.available_modes))}</div>
            <div class="hint" style="margin-top:6px">${mentor.online ? '当前在线，可以先发起即时聊；也可以在具体问题里约时间。' : '当前离线，建议在想聊广场里约一个具体时间。'}</div>
          </div>
          <div class="mentor-detail-block">
            <strong>不聊</strong>
            <div style="margin-top:6px">${tagsHtml(mentor.not_topics)}</div>
          </div>
          <div class="mentor-detail-block">
            <strong>状态</strong>
            <div class="hint" style="margin-top:6px">评分 ${escapeHtml(mentor.rating)} · 聊过 ${escapeHtml(mentor.helped)} 次 · ${mentor.online ? '当前在线' : '当前离线'}</div>
          </div>
        </div>
        <div class="toolbar">
          ${mentor.last_session_id ? `<button type="button" onclick="openRecordFromMentor('${escapeHtml(mentor.last_session_id)}')">查看上次轻聊</button>` : ''}
          <button class="secondary" type="button" onclick="closeMentorDetailModal()">先不聊</button>
        </div>
      `;
      openMentorDetailModal();
    }

    window.openRecordFromMentor = async function(sessionId) {
      closeMentorDetailModal();
      await openRecordDetailBySessionId(sessionId);
    }

    async function loadDashboard() {
      const data = await api('/api/health');
      const records = await api('/api/sessions/recent');
      statusEl.textContent = `最近轻聊 ${data.sessions} 次，已发起想聊 ${data.questions} 个`;
      const items = [
        ['可复聊的人', mentorsCache.length || data.mentors],
        ['已发起想聊', data.questions],
        ['轻聊次数', data.sessions],
        ['聊完次数', data.completed],
        ['拉黑/不舒服', data.blocked_count || 0],
        ['被理解/有帮助', `${Math.round((data.helpful_rate || 0) * 100)}%`],
        ['开放想聊', data.open_questions]
      ];
      metricsEl.innerHTML = items.map(([label, value]) => `
        <div class="metric-card">
          <div class="hint">${escapeHtml(label)}</div>
          <div style="font-size:28px;font-weight:800;margin-top:6px">${escapeHtml(value)}</div>
        </div>
      `).join('');
      recentSessionsCache = records.sessions || [];
      renderRecentRecords(recentSessionsCache);
    }

    function renderRecentRecords(sessions) {
      if (!sessions.length) {
        recentRecords.innerHTML = '<div class="empty">还没有轻聊记录。</div>';
        return;
      }
      recentRecords.innerHTML = sessions.slice(0, 9).map(session => `
        <div class="question-card clickable" role="button" tabindex="0" onclick="openRecordDetailBySessionId('${escapeHtml(session.id)}')" onkeydown="handleRecordCardKey(event, '${escapeHtml(session.id)}')">
          <div class="badge">${escapeHtml(session.communication_mode_label || modeLabel(session.communication_mode))}</div>
          <div class="badge" style="margin-left:6px">${escapeHtml(session.status === 'closed' ? '已结束' : session.status === 'scheduled' ? '已预约' : '进行中')}</div>
          <h3 style="margin-top:10px">${escapeHtml(session.question ? session.question.summary : '轻聊记录')}</h3>
          <div class="hint">和 ${escapeHtml(session.mentor ? session.mentor.name : '同频的人')} 聊</div>
          <div class="hint" style="margin-top:6px">时间：${escapeHtml(formatTime(session.created_at))} · 时长：${escapeHtml(formatDuration(sessionDurationSeconds(session)))}</div>
          ${session.rating ? `<div class="hint" style="margin-top:6px">你的评分：${escapeHtml(session.rating)}</div>` : ''}
          <button class="secondary" type="button" style="margin-top:10px" onclick="event.stopPropagation(); openRecordDetailBySessionId('${escapeHtml(session.id)}')">查看这次轻聊</button>
        </div>
      `).join('');
    }

    window.handleRecordCardKey = function(event, sessionId) {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      openRecordDetailBySessionId(sessionId);
    }

    async function openRecordDetailBySessionId(sessionId) {
      let session = recentSessionsCache.find(item => item.id === sessionId);
      if (!session) {
        const data = await api(`/api/sessions/state?session_id=${encodeURIComponent(sessionId)}`);
        session = data.session;
      }
      renderRecordDetail(session);
      openRecordDetailModal();
    }
    window.openRecordDetailBySessionId = openRecordDetailBySessionId;

    function renderRecordDetail(session) {
      if (!session) {
        recordDetailBody.innerHTML = '<div class="empty">没有找到这次轻聊。</div>';
        return;
      }
      const question = session.question || {};
      const mentor = session.mentor || {};
      const messageCount = (session.messages || []).filter(msg => msg.role !== 'system').length;
      const summary = session.summary || {};
      recordDetailBody.innerHTML = `
        <div class="badge">${escapeHtml(session.communication_mode_label || modeLabel(session.communication_mode))}</div>
        <div class="badge" style="margin-left:6px">${escapeHtml(session.status === 'closed' ? '已结束' : session.status === 'scheduled' ? '已预约' : '进行中')}</div>
        <h2 style="margin-top:12px">${escapeHtml(question.summary || '轻聊记录')}</h2>
        <div class="mentor-detail-grid">
          <div class="mentor-detail-block">
            <strong>聊天时间</strong>
            <div class="hint" style="margin-top:6px">开始：${escapeHtml(formatTime(session.created_at))}</div>
            ${session.closed_at ? `<div class="hint" style="margin-top:6px">结束：${escapeHtml(formatTime(session.closed_at))}</div>` : ''}
          </div>
          <div class="mentor-detail-block">
            <strong>聊天时长</strong>
            <div class="hint" style="margin-top:6px">${escapeHtml(formatDuration(sessionDurationSeconds(session)))}</div>
            ${session.scheduled_time ? `<div class="hint" style="margin-top:6px">预约时间：${escapeHtml(session.scheduled_time)}</div>` : ''}
          </div>
          <div class="mentor-detail-block">
            <strong>聊天主题</strong>
            <div class="hint" style="margin-top:6px">${escapeHtml(question.topic_type || '')} · ${escapeHtml(question.category || '')}</div>
            <div style="margin-top:6px">${tagsHtml((question.tags || []).slice(0, 6))}</div>
          </div>
          <div class="mentor-detail-block">
            <strong>聊天对象</strong>
            <div class="hint" style="margin-top:6px">${escapeHtml(mentor.name || '同频的人')} · ${mentor.online ? '当前在线' : '当前离线'}</div>
            <div class="hint" style="margin-top:6px">消息数：${escapeHtml(messageCount)}</div>
          </div>
        </div>
        <div style="margin-top:12px"><strong>发起时想聊</strong></div>
        <div class="result" style="margin-top:6px">${escapeHtml(question.clean_question || question.raw_text || '')}</div>
        ${(question.prepared_questions || []).length ? `<div style="margin-top:12px"><strong>当时准备的问题</strong></div><div class="result" style="margin-top:6px">${escapeHtml(question.prepared_questions.map((q, i) => `${i + 1}. ${q}`).join('\n'))}</div>` : ''}
        ${summary.user_focus || summary.mentor_shared ? `
          <div class="mentor-detail-grid">
            <div class="mentor-detail-block">
              <strong>你当时关注</strong>
              <div class="hint" style="margin-top:6px">${escapeHtml(summary.user_focus || '暂无')}</div>
            </div>
            <div class="mentor-detail-block">
              <strong>对方分享</strong>
              <div class="hint" style="margin-top:6px">${escapeHtml(summary.mentor_shared || '暂无')}</div>
            </div>
          </div>
        ` : ''}
        ${session.rating ? `<div class="warn-box" style="margin-top:12px;margin-bottom:0">你的评价：${escapeHtml(session.rating)} 分${session.rating_comment ? ` · ${escapeHtml(session.rating_comment)}` : ''}</div>` : ''}
        <div class="toolbar">
          <button type="button" onclick="openFullSessionFromRecord('${escapeHtml(session.id)}')">打开完整轻聊</button>
          <button class="secondary" type="button" onclick="closeRecordDetailModal()">先不打开</button>
        </div>
      `;
    }

    window.openFullSessionFromRecord = async function(sessionId) {
      closeRecordDetailModal();
      await loadSessionById(sessionId);
    }

    document.getElementById('createQuestionBtn').addEventListener('click', openMatchSettingsModal);
    matchSettingsForm.addEventListener('submit', event => {
      event.preventDefault();
      createQuestion().catch(err => alert(err.message));
    });
    document.getElementById('cancelMatchSettingsBtn').addEventListener('click', closeMatchSettingsModal);
    document.getElementById('topicType').addEventListener('change', updateCategoryOptions);
    document.getElementById('matchTiming').addEventListener('change', updateQuestionFormMode);
    document.querySelectorAll('.inspiration-chip').forEach(chip => chip.addEventListener('click', () => {
      const input = document.getElementById('questionInput');
      input.value = chip.dataset.inspiration || '';
      input.focus();
      questionInputHint.textContent = '已填入灵感，你可以直接改成自己的情况。';
    }));
    document.getElementById('sendMessageBtn').addEventListener('click', () => sendMessage().catch(err => alert(err.message)));
    toggleVoiceToolsBtn.addEventListener('click', () => setChatToolDrawer('voice'));
    toggleIdentityToolsBtn.addEventListener('click', () => setChatToolDrawer('identity'));
    toggleReviewToolsBtn.addEventListener('click', () => setChatToolDrawer('review'));
    startRecordBtn.addEventListener('click', () => startRecording().catch(err => {
      startRecordBtn.disabled = false;
      stopRecordBtn.disabled = true;
      recordStatus.textContent = '录音失败';
      alert(err.message);
    }));
    stopRecordBtn.addEventListener('click', () => stopRecording().catch(err => alert(err.message)));
    joinSeekerCallBtn.addEventListener('click', () => startRealtimeCall('seeker').catch(err => alert(err.message)));
    joinMentorCallBtn.addEventListener('click', () => startRealtimeCall('mentor').catch(err => alert(err.message)));
    endCallBtn.addEventListener('click', () => endRealtimeCall().catch(err => alert(err.message)));
    loadSessionBtn.addEventListener('click', () => loadSessionById(loadSessionInput.value.trim()).catch(err => alert(err.message)));
    document.getElementById('openChatContextBtn').addEventListener('click', openChatContextModal);
    identityMode.addEventListener('change', updateIdentityControls);
    communityNameInput.addEventListener('input', () => updateIdentityControls());
    document.getElementById('finishSessionBtn').addEventListener('click', () => finishSession().catch(err => alert(err.message)));
    document.getElementById('reportBtn').addEventListener('click', () => reportSession().catch(err => alert(err.message)));
    offerForm.addEventListener('submit', event => submitOffer(event).catch(err => alert(err.message)));
    bookOfferForm.addEventListener('submit', event => submitBookOfferForMe(event).catch(err => alert(err.message)));
    document.getElementById('cancelOfferBtn').addEventListener('click', closeOfferModal);
    document.getElementById('cancelBookOfferBtn').addEventListener('click', closeBookOfferModal);
    closeMatchSettingsModalBtn.addEventListener('click', closeMatchSettingsModal);
    matchSettingsModal.addEventListener('click', event => {
      if (event.target === matchSettingsModal) closeMatchSettingsModal();
    });
    closeQuestionModalBtn.addEventListener('click', closeQuestionModal);
    questionModal.addEventListener('click', event => {
      if (event.target === questionModal) closeQuestionModal();
    });
    closeHomeQuestionModalBtn.addEventListener('click', closeHomeQuestionModal);
    homeQuestionModal.addEventListener('click', event => {
      if (event.target === homeQuestionModal) closeHomeQuestionModal();
    });
    closeOfferModalBtn.addEventListener('click', closeOfferModal);
    offerModal.addEventListener('click', event => {
      if (event.target === offerModal) closeOfferModal();
    });
    closeBookOfferModalBtn.addEventListener('click', closeBookOfferModal);
    bookOfferModal.addEventListener('click', event => {
      if (event.target === bookOfferModal) closeBookOfferModal();
    });
    closeMentorDetailModalBtn.addEventListener('click', closeMentorDetailModal);
    mentorDetailModal.addEventListener('click', event => {
      if (event.target === mentorDetailModal) closeMentorDetailModal();
    });
    closeRecordDetailModalBtn.addEventListener('click', closeRecordDetailModal);
    recordDetailModal.addEventListener('click', event => {
      if (event.target === recordDetailModal) closeRecordDetailModal();
    });
    closeChatContextModalBtn.addEventListener('click', closeChatContextModal);
    chatContextModal.addEventListener('click', event => {
      if (event.target === chatContextModal) closeChatContextModal();
    });
    closeChatSessionModalBtn.addEventListener('click', closeChatSessionModal);
    chatSessionModal.addEventListener('click', event => {
      if (event.target === chatSessionModal) closeChatSessionModal();
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        closeMatchSettingsModal();
        closeQuestionModal();
        closeHomeQuestionModal();
        closeOfferModal();
        closeBookOfferModal();
        closeMentorDetailModal();
        closeRecordDetailModal();
        closeChatContextModal();
        closeChatSessionModal();
      }
    });
    document.getElementById('refreshBoardBtn').addEventListener('click', () => loadBoard().catch(err => alert(err.message)));

    initMyTab();
    updateCategoryOptions();
    updateIdentityControls(false);
    loadMentors();
    loadBoard();
    loadDemoSessions();
    loadDashboard();
  </script>
</body>
</html>
"""


class AppHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {self.address_string()} {fmt % args}")

    def do_GET(self) -> None:
        try:
            request_path = urllib.parse.urlparse(self.path).path
            if request_path in {"/", "/index.html"}:
                self.respond(HTTPStatus.OK, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if request_path.startswith("/media/"):
                self.serve_media()
                return
            if request_path == "/api/health":
                self.respond(*json_response(APP.health()))
                return
            if request_path == "/api/mentors":
                self.respond(*json_response({"mentors": APP.store.mentors()}))
                return
            if request_path == "/api/mentors/trusted":
                self.respond(*json_response(APP.trusted_mentors()))
                return
            if request_path == "/api/questions/open":
                self.respond(*json_response(APP.open_questions()))
                return
            if request_path == "/api/sessions/demo":
                self.respond(*json_response(APP.demo_sessions()))
                return
            if request_path == "/api/sessions/recent":
                self.respond(*json_response(APP.recent_records()))
                return
            if request_path == "/api/sessions/state":
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                session_id = (query.get("session_id") or [""])[0]
                self.respond(*json_response(APP.get_session_state(session_id)))
                return
            if not request_path.startswith("/api/"):
                self.respond(HTTPStatus.OK, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            self.respond(*json_response({"error": "接口不存在"}, status=404))
        except Exception as exc:
            self.respond(*json_response({"error": str(exc)}, status=500))

    def do_POST(self) -> None:
        try:
            request_path = urllib.parse.urlparse(self.path).path
            payload = read_request_json(self)
            if request_path == "/api/questions":
                self.respond(*json_response(APP.create_question(payload)))
                return
            if request_path == "/api/sessions":
                self.respond(*json_response(APP.create_session(payload)))
                return
            if request_path == "/api/offers":
                self.respond(*json_response(APP.create_offer(payload)))
                return
            if request_path == "/api/offers/accept":
                self.respond(*json_response(APP.accept_offer(payload)))
                return
            if request_path == "/api/offers/book":
                self.respond(*json_response(APP.book_offer_for_me(payload)))
                return
            if request_path == "/api/sessions/message":
                self.respond(*json_response(APP.add_message(payload)))
                return
            if request_path == "/api/sessions/audio":
                self.respond(*json_response(APP.add_audio_message(payload)))
                return
            if request_path == "/api/sessions/call":
                self.respond(*json_response(APP.update_call_signal(payload)))
                return
            if request_path == "/api/sessions/finish":
                self.respond(*json_response(APP.finish_session(payload)))
                return
            if request_path == "/api/mentors":
                self.respond(*json_response(APP.create_mentor(payload)))
                return
            if request_path == "/api/reports":
                self.respond(*json_response(APP.report(payload)))
                return
            self.respond(*json_response({"error": "接口不存在"}, status=404))
        except Exception as exc:
            self.respond(*json_response({"error": str(exc)}, status=500))

    def serve_media(self) -> None:
        parts = [urllib.parse.unquote(part) for part in self.path.split("/") if part]
        if len(parts) != 3 or parts[0] != "media":
            self.respond(*json_response({"error": "媒体地址不正确"}, status=404))
            return
        session_id, filename = parts[1], parts[2]
        if not re.match(r"^s_[a-f0-9]{12}$", session_id) or not re.match(r"^m_[a-f0-9]{12}\.[a-z0-9]+$", filename):
            self.respond(*json_response({"error": "媒体地址不安全"}, status=400))
            return
        media_path = AUDIO_DIR / session_id / filename
        if not media_path.exists():
            self.respond(*json_response({"error": "媒体不存在"}, status=404))
            return
        body = media_path.read_bytes()
        self.respond(HTTPStatus.OK, body, media_content_type(media_path))

    def respond(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    server = ThreadingHTTPServer((DEFAULT_HOST, DEFAULT_PORT), AppHandler)
    display_host = "127.0.0.1" if DEFAULT_HOST in {"0.0.0.0", "::"} else DEFAULT_HOST
    print(f"我想和你聊聊已启动：http://{display_host}:{DEFAULT_PORT}")
    print("按 Ctrl+C 停止服务")
    server.serve_forever()


if __name__ == "__main__":
    main()
