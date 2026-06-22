# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from kb_builder import KnowledgeBase, build_knowledge_base


ROOT = Path(__file__).resolve().parent
RULE_DIR = ROOT / "data" / "rules"
RULE_CARDS_PATH = RULE_DIR / "rule_cards.json"
FEEDBACK_DIR = ROOT / "data" / "feedback"
ANALYSIS_LOG_PATH = FEEDBACK_DIR / "analysis_records.jsonl"
FEEDBACK_LOG_PATH = FEEDBACK_DIR / "feedback.jsonl"


@dataclass
class ChatMessage:
    index: int
    speaker: str
    content: str
    raw: str
    is_target: bool = False


@dataclass
class RuleCard:
    id: str
    title: str
    principle: str
    cues: list[str]
    applies_when: list[str]
    counter_signals: list[str]
    source_query: str
    pdf_evidence: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class StructuredChat:
    messages: list[ChatMessage]
    target_index: int
    target_speaker: str
    target_content: str
    target_raw: str
    before: list[ChatMessage]
    after: list[ChatMessage]


def normalize_text(text: str) -> str:
    text = re.sub(r"\r\n?", "\n", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def strip_speaker_prefix(line: str) -> tuple[str, str]:
    line = line.strip()
    match = re.match(r"^([^:：]{1,24})[:：]\s*(.+)$", line)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return "未知", line


def compact_chunk(chunk: dict[str, Any], limit: int = 360) -> dict[str, Any]:
    text = re.sub(r"\s+", " ", chunk.get("text", "")).strip()
    return {
        "source": chunk.get("source", ""),
        "page": chunk.get("page_start", ""),
        "score": chunk.get("score"),
        "snippet": text[:limit],
    }


def cjk_ratio(text: str) -> float:
    if not text:
        return 0.0
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return cjk / max(1, len(text))


class PDFRuleExtractor:
    """把 PDF 检索片段提炼成可复用的沟通判断规则卡。"""

    def __init__(self, kb: KnowledgeBase) -> None:
        self.kb = kb

    def load_or_build(self, force: bool = False) -> list[RuleCard]:
        RULE_DIR.mkdir(parents=True, exist_ok=True)
        if RULE_CARDS_PATH.exists() and not force:
            payload = json.loads(RULE_CARDS_PATH.read_text(encoding="utf-8"))
            return [RuleCard(**item) for item in payload.get("cards", [])]

        cards = self._build_local_cards()
        payload = {"version": 2, "built_at": int(time.time()), "cards": [asdict(card) for card in cards]}
        RULE_CARDS_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return cards

    def _build_local_cards(self) -> list[RuleCard]:
        blueprints = [
            {
                "id": "delayed_commitment",
                "title": "模糊承诺和延迟回应",
                "query": "再说 看情况 有空 下次 以后 忙 不太方便 拒绝 回避",
                "principle": "当对方没有接住具体请求，而是把决定推迟到未来，重点不在字面时间，而在承诺强度下降。",
                "cues": ["再说", "看情况", "有空", "下次", "以后", "不太方便", "忙"],
                "applies_when": ["前文存在邀请、请求、催促或需要对方给明确答复。", "对方没有给出替代时间或具体行动。"],
                "counter_signals": ["对方主动给出明确替代方案。", "对方前后文持续表现出积极投入。"],
            },
            {
                "id": "boundary_refusal",
                "title": "边界表达和软拒绝",
                "query": "不用 算了 不要 别 没必要 不想 拒绝 边界 压力",
                "principle": "否定表达要先判断落点：是拒绝具体行动、拒绝情绪压力，还是拒绝继续沟通。",
                "cues": ["不用", "算了", "不要", "别", "没必要", "不想", "不方便"],
                "applies_when": ["前文出现推进、要求、解释压力或冲突升级。", "目标句否定的是继续推进的动作。"],
                "counter_signals": ["否定后马上给出可执行替代方案。", "否定对象只是某个小细节而非整体互动。"],
            },
            {
                "id": "choice_transfer",
                "title": "选择权回抛和责任转移",
                "query": "随便 都行 你看 你决定 无所谓 选择 主动 承担",
                "principle": "把选择权交回给对方，可能是配合，也可能是在避免暴露真实偏好或避免承担决定责任。",
                "cues": ["随便", "都行", "你看", "你决定", "无所谓", "看你"],
                "applies_when": ["对话正在做安排、分工或关系试探。", "对方没有同步表达自己的偏好。"],
                "counter_signals": ["对方明确说出底线、偏好或原因。", "双方长期默认由你做决定。"],
            },
            {
                "id": "polite_buffer",
                "title": "礼貌缓冲和面子维护",
                "query": "谢谢 麻烦 辛苦 不好意思 礼貌 缓和 情绪 面子",
                "principle": "礼貌词常用于降低请求压力或冲突强度，不能只按字面客气理解。",
                "cues": ["谢谢", "麻烦", "辛苦", "不好意思", "抱歉"],
                "applies_when": ["对方提出请求、拒绝、解释或结束话题。", "关系存在上下级、客户、同事等面子成本。"],
                "counter_signals": ["双方亲密且长期使用同样口头禅。", "礼貌词后面跟着明确、直接的事实说明。"],
            },
            {
                "id": "question_pressure",
                "title": "疑问句的追问、确认和反压",
                "query": "为什么 你觉得 是吗 什么意思 问题 追问 确认 反问",
                "principle": "疑问句不一定是在要信息，也可能是在要求解释、确认立场或把压力反推给对方。",
                "cues": ["为什么", "你觉得", "是吗", "什么意思", "？", "?"],
                "applies_when": ["前文有争议、迟疑、要求或情绪评价。", "目标句问的是立场、动机或责任。"],
                "counter_signals": ["问题只涉及客观信息，且前文无明显情绪压力。"],
            },
            {
                "id": "short_reply",
                "title": "短回复的信息量和关系信号",
                "query": "嗯 哦 好 行 可以 沉默 冷淡 回复 信息 情绪",
                "principle": "短回复本身含义很少，它的意义主要来自前文问题强度、关系亲疏和连续互动节奏。",
                "cues": ["嗯", "哦", "好", "行", "可以", "知道了"],
                "applies_when": ["目标句极短。", "前文对方需要表态、解释或安抚。"],
                "counter_signals": ["双方正在处理纯事务确认。", "短回复后马上补充说明或行动。"],
            },
            {
                "id": "emotion_softener",
                "title": "玩笑、表情和情绪软化",
                "query": "哈哈 表情 玩笑 缓和 尴尬 情绪 气氛",
                "principle": "玩笑和表情可能是在软化真实意见，也可能是在降低尴尬，不能自动等同于开心或认同。",
                "cues": ["哈哈", "hhh", "笑死", "😂", "🤣", "捂脸"],
                "applies_when": ["目标句涉及拒绝、批评、试探或暧昧表达。", "玩笑后仍没有给出实质承诺。"],
                "counter_signals": ["前后文持续轻松且没有利益冲突。"],
            },
            {
                "id": "negative_spillover",
                "title": "负面情绪外溢和攻击性表达",
                "query": "负面 情绪 攻击 对立 悲观 失落 冲突 反驳",
                "principle": "当对话进入攻击、对立或负面情绪外溢时，目标句往往先承担情绪功能，再承担信息功能。",
                "cues": ["烦", "随你", "别说了", "你总是", "算了", "无语"],
                "applies_when": ["前文有指责、否定、反复解释或情绪升级。", "目标句的语气强于信息本身。"],
                "counter_signals": ["对方明确把情绪和事实分开说明。"],
            },
            {
                "id": "relationship_probe",
                "title": "关系试探和投入度测试",
                "query": "试探 关系 投入 主动 交友 搭讪 吸引 价值",
                "principle": "在亲密、暧昧或陌生破冰场景中，一句话可能同时在传递信息和测试对方投入度。",
                "cues": ["你猜", "看你表现", "你怎么想", "随你", "真的吗"],
                "applies_when": ["双方关系不是纯事务关系。", "目标句在索要态度、主动性或情绪反馈。"],
                "counter_signals": ["上下文是明确工作事务或标准流程。"],
            },
            {
                "id": "work_coordination",
                "title": "工作协作中的责任和风险转移",
                "query": "工作 同事 项目 方案 截止 明天 领导 客户 责任 风险",
                "principle": "工作语境下的模糊表达常和时间、责任、风险归属有关，不能直接套亲密关系解读。",
                "cues": ["方案", "项目", "客户", "领导", "明天", "今晚", "交付", "排期"],
                "applies_when": ["双方是同事、上下级、客户或合作方。", "前文有截止时间、任务分配或确认责任。"],
                "counter_signals": ["双方明确在聊私人情绪或关系问题。"],
            },
        ]

        cards: list[RuleCard] = []
        for item in blueprints:
            evidence = self._search_readable(item["query"], limit=3)
            cards.append(
                RuleCard(
                    id=item["id"],
                    title=item["title"],
                    principle=item["principle"],
                    cues=item["cues"],
                    applies_when=item["applies_when"],
                    counter_signals=item["counter_signals"],
                    source_query=item["query"],
                    pdf_evidence=[compact_chunk(chunk, limit=260) for chunk in evidence],
                )
            )
        return cards

    def _search_readable(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        results = self.kb.search(query, limit=12)
        readable = [item for item in results if cjk_ratio(item.get("text", "")) >= 0.45]
        return (readable or results)[:limit]


class ChatStructurer:
    def structure(self, transcript: str, focus_line: str = "") -> StructuredChat:
        lines = [line.strip() for line in normalize_text(transcript).splitlines() if line.strip()]
        messages = [self._parse_line(idx, line) for idx, line in enumerate(lines)]
        if not messages:
            messages = [ChatMessage(index=0, speaker="未知", content="", raw="", is_target=True)]

        target_index = self._find_target_index(messages, focus_line)
        for message in messages:
            message.is_target = message.index == target_index

        target = messages[target_index]
        before = messages[max(0, target_index - 12) : target_index]
        after = messages[target_index + 1 : target_index + 4]
        return StructuredChat(
            messages=messages,
            target_index=target_index,
            target_speaker=target.speaker,
            target_content=target.content,
            target_raw=target.raw,
            before=before,
            after=after,
        )

    def _parse_line(self, idx: int, line: str) -> ChatMessage:
        speaker, content = strip_speaker_prefix(line)
        return ChatMessage(index=idx, speaker=speaker, content=content, raw=line)

    def _find_target_index(self, messages: list[ChatMessage], focus_line: str) -> int:
        focus = focus_line.strip()
        if focus:
            focus_content = strip_speaker_prefix(focus)[1]
            for message in reversed(messages):
                if focus in message.raw or message.raw in focus or focus_content in message.content:
                    return message.index
        return messages[-1].index


class ContextAnalyzer:
    def analyze(self, chat: StructuredChat, relation: str, attitude: str) -> dict[str, Any]:
        target = chat.target_content
        before_text = "\n".join(message.raw for message in chat.before)
        all_context = f"{before_text}\n{target}"

        relation_type = self._classify_relation(relation)
        goal = self._classify_goal(all_context, relation_type)
        target_acts = self._target_speech_acts(target)
        pressure = self._pressure_level(chat, goal)
        emotion = self._emotion_tone(all_context, attitude)
        dynamics = self._speaker_dynamics(chat, target_acts, pressure)
        signals = self._signals(chat, relation, attitude, goal, target_acts, pressure, emotion, dynamics)

        return {
            "relation_text": relation or "未提供",
            "relation_type": relation_type,
            "attitude_text": attitude or "未提供",
            "conversation_goal": goal,
            "target_speech_acts": target_acts,
            "pressure_level": pressure,
            "emotion_tone": emotion,
            "speaker_dynamics": dynamics,
            "signals": signals,
            "missing_info": self._missing_info(chat, relation, attitude),
        }

    def _classify_relation(self, relation: str) -> str:
        text = relation or ""
        if any(word in text for word in ["上级", "领导", "老板", "下属"]):
            return "权力不对等的工作关系"
        if any(word in text for word in ["客户", "甲方", "乙方", "合作方"]):
            return "交易/合作关系"
        if any(word in text for word in ["同事", "项目", "工作"]):
            return "工作协作关系"
        if any(word in text for word in ["暧昧", "喜欢", "对象", "恋人", "前任"]):
            return "亲密/暧昧关系"
        if any(word in text for word in ["朋友", "同学"]):
            return "熟人朋友关系"
        return "未明确关系"

    def _classify_goal(self, text: str, relation_type: str) -> str:
        if any(word in text for word in ["方案", "项目", "客户", "领导", "排期", "交付", "明早", "今晚", "截止"]):
            return "工作协作/任务推进"
        if any(word in text for word in ["能不能", "帮我", "麻烦", "方便", "看一下", "发我", "给我"]):
            return "请求对方投入时间或行动"
        if any(word in text for word in ["吃饭", "吃个饭", "吃顿饭", "见面", "出来", "约", "电影", "喝"]):
            return "邀约/关系推进"
        if any(word in text for word in ["为什么", "你怎么", "算了", "别说", "无语", "生气", "吵"]):
            return "冲突解释/情绪处理"
        if relation_type == "亲密/暧昧关系":
            return "关系确认/投入度试探"
        return "普通信息交换"

    def _target_speech_acts(self, content: str) -> list[str]:
        acts: list[str] = []
        if any(word in content for word in ["再说", "看情况", "有空", "下次", "以后", "晚点", "改天"]):
            acts.append("延迟承诺")
        if any(word in content for word in ["不太", "不方便", "没空", "忙", "不用", "算了", "不要", "别", "不想"]):
            acts.append("软拒绝/边界")
        if any(word in content for word in ["随便", "都行", "你看", "你决定", "无所谓", "看你"]):
            acts.append("选择权回抛")
        if any(word in content for word in ["谢谢", "麻烦", "辛苦", "不好意思", "抱歉"]):
            acts.append("礼貌缓冲")
        if "?" in content or "？" in content or any(word in content for word in ["为什么", "什么意思", "你觉得"]):
            acts.append("提问/追问")
        if re.search(r"(哈哈|hhh|笑死|😂|🤣|捂脸)", content):
            acts.append("玩笑缓冲")
        if len(re.sub(r"\s+", "", content)) <= 3:
            acts.append("短回复")
        if any(word in content for word in ["好", "可以", "行", "没问题"]) and len(content) <= 8:
            acts.append("低成本同意")
        return acts or ["普通陈述"]

    def _pressure_level(self, chat: StructuredChat, goal: str) -> str:
        before_text = "\n".join(message.content for message in chat.before)
        score = 0
        score += len(re.findall(r"[?？]", before_text))
        score += sum(1 for word in ["能不能", "帮我", "必须", "赶紧", "马上", "今晚", "明早", "截止", "就十分钟"] if word in before_text)
        if goal in {"工作协作/任务推进", "请求对方投入时间或行动"}:
            score += 1
        if len(chat.before) >= 4:
            score += 1
        if score >= 4:
            return "高"
        if score >= 2:
            return "中"
        return "低"

    def _emotion_tone(self, text: str, attitude: str) -> str:
        combined = f"{text}\n{attitude}"
        if any(word in combined for word in ["冷淡", "疏离", "敷衍", "哦", "嗯"]):
            return "偏冷/低投入"
        if any(word in combined for word in ["紧张", "压力", "催", "急", "明早", "今晚"]):
            return "有压力"
        if any(word in combined for word in ["生气", "烦", "无语", "攻击", "对立", "吵"]):
            return "冲突/防御"
        if any(word in combined for word in ["礼貌", "客气", "不好意思", "谢谢", "麻烦"]):
            return "礼貌克制"
        if any(word in combined for word in ["哈哈", "轻松", "玩笑"]):
            return "轻松/玩笑"
        return "不明显"

    def _speaker_dynamics(self, chat: StructuredChat, target_acts: list[str], pressure: str) -> str:
        if pressure in {"中", "高"} and any(act in target_acts for act in ["延迟承诺", "软拒绝/边界"]):
            return "前文一方在推进，目标说话人正在降低承诺或退出压力"
        if any(act == "选择权回抛" for act in target_acts):
            return "目标说话人把决定权或责任回交给对方"
        if any(act == "提问/追问" for act in target_acts):
            return "目标说话人把对话从回答转为要求解释或确认"
        return "互动推进方向不明显"

    def _signals(
        self,
        chat: StructuredChat,
        relation: str,
        attitude: str,
        goal: str,
        target_acts: list[str],
        pressure: str,
        emotion: str,
        dynamics: str,
    ) -> list[str]:
        signals = [
            f"对话目标：{goal}",
            f"目标句功能：{'、'.join(target_acts)}",
            f"前文压力：{pressure}",
            f"情绪氛围：{emotion}",
            f"互动方向：{dynamics}",
        ]
        if relation:
            signals.append(f"关系输入：{relation}")
        if attitude:
            signals.append(f"态度输入：{attitude}")
        if len(chat.before) >= 3:
            signals.append("目标句不是孤立表达，前文已有多轮铺垫。")
        return signals

    def _missing_info(self, chat: StructuredChat, relation: str, attitude: str) -> list[str]:
        missing: list[str] = []
        if not relation:
            missing.append("双方关系未填写，容易误判一句话的强弱。")
        if not attitude:
            missing.append("沟通氛围未填写，难以判断礼貌、冷淡或玩笑。")
        if len(chat.before) < 2:
            missing.append("目标句前文太少，建议多截几轮上下文。")
        return missing


class FeedbackStore:
    def __init__(self) -> None:
        FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)

    def save_analysis(self, analysis: dict[str, Any]) -> None:
        record = {
            "analysis_id": analysis.get("analysis_id"),
            "created_at": int(time.time()),
            "focus_line": analysis.get("focus_line"),
            "summary": analysis.get("summary"),
            "context_profile": analysis.get("context_profile", {}),
            "likely_meanings": analysis.get("likely_meanings", [])[:3],
        }
        with ANALYSIS_LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def save_feedback(self, payload: dict[str, Any]) -> dict[str, Any]:
        record = {
            "created_at": int(time.time()),
            "analysis_id": payload.get("analysis_id"),
            "assessment": payload.get("assessment"),
            "correction": payload.get("correction", ""),
            "focus_line": payload.get("focus_line", ""),
            "relation": payload.get("relation", ""),
            "attitude": payload.get("attitude", ""),
        }
        with FEEDBACK_LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return {"ok": True, "saved": record}

    def similar_feedback(self, focus_content: str, limit: int = 5) -> list[dict[str, Any]]:
        if not FEEDBACK_LOG_PATH.exists():
            return []
        focus_key = self._key(focus_content)
        records: list[dict[str, Any]] = []
        for line in FEEDBACK_LOG_PATH.read_text(encoding="utf-8").splitlines()[-200:]:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = self._key(item.get("focus_line", ""))
            if key and (key in focus_key or focus_key in key or item.get("correction")):
                records.append(item)
        return records[-limit:]

    def count(self) -> int:
        if not FEEDBACK_LOG_PATH.exists():
            return 0
        return sum(1 for line in FEEDBACK_LOG_PATH.read_text(encoding="utf-8").splitlines() if line.strip())

    def _key(self, text: str) -> str:
        text = strip_speaker_prefix(text or "")[1]
        return re.sub(r"[\s，。！？；：、,.!?;:|｜\-—_]+", "", text).lower()


class IntentReasoner:
    def __init__(self, kb: KnowledgeBase, rule_cards: list[RuleCard], feedback: FeedbackStore) -> None:
        self.kb = kb
        self.rule_cards = rule_cards
        self.feedback = feedback

    def reason(self, payload: dict[str, Any], chat: StructuredChat, profile: dict[str, Any]) -> dict[str, Any]:
        selected_cards = self._select_rule_cards(chat, profile)
        evidence = self._select_pdf_evidence(chat, profile)
        similar_feedback = self.feedback.similar_feedback(chat.target_content)

        llm_result = self._llm_reason(payload, chat, profile, selected_cards, evidence, similar_feedback)
        if llm_result:
            result = self._normalize_result(llm_result, chat, profile, selected_cards, evidence)
            result["engine"] = "v2_llm_reasoner"
        else:
            result = self._local_reason(chat, profile, selected_cards, evidence, similar_feedback)
            result["engine"] = "v2_local_reasoner"

        result["version"] = "v2"
        result["analysis_id"] = self._analysis_id(payload, chat)
        result["feedback_enabled"] = True
        return result

    def _select_rule_cards(self, chat: StructuredChat, profile: dict[str, Any]) -> list[RuleCard]:
        target = chat.target_content
        acts = profile.get("target_speech_acts", [])
        goal = profile.get("conversation_goal", "")
        relation = profile.get("relation_type", "")
        scored: list[tuple[int, RuleCard]] = []
        for card in self.rule_cards:
            score = 0
            score += sum(4 for cue in card.cues if cue and cue in target)
            score += sum(3 for act in acts if any(word in card.title or word in card.principle for word in act.split("/")))
            score += 2 if "工作" in goal and "工作" in card.title else 0
            score += 2 if "关系" in goal and "关系" in card.title else 0
            score += 1 if "工作" in relation and "工作" in card.title else 0
            if card.id == "negative_spillover" and profile.get("emotion_tone") == "冲突/防御":
                score += 4
            if score:
                scored.append((score, card))
        if not scored:
            scored = [(1, card) for card in self.rule_cards if card.id in {"short_reply", "question_pressure", "polite_buffer"}]
        scored.sort(key=lambda item: item[0], reverse=True)
        return [card for _, card in scored[:5]]

    def _select_pdf_evidence(self, chat: StructuredChat, profile: dict[str, Any]) -> list[dict[str, Any]]:
        query = "\n".join(
            [
                profile.get("relation_type", ""),
                profile.get("conversation_goal", ""),
                " ".join(profile.get("target_speech_acts", [])),
                "\n".join(message.raw for message in chat.before[-8:]),
                chat.target_raw,
            ]
        )
        results = self.kb.search(query, limit=10)
        readable = [item for item in results if cjk_ratio(item.get("text", "")) >= 0.45]
        return (readable or results)[:6]

    def _llm_reason(
        self,
        payload: dict[str, Any],
        chat: StructuredChat,
        profile: dict[str, Any],
        cards: list[RuleCard],
        evidence: list[dict[str, Any]],
        similar_feedback: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        api_key = os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY")
        model = os.getenv("OPENAI_MODEL") or os.getenv("LLM_MODEL")
        base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        if not api_key or not model:
            return None

        prompt = self._make_llm_prompt(payload, chat, profile, cards, evidence, similar_feedback)
        request_payload = {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是中文聊天语境判读引擎。你的任务不是按关键词猜测，而是先判断目标句在当前对话中的功能，"
                        "再结合双方关系、压力点、情绪变化和对话目标给出概率性解释。"
                        "PDF 和规则卡片只能作为参考框架、反例提醒和术语辅助，不能强行套用，也不能覆盖上下文判断。"
                        "不要断言对方真实内心，只输出 JSON。"
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.15,
            "response_format": {"type": "json_object"},
        }
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(request_payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                data = json.loads(response.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            return json.loads(content)
        except Exception:
            return None

    def _make_llm_prompt(
        self,
        payload: dict[str, Any],
        chat: StructuredChat,
        profile: dict[str, Any],
        cards: list[RuleCard],
        evidence: list[dict[str, Any]],
        similar_feedback: list[dict[str, Any]],
    ) -> str:
        messages = "\n".join(
            f"{message.index + 1}. {message.raw}{'  <-- 目标句' if message.is_target else ''}"
            for message in chat.messages
        )
        card_text = "\n\n".join(
            f"[{idx + 1}] {card.title}\n原则：{card.principle}\n适用：{'；'.join(card.applies_when)}\n反例：{'；'.join(card.counter_signals)}"
            for idx, card in enumerate(cards)
        )
        evidence_text = "\n\n".join(
            f"[{idx + 1}] {item.get('source')} p.{item.get('page_start')}：{re.sub(r'\\s+', ' ', item.get('text', ''))[:520]}"
            for idx, item in enumerate(evidence)
        )
        feedback_text = "\n".join(
            f"- 历史反馈：{item.get('assessment')}；修正：{item.get('correction')}"
            for item in similar_feedback
            if item.get("correction")
        ) or "无"
        return f"""
请按 V2 判读流程分析目标句。

用户输入关系：{payload.get("relation") or "未提供"}
用户输入氛围：{payload.get("attitude") or "未提供"}

结构化聊天：
{messages}

语境画像：
{json.dumps(profile, ensure_ascii=False, indent=2)}

规则卡片：
{card_text}

PDF 参考片段（只作为辅助，不是硬性判断依据）：
{evidence_text}

可参考的历史反馈：
{feedback_text}

输出 JSON，字段必须包括：
summary: 一句话结论
literal_meaning: 表层意思
pragmatic_meaning: 语境中的沟通功能
relationship_move: 这句话在关系/权力/责任上做了什么
likely_meanings: 数组，每项含 meaning, probability, confidence, why, when_wrong
context_basis: 数组
knowledge_basis: 数组，说明规则卡/PDF只如何辅助判断；不能写成唯一依据
reasoning_trace: 数组，说明判断步骤
not_meaning: 数组，说明不能过度解读成什么
suggested_reply: 低风险回复
uncertainty: 数组
risk_note: 一句话风险提醒

判断优先级：
1. 聊天上下文和目标句在对话中的功能最高。
2. 双方关系、沟通态度、压力点和情绪变化第二。
3. 规则卡片和 PDF 片段只用于校准、提供反例、提醒常见沟通机制。
4. 如果 PDF 片段与当前上下文明显不匹配，必须明确说明不采用。
""".strip()

    def _local_reason(
        self,
        chat: StructuredChat,
        profile: dict[str, Any],
        cards: list[RuleCard],
        evidence: list[dict[str, Any]],
        similar_feedback: list[dict[str, Any]],
    ) -> dict[str, Any]:
        acts = profile.get("target_speech_acts", [])
        goal = profile.get("conversation_goal", "")
        pressure = profile.get("pressure_level", "低")
        emotion = profile.get("emotion_tone", "不明显")
        content = chat.target_content

        meanings = self._candidate_meanings(content, acts, goal, pressure, emotion, profile)
        primary = meanings[0]
        context_basis = profile.get("signals", [])
        knowledge_basis = [
            f"参考规则卡《{card.title}》：{card.principle}" for card in cards[:3]
        ]
        if similar_feedback:
            knowledge_basis.append("已读取历史反馈；若用户曾修正类似句子，后续可用于校准判断。")

        return {
            "summary": primary["meaning"],
            "literal_meaning": self._literal_meaning(content),
            "pragmatic_meaning": primary["meaning"],
            "relationship_move": self._relationship_move(acts, goal, pressure),
            "likely_meanings": meanings,
            "context_basis": context_basis,
            "knowledge_basis": knowledge_basis,
            "reasoning_trace": self._reasoning_trace(chat, profile, cards),
            "not_meaning": self._not_meaning(acts, goal),
            "suggested_reply": self._suggest_reply(acts, goal, pressure, emotion),
            "uncertainty": profile.get("missing_info", [])
            + [
                "截图外的前史、线下语气、表情和时间间隔可能改变判断。",
                "本地 V2 引擎不能像大模型一样完整理解隐喻和复杂关系史；配置文本模型后会优先结合上下文语境推理，PDF 只作参考。",
            ],
            "risk_note": "这是基于上下文、关系和参考规则的概率判断，不能当作对方真实想法的事实证明。",
            "context_profile": profile,
            "conversation": self._conversation_payload(chat),
            "rule_cards": [asdict(card) for card in cards],
            "evidence": [compact_chunk(item) for item in evidence],
        }

    def _candidate_meanings(
        self,
        content: str,
        acts: list[str],
        goal: str,
        pressure: str,
        emotion: str,
        profile: dict[str, Any],
    ) -> list[dict[str, Any]]:
        meanings: list[dict[str, Any]] = []
        if "延迟承诺" in acts and pressure in {"中", "高"}:
            meanings.append(
                {
                    "meaning": "对方更像是在降低承诺强度，用延后决定来退出当前压力。",
                    "probability": "高",
                    "confidence": 0.78,
                    "why": "前文存在推进或请求，目标句没有给明确时间/方案，而是把决定推到之后。",
                    "when_wrong": "如果对方随后主动给出具体替代时间，这就更可能只是客观忙。",
                }
            )
        if "延迟承诺" in acts and "邀约" in goal:
            meanings.append(
                {
                    "meaning": "对方暂时不接你的关系推进，可能是在保留选择权或兴趣不足。",
                    "probability": "中高",
                    "confidence": 0.68,
                    "why": "邀约场景里，模糊时间常常意味着不想现在承诺。",
                    "when_wrong": "如果对方一直主动找你并提出补约，不能直接判断为兴趣低。",
                }
            )
        if "软拒绝/边界" in acts:
            meanings.append(
                {
                    "meaning": "对方在设边界或软拒绝，重点是让当前推进停下来。",
                    "probability": "中高" if pressure != "低" else "中",
                    "confidence": 0.72 if pressure != "低" else 0.58,
                    "why": "目标句包含否定/不便/忙等信号，且需要结合前文是否有压力判断强度。",
                    "when_wrong": "如果否定只针对一个细节，并且对方给了替代方案，则不是整体拒绝。",
                }
            )
        if "选择权回抛" in acts:
            meanings.append(
                {
                    "meaning": "对方把决定权交回给你，可能是在回避表态、测试你是否主动，或降低自己的责任。",
                    "probability": "中",
                    "confidence": 0.62,
                    "why": "这类话表面配合，但没有同步给出偏好或承诺。",
                    "when_wrong": "如果双方长期默认由你安排，这可能只是习惯性配合。",
                }
            )
        if "提问/追问" in acts and emotion in {"冲突/防御", "有压力"}:
            meanings.append(
                {
                    "meaning": "这句疑问更可能是在要求你解释或把压力反推回来，而不是单纯询问信息。",
                    "probability": "中高",
                    "confidence": 0.66,
                    "why": "疑问句出现在压力或争议之后，功能常从获取信息转向确认立场。",
                    "when_wrong": "如果前文只是缺少事实信息，它可能只是普通确认。",
                }
            )
        if "短回复" in acts:
            meanings.append(
                {
                    "meaning": "目标句信息量很低，更像最低限度回应；真实含义取决于前文问题强度和关系氛围。",
                    "probability": "中",
                    "confidence": 0.55,
                    "why": "短回复不能脱离上下文判断，尤其要看它是否回应了对方真正的问题。",
                    "when_wrong": "纯事务确认场景下，短回复可能就是正常确认。",
                }
            )
        if not meanings:
            meanings.append(
                {
                    "meaning": "这句话目前更像普通回应；没有足够强的语境信号支持深层判断。",
                    "probability": "中",
                    "confidence": 0.5,
                    "why": "目标句缺少明显的拒绝、试探、转移或情绪信号。",
                    "when_wrong": "如果截图外有冲突或暧昧前史，判断会明显变化。",
                }
            )
        return meanings[:4]

    def _literal_meaning(self, content: str) -> str:
        if not content:
            return "目标句为空或 OCR 未识别。"
        if any(word in content for word in ["忙", "不方便"]):
            return "对方字面上在说当前时间或状态不方便。"
        if any(word in content for word in ["再说", "看情况", "下次", "以后"]):
            return "对方字面上把决定推迟到之后。"
        if any(word in content for word in ["好", "可以", "行"]):
            return "对方字面上表示同意或收到。"
        return f"对方字面上表达：{content}"

    def _relationship_move(self, acts: list[str], goal: str, pressure: str) -> str:
        if "延迟承诺" in acts or "软拒绝/边界" in acts:
            return "把互动从“现在给承诺”调整为“暂时不承诺/不继续推进”。"
        if "选择权回抛" in acts:
            return "把决定责任交给对方，自己保持低暴露。"
        if "提问/追问" in acts:
            return "把自己从回答者位置转到追问者位置。"
        if pressure == "高":
            return "在高压力语境下维持最低限度回应。"
        return "关系动作不强，主要是信息回应。"

    def _reasoning_trace(self, chat: StructuredChat, profile: dict[str, Any], cards: list[RuleCard]) -> list[str]:
        return [
            f"先定位目标句：第 {chat.target_index + 1} 句，由“{chat.target_speaker}”发出。",
            f"再看对话目标：{profile.get('conversation_goal')}，而不是只看目标句关键词。",
            f"前文压力被判为：{profile.get('pressure_level')}；目标句功能为：{'、'.join(profile.get('target_speech_acts', []))}。",
            f"结合关系类型：{profile.get('relation_type')}；情绪氛围：{profile.get('emotion_tone')}。",
            "最后用规则卡片和 PDF 片段做参考校准；如果与当前上下文不匹配，不强行采用。",
        ] + [f"参考规则卡：《{card.title}》。" for card in cards[:2]]

    def _not_meaning(self, acts: list[str], goal: str) -> list[str]:
        notes = ["不能据此断言对方真实内心，只能判断当前对话里的沟通功能。"]
        if "延迟承诺" in acts:
            notes.append("不能直接等同于讨厌你；它更稳定地说明当前承诺意愿不足。")
        if "软拒绝/边界" in acts:
            notes.append("不能自动理解为永久拒绝，需要看是否给替代方案。")
        if "工作" in goal:
            notes.append("工作语境下不要过度套亲密关系话术，优先看责任、时间和风险。")
        return notes

    def _suggest_reply(self, acts: list[str], goal: str, pressure: str, emotion: str) -> str:
        if "延迟承诺" in acts and "工作" in goal:
            return "明白，我不硬催你。如果今天不方便，我先按现有版本推进；你方便时再补充关键意见。"
        if "延迟承诺" in acts:
            return "好，我不逼你现在定。你方便的时候告诉我就行。"
        if "软拒绝/边界" in acts:
            return "理解，那我先不继续推进了。如果你后面愿意再聊，我再配合。"
        if "提问/追问" in acts:
            return "我先确认一下，你是在问事实，还是担心我刚才的处理方式？"
        if "选择权回抛" in acts:
            return "那我先给一个方案，你看是否舒服；如果不合适你直接说。"
        return "我理解你的意思。为了避免误会，我确认一下：你主要是在表达这个点吗？"

    def _conversation_payload(self, chat: StructuredChat) -> dict[str, Any]:
        return {
            "target_index": chat.target_index,
            "target_speaker": chat.target_speaker,
            "target_content": chat.target_content,
            "messages": [asdict(message) for message in chat.messages],
            "window": [asdict(message) for message in chat.before + [chat.messages[chat.target_index]] + chat.after],
        }

    def _normalize_result(
        self,
        result: dict[str, Any],
        chat: StructuredChat,
        profile: dict[str, Any],
        cards: list[RuleCard],
        evidence: list[dict[str, Any]],
    ) -> dict[str, Any]:
        result.setdefault("summary", result.get("pragmatic_meaning", "未能生成结论"))
        result.setdefault("likely_meanings", [])
        result.setdefault("context_basis", profile.get("signals", []))
        result.setdefault("knowledge_basis", [f"参考规则卡《{card.title}》：{card.principle}" for card in cards[:3]])
        result.setdefault("reasoning_trace", self._reasoning_trace(chat, profile, cards))
        result.setdefault("suggested_reply", self._suggest_reply(profile.get("target_speech_acts", []), profile.get("conversation_goal", ""), profile.get("pressure_level", ""), profile.get("emotion_tone", "")))
        result.setdefault("uncertainty", profile.get("missing_info", []))
        result.setdefault("risk_note", "这是概率性解读，不能当作对方真实想法的事实证明。")
        result["context_profile"] = profile
        result["conversation"] = self._conversation_payload(chat)
        result["rule_cards"] = [asdict(card) for card in cards]
        result["evidence"] = [compact_chunk(item) for item in evidence]
        return result

    def _analysis_id(self, payload: dict[str, Any], chat: StructuredChat) -> str:
        raw = json.dumps(
            {
                "time": time.time(),
                "target": chat.target_raw,
                "relation": payload.get("relation", ""),
                "attitude": payload.get("attitude", ""),
            },
            ensure_ascii=False,
        )
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


class ChatIntentAnalyzerV2:
    def __init__(self) -> None:
        chunks = build_knowledge_base()
        self.kb = KnowledgeBase(chunks)
        self.rule_extractor = PDFRuleExtractor(self.kb)
        self.rule_cards = self.rule_extractor.load_or_build()
        self.structurer = ChatStructurer()
        self.context_analyzer = ContextAnalyzer()
        self.feedback = FeedbackStore()
        self.reasoner = IntentReasoner(self.kb, self.rule_cards, self.feedback)

    def analyze(self, payload: dict[str, Any]) -> dict[str, Any]:
        transcript = normalize_text(payload.get("transcript", ""))
        chat = self.structurer.structure(transcript, payload.get("focus_line", ""))
        profile = self.context_analyzer.analyze(chat, payload.get("relation", ""), payload.get("attitude", ""))
        result = self.reasoner.reason(payload, chat, profile)
        result["focus_line"] = chat.target_raw
        self.feedback.save_analysis(result)
        return result

    def record_feedback(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.feedback.save_feedback(payload)

    def health(self) -> dict[str, Any]:
        return {
            "rules": len(self.rule_cards),
            "feedback": self.feedback.count(),
            "rule_cache": str(RULE_CARDS_PATH),
        }
