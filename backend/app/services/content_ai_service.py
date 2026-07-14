import json
import re
from collections import Counter
from typing import Any, Optional

from app.models.content_studio import ContentPersona, ContentReferenceNote
from app.services.cover_ai_gateway import CoverAIGateway, CoverAIProviderError

AI_GATEWAY = CoverAIGateway()
COMMON_TERMS = [
    '避坑', '干货', '建议收藏', '亲测', '真的', '一定要', '家人们', '宝子们', '模板', '清单', '步骤', '效率', '对比', '新手', '直接抄',
]
TOPIC_TAG_RE = re.compile(r'#([\w\u4e00-\u9fff]+)')
EMOJI_RE = re.compile(r'[\U0001F300-\U0001FAFF\u2600-\u27BF]')
AREA_NUMBER_RE = re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)\s*(?:多)?\s*(?:㎡|m²|m2|平方米|平米|平(?!层|台|均|方))')
COMMENT_BARE_AREA_RE = re.compile(
    r'(?<![\d.])(\d{2,3})(?![\d.])(?=\s*(?:方|平|㎡|m²|m2|总价|价格|单价|报价|首付|多少钱|多少|户型|现在|还|的|吗|嘛|呀|啊|$))'
)
STATION_NAME_RE = re.compile(r'([\u4e00-\u9fffA-Za-z0-9]{2,12}站)')
GENERIC_STATION_TERMS = {'地铁站', '公交站', '车站', '站点'}
CUSTOMER_FEEDBACK_KEYS = (
    'verified_customer_feedback',
    'customer_feedback',
    'real_customer_feedback',
    'known_customer_feedback',
)
PLACEHOLDER_NOTE_BODY_MARKERS = (
    '当前未配置小红书解析服务',
    '已先保存链接',
    '后台可继续补全',
    '配置解析服务后可重新导入',
    '预览抓取超时',
)
COMMENT_TOPIC_DRIFT_RULES = (
    {
        'source_hints': ('配镜', '眼镜', '镜片', '镜架', '度数', '验光', '近视', '远视', '散光', '蔡司', '隐形眼镜', '美瞳'),
        'comment_hints': ('配镜', '眼镜', '镜片', '镜架', '度数', '验光', '近视', '远视', '散光', '蔡司', '隐形眼镜', '美瞳'),
    },
    {
        'source_hints': ('房源', '户型', '总价', '首付', '车位', '会所', '交付', '样板间', '洋房', '别墅', '㎡', '平米', '平方米'),
        'comment_hints': ('房源', '户型', '总价', '首付', '车位', '会所', '交付', '样板间', '洋房', '别墅'),
    },
    {
        'source_hints': ('中药', '本草', '药材', '方单', '草药', '饮片', '硫熏', '药铺', '铺子', '枸杞', '当归', '陈皮'),
        'comment_hints': ('中药', '本草', '药材', '方单', '草药', '饮片', '硫熏', '枸杞', '当归', '陈皮'),
    },
)
HERBAL_SOURCE_HINTS = ('中药', '本草', '药材', '方单', '草药', '饮片', '硫熏', '药铺', '铺子', '枸杞', '当归', '陈皮')
HERBAL_PAIRING_CONTEXT_HINTS = ('按方', '方子', '方单', '药材', '中药', '草药', '本草', '饮片', '抓', '配齐', '分装', '磨粉')
GENERIC_PAIRING_RE = re.compile(r'(?:线上)?(?:可以|能|能不能|怎么|咋|可不可以)?[^，。！？?]{0,8}配(?:吗|嘛|呀|啊|不)')
REAL_ESTATE_AIISH_COMMENT_PATTERNS = (
    '这边',
    '那边',
    '这种',
    '这类',
    '约看',
    '到什么价位',
    '到什么价',
    '价格到',
    '能看吗',
    '能看不',
    '可以看吗',
    '对外开放',
    '开放吗',
)
REAL_ESTATE_PLACE_TERMS = (
    '苏州园区',
    '园区',
    '姑苏',
    '狮山',
    '沙洲湖',
    '太仓',
    '万达',
    '港城',
    '新区',
    '上海',
)
REAL_ESTATE_SOURCE_HINTS = COMMENT_TOPIC_DRIFT_RULES[1]['source_hints'] + (
    '建发',
    '璟园',
    '云湖上',
    '朗云',
    '朗月',
    '置业',
    '楼盘',
    '买房',
    '豪宅',
    '改善',
    '大平层',
    '红盘',
    '现房',
    '单价',
    '价格',
    '优惠',
    '特价',
)
REAL_ESTATE_DETAIL_TERMS_REQUIRE_SOURCE = (
    '小高层',
    '叠墅',
    '叠拼',
    '联排',
)
REAL_ESTATE_COMMENT_BANNED_TOPIC_TERMS = (
    '园林',
    '会所',
    '架空层',
    '综合体',
    '学府',
    '学区',
    '几房',
    '几卫',
    '几梯几户',
)
REAL_ESTATE_ALLOWED_COMMENT_TOPIC_RE = re.compile(
    r'(单价|总价|首付|价格|价位|什么价|优惠|特价|还有|还在|房|户型图|样板间|车位|装修|毛坯|交付|收房|拿钥匙|实景|恭喜|羡慕|几套|几层|可选|面积|平方|㎡|平)'
)


