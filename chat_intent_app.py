# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import difflib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from analysis_engine import ChatIntentAnalyzerV2
from kb_builder import KnowledgeBase, build_knowledge_base


ROOT = Path(__file__).resolve().parent
TMP_DIR = ROOT / "data" / "tmp"
OCR_SCRIPT = ROOT / "scripts" / "windows_ocr.ps1"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.getenv("PORT", "7860"))
OCR_SLICE_MAX_HEIGHT = int(os.getenv("OCR_SLICE_MAX_HEIGHT", "1600"))
OCR_SLICE_OVERLAP = int(os.getenv("OCR_SLICE_OVERLAP", "180"))
OCR_BLOCK_MODE = os.getenv("OCR_BLOCK_MODE", "1").lower() not in {"0", "false", "no"}
OCR_MAX_BLOCKS = int(os.getenv("OCR_MAX_BLOCKS", "120"))


@dataclass
class OCRImageJob:
    path: Path
    role: str
    label: str = ""


def json_bytes(payload: Any, status: int = 200) -> tuple[int, bytes, str]:
    return status, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"), "application/json; charset=utf-8"


def read_request_json(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length", "0"))
    raw = handler.rfile.read(length) if length else b"{}"
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))


def parse_data_url(data_url: str) -> tuple[bytes, str]:
    match = re.match(r"data:image/([a-zA-Z0-9.+-]+);base64,(.+)", data_url, re.S)
    if not match:
        raise ValueError("不是有效的图片 data URL")
    suffix = "." + match.group(1).replace("jpeg", "jpg")
    return base64.b64decode(match.group(2)), suffix


def ocr_with_openai_compatible(image_data_url: str) -> dict:
    api_key = os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY")
    model = os.getenv("OPENAI_VISION_MODEL") or os.getenv("LLM_VISION_MODEL")
    base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    if not api_key or not model:
        return {"ok": False, "provider": "openai_compatible", "error": "未设置 OPENAI_API_KEY 和 OPENAI_VISION_MODEL"}

    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "你是聊天截图 OCR 助手。只转写聊天内容，保留说话人、顺序、时间线索和可见表情含义；不要分析。",
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "请转写这张聊天截图，按“说话人: 内容”的形式输出。"},
                    {"type": "image_url", "image_url": {"url": image_data_url}},
                ],
            },
        ],
        "temperature": 0,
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
        text = data["choices"][0]["message"]["content"].strip()
        return {"ok": True, "provider": "openai_compatible", "text": text}
    except Exception as exc:
        return {"ok": False, "provider": "openai_compatible", "error": str(exc)}


def ocr_with_windows(image_bytes: bytes, suffix: str) -> dict:
    if not sys.platform.startswith("win"):
        return {"ok": False, "provider": "windows_ocr", "error": "当前系统不是 Windows"}
    if not OCR_SCRIPT.exists():
        return {"ok": False, "provider": "windows_ocr", "error": "OCR 脚本不存在"}

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    jobs: list[OCRImageJob] = []
    try:
        jobs = prepare_windows_ocr_jobs(image_bytes, suffix)
        job_texts: list[tuple[OCRImageJob, str]] = []
        errors: list[str] = []
        for job in jobs:
            result = run_windows_ocr_script(job.path)
            if result.get("ok"):
                text = result["text"]
                if job.role == "block":
                    text = format_ocr_block_text(text, job.label)
                job_texts.append((job, text))
            else:
                errors.append(result.get("error", "Windows OCR 执行失败"))
        text = merge_ocr_job_texts(job_texts)
        if text:
            return {
                "ok": True,
                "provider": "windows_ocr",
                "text": text,
                "slices": len(jobs),
                "layout": "聊天分段识别" if any(job.role == "block" for job in jobs) else "长图切片识别",
                "error": "",
            }
        return {
            "ok": False,
            "provider": "windows_ocr",
            "error": "；".join(errors) if errors else "未识别出文字",
            "slices": len(jobs),
        }
    finally:
        for job in jobs:
            try:
                job.path.unlink(missing_ok=True)
            except Exception:
                pass


def prepare_windows_ocr_jobs(image_bytes: bytes, suffix: str) -> list[OCRImageJob]:
    try:
        from PIL import Image
    except ImportError:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=str(TMP_DIR)) as tmp:
            tmp.write(image_bytes)
            return [OCRImageJob(Path(tmp.name), "slice")]

    original_path: Path | None = None
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=str(TMP_DIR)) as tmp:
        tmp.write(image_bytes)
        original_path = Path(tmp.name)

    try:
        with Image.open(original_path) as image:
            image.load()
            if image.mode != "RGB":
                image = image.convert("RGB")
            width, height = image.size
            if OCR_BLOCK_MODE:
                block_jobs = prepare_chat_block_jobs(image)
                if len(block_jobs) >= 2:
                    original_path.unlink(missing_ok=True)
                    return block_jobs
            if height <= OCR_SLICE_MAX_HEIGHT:
                return [OCRImageJob(original_path, "slice")]

            jobs: list[OCRImageJob] = []
            step = max(400, OCR_SLICE_MAX_HEIGHT - OCR_SLICE_OVERLAP)
            top = 0
            index = 0
            while top < height:
                bottom = min(height, top + OCR_SLICE_MAX_HEIGHT)
                crop = image.crop((0, top, width, bottom))
                if crop.mode not in {"RGB", "L"}:
                    crop = crop.convert("RGB")
                slice_path = TMP_DIR / f"ocr_slice_{int(time.time() * 1000)}_{index}.png"
                crop.save(slice_path)
                jobs.append(OCRImageJob(slice_path, "slice"))
                if bottom >= height:
                    break
                top += step
                index += 1
            original_path.unlink(missing_ok=True)
            return jobs
    except Exception:
        return [OCRImageJob(original_path, "slice")]


