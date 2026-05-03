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


class ContentAIService:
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