class ContentAIService:
    @staticmethod
    def _compact_identity_text(value: Any) -> str:
        return re.sub(r'[\s_\-]+', '', str(value or '').strip()).lower()

    @classmethod
    def _is_note_id_text(cls, value: Any, note_id: Any = None) -> bool:
        compact = cls._compact_identity_text(value)
        if not compact:
            return False
        note_compact = cls._compact_identity_text(note_id)
        if note_compact and compact in {note_compact, note_compact[-8:]}:
            return True
        return bool(re.fullmatch(r'[0-9a-f]{8,32}', compact))

    @classmethod
    def _is_placeholder_note_title(cls, value: Any, note_id: Any = None) -> bool:
        compact = cls._compact_identity_text(value)
        if not compact:
            return False
        if re.fullmatch(r'目标笔记\d*', compact):
            return True
        if re.fullmatch(r'待补全对标笔记[0-9a-z]*', compact):
            return True
        if re.fullmatch(r'参考笔记(?:未命名|[0-9a-z]{6,32})?', compact):
            return True
        return cls._is_note_id_text(value, note_id)

    @staticmethod
    def _is_placeholder_note_body(value: Any) -> bool:
        text_value = str(value or '').strip()
        return bool(text_value and any(marker in text_value for marker in PLACEHOLDER_NOTE_BODY_MARKERS))

    @staticmethod
    def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
        return any(term in text for term in terms)

    @classmethod
    def _is_real_estate_source(cls, text: str) -> bool:
        return cls._contains_any(text, REAL_ESTATE_SOURCE_HINTS)

    @staticmethod
    def _normalize_area_number(value: Any) -> str:
        text = str(value or '').strip()
        if not text:
            return ''
        if '.' in text:
            text = text.rstrip('0').rstrip('.')
        return text

    @classmethod
    def _extract_area_numbers(cls, text: Any) -> set[str]:
        return {
            normalized
            for normalized in (
                cls._normalize_area_number(match.group(1))
                for match in AREA_NUMBER_RE.finditer(str(text or ''))
            )
            if normalized
        }

    @classmethod
    def _extract_comment_area_numbers(cls, text: Any) -> set[str]:
        explicit = cls._extract_area_numbers(text)
        bare = {
            normalized
            for normalized in (
                cls._normalize_area_number(match.group(1))
                for match in COMMENT_BARE_AREA_RE.finditer(str(text or ''))
            )
            if normalized
        }
        return explicit | bare

    @staticmethod
    def _extract_station_names(text: Any) -> set[str]:
        return {
            match.group(1)
            for match in STATION_NAME_RE.finditer(str(text or ''))
            if match.group(1) not in GENERIC_STATION_TERMS
        }

    @staticmethod
    def _extract_comment_preview_texts(note: dict[str, Any]) -> list[str]:
        raw_items: list[Any] = []
        source_meta = note.get('source_meta')
        if isinstance(source_meta, dict) and isinstance(source_meta.get('comment_preview'), list):
            raw_items.extend(source_meta.get('comment_preview') or [])
        if isinstance(note.get('comment_preview'), list):
            raw_items.extend(note.get('comment_preview') or [])

        result: list[str] = []
        for item in raw_items:
            text = item.get('content') if isinstance(item, dict) else item
            text_value = re.sub(r'\s+', ' ', str(text or '').strip())
            if text_value and text_value not in result:
                result.append(text_value)
        return result[:12]

    @classmethod
    def _comment_matches_note_source(cls, note: dict[str, Any], comment: str) -> bool:
        comment_text = str(comment or '')
        tags = note.get('tags') or []
        source_text = "\n".join(
            [
                str(note.get('title') or ''),
                str(note.get('body_text') or ''),
                str(note.get('author_name') or ''),
                " ".join(str(tag) for tag in tags) if isinstance(tags, list) else str(tags),
            ]
        )
        for rule in COMMENT_TOPIC_DRIFT_RULES:
            comment_has_domain = cls._contains_any(comment_text, rule['comment_hints'])
            source_has_domain = cls._contains_any(source_text, rule['source_hints'])
            if comment_has_domain and not source_has_domain:
                return False
        if (
            cls._contains_any(source_text, HERBAL_SOURCE_HINTS)
            and GENERIC_PAIRING_RE.search(comment_text)
            and not cls._contains_any(comment_text, HERBAL_PAIRING_CONTEXT_HINTS)
        ):
            return False
        source_is_real_estate = cls._is_real_estate_source(source_text)
        if source_is_real_estate and cls._contains_any(comment_text, REAL_ESTATE_AIISH_COMMENT_PATTERNS):
            return False
        if source_is_real_estate:
            if cls._contains_any(comment_text, REAL_ESTATE_COMMENT_BANNED_TOPIC_TERMS):
                return False
            if not REAL_ESTATE_ALLOWED_COMMENT_TOPIC_RE.search(comment_text):
                return False
            if any(term in comment_text and term not in source_text for term in REAL_ESTATE_PLACE_TERMS):
                return False
            if any(term in comment_text and term not in source_text for term in REAL_ESTATE_DETAIL_TERMS_REQUIRE_SOURCE):
                return False
        comment_stations = cls._extract_station_names(comment_text)
        if comment_stations and not comment_stations.issubset(cls._extract_station_names(source_text)):
            return False
        comment_areas = cls._extract_comment_area_numbers(comment)
        if not comment_areas:
            return True
        source_areas = cls._extract_area_numbers(source_text)
        return comment_areas.issubset(source_areas)

    @classmethod
    def filter_note_comments(
        cls,
        note: dict[str, Any],
        comments: list[Any],
        *,
        limit: Optional[int] = None,
    ) -> list[str]:
        result: list[str] = []
        for item in comments or []:
            comment = re.sub(r'\s+', ' ', str(item or '').strip())
            if not 4 <= len(comment) <= 80:
                continue
            if not cls._comment_matches_note_source(note, comment):
                continue
            if comment not in result:
                result.append(comment)
            if limit is not None and len(result) >= max(1, int(limit)):
                break
        return result

    @classmethod
    def _verified_customer_feedback(cls, note: dict[str, Any]) -> list[str]:
        raw_items: list[Any] = []
        for key in CUSTOMER_FEEDBACK_KEYS:
            value = note.get(key)
            if isinstance(value, list):
                raw_items.extend(value)
            elif value:
                raw_items.append(value)
        source_meta = note.get('source_meta')
        if isinstance(source_meta, dict):
            for key in CUSTOMER_FEEDBACK_KEYS:
                value = source_meta.get(key)
                if isinstance(value, list):
                    raw_items.extend(value)
                elif value:
                    raw_items.append(value)

        feedback: list[str] = []
        for item in raw_items:
            text = re.sub(r'\s+', ' ', str(item or '').strip())
            if 4 <= len(text) <= 80 and text not in feedback:
                feedback.append(text)
        return feedback[:5]

    @staticmethod
    def _provider_error_summary(exc: Exception) -> str:
        return (str(exc).strip() or type(exc).__name__)[:120]

    @classmethod
    async def _chat_json(cls, system_prompt: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not AI_GATEWAY.is_text_configured():
            raise CoverAIProviderError('内容工坊文本模型未配置')
        response = await AI_GATEWAY._post_json(
            '/chat/completions',
            {
                'model': AI_GATEWAY.text_model,
                'messages': [
                    {'role': 'system', 'content': system_prompt},
                    {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
                ],
                'temperature': 0.35,
                'max_tokens': 2400,
                'response_format': {'type': 'json_object'},
            },
            base_url=AI_GATEWAY.text_base_url,
            api_key=AI_GATEWAY.text_api_key,
        )
        return AI_GATEWAY._parse_json_text(AI_GATEWAY._extract_chat_text(response))

    @staticmethod
    def _collect_keywords(text: str, limit: int = 6) -> list[str]:
        picks: list[str] = []
        for tag in TOPIC_TAG_RE.findall(text or ''):
            clean = str(tag or '').strip()
            if clean and clean not in picks:
                picks.append(clean)
        for term in COMMON_TERMS:
            if term in (text or '') and term not in picks:
                picks.append(term)
        pieces = re.findall(r'[\u4e00-\u9fff]{2,6}', text or '')
        for item, _ in Counter(pieces).most_common(20):
            if item in picks:
                continue
            picks.append(item)
            if len(picks) >= limit:
                break
        return picks[:limit]

    @staticmethod
    def _detect_hook_type(title: str) -> str:
        text = str(title or '')
        if re.search(r'\d', text):
            return '数字型'
        if any(keyword in text for keyword in ['避坑', '别再', '不要', '千万']):
            return '避坑型'
        if any(keyword in text.lower() for keyword in ['vs', '差在哪', '对比']):
            return '对比型'
        if any(keyword in text for keyword in ['为什么', '居然', '竟然']):
            return '好奇型'
        return '经验型'

    @staticmethod
    def _detect_tone(text: str) -> str:
        raw = str(text or '')
        if any(term in raw for term in ['家人们', '宝子们', '姐妹们']):
            return '亲和种草型'
        if any(term in raw for term in ['步骤', '方法', '清单', '总结']):
            return '专业干货型'
        if any(term in raw for term in ['避坑', '踩坑', '别再']):
            return '避坑提醒型'
        return '亲和经验型'

    @staticmethod
    def _emoji_density(text: str) -> str:
        count = len(EMOJI_RE.findall(text or ''))
        if count == 0:
            return '几乎不用 emoji'
        if count <= 3:
            return '少量点缀 emoji'
        if count <= 8:
            return '中等密度 emoji'
        return '高密度 emoji'

    @staticmethod
    def _structure(text: str) -> str:
        raw = str(text or '')
        if re.search(r'(^|\n)\s*[1-9一二三四五六七八九][、.．)]', raw):
            return '开头钩子 + 分点拆解 + 结尾行动引导'
        if raw.count('\n') >= 3:
            return '短句分段 + 重点前置 + 结尾互动'
        return '标题吸睛 + 正文展开 + 结尾收口'

    @classmethod
    def _persona_prompt(cls, tone: str, keywords: list[str], structure: str, emoji_density: str) -> str:
        keyword_line = '、'.join(keywords[:6]) if keywords else '亲测、建议收藏、少走弯路'
        return (
            f'你是一位适合小红书的{tone}创作者。'
            f'写作时优先使用“{keyword_line}”这类表达。'
            f'整体结构采用“{structure}”。'
            f'Emoji 规则：{emoji_density}。'
            '标题要短、结果前置，正文多用短句和自然换行，结尾加入收藏或评论引导。'
            '允许借鉴对标的结构和情绪，但不要照搬对标原句、具体案例和品牌信息。'
        )

    @classmethod
    def _fallback_reference_analysis(cls, note: ContentReferenceNote) -> dict[str, Any]:
        text = f'{note.title or ""}\n{note.body_text or ""}'
        keywords = cls._collect_keywords(text, limit=4)
        hook_type = cls._detect_hook_type(note.title or '')
        trust_signal = '案例/经验' if any(term in text for term in ['亲测', '实测', '经验']) else '清单/步骤'
        visual_traits = ['标题结果前置', '短句分段']
        if note.image_urls_json:
            visual_traits.append('多图承接信息密度')
        return {
            'hook_type': hook_type,
            'target_audience': '对当前主题有明确需求、希望快速拿结果的人',
            'emotional_trigger': '降低试错成本 + 给到明确结果承诺',
            'trust_signal': trust_signal,
            'content_structure': cls._structure(text),
            'visual_traits': visual_traits,
            'explosion_hypothesis': '标题表达结果感，正文结构清晰，可直接拿来用，容易触发收藏。',
            'reusable_patterns': keywords[:3] or ['结果先行', '短句拆解', '结尾引导收藏'],
            'forbidden_copy_points': ['不要复用原文案例', '不要直接复刻原句', '不要照搬原图和品牌信息'],
            'innovation_angles': ['换一个更细的人群切口', '把结果表达得更具体', '保留结构但换成新的案例素材'],
        }

    @classmethod
    def _fallback_aggregate_analysis(cls, references: list[ContentReferenceNote]) -> dict[str, Any]:
        titles = ' | '.join([item.title or '' for item in references])
        keywords = cls._collect_keywords(titles + '\n' + '\n'.join(item.body_text or '' for item in references), limit=6)
        return {
            'common_patterns': keywords[:4] or ['结果前置', '收藏导向', '短句结构'],
            'outlier_patterns': ['部分对标更强调情绪表达，可作为差异化方向'],
            'winning_combinations': ['数字/清单标题 + 分点正文 + 收藏引导', '经验感开头 + 步骤拆解 + 结尾行动建议'],
            'innovation_recommendations': ['保留高点击结构，但替换成人群更窄的切口', '把标题结果写得更具体', '加入更明确的场景词'],
            'risk_notes': ['不要直接复制原句', '不要照搬原图素材', '不要复用原案例和品牌名'],
        }

    @classmethod
    def _fallback_persona(cls, references: list[ContentReferenceNote], name: Optional[str] = None) -> dict[str, Any]:
        text = '\n'.join(f'{item.title or ""}\n{item.body_text or ""}' for item in references)
        tone = cls._detect_tone(text)
        keywords = cls._collect_keywords(text, limit=6)
        structure = cls._structure(text)
        emoji_density = cls._emoji_density(text)
        persona_name = name or f'{tone}人设'
        return {
            'name': persona_name,
            'tone': tone,
            'keywords': keywords,
            'emoji_density': emoji_density,
            'structure': structure,
            'prompt_text': cls._persona_prompt(tone, keywords, structure, emoji_density),
        }

    @classmethod
    def _fallback_brief(
        cls,
        references: list[ContentReferenceNote],
        persona: Optional[ContentPersona],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        text = '\n'.join(f'{item.title or ""}\n{item.body_text or ""}' for item in references)
        keywords = cls._collect_keywords(text, limit=6)
        topic = str(payload.get('topic') or (references[0].title if references else '未命名选题') or '未命名选题').strip()
        goal = str(payload.get('goal') or '涨粉').strip()
        audience = str(payload.get('audience') or '想快速拿到结果的新手').strip()
        content_type = str(payload.get('content_type') or '清单').strip()
        tone = str(payload.get('tone') or (persona.tone if persona else '亲和经验型')).strip()
        return {
            'topic': topic,
            'goal': goal,
            'audience': audience,
            'innovation_strategy': str(payload.get('innovation_strategy') or '借结构不借内容，借情绪不借案例').strip(),
            'must_include': payload.get('must_include') or keywords[:3],
            'must_avoid': payload.get('must_avoid') or ['照搬原句', '直接复刻原案例'],
            'tone': tone,
            'content_type': content_type,
            'length_target': int(payload.get('length_target') or 300),
            'cta_style': str(payload.get('cta_style') or '收藏').strip(),
            'evidence_style': str(payload.get('evidence_style') or '经验').strip(),
        }

    @classmethod
    def _make_title(cls, topic: str, variant_index: int) -> str:
        options = [
            f'{topic}最容易踩的3个坑',
            f'新手做{topic}先看这篇',
            f'{topic}这样做更容易起量',
            f'做{topic}别再乱试了',
            f'{topic}这套模板直接套用',
        ]
        return options[variant_index % len(options)][:20]

    @classmethod
    def _make_body(cls, brief: dict[str, Any], persona: Optional[ContentPersona], variant_index: int, word_limit: int) -> str:
        topic = str(brief.get('topic') or '这个主题').strip()
        audience = str(brief.get('audience') or '刚上手的人').strip()
        must_include = [str(item).strip() for item in brief.get('must_include') or [] if str(item).strip()]
        cta = str(brief.get('cta_style') or '收藏').strip()
        intro_options = [
            f'如果你也是{audience}，做{topic}时最容易卡住的，不是不会做，而是不知道先抓哪一步。',
            f'最近我在看很多{topic}内容，发现多数人不是没努力，而是第一步就用错方法。',
            f'做{topic}时，很多人一上来就堆信息，结果既不清晰也不容易被记住。',
        ]
        intro = intro_options[variant_index % len(intro_options)]
        bullets = must_include[:3] or ['先把结果写清楚', '正文只保留最关键的3点', '结尾给用户一个明确动作']
        lines = [intro, '']
        for idx, item in enumerate(bullets, start=1):
            lines.append(f'{idx}. {item}')
            lines.append('不要只写概念，最好直接说清楚它能帮用户解决什么问题。')
            lines.append('')
        closing = f'你可以先按这套结构改一版，看看是不是立刻更顺了。觉得有用记得{cta}，后面我再继续拆更细的模板。'
        if persona and persona.tone:
            closing = f'按“{persona.tone}”的语气去写，会更像真人在分享。觉得有用记得{cta}。'
        lines.append(closing)
        body = '\n'.join(lines).strip()
        if len(body) > word_limit + 80:
            body = body[:word_limit + 60].rstrip('，,、 ') + '。'
        return body

    @classmethod
    def _fallback_drafts(
        cls,
        brief: dict[str, Any],
        persona: Optional[ContentPersona],
        variant_count: int,
        word_limit: int,
    ) -> list[dict[str, Any]]:
        topic = str(brief.get('topic') or '这个主题').strip()
        results = []
        for index in range(variant_count):
            title = cls._make_title(topic, index)
            body = cls._make_body(brief, persona, index, word_limit)
            results.append(
                {
                    'title': title,
                    'body': body,
                    'topics': [topic],
                    'reason': ['更偏避坑提醒', '更偏新手友好', '更偏模板可复制'][index % 3],
                    'style_tags': [cls._detect_hook_type(title), str(brief.get('content_type') or '经验型')],
                }
            )
        return results

    @classmethod
    async def analyze_reference(cls, note: ContentReferenceNote) -> dict[str, Any]:
        if (note.body_text or '').strip() and AI_GATEWAY.is_text_configured():
            try:
                payload = await cls._chat_json(
                    '你是小红书爆点分析助手。请严格输出 JSON，不要输出 Markdown。重点分析为什么会爆、哪些可以借鉴、哪些不能照搬。',
                    {
                        'task': 'analyze_reference_note',
                        'note': {
                            'title': note.title or '',
                            'body_text': note.body_text or '',
                            'author_name': note.author_name or '',
                        },
                        'output_schema': {
                            'hook_type': '',
                            'target_audience': '',
                            'emotional_trigger': '',
                            'trust_signal': '',
                            'content_structure': '',
                            'visual_traits': [],
                            'explosion_hypothesis': '',
                            'reusable_patterns': [],
                            'forbidden_copy_points': [],
                            'innovation_angles': [],
                        },
                    },
                )
                return {
                    'summary': str(payload.get('explosion_hypothesis') or '已完成分析').strip()[:255],
                    'analysis': payload,
                    'provider_status': 'gpt_live',
                    'source': f'gateway:{AI_GATEWAY.text_model}',
                }
            except Exception as exc:
                fallback = cls._fallback_reference_analysis(note)
                return {
                    'summary': str(fallback.get('explosion_hypothesis') or '已完成回退分析')[:255],
                    'analysis': fallback,
                    'provider_status': f'gpt_fallback:{str(exc)[:120]}',
                    'source': 'fallback:rule_based',
                }
        fallback = cls._fallback_reference_analysis(note)
        return {
            'summary': str(fallback.get('explosion_hypothesis') or '已完成回退分析')[:255],
            'analysis': fallback,
            'provider_status': 'fallback:rule_based',
            'source': 'fallback:rule_based',
        }

    @classmethod
    async def aggregate_reference_analyses(cls, references: list[ContentReferenceNote]) -> dict[str, Any]:
        if references and AI_GATEWAY.is_text_configured() and any((item.body_text or '').strip() for item in references):
            try:
                payload = await cls._chat_json(
                    '你是小红书对标聚合分析助手。请总结多篇对标的共性爆点、差异点、最值得借鉴的组合与创新方向。严格输出 JSON。',
                    {
                        'task': 'aggregate_reference_notes',
                        'notes': [
                            {
                                'title': item.title or '',
                                'body_text': (item.body_text or '')[:1200],
                            }
                            for item in references
                        ],
                        'output_schema': {
                            'common_patterns': [],
                            'outlier_patterns': [],
                            'winning_combinations': [],
                            'innovation_recommendations': [],
                            'risk_notes': [],
                        },
                    },
                )
                return {
                    'summary': '已完成多篇对标聚合分析',
                    'analysis': payload,
                    'provider_status': 'gpt_live',
                    'source': f'gateway:{AI_GATEWAY.text_model}',
                }
            except Exception as exc:
                fallback = cls._fallback_aggregate_analysis(references)
                return {
                    'summary': '已完成回退聚合分析',
                    'analysis': fallback,
                    'provider_status': f'gpt_fallback:{str(exc)[:120]}',
                    'source': 'fallback:rule_based',
                }
        fallback = cls._fallback_aggregate_analysis(references)
        return {
            'summary': '已完成回退聚合分析',
            'analysis': fallback,
            'provider_status': 'fallback:rule_based',
            'source': 'fallback:rule_based',
        }

    @classmethod
    async def extract_persona(cls, references: list[ContentReferenceNote], name: Optional[str] = None) -> dict[str, Any]:
        if references and AI_GATEWAY.is_text_configured() and any((item.body_text or '').strip() for item in references):
            try:
                payload = await cls._chat_json(
                    '你是小红书风格提取助手。请根据多篇样本抽取可复用的人设写作规则，并严格输出 JSON。',
                    {
                        'task': 'extract_persona',
                        'samples': [
                            {
                                'title': item.title or '',
                                'body_text': (item.body_text or '')[:1600],
                            }
                            for item in references
                        ],
                        'name_hint': name or '',
                        'output_schema': {
                            'name': '',
                            'tone': '',
                            'keywords': [],
                            'emoji_density': '',
                            'structure': '',
                            'prompt_text': '',
                        },
                    },
                )
                payload['name'] = str(payload.get('name') or name or 'AI提取人设').strip() or 'AI提取人设'
                return {
                    'persona': payload,
                    'provider_status': 'gpt_live',
                    'source': f'gateway:{AI_GATEWAY.text_model}',
                }
            except Exception as exc:
                fallback = cls._fallback_persona(references, name=name)
                return {
                    'persona': fallback,
                    'provider_status': f'gpt_fallback:{str(exc)[:120]}',
                    'source': 'fallback:rule_based',
                }
        fallback = cls._fallback_persona(references, name=name)
        return {
            'persona': fallback,
            'provider_status': 'fallback:rule_based',
            'source': 'fallback:rule_based',
        }

    @classmethod
    async def build_creative_brief(
        cls,
        references: list[ContentReferenceNote],
        persona: Optional[ContentPersona],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if AI_GATEWAY.is_text_configured() and references and any((item.body_text or '').strip() for item in references):
            try:
                result = await cls._chat_json(
                    '你是小红书内容工坊的创新简报助手。请根据对标与人设，生成一个可直接驱动 AI 写作的创新简报。严格输出 JSON。',
                    {
                        'task': 'build_creative_brief',
                        'references': [
                            {
                                'title': item.title or '',
                                'body_text': (item.body_text or '')[:1200],
                            }
                            for item in references
                        ],
                        'persona': {
                            'name': getattr(persona, 'name', ''),
                            'tone': getattr(persona, 'tone', ''),
                            'keywords': getattr(persona, 'keywords_json', []) or [],
                            'structure': getattr(persona, 'structure', ''),
                        } if persona else {},
                        'requirements': payload,
                        'output_schema': {
                            'topic': '',
                            'goal': '',
                            'audience': '',
                            'innovation_strategy': '',
                            'must_include': [],
                            'must_avoid': [],
                            'tone': '',
                            'content_type': '',
                            'length_target': 300,
                            'cta_style': '',
                            'evidence_style': '',
                        },
                    },
                )
                return {
                    'brief': result,
                    'provider_status': 'gpt_live',
                    'source': f'gateway:{AI_GATEWAY.text_model}',
                }
            except Exception as exc:
                fallback = cls._fallback_brief(references, persona, payload)
                return {
                    'brief': fallback,
                    'provider_status': f'gpt_fallback:{str(exc)[:120]}',
                    'source': 'fallback:rule_based',
                }
        fallback = cls._fallback_brief(references, persona, payload)
        return {
            'brief': fallback,
            'provider_status': 'fallback:rule_based',
            'source': 'fallback:rule_based',
        }

    @classmethod
    async def generate_drafts(
        cls,
        brief: dict[str, Any],
        persona: Optional[ContentPersona],
        references: list[ContentReferenceNote],
        variant_count: int,
        word_limit: int,
        strict_mode: bool,
    ) -> dict[str, Any]:
        if AI_GATEWAY.is_text_configured() and references and any((item.body_text or '').strip() for item in references):
            try:
                result = await cls._chat_json(
                    '你是小红书写作助手。请基于创新简报生成多版草稿。严格输出 JSON。标题必须控制在 20 字内，正文尽量贴近目标字数。',
                    {
                        'task': 'generate_drafts',
                        'brief': brief,
                        'persona': {
                            'name': getattr(persona, 'name', ''),
                            'tone': getattr(persona, 'tone', ''),
                            'keywords': getattr(persona, 'keywords_json', []) or [],
                            'structure': getattr(persona, 'structure', ''),
                            'prompt_text': getattr(persona, 'prompt_text', ''),
                        } if persona else {},
                        'reference_snapshots': [
                            {
                                'title': item.title or '',
                                'body_text': (item.body_text or '')[:1200],
                            }
                            for item in references[:4]
                        ],
                        'variant_count': variant_count,
                        'word_limit': word_limit,
                        'strict_mode': strict_mode,
                        'output_schema': {
                            'drafts': [
                                {
                                    'title': '',
                                    'body': '',
                                    'topics': [],
                                    'reason': '',
                                    'style_tags': [],
                                }
                            ]
                        },
                    },
                )
                drafts = result.get('drafts') if isinstance(result.get('drafts'), list) else []
                normalized = []
                for item in drafts[:variant_count]:
                    normalized.append(
                        {
                            'title': str(item.get('title') or '')[:20],
                            'body': str(item.get('body') or '').strip(),
                            'topics': [str(topic).strip() for topic in item.get('topics') or [] if str(topic).strip()],
                            'reason': str(item.get('reason') or 'AI 生成方案').strip(),
                            'style_tags': [str(tag).strip() for tag in item.get('style_tags') or [] if str(tag).strip()],
                        }
                    )
                if normalized:
                    return {
                        'drafts': normalized,
                        'provider_status': 'gpt_live',
                        'source': f'gateway:{AI_GATEWAY.text_model}',
                    }
            except Exception as exc:
                fallback = cls._fallback_drafts(brief, persona, variant_count, word_limit)
                return {
                    'drafts': fallback,
                    'provider_status': f'gpt_fallback:{str(exc)[:120]}',
                    'source': 'fallback:rule_based',
                }
        fallback = cls._fallback_drafts(brief, persona, variant_count, word_limit)
        return {
            'drafts': fallback,
            'provider_status': 'fallback:rule_based',
            'source': 'fallback:rule_based',
        }

    @classmethod
    async def generate_note_comments(
        cls,
        note: dict[str, Any],
        *,
        style: str = 'natural',
        count: int = 3,
    ) -> dict[str, Any]:
        count = max(1, min(int(count or 3), 8))
        note_id = str(note.get('source_note_id') or note.get('note_id') or '').strip()
        raw_title = str(note.get('title') or '').strip()
        raw_body_text = str(note.get('body_text') or '').strip()
        title = '' if cls._is_placeholder_note_title(raw_title, note_id) else raw_title
        body_text = '' if cls._is_placeholder_note_body(raw_body_text) else raw_body_text
        comment_preview = cls._extract_comment_preview_texts(note)
        if not body_text and not comment_preview:
            return {
                'comments': [],
                'provider_status': 'gpt_missing_note_content',
                'source': 'note_content_missing',
            }
        verified_customer_feedback = cls._verified_customer_feedback(note)
        avoid_comments = cls.filter_note_comments(
            {'title': title, 'body_text': body_text},
            note.get('avoid_comments') or note.get('existing_comments') or [],
            limit=20,
        )
        if AI_GATEWAY.is_text_configured() and (title or body_text or comment_preview):
            try:
                payload = await cls._chat_json(
                    (
                        '你是小红书真实评论助手。先读懂当前这一篇笔记的标题和正文，再生成像真实评论区用户顺手留下的话。'
                        '真实评论通常不是夸赞总结，而是很短的咨询、半句短问、带数字的问价或问房源状态。'
                        '每条评论要先读懂这篇笔记的具体语境，例如面积、总价、单价、户型、项目名、城市、板块、交付、作者描述等。'
                        '标题或正文已经说清楚的信息，只能当作上下文锚点，不要再复述成问题，也不要追问它为什么成立。'
                        '如果 note.comment_preview 有真实热评，先学习它们的语气、长度分布、身份感和随手感，但不要照抄原句。'
                        '不要给多篇笔记都套用同一句通用评论；如果 avoid_comments 里已有相近意思，必须换一个咨询角度。'
                        '评论主要像潜在买家或正在咨询的人；只有用户给了真实客户反馈素材时，才允许写老客户口吻。'
                        '可以有“啊、呀、哈哈哈”等轻口语，但不要写成工整总结、广告文案、打卡话术或平台互动引导。'
                        '严格输出 JSON。'
                    ),
                    {
                        'task': 'generate_note_comments',
                        'style': style,
                        'count': count,
                        'note': {
                            'source_url': str(note.get('source_url') or '').strip(),
                            'source_note_id': str(note.get('source_note_id') or '').strip(),
                            'title': title,
                            'body_text': body_text[:1400],
                            'author_name': str(note.get('author_name') or '').strip(),
                            'tags': note.get('tags') or [],
                            'comment_preview': comment_preview,
                            'verified_customer_feedback': verified_customer_feedback,
                            'avoid_comments': avoid_comments,
                        },
                        'rules': [
                            '优先生成很短的真实咨询，常见长度 4 到 14 个中文字符，少量可到 30 个字',
                            '可以写成真实评论区里的不完整短句或短问，比如“84总价多少”“102价格”“还有小户型吗”“单价多少”',
                            '不要为了凑满 count 硬编细节；如果当前笔记信息不够，宁可只输出 2 到 4 条最稳妥的价格/总价/首付/房源/户型图咨询',
                            '每条评论必须来自当前笔记的具体信息；不要只写“总价多少”“单价多少”“有户型图吗”这类任何房产笔记都能套的话，除非同时带上当前笔记的项目、板块、价格段或户型锚点',
                            '同一批次里不要重复 avoid_comments 里的内容，也不要换几个字表达同一个问题',
                            '如果 note.comment_preview 非空，把它当作真实评论区样本：学习短问、轻反馈、简单质疑、口语尾巴和表情使用比例；不要把所有评论都写成销售询盘',
                            '没有真实客户反馈或笔记明确语境时，不要假装自己买过、是业主、是邻居、同小区或已经到访',
                            '像真人读完后顺手评论，不要过度工整，也不要每条都像同一种句式；房产默认只混合极短询价、预算咨询、房源状态咨询和户型图咨询',
                            '医药、本草、药材、店铺内容优先写购买方式、价格、线上能不能按方抓、自己有单子能不能找你、方单、规格、产地、包装、发货等',
                            '可以生成类似“线上怎么买”“可以按方子抓吗”“我自己有单子可以找你吗”“包装会标清楚吗”的真实咨询',
                            '入驻/开店类笔记可以有轻微熟人或老客户口吻，比如“老板终于来小红书了哈哈哈”',
                            '只有 note.verified_customer_feedback 非空时，才可以生成“之前买过你家的”“之前配过一次”这类老客户反馈；必须只改写其中已有事实',
                            '如果没有真实客户反馈素材，不要假装自己买过、配过、用过，也不要写任何效果反馈',
                            '老客户反馈只说药材干净、配得细、价格实惠、发货快、包装清楚等体验，不写治疗效果、效果很好、疗效承诺或夸张背书',
                            '房产内容优先像真实买房人问价格、总价、单价、首付、户型图、现在还有没有房、现在还有没有特价房、优惠、车位、装修、交付等',
                            '房产评论可以直接写“单价多少”“现在单价多少”“总价多少”“现在还有特价房吗”“这套还有吗”“首付多少”“有户型图吗”；不要写“这套单价到哪了”“单价到哪了”“总价到哪了”“价格到哪了”，也不要用“到哪儿了/到哪里了/到什么位置了”来问价格',
                            '房产评论不要写“这边”“那边”“这种”“这类”“还能约看吗”“能看吗”“对外开放吗”“现在到什么价位了”，不要问园林/会所是否开放或能不能看，除非用户明确提供这种咨询素材',
                            '房产评论不要围绕园林、会所、架空层、综合体、学府、学区、几房、几卫、几梯几户发问；默认只问价格、房源、首付、户型图、样板间、车位、装修、毛坯、交付',
                            '不要为了显得具体而硬塞地名或板块名；如果标题/正文没有明确写“园区、沙洲湖、狮山、太仓、万达、港城、新区、上海”等词，评论里就不要出现这些词',
                            '不要凭空写 142、162、180、292 这类面积数字；只有标题/正文明确出现该数字和㎡/平/平方米时，评论里才可以写“292总价多少”“还有292吗”',
                            '房产评论宁可短一点，优先用“现在还有吗”“单价多少”“总价多少”“首付多少”“有户型图吗”“292总价多少”这类自然短问',
                            '如果标题或正文已经写了面积、阳台、跑道阳台、得房率、两梯一户、几房几卫，就把它当作背景，只问价格/房源/首付/户型图；不要把百分比或得房率写进评论问题里，也不要再问“多大面积”“有阳台吗”“阳台多长”“得房率怎么做到的”“得房率是哪几房”“两梯一户是几梯几户”“几房几卫”',
                            '标题里已有 162㎡/292㎡ 这类面积时，可以写“162总价多少”“292单价多少”，也可以写“还有292吗”这种真实短问；但不要写“292做几房”“292是几房几卫”“292户型几房”这类拿已知面积乱问户型结构的问题',
                            '不要凭空改面积或写相近数字；标题是 162㎡ 就不要写 164 平，标题是 292㎡ 就不要写 290/300 平',
                            '不确定是否现房时，不要直接问“现房吗”，也不要写“这个是现房吗”“这套是现房不”“现在有现房看吗”；除非标题或正文明确写了现房/准现房/现房实景，否则评论里不要出现“现房”两个字；优先问“现在还有房吗”“现在还有特价房吗”“单价多少”',
                            '不要把百分比、销量、排名、日期当成面积；评论出现具体面积时，必须来自标题或正文明确写到的㎡/平/平方米',
                            '不要写关注、收藏、点赞、已关注、先收藏、值得关注等互动动作',
                            '不要写种草、推荐、姐妹们、宝子、太棒了等推广兴奋语',
                            '不要写“挺实用”“很加分”“画面感强”“学到了”“涨知识”等泛泛评价',
                            '不要承诺购买、不要引流、不要使用夸张绝对化表达',
                            '不要出现私信、微信、电话、链接、主页等词',
                            '不要复述完整标题',
                        ],
                        'output_schema': {
                            'comments': [],
                        },
                    },
                )
                comments = [
                    comment
                    for comment in cls.filter_note_comments(note, payload.get('comments') or [], limit=count * 2)
                    if comment not in avoid_comments
                ][:count]
                if comments:
                    return {
                        'comments': comments,
                        'provider_status': 'gpt_live',
                        'source': f'gateway:{AI_GATEWAY.text_model}',
                    }
                return {
                    'comments': [],
                    'provider_status': 'gpt_empty_or_duplicate',
                    'source': f'gateway:{AI_GATEWAY.text_model}',
                }
            except Exception as exc:
                return {
                    'comments': [],
                    'provider_status': f'gpt_error:{cls._provider_error_summary(exc)}',
                    'source': 'gateway_error',
                }
        return {
            'comments': [],
            'provider_status': 'gpt_unconfigured',
            'source': 'gateway_unconfigured',
        }