def prepare_chat_block_jobs(image: Any) -> list[OCRImageJob]:
    blocks = detect_chat_blocks(image)
    if len(blocks) < 2 or len(blocks) > OCR_MAX_BLOCKS:
        return []

    jobs: list[OCRImageJob] = []
    timestamp = int(time.time() * 1000)
    for index, block in enumerate(blocks):
        left, top, right, bottom, label = block
        crop = image.crop((left, top, right, bottom))
        crop = enhance_ocr_crop(crop)
        path = TMP_DIR / f"ocr_block_{timestamp}_{index}.png"
        crop.save(path)
        jobs.append(OCRImageJob(path, "block", label))
    return jobs


def detect_chat_blocks(image: Any) -> list[tuple[int, int, int, int, str]]:
    from PIL import ImageStat

    width, height = image.size
    bg = estimate_background_color(image)
    target_width = min(420, max(180, width))
    scale = target_width / width
    target_height = max(1, int(height * scale))
    small = image.resize((target_width, target_height))
    pixels = small.load()
    row_active: list[bool] = []
    threshold = int(os.getenv("OCR_BLOCK_COLOR_THRESHOLD", "32"))
    min_active = max(3, int(target_width * 0.012))

    for y in range(target_height):
        active = 0
        for x in range(target_width):
            r, g, b = pixels[x, y][:3]
            if color_distance((r, g, b), bg) > threshold:
                active += 1
        row_active.append(active >= min_active)

    row_active = dilate_rows(row_active, radius=max(2, int(14 * scale)))
    segments = rows_to_segments(row_active)
    merged_segments = merge_segments(segments, gap=max(4, int(44 * scale)))

    blocks: list[tuple[int, int, int, int, str]] = []
    for start, end in merged_segments:
        top = max(0, int(start / scale) - 18)
        bottom = min(height, int((end + 1) / scale) + 18)
        if bottom - top < 24:
            continue

        crop = image.crop((0, top, width, bottom))
        bbox = content_bbox(crop, bg, threshold=threshold)
        if bbox is None:
            continue
        left, inner_top, right, inner_bottom = bbox
        left = max(0, left - 28)
        right = min(width, right + 28)
        refined_top = max(0, top + inner_top - 12)
        refined_bottom = min(height, top + inner_bottom + 12)
        if refined_bottom - refined_top < 20 or right - left < 40:
            continue
        label = infer_chat_side(left, right, width)
        blocks.append((left, refined_top, right, refined_bottom, label))

    blocks = merge_overlapping_blocks(blocks)
    if len(blocks) <= 1:
        return []

    # 过滤掉明显的状态栏/导航栏碎片，但保留居中的时间提示。
    filtered: list[tuple[int, int, int, int, str]] = []
    for left, top, right, bottom, label in blocks:
        block_height = bottom - top
        block_width = right - left
        area = block_height * block_width
        if top < height * 0.035 and block_height < 36:
            continue
        if area < 900:
            continue
        filtered.append((left, top, right, bottom, label))
    return filtered


