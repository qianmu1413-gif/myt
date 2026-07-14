from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from typing import Any, Optional, Sequence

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
    quiet_suffix_pool: list[str]
    scene_pool: list[str]


class XHSNicknameGenerator:
    PLATFORM_DEFAULT_NICKNAME_RE = re.compile(r"^(?:小红薯|红薯|用户|新用户)[0-9A-Za-z]{1,12}$", re.IGNORECASE)
    NATURAL_DESCRIPTOR_POOL = ["日常", "生活", "记录", "随记", "日记", "小事", "片段", "一页"]
    NATURAL_SHORT_SUFFIX_POOL = ["日常", "生活", "记录", "小记", "随记", "日记", "手记", "片刻"]
    NATURAL_LONG_SUFFIX_POOL = ["的日常", "的生活", "的记录", "的随记", "的日记", "的小事", "的片段", "的一页"]
    ENGLISH_CITY_SEPARATOR_POOL = [""]
    EXTRA_SURNAME_POOL = [
        "王", "李", "刘", "杨", "黄", "吴", "郑", "冯", "曾", "彭", "董", "潘", "蔡", "钟", "何", "罗",
        "高", "田", "胡", "萧", "任", "姚", "方", "金", "邵", "邹", "戴", "严", "孟", "尹", "黎", "贺",
        "龚", "崔", "卢", "杜", "阮", "范", "秦", "熊", "郝", "施", "邢", "纪", "倪", "童", "莫", "温",
        "易", "季", "卓", "闻", "蓝", "辛", "舒", "祝", "凌", "裴", "向", "柴", "路", "盛", "宁", "简",
    ]
    EXTRA_GIVEN_POOL = [
        "安然", "予宁", "清禾", "知夏", "若宁", "言初", "云舒", "星遥", "沐晴", "芷宁", "初晴", "书夏",
        "以安", "南枝", "青柠", "浅予", "晴栀", "念安", "亦然", "知微", "清越", "晚晴", "思予", "可安",
        "子衿", "一禾", "听雨", "若溪", "清欢", "时宜", "予笙", "初宁", "念初", "云栖", "安歌", "知予",
        "嘉宁", "若安", "星禾", "书瑶", "景宁", "以晴", "南乔", "清宁", "望舒", "知秋", "明夏", "小禾",
        "一宁", "亦宁", "禾安", "星然", "予夏", "言溪", "知遥", "沐宁", "青予", "书晴", "念禾", "若初",
        "可宁", "安夏", "清予", "晚宁", "时安", "小夏", "星予", "初禾", "云宁", "南星", "言安", "知宁",
        "嘉禾", "若予", "清夏", "书宁", "景然", "以宁", "南栀", "知禾", "明禾", "予晴", "安予", "听禾",
        "若然", "清栀", "时予", "小满", "星宁", "初予", "云禾", "南笙", "言予", "知晴", "嘉予", "若禾",
    ]
    COMMON_GIVEN_POOL = [
        "晓琳", "佳怡", "思琪", "雨欣", "佳宁", "可欣", "梦瑶", "欣然", "嘉怡", "怡然", "晓雯", "雨晴",
        "佳佳", "婷婷", "欣怡", "雅婷", "思雨", "若琳", "静雯", "雨彤", "诗涵", "佳慧", "晓彤", "晨曦",
        "雨薇", "子涵", "梓涵", "梓萱", "嘉琪", "一诺", "可心", "晓晨", "思涵", "雅琪", "佳悦", "雨桐",
        "小雨", "小雪", "小楠", "小敏", "小婷", "小慧", "小琳", "小雅", "小然", "小曦", "小贝", "小溪",
        "文静", "佳音", "若曦", "晓晴", "沛然", "嘉言", "亦可", "若水", "明月", "舒然", "清扬", "一凡",
        "子悦", "安琪", "若男", "思源", "语晨", "星辰", "云朵", "晓夏", "念念", "小鹿", "小鱼", "小北",
        "小南", "小橙", "小柚", "小白", "小麦", "海盐", "半夏", "青柚", "木木", "一一", "二月", "三月",
        "晓晓", "小洁", "小颖", "小霞", "小琴", "小佳", "小莉", "小梦", "小月", "小晴", "欣欣", "晶晶",
        "小阳", "小航", "小宇", "小杰", "小峰", "小轩", "小泽", "小辰", "阿文", "阿泽", "阿宇", "阿航",
    ]
    ORGANIC_GIVEN_HEAD_POOL = [
        "一", "亦", "以", "予", "子", "知", "言", "嘉", "景", "明", "思", "星", "云", "书", "清", "若",
        "安", "沐", "听", "念", "时", "佳", "晓", "雨", "晨", "语", "梓", "宇", "泽", "奕", "靖", "可",
        "诗", "舒", "昕", "宛", "依", "卓", "承", "向", "望", "青", "南", "初", "晚", "宜", "宁", "禾",
        "小", "芷", "秋", "晴", "悦", "雅", "静", "梦", "欣", "文", "筱", "楚", "洛", "乔", "夏",
    ]
    ORGANIC_GIVEN_TAIL_POOL = [
        "安", "然", "宁", "予", "禾", "晴", "夏", "秋", "初", "乔", "栀", "瑶", "琪", "怡", "欣", "彤",
        "萱", "涵", "晨", "辰", "宇", "航", "泽", "远", "行", "言", "霖", "川", "白", "屿", "岚", "悦",
        "微", "和", "清", "越", "音", "雅", "竹", "桐", "棠", "森", "溪", "满", "宁", "可", "知", "羽",
        "南", "北", "舟", "禾", "妍", "琳", "雯", "雪", "楠", "敏", "慧", "橙", "柚", "麦", "遥", "舒",
        "笙", "栖", "歌", "衿", "予", "宁", "初", "晴", "宁", "然", "夏", "安", "宜", "月", "鹿", "鱼",
    ]
    ORGANIC_SINGLE_GIVEN_POOL = [
        "安", "宁", "悦", "晴", "然", "宇", "航", "泽", "远", "川", "可", "雅", "乔", "岚", "辰", "星",
        "予", "禾", "夏", "初", "明", "言", "知", "晨", "雨", "欣", "怡", "琪", "琳", "瑶", "涵", "彤",
        "凯", "祺", "霖", "屿", "舟", "衡", "诚", "白", "清", "南", "晚", "念", "书", "嘉", "景",
    ]
    EXTRA_ALIAS_POOL = [
        "小雨", "小北", "小南", "小鱼", "小溪", "小鹿", "小橙", "小柚", "小麦", "小贝", "木木", "一一",
        "半夏", "青柚", "海盐", "白桃", "橘子", "栗子", "阿言", "阿栀", "阿棠", "阿若", "阿禾", "阿晴",
        "南枝", "北岛", "晚舟", "青栀", "初夏", "听雨", "晴川", "云朵", "月白", "星野", "小满", "小夏",
    ]
    SOCIAL_HANDLE_POOL = [
        "小椰子", "小草莓", "小蓝莓", "小葡萄", "小桃子", "小柠檬", "小青提", "小芋圆", "小汤圆", "小年糕",
        "小布丁", "小饼干", "小蛋卷", "小泡芙", "小面包", "小奶昔", "小豆包", "小饭团", "小糯米", "小栗子",
        "小狐狸", "小海豹", "小企鹅", "小松鼠", "小猫球", "小兔包", "小熊软糖", "小羊咩咩", "小狗勾", "小浣熊",
        "白桃乌龙", "芋泥啵啵", "奶油泡芙", "焦糖布丁", "莓果气泡", "柚子汽水", "橘子软糖", "桃桃奶盖",
        "栗子拿铁", "青提酸奶", "奶盐小贝", "芝士年糕", "糯米团子", "豆乳盒子", "可可碎冰", "薄荷糖纸",
        "云朵口袋", "月亮邮差", "星星罐头", "银河小票", "晴天泡泡", "晚风信箱", "橘色气球", "透明小熊",
        "半颗糖", "一颗栗子", "两勺奶油", "三分甜", "七分醒", "九点半", "慢吞吞", "软绵绵", "圆滚滚",
        "困困包", "发光小鱼", "冒泡汽水", "会飞的桃", "揣着月亮", "收藏星星", "偷喝可乐", "抱住云朵",
        "不吃香菜", "多加冰块", "少放糖", "今天早睡", "早点下班", "困了就睡", "醒着做梦", "路过一下",
    ]
    SOCIAL_PREFIX_POOL = ["小", "阿", "一只", "半颗", "一颗", "会飞的", "发光的", "慢吞吞的", "软乎乎的", "圆滚滚的"]
    SOCIAL_CORE_POOL = [
        "椰子", "草莓", "蓝莓", "葡萄", "桃子", "柠檬", "青提", "芋圆", "汤圆", "年糕", "布丁", "饼干",
        "泡芙", "面包", "奶昔", "豆包", "饭团", "糯米", "栗子", "橘子", "白桃", "乌龙", "可可", "薄荷",
        "小熊", "小兔", "狐狸", "企鹅", "松鼠", "猫球", "海豹", "小羊", "小鱼", "云朵", "月亮", "星星",
        "气球", "泡泡", "信箱", "口袋", "罐头", "糖纸", "汽水", "奶盖", "拿铁", "酸奶", "软糖",
    ]
    SOCIAL_TAIL_POOL = ["包", "球", "团", "酱", "君", "崽", "仔", "糖", "卷", "盒", "罐", "泡泡", "小号"]
    EXTRA_ENGLISH_POOL = [
        "amy", "anne", "bella", "bonnie", "chloe", "daisy", "dora", "ella", "emily", "emma", "fiona", "flora",
        "grace", "hazel", "ivy", "jane", "joy", "kate", "kelly", "lucy", "may", "molly", "rachel", "ruby",
        "sally", "sophia", "tina", "vivian", "wendy", "yoyo", "zoey", "nora", "vera", "elsa", "kiki", "pearl",
    ]
    EXTRA_MALE_ENGLISH_POOL = [
        "alex", "allen", "aaron", "ben", "bruce", "david", "dylan", "ethan", "evan", "felix", "ian", "jack",
        "jason", "kai", "kevin", "leo", "mike", "noah", "oliver", "owen", "ryan", "sam", "tom", "tony",
    ]
    REAL_USER_HANDLE_POOL = [
        "momo", "Momo", "Cici", "cici", "Qian", "Jing", "Lynn", "Ariel",
        "Vivian", "Mia", "Tina", "Lili", "Yuki", "Lisa", "Echo", "nana", "Nana", "Daisy", "Wendy",
        "Luna", "Mandy", "Alice", "Ada", "Ann", "Rachel", "Sunny", "Summer", "Seven", "seven",
        "小王", "小李", "小陈", "小刘", "小张", "小赵", "小吴", "小徐", "小周", "小郭", "小杨", "小孙",
        "小许", "小何", "小胡", "小朱", "小沈", "小郑", "小林", "小黄",
        "阿敏", "阿静", "阿婷", "阿琳", "阿倩", "佳佳", "婷婷", "瑶瑶", "菲菲", "琳琳", "娜娜",
        "倩倩", "敏敏", "静静", "周周", "晨晨", "琪琪", "然然",
        "陈静", "刘倩", "王璐", "张婷", "李娜", "周敏", "赵欣", "吴越", "杨柳", "徐佳", "孙颖",
        "林琳", "陈佳", "李雪", "许晴", "何佳", "郭婷", "郑琳", "沈悦", "黄静",
        "陈cc", "小陈cc", "cc小陈", "王yy", "小王Cc", "Lili陈", "Mia小张", "Yuki周", "Lisa小刘", "Tina吴",
    ]
    REAL_USER_FEMALE_HANDLE_POOL = [
        "小佳", "小敏", "小静", "小婷", "小琳", "小洁", "小颖", "小倩", "小雯", "小悦", "小晴", "小宁",
        "阿佳", "阿敏", "阿静", "阿婷", "阿琳", "阿倩", "佳佳", "婷婷", "欣欣", "晶晶", "倩倩", "敏敏",
        "静静", "小陈陈", "小周周", "小林林", "陈佳佳", "刘小敏", "王小雨", "张婷婷", "李晓晓",
    ]
    REAL_USER_MALE_HANDLE_POOL = [
        "小宇", "小杰", "小航", "小泽", "小峰", "小凯", "小川", "小辰", "小轩", "小杨", "阿杰", "阿宇",
        "阿航", "阿泽", "阿凯", "阿川", "大伟", "小伟", "小明", "小亮", "一航", "周凯", "陈宇",
        "刘泽", "王航", "张宇", "李明", "徐小川", "赵一航", "小陈陈", "小周周", "小林林",
    ]
    REAL_USER_NEUTRAL_HANDLE_POOL = [
        "小陈", "小王", "小李", "小张", "小刘", "小周", "小林", "小吴", "小徐", "小许", "小杨", "小赵",
        "阿文", "阿宁", "阿然", "一一", "七七", "二月", "三月", "半夏", "小满", "小北", "小南",
        "Momo", "momo", "Echo", "Sunny", "Summer",
    ]
    REAL_USER_COMMON_HANDLE_POOL = [
        "小陈", "小王", "小李", "小张", "小刘", "小周", "小林", "小吴", "小徐", "小许", "小杨", "小赵",
        "阿文", "阿宁", "阿然", "Momo", "momo", "Echo", "Sunny", "Summer",
    ]
    REAL_USER_FEMALE_FULL_NAME_POOL = [
        "陈佳", "陈静", "陈琳", "陈倩", "刘倩", "刘佳", "刘婷", "王璐", "王佳怡", "张婷", "张晓雯",
        "李娜", "李雪", "李佳宁", "周敏", "周佳佳", "赵欣", "吴越", "杨柳", "徐佳", "孙颖",
        "林琳", "许晴", "何佳", "郭婷", "郑琳", "沈悦", "黄静", "蔡文静", "唐晓晴", "宋佳音",
    ]
    REAL_USER_FEMALE_GIVEN_POOL = [
        "佳怡", "晓雯", "婷婷", "欣怡", "佳慧", "雨晴", "雨桐", "思琪", "文静", "静雯",
        "佳宁", "可欣", "晓琳", "雅婷", "梦瑶", "嘉怡", "佳悦", "欣然", "雨欣", "晓晴",
        "小雨", "小敏", "小婷", "小琳", "小洁", "小颖", "小倩", "小雯", "小悦", "小佳",
    ]
    REAL_USER_MALE_FULL_NAME_POOL = [
        "陈宇", "陈航", "陈泽", "刘凯", "刘宇", "刘明", "王航", "王杰", "王泽", "张宇", "张凯",
        "李明", "李航", "李泽", "周凯", "周宇", "赵一航", "吴昊", "徐小川", "林一川", "许明",
        "郭宇", "梁泽", "宋一航", "邓凯", "唐宇", "韩明", "蒋航", "白一川",
    ]
    REAL_USER_MALE_GIVEN_POOL = [
        "宇", "航", "泽", "凯", "杰", "明", "昊", "一航", "子轩", "浩然", "俊杰", "宇航",
        "嘉豪", "文博", "子豪", "家豪", "志远", "一鸣", "博文", "天宇", "泽宇", "浩宇",
        "明轩", "奕辰", "小宇", "小杰", "小航", "小泽", "小凯", "小川", "小辰", "小轩",
    ]
    REALISTIC_NEUTRAL_HANDLE_POOL = [
        "小陈", "小王", "小李", "小张", "小刘", "小周", "小林", "小吴", "小徐", "小许", "小杨", "小赵",
        "阿文", "阿宁", "阿然", "小北", "小南", "小满", "一一", "七七", "二月", "三月", "半夏",
        "橘子", "栗子", "青提", "米粒", "土豆", "番茄", "小椰", "小麦", "小豆", "小鱼", "小鹿",
        "不吃香菜", "少冰", "三分甜", "普通网友", "路过一下", "随便看看", "醒醒", "慢慢",
        "一口饭", "一杯水", "小透明", "普通人", "今天也在", "没想好名字",
        "小何", "小郭", "小胡", "小朱", "小沈", "小郑", "小黄", "小高", "小潘", "小钟", "小唐", "小宋",
        "阿北", "阿南", "阿秋", "阿夏", "阿白", "阿青", "阿澄", "小禾", "小乔", "小安", "小然", "小七",
        "丸子", "小圆", "饭团", "小栗", "小橙", "小柚", "小茶", "小冰", "小米", "小满满",
        "早睡失败", "今天不想动", "慢慢来", "随缘看看", "浅浅记录", "普通一天", "没事看看",
        "可乐", "拿铁", "奶茶", "面包", "布丁", "汤圆", "年糕", "小面包", "小饼干", "小番茄",
        "葡萄", "柠檬", "桃子", "芋圆", "小芋圆", "小葡萄", "小柠檬", "小桃子", "小布丁",
        "困困", "醒了", "早点睡", "今天吃啥", "喝水了吗", "还没想好", "随便叫叫", "暂时这样",
    ]
    REALISTIC_FEMALE_HANDLE_POOL = [
        "小雨", "小雪", "小敏", "小婷", "小琳", "小洁", "小颖", "小倩", "小雯", "小悦", "小晴", "小佳",
        "阿敏", "阿静", "阿婷", "阿琳", "阿倩", "阿佳", "佳佳", "婷婷", "欣欣", "晶晶", "倩倩", "敏敏",
        "静静", "晓晓", "小月", "小梦", "小鹿", "小柚", "小夏", "小溪", "小贝", "小白",
        "小妍", "小琪", "小涵", "小雅", "小怡", "小欣", "阿月", "阿晴", "阿乔", "阿禾", "小静静",
        "小佳佳", "小雨雨", "小婷子", "小琳子", "晚晚", "南南", "西西", "乔乔", "宁宁", "圆圆",
        "沫沫", "可可", "多多", "甜甜", "安安", "然然", "小葵", "小薇", "小娜", "小菲", "阿梨",
        "阿柚", "阿桃", "阿圆", "阿橘", "小桃", "小梨", "小橘", "小卷", "小团子",
    ]
    REALISTIC_MALE_HANDLE_POOL = [
        "小宇", "小杰", "小航", "小泽", "小凯", "小川", "小辰", "小轩", "小峰", "小杨", "小明", "小亮",
        "阿杰", "阿宇", "阿航", "阿泽", "阿凯", "阿川", "大伟", "小伟", "一航", "周凯", "陈宇",
        "小昊", "小博", "小豪", "小远", "小鸣", "小天", "阿明", "阿亮", "阿峰", "阿博", "阿远",
        "大宇", "大杰", "小周周", "小陈陈", "小林林", "明明", "亮亮", "阿飞", "阿哲",
        "阿豪", "阿伟", "阿昊", "阿强", "小强", "小海", "阿树", "阿木", "大明", "航航", "凯凯",
        "宇宇", "泽泽", "小航航", "小凯凯", "阿一", "阿七",
    ]
    REALISTIC_FEMALE_LATIN_POOL = [
        "momo", "Momo", "cici", "Cici", "nana", "Nana", "yoyo", "Yoyo", "lili", "Lili", "kiki", "Kiki",
        "Echo", "Sunny", "Summer", "Seven",
    ]
    REALISTIC_MALE_LATIN_POOL = [
        "momo", "Momo", "Echo", "Sunny", "Summer", "Seven", "alex", "Alex", "jack", "Jack", "leo", "Leo",
        "kevin", "Kevin", "sam", "Sam", "tom", "Tom",
    ]
    REAL_PERSON_FEMALE_NICKNAME_POOL = [
        "佳怡", "佳宁", "佳悦", "佳佳", "雨欣", "雨晴", "雨桐", "晓雯", "晓晴", "晓琳", "欣怡", "欣欣",
        "婷婷", "文静", "静雯", "小雨", "小敏", "小婷", "小琳", "小洁", "小颖", "小倩", "小雯", "小悦",
        "阿敏", "阿静", "阿婷", "阿琳", "阿倩", "小雅", "小晴", "小佳", "倩倩", "敏敏", "静静",
        "晓晓", "小月", "小梦", "小薇", "小娜", "小菲", "宁宁", "圆圆", "安安", "然然",
    ]
    REAL_PERSON_MALE_NICKNAME_POOL = [
        "小宇", "小杰", "小航", "小泽", "小凯", "小川", "小辰", "小轩", "小峰", "小明", "小亮", "小博",
        "阿杰", "阿宇", "阿航", "阿泽", "阿凯", "阿川", "阿明", "阿亮", "阿峰", "阿博", "大伟", "小伟",
        "一航", "宇航", "浩然", "子轩", "文博", "嘉豪", "明轩", "奕辰", "明明", "亮亮", "航航", "凯凯",
    ]
    REAL_PERSON_FEMALE_ENGLISH_POOL = ["momo", "Momo", "cici", "Cici", "Lili", "Nana", "Yuki", "Sunny"]
    REAL_PERSON_MALE_ENGLISH_POOL = ["momo", "Momo", "Alex", "Jack", "Leo", "Kevin", "Sam", "Tom"]
    XHS_PLATFORM_NEUTRAL_HANDLE_POOL = [
        "momo", "Momo", "cici", "Cici", "一一", "七七", "十一", "二月", "三月", "小满",
        "小北", "小南", "小禾", "小乔", "小七", "小九", "小十", "小然", "小可", "小白", "小贝",
        "小鱼", "小鹿", "小米", "小麦", "小豆", "小溪", "小夏", "阿文", "阿宁", "阿然", "阿宇",
        "阿泽", "阿航", "阿川", "阿凯", "阿明", "阿杰", "阿林", "阿陈", "阿周", "阿徐", "阿杨",
        "阿禾", "阿乔", "阿白", "阿南", "阿北", "米粒", "丸子", "橘子", "柚子", "栗子", "土豆",
        "番茄", "木木", "周周", "陈陈", "王王", "李李", "张张", "林林", "徐徐", "许许", "杨杨",
        "赵赵", "小陈", "小王", "小李", "小张", "小刘", "小周", "小林", "小吴", "小徐", "小许",
        "小杨", "小赵", "小何", "小郭", "小胡", "小郑", "小唐", "小宋", "小高", "小潘", "小钟",
        "小朱", "小孙", "小蔡", "小沈", "小袁", "小梁", "小彭", "小曾", "小罗", "小黄", "小叶",
        "小田", "小董", "小冯", "小马", "小谢", "小邓", "小蒋", "小邱", "小程", "小顾",
        "小陈", "小王", "小李", "小张", "小刘", "小周", "小林", "小吴", "小徐", "小许", "小杨",
        "小赵",
    ]
    XHS_PLATFORM_SURNAME_POOL = [
        "王", "李", "张", "刘", "陈", "杨", "赵", "黄", "周", "吴", "徐", "孙", "胡", "朱",
        "高", "林", "何", "郭", "马", "罗", "梁", "宋", "郑", "谢", "唐", "许", "邓", "冯",
        "曹", "彭", "曾", "萧", "田", "董", "袁", "潘", "蔡", "蒋", "叶", "程", "苏", "钟",
        "方", "杜", "姚", "沈", "傅", "廖", "邹", "卢", "姜", "韩", "邱", "贾", "江", "陆",
        "顾", "钱", "龚", "任", "金", "石", "夏", "邵", "范", "秦", "郝", "施", "邢", "倪",
    ]
    XHS_PLATFORM_FEMALE_HANDLE_POOL = [
        "小雨", "小雪", "小敏", "小婷", "小琳", "小洁", "小颖", "小倩", "小雯", "小悦", "小晴",
        "小佳", "小雅", "小月", "小梦", "小薇", "小娜", "小菲", "小妍", "小琪", "小涵", "小怡",
        "阿敏", "阿静", "阿婷", "阿琳", "阿倩", "阿佳", "阿月", "阿晴", "阿琪", "阿欣", "阿雯",
        "佳佳", "婷婷", "欣欣", "晶晶", "倩倩", "敏敏", "静静", "晓晓", "娜娜", "琳琳", "瑶瑶",
        "琪琪", "圆圆", "媛媛", "璐璐", "丹丹", "菲菲", "妮妮", "丽丽", "雯雯", "晴晴", "小小",
        "佳怡", "欣怡", "晓雯", "雨晴", "雨桐", "可欣", "文静", "静雯", "佳宁", "佳悦", "晓晴",
        "小雨", "小敏", "小婷", "小琳",
    ]
    XHS_PLATFORM_MALE_HANDLE_POOL = [
        "小宇", "小杰", "小航", "小泽", "小凯", "小川", "小辰", "小轩", "小峰", "小昊", "小博",
        "小豪", "小远", "小鸣", "小天", "阿杰", "阿宇", "阿航", "阿泽", "阿凯", "阿川", "阿明",
        "阿亮", "阿峰", "阿博", "阿远", "阿树", "阿木", "阿一", "阿七", "明明", "亮亮", "航航",
        "凯凯", "宇宇", "泽泽", "杰杰", "强强", "阳阳", "洋洋", "晨晨", "浩浩",
    ]
    XHS_PLATFORM_FEMALE_GIVEN_POOL = [
        "小雨", "小雪", "小敏", "小婷", "小琳", "小洁", "小颖", "小倩", "小雯", "小悦", "小晴",
        "小佳", "小月", "小薇", "小娜", "小菲", "小妍", "小琪", "小慧", "小霞", "小琴",
        "阿敏", "阿静", "阿婷", "阿琳", "阿倩", "阿佳", "阿雯", "阿欣", "阿月", "阿丽",
        "佳佳", "婷婷", "欣欣", "晶晶", "倩倩", "敏敏", "静静", "晓晓", "娜娜", "琳琳",
        "琪琪", "圆圆", "媛媛", "璐璐", "丹丹", "菲菲", "妮妮", "丽丽", "雯雯", "晴晴",
        "慧慧", "莉莉", "霞霞", "琴琴", "玲玲", "燕燕", "萍萍", "芳芳", "珊珊", "莹莹",
        "悦悦", "雪雪", "欢欢", "贝贝", "萌萌", "蒙蒙", "然然", "安安", "南南", "西西",
        "晓雯", "雨晴", "雨桐", "佳怡", "佳宁", "佳悦", "可欣", "文静", "静雯", "欣怡",
        "佳慧", "晓彤", "思雨", "雅婷", "晓琳", "雨欣", "思琪", "晓丽", "晓敏", "晓静",
        "晓婷", "晓慧", "晓霞", "晓琴", "小丽", "阿慧", "阿莉", "阿霞", "阿琴", "阿雪",
    ]
    XHS_PLATFORM_MALE_GIVEN_POOL = [
        "小宇", "小杰", "小航", "小泽", "小凯", "小川", "小辰", "小轩", "小峰", "小昊",
        "小博", "小豪", "小远", "小鸣", "小天", "小伟", "小强", "小亮", "小明", "小海",
        "阿杰", "阿宇", "阿航", "阿泽", "阿凯", "阿川", "阿明", "阿亮", "阿峰", "阿博",
        "阿远", "阿伟", "阿强", "阿飞", "阿哲", "明明", "亮亮", "航航", "凯凯", "宇宇",
        "泽泽", "杰杰", "强强", "阳阳", "洋洋", "晨晨", "浩浩", "伟伟", "天天", "飞飞",
    ]
    XHS_PLATFORM_PHRASE_POOL = [
        "有点困", "慢慢来", "先这样", "晚点说", "又困了", "先用这个", "随便看看", "不知道叫啥",
        "今天一般", "再想想", "就这样吧", "晚点再改",
    ]
    XHS_PLATFORM_ROUGH_POOL = [
        "啊这", "嗯嗯好", "看一下", "随便叫", "小号先用", "普通小号", "没想好", "先这样吧",
        "今天困", "晚点改", "不会起名", "路过看看", "暂时用用", "先不改了",
    ]
    XHS_PLATFORM_RANDOM_CN_POOL = [
        "随便", "看看", "路过", "来了", "好吧", "行吧", "再说", "改天", "不改", "没事",
        "我来了", "看会儿", "就看看", "先用着", "再改", "匿名", "无名", "哈哈", "哈哈哈",
        "嗯嗯", "哦哦", "好困", "困了", "睡了", "走了", "还行", "可以", "算了", "随缘",
    ]
    XHS_PLATFORM_CASUAL_HANDLE_POOL = [
        "可乐", "奶茶", "布丁", "汤圆", "年糕", "饭团", "小圆", "小茶", "小卷", "小栗",
        "少冰", "三分甜", "不吃香菜", "一口饭", "一杯水", "今天吃啥", "普通一天", "没事看看",
        "浅浅记录", "随缘看看", "慢慢来", "醒醒", "醒了", "困困", "慢慢", "一点点",
        "暂时用用", "先不改了", "晚点改", "不会起名", "随便叫", "看一下", "来了来了",
    ]
    XHS_PLATFORM_RANDOM_LATIN_POOL = [
        "abc", "abcd", "qwer", "asdf", "zxcv", "qwe", "asd", "zxc", "mnb", "poi", "lkj",
        "aaaa", "mmmm", "oooo", "zzzz", "xxx", "yyy", "www", "emmm", "hhhh", "hahaha",
        "hehe", "okok", "qaq", "ovo", "uou", "mmm", "ooo", "zzz", "abcde", "qaz",
    ]
    XHS_PLATFORM_RANDOM_CASE_POOL = [
        "MoMo", "CiCi", "NaNa", "YoYo", "LiLi", "KiKi", "AaA", "AbC", "QwQ", "OkOk",
    ]
    XHS_PLATFORM_RANDOM_DIGIT_BASE_POOL = [
        "a", "m", "o", "x", "y", "z", "w", "aa", "mm", "oo", "zz", "xx", "yy", "abc",
        "qwe", "asd", "zxc", "qwer", "asdf", "momo", "cc", "vv", "ww", "xy",
    ]
    XHS_PLATFORM_RANDOM_NUMERIC_POOL = [
        "66", "77", "88", "99", "123", "321", "111", "222", "333", "666", "777", "888",
        "999", "7788", "8899", "1314",
    ]
    XHS_PLATFORM_DEFAULT_HANDLE_PREFIX_POOL = [
        "小红薯", "红薯", "用户", "新用户",
    ]
    XHS_PLATFORM_PINYIN_POOL = [
        "xiaoyu", "xiaolin", "xiaowang", "xiaochen", "xiaozhang", "xiaoli", "linlin", "nannan",
        "wenwen", "yuyu", "qiqi", "tiantian", "jingjing", "xiaoxu", "xiaozhou", "xiaoliu",
        "chenchen", "wangwang", "zhangzhang", "liuliu", "xuxu", "zhouzhou", "tingting", "jiajia",
        "xiaomin", "xiaoting", "xiaowen", "xiaoqi", "xiaoning", "xiaojie", "xiaojia", "xiaoyue",
    ]
    XHS_PLATFORM_DIGIT_BASE_POOL = [
        "momo", "cici", "nana", "yoyo", "lili", "kiki", "qiqi", "sasa", "vivi", "lulu",
        "xiaoyu", "xiaolin", "xiaowang", "xiaochen", "xiaozhang", "xiaoli", "linlin", "nannan",
        "wenwen", "tiantian", "yy", "cc", "zz", "ww", "xx", "xy", "uu", "bb",
        "小陈", "小王", "小李", "小张", "小周", "小林", "小吴", "小刘", "小雨", "小敏",
        "小婷", "小琳", "小佳", "小雪", "小悦", "小晴", "佳佳", "婷婷", "欣欣", "晓晓",
        "琳琳", "娜娜", "琪琪", "敏敏",
    ]
    XHS_PLATFORM_MIXED_LATIN_CN_POOL = [
        "cc小陈", "yy小王", "momo小李", "cici小张", "小周cc", "小林yy", "小吴momo",
        "小刘cici", "阿文cc", "阿宁yy", "佳佳cc", "婷婷yy",
    ]
    XHS_PLATFORM_ASYMMETRIC_POOL = [
        "小王小号", "小李小号", "小张小号", "小周小号", "小林小号", "小吴小号",
        "小刘小号", "小赵小号", "佳佳小号", "婷婷小号", "小王看看", "小李看看",
        "小张看看", "小周看看", "小林看看", "阿文看看", "阿宁看看", "晓晓看看",
        "小王先用", "小李先用", "小张先用", "小刘先用", "佳佳先用", "阿敏先用",
        "小吴随便", "小赵随便", "小何随便", "小宋随便", "小周路过", "小林路过",
        "阿文路过", "阿宁路过", "佳佳来了", "婷婷来了", "晓晓来了", "小刘在看",
    ]
    XHS_PLATFORM_DIGIT_SUFFIX_POOL = [
        "7", "8", "9", "6", "22", "33", "66", "77", "88", "99", "23", "08", "09", "031",
        "202", "7788", "889", "102", "26", "17",
    ]
    XHS_PLATFORM_SURNAMED_TAIL_POOL = [
        "小雨", "小七", "小九", "西西", "一一", "七七", "木木", "小文",
    ]
    XHS_PLATFORM_SURNAMED_STATUS_POOL: list[str] = []
    XHS_PLATFORM_LATIN_POOL = [
        "momo", "Momo", "cici", "Cici", "nana", "Nana", "yoyo", "Yoyo", "lili", "Lili", "kiki",
        "Kiki", "sasa", "Sasa", "vivi", "Vivi", "lulu", "Lulu", "qiqi", "Qiqi", "yy", "cc",
        "zz", "ww", "xx", "xy", "uu", "bb",
    ]
    XHS_PLATFORM_LOW_EFFORT_BLOCKLIST = {
        "半夏", "初夏", "云朵", "糯米", "星野", "晚舟", "晴川", "月白", "南枝", "北岛", "青栀",
        "听雨", "白桃", "青柚", "海盐", "阿栀", "阿棠", "阿若", "阿禾", "阿乔", "阿白", "阿青",
        "阿柚", "阿橘", "晚晚", "小满", "小禾", "小乔", "小橙", "小柚", "小鹿", "小鱼",
        "小溪", "小麦", "小豆", "小米", "米粒", "丸子", "橘子", "柚子", "栗子", "土豆",
        "番茄", "小熊", "阿熊", "小蓝", "阿蓝", "小莫", "阿莫", "小白", "阿白", "小红薯",
        "书禾",
        "语安", "思源", "雅琪", "佳音", "嘉琪", "嘉怡", "怡然", "欣然", "晨曦", "晓夏",
        "可心", "子悦", "雨薇", "知意", "予安", "清禾", "知夏",
    }
    REAL_USER_NUMBER_HANDLE_POOL = [
        "77", "88", "99", "66", "22", "33", "520", "momo7", "cici11", "lili8",
        "小陈77", "小王88", "佳佳22", "小张99", "123木头人",
    ]
    REAL_USER_DIGIT_SUFFIX_POOL = ["1", "2", "3", "5", "6", "7", "8", "9", "22", "66", "77", "88", "99"]
    EXTRA_CITY_POOL: list[str] = []
    EXTRA_QUIET_SUFFIX_POOL = [
        "随记", "日记", "手记", "小记", "小札", "札记", "记事", "片刻", "一页", "日常里", "生活里",
        "记录中", "慢慢来", "闲记", "碎片", "小本", "清单", "备忘", "随笔", "点滴",
    ]
    EXTRA_SCENE_POOL: list[str] = []
    TEMPLATE_SUFFIX_BLOCKLIST = tuple(
        sorted(
            set([*NATURAL_DESCRIPTOR_POOL, *NATURAL_SHORT_SUFFIX_POOL, *NATURAL_LONG_SUFFIX_POOL, *EXTRA_QUIET_SUFFIX_POOL]),
            key=len,
            reverse=True,
        )
    )
    CITY_NAME_BLOCKLIST = {
        "北京", "天津", "上海", "重庆", "广州", "深圳", "杭州", "成都", "苏州", "南京", "武汉", "厦门",
        "青岛", "济南", "郑州", "西安", "长沙", "福州", "宁波", "无锡", "常州", "合肥", "南昌", "昆明",
        "贵阳", "珠海", "佛山", "东莞", "泉州", "嘉兴", "绍兴", "南通", "扬州", "镇江", "湖州", "金华",
        "温州", "中山", "惠州", "海口", "大连", "沈阳", "长春", "太原", "无锡", "佛山", "宁波",
    }
    REGION_NAME_BLOCKLIST = CITY_NAME_BLOCKLIST | {
        "江苏", "浙江", "广东", "山东", "河南", "河北", "湖南", "湖北", "四川", "福建", "安徽", "江西",
        "云南", "贵州", "陕西", "山西", "辽宁", "吉林", "黑龙江", "海南", "甘肃", "青海", "台湾",
        "香港", "澳门", "广西", "西藏", "新疆", "宁夏", "内蒙古", "东北", "华北", "华东", "华南",
        "西南", "西北", "江南", "南方", "北方", "沪上", "魔都", "帝都", "蓉城",
    }
    SURNAME_ROMANIZATION = {
        "林": "Lin",
        "周": "Zhou",
        "陈": "Chen",
        "许": "Xu",
        "沈": "Shen",
        "顾": "Gu",
        "宋": "Song",
        "程": "Cheng",
        "姜": "Jiang",
        "韩": "Han",
        "苏": "Su",
        "乔": "Qiao",
        "陆": "Lu",
        "唐": "Tang",
        "白": "Bai",
        "邱": "Qiu",
        "徐": "Xu",
        "袁": "Yuan",
        "叶": "Ye",
        "梁": "Liang",
        "江": "Jiang",
        "柳": "Liu",
        "夏": "Xia",
        "张": "Zhang",
        "余": "Yu",
        "傅": "Fu",
        "赵": "Zhao",
        "郭": "Guo",
        "魏": "Wei",
        "蒋": "Jiang",
        "邓": "Deng",
    }
    NICKNAME_SEED_BLOCKLIST = ("kk", "老师", "同学", "先生", "女士", "阿姨", "师傅", "哥", "姐", "老")
    NICKNAME_EXACT_BLOCKLIST = {"周一", "林北", "王哥", "陈姐", "老徐", "老陈", "老林", "老周", "老宋"}
    DISALLOWED_NAME_FRAGMENTS = (
        "先这样吧",
        "还没睡",
        "不想开会",
        "想下班",
        "今天不营业",
        "有点忙",
        "不想折腾了",
        "在做饭",
        "在吃饭",
        "在咖啡馆",
        "在工位",
        "在外面",
        "在等车",
        "在过日子",
        "江边",
        "海边",
        "周末里",
        "通勤路上",
        "咖啡时间",
        "发呆",
        "摸鱼",
        "外卖",
        "碎碎念",
        "漫记",
        "周记",
        "观察",
        "普通网友",
        "小透明",
        "普通人",
        "没想好名字",
        "不知道叫啥",
        "不会起名",
        "暂时用用",
        "先不改了",
        "早睡失败",
        "随便看看",
        "路过一下",
        "还没想好",
        "随便叫叫",
        "暂时这样",
        "小饼干",
        "小面包",
        "快乐小",
        "是小",
        "真的小",
        "隔壁小",
        "大概是",
        "喝水",
        "存档",
        "第一名",
        "冰美式",
        "拿铁",
        "早睡",
        "不熬夜",
        "小陈呀",
        "小王呀",
        "小李呀",
        "小张呀",
        "小刘呀",
        "小周呀",
        "小林呀",
        "小雨呀",
        "小敏呀",
        "小婷呀",
        "小琳呀",
        "星野",
        "晚舟",
        "晴川",
        "月白",
        "南枝",
        "北岛",
        "青栀",
        "听雨",
        "白桃",
        "青柚",
        "海盐",
        "半夏",
        "初夏",
        "云朵",
        "糯米",
        "若水",
        "若琳",
        "若曦",
        "若男",
        "嘉言",
        "知意",
        "予安",
        "舒然",
        "沛然",
        "一凡",
        "明月",
        "星辰",
        "子涵",
        "梓涵",
        "梓萱",
        "梦瑶",
        "诗涵",
        "一诺",
        "安琪",
        "清扬",
        "书禾",
        "语安",
        "思源",
        "雅琪",
        "佳音",
        "嘉琪",
        "嘉怡",
        "怡然",
        "欣然",
        "晨曦",
        "晓夏",
        "可心",
        "子悦",
        "雨薇",
        "清禾",
        "知夏",
        "小禾",
        "小乔",
        "小橙",
        "小柚",
        "小鹿",
        "小鱼",
        "小溪",
        "小麦",
        "小豆",
        "小米",
        "米粒",
        "丸子",
        "橘子",
        "柚子",
        "栗子",
        "土豆",
        "番茄",
        "小熊",
        "阿熊",
        "小蓝",
        "阿蓝",
        "小莫",
        "阿莫",
        "小白",
        "阿白",
        "小红薯",
        "红薯",
        "用户",
        "小号",
    )
    TOPICISH_NAME_FRAGMENTS = ("家居", "园林", "豪宅")
    PROFILES: dict[tuple[str, str], FragmentProfile] = {
        ("female", "22-25"): FragmentProfile(
            surname_pool=["林", "周", "陈", "许", "沈", "顾", "宋", "程", "姜", "韩", "苏", "乔", "陆", "唐", "白", "邱"],
            given_pool=["悦", "宁", "可", "禾", "晚", "妍", "乔", "岚", "知意", "小满", "雨桐", "书宁", "瑶", "澄", "若", "予"],
            nickname_pool=["阿宁", "小乔", "晚晚", "七喜", "玖玖", "周周", "雯雯", "糯米", "小梨", "阿桃", "禾禾", "小纪", "糖糖", "橙橙", "小澄", "阿栀"],
            english_pool=["momo", "yuki", "cici", "nana", "ava", "luna", "mia", "suki", "coco", "jojo", "mimi", "ruru"],
            mood_pool=["有点困", "睡不醒", "想下班", "在发呆", "也会烦", "还没睡", "今天普通", "先这样吧", "刚睡醒", "在路上", "今天也正常"],
            daily_pool=["今天摸鱼", "下班再说", "随便记记", "刚买完咖啡", "晚点更新", "又点外卖了", "在过日子", "在喝咖啡", "在看书", "在散步"],
            city_pool=["在杭州", "在深圳", "在苏州", "在广州", "在上海", "在成都", "在厦门", "在南京"],
            quiet_suffix_pool=["手记", "小记", "慢慢来", "日常里", "记录中"],
            scene_pool=["晴天里", "晚风里", "通勤路上", "咖啡时间", "下班之后", "周末里"],
        ),
        ("female", "25-28"): FragmentProfile(
            surname_pool=["林", "周", "陈", "许", "沈", "顾", "宋", "徐", "袁", "叶", "梁", "江", "许", "柳", "唐", "夏"],
            given_pool=["悦", "宁", "可", "乔", "知意", "晚", "雅", "岚", "予安", "小满", "婧", "静宜", "星", "澄", "书禾", "语安"],
            nickname_pool=["阿宁", "小乔", "周周", "玖玖", "南南", "阿柚", "西西", "晚晚", "kk", "糯米", "小满", "乔乔", "小鹿", "米粒", "阿星", "小雅"],
            english_pool=["momo", "yuki", "ava", "cindy", "jessie", "luna", "mia", "iris", "zoe", "nina", "lili", "sasa"],
            mood_pool=["今天不营业", "有点忙", "慢半拍", "今天也普通", "晚点再改", "还在加班", "准备回家了", "刚下班", "在发呆", "想喝茶", "慢慢来"],
            daily_pool=["随便发发", "随便记记", "今天喝冰拿铁", "下班了", "刚做完饭", "不想开会", "在过普通日子", "在整理桌面", "刚回到家", "在写日记"],
            city_pool=["在上海", "在深圳", "在杭州", "在成都", "在广州", "在苏州", "在南京", "在武汉"],
            quiet_suffix_pool=["手记", "小记", "慢慢来", "生活里", "日常中"],
            scene_pool=["晴天里", "晚风里", "下班之后", "通勤路上", "周末里", "咖啡时间"],
        ),
        ("female", "30-35"): FragmentProfile(
            surname_pool=["林", "周", "陈", "许", "沈", "顾", "程", "姜", "宋", "张", "余", "梁", "韩", "叶", "傅", "白"],
            given_pool=["岚", "宁", "静", "悦", "知意", "安", "晚", "雅", "清和", "小满", "琳", "文静", "知夏", "予安", "青禾", "思然"],
            nickname_pool=["林女士", "阿岚", "周周", "许许", "宁宁", "小顾", "陈姐", "阿晚", "静静", "周阿姨", "叶姐", "阿禾", "白白", "阿清"],
            english_pool=["nina", "claire", "helen", "sylvia", "lisa", "amy", "ellen", "sasa", "iris", "faye"],
            mood_pool=["今天做饭", "下班回家", "慢慢来", "也上网", "在过日子", "不想折腾了", "今天收拾房间", "刚到家", "在看花", "周末放空"],
            daily_pool=["随便发发", "普通生活", "回家吃饭", "又去买菜了", "今天喝茶", "刚拖完地", "在带娃间隙上网", "在整理衣柜", "在做晚饭", "在阳台发呆"],
            city_pool=["在苏州", "在无锡", "在杭州", "在南京", "在上海", "在佛山", "在宁波", "在长沙"],
            quiet_suffix_pool=["手记", "慢慢来", "日常里", "记录中", "生活里", "小记"],
            scene_pool=["晴天里", "厨房里", "阳台上", "周末里", "傍晚时", "回家路上"],
        ),
        ("male", "22-25"): FragmentProfile(
            surname_pool=["周", "林", "陈", "赵", "许", "程", "江", "顾", "徐", "沈", "郭", "梁", "韩", "魏", "陆", "唐"],
            given_pool=["杰", "川", "航", "泽", "凯", "祺", "宇", "然", "屿", "辰", "一航", "曜", "远", "白", "知行", "星"],
            nickname_pool=["阿杰", "小程", "阿川", "小赵", "一航", "阿祺", "小林", "阿凯", "kk", "阿泽", "周一", "小郭", "阿远", "阿白", "小魏", "小唐"],
            english_pool=["kevin", "kai", "leo", "noah", "ryan", "owen", "ethan", "milo", "ian", "allen", "mike", "jude"],
            mood_pool=["又熬夜了", "发会呆", "今天不运动", "有点懒", "想喝冰美式", "今天普通", "不想说话", "刚下班", "有点困", "在排队"],
            daily_pool=["随便拍拍", "下班了", "刚打完球", "又点外卖", "今天摸鱼", "在宿舍", "先这样吧", "在通勤", "在健身房", "在路上"],
            city_pool=["在深圳", "在杭州", "在武汉", "在成都", "在厦门", "在上海", "在西安", "在长沙"],
            quiet_suffix_pool=["手记", "小记", "记录中", "日常里", "慢慢来", "生活里"],
            scene_pool=["通勤路上", "球场边", "晚风里", "周末里", "下班之后", "路上"],
        ),
        ("male", "25-28"): FragmentProfile(
            surname_pool=["周", "林", "陈", "徐", "许", "顾", "江", "赵", "梁", "蒋", "韩", "郭", "宋", "邓", "白", "唐"],
            given_pool=["凯", "川", "祺", "峰", "屿", "明", "白", "舟", "庭", "行", "一川", "知屿", "霖", "远", "和", "屿安"],
            nickname_pool=["老徐", "阿峰", "小杨", "周凯", "阿祺", "陈同学", "林北", "阿川", "kk", "小顾", "老陈", "小蒋", "阿霖", "小白", "阿唐", "阿宋"],
            english_pool=["kevin", "evan", "allen", "ian", "aaron", "dylan", "ethan", "felix", "oliver", "jason", "tom", "bruce"],
            mood_pool=["今天下班没", "普通生活", "又点外卖", "慢慢更新", "在发呆", "今天很困", "还在加班", "刚到工位", "有点忙", "在等车"],
            daily_pool=["随便发发", "下班了", "今天喝咖啡", "通勤路上", "周末乱记", "刚回家", "普通日子", "在健身", "在整理电脑", "晚点见"],
            city_pool=["在上海", "在深圳", "在杭州", "在南京", "在苏州", "在北京", "在成都", "在合肥"],
            quiet_suffix_pool=["手记", "小记", "慢慢来", "日常里", "记录中", "生活里"],
            scene_pool=["通勤路上", "下班之后", "周末里", "晚风里", "路上", "咖啡时间"],
        ),
        ("male", "30-35"): FragmentProfile(
            surname_pool=["周", "林", "陈", "徐", "顾", "程", "许", "赵", "宋", "沈", "梁", "江", "韩", "邓", "白", "傅"],
            given_pool=["诚", "盛", "川", "衡", "明", "舟", "安", "行", "志", "远", "闻舟", "向衡", "知远", "景行", "思衡", "承安"],
            nickname_pool=["老周", "小顾", "阿盛", "王哥", "陈老师", "老林", "阿诚", "老徐", "顾哥", "阿川", "周师傅", "林先生", "老宋", "阿衡", "傅哥", "白哥"],
            english_pool=["arthur", "martin", "hugo", "felix", "kevin", "oliver", "sam", "tony", "tom", "wayne"],
            mood_pool=["回家吃饭", "今天不加班", "随便发发", "也刷小红书", "普通日子", "今天喝茶", "下班了", "刚忙完", "在路上", "慢慢来"],
            daily_pool=["过生活", "周末买菜", "下楼散步", "刚洗完车", "普通记录", "家里琐事", "今天煮面", "在收拾书房", "在接孩子", "在遛弯"],
            city_pool=["在苏州", "在杭州", "在南京", "在佛山", "在宁波", "在上海", "在无锡", "在长沙"],
            quiet_suffix_pool=["手记", "慢慢来", "记录中", "生活里", "日常里", "小记"],
            scene_pool=["回家路上", "周末里", "晚风里", "散步时", "下楼之后", "黄昏里"],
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

    @classmethod
    def _similarity_parts(cls, value: str) -> tuple[str, set[str], set[str]]:
        sig = cls._sig(value)
        return (
            sig,
            set(sig),
            set(re.findall(r"[a-zA-Z]+|[\u4e00-\u9fff]{1,3}|\d+", str(value or "").lower())),
        )

    @classmethod
    def _build_similarity_index(cls, items: Sequence[str]) -> dict[str, Any]:
        index: dict[str, Any] = {
            "entries": [],
            "sigs": set(),
            "char_to_indexes": {},
        }
        for item in items:
            cls._add_to_similarity_index(index, item)
        return index

    @classmethod
    def _add_to_similarity_index(cls, index: dict[str, Any], item: str) -> None:
        sig, chars, tokens = cls._similarity_parts(item)
        if not sig or sig in index["sigs"]:
            return
        entry_index = len(index["entries"])
        index["entries"].append((sig, chars, tokens))
        index["sigs"].add(sig)
        char_to_indexes = index["char_to_indexes"]
        for ch in chars:
            char_to_indexes.setdefault(ch, []).append(entry_index)

    @classmethod
    def _too_similar_indexed(cls, candidate: str, index: dict[str, Any]) -> bool:
        sig, chars, tokens = cls._similarity_parts(candidate)
        if not sig:
            return False
        if sig in index["sigs"]:
            return True
        if re.search(r"[a-z]", sig):
            return False
        if len(sig) <= 3:
            return False

        hit_counts: dict[int, int] = {}
        char_to_indexes = index["char_to_indexes"]
        for ch in chars:
            for entry_index in char_to_indexes.get(ch, []):
                hit_counts[entry_index] = hit_counts.get(entry_index, 0) + 1

        entries = index["entries"]
        for entry_index, overlap in hit_counts.items():
            cur, cur_chars, cur_tokens = entries[entry_index]
            if sig in cur or cur in sig:
                return True
            shortest = max(1, min(len(chars), len(cur_chars)))
            if min(len(sig), len(cur)) >= 4 and overlap / shortest >= 0.92:
                return True
            if tokens and cur_tokens and len(tokens & cur_tokens) >= 2:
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
    def is_platform_default_nickname(cls, value: Any) -> bool:
        text = cls._normalize_candidate_text(str(value or ""))
        return bool(text) and bool(cls.PLATFORM_DEFAULT_NICKNAME_RE.fullmatch(text))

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
    def _nickname_conflicts_indexed(
        cls,
        candidate: str,
        index: dict[str, Any],
    ) -> bool:
        return cls._too_similar_indexed(candidate, index)

    @classmethod
    def _strip_city_prefix(cls, value: str) -> str:
        text = str(value or "").strip()
        if text.startswith("在") and len(text) > 1:
            return text[1:]
        return text

    @classmethod
    def _normalize_candidate_text(cls, value: str) -> str:
        text = str(value or "").strip()
        text = re.sub(r"\s+", "", text)
        text = re.sub(r"[·•・･⋅‧∙—–\-_/\\\\|~`!@#$%^&*()+={}\[\]:;\"'<>,.?。、】【、·！￥……（）—《》？：；“”‘’·]+", "", text)
        text = re.sub(r"\s*的\s*", "的", text)
        text = re.sub(r"\s*在\s*", "在", text)
        text = re.sub(r"[的]{2,}", "的", text)
        text = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff的在]", "", text)
        return text[:18]

    @classmethod
    def sanitize_for_xhs_profile(cls, value: str, *, keep_digits: bool = True) -> str:
        text = cls._normalize_candidate_text(value)
        if not keep_digits:
            text = re.sub(r"\d+", "", text)
        text = re.sub(r"^(的|在)+", "", text)
        text = re.sub(r"(的|在)+$", "", text)
        text = re.sub(r"(.)\1{3,}", r"\1\1\1", text)
        if not keep_digits:
            text = re.sub(r"[^A-Za-z\u4e00-\u9fff的在]", "", text)
        else:
            text = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff的在]", "", text)
        return text[:18]

    @classmethod
    def _looks_like_real_person_name(cls, candidate: str) -> bool:
        text = cls._normalize_candidate_text(candidate)
        if len(text) < 2 or len(text) > 18:
            return False
        if text.isdigit():
            return 2 <= len(text) <= 4
        if not re.search(r"[\u4e00-\u9fffA-Za-z]", text):
            return False
        if re.search(r"[_/\\]", text):
            return False
        if not re.fullmatch(r"[A-Za-z0-9\u4e00-\u9fff]+", text):
            if not re.fullmatch(r"[A-Za-z]{2,12}在[\u4e00-\u9fff]{2,4}", text):
                if not re.fullmatch(r"[\u4e00-\u9fff]{2,12}在[\u4e00-\u9fff]{2,4}", text):
                    if not re.fullmatch(r"[\u4e00-\u9fff]{2,12}的[\u4e00-\u9fff]{2,4}", text):
                        return False
        if any(ch in text for ch in "·- "):
            return False
        if text in cls.NICKNAME_EXACT_BLOCKLIST:
            return False
        if any(blocked in text for blocked in cls.NICKNAME_SEED_BLOCKLIST):
            return False
        if cls.is_platform_default_nickname(text):
            return False
        if any(fragment in text for fragment in cls.DISALLOWED_NAME_FRAGMENTS):
            return False
        if any(region and region in text for region in cls.REGION_NAME_BLOCKLIST):
            return False
        if "的" in text or "在" in text:
            return False
        if any(text.endswith(suffix) and len(text) > len(suffix) + 1 for suffix in cls.TEMPLATE_SUFFIX_BLOCKLIST):
            return False
        if sum(1 for fragment in cls.TOPICISH_NAME_FRAGMENTS if fragment in text) >= 2:
            return False
        if re.search(r"[A-Za-z]", text):
            if re.fullmatch(r"[A-Z][a-z]", text):
                return False
            if re.fullmatch(r"[A-Za-z]{1,12}\d{1,4}", text) or re.fullmatch(r"[A-Za-z]{1,8}\d{1,4}[\u4e00-\u9fff]{1,4}", text):
                return True
            if re.fullmatch(r"[A-Za-z]{2,8}", text) and text in cls.XHS_PLATFORM_RANDOM_CASE_POOL:
                return True
            if re.fullmatch(r"[A-Za-z]{2,18}", text) and cls._looks_like_clean_english(text):
                return True
            if cls._looks_like_mixed_english_chinese(text):
                return True
            return False
        if text.startswith(("的", "在")) or text.endswith(("的", "在")):
            return False
        if text.count("的") > 1 or text.count("在") > 1:
            return False
        return True

    @classmethod
    def _looks_like_clean_english(cls, value: str) -> bool:
        text = str(value or "").strip()
        return bool(re.fullmatch(r"[a-z]{2,18}|[A-Z][a-z]{1,17}", text))

    @classmethod
    def _looks_like_mixed_english_chinese(cls, value: str) -> bool:
        text = str(value or "").strip()
        if not re.fullmatch(r"[A-Za-z\u4e00-\u9fff]{3,18}", text):
            return False
        if not re.search(r"[A-Za-z]", text) or not re.search(r"[\u4e00-\u9fff]", text):
            return False
        parts = re.findall(r"[A-Za-z]+|[\u4e00-\u9fff]+", text)
        if len(parts) != 2:
            return False
        english_parts = [part for part in parts if re.fullmatch(r"[A-Za-z]+", part)]
        chinese_parts = [part for part in parts if re.fullmatch(r"[\u4e00-\u9fff]+", part)]
        if len(english_parts) != 1 or len(chinese_parts) != 1:
            return False
        english = english_parts[0]
        chinese = chinese_parts[0]
        if not cls._looks_like_clean_english(english):
            return False
        if not 1 <= len(chinese) <= 4:
            return False
        if any(region and region in chinese for region in cls.REGION_NAME_BLOCKLIST):
            return False
        return True

    @classmethod
    def _looks_like_social_handle(cls, value: str) -> bool:
        text = cls._normalize_candidate_text(value)
        if len(text) < 2 or len(text) > 18:
            return False
        if not re.fullmatch(r"[A-Za-z\u4e00-\u9fff]+", text):
            return False
        if any(region and region in text for region in cls.REGION_NAME_BLOCKLIST):
            return False
        if any(fragment in text for fragment in cls.DISALLOWED_NAME_FRAGMENTS):
            return False
        if "的" in text or "在" in text:
            return False
        if any(text.endswith(suffix) and len(text) > len(suffix) + 1 for suffix in cls.TEMPLATE_SUFFIX_BLOCKLIST):
            return False
        return True

    @classmethod
    def _random_full_name(cls, rng: random.Random, profile: FragmentProfile) -> str:
        surname_pool = cls._dedupe_preserve([*profile.surname_pool, *cls.EXTRA_SURNAME_POOL])
        given_pool = cls._dedupe_preserve([*profile.given_pool, *cls.EXTRA_GIVEN_POOL, *cls.COMMON_GIVEN_POOL])
        return f"{rng.choice(surname_pool)}{rng.choice(given_pool)}"

    @classmethod
    def _organic_given_pool(cls, profile: FragmentProfile) -> list[str]:
        values = [*profile.given_pool, *cls.EXTRA_GIVEN_POOL, *cls.COMMON_GIVEN_POOL]
        for head in cls.ORGANIC_GIVEN_HEAD_POOL:
            for tail in cls.ORGANIC_GIVEN_TAIL_POOL:
                if head == tail:
                    continue
                values.append(f"{head}{tail}")
        return [
            item for item in cls._dedupe_preserve([str(value or "").strip() for value in values])
            if 1 <= len(item) <= 3 and cls._looks_like_real_person_name(item)
        ]

    @classmethod
    def _full_name_candidate_pool(cls, profile: FragmentProfile) -> list[str]:
        surname_pool = cls._dedupe_preserve([*profile.surname_pool, *cls.EXTRA_SURNAME_POOL])
        given_pool = cls._organic_given_pool(profile)
        single_given_pool = cls._dedupe_preserve([*profile.given_pool, *cls.ORGANIC_SINGLE_GIVEN_POOL])
        values = [f"{surname}{given}" for surname in surname_pool for given in given_pool]
        values.extend(
            f"{surname}{given}"
            for surname in surname_pool
            for given in single_given_pool
            if len(str(given or "").strip()) == 1
        )
        values.extend(cls._dedupe_preserve([*profile.nickname_pool, *cls.EXTRA_ALIAS_POOL, *cls.COMMON_GIVEN_POOL]))
        values.extend(cls._format_plain_english_pool(profile))
        return [item for item in values if cls._looks_like_real_person_name(item)]

    @classmethod
    def _mixed_english_chinese_pool(cls, rng: random.Random, profile: FragmentProfile, count: int) -> list[str]:
        english_pool = cls._format_plain_english_pool(profile)
        handle_pool = cls._gendered_real_user_handles(profile)
        given_pool = (
            cls.REAL_USER_MALE_GIVEN_POOL
            if cls._profile_gender(profile) == "male"
            else cls.REAL_USER_FEMALE_GIVEN_POOL
        )
        chinese_pool = cls._dedupe_preserve(
            [
                *handle_pool,
                *profile.given_pool,
                *given_pool,
            ]
        )
        chinese_pool = [
            item for item in chinese_pool
            if 1 <= len(str(item or "").strip()) <= 4
            and cls._looks_like_social_handle(str(item or "").strip())
        ]
        candidates: list[str] = []
        seen: set[str] = set()
        target = max(int(count or 0) * 4, 800)
        max_attempts = target * 12
        for _ in range(max_attempts):
            if len(candidates) >= target:
                break
            english = rng.choice(english_pool) if english_pool else ""
            chinese = rng.choice(chinese_pool) if chinese_pool else ""
            if not english or not chinese:
                break
            candidate = f"{english}{chinese}" if rng.random() < 0.5 else f"{chinese}{english}"
            if candidate in seen or not cls._looks_like_real_person_name(candidate):
                continue
            seen.add(candidate)
            candidates.append(candidate)
        rng.shuffle(candidates)
        return candidates

    @classmethod
    def _realistic_handle_pool(cls, rng: random.Random, profile: FragmentProfile, count: int) -> list[str]:
        gender = cls._profile_gender(profile)
        surname_pool = cls._dedupe_preserve([*profile.surname_pool, *cls.EXTRA_SURNAME_POOL[:18]])
        gendered_pool = (
            cls.XHS_PLATFORM_MALE_HANDLE_POOL if gender == "male" else cls.XHS_PLATFORM_FEMALE_HANDLE_POOL
        )
        alias_pool = cls._dedupe_preserve(
            [
                *cls.XHS_PLATFORM_NEUTRAL_HANDLE_POOL,
                *gendered_pool,
                *profile.nickname_pool,
                *cls.EXTRA_ALIAS_POOL,
            ]
        )
        phrase_pool = list(cls.XHS_PLATFORM_PHRASE_POOL)
        latin_pool = list(cls.XHS_PLATFORM_LATIN_POOL)
        given_pool = (
            cls.REAL_USER_MALE_GIVEN_POOL
            if gender == "male"
            else cls.REAL_USER_FEMALE_GIVEN_POOL
        )
        values = cls._dedupe_preserve(
            [
                *alias_pool,
                *phrase_pool,
                *latin_pool,
            ]
        )

        target = max(int(count or 0) * 12, 1200)
        for _ in range(target):
            roll = rng.random()
            if roll < 0.72:
                values.append(rng.choice(alias_pool))
            elif roll < 0.79:
                values.append(rng.choice(phrase_pool))
            elif roll < 0.88:
                values.append(f"{rng.choice(surname_pool)}{rng.choice(cls.XHS_PLATFORM_SURNAMED_TAIL_POOL)}")
            elif roll < 0.97:
                values.append(rng.choice(latin_pool))
            else:
                values.append(f"{rng.choice(latin_pool)}{rng.choice(cls.REAL_USER_DIGIT_SUFFIX_POOL)}")

        return [
            item for item in cls._dedupe_preserve([str(value or "").strip() for value in values])
            if cls._looks_like_real_person_name(item)
        ]

    @classmethod
    def _social_handle_pool(cls, rng: random.Random, count: int) -> list[str]:
        values = [*cls.SOCIAL_HANDLE_POOL]
        target = max(int(count or 0) * 3, 500)
        for _ in range(target):
            roll = rng.random()
            if roll < 0.45:
                values.append(f"{rng.choice(cls.SOCIAL_PREFIX_POOL)}{rng.choice(cls.SOCIAL_CORE_POOL)}")
            elif roll < 0.78:
                values.append(f"{rng.choice(cls.SOCIAL_CORE_POOL)}{rng.choice(cls.SOCIAL_TAIL_POOL)}")
            else:
                values.append(f"{rng.choice(cls.SOCIAL_PREFIX_POOL)}{rng.choice(cls.SOCIAL_CORE_POOL)}{rng.choice(cls.SOCIAL_TAIL_POOL)}")
        return [
            item for item in cls._dedupe_preserve([str(value or "").strip() for value in values])
            if cls._looks_like_social_handle(item)
        ]

    @classmethod
    def _real_user_handle_pool(cls, rng: random.Random, profile: FragmentProfile, count: int) -> list[str]:
        surnames = cls._dedupe_preserve([*profile.surname_pool, *cls.XHS_PLATFORM_SURNAME_POOL])
        english_pool = cls._format_plain_english_pool(profile)
        initials = ["A", "C", "J", "L", "M", "Q", "S", "T", "V", "W", "Y", "Z"]
        alias_seed_pool = (
            cls.REAL_USER_MALE_GIVEN_POOL
            if cls._profile_gender(profile) == "male"
            else cls.REAL_USER_FEMALE_GIVEN_POOL
        )
        common_aliases = [
            item for item in [*profile.nickname_pool, *alias_seed_pool, *cls._gendered_real_user_handles(profile)]
            if cls._looks_like_real_person_name(str(item or "").strip())
        ]
        common_full_names = cls._common_full_name_candidate_pool(profile)
        literary_full_names = cls._full_name_candidate_pool(profile)
        gendered_handles = cls._gendered_real_user_handles(profile)
        gendered_full_names = cls._gendered_real_full_names(profile)
        values = [
            *cls.REAL_USER_NEUTRAL_HANDLE_POOL,
            *gendered_handles,
            *gendered_full_names,
            *cls.REAL_USER_NUMBER_HANDLE_POOL,
            *common_aliases,
            *common_full_names,
            *english_pool,
        ]
        target = max(int(count or 0) * 10, 1000)
        for _ in range(target):
            roll = rng.random()
            if roll < 0.28:
                values.append(rng.choice(common_full_names))
            elif roll < 0.36:
                values.append(rng.choice(gendered_full_names or common_full_names))
            elif roll < 0.42:
                values.append(rng.choice(literary_full_names))
            elif roll < 0.58:
                values.append(rng.choice(common_aliases or gendered_handles))
            elif roll < 0.70:
                values.append(f"小{rng.choice(surnames)}")
            elif roll < 0.78:
                values.append(rng.choice(english_pool))
            elif roll < 0.84:
                values.append(f"{rng.choice(english_pool)}{rng.choice(cls.REAL_USER_DIGIT_SUFFIX_POOL)}")
            elif roll < 0.86:
                values.append(f"{rng.choice(initials)}{rng.choice(initials).lower()}")
            elif roll < 0.88:
                values.append(f"{rng.choice(['cc', 'yy', 'vv', 'zz'])}{rng.choice(cls.REAL_USER_DIGIT_SUFFIX_POOL)}")
            else:
                values.append(f"{rng.choice(english_pool)}小{rng.choice(surnames)}")
        return [
            item for item in cls._dedupe_preserve([str(value or "").strip() for value in values])
            if cls._looks_like_real_person_name(item)
        ]

    @classmethod
    def _xhs_platform_handle_groups(
        cls,
        rng: random.Random,
        profile: FragmentProfile,
        count: int,
    ) -> dict[str, list[str]]:
        gender = cls._profile_gender(profile)
        surnames = cls._dedupe_preserve([*profile.surname_pool, *cls.XHS_PLATFORM_SURNAME_POOL])
        gendered_pool = (
            cls.XHS_PLATFORM_MALE_HANDLE_POOL if gender == "male" else cls.XHS_PLATFORM_FEMALE_HANDLE_POOL
        )
        gender_given_pool = (
            cls.XHS_PLATFORM_MALE_GIVEN_POOL
            if gender == "male"
            else cls.XHS_PLATFORM_FEMALE_GIVEN_POOL
        )
        surname_handles = [
            *[f"小{surname}" for surname in surnames],
            *[f"{surname}{surname}" for surname in surnames[:18]],
        ]
        plain_given_handles = [
            item for item in gender_given_pool
            if 2 <= len(str(item or "").strip()) <= 3
        ]
        nickname_handles = [
            item for item in [
                *cls.XHS_PLATFORM_NEUTRAL_HANDLE_POOL,
                *gendered_pool,
            ]
            if str(item or "").strip() not in cls.XHS_PLATFORM_LOW_EFFORT_BLOCKLIST
        ]
        common_full_names = cls._common_full_name_candidate_pool(profile)
        rng.shuffle(common_full_names)
        common_full_names = [
            item for item in common_full_names[: max(160, int(count or 0) * 3)]
            if not str(item or "").startswith(("小", "阿"))
            and not re.search(r"[A-Za-z0-9]", str(item or ""))
        ]
        realistic_handles = cls._realistic_handle_pool(rng, profile, max(24, min(80, int(count or 0))))
        english_pool = cls._format_plain_english_pool(profile)
        real_handles = cls._dedupe_preserve(
            [
                *cls.REAL_USER_NEUTRAL_HANDLE_POOL,
                *cls._gendered_real_user_handles(profile),
                *cls._gendered_real_full_names(profile),
                *cls.REAL_USER_NUMBER_HANDLE_POOL,
                *english_pool,
                *[f"{rng.choice(english_pool)}{rng.choice(cls.REAL_USER_DIGIT_SUFFIX_POOL)}" for _ in range(max(12, int(count or 0) // 2))],
                *[f"{rng.choice(['cc', 'yy', 'vv', 'zz'])}{rng.choice(cls.REAL_USER_DIGIT_SUFFIX_POOL)}" for _ in range(max(6, int(count or 0) // 4))],
            ]
        )
        simple_given_pool = [
            item for item in gender_given_pool
            if 2 <= len(str(item or "").strip()) <= 3
            and not str(item or "").startswith(("小", "阿"))
        ]
        phrase_pool = list(cls.XHS_PLATFORM_PHRASE_POOL)
        rough_pool = list(cls.XHS_PLATFORM_ROUGH_POOL)
        casual_handle_pool = list(cls.XHS_PLATFORM_CASUAL_HANDLE_POOL)
        random_cn_pool = list(cls.XHS_PLATFORM_RANDOM_CN_POOL)
        random_latin_pool = [*cls.XHS_PLATFORM_RANDOM_LATIN_POOL, *cls.XHS_PLATFORM_RANDOM_CASE_POOL]
        random_numeric_pool = list(cls.XHS_PLATFORM_RANDOM_NUMERIC_POOL)
        latin_plain_pool = [
            *cls.XHS_PLATFORM_LATIN_POOL,
            *cls.XHS_PLATFORM_PINYIN_POOL,
            *cls.XHS_PLATFORM_RANDOM_LATIN_POOL,
        ]
        latin_digit_pool = [
            f"{latin}{suffix}"
            for latin in cls.XHS_PLATFORM_LATIN_POOL[:8]
            for suffix in cls.REAL_USER_DIGIT_SUFFIX_POOL[:5]
        ]
        latin_digit_pool.extend(
            f"{base}{suffix}"
            for base in cls.XHS_PLATFORM_DIGIT_BASE_POOL
            for suffix in cls.XHS_PLATFORM_DIGIT_SUFFIX_POOL
        )
        latin_digit_pool.extend(
            f"{base}{suffix}"
            for base in cls.XHS_PLATFORM_RANDOM_DIGIT_BASE_POOL
            for suffix in [*cls.REAL_USER_DIGIT_SUFFIX_POOL, *cls.XHS_PLATFORM_DIGIT_SUFFIX_POOL]
        )
        mixed_pool = list(cls.XHS_PLATFORM_MIXED_LATIN_CN_POOL)
        asymmetric_pool = list(cls.XHS_PLATFORM_ASYMMETRIC_POOL)
        groups = {
            "surname": surname_handles,
            "common_full_name": common_full_names,
            "real_handle": real_handles,
            "realistic_handle": realistic_handles,
            "simple_given": simple_given_pool,
            "nickname": nickname_handles,
            "given": plain_given_handles,
            "phrase": phrase_pool,
            "rough": rough_pool,
            "casual_handle": casual_handle_pool,
            "random_cn": random_cn_pool,
            "random_latin": random_latin_pool,
            "random_numeric": random_numeric_pool,
            "latin_plain": latin_plain_pool,
            "latin_digit": latin_digit_pool,
            "mixed": mixed_pool,
            "default": [],
            "asymmetric": asymmetric_pool,
        }
        cleaned_groups: dict[str, list[str]] = {}
        for key, values in groups.items():
            cleaned = [
                item for item in cls._dedupe_preserve([str(value or "").strip() for value in values])
                if item not in cls.XHS_PLATFORM_LOW_EFFORT_BLOCKLIST
                and not cls.is_platform_default_nickname(item)
                and cls._looks_like_real_person_name(item)
            ]
            rng.shuffle(cleaned)
            cleaned_groups[key] = cleaned
        return cleaned_groups

    @classmethod
    def _mixed_candidate_pool(cls, rng: random.Random, profile: FragmentProfile, count: int) -> list[str]:
        cleaned_pools = cls._xhs_platform_handle_groups(rng, profile, count)
        weight_profiles = [
            {
                "surname": 3,
                "common_full_name": 10,
                "real_handle": 14,
                "realistic_handle": 12,
                "casual_handle": 7,
                "simple_given": 8,
                "nickname": 8,
                "given": 7,
                "latin_plain": 9,
                "latin_digit": 6,
                "random_latin": 4,
                "random_numeric": 1,
                "random_cn": 7,
                "mixed": 1,
                "default": 0,
                "asymmetric": 1,
                "phrase": 2,
                "rough": 2,
            },
            {
                "surname": 2,
                "common_full_name": 8,
                "real_handle": 12,
                "realistic_handle": 14,
                "casual_handle": 8,
                "simple_given": 7,
                "nickname": 7,
                "given": 6,
                "latin_plain": 10,
                "latin_digit": 7,
                "random_latin": 5,
                "random_numeric": 1,
                "random_cn": 7,
                "mixed": 1,
                "default": 0,
                "asymmetric": 1,
                "phrase": 2,
                "rough": 2,
            },
            {
                "surname": 3,
                "common_full_name": 9,
                "real_handle": 13,
                "realistic_handle": 10,
                "casual_handle": 9,
                "simple_given": 9,
                "nickname": 7,
                "given": 7,
                "latin_plain": 8,
                "latin_digit": 6,
                "random_latin": 4,
                "random_numeric": 1,
                "random_cn": 9,
                "mixed": 1,
                "default": 0,
                "asymmetric": 2,
                "phrase": 3,
                "rough": 3,
            },
        ]
        picked_profile = rng.choice(weight_profiles)
        weights = [
            (key, max(0, int(weight * rng.uniform(0.65, 1.45))))
            for key, weight in picked_profile.items()
        ]
        target = max(int(count or 0) * 2, int(count or 0) + 80, 180)
        mixed: list[str] = []
        while len(mixed) < target and any(cleaned_pools.values()):
            available = [(key, weight) for key, weight in weights if weight > 0 and cleaned_pools.get(key)]
            if not available:
                break
            total = sum(weight for _, weight in available)
            roll = rng.uniform(0, total)
            upto = 0.0
            picked_key = available[-1][0]
            for key, weight in available:
                upto += weight
                if roll <= upto:
                    picked_key = key
                    break
            mixed.append(cleaned_pools[picked_key].pop())
        return cls._dedupe_preserve(mixed)

    @classmethod
    def _format_plain_english_pool(cls, profile: FragmentProfile) -> list[str]:
        values: list[str] = []
        extra_pool = cls.EXTRA_MALE_ENGLISH_POOL if cls._profile_gender(profile) == "male" else cls.EXTRA_ENGLISH_POOL
        for item in cls._dedupe_preserve([*profile.english_pool, *extra_pool]):
            base = str(item or "").strip()
            if not base:
                continue
            values.append(base.lower())
            values.append(base.title())
        return cls._dedupe_preserve(values)

    @classmethod
    def _random_full_name_for_suffix(cls, rng: random.Random, profile: FragmentProfile) -> str:
        for _ in range(8):
            name = cls._random_full_name(rng, profile)
            if len(cls._normalize_candidate_text(name)) >= 3:
                return name
        return cls._random_full_name(rng, profile)

    @classmethod
    def _format_english_name(cls, rng: random.Random, profile: FragmentProfile) -> str:
        extra_pool = cls.EXTRA_MALE_ENGLISH_POOL if cls._profile_gender(profile) == "male" else cls.EXTRA_ENGLISH_POOL
        base = str(rng.choice(cls._dedupe_preserve([*profile.english_pool, *extra_pool])) or "").strip()
        if not base:
            return "Mia"
        return rng.choice([base.title(), base.lower()])
    @classmethod
    def _random_given_slice(cls, rng: random.Random, given: str, full_name: str) -> str:
        text = str(given or "").strip()
        if len(text) >= 2 and rng.random() < 0.7:
            return text
        return str(full_name or "").strip()

    @classmethod
    def _random_scene_phrase(cls, rng: random.Random, profile: FragmentProfile) -> str:
        pool = [
            str(item or "").strip()
            for item in [*getattr(profile, "scene_pool", []), *cls.EXTRA_SCENE_POOL]
            if str(item or "").strip()
        ]
        return rng.choice(pool) if pool else "晚风里"

    @classmethod
    def _random_quiet_suffix(cls, rng: random.Random, profile: FragmentProfile) -> str:
        pool = [
            str(item or "").strip()
            for item in [*getattr(profile, "quiet_suffix_pool", []), *cls.EXTRA_QUIET_SUFFIX_POOL]
            if str(item or "").strip()
        ]
        return rng.choice(pool) if pool else rng.choice(cls.NATURAL_DESCRIPTOR_POOL)

    @classmethod
    def _random_city(cls, rng: random.Random, profile: FragmentProfile) -> str:
        city_pool = [cls._strip_city_prefix(item) for item in [*profile.city_pool, *cls.EXTRA_CITY_POOL]]
        city_pool = cls._dedupe_preserve([item for item in city_pool if item])
        return rng.choice(city_pool) if city_pool else "苏州"

    @classmethod
    def _random_descriptor(cls, rng: random.Random) -> str:
        return rng.choice(cls.NATURAL_DESCRIPTOR_POOL)

    @classmethod
    def _random_short_suffix(cls, rng: random.Random) -> str:
        return rng.choice(cls.NATURAL_SHORT_SUFFIX_POOL)

    @classmethod
    def _random_alias(cls, rng: random.Random, profile: FragmentProfile) -> str:
        pool = cls._dedupe_preserve([*profile.nickname_pool, *cls.EXTRA_ALIAS_POOL, *cls.COMMON_GIVEN_POOL])
        pool = [
            item for item in pool
            if str(item or "") not in cls.NICKNAME_EXACT_BLOCKLIST
            and not any(blocked in str(item or "") for blocked in cls.NICKNAME_SEED_BLOCKLIST)
            and cls._looks_like_real_person_name(str(item or ""))
        ]
        return rng.choice(pool) if pool else cls._random_full_name(rng, profile)

    @classmethod
    def _profile_gender(cls, profile: FragmentProfile) -> str:
        for (gender, _age_range), candidate_profile in cls.PROFILES.items():
            if candidate_profile is profile:
                return gender
        return "female"

    @classmethod
    def _gendered_real_user_handles(cls, profile: FragmentProfile) -> list[str]:
        if cls._profile_gender(profile) == "male":
            return cls._dedupe_preserve([*cls.REAL_USER_COMMON_HANDLE_POOL, *cls.REAL_USER_MALE_HANDLE_POOL])
        return cls._dedupe_preserve([*cls.REAL_USER_NEUTRAL_HANDLE_POOL, *cls.REAL_USER_FEMALE_HANDLE_POOL])

    @classmethod
    def _gendered_real_full_names(cls, profile: FragmentProfile) -> list[str]:
        if cls._profile_gender(profile) == "male":
            return list(cls.REAL_USER_MALE_FULL_NAME_POOL)
        return list(cls.REAL_USER_FEMALE_FULL_NAME_POOL)

    @classmethod
    def _common_full_name_candidate_pool(cls, profile: FragmentProfile) -> list[str]:
        surnames = cls._dedupe_preserve([*profile.surname_pool, *cls.EXTRA_SURNAME_POOL])
        given_pool = (
            cls.REAL_USER_MALE_GIVEN_POOL
            if cls._profile_gender(profile) == "male"
            else cls.REAL_USER_FEMALE_GIVEN_POOL
        )
        values = [f"{surname}{given}" for surname in surnames for given in given_pool]
        values.extend(cls._gendered_real_full_names(profile))
        values.extend(cls._gendered_real_user_handles(profile))
        values.extend([*profile.nickname_pool, *given_pool])
        return [
            item for item in cls._dedupe_preserve([str(value or "").strip() for value in values])
            if cls._looks_like_real_person_name(item)
        ]

    @classmethod
    def _nickname_shape_key(cls, candidate: str) -> str:
        text = cls._normalize_candidate_text(candidate)
        if not text:
            return ""
        if re.search(r"[A-Za-z]", text):
            if re.search(r"\d", text):
                return "latin_digit"
            if re.search(r"[\u4e00-\u9fff]", text):
                return "latin_mixed"
            return "latin"
        if re.search(r"\d", text):
            return "digit_mixed"
        if "在" in text:
            return "location"
        if "的" in text:
            return "descriptor"
        if any(text.endswith(item) for item in cls.NATURAL_LONG_SUFFIX_POOL):
            return "long_suffix"
        if any(text.endswith(item) for item in cls.NATURAL_SHORT_SUFFIX_POOL):
            return "short_suffix"
        if len(text) <= 3:
            return f"cn-{len(text)}"
        if len(text) <= 5:
            return "cn-4-5"
        return "cn-6+"

    @classmethod
    def _nickname_history_signature(cls, candidate: str) -> str:
        text = cls._normalize_candidate_text(candidate)
        if not text:
            return ""
        sig = cls._sig(text)
        if re.search(r"[A-Za-z]", text):
            return f"latin:{sig[:12]}"
        if "在" in text:
            return f"location:{sig[:12]}"
        if "的" in text:
            return f"descriptor:{sig[:12]}"
        if any(text.endswith(item) for item in cls.NATURAL_LONG_SUFFIX_POOL):
            return f"long_suffix:{sig[:12]}"
        if any(text.endswith(item) for item in cls.NATURAL_SHORT_SUFFIX_POOL):
            return f"short_suffix:{sig[:12]}"
        if len(text) <= 3:
            return f"cn3:{sig[:12]}"
        if len(text) <= 5:
            return f"cn5:{sig[:12]}"
        return f"cnx:{sig[:12]}"

    @classmethod
    def _nickname_style_signature(cls, candidate: str) -> str:
        text = cls._normalize_candidate_text(candidate)
        if not text:
            return ""
        if re.search(r"[A-Za-z]", text):
            if "在" in text:
                return "latin_location"
            return "latin_plain"
        if "的" in text:
            suffix = text.split("的", 1)[1]
            return f"descriptor:{suffix}"
        if "在" in text:
            suffix = text.split("在", 1)[1]
            return f"location:{suffix}"
        for item in cls.NATURAL_LONG_SUFFIX_POOL:
            if text.endswith(item):
                return f"long_suffix:{item}"
        for item in cls.NATURAL_SHORT_SUFFIX_POOL:
            if text.endswith(item):
                return f"short_suffix:{item}"
        for item in ["手记", "小记", "慢慢来", "生活里", "日常中", "日常里", "记录中"]:
            if text.endswith(item):
                return f"quiet_suffix:{item}"
        for item in ["晴天里", "晚风里", "下班之后", "通勤路上", "周末里", "咖啡时间", "回家路上"]:
            if text.endswith(item):
                return f"scene_suffix:{item}"
        return cls._nickname_shape_key(text)

    @classmethod
    def _nickname_base_root(cls, candidate: str) -> str:
        text = cls._normalize_candidate_text(candidate)
        if not text or re.search(r"[A-Za-z]", text):
            return ""
        for scene in sorted(cls.EXTRA_SCENE_POOL, key=len, reverse=True):
            if text.endswith(scene) and len(text) > len(scene) + 1:
                text = text[: -len(scene)]
                break
        for suffix in sorted([*cls.NATURAL_SHORT_SUFFIX_POOL, *cls.EXTRA_QUIET_SUFFIX_POOL], key=len, reverse=True):
            if text.endswith(suffix) and len(text) > len(suffix) + 1:
                text = text[: -len(suffix)]
                break
        if "的" in text:
            text = text.split("的", 1)[0]
        if "在" in text:
            text = text.split("在", 1)[0]
        if len(text) >= 3 and text[:1] in set([*cls.EXTRA_SURNAME_POOL, *cls.SURNAME_ROMANIZATION.keys()]):
            text = text[1:]
        return text if 2 <= len(text) <= 4 else ""

    @classmethod
    def _nickname_relation_keys(cls, candidate: str) -> list[str]:
        text = cls._normalize_candidate_text(candidate)
        if not text:
            return []
        keys = [f"shape:{cls._nickname_shape_key(text)}"]
        if re.fullmatch(r"(小红薯|红薯|用户|新用户)\d{1,5}", text):
            keys.append("default_number")
            return keys
        if text in cls.XHS_PLATFORM_RANDOM_CN_POOL:
            keys.append("random_cn")
            return keys
        if text in cls.XHS_PLATFORM_RANDOM_NUMERIC_POOL:
            keys.append("random_numeric")
            return keys
        if text in cls.XHS_PLATFORM_RANDOM_LATIN_POOL or text in cls.XHS_PLATFORM_RANDOM_CASE_POOL:
            keys.append("random_latin")
            return keys
        if re.search(r"[A-Za-z]", text):
            latin = re.sub(r"[^A-Za-z]+", "", text).lower()
            if latin:
                keys.append(f"latin:{latin[:6]}")
            chinese = re.sub(r"[^\u4e00-\u9fff]+", "", text)
            if chinese:
                keys.append(f"mixed_cn:{chinese[:2]}")
            return keys
        root = cls._nickname_base_root(text)
        if root:
            keys.append(f"root:{root}")
        if len(text) >= 3:
            keys.append(f"surname:{text[:1]}")
        if "在" in text:
            city = text.split("在", 1)[1]
            if city:
                keys.append(f"city:{city}")
        if "的" in text:
            suffix = text.split("的", 1)[1]
            if suffix:
                keys.append(f"descriptor:{suffix}")
        for suffix in sorted([*cls.NATURAL_SHORT_SUFFIX_POOL, *cls.EXTRA_QUIET_SUFFIX_POOL], key=len, reverse=True):
            if text.endswith(suffix) and len(text) > len(suffix) + 1:
                keys.append(f"suffix:{suffix}")
                break
        for scene in sorted(cls.EXTRA_SCENE_POOL, key=len, reverse=True):
            if text.endswith(scene) and len(text) > len(scene) + 1:
                keys.append(f"scene:{scene}")
                break
        return cls._dedupe_preserve(keys)

    @classmethod
    def _relation_cap(cls, relation_key: str, batch_size: int) -> int:
        batch_size = max(1, int(batch_size or 1))
        if relation_key.startswith("root:"):
            return 2 if batch_size < 160 else max(3, batch_size // 250)
        if relation_key.startswith("surname:"):
            return max(8, batch_size // 45)
        if relation_key.startswith(("suffix:", "scene:", "city:", "descriptor:")):
            return max(2, batch_size // 70)
        if relation_key == "default_number":
            return max(2, batch_size // 12)
        if relation_key == "random_cn":
            return max(3, batch_size // 24)
        if relation_key == "random_latin":
            return max(2, batch_size // 28)
        if relation_key == "random_numeric":
            return max(1, batch_size // 40)
        if relation_key.startswith("latin:"):
            return max(2, batch_size // 28)
        if relation_key.startswith("mixed_cn:"):
            return max(2, batch_size // 35)
        if relation_key.startswith("shape:"):
            return batch_size
        return max(3, batch_size // 80)

    @classmethod
    def _romanize_surname(cls, surname: str) -> str:
        text = str(surname or "").strip()[:1]
        return cls.SURNAME_ROMANIZATION.get(text, "Lin")

    @classmethod
    def _pick_clean_nickname(cls, rng: random.Random, profile: FragmentProfile) -> str:
        pool = [
            item for item in profile.nickname_pool
            if str(item or "") not in cls.NICKNAME_EXACT_BLOCKLIST
            and not any(blocked in str(item or "") for blocked in cls.NICKNAME_SEED_BLOCKLIST)
            and cls._looks_like_real_person_name(str(item or ""))
        ]
        if not pool:
            pool = [
                str(item) for item in profile.nickname_pool
                if str(item or "") not in cls.NICKNAME_EXACT_BLOCKLIST
                and cls._looks_like_real_person_name(str(item or ""))
            ]
        if not pool:
            return cls._random_full_name(rng, profile)
        return rng.choice(pool)

    @classmethod
    def _build_fragmented_candidate(
        cls,
        rng: random.Random,
        profile: FragmentProfile,
        *,
        keywords: list[str],
    ) -> str:
        del keywords
        platform_pool = cls._mixed_candidate_pool(rng, profile, 60)
        for raw in platform_pool[:80]:
            candidate = cls._normalize_candidate_text(raw)
            if (
                candidate not in cls.XHS_PLATFORM_LOW_EFFORT_BLOCKLIST
                and cls._looks_like_real_person_name(candidate)
            ):
                return candidate
        return cls._normalize_candidate_text(rng.choice(cls.XHS_PLATFORM_LATIN_POOL))

    @classmethod
    def _quick_low_effort_candidate(cls, rng: random.Random, profile: FragmentProfile) -> str:
        gender = cls._profile_gender(profile)
        gender_handles = cls._gendered_real_user_handles(profile)
        gender_full_names = cls._gendered_real_full_names(profile)
        given_pool = (
            cls.REAL_USER_MALE_GIVEN_POOL
            if gender == "male"
            else cls.REAL_USER_FEMALE_GIVEN_POOL
        )
        english_pool = cls._format_plain_english_pool(profile)
        surnames = cls._dedupe_preserve([*profile.surname_pool, *cls.XHS_PLATFORM_SURNAME_POOL])
        roll = rng.random()
        if roll < 0.24:
            return rng.choice([*cls.XHS_PLATFORM_CASUAL_HANDLE_POOL, *cls.XHS_PLATFORM_RANDOM_CN_POOL])
        if roll < 0.42:
            return rng.choice(gender_handles or cls.REAL_USER_NEUTRAL_HANDLE_POOL)
        if roll < 0.58:
            return rng.choice(given_pool or cls.COMMON_GIVEN_POOL)
        if roll < 0.72:
            return rng.choice(gender_full_names or cls._common_full_name_candidate_pool(profile))
        if roll < 0.82:
            return f"小{rng.choice(surnames)}"
        if roll < 0.90:
            return rng.choice(english_pool)
        if roll < 0.97:
            return f"{rng.choice(english_pool)}{rng.choice(cls.REAL_USER_DIGIT_SUFFIX_POOL)}"
        return rng.choice(cls.XHS_PLATFORM_ASYMMETRIC_POOL)

    @classmethod
    def _fallback_variation(
        cls,
        base: str,
        rng: random.Random,
        existing: list[str],
        profile: FragmentProfile,
        *,
        existing_index: Optional[dict[str, Any]] = None,
    ) -> str:
        for raw in cls._mixed_candidate_pool(rng, profile, 40)[:80]:
            candidate = cls._normalize_candidate_text(raw)
            if (
                candidate in cls.XHS_PLATFORM_LOW_EFFORT_BLOCKLIST
                or not cls._looks_like_real_person_name(candidate)
            ):
                continue
            conflicts = (
                cls._too_similar_indexed(candidate, existing_index)
                if existing_index is not None
                else cls._too_similar(candidate, existing)
            )
            if not conflicts:
                return candidate
        candidates = [*cls._mixed_candidate_pool(rng, profile, 40), rng.choice(cls.XHS_PLATFORM_LATIN_POOL)]
        rng.shuffle(candidates)
        for raw in candidates:
            candidate = cls._normalize_candidate_text(raw)
            if not cls._looks_like_real_person_name(candidate):
                continue
            conflicts = (
                cls._too_similar_indexed(candidate, existing_index)
                if existing_index is not None
                else cls._too_similar(candidate, existing)
            )
            if not conflicts:
                return candidate
        return cls._normalize_candidate_text(cls._format_english_name(rng, profile))

    @classmethod
    def _ensure_unique_batch_output(
        cls,
        items: list[str],
        rng: random.Random,
        profile: FragmentProfile,
        *,
        blocked_items: Optional[Sequence[str]] = None,
    ) -> list[str]:
        final_items: list[str] = []
        seen: set[str] = set()
        blocked = cls._normalize_excluded_nicknames(blocked_items)
        conflict_index = cls._build_similarity_index(blocked)
        blocked_shape_counts: dict[str, int] = {}
        blocked_history_signatures = {cls._nickname_history_signature(item) for item in blocked if cls._nickname_history_signature(item)}
        recent_blocked = list(blocked[-30:])
        recent_style_signatures = {
            cls._nickname_style_signature(item)
            for item in recent_blocked
            if cls._nickname_style_signature(item)
        }
        for item in blocked:
            shape_key = cls._nickname_shape_key(item)
            if not shape_key:
                continue
            blocked_shape_counts[shape_key] = blocked_shape_counts.get(shape_key, 0) + 1
        current_shape_counts: dict[str, int] = {}
        current_relation_counts: dict[str, int] = {}
        history_total = max(1, len(blocked))
        batch_shape_cap = max(2, max(1, len(items) // 4))

        for raw_item in items:
            seed = str(raw_item or "").strip()[:20] or f"小红书用户{rng.randint(100, 999)}"
            candidate = seed
            attempts = 0
            candidate_shape = cls._nickname_shape_key(candidate)
            candidate_signature = cls._nickname_history_signature(candidate)
            candidate_style_signature = cls._nickname_style_signature(candidate)
            candidate_relation_keys = cls._nickname_relation_keys(candidate)
            max_attempts = max(80, min(260, len(items) * 3))
            while True:
                hard_retry = (
                    candidate in seen
                    or not cls._looks_like_real_person_name(candidate)
                    or cls._nickname_conflicts_indexed(candidate, conflict_index)
                    or candidate_signature in blocked_history_signatures
                )
                soft_retry = (
                    (
                        candidate_style_signature
                        and candidate_style_signature in recent_style_signatures
                        and attempts <= 16
                    )
                    or (
                        candidate_shape
                        and current_shape_counts.get(candidate_shape, 0) >= batch_shape_cap
                        and attempts <= 50
                    )
                    or (
                        candidate_shape
                        and blocked_shape_counts.get(candidate_shape, 0) / history_total >= 0.08
                        and attempts <= 12
                    )
                    or (
                        candidate_relation_keys
                        and any(
                            current_relation_counts.get(key, 0) >= cls._relation_cap(key, len(items))
                            for key in candidate_relation_keys
                        )
                        and attempts <= 72
                    )
                )
                needs_retry = hard_retry or soft_retry
                if not needs_retry:
                    break
                if attempts >= max_attempts:
                    if not hard_retry:
                        break
                    raise ValueError("昵称生成失败：历史昵称约束过多，无法在限定次数内生成不重复昵称")
                attempts += 1
                if attempts <= 12:
                    candidate = cls._fallback_variation(seed, rng, blocked + final_items, profile, existing_index=conflict_index)
                else:
                    candidate = cls._build_fragmented_candidate(rng, profile, keywords=[])
                candidate_shape = cls._nickname_shape_key(candidate)
                candidate_signature = cls._nickname_history_signature(candidate)
                candidate_style_signature = cls._nickname_style_signature(candidate)
                candidate_relation_keys = cls._nickname_relation_keys(candidate)
            seen.add(candidate)
            final_items.append(candidate)
            cls._add_to_similarity_index(conflict_index, candidate)
            if candidate_shape:
                current_shape_counts[candidate_shape] = current_shape_counts.get(candidate_shape, 0) + 1
            if candidate_style_signature:
                recent_style_signatures.add(candidate_style_signature)
            for key in candidate_relation_keys:
                current_relation_counts[key] = current_relation_counts.get(key, 0) + 1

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
            sanitized_items = [
                cls.sanitize_for_xhs_profile(item, keep_digits=True)
                for item in items
            ]
            sanitized_items = [item for item in sanitized_items if item]
            if len(sanitized_items) < count:
                raise ValueError(f"自定义昵称清洗后数量不足：需要 {count} 个，实际只有 {len(sanitized_items)} 个")
            return sanitized_items[:count]

        if normalized_mode == "prefix":
            prefix = str(nickname_prefix or "").strip()
            if not prefix:
                raise ValueError("prefix 模式必须提供昵称前缀")
            width = max(int(nickname_width or 1), 1)
            start = int(nickname_start or 0)
            values = [f"{prefix}{str(start + index).zfill(width)}" for index in range(count)]
            return [cls.sanitize_for_xhs_profile(item, keep_digits=True)[:18] for item in values]

        if normalized_mode not in {"style", "fragmented"}:
            raise ValueError(f"不支持的昵称生成模式: {mode}")

        profile = cls.PROFILES[(cls._normalize_gender(gender), cls._normalize_age_range(age_range))]
        keywords = cls._dedupe_preserve(cls._parse_keywords(keyword_text))
        blocked_nicknames = cls._normalize_excluded_nicknames(exclude_nicknames)
        rng = random.Random(random.SystemRandom().randint(1, 10**9))

        def _generate(existing_history: list[str]) -> list[str]:
            generated: list[str] = []
            existing = cls._normalize_excluded_nicknames(blocked_nicknames + existing_history)
            conflict_index = cls._build_similarity_index(existing)
            relation_counts: dict[str, int] = {}
            group_counts: dict[str, int] = {}
            base_counts: dict[str, int] = {}
            candidate_pool = cls._mixed_candidate_pool(rng, profile, count)
            rng.shuffle(candidate_pool)
            direct_index = 0
            group_cap_factors: dict[str, float] = {}
            group_cap_offsets: dict[str, int] = {}
            relation_cap_factors: dict[str, float] = {}

            def _candidate_base_key(candidate: str) -> str:
                text = cls._normalize_candidate_text(candidate)
                if not text:
                    return ""
                if cls.is_platform_default_nickname(text):
                    return "default"
                if text in cls.XHS_PLATFORM_RANDOM_NUMERIC_POOL:
                    return "random_numeric"
                if text in cls.XHS_PLATFORM_RANDOM_CN_POOL:
                    return ""
                if text in cls.XHS_PLATFORM_RANDOM_LATIN_POOL or text in cls.XHS_PLATFORM_RANDOM_CASE_POOL:
                    return f"random_latin:{text.lower()}"
                if re.search(r"[A-Za-z]", text):
                    latin = re.sub(r"[^A-Za-z]+", "", text).lower()
                    latin = re.sub(r"\d+$", "", latin)
                    if latin in cls.XHS_PLATFORM_RANDOM_DIGIT_BASE_POOL:
                        return f"random_latin_digit:{latin}"
                    if latin.startswith("xiao") and len(latin) > 4:
                        return "latin:xiao"
                    if len(latin) % 2 == 0 and latin[: len(latin) // 2] == latin[len(latin) // 2:]:
                        return f"latin_repeat:{latin[: len(latin) // 2]}"
                    return f"latin:{latin}" if latin else ""
                if re.search(r"\d", text):
                    chinese = re.sub(r"[^\u4e00-\u9fff]+", "", text)
                    return f"cn_digit:{chinese}" if chinese else ""
                return ""

            def _nickname_group_key(candidate: str) -> str:
                text = cls._normalize_candidate_text(candidate)
                if cls.is_platform_default_nickname(text):
                    return "default_number"
                if text in cls.XHS_PLATFORM_RANDOM_CN_POOL:
                    return "random_cn"
                if text in cls.XHS_PLATFORM_RANDOM_NUMERIC_POOL:
                    return "random_numeric"
                if text in cls.XHS_PLATFORM_RANDOM_LATIN_POOL or text in cls.XHS_PLATFORM_RANDOM_CASE_POOL:
                    return "random_latin"
                if re.fullmatch(r"[A-Za-z]{1,12}\d{1,4}", text):
                    latin = re.sub(r"\d+$", "", text)
                    if latin in cls.XHS_PLATFORM_RANDOM_DIGIT_BASE_POOL:
                        return "random_latin_digit"
                if re.search(r"[A-Za-z]", text) and re.search(r"[\u4e00-\u9fff]", text):
                    return "mixed_latin_cn"
                if re.search(r"[A-Za-z]", text) and re.search(r"\d", text):
                    return "latin_digit"
                if re.search(r"[A-Za-z]", text):
                    return "latin_plain"
                if re.search(r"\d", text):
                    return "cn_digit"
                if text in cls.XHS_PLATFORM_ASYMMETRIC_POOL:
                    return "asymmetric"
                if text in cls.XHS_PLATFORM_PHRASE_POOL:
                    return "phrase"
                if text in cls.XHS_PLATFORM_ROUGH_POOL:
                    return "rough"
                if text.startswith("小") and len(text) == 2:
                    return "xiao_surname"
                if text.startswith("阿") and len(text) == 2:
                    return "a_prefix"
                if re.fullmatch(r"[\u4e00-\u9fff]{2}", text) and text[:1] == text[1:]:
                    return "doubled"
                if re.fullmatch(r"[\u4e00-\u9fff]{2,4}", text) and text[:1] in cls.XHS_PLATFORM_SURNAME_POOL:
                    return "full_cn_name"
                if re.fullmatch(r"[\u4e00-\u9fff]{2,3}", text):
                    return "plain_cn"
                return "alias"

            def _jitter_group_cap(group_key: str, base: int) -> int:
                if group_key not in group_cap_factors:
                    group_cap_factors[group_key] = rng.uniform(0.72, 1.18)
                    group_cap_offsets[group_key] = rng.randint(-2, 2)
                return max(1, min(count, int(round(base * group_cap_factors[group_key])) + group_cap_offsets[group_key]))

            def _group_cap(group_key: str) -> int:
                if group_key == "latin_plain":
                    return _jitter_group_cap(group_key, max(4, count // 12))
                if group_key == "latin_digit":
                    return _jitter_group_cap(group_key, max(3, count // 16))
                if group_key == "random_latin":
                    return _jitter_group_cap(group_key, max(2, count // 18))
                if group_key == "random_latin_digit":
                    return _jitter_group_cap(group_key, max(2, count // 18))
                if group_key == "random_numeric":
                    return _jitter_group_cap(group_key, max(1, count // 45))
                if group_key == "random_cn":
                    return _jitter_group_cap(group_key, max(3, count // 12))
                if group_key == "mixed_latin_cn":
                    return _jitter_group_cap(group_key, max(1, count // 40))
                if group_key == "cn_digit":
                    return _jitter_group_cap(group_key, max(3, count // 9))
                if group_key == "default_number":
                    return 0
                if group_key == "asymmetric":
                    return _jitter_group_cap(group_key, max(1, count // 30))
                if group_key == "phrase":
                    return _jitter_group_cap(group_key, max(1, count // 45))
                if group_key == "rough":
                    return _jitter_group_cap(group_key, max(1, count // 45))
                if group_key == "xiao_surname":
                    return _jitter_group_cap(group_key, max(2, count // 42))
                if group_key == "a_prefix":
                    return _jitter_group_cap(group_key, max(2, count // 42))
                if group_key == "doubled":
                    return _jitter_group_cap(group_key, max(2, count // 40))
                if group_key == "full_cn_name":
                    return _jitter_group_cap(group_key, max(5, count // 9))
                if group_key == "plain_cn":
                    return _jitter_group_cap(group_key, max(6, count // 7))
                return count

            def _group_over_batch_cap(candidate: str) -> bool:
                group_key = _nickname_group_key(candidate)
                return group_counts.get(group_key, 0) >= _group_cap(group_key)

            def _remember_group(candidate: str) -> None:
                group_key = _nickname_group_key(candidate)
                group_counts[group_key] = group_counts.get(group_key, 0) + 1
                base_key = _candidate_base_key(candidate)
                if base_key:
                    base_counts[base_key] = base_counts.get(base_key, 0) + 1

            def _base_over_batch_cap(candidate: str) -> bool:
                base_key = _candidate_base_key(candidate)
                if not base_key:
                    return False
                if base_key == "default":
                    return True
                if base_key == "latin:xiao":
                    return base_counts.get(base_key, 0) >= max(1, count // 40)
                if base_key == "random_numeric":
                    return base_counts.get(base_key, 0) >= max(1, count // 45)
                if base_key.startswith("random_latin_digit:"):
                    return base_counts.get(base_key, 0) >= max(1, count // 120)
                return base_counts.get(base_key, 0) >= max(1, count // 160)

            def _relation_over_batch_cap(candidate: str) -> bool:
                return any(
                    relation_counts.get(key, 0) >= _batch_relation_cap(key)
                    for key in cls._nickname_relation_keys(candidate)
                )

            def _remember_batch_relations(candidate: str) -> None:
                for key in cls._nickname_relation_keys(candidate):
                    relation_counts[key] = relation_counts.get(key, 0) + 1

            def _over_public_relation_cap(candidate: str, counts: dict[str, int]) -> bool:
                return any(
                    key.startswith(("root:", "latin:"))
                    and counts.get(key, 0) >= cls._relation_cap(key, count)
                    for key in cls._nickname_relation_keys(candidate)
                )

            def _batch_relation_cap(key: str) -> int:
                base = cls._relation_cap(key, count)
                if (
                    key in {"default_number", "random_cn", "random_latin", "random_numeric"}
                    or key.startswith(("latin:", "mixed_cn:", "root:"))
                ):
                    if key not in relation_cap_factors:
                        relation_cap_factors[key] = rng.uniform(0.75, 1.0)
                    return min(base, max(1, int(round(base * relation_cap_factors[key]))))
                return base

            def _accept_candidate(candidate: str) -> bool:
                if not cls._looks_like_real_person_name(candidate):
                    return False
                if cls.is_platform_default_nickname(candidate):
                    return False
                if cls._too_similar_indexed(candidate, conflict_index):
                    return False
                if _relation_over_batch_cap(candidate):
                    return False
                if _group_over_batch_cap(candidate):
                    return False
                if _base_over_batch_cap(candidate):
                    return False
                generated.append(candidate)
                cls._add_to_similarity_index(conflict_index, candidate)
                _remember_batch_relations(candidate)
                _remember_group(candidate)
                return True

            def _next_direct_candidate() -> Optional[str]:
                nonlocal direct_index
                while direct_index < len(candidate_pool):
                    candidate = candidate_pool[direct_index]
                    direct_index += 1
                    if not cls._looks_like_real_person_name(candidate):
                        continue
                    if cls._too_similar_indexed(candidate, conflict_index):
                        continue
                    if _relation_over_batch_cap(candidate):
                        continue
                    if _group_over_batch_cap(candidate):
                        continue
                    if _base_over_batch_cap(candidate):
                        continue
                    return candidate
                return None

            candidate_buffer: list[str] = []

            def _next_buffered_candidate() -> Optional[str]:
                while True:
                    while candidate_buffer:
                        candidate = cls._normalize_candidate_text(candidate_buffer.pop())
                        if candidate:
                            return candidate
                    refill_pool = cls._mixed_candidate_pool(rng, profile, max(80, count // 2))
                    rng.shuffle(refill_pool)
                    candidate_buffer.extend(refill_pool)
                    if not candidate_buffer:
                        return None

            max_attempts = max(30, count // 4)
            while len(generated) < count:
                candidate = _next_direct_candidate()
                if not candidate:
                    break
                _accept_candidate(candidate)

            for _ in range(max_attempts):
                if len(generated) >= count:
                    break
                candidate = _next_buffered_candidate()
                if not candidate:
                    break
                _accept_candidate(candidate)

            refill_count = max(count * 2, count + 120)
            for _ in range(3):
                if len(generated) >= count:
                    break
                refill_pool = cls._mixed_candidate_pool(rng, profile, refill_count)
                rng.shuffle(refill_pool)
                for raw in refill_pool:
                    if len(generated) >= count:
                        break
                    _accept_candidate(cls._normalize_candidate_text(raw))
                refill_count *= 2

            relaxed_pool = cls._mixed_candidate_pool(rng, profile, max(count * 2, count + 160))
            rng.shuffle(relaxed_pool)
            for raw in relaxed_pool:
                if len(generated) >= count:
                    break
                candidate = cls._normalize_candidate_text(raw)
                if not cls._looks_like_real_person_name(candidate):
                    continue
                if cls.is_platform_default_nickname(candidate):
                    continue
                if cls._too_similar_indexed(candidate, conflict_index):
                    continue
                if _base_over_batch_cap(candidate):
                    continue
                if _relation_over_batch_cap(candidate):
                    continue
                if _group_over_batch_cap(candidate):
                    continue
                generated.append(candidate)
                cls._add_to_similarity_index(conflict_index, candidate)
                _remember_batch_relations(candidate)
                _remember_group(candidate)

            fallback_attempts = max(240, count * 8)
            while len(generated) < count and fallback_attempts > 0:
                fallback_attempts -= 1
                candidate = cls._normalize_candidate_text(cls._quick_low_effort_candidate(rng, profile))
                if not cls._looks_like_real_person_name(candidate):
                    continue
                if cls.is_platform_default_nickname(candidate):
                    continue
                if cls._too_similar_indexed(candidate, conflict_index):
                    continue
                if _base_over_batch_cap(candidate):
                    continue
                generated.append(candidate)
                cls._add_to_similarity_index(conflict_index, candidate)
                _remember_batch_relations(candidate)
                _remember_group(candidate)

            if len(generated) < count:
                raise ValueError("昵称生成失败：无法构造足量不重复昵称")

            public_relation_counts: dict[str, int] = {}
            balanced: list[str] = []
            for candidate in generated:
                if _over_public_relation_cap(candidate, public_relation_counts):
                    continue
                balanced.append(candidate)
                for key in cls._nickname_relation_keys(candidate):
                    public_relation_counts[key] = public_relation_counts.get(key, 0) + 1

            rebalance_attempts = max(240, count * 8)
            while len(balanced) < count and rebalance_attempts > 0:
                rebalance_attempts -= 1
                candidate = cls._normalize_candidate_text(cls._quick_low_effort_candidate(rng, profile))
                if not cls._looks_like_real_person_name(candidate):
                    continue
                if cls.is_platform_default_nickname(candidate):
                    continue
                if cls._too_similar(candidate, blocked_nicknames + existing + balanced):
                    continue
                if _over_public_relation_cap(candidate, public_relation_counts):
                    continue
                balanced.append(candidate)
                for key in cls._nickname_relation_keys(candidate):
                    public_relation_counts[key] = public_relation_counts.get(key, 0) + 1

            if len(balanced) < count:
                raise ValueError("昵称生成失败：无法构造足量不重复昵称")

            generated = balanced
            rng.shuffle(generated)
            return generated[:count]

        if remember_history:
            return XHSProfileHistory.reserve_nicknames_with_factory(_generate)
        # 调用方显式关闭历史记忆时，不应再读取全局历史池；否则长期运行后历史池过满，
        # 临时生成/测试场景会因为无关旧昵称而失败。仍会尊重本次传入的 exclude_nicknames。
        return _generate([])
