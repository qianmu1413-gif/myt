from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from typing import Optional, Sequence

from app.services.xhs_profile_history import XHSProfileHistory


@dataclass(frozen=True)
class FragmentProfile:
    surname_pool: list[str]
    given_pool: list[str]
    nickname_pool: list[str]
    english_pool: list[str]
    mood_pool: list[str]
    daily_pool: list[str]
    city_pool: list[str]


class XHSNicknameGenerator:
    SEPARATOR_POOL = ["", "·", "_", "-", "/", " "]
    DESCRIPTOR_POOL = ["日常", "记录", "生活", "随笔", "小记", "碎碎念", "观察", "漫记", "周记"]
    SCENE_POOL = ["在路上", "在家", "在咖啡馆", "在工位", "在散步", "在看书", "在吃饭", "在通勤", "在阳台", "在地铁上"]
    PROFILES: dict[tuple[str, str], FragmentProfile] = {
        ("female", "22-25"): FragmentProfile(
            surname_pool=["林", "周", "陈", "许", "沈", "顾", "宋", "程", "姜", "韩", "苏", "乔", "陆", "唐", "白", "邱"],
            given_pool=["悦", "宁", "可", "禾", "晚", "妍", "乔", "岚", "知意", "小满", "雨桐", "书宁", "瑶", "澄", "若", "予"],
            nickname_pool=["阿宁", "小乔", "晚晚", "七喜", "玖玖", "周周", "雯雯", "糯米", "小梨", "阿桃", "禾禾", "小纪", "糖糖", "橙橙", "小澄", "阿栀"],
            english_pool=["momo", "yuki", "cici", "nana", "ava", "luna", "mia", "suki", "coco", "jojo", "mimi", "ruru"],
            mood_pool=["有点困", "睡不醒", "想下班", "在发呆", "也会烦", "还没睡", "今天普通", "先这样吧", "刚睡醒", "在路上", "今天也正常"],
            daily_pool=["今天摸鱼", "下班再说", "随便记记", "刚买完咖啡", "晚点更新", "又点外卖了", "在过日子", "在喝咖啡", "在看书", "在散步"],
            city_pool=["在杭州", "在深圳", "在苏州", "在广州", "在上海", "在成都", "在厦门", "在南京"],
        ),
        ("female", "25-28"): FragmentProfile(
            surname_pool=["林", "周", "陈", "许", "沈", "顾", "宋", "徐", "袁", "叶", "梁", "江", "许", "柳", "唐", "夏"],
            given_pool=["悦", "宁", "可", "乔", "知意", "晚", "雅", "岚", "予安", "小满", "婧", "静宜", "星", "澄", "书禾", "语安"],
            nickname_pool=["阿宁", "小乔", "周周", "玖玖", "南南", "阿柚", "西西", "晚晚", "kk", "糯米", "小满", "乔乔", "小鹿", "米粒", "阿星", "小雅"],
            english_pool=["momo", "yuki", "ava", "cindy", "jessie", "luna", "mia", "iris", "zoe", "nina", "lili", "sasa"],
            mood_pool=["今天不营业", "有点忙", "慢半拍", "今天也普通", "晚点再改", "还在加班", "准备回家了", "刚下班", "在发呆", "想喝茶", "慢慢来"],
            daily_pool=["随便发发", "随便记记", "今天喝冰拿铁", "下班了", "刚做完饭", "不想开会", "在过普通日子", "在整理桌面", "刚回到家", "在写日记"],
            city_pool=["在上海", "在深圳", "在杭州", "在成都", "在广州", "在苏州", "在南京", "在武汉"],
        ),
        ("female", "30-35"): FragmentProfile(
            surname_pool=["林", "周", "陈", "许", "沈", "顾", "程", "姜", "宋", "张", "余", "梁", "韩", "叶", "傅", "白"],
            given_pool=["岚", "宁", "静", "悦", "知意", "安", "晚", "雅", "清和", "小满", "琳", "文静", "知夏", "予安", "青禾", "思然"],
            nickname_pool=["林女士", "阿岚", "周周", "许许", "宁宁", "小顾", "陈姐", "阿晚", "静静", "周阿姨", "叶姐", "阿禾", "白白", "阿清"],
            english_pool=["nina", "claire", "helen", "sylvia", "lisa", "amy", "ellen", "sasa", "iris", "faye"],
            mood_pool=["今天做饭", "下班回家", "慢慢来", "也上网", "在过日子", "不想折腾了", "今天收拾房间", "刚到家", "在看花", "周末放空"],
            daily_pool=["随便发发", "普通生活", "回家吃饭", "又去买菜了", "今天喝茶", "刚拖完地", "在带娃间隙上网", "在整理衣柜", "在做晚饭", "在阳台发呆"],
            city_pool=["在苏州", "在无锡", "在杭州", "在南京", "在上海", "在佛山", "在宁波", "在长沙"],
        ),
        ("male", "22-25"): FragmentProfile(
            surname_pool=["周", "林", "陈", "赵", "许", "程", "江", "顾", "徐", "沈", "郭", "梁", "韩", "魏", "陆", "唐"],
            given_pool=["杰", "川", "航", "泽", "凯", "祺", "宇", "然", "屿", "辰", "一航", "阿曜", "远", "白", "知行", "星"],
            nickname_pool=["阿杰", "小程", "阿川", "小赵", "一航", "阿祺", "小林", "阿凯", "kk", "阿泽", "周一", "小郭", "阿远", "阿白", "小魏", "小唐"],
            english_pool=["kevin", "kai", "leo", "noah", "ryan", "owen", "ethan", "milo", "ian", "allen", "mike", "jude"],
            mood_pool=["又熬夜了", "发会呆", "今天不运动", "有点懒", "想喝冰美式", "今天普通", "不想说话", "刚下班", "有点困", "在排队"],
            daily_pool=["随便拍拍", "下班了", "刚打完球", "又点外卖", "今天摸鱼", "在宿舍", "先这样吧", "在通勤", "在健身房", "在路上"],
            city_pool=["在深圳", "在杭州", "在武汉", "在成都", "在厦门", "在上海", "在西安", "在长沙"],
        ),
        ("male", "25-28"): FragmentProfile(
            surname_pool=["周", "林", "陈", "徐", "许", "顾", "江", "赵", "梁", "蒋", "韩", "郭", "宋", "邓", "白", "唐"],
            given_pool=["凯", "川", "祺", "峰", "屿", "明", "白", "舟", "庭", "行", "一川", "知屿", "霖", "远", "和", "屿安"],
            nickname_pool=["老徐", "阿峰", "小杨", "周凯", "阿祺", "陈同学", "林北", "阿川", "kk", "小顾", "老陈", "小蒋", "阿霖", "小白", "阿唐", "阿宋"],
            english_pool=["kevin", "evan", "allen", "ian", "aaron", "dylan", "ethan", "felix", "oliver", "jason", "tom", "bruce"],
            mood_pool=["今天下班没", "普通生活", "又点外卖", "慢慢更新", "在发呆", "今天很困", "还在加班", "刚到工位", "有点忙", "在等车"],
            daily_pool=["随便发发", "下班了", "今天喝咖啡", "通勤路上", "周末乱记", "刚回家", "普通日子", "在健身", "在整理电脑", "晚点见"],
            city_pool=["在上海", "在深圳", "在杭州", "在南京", "在苏州", "在北京", "在成都", "在合肥"],
        ),
        ("male", "30-35"): FragmentProfile(
            surname_pool=["周", "林", "陈", "徐", "顾", "程", "许", "赵", "宋", "沈", "梁", "江", "韩", "邓", "白", "傅"],
            given_pool=["诚", "盛", "川", "衡", "明", "舟", "安", "行", "志", "远", "闻舟", "向衡", "知远", "景行", "思衡", "承安"],
            nickname_pool=["老周", "小顾", "阿盛", "王哥", "陈老师", "老林", "阿诚", "老徐", "顾哥", "阿川", "周师傅", "林先生", "老宋", "阿衡", "傅哥", "白哥"],
            english_pool=["arthur", "martin", "hugo", "felix", "kevin", "oliver", "sam", "tony", "tom", "wayne"],
            mood_pool=["回家吃饭", "今天不加班", "随便发发", "也刷小红书", "普通日子", "今天喝茶", "下班了", "刚忙完", "在路上", "慢慢来"],
            daily_pool=["过生活", "周末买菜", "下楼散步", "刚洗完车", "普通记录", "家里琐事", "今天煮面", "在收拾书房", "在接孩子", "在遛弯"],
            city_pool=["在苏州", "在杭州", "在南京", "在佛山", "在宁波", "在上海", "在无锡", "在长沙"],
        ),
    }

    @classmethod
    def _normalize_gender(cls, value: Optional[str]) -> str:
        text = str(value or "").strip().lower()
        return "male" if text in {"male", "m", "man", "男"} else "female"

    @classmethod
    def _normalize_age_range(cls, value: Optional[str]) -> str:
        text = str(value or "").strip()
        return text if text in {"22-25", "25-28", "30-35"} else "25-28"

    @staticmethod
    def _parse_keywords(raw: Optional[str]) -> list[str]:
        text = str(raw or "").strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except Exception:
            pass
        return [item.strip() for item in re.split(r"[,，\n]+", text) if item.strip()]

    @staticmethod
    def _parse_custom_nicknames(raw: Optional[str]) -> list[str]:
        text = str(raw or "").strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except Exception:
            pass
        return [item.strip() for item in re.split(r"[\n,，]+", text) if item.strip()]

    @staticmethod
    def _sig(value: str) -> str:
        return re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "", str(value or "").lower())

    @classmethod
    def _too_similar(cls, candidate: str, existing: list[str]) -> bool:
        sig = cls._sig(candidate)
        cand_tokens = set(re.findall(r"[a-zA-Z]+|[\u4e00-\u9fff]{1,3}|\d+", candidate.lower()))
        for item in existing:
            cur = cls._sig(item)
            if sig == cur:
                return True
            if sig in cur or cur in sig:
                return True
            overlap = len(set(sig) & set(cur))
            shortest = max(1, min(len(sig), len(cur)))
            if overlap / shortest >= 0.8:
                return True
            item_tokens = set(re.findall(r"[a-zA-Z]+|[\u4e00-\u9fff]{1,3}|\d+", item.lower()))
            if cand_tokens and item_tokens and len(cand_tokens & item_tokens) >= 2:
                return True
        return False

    @staticmethod
    def _dedupe_preserve(items: list[str]) -> list[str]:
        seen = set()
        out = []
        for item in items:
            if item not in seen:
                seen.add(item)
                out.append(item)
        return out

    @classmethod
    def _normalize_excluded_nicknames(cls, items: Optional[Sequence[str]]) -> list[str]:
        return cls._dedupe_preserve(
            [str(item).strip()[:20] for item in (items or []) if str(item).strip()]
        )

    @classmethod
    def _nickname_conflicts(
        cls,
        candidate: str,
        existing: list[str],
    ) -> bool:
        # 这里不要再回查历史锁；reserve_nicknames_with_factory 已经持有历史文件锁，
        # 再调用 nickname_seen()/get_used_nicknames() 会造成自锁卡死。
        return cls._too_similar(candidate, existing)

    @classmethod
    def _keyword_mix(cls, keywords: list[str], rng: random.Random) -> str:
        if not keywords:
            return ""
        if len(keywords) > 2 and rng.random() < 0.12:
            picked = rng.sample(keywords, 3)
            return f"{picked[0]}{rng.choice(['·', '、', '/', ' '])}{picked[1]}{rng.choice(['·', '、', '/', ' '])}{picked[2]}"[:14]
        if len(keywords) > 1 and rng.random() < 0.58:
            first, second = rng.sample(keywords, 2)
            return f"{first}{rng.choice(['', '·', '、', '/', ' '])}{second}"[:12]
        return rng.choice(keywords)

    @classmethod
    def _build_fragmented_candidate(
        cls,
        rng: random.Random,
        profile: FragmentProfile,
        *,
        keywords: list[str],
    ) -> str:
        keyword = cls._keyword_mix(keywords, rng)
        surname = rng.choice(profile.surname_pool)
        given = rng.choice(profile.given_pool)
        nick = rng.choice(profile.nickname_pool)
        eng = rng.choice(profile.english_pool)
        mood = rng.choice(profile.mood_pool)
        daily = rng.choice(profile.daily_pool)
        city = rng.choice(profile.city_pool)
        descriptor = rng.choice(cls.DESCRIPTOR_POOL)
        scene = rng.choice(cls.SCENE_POOL)
        separator = rng.choice(cls.SEPARATOR_POOL)
        word_separator = rng.choice(["", "·", "_", "-", "/"])
        double_given = given if len(given) == 1 else given[:1]
        num = str(rng.randint(2, 99))
        rare_num = str(rng.randint(100, 999))

        def _join(left: str, right: str) -> str:
            return f"{left}{rng.choice(cls.SEPARATOR_POOL)}{right}"

        def _decorate(base: str) -> str:
            return f"{base}{rng.choice(['的', separator, word_separator])}{rng.choice(cls.DESCRIPTOR_POOL)}"

        templates = [
            lambda: _join(f"{surname}{given}", descriptor),
            lambda: _join(f"{surname}{given}", scene),
            lambda: f"{surname}{given}{rng.choice(['', num, rare_num])}",
            lambda: _join(nick, descriptor),
            lambda: _join(nick, scene),
            lambda: _join(nick, city),
            lambda: f"{nick}{rng.choice(['', '呀', '子'])}{descriptor}",
            lambda: _join(eng, rng.choice([nick, surname + given, descriptor])),
            lambda: _join(eng.title(), rng.choice([city, descriptor, scene])),
            lambda: _join(f"{surname}{double_given}{double_given}", descriptor),
            lambda: f"{surname}{given}的{descriptor}",
            lambda: f"{nick}的{descriptor}",
            lambda: _join(keyword, rng.choice([nick, given, eng])) if keyword else _join(f"{surname}{given}", descriptor),
            lambda: _join(keyword, rng.choice([descriptor, scene, city])) if keyword else _join(daily, descriptor),
            lambda: _join(rng.choice([nick, surname + given]), rng.choice(["分享", "记录", "日常"])),
            lambda: _join(rng.choice([daily, mood]), rng.choice(["笔记", "小记", "观察"])),
            lambda: _join(rng.choice([nick, surname + given, eng]), rng.choice(["在路上", "在看书", "在做饭", "在散步"])),
            lambda: f"{rng.choice([eng, surname + given, nick])} {rng.choice(['Li', 'Z', 'Lin', 'Q'])}".strip(),
            lambda: _join(rng.choice([eng, surname + given, nick]), rng.choice([num, rare_num])),
            lambda: _join(rng.choice([nick, surname + given]), rng.choice(["先这样吧", "还没睡", "慢慢来"])),
            lambda: _join(rng.choice([nick, surname + given]), rng.choice(["随便发发", "下班回家", "不想开会"])),
            lambda: _join(rng.choice([nick, surname + given]), rng.choice(["小记", "日记", "笔记"])),
            lambda: _join(rng.choice([eng, surname + given, nick]), rng.choice(["在家", "在外面", "在等车"])),
            lambda: f"{rng.choice([daily, mood])}{rng.choice(['', '·', '_'])}{descriptor}",
            lambda: f"{rng.choice([daily, mood, scene])}{rng.choice(['', '·', '_'])}{city}",
            lambda: f"{rng.choice([keyword, city, scene])}{rng.choice(['', '·', '_'])}{rng.choice([nick, surname + given])}" if keyword else _join(city, nick),
        ]

        primary_templates = templates[:21]
        secondary_templates = templates[14:]
        candidate = rng.choice(primary_templates if rng.random() < 0.9 else secondary_templates)()
        candidate = re.sub(r"\s+", " ", candidate).strip()
        candidate = re.sub(r"_+", "_", candidate).strip("_")
        return candidate[:20]

    @classmethod
    def _fallback_variation(cls, base: str, rng: random.Random, existing: list[str]) -> str:
        suffixes = ["", "呀", "呀呀", "_", "_z", "子", "儿", str(rng.randint(2, 99))]
        for _ in range(30):
            candidate = f"{base[:14]}{rng.choice(suffixes)}"
            if not cls._too_similar(candidate, existing):
                return candidate
        return f"{base[:10]}{rng.randint(100, 999)}"

    @classmethod
    def _ensure_unique_batch_output(
        cls,
        items: list[str],
        rng: random.Random,
        *,
        blocked_items: Optional[Sequence[str]] = None,
    ) -> list[str]:
        final_items: list[str] = []
        seen: set[str] = set()
        blocked = cls._normalize_excluded_nicknames(blocked_items)

        for raw_item in items:
            seed = str(raw_item or "").strip()[:20] or f"小红书用户{rng.randint(100, 999)}"
            candidate = seed
            attempts = 0
            while candidate in seen or cls._nickname_conflicts(candidate, blocked + final_items):
                attempts += 1
                if attempts <= 12:
                    candidate = cls._fallback_variation(seed, rng, blocked + final_items)
                else:
                    suffix = str(rng.randint(100, 9999))
                    candidate = f"{seed[:max(1, 20 - len(suffix))]}{suffix}"[:20]
            seen.add(candidate)
            final_items.append(candidate)

        return final_items

    @classmethod
    def generate_batch(
        cls,
        *,
        count: int,
        mode: str,
        nickname_prefix: Optional[str] = None,
        nickname_start: int = 1,
        nickname_width: int = 2,
        custom_nicknames: Optional[str] = None,
        gender: Optional[str] = None,
        age_range: Optional[str] = None,
        keyword_text: Optional[str] = None,
        exclude_nicknames: Optional[Sequence[str]] = None,
        remember_history: bool = True,
    ) -> list[str]:
        normalized_mode = str(mode or "fragmented").strip().lower()
        if count <= 0:
            return []

        if normalized_mode == "custom_list":
            items = cls._parse_custom_nicknames(custom_nicknames)
            if len(items) < count:
                raise ValueError(f"自定义昵称数量不足：需要 {count} 个，实际只有 {len(items)} 个")
            return items[:count]

        if normalized_mode == "prefix":
            prefix = str(nickname_prefix or "").strip()
            if not prefix:
                raise ValueError("prefix 模式必须提供昵称前缀")
            width = max(int(nickname_width or 1), 1)
            start = int(nickname_start or 0)
            return [f"{prefix}{str(start + index).zfill(width)}" for index in range(count)]

        if normalized_mode not in {"style", "fragmented"}:
            raise ValueError(f"不支持的昵称生成模式: {mode}")

        profile = cls.PROFILES[(cls._normalize_gender(gender), cls._normalize_age_range(age_range))]
        keywords = cls._dedupe_preserve(cls._parse_keywords(keyword_text))
        blocked_nicknames = cls._normalize_excluded_nicknames(exclude_nicknames)
        rng = random.Random(random.SystemRandom().randint(1, 10**9))

        def _generate(existing_history: list[str]) -> list[str]:
            generated: list[str] = []
            existing = cls._normalize_excluded_nicknames(blocked_nicknames + existing_history)
            max_attempts = max(800, count * 120)
            for _ in range(max_attempts):
                if len(generated) >= count:
                    break
                candidate = cls._build_fragmented_candidate(rng, profile, keywords=keywords)
                if cls._too_similar(candidate, existing + generated):
                    continue
                generated.append(candidate)

            while len(generated) < count:
                seed = rng.choice(generated or profile.nickname_pool)
                pool = existing + generated
                picked = None
                for attempt in range(40):
                    if attempt < 32:
                        candidate = cls._fallback_variation(seed, rng, pool)
                    else:
                        suffix = str(rng.randint(100, 9999))
                        candidate = f"{seed[:max(1, 20 - len(suffix))]}{suffix}"[:20]
                    if cls._too_similar(candidate, pool):
                        continue
                    picked = candidate
                    break
                if not picked:
                    fallback_seed = f"小红书用户{rng.randint(1000, 999999)}"
                    if cls._too_similar(fallback_seed, pool):
                        raise ValueError("昵称生成失败：无法构造不重复昵称")
                    picked = fallback_seed[:20]
                generated.append(picked)

            return cls._ensure_unique_batch_output(
                generated[:count],
                rng,
                blocked_items=existing,
            )

        if remember_history:
            return XHSProfileHistory.reserve_nicknames_with_factory(_generate)
        # 调用方显式关闭历史记忆时，不应再读取全局历史池；否则长期运行后历史池过满，
        # 临时生成/测试场景会因为无关旧昵称而失败。仍会尊重本次传入的 exclude_nicknames。
        return _generate([])