def estimate_background_color(image: Any) -> tuple[int, int, int]:
    from PIL import ImageStat

    width, height = image.size
    sample = max(16, min(width, height) // 18)
    crops = [
        image.crop((0, 0, sample, sample)),
        image.crop((max(0, width - sample), 0, width, sample)),
        image.crop((0, max(0, height - sample), sample, height)),
        image.crop((max(0, width - sample), max(0, height - sample), width, height)),
    ]
    means = [ImageStat.Stat(crop).mean[:3] for crop in crops]
    return tuple(int(sum(values) / len(values)) for values in zip(*means))


def color_distance(left: tuple[int, int, int], right: tuple[int, int, int]) -> int:
    return max(abs(left[0] - right[0]), abs(left[1] - right[1]), abs(left[2] - right[2]))


def dilate_rows(rows: list[bool], radius: int) -> list[bool]:
    if radius <= 0:
        return rows
    output = rows[:]
    active_indexes = [idx for idx, value in enumerate(rows) if value]
    for idx in active_indexes:
        start = max(0, idx - radius)
        end = min(len(rows), idx + radius + 1)
        for pos in range(start, end):
            output[pos] = True
    return output


def rows_to_segments(rows: list[bool]) -> list[tuple[int, int]]:
    segments: list[tuple[int, int]] = []
    start: int | None = None
    for idx, active in enumerate(rows):
        if active and start is None:
            start = idx
        elif not active and start is not None:
            segments.append((start, idx - 1))
            start = None
    if start is not None:
        segments.append((start, len(rows) - 1))
    return segments


def merge_segments(segments: list[tuple[int, int]], gap: int) -> list[tuple[int, int]]:
    if not segments:
        return []
    merged = [segments[0]]
    for start, end in segments[1:]:
        prev_start, prev_end = merged[-1]
        if start - prev_end <= gap:
            merged[-1] = (prev_start, end)
        else:
            merged.append((start, end))
    return merged


def content_bbox(crop: Any, bg: tuple[int, int, int], threshold: int) -> tuple[int, int, int, int] | None:
    width, height = crop.size
    pixels = crop.load()
    left, top, right, bottom = width, height, -1, -1
    step = 2 if width * height > 250_000 else 1
    for y in range(0, height, step):
        for x in range(0, width, step):
            r, g, b = pixels[x, y][:3]
            if color_distance((r, g, b), bg) > threshold:
                left = min(left, x)
                top = min(top, y)
                right = max(right, x)
                bottom = max(bottom, y)
    if right < left or bottom < top:
        return None
    return left, top, right + 1, bottom + 1


def merge_overlapping_blocks(blocks: list[tuple[int, int, int, int, str]]) -> list[tuple[int, int, int, int, str]]:
    if not blocks:
        return []
    blocks = sorted(blocks, key=lambda item: (item[1], item[0]))
    merged = [blocks[0]]
    for block in blocks[1:]:
        left, top, right, bottom, label = block
        prev_left, prev_top, prev_right, prev_bottom, prev_label = merged[-1]
        if top <= prev_bottom + 10 and horizontal_overlap((left, right), (prev_left, prev_right)) > 0.35:
            merged[-1] = (
                min(left, prev_left),
                min(top, prev_top),
                max(right, prev_right),
                max(bottom, prev_bottom),
                label if label == prev_label else "",
            )
        else:
            merged.append(block)
    return merged


def horizontal_overlap(left: tuple[int, int], right: tuple[int, int]) -> float:
    overlap = max(0, min(left[1], right[1]) - max(left[0], right[0]))
    base = max(1, min(left[1] - left[0], right[1] - right[0]))
    return overlap / base


def infer_chat_side(left: int, right: int, width: int) -> str:
    center = (left + right) / 2
    block_width = right - left
    if block_width > width * 0.72:
        return ""
    if center < width * 0.45:
        return "左侧"
    if center > width * 0.55:
        return "右侧"
    return ""


def enhance_ocr_crop(crop: Any) -> Any:
    from PIL import Image, ImageOps

    if crop.mode != "RGB":
        crop = crop.convert("RGB")
    scale = 1.0
    if crop.width < 760:
        scale = min(2.4, 760 / max(1, crop.width))
    if scale > 1.01:
        crop = crop.resize((int(crop.width * scale), int(crop.height * scale)), Image.Resampling.LANCZOS)
    crop = ImageOps.expand(crop, border=16, fill="white")
    return crop


def run_windows_ocr_script(image_path: Path) -> dict:
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(OCR_SCRIPT),
            "-ImagePath",
            str(image_path),
            "-Language",
            os.getenv("WINDOWS_OCR_LANGUAGE", "zh-Hans-CN"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    if completed.returncode != 0:
        return {
            "ok": False,
            "error": (completed.stderr or completed.stdout or "Windows OCR 执行失败").strip(),
        }
    text = postprocess_ocr_text(completed.stdout.strip())
    return {"ok": bool(text), "text": text, "error": "" if text else "未识别出文字"}


def format_ocr_block_text(text: str, label: str) -> str:
    lines = [postprocess_ocr_text(line) for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    joined = " ".join(lines)
    joined = re.sub(r"\s{2,}", " ", joined).strip()
    if label and not re.match(r"^[^:：]{1,12}[:：]", joined):
        joined = f"{label}: {joined}"
    return joined


def merge_ocr_job_texts(job_texts: list[tuple[OCRImageJob, str]]) -> str:
    if not job_texts:
        return ""
    if any(job.role == "block" for job, _ in job_texts):
        parts: list[str] = []
        recent: list[tuple[str, int]] = []
        for job, text in job_texts:
            text = postprocess_ocr_text(text)
            if not text:
                continue
            key = normalize_ocr_line(text)
            duplicate_index = find_recent_duplicate(key, recent) if len(key) >= 8 else None
            if duplicate_index is not None:
                if ocr_line_quality(text) > ocr_line_quality(parts[duplicate_index]):
                    parts[duplicate_index] = text
                continue
            parts.append(text)
            recent.append((key, len(parts) - 1))
            recent = recent[-18:]
        return "\n\n".join(parts).strip()
    return merge_ocr_texts([text for _, text in job_texts])


def merge_ocr_texts(texts: list[str]) -> str:
    merged: list[str] = []
    recent: list[tuple[str, int]] = []
    for slice_index, text in enumerate(texts):
        lines = [postprocess_ocr_text(line) for line in text.splitlines()]
        lines = [line for line in lines if line]
        for line_index, line in enumerate(lines):
            line = postprocess_ocr_text(line)
            if not line:
                continue
            key = normalize_ocr_line(line)
            duplicate_index = find_recent_duplicate(key, recent) if slice_index > 0 and line_index < 12 else None
            if duplicate_index is not None:
                if ocr_line_quality(line) > ocr_line_quality(merged[duplicate_index]):
                    merged[duplicate_index] = line
                continue
            merged.append(line)
            recent.append((key, len(merged) - 1))
            recent = recent[-24:]
    return "\n".join(merged).strip()


def normalize_ocr_line(line: str) -> str:
    line = postprocess_ocr_text(line)
    return re.sub(r"[\s，。！？；：、,.!?;:|｜\-—_]+", "", line).lower()


def find_recent_duplicate(key: str, recent: list[tuple[str, int]]) -> int | None:
    if not key:
        return None
    for old_key, line_index in reversed(recent):
        if not old_key:
            continue
        if has_conflicting_numbers(key, old_key):
            continue
        if key == old_key or key in old_key or old_key in key:
            return line_index
        if same_numbered_chat_line(key, old_key):
            return line_index
        if difflib.SequenceMatcher(None, key, old_key).ratio() >= 0.76:
            return line_index
    return None


def same_numbered_chat_line(left: str, right: str) -> bool:
    left_match = re.search(r"([ab]|[甲乙丙丁]|用户|我|你)?第(\d+)句", left)
    right_match = re.search(r"([ab]|[甲乙丙丁]|用户|我|你)?第(\d+)句", right)
    return bool(left_match and right_match and left_match.group(2) == right_match.group(2))


def has_conflicting_numbers(left: str, right: str) -> bool:
    left_numbers = re.findall(r"\d+", left)
    right_numbers = re.findall(r"\d+", right)
    return bool(left_numbers and right_numbers and left_numbers != right_numbers)


def ocr_line_quality(line: str) -> int:
    normalized = normalize_ocr_line(line)
    score = len(normalized)
    score += sum(4 for word in ("聊天", "内容", "明天", "方便", "沟通") if word in line)
    score -= sum(3 for char in ("亻", "纟", "彳", "讠", "忄", "ii") if char in line)
    return score


def run_ocr(image_data_url: str) -> dict:
    image_bytes, suffix = parse_data_url(image_data_url)
    providers = []
    if os.getenv("OCR_PROVIDER", "").lower() in {"openai", "openai_compatible", "vision"}:
        providers.append(lambda: ocr_with_openai_compatible(image_data_url))
    providers.append(lambda: ocr_with_windows(image_bytes, suffix))

    errors = []
    for provider in providers:
        result = provider()
        if result.get("ok"):
            return result
        errors.append({"provider": result.get("provider"), "error": result.get("error")})
    return {"ok": False, "text": "", "errors": errors}


def postprocess_ocr_text(text: str) -> str:
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[，。！？；：、,.!?;:])", "", text)
    text = re.sub(r"(?<=[，。！？；：、])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def normalize_transcript(text: str) -> str:
    text = re.sub(r"\r\n?", "\n", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def get_focus_line(transcript: str, focus: str) -> str:
    focus = (focus or "").strip()
    if focus:
        return focus
    lines = [line.strip() for line in transcript.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def conversation_window(transcript: str, focus_line: str, before: int = 8) -> list[str]:
    lines = [line.strip() for line in transcript.splitlines() if line.strip()]
    if not lines:
        return []
    if focus_line:
        for idx in range(len(lines) - 1, -1, -1):
            if focus_line in lines[idx] or lines[idx] in focus_line:
                return lines[max(0, idx - before) : idx + 1]
    return lines[-before:]


def detect_context_signals(transcript: str, focus_line: str, relation: str, attitude: str) -> list[str]:
    text = normalize_transcript(transcript)
    focus = focus_line.strip()
    window = "\n".join(conversation_window(text, focus))
    signals: list[str] = []

    short_replies = {"嗯", "哦", "好", "行", "可以", "随便", "再说", "算了", "没事"}
    clean_focus = re.sub(r"^[^:：]{1,12}[:：]\s*", "", focus).strip()
    if clean_focus in short_replies or len(clean_focus) <= 3:
        signals.append("目标句很短，单独看信息量不足，必须依赖前文情绪和关系位置。")
    if any(mark in clean_focus for mark in ["吧", "再说", "看情况", "有空", "下次", "以后"]):
        signals.append("目标句带有缓冲或延后表达，可能是在降低承诺强度。")
    if any(mark in clean_focus for mark in ["不用", "算了", "没必要", "别", "不要", "不想"]):
        signals.append("目标句出现边界或拒绝信号，需要区分是情绪化拒绝还是明确决策。")
    if any(mark in clean_focus for mark in ["你觉得", "你看", "你决定", "随你", "都行"]):
        signals.append("目标句把选择权交回给对方，可能是在试探、回避表态或表达配合。")
    if any(mark in clean_focus for mark in ["谢谢", "麻烦", "辛苦", "不好意思"]):
        signals.append("目标句含礼貌缓冲，可能在维护关系面子或降低请求压力。")
    if "？" in clean_focus or "?" in clean_focus:
        signals.append("目标句是疑问形式，需要看前文是在追问事实、确认态度还是施加压力。")
    if "！" in clean_focus or "!" in clean_focus:
        signals.append("目标句有强调语气，情绪强度高于普通陈述。")
    if re.search(r"(哈哈|hhh|笑死|😂|🤣)", clean_focus):
        signals.append("目标句含玩笑/表情缓冲，可能是在软化真实意见或避免直接冲突。")
    if relation:
        signals.append(f"双方关系被标注为“{relation}”，解读时应考虑亲疏、权力差和默认沟通成本。")
    if attitude:
        signals.append(f"当前沟通态度被标注为“{attitude}”，这会影响同一句话的强弱和善意假设。")
    if len(window.splitlines()) >= 4:
        signals.append("前文有多轮互动，最新一句更可能是对前序压力、邀请、请求或情绪的回应。")
    return signals[:8]


def call_openai_compatible_analysis(prompt: str) -> dict | None:
    api_key = os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY")
    model = os.getenv("OPENAI_MODEL") or os.getenv("LLM_MODEL")
    base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    if not api_key or not model:
        return None

    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是一个严谨的中文对话语境解读助手。你不能声称知道对方真实内心，"
                    "只能给出基于上下文、关系、沟通态度和知识库证据的概率性判断。"
                    "必须区分事实、推断和不确定点。输出 JSON。"
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            data = json.loads(response.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        return json.loads(content)
    except (urllib.error.URLError, KeyError, json.JSONDecodeError, TimeoutError) as exc:
        return {"llm_error": str(exc)}


def make_analysis_prompt(payload: dict, evidence: list[dict], focus_line: str, signals: list[str]) -> str:
    evidence_text = "\n\n".join(
        f"[{idx + 1}] 来源：{item['source']} p.{item['page_start']}，相关度 {item.get('score')}\n{item['text'][:900]}"
        for idx, item in enumerate(evidence)
    )
    window = "\n".join(conversation_window(payload.get("transcript", ""), focus_line, before=12))
    return f"""
请解读聊天中“目标句”的真实沟通含义，但只能做概率性判断，不能断言对方真实内心。

双方关系：
{payload.get("relation") or "未提供"}

沟通态度/氛围：
{payload.get("attitude") or "未提供"}

目标句：
{focus_line}

目标句附近上下文：
{window}

已识别的语境信号：
{chr(10).join("- " + signal for signal in signals) or "无"}

知识库检索片段：
{evidence_text or "无"}

请输出 JSON，字段：
- summary: 一句话说明最可能意思
- likely_meanings: 数组，每项含 meaning, probability, why
- context_basis: 数组，说明来自上下文/关系/语气的依据
- knowledge_basis: 数组，说明引用了哪些知识库片段及如何支撑判断
- suggested_reply: 给用户一个低风险回复建议
- uncertainty: 数组，说明哪些信息不足会改变判断
- risk_note: 一句话提醒不要把推断当成事实
""".strip()


def local_analysis(payload: dict, evidence: list[dict], focus_line: str, signals: list[str]) -> dict:
    clean_focus = re.sub(r"^[^:：]{1,12}[:：]\s*", "", focus_line).strip()
    meanings: list[dict[str, Any]] = []

    if any(mark in clean_focus for mark in ["再说", "看情况", "有空", "下次", "以后"]):
        meanings.append(
            {
                "meaning": "更像是在降低承诺或暂时回避明确答复。",
                "probability": "中高",
                "why": "这类表达把决定推迟到未来，需要结合前文看是客观时间问题还是婉拒。",
            }
        )
    if any(mark in clean_focus for mark in ["不用", "算了", "没必要", "别", "不要", "不想"]):
        meanings.append(
            {
                "meaning": "可能是在建立边界、拒绝请求，或表达当前情绪不愿继续。",
                "probability": "中高",
                "why": "否定词直接落在行动或继续沟通上，但强度仍需看前文是否有冲突升级。",
            }
        )
    if any(mark in clean_focus for mark in ["随便", "都行", "你看着办", "你决定"]):
        meanings.append(
            {
                "meaning": "可能是让渡选择权，也可能是在测试你是否能主动承担安排。",
                "probability": "中",
                "why": "表面是配合，深层可能包含不想承担决定成本或不愿直接表达偏好。",
            }
        )
    if len(clean_focus) <= 3:
        meanings.append(
            {
                "meaning": "单句本身信息不足，更可能是在回应前文情绪或保持最低限度互动。",
                "probability": "中",
                "why": "短回复不能脱离前序问题、双方关系和最近互动密度判断。",
            }
        )
    if "?" in clean_focus or "？" in clean_focus:
        meanings.append(
            {
                "meaning": "可能是在确认事实，也可能是在要求你解释立场或补足信息。",
                "probability": "中",
                "why": "疑问句的真实功能要看它是否紧跟争议点、请求或情绪表达。",
            }
        )
    if not meanings:
        meanings.append(
            {
                "meaning": "更像是对前文的情绪性或关系性回应，而不只是字面信息传递。",
                "probability": "中",
                "why": "当前没有足够强的单句信号，应优先依据上下文、关系和互动节奏判断。",
            }
        )

    knowledge_basis = [
        {
            "source": f"{item['source']} p.{item['page_start']}",
            "use": "作为沟通语境、话术意图或关系压力判断的参考片段。",
            "score": item.get("score"),
        }
        for item in evidence[:4]
    ]
    return {
        "summary": meanings[0]["meaning"],
        "likely_meanings": meanings[:4],
        "context_basis": signals,
        "knowledge_basis": knowledge_basis,
        "suggested_reply": "建议先用低压确认句回应，例如：我理解你可能是在表达这个意思，我想确认一下，是不是还有别的顾虑？",
        "uncertainty": [
            "截图外的前史、最近冲突、线下语气和双方默认相处模式可能改变判断。",
            "如果 OCR 漏掉表情、撤回、时间间隔或上一句关键问题，结论需要重新评估。",
        ],
        "risk_note": "这只是基于语境和知识库的概率性解读，不能当作对方真实想法的事实证明。",
        "engine": "local_baseline",
    }


class Analyzer:
    def __init__(self) -> None:
        self.engine = ChatIntentAnalyzerV2()
        self.kb = self.engine.kb

    def analyze(self, payload: dict) -> dict:
        return self.engine.analyze(payload)

    def record_feedback(self, payload: dict) -> dict:
        return self.engine.record_feedback(payload)

    def health(self) -> dict:
        return self.engine.health()


def compact_evidence(evidence: list[dict]) -> list[dict]:
    return [
        {
            "source": item["source"],
            "page": item["page_start"],
            "score": item.get("score"),
            "snippet": item["text"][:320],
        }
        for item in evidence
    ]


INDEX_HTML = r"""
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>语境解读工作台</title>
  <style>
    :root {
      color-scheme: light;
      --bg: #f7f7f4;
      --panel: #ffffff;
      --text: #202124;
      --muted: #6b7280;
      --line: #d8d5cc;
      --accent: #0f766e;
      --accent-2: #7c2d12;
      --focus: #2563eb;
      --soft: #eef6f4;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: "Microsoft YaHei", "Segoe UI", Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      letter-spacing: 0;
    }
    header {
      padding: 16px 22px 12px;
      border-bottom: 1px solid var(--line);
      background: #fcfcfa;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
    }
    h1 {
      margin: 0;
      font-size: 20px;
      font-weight: 700;
    }
    .status {
      color: var(--muted);
      font-size: 13px;
      white-space: nowrap;
    }
    main {
      padding: 18px 22px 28px;
      display: grid;
      grid-template-columns: minmax(320px, 0.95fr) minmax(360px, 1.05fr);
      gap: 18px;
      max-width: 1440px;
      margin: 0 auto;
    }
    section {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      min-width: 0;
    }
    .panel-head {
      padding: 14px 16px;
      border-bottom: 1px solid var(--line);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }
    h2 {
      font-size: 15px;
      margin: 0;
    }
    .panel-body { padding: 16px; }
    label {
      display: block;
      font-size: 13px;
      font-weight: 650;
      margin-bottom: 7px;
    }
    textarea, input, select {
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 6px;
      font: inherit;
      color: var(--text);
      background: #fff;
      padding: 10px 11px;
      outline: none;
    }
    textarea:focus, input:focus, select:focus {
      border-color: var(--focus);
      box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
    }
    textarea {
      min-height: 220px;
      resize: vertical;
      line-height: 1.55;
    }
    .grid-2 {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 12px;
      margin-bottom: 13px;
    }
    .field { margin-bottom: 13px; }
    .dropzone {
      border: 1px dashed #aaa69a;
      border-radius: 8px;
      background: #fafaf8;
      min-height: 170px;
      display: grid;
      place-items: center;
      text-align: center;
      padding: 16px;
      cursor: pointer;
    }
    .dropzone:hover { border-color: var(--accent); background: var(--soft); }
    .dropzone img {
      max-width: 100%;
      max-height: 260px;
      border-radius: 6px;
      display: block;
    }
    .hint {
      color: var(--muted);
      font-size: 12px;
      line-height: 1.5;
    }
    .toolbar {
      display: flex;
      gap: 10px;
      align-items: center;
      flex-wrap: wrap;
      margin-top: 12px;
    }
    button {
      border: 1px solid transparent;
      border-radius: 6px;
      background: var(--accent);
      color: #fff;
      min-height: 38px;
      padding: 0 14px;
      font: inherit;
      font-weight: 650;
      cursor: pointer;
    }
    button.secondary {
      background: #fff;
      color: var(--text);
      border-color: var(--line);
    }
    button.warn {
      background: var(--accent-2);
    }
    button:disabled {
      opacity: 0.58;
      cursor: wait;
    }
    .result {
      white-space: pre-wrap;
      line-height: 1.6;
      font-size: 14px;
    }
    .result-block {
      border-top: 1px solid var(--line);
      padding: 14px 16px;
    }
    .badge {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      border-radius: 999px;
      padding: 0 9px;
      background: var(--soft);
      color: #115e59;
      font-size: 12px;
      font-weight: 650;
    }
    .evidence-item {
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 10px;
      margin-top: 10px;
      background: #fffdfa;
      line-height: 1.5;
      font-size: 13px;
    }
    .empty {
      color: var(--muted);
      padding: 36px 16px;
      text-align: center;
    }
    @media (max-width: 940px) {
      main { grid-template-columns: 1fr; padding: 12px; }
      header { align-items: flex-start; flex-direction: column; }
      .grid-2 { grid-template-columns: 1fr; }
      .status { white-space: normal; }
    }
  </style>
</head>
<body>
  <header>
    <h1>聊天语境解读工作台</h1>
    <div class="status" id="status">知识库加载中</div>
  </header>
  <main>
    <section>
      <div class="panel-head">
        <h2>输入</h2>
        <span class="badge">截图 OCR + 可编辑文本</span>
      </div>
      <div class="panel-body">
        <input id="fileInput" type="file" accept="image/*" hidden />
        <div class="field">
          <label>聊天截图</label>
          <div class="dropzone" id="dropzone">
            <div id="dropText">
              <strong>点击或拖入截图</strong>
              <div class="hint">支持微信、飞书、企业微信等截图。长截图会按聊天块分段识别，速度会慢一些；OCR 后请人工扫一眼，表情和撤回信息尤其容易漏。</div>
            </div>
            <img id="preview" alt="聊天截图预览" hidden />
          </div>
          <div class="toolbar">
            <button id="ocrBtn" class="secondary" type="button">识别截图</button>
            <button id="clearImageBtn" class="secondary" type="button">清除图片</button>
          </div>
        </div>

        <div class="grid-2">
          <div>
            <label for="relation">双方关系</label>
            <input id="relation" placeholder="例：同事、上下级、暧昧对象、客户、朋友" />
          </div>
          <div>
            <label for="attitude">沟通态度/氛围</label>
            <input id="attitude" placeholder="例：冷淡、试探、紧张、礼貌但疏离" />
          </div>
        </div>

        <div class="field">
          <label for="focusLine">要解读的句子</label>
          <input id="focusLine" placeholder="留空则默认解读最后一句" />
        </div>

        <div class="field">
          <label for="transcript">聊天文本</label>
          <textarea id="transcript" placeholder="OCR 结果会出现在这里，也可以直接粘贴：&#10;A: 你今天方便聊一下吗？&#10;B: 再说吧"></textarea>
        </div>

        <div class="toolbar">
          <button id="analyzeBtn" type="button">开始解读</button>
          <button id="sampleBtn" class="secondary" type="button">填入示例</button>
        </div>
      </div>
    </section>

    <section>
      <div class="panel-head">
        <h2>解读结果</h2>
        <span class="badge" id="engineBadge">等待输入</span>
      </div>
      <div id="output" class="empty">上传截图或粘贴聊天记录后开始分析。</div>
    </section>
  </main>

  <script>
    const statusEl = document.getElementById('status');
    const dropzone = document.getElementById('dropzone');
    const fileInput = document.getElementById('fileInput');
    const preview = document.getElementById('preview');
    const dropText = document.getElementById('dropText');
    const ocrBtn = document.getElementById('ocrBtn');
    const clearImageBtn = document.getElementById('clearImageBtn');
    const analyzeBtn = document.getElementById('analyzeBtn');
    const sampleBtn = document.getElementById('sampleBtn');
    const transcript = document.getElementById('transcript');
    const relation = document.getElementById('relation');
    const attitude = document.getElementById('attitude');
    const focusLine = document.getElementById('focusLine');
    const output = document.getElementById('output');
    const engineBadge = document.getElementById('engineBadge');
    let imageDataUrl = '';
    let lastAnalysisId = '';

    function setBusy(button, busy, label) {
      button.disabled = busy;
      if (label) button.textContent = busy ? '处理中' : label;
    }

    function renderResult(data) {
      engineBadge.textContent = data.engine || 'local';
      lastAnalysisId = data.analysis_id || '';
      const meanings = (data.likely_meanings || []).map((item, idx) =>
        `${idx + 1}. ${item.meaning || ''}\n   概率：${item.probability || '未给出'}${item.confidence ? ` / 置信度：${item.confidence}` : ''}\n   依据：${item.why || ''}${item.when_wrong ? `\n   可能不成立：${item.when_wrong}` : ''}`
      ).join('\n\n');
      const context = (data.context_basis || []).map(x => `- ${x}`).join('\n');
      const knowledge = (data.knowledge_basis || []).map(x => typeof x === 'string' ? `- ${x}` : `- ${x.source || ''}：${x.use || ''}`).join('\n');
      const uncertainty = (data.uncertainty || []).map(x => `- ${x}`).join('\n');
      const trace = (data.reasoning_trace || []).map(x => `- ${x}`).join('\n');
      const notMeaning = (data.not_meaning || []).map(x => `- ${x}`).join('\n');
      const profile = data.context_profile ? [
        `关系类型：${data.context_profile.relation_type || '未识别'}`,
        `对话目标：${data.context_profile.conversation_goal || '未识别'}`,
        `目标句功能：${(data.context_profile.target_speech_acts || []).join('、') || '未识别'}`,
        `前文压力：${data.context_profile.pressure_level || '未识别'}`,
        `情绪氛围：${data.context_profile.emotion_tone || '未识别'}`,
        `互动方向：${data.context_profile.speaker_dynamics || '未识别'}`
      ].join('\n') : '';
      const ruleCards = (data.rule_cards || []).slice(0, 5).map(card => `
        <div class="evidence-item">
          <strong>${escapeHtml(card.title || '')}</strong>
          <div>${escapeHtml(card.principle || '')}</div>
          <div class="hint">触发线索：${escapeHtml((card.cues || []).join('、'))}</div>
        </div>
      `).join('');
      const evidence = (data.evidence || []).map(item => `
        <div class="evidence-item">
          <strong>${escapeHtml(item.source)} p.${item.page}</strong>
          <div class="hint">相关度 ${item.score}</div>
          <div>${escapeHtml(item.snippet || '')}</div>
        </div>
      `).join('');
      output.className = '';
      output.innerHTML = `
        <div class="result-block result"><strong>目标句</strong>\n${escapeHtml(data.focus_line || '')}</div>
        <div class="result-block result"><strong>最可能意思</strong>\n${escapeHtml(data.summary || '')}</div>
        <div class="result-block result"><strong>表层意思</strong>\n${escapeHtml(data.literal_meaning || '无')}</div>
        <div class="result-block result"><strong>语境功能</strong>\n${escapeHtml(data.pragmatic_meaning || data.summary || '无')}</div>
        <div class="result-block result"><strong>关系动作</strong>\n${escapeHtml(data.relationship_move || '无')}</div>
        <div class="result-block result"><strong>语境画像</strong>\n${escapeHtml(profile || '无')}</div>
        <div class="result-block result"><strong>可能含义</strong>\n${escapeHtml(meanings || '无')}</div>
        <div class="result-block result"><strong>判断路径</strong>\n${escapeHtml(trace || '无')}</div>
        <div class="result-block result"><strong>上下文依据</strong>\n${escapeHtml(context || '无')}</div>
        <div class="result-block result"><strong>参考依据</strong>\n${escapeHtml(knowledge || '无')}</div>
        <div class="result-block"><strong>规则卡片</strong>${ruleCards || '<div class="hint">无</div>'}</div>
        <div class="result-block result"><strong>低风险回复</strong>\n${escapeHtml(data.suggested_reply || '')}</div>
        <div class="result-block result"><strong>不要过度解读为</strong>\n${escapeHtml(notMeaning || '无')}</div>
        <div class="result-block result"><strong>不确定点</strong>\n${escapeHtml(uncertainty || '')}</div>
        <div class="result-block result"><strong>风险提醒</strong>\n${escapeHtml(data.risk_note || '')}</div>
        <div class="result-block"><strong>检索片段</strong>${evidence || '<div class="hint">无</div>'}</div>
        <div class="result-block">
          <strong>反馈学习</strong>
          <div class="hint">你的反馈会保存在本地，后续分析会读取相似反馈作为校准样本。</div>
          <div class="toolbar">
            <button id="feedbackGoodBtn" class="secondary" type="button">这个判断准</button>
            <button id="feedbackBadBtn" class="warn" type="button">这个判断不准</button>
          </div>
        </div>
      `;
      const goodBtn = document.getElementById('feedbackGoodBtn');
      const badBtn = document.getElementById('feedbackBadBtn');
      if (goodBtn) goodBtn.addEventListener('click', () => sendFeedback('accurate'));
      if (badBtn) badBtn.addEventListener('click', () => {
        const correction = prompt('你觉得哪里不准？可以写一句正确解读或缺失背景。') || '';
        sendFeedback('inaccurate', correction);
      });
    }

    async function sendFeedback(assessment, correction = '') {
      if (!lastAnalysisId) {
        alert('当前没有可反馈的分析结果');
        return;
      }
      try {
        const response = await fetch('/api/feedback', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            analysis_id: lastAnalysisId,
            assessment,
            correction,
            focus_line: focusLine.value,
            relation: relation.value,
            attitude: attitude.value
          })
        });
        const data = await response.json();
        statusEl.textContent = data.ok ? '反馈已保存到本地' : '反馈保存失败';
      } catch (error) {
        statusEl.textContent = '反馈请求失败';
        alert(error.message);
      }
    }

    function escapeHtml(value) {
      return String(value)
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#039;');
    }

    function loadFile(file) {
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        imageDataUrl = reader.result;
        preview.src = imageDataUrl;
        preview.hidden = false;
        dropText.hidden = true;
      };
      reader.readAsDataURL(file);
    }

    dropzone.addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', () => loadFile(fileInput.files[0]));
    dropzone.addEventListener('dragover', event => {
      event.preventDefault();
      dropzone.style.borderColor = '#0f766e';
    });
    dropzone.addEventListener('dragleave', () => {
      dropzone.style.borderColor = '';
    });
    dropzone.addEventListener('drop', event => {
      event.preventDefault();
      dropzone.style.borderColor = '';
      loadFile(event.dataTransfer.files[0]);
    });

    clearImageBtn.addEventListener('click', () => {
      imageDataUrl = '';
      preview.src = '';
      preview.hidden = true;
      dropText.hidden = false;
      fileInput.value = '';
    });

    ocrBtn.addEventListener('click', async () => {
      if (!imageDataUrl) {
        alert('请先上传截图');
        return;
      }
      setBusy(ocrBtn, true, '识别截图');
      statusEl.textContent = '正在识别截图';
      try {
        const response = await fetch('/api/ocr', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ imageDataUrl })
        });
        const data = await response.json();
        if (data.ok) {
          transcript.value = data.text;
          const sliceInfo = data.slices && data.slices > 1 ? `，长截图已切成 ${data.slices} 段` : '';
          const layoutInfo = data.layout ? `，${data.layout}` : '';
          statusEl.textContent = `OCR 完成：${data.provider}${layoutInfo}${sliceInfo}`;
        } else {
          statusEl.textContent = 'OCR 未完成，可手动粘贴文本';
          alert('OCR 未完成：' + JSON.stringify(data.errors || data.error || '', null, 2));
        }
      } catch (error) {
        statusEl.textContent = 'OCR 请求失败';
        alert(error.message);
      } finally {
        setBusy(ocrBtn, false, '识别截图');
      }
    });

    analyzeBtn.addEventListener('click', async () => {
      if (!transcript.value.trim()) {
        alert('请先提供聊天文本');
        return;
      }
      setBusy(analyzeBtn, true, '开始解读');
      statusEl.textContent = '正在检索知识库并分析';
      try {
        const response = await fetch('/api/analyze', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            transcript: transcript.value,
            relation: relation.value,
            attitude: attitude.value,
            focus_line: focusLine.value
          })
        });
        const data = await response.json();
        renderResult(data);
        statusEl.textContent = '分析完成';
      } catch (error) {
        statusEl.textContent = '分析失败';
        alert(error.message);
      } finally {
        setBusy(analyzeBtn, false, '开始解读');
      }
    });

    sampleBtn.addEventListener('click', () => {
      relation.value = '同事，最近因为项目排期有压力';
      attitude.value = '礼貌但有点回避，双方都不想把话说得太重';
      focusLine.value = 'B: 再说吧，我这两天有点忙';
      transcript.value = [
        'A: 这个方案你今晚能不能帮我看一下？',
        'B: 今晚可能不太方便。',
        'A: 就十分钟，明早要交。',
        'B: 再说吧，我这两天有点忙'
      ].join('\n');
    });

    fetch('/api/health')
      .then(r => r.json())
      .then(data => { statusEl.textContent = `知识库 ${data.chunks} 个片段，规则卡 ${data.rules || 0} 张，反馈 ${data.feedback || 0} 条`; })
      .catch(() => { statusEl.textContent = '服务未就绪'; });
  </script>
</body>
</html>
"""


class AppHandler(BaseHTTPRequestHandler):
    analyzer: Analyzer | None = None

    def log_message(self, fmt: str, *args: Any) -> None:
        timestamp = time.strftime("%H:%M:%S")
        print(f"[{timestamp}] {self.address_string()} {fmt % args}")

    def do_GET(self) -> None:
        if self.path in {"/", "/index.html"}:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(INDEX_HTML.encode("utf-8"))
            return
        if self.path == "/api/health":
            analyzer = self.get_analyzer()
            health = analyzer.health()
            self.respond(*json_bytes({"ok": True, "chunks": len(analyzer.kb.chunks), **health}))
            return
        self.respond(*json_bytes({"error": "not found"}, status=404))

    def do_POST(self) -> None:
        try:
            if self.path == "/api/ocr":
                payload = read_request_json(self)
                result = run_ocr(payload.get("imageDataUrl", ""))
                self.respond(*json_bytes(result))
                return
            if self.path == "/api/analyze":
                payload = read_request_json(self)
                result = self.get_analyzer().analyze(payload)
                self.respond(*json_bytes(result))
                return
            if self.path == "/api/feedback":
                payload = read_request_json(self)
                result = self.get_analyzer().record_feedback(payload)
                self.respond(*json_bytes(result))
                return
            self.respond(*json_bytes({"error": "not found"}, status=404))
        except Exception as exc:
            self.respond(*json_bytes({"error": str(exc)}, status=500))

    def get_analyzer(self) -> Analyzer:
        if AppHandler.analyzer is None:
            AppHandler.analyzer = Analyzer()
        return AppHandler.analyzer

    def respond(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    AppHandler.analyzer = Analyzer()
    server = ThreadingHTTPServer((DEFAULT_HOST, DEFAULT_PORT), AppHandler)
    print(f"语境解读工作台已启动：http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    print("按 Ctrl+C 停止服务")
    server.serve_forever()


if __name__ == "__main__":
    main()
