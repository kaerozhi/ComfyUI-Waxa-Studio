"""Zero-Token deterministic auto-classifier for Waxa Studio assets.

Extracts:
1. ``category`` (``waxa_category``): character / prop / scene / storyboard_ref / style_ref / poster
2. ``content_rating`` (``waxa_content_rating``): pg / r / x / xxx (or "" when uncertain)
3. ``tags`` across 7 clean dimensions (only added when confidently detected):
   - 主题 (人物/动物/物品/城市/自然 + sub-tags)
   - 风格 (写实/半写实/动漫/传统绘画/3D + sub-tags)
   - 景别 (大远景/远景/全景/中景/近景/特写/微距)
   - 构图与机位 (环境/全身/半身/胸像/头像/局部/俯拍/仰拍/过肩/背影/侧脸/对称/三视图)
   - 题材时代 (古风/武侠/仙侠/现代/民国/赛博朋克/奇幻/科幻/蒸汽朋克)
   - 光线氛围 (夜景/逆光/黄金时刻/霓虹/雨雪/暖光/冷调/剪影/电影光)
   - 人名 (from prompt, Characters/ LoRA path, or Waxa project character names)
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

try:
    from .waxa_sqlite import sqlite_file_uri as _sqlite_uri
except ImportError:
    from waxa_sqlite import sqlite_file_uri as _sqlite_uri  # type: ignore


# ---------------------------------------------------------------------------
# Compiled keyword dictionaries (English word-boundary + Chinese substring)
# ---------------------------------------------------------------------------

def _compile_rule(en_terms: tuple[str, ...], zh_terms: tuple[str, ...] = ()) -> re.Pattern[str]:
    parts: list[str] = []
    for t in en_terms:
        esc = re.escape(t)
        parts.append(rf"(?<![a-z0-9]){esc}(?![a-z0-9])")
    for z in zh_terms:
        parts.append(re.escape(z))
    return re.compile("|".join(parts), re.IGNORECASE)


# Content rating rules (Civitai-style PG / R / X / XXX)
_RE_XXX = _compile_rule(
    (
        "sex", "intercourse", "penetration", "vaginal", "anal", "blowjob", "fellatio",
        "cunnilingus", "paizuri", "titfuck", "handjob", "footjob", "cum", "cumshot",
        "creampie", "bukkake", "gangbang", "threesome", "orgy", "doggystyle", "cowgirl",
        "missionary", "masturbation", "fingering", "dildo", "vibrator", "bdsm", "bondage",
        "tentacle sex", "ahegao", "ejaculation", "deepthroat", "facial", "pov sex",
        "having sex", "sexually explicit", "hardcore", "hentai sex",
    ),
    ("性交", "做爱", "口交", "乳交", "足交", "内射", "颜射", "自慰", "群交", "后入", "骑乘位"),
)

_RE_X = _compile_rule(
    (
        "nude", "naked", "completely nude", "fully nude", "topless", "bottomless",
        "nipples", "areola", "pussy", "vagina", "vulva", "clitoris", "penis", "cock",
        "dick", "testicles", "genitals", "genitalia", "pubic hair", "uncensored",
        "bare breasts", "exposed breasts", "nude body", "naked woman", "naked girl",
        "naked man", "spread legs", "spread pussy", "anus", "butthole", "cameltoe",
        "nsfw nude", "erotic nude",
    ),
    ("全裸", "裸体", "露点", "乳头", "阴部", "下体", "生殖器", "赤裸", "半裸露胸"),
)

_RE_R = _compile_rule(
    (
        "lingerie", "bikini", "swimsuit", "micro bikini", "underwear", "panties", "bra",
        "lace bra", "stockings", "garter belt", "fishnet", "cleavage", "sideboob",
        "underboob", "see-through", "sheer", "wet shirt", "bodysuit", "bunny girl",
        "seductive", "sensual", "provocative", "suggestive", "ecchi", "boudoir",
        "pinup", "sexy", "nsfw", "erotic", "glamour nude", "bathing suit", "corset",
        "thighhighs", "bare shoulders", "backless", "miniskirt", "upskirt",
    ),
    ("内衣", "比基尼", "泳装", "性感", "诱惑", "情趣", "黑丝", "白丝", "蕾丝", "吊带袜", "擦边", "香艳", "酥胸", "半透明"),
)

# 1. Subject (parent -> sub-rules)
_SUBJECT_PERSON_SUBS: list[tuple[str, re.Pattern[str]]] = [
    ("女人", _compile_rule(("1girl", "girl", "woman", "women", "female", "lady", "goddess", "queen", "empress", "actress", "wife", "mother", "beauties", "beauty", "she", "her"), ("女人", "女子", "女性", "女孩", "女生", "美女", "美人", "女侠", "红衣女", "仕女", "仙女", "皇后", "御姐", "她"))),
    ("少女", _compile_rule(("young girl", "schoolgirl", "teen girl", "maiden", "anime girl", "kawaii girl"), ("少女", "姑娘", "小姑娘", "女高中生", "萝莉"))),
    ("男人", _compile_rule(("1boy", "boy", "man", "men", "male", "gentleman", "warrior", "swordsman", "knight", "samurai", "king", "emperor", "prince"), ("男人", "男子", "男性", "男孩", "男生", "侠客", "游侠", "书生", "剑客", "大叔", "少年侠客", "前辈", "老者", "渔翁"))),
    ("少年", _compile_rule(("young boy", "teen boy", "schoolboy", "youth"), ("少年", "男高中生", "童子"))),
    ("小孩", _compile_rule(("child", "children", "kid", "toddler", "baby", "little girl", "little boy"), ("小孩", "儿童", "幼童", "小女孩", "小男孩", "孩童"))),
    ("老人", _compile_rule(("old man", "old woman", "elderly", "grandfather", "grandmother", "aged"), ("老人", "老者", "老翁", "老妇", "白发老"))),
    ("情侣", _compile_rule(("couple", "1boy 1girl", "lovers", "romantic couple", "kissing"), ("情侣", "恋人", "相拥", "男女对视"))),
    ("群像", _compile_rule(("crowd", "group of people", "multiple girls", "multiple boys", "2girls", "3girls", "4girls", "people"), ("群像", "众人", "人群", "多人"))),
    ("怪物", _compile_rule(("monster", "demon", "oni", "goblin", "orc", "zombie", "undead", "kaiju", "alien", "creature", "eldritch"), ("怪物", "妖魔", "恶魔", "妖怪", "魔兽", "怪兽"))),
    ("兽人", _compile_rule(("furry", "anthro", "kemono", "catgirl", "fox girl", "wolf girl", "bunny girl", "beastman"), ("兽人", "猫娘", "狐妖", "兽耳", "猫耳"))),
    ("机甲", _compile_rule(("mecha", "mech", "robot", "android", "cyborg", "gundam", "exosuit"), ("机甲", "机器人", "赛博义体", "高达"))),
]
_RE_GENERIC_PERSON = _compile_rule(("person", "portrait of", "close-up of a", "office worker", "model", "human"), ("人物", "人像", "他身穿", "他站", "他坐"))

_SUBJECT_ANIMAL_SUBS: list[tuple[str, re.Pattern[str]]] = [
    ("猫", _compile_rule(("cat", "kitten", "feline", "tabby"), ("猫咪", "小猫", "白猫", "黑猫", "橘猫"))),
    ("狗", _compile_rule(("dog", "puppy", "shiba", "corgi", "husky", "hound"), ("小狗", "柴犬", "柯基", "哈士奇", "猎犬"))),
    ("仓鼠", _compile_rule(("hamster", "rodent"), ("仓鼠", "铁头"))),
    ("鸟", _compile_rule(("bird", "eagle", "hawk", "owl", "crow", "raven", "crane", "dove", "pigeon", "phoenix", "sparrow", "swan"), ("仙鹤", "白鹤", "黑鹤", "斑鸠", "朱雀", "凤凰", "飞鸟", "雄鹰", "乌鸦", "白鸽"))),
    ("龙", _compile_rule(("dragon", "wyvern", "loong"), ("青龙", "巨龙", "神龙", "白龙", "黑龙", "蛟龙"))),
    ("虎", _compile_rule(("tiger", "tigress"), ("猛虎", "白虎", "老虎"))),
    ("狼", _compile_rule(("wolf", "wolves"), ("恶狼", "白狼", "苍狼"))),
    ("狐狸", _compile_rule(("fox", "kitsune"), ("狐狸", "白狐", "九尾狐"))),
    ("鱼", _compile_rule(("fish", "koi", "goldfish", "whale", "dolphin", "shark"), ("锦鲤", "金鱼", "游鱼", "鲸鱼"))),
    ("马", _compile_rule(("horse", "stallion", "steed"), ("骏马", "白马", "战马"))),
    ("兔", _compile_rule(("rabbit", "bunny"), ("兔子", "白兔", "玉兔"))),
]

_SUBJECT_OBJECT_SUBS: list[tuple[str, re.Pattern[str]]] = [
    ("武器", _compile_rule(("sword", "katana", "blade", "dagger", "spear", "bow", "gun", "rifle", "pistol", "shield", "armor"), ("长剑", "宝剑", "刀剑", "长枪", "弓箭", "兵器", "手枪"))),
    ("食物", _compile_rule(("food", "dish", "ramen", "sushi", "cake", "coffee", "tea", "wine", "meal", "fruit", "dessert"), ("美食", "烤鱼", "酒壶", "茶杯", "糕点", "火锅", "拉面"))),
    ("载具", _compile_rule(("car", "sports car", "supercar", "motorcycle", "bicycle", "ship", "boat", "train", "airplane", "spaceship"), ("跑车", "汽车", "摩托", "木舟", "孤舟", "帆船", "飞船", "列车"))),
    ("乐器", _compile_rule(("guqin", "flute", "guitar", "piano", "violin", "pipa", "drum"), ("古琴", "竹笛", "抚琴", "吹笛", "琵琶", "钢琴", "吉他"))),
    ("器物", _compile_rule(("bottle", "vase", "lantern", "scroll", "book", "teacup", "porcelain", "jewelry", "ring", "crown", "clock"), ("瓷壶", "灯笼", "书卷", "卷轴", "药包", "玉佩", "花瓶", "静物"))),
]

_SUBJECT_CITY_SUBS: list[tuple[str, re.Pattern[str]]] = [
    ("古镇", _compile_rule(("ancient town", "chinese village", "old street", "pagoda", "temple", "palace", "courtyard", "tavern"), ("古镇", "古街", "宫殿", "黑殿", "客栈", "庭院", "牌坊", "寺庙", "亭台楼阁"))),
    ("现代都市", _compile_rule(("cityscape", "skyline", "skyscraper", "downtown", "urban street", "metropolis", "alley", "subway", "crosswalk"), ("都市", "城市街道", "摩天大楼", "高楼", "十字路口", "地铁"))),
    ("赛博都市", _compile_rule(("cyberpunk city", "neon city", "futuristic city", "dystopian city", "sci-fi city"), ("赛博都市", "霓虹街道", "未来都市"))),
    ("建筑", _compile_rule(("architecture", "castle", "cathedral", "bridge", "tower", "mansion", "ruins"), ("建筑", "城堡", "古桥", "高塔", "废墟", "石阶"))),
    ("室内", _compile_rule(("interior", "bedroom", "living room", "kitchen", "library", "cafe", "bar", "classroom", "office", "hallway"), ("室内", "卧室", "客厅", "书房", "咖啡馆", "酒馆", "大殿内", "木屋"))),
]

_SUBJECT_NATURE_SUBS: list[tuple[str, re.Pattern[str]]] = [
    ("山水", _compile_rule(("mountain", "mountains", "valley", "cliff", "canyon", "river", "lake", "pond", "misty mountains"), ("山水", "山峰", "悬崖", "峡谷", "寒江", "湖泊", "荷塘", "云海"))),
    ("森林", _compile_rule(("forest", "woods", "bamboo forest", "jungle", "trees", "pine tree"), ("森林", "竹林", "古松", "树林", "密林", "巨竹"))),
    ("海洋", _compile_rule(("ocean", "sea", "beach", "coast", "waves", "underwater", "island"), ("大海", "海洋", "沙滩", "海浪", "海岸", "海岛"))),
    ("雪景", _compile_rule(("snow", "snowy", "winter", "blizzard", "snowfall", "ice", "glacier"), ("雪景", "大雪", "飞雪", "雪山", "寒冬", "冰川", "雪满空山"))),
    ("星空", _compile_rule(("starry sky", "milky way", "galaxy", "aurora", "night sky", "moon", "full moon", "cosmos"), ("星空", "银河", "极光", "夜空", "明月", "圆月", "星河"))),
    ("花卉", _compile_rule(("flower", "flowers", "cherry blossom", "sakura", "plum blossom", "lotus", "rose", "peony", "petal"), ("花海", "红梅", "梅花", "樱花", "荷花", "玫瑰", "牡丹", "花瓣"))),
    ("瀑布", _compile_rule(("waterfall", "cascade"), ("瀑布", "白瀑", "飞瀑"))),
]

# 2. Style (parent -> sub-rules)
_STYLE_GROUPS: list[tuple[str, re.Pattern[str], list[tuple[str, re.Pattern[str]]]]] = [
    (
        "写实",
        _compile_rule(("photorealistic", "realistic", "photograph", "photo", "raw photo", "dslr", "8k uhd", "hyperrealistic", "live action", "candid photo", "real life"), ("写实", "摄影", "实拍", "真人", "照片", "纪实")),
        [
            ("摄影", _compile_rule(("photograph", "photography", "dslr", "35mm", "85mm", "50mm", "bokeh", "f/1.4", "f/1.8", "kodak", "leica", "canon", "sony"), ("摄影", "人像摄影", "单反", "焦外虚化"))),
            ("电影感", _compile_rule(("cinematic", "film still", "movie still", "anamorphic", "35mm film", "imax", "cinema"), ("电影感", "电影剧照", "电影画面", "大片质感", "胶片电影"))),
            ("胶片", _compile_rule(("film grain", "analog film", "kodak portra", "fujifilm", "vintage film", "polaroid"), ("胶片", "胶片颗粒", "复古胶片", "拍立得"))),
        ],
    ),
    (
        "半写实",
        _compile_rule(("semi-realistic", "semirealistic", "digital painting", "concept art", "artstation", "wlop", "game art", "fantasy art", "splash art"), ("半写实", "厚涂", "概念艺术", "游戏原画", "美宣", "插画厚涂")),
        [
            ("厚涂", _compile_rule(("impasto", "painterly", "digital painting", "brushstrokes", "wlop"), ("厚涂", "笔触"))),
            ("概念艺术", _compile_rule(("concept art", "environment design", "matte painting", "key art"), ("概念艺术", "场景原画", "概念设计"))),
        ],
    ),
    (
        "动漫",
        _compile_rule(("anime", "anime style", "cel shading", "manga", "2d illustration", "japanese anime", "makoto shinkai", "ghibli", "kyoto animation", "pixiv"), ("动漫", "二次元", "日漫", "国漫", "动画风", "赛璐璐", "新海诚", "吉卜力")),
        [
            ("二次元", _compile_rule(("anime", "pixiv", "2d anime", "vtuber"), ("二次元", "日系动漫"))),
            ("赛璐璐", _compile_rule(("cel shading", "flat color", "anime screencap", "retro anime"), ("赛璐璐", "动画截图"))),
            ("漫画", _compile_rule(("manga", "comic", "manhua", "lineart", "screentone", "monochrome manga"), ("漫画", "黑白漫画", "线稿"))),
        ],
    ),
    (
        "传统绘画",
        _compile_rule(("ink wash", "sumi-e", "gongbi", "ukiyo-e", "oil painting", "watercolor", "gouache", "sketch", "charcoal", "woodblock", "traditional media", "chinese painting"), ("水墨", "泼墨", "工笔画", "浮世绘", "油画", "水彩", "国画", "素描", "版画", "写意")),
        [
            ("水墨", _compile_rule(("ink wash", "sumi-e", "chinese ink", "ink painting", "shuimo"), ("水墨", "泼墨", "墨韵", "国画水墨", "写意水墨"))),
            ("工笔画", _compile_rule(("gongbi", "chinese meticulous painting"), ("工笔画", "工笔"))),
            ("浮世绘", _compile_rule(("ukiyo-e", "woodblock print", "hokusai"), ("浮世绘", "木版画"))),
            ("油画", _compile_rule(("oil painting", "oil on canvas", "baroque", "renaissance", "impressionism"), ("油画", "古典油画", "印象派"))),
            ("水彩", _compile_rule(("watercolor", "aquarelle"), ("水彩", "淡彩"))),
            ("素描", _compile_rule(("pencil sketch", "charcoal drawing", "graphite", "sketch"), ("素描", "铅笔画", "炭笔"))),
        ],
    ),
    (
        "3D",
        _compile_rule(("3d render", "3d", "octane render", "unreal engine", "blender", "c4d", "cgi", "pixar", "blind box", "chibi 3d", "voxel", "pixel art"), ("3D", "3DCG", "盲盒", "手办", "虚幻引擎", "皮克斯", "像素风")),
        [
            ("3DCG", _compile_rule(("3d render", "octane render", "unreal engine", "blender", "cgi", "ray tracing"), ("3DCG", "CG渲染", "虚幻引擎"))),
            ("手办", _compile_rule(("action figure", "anime figure", "figurine", "blind box", "pvc figure", "nendoroid"), ("手办", "盲盒", "黏土人", "潮玩"))),
            ("像素风", _compile_rule(("pixel art", "8-bit", "16-bit", "sprite"), ("像素风", "像素画"))),
        ],
    ),
]

# 3. Shot Scale (景别)
_SHOT_SCALES: list[tuple[str, re.Pattern[str]]] = [
    ("大远景", _compile_rule(("extreme wide shot", "extreme long shot", "establishing shot", "aerial panorama"), ("大远景", "极大尺度", "超广角远景", "航拍全景"))),
    ("远景", _compile_rule(("long shot", "wide shot", "wide angle", "ultra wide"), ("远景", "广角", "超广角"))),
    ("全景", _compile_rule(("full shot", "panoramic", "panorama", "full view"), ("全景", "大景"))),
    ("中景", _compile_rule(("medium shot", "mid shot", "medium wide", "cowboy shot"), ("中景", "中全景"))),
    ("近景", _compile_rule(("medium close-up", "medium close up", "close shot"), ("近景", "中近景"))),
    ("特写", _compile_rule(("close-up", "close up", "closeup", "extreme close-up", "face focus"), ("特写", "大特写", "面部特写", "眼部特写"))),
    ("微距", _compile_rule(("macro", "macro photography", "microscopic"), ("微距", "微距摄影"))),
]

# 4. Composition & Camera Angle (构图与机位)
_COMPOSITIONS: list[tuple[str, re.Pattern[str]]] = [
    ("全身", _compile_rule(("full body", "full-body", "standing full body", "head to toe"), ("全身", "全身像"))),
    ("半身", _compile_rule(("upper body", "half body", "waist up", "thighs up", "medium portrait"), ("半身", "半身像", "腰部以上"))),
    ("胸像", _compile_rule(("bust", "bust shot", "chest up", "shoulders up"), ("胸像", "肩部以上"))),
    ("头像", _compile_rule(("headshot", "portrait", "face portrait", "head and shoulders", "avatar"), ("头像", "肖像", "人像特写", "正脸"))),
    ("环境", _compile_rule(("environmental portrait", "scenery", "landscape", "no humans", "background focus"), ("环境人像", "纯场景", "大环境"))),
    ("局部", _compile_rule(("hands focus", "feet focus", "legs focus", "detail shot", "partial body"), ("局部", "手部特写", "局部特写"))),
    ("俯拍", _compile_rule(("bird's eye", "top-down", "top down", "high angle", "from above", "overhead shot", "aerial view"), ("俯拍", "顶拍", "垂直顶拍", "俯视", "高角度", "航拍"))),
    ("仰拍", _compile_rule(("low angle", "from below", "worm's eye", "looking up"), ("仰拍", "极低仰拍", "仰视", "低角度"))),
    ("过肩", _compile_rule(("over the shoulder", "over-the-shoulder", "ots shot"), ("过肩", "过肩镜头"))),
    ("背影", _compile_rule(("from behind", "back view", "rear view", "looking back"), ("背影", "背面", "背身", "回眸"))),
    ("侧脸", _compile_rule(("profile", "side view", "side profile"), ("侧脸", "侧面", "侧影"))),
    ("对称", _compile_rule(("symmetrical", "symmetry", "centered composition"), ("对称构图", "中心对称"))),
    ("三视图", _compile_rule(("character sheet", "turnaround", "reference sheet", "multiple views", "three views"), ("三视图", "设定图", "角色设定表", "多视图"))),
]

# 5. Theme / Era (题材时代)
_THEMES: list[tuple[str, re.Pattern[str]]] = [
    ("古风", _compile_rule(("hanfu", "ancient china", "traditional chinese", "tang dynasty", "song dynasty", "ming dynasty", "chinese style", "guofeng"), ("古风", "汉服", "古装", "唐风", "宋韵", "中式古典", "国风"))),
    ("武侠", _compile_rule(("wuxia", "martial arts", "jianghu", "swordsman"), ("武侠", "江湖", "侠客", "女侠", "剑客", "舞剑"))),
    ("仙侠", _compile_rule(("xianxia", "immortal", "cultivation", "celestial"), ("仙侠", "修仙", "御剑", "御龙", "仙人", "飞升"))),
    ("赛博朋克", _compile_rule(("cyberpunk", "cybernetic", "neon noir"), ("赛博朋克", "赛博"))),
    ("奇幻", _compile_rule(("fantasy", "magical", "elf", "wizard", "mage", "medieval fantasy", "dark fantasy"), ("奇幻", "魔幻", "魔法", "精灵", "法师", "中世纪"))),
    ("科幻", _compile_rule(("sci-fi", "science fiction", "futuristic", "spacecraft", "cyber", "mecha"), ("科幻", "未来", "星际", "太空"))),
    ("民国", _compile_rule(("qipao", "cheongsam", "republic of china", "1930s shanghai"), ("民国", "旗袍", "老上海"))),
    ("现代", _compile_rule(("modern", "contemporary", "streetwear", "casual clothes", "urban fashion", "office lady"), ("现代", "都市", "日常穿搭", "街头"))),
    ("蒸汽朋克", _compile_rule(("steampunk", "victorian clockwork"), ("蒸汽朋克",))),
]

# 6. Lighting / Atmosphere (光线氛围)
_LIGHTING: list[tuple[str, re.Pattern[str]]] = [
    ("夜景", _compile_rule(("night", "nighttime", "midnight", "moonlight", "nocturne"), ("夜景", "夜晚", "深夜", "月夜", "夜色"))),
    ("逆光", _compile_rule(("backlighting", "backlit", "rim light", "rim lighting", "contra-jour"), ("逆光", "轮廓光", "背光"))),
    ("黄金时刻", _compile_rule(("golden hour", "sunset", "sunrise", "dusk", "dawn", "magic hour"), ("黄金时刻", "夕阳", "日落", "日出", "黄昏", "朝霞", "晚霞"))),
    ("霓虹", _compile_rule(("neon", "neon lights", "neon glow"), ("霓虹", "霓虹灯"))),
    ("雨雪", _compile_rule(("rain", "rainy", "raining", "snowing", "storm", "drizzle", "wet ground"), ("雨夜", "下雨", "细雨", "暴雨", "飞雪", "飘雪"))),
    ("暖光", _compile_rule(("warm lighting", "warm light", "candlelight", "firelight", "campfire", "amber light"), ("暖光", "烛光", "篝火", "火光", "暖色调"))),
    ("冷调", _compile_rule(("cold lighting", "cool tones", "blue hour", "icy light", "cyan light"), ("冷调", "冷色调", "冷光", "幽蓝"))),
    ("剪影", _compile_rule(("silhouette",), ("剪影",))),
    ("电影光", _compile_rule(("volumetric lighting", "dramatic lighting", "chiaroscuro", "god rays", "tyndall", "cinematic lighting", "studio lighting"), ("丁达尔", "体积光", "戏剧光", "电影光", "棚拍光"))),
]

# 7. Known Character Name Map (EN lowercase -> Chinese preferred display name)
_CHAR_NAME_MAP: dict[str, str] = {
    "frieren": "芙莉莲",
    "fern": "菲伦",
    "raiden shogun": "雷电将军",
    "raiden ei": "雷电将军",
    "hu tao": "胡桃",
    "furina": "芙宁娜",
    "nahida": "纳西妲",
    "ganyu": "甘雨",
    "keqing": "刻晴",
    "yelan": "夜兰",
    "shenhe": "申鹤",
    "navia": "娜维娅",
    "arlecchino": "阿蕾奇诺",
    "kafka": "卡芙卡",
    "firefly": "流萤",
    "acheron": "黄泉",
    "robin": "知更鸟",
    "ruan mei": "阮梅",
    "black swan": "黑天鹅",
    "ellen joe": "艾莲",
    "zhu yuan": "朱鸢",
    "hoshimi miyabi": "星见雅",
    "jane doe": "简",
    "tifa lockhart": "蒂法",
    "tifa": "蒂法",
    "aerith": "爱丽丝",
    "ada wong": "艾达王",
    "2b": "2B",
    "yorha no. 2 type b": "2B",
    "yor forger": "约尔",
    "anya forger": "阿尼亚",
    "hatsune miku": "初音未来",
    "asuka langley": "明日香",
    "rei ayanami": "绫波丽",
    "makima": "玛奇玛",
    "rem": "雷姆",
    "emilia": "爱蜜莉雅",
    "zero two": "02",
    "marin kitagawa": "喜多川海梦",
    "mai sakurajima": "樱岛麻衣",
    "nezuko": "祢豆子",
    "shinobu kocho": "蝴蝶忍",
    "mitsuri kanroji": "甘露寺蜜璃",
    "boa hancock": "汉库克",
    "nami": "娜美",
    "nico robin": "罗宾",
    "chun-li": "春丽",
    "mai shiranui": "不知火舞",
    "cammy": "嘉米",
    "ahri": "阿狸",
    "jinx": "金克丝",
    "d.va": "D.Va",
    "widowmaker": "黑百合",
    "mercy": "天使",
    "albedo": "雅儿贝德",
    "esdeath": "艾斯德斯",
    "kurumi tokisaki": "时崎狂三",
    "saber": "阿尔托莉雅",
    "artoria pendragon": "阿尔托莉雅",
    "rin tohsaka": "远坂凛",
    "mikasa ackerman": "三笠",
    "violet evergarden": "薇尔莉特",
    "lucy": "露西",
}

_CHAR_PROMPT_RES: list[tuple[str, re.Pattern[str]]] = [
    (zh, re.compile(rf"(?<![a-z0-9]){re.escape(en)}(?![a-z0-9])", re.IGNORECASE))
    for en, zh in _CHAR_NAME_MAP.items()
    if len(en) >= 3 or en in ("2b",)
]

_RE_STORYBOARD_NAME = re.compile(r"Act\d+_Scn\d+_Clip\d+|storyboard|分镜|首帧|尾帧", re.IGNORECASE)
_RE_POSTER_NAME = re.compile(r"(?<![a-z])(poster|cover|key[\s_-]?visual|title[\s_-]?card)(?![a-z])|海报|封面", re.IGNORECASE)
_RE_CHAR_SHEET = re.compile(r"(?<![a-z])(character[\s_-]?sheet|turnaround|ref[\s_-]?sheet|three[\s_-]?view)(?![a-z])|三视图|角色设定|设定图", re.IGNORECASE)
_RE_STYLE_TEST = re.compile(r"(?<![a-z])(style[\s_-]?ref|style[\s_-]?test|color[\s_-]?palette|texture[\s_-]?study)(?![a-z])|风格参考|画风测试", re.IGNORECASE)
_RE_NO_HUMANS = re.compile(r"(?<![a-z])(no humans|nobody|empty street|scenery only|landscape only)(?![a-z])|无人|纯风景|空镜", re.IGNORECASE)


def _extract_lora_character_names(resources: list[dict[str, Any]] | str | None) -> list[str]:
    names: list[str] = []
    if not resources:
        return names
    items = resources
    if isinstance(resources, str):
        try:
            items = json.loads(resources)
        except Exception:
            items = [s.strip() for s in resources.split(",") if s.strip()]
    if not isinstance(items, list):
        return names
    for item in items:
        raw = item.get("name", "") if isinstance(item, dict) else str(item)
        norm = str(raw or "").replace("\\", "/")
        low = norm.lower()
        # Match .../Characters/<char_name>.safetensors
        m = re.search(r"(?:^|/)characters?/([^/]+)$", norm, re.IGNORECASE)
        if not m:
            continue
        stem = os.path.splitext(m.group(1))[0]
        # Strip common training/version/model suffixes like _v1, -c1-st10000, -moss, _krea2, _flux, -000010
        stem = re.sub(
            r"(?:[-_\s]+(?:c\d+[-_]?st\d+|st\d+|e\d+|ep\d+|v\d+(?:\.\d+)?|moss|krea2?|flux|xl|sdxl|il|illustrious|pony|zimage|lora|\d{4,}))+$",
            "",
            stem,
            flags=re.IGNORECASE,
        )
        stem = re.sub(r"[-_]+", " ", stem).strip()
        if not stem or len(stem) < 2:
            continue
        mapped = _CHAR_NAME_MAP.get(stem.lower(), stem)
        if mapped not in names:
            names.append(mapped)
    return names


def _has_nsfw_lora(resources: list[dict[str, Any]] | str | None) -> bool:
    """Only treat explicit NSFW-folder LoRAs (not general checkpoints like pornmaster) as an R-rating signal."""
    if not resources:
        return False
    items = resources
    if isinstance(resources, str):
        try:
            items = json.loads(resources)
        except Exception:
            items = [s.strip() for s in resources.split(",") if s.strip()]
    if not isinstance(items, list):
        return False
    for item in items:
        if isinstance(item, dict):
            if str(item.get("type") or "").lower() != "lora":
                continue
            name = str(item.get("name") or "")
        else:
            name = str(item)
        norm = name.replace("\\", "/").lower()
        if "/nsfw/" in norm or norm.startswith("nsfw/"):
            return True
    return False


_RE_STORYBOARD_PROMPT = _compile_rule(("storyboard", "film still", "movie still", "establishing shot", "over-the-shoulder", "over the shoulder"), ("分镜", "首帧", "尾帧", "过肩镜头"))
_RE_VLM_BOILERPLATE = re.compile(
    r"根据图片反推提示词[^\n]*|describe\s+this\s+image\s+in\s+detail[^\n]*|<lora:[^>]+>",
    re.IGNORECASE,
)


def _clean_prompt_for_classify(raw_prompt: str) -> str:
    """Strip <lora:...> tags, VLM reverse-prompt boilerplate, and bloated multi-node dumps."""
    text = _RE_VLM_BOILERPLATE.sub(" ", str(raw_prompt or "")).strip()
    # Some workflows concatenate multiple unrelated prompt blocks separated by double newlines.
    if len(text) > 1600:
        parts = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
        if parts:
            text = parts[0][:1600]
        else:
            text = text[:1600]
    return text


def classify_asset(
    *,
    path: str = "",
    name: str = "",
    prompt: str = "",
    negative_prompt: str = "",
    resources: list[dict[str, Any]] | str | None = None,
    studio_type: str = "",
    project_char_names: list[str] | None = None,
) -> dict[str, Any]:
    """Classify one asset deterministically.

    Returns ``{"category": str, "content_rating": str, "tags": list[str]}``.
    Only populates fields/tags when confident.
    """
    prompt_text = _clean_prompt_for_classify(prompt)
    path_norm = str(path or "").replace("\\", "/")
    path_low = path_norm.lower()
    fname = str(name or os.path.basename(path_norm) or "")
    combined = f"{fname}\n{prompt_text}"

    tags: list[str] = []
    seen: set[str] = set()

    def add_tag(t: str) -> None:
        if t and t not in seen:
            seen.add(t)
            tags.append(t)

    # ---- 1. Content Rating (PG / R / X / XXX) ----
    nsfw_lora = _has_nsfw_lora(resources)
    has_prompt_signal = bool(prompt_text)
    content_rating = ""
    if has_prompt_signal or nsfw_lora:
        if _RE_XXX.search(prompt_text):
            content_rating = "xxx"
        elif _RE_X.search(prompt_text):
            content_rating = "x"
        elif _RE_R.search(prompt_text) or nsfw_lora:
            content_rating = "r"
        elif has_prompt_signal:
            content_rating = "pg"

    # ---- 2. Subject Dimension ----
    has_person = False
    has_animal = False
    has_object = False
    has_city = False
    has_nature = False

    no_humans = bool(_RE_NO_HUMANS.search(prompt_text))
    if not no_humans:
        for sub, pat in _SUBJECT_PERSON_SUBS:
            if pat.search(combined):
                has_person = True
                add_tag("人物")
                add_tag(sub)
        if not has_person and _RE_GENERIC_PERSON.search(prompt_text):
            has_person = True
            add_tag("人物")
    for sub, pat in _SUBJECT_ANIMAL_SUBS:
        if pat.search(combined):
            has_animal = True
            add_tag("动物")
            add_tag(sub)
    for sub, pat in _SUBJECT_OBJECT_SUBS:
        if pat.search(combined):
            has_object = True
            add_tag("物品")
            add_tag(sub)
    for sub, pat in _SUBJECT_CITY_SUBS:
        if pat.search(combined):
            has_city = True
            add_tag("城市")
            add_tag(sub)
    for sub, pat in _SUBJECT_NATURE_SUBS:
        if pat.search(combined):
            has_nature = True
            add_tag("自然")
            add_tag(sub)

    # ---- 3. Style Dimension ----
    # Also infer base style from folder/LoRA path when prompt is silent
    for parent, parent_pat, subs in _STYLE_GROUPS:
        matched_sub = False
        for sub, sub_pat in subs:
            if sub_pat.search(prompt_text):
                add_tag(parent)
                add_tag(sub)
                matched_sub = True
        if not matched_sub and parent_pat.search(prompt_text):
            add_tag(parent)
    if not any(s in seen for s in ("写实", "半写实", "动漫", "传统绘画", "3D")):
        if "/illustrious/" in path_low or "/anima/" in path_low or "/pony/" in path_low:
            add_tag("动漫")

    # ---- 4. Shot Scale (景别) ----
    for label, pat in _SHOT_SCALES:
        if pat.search(combined):
            add_tag(label)
            break  # one primary shot scale per asset

    # ---- 5. Composition & Angle (构图与机位) ----
    for label, pat in _COMPOSITIONS:
        if pat.search(combined):
            add_tag(label)

    # ---- 6. Theme / Era (题材时代) ----
    for label, pat in _THEMES:
        if pat.search(combined):
            add_tag(label)

    # ---- 7. Lighting / Atmosphere (光线氛围) ----
    for label, pat in _LIGHTING:
        if pat.search(combined):
            add_tag(label)

    # ---- 8. Character Names (人名) ----
    lora_chars = _extract_lora_character_names(resources)
    for cname in lora_chars:
        add_tag(cname)
        has_person = True
        add_tag("人物")
    if prompt_text:
        for zh_name, pat in _CHAR_PROMPT_RES:
            if pat.search(prompt_text):
                add_tag(zh_name)
                has_person = True
                add_tag("人物")
    # Project character names only apply inside /Projects/ to avoid false matches on general outputs.
    if "/projects/" in path_low:
        for pchar in project_char_names or ():
            if pchar and len(pchar) >= 2 and pchar in combined:
                add_tag(pchar)

    # ---- 9. Purpose Category (waxa_category) ----
    category = ""
    st = str(studio_type or "").strip().lower()
    if st in {"character", "prop", "scene", "storyboard_ref", "style_ref", "poster"}:
        category = st
    elif st == "style":
        category = "style_ref"
    elif _RE_POSTER_NAME.search(combined):
        category = "poster"
    elif (
        _RE_STORYBOARD_NAME.search(fname)
        or _RE_STORYBOARD_PROMPT.search(prompt_text)
        or ("/projects/" in path_low and "/cuts/" not in path_low and "三视图" not in fname and "设定" not in fname)
    ):
        category = "storyboard_ref"
    elif _RE_CHAR_SHEET.search(combined) or lora_chars:
        category = "character"
    elif _RE_STYLE_TEST.search(combined):
        category = "style_ref"
    elif (has_city or has_nature) and not has_person and not has_animal:
        category = "scene"
    elif has_object and not has_person and not has_city and not has_nature:
        category = "prop"
    elif has_person or has_animal:
        category = "character"

    return {
        "category": category,
        "content_rating": content_rating,
        "tags": tags,
    }


def apply_classification_to_asset(
    db_path: str,
    asset_id: str,
    result: dict[str, Any],
    *,
    overwrite_category: bool = False,
    overwrite_content_rating: bool = False,
) -> bool:
    """Write category, content_rating, and incremental tags for one asset in ``comfyui.db``."""
    if not db_path or not asset_id or not os.path.isfile(db_path):
        return False
    cat = str(result.get("category") or "").strip().lower()
    cr = str(result.get("content_rating") or "").strip().lower()
    new_tags = [str(t).strip() for t in (result.get("tags") or []) if str(t).strip()]
    if not cat and not cr and not new_tags:
        return False

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
    con = sqlite3.connect(_sqlite_uri(db_path), uri=True, timeout=5.0, isolation_level=None)
    try:
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT user_metadata FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if row is None:
            con.execute("ROLLBACK")
            return False
        try:
            meta = json.loads(row[0] or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except Exception:
            meta = {}
        meta_changed = False
        if cat and (overwrite_category or not meta.get("waxa_category")):
            meta["waxa_category"] = cat
            meta_changed = True
        if cr and (overwrite_content_rating or not meta.get("waxa_content_rating")):
            meta["waxa_content_rating"] = cr
            meta_changed = True
        if meta_changed:
            con.execute(
                "UPDATE assets SET user_metadata = ?, updated_at = ? WHERE id = ?",
                (json.dumps(meta, ensure_ascii=False), now, asset_id),
            )
        if new_tags:
            con.executemany("INSERT OR IGNORE INTO tags (name) VALUES (?)", [(t,) for t in new_tags])
            con.executemany(
                "INSERT OR IGNORE INTO asset_tags (asset_id, tag_name, origin, added_at) "
                "VALUES (?, ?, 'manual', ?)",
                [(asset_id, t, now) for t in new_tags],
            )
            if not meta_changed:
                con.execute("UPDATE assets SET updated_at = ? WHERE id = ?", (now, asset_id))
        con.execute("COMMIT")
        return True
    except sqlite3.Error:
        if con.in_transaction:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        return False
    finally:
        con.close()


def auto_enrich_new_asset(
    db_path: str,
    index_path: str,
    file_path: str,
) -> bool:
    """Called by waxa_output_watcher after a new image is ingested into comfyui.db.

    Extracts prompt/resources from the file header, classifies category/content_rating/tags,
    writes them to comfyui.db, and extracts CIELAB dominant colors into waxa_asset_flags.db.
    """
    abs_path = os.path.abspath(file_path)
    ext = os.path.splitext(abs_path)[1].lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"}:
        return False

    # Look up (asset_id, content_id, mtime_ns) via indexed exact path
    asset_id = ""
    content_id = ""
    mtime_ns = None
    try:
        con = sqlite3.connect(_sqlite_uri(db_path), uri=True, timeout=3.0)
        try:
            row = con.execute(
                "SELECT a.id, ac.id, ac.mtime_ns FROM assets a "
                "JOIN asset_contents ac ON ac.id = a.content_id "
                "WHERE ac.path = ? AND ac.is_missing = 0 ORDER BY a.created_at DESC LIMIT 1",
                (abs_path,),
            ).fetchone()
            if row:
                asset_id, content_id, mtime_ns = str(row[0]), str(row[1]), row[2]
        finally:
            con.close()
    except sqlite3.Error:
        return False
    if not asset_id:
        return False

    # 1. Extract prompt + resources from image header
    prompt = ""
    resources: list[dict[str, Any]] = []
    try:
        try:
            from . import assets_query_read as _aqr
        except ImportError:
            import assets_query_read as _aqr  # type: ignore

        parsed = _aqr.read_generation_meta(abs_path) if hasattr(_aqr, "read_generation_meta") else None
        if isinstance(parsed, dict):
            prompt = str(parsed.get("prompt") or "")
            resources = parsed.get("resources") or []
    except Exception:  # noqa: BLE001
        pass

    result = classify_asset(
        path=abs_path,
        name=os.path.basename(abs_path),
        prompt=prompt,
        resources=resources,
    )
    applied = apply_classification_to_asset(db_path, asset_id, result)

    # 2. Extract CIELAB dominant colors
    if index_path and content_id:
        try:
            try:
                from . import waxa_colors
            except ImportError:
                import waxa_colors  # type: ignore

            waxa_colors.upsert_content_colors(index_path, content_id, abs_path, mtime_ns)
        except Exception:  # noqa: BLE001
            pass

    return applied
