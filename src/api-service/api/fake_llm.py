"""Offline keyword-based preference parsing for LLM_PROVIDER=mock and unit tests (a ride's wish, a message after a route
was chosen: preference_parser.get_followup, and a message before a route is ticked: preference_parser.get_triage)."""
import json
import re

KEYWORDS = {
    "water_access": ["river", "water", "waterfront", "waterside", "riverside", "lakeside", "seaside", "canal", "lake", "pond", "coast", "harbor", "河", "水", "湖", "江", "海"],
    "tree_canopy": ["tree", "trees", "shade", "shady", "canopy", "树荫", "林荫", "树"],
    "grassland": ["park", "parks", "lawn", "grass", "meadow", "公园", "草坪", "草地", "绿地"],
    "open_landscape": ["open", "view", "views", "sky", "开阔", "视野", "天空"],
    "farmland_pastoral": ["farm", "farmland", "orchard", "crops", "countryside", "农田", "果园", "乡村", "田野"],
    "forest_environment": ["forest", "woods", "森林", "树林"],
    "historic_character": ["historic", "history", "old town", "历史", "古", "老街"],
    "architectural_character": ["architecture", "buildings", "建筑"],
    "street_enclosure": ["skyscraper", "skyscrapers", "tall buildings", "高楼"],
    "urban_density": ["city", "downtown", "urban", "城市", "市中心"],
    "commercial_district": ["shop", "shops", "cafe", "cafes", "coffee", "store", "stores", "商店", "咖啡", "购物"],
    "road_width": ["traffic", "car", "cars", "busy roads", "车流", "汽车", "交通", "堵车", "车多", "太多车", "有车", "车辆"],
    "industrial_area": ["industrial", "factory", "factories", "warehouse", "rail", "工业", "工厂", "铁路"],
    "visual_clutter": ["wires", "billboard", "billboards", "电线", "广告牌"],
    "scenic_appeal": ["scenic", "beautiful", "pretty", "风景", "好看", "漂亮"],
}

NEGATIONS = ["avoid", "no", "not", "without", "dislike", "hate", "less", "away from",
             "别", "不要", "避开", "讨厌", "没有", "不想", "少点", "远离"]
SOFTENERS = ["if possible", "a bit", "somewhat", "maybe", "prefer", "would be nice",
             "最好", "有点", "稍微", "可以的话", "尽量"]
MUSTS = ["must", "have to", "only if", "required", "一定要", "必须", "一定"]


# Match whole English words so "car" does not match "carefully".
def _has(clause: str, word: str) -> bool:
    if word.isascii():
        return re.search(rf"\b{re.escape(word)}\b", clause) is not None
    return word in clause


def _keywords(text: str) -> tuple[dict, list]:
    """{dimension: weight entry}, must_have from the words of one description (lower case)."""
    weights, must_have = {}, []

    # Apply negation and soft preferences within each clause.
    for clause in re.split(r"[,，.。;；!！?？]|\bbut\b|但是|但", text):
        negative = any(_has(clause, w) for w in NEGATIONS)
        soft = any(_has(clause, w) for w in SOFTENERS)
        must = any(_has(clause, w) for w in MUSTS)
        for dim, words in KEYWORDS.items():
            hit = next((w for w in words if _has(clause, w)), None)
            if hit is None or dim in weights:
                continue
            weight = -1.0 if negative else (0.6 if soft else 1.0)
            weights[dim] = {"dimension": dim, "reason": f"mock rule: '{hit}'", "weight": weight}
            if must and weight > 0:
                must_have.append(dim)
    return weights, must_have


QUESTION_STARTS = ("what", "how", "when", "where", "which", "who", "why", "is ", "are ", "will ", "can i", "should i", "do i",
                   "什么", "怎么", "几点", "多少", "会不会", "有没有", "哪")
CHANGES = ["more", "less", "fewer", "avoid", "instead", "change", "多", "少", "避开", "不要", "换"]
SHORTER = ["shorter", "more direct", "less distance", "短一点", "短点", "近一点", "近点", "直一点"]
LONGER = ["longer", "detour is fine", "don't mind the distance", "多绕", "远一点也行", "绕远", "长一点也行"]
UNSUPPORTED = {"hill": "hills", "hills": "hills", "slope": "slopes", "traffic light": "traffic lights",
               "traffic lights": "traffic lights", "bike lane": "bike lanes", "bike lanes": "bike lanes",
               "坡": "坡度", "红绿灯": "红绿灯", "自行车道": "自行车道"}


def _followup(prompt: str, text: str) -> str:
    """A message after a route was chosen: a question unless it names scenery, a length or something unsupported."""
    weights, must_have = _keywords(text)
    shorter = any(_has(text, w) for w in SHORTER)
    longer = any(_has(text, w) for w in LONGER)
    unsupported = sorted({label for word, label in UNSUPPORTED.items() if _has(text, word)})
    asking = text.rstrip().endswith(("?", "？", "吗")) or text.lstrip().startswith(QUESTION_STARTS)
    if (asking and not (shorter or longer or any(_has(text, w) for w in CHANGES))) or not (weights or shorter or longer or unsupported):
        return json.dumps({"intent": "question"})
    earlier = json.loads(prompt.split("Earlier weights JSON: ", 1)[1].split("\n", 1)[0]) if "Earlier weights JSON: " in prompt else {}
    merged = {w["dimension"]: w for w in earlier.get("weights", [])} | weights
    return json.dumps({"intent": "refine", "weights": list(merged.values()),
                       "must_have": sorted(set(earlier.get("must_have", [])) | set(must_have)),
                       "length": "shorter" if shorter else "longer" if longer else "same", "asked_for": sorted(weights),
                       "unsupported": unsupported},
                      ensure_ascii=False)


# A wish that changes the routes on the map rather than describing a ride of its own (preference_parser.get_triage)
BUILDS_ON = ["than", "these", "this one", "this route", "the second", "the third", "更", "这条", "这几条", "第二", "第三"]


# What a question needs the route for (preference_parser T7)
ROUTE_TOPICS = {"weather": ["weather", "rain", "wind", "forecast", "temperature", "cold", "snow", "天气", "下雨", "风"],
                "sunset": ["sunset", "sunrise", "dark", "daylight", "日落", "天黑"],
                "hills": ["hill", "hills", "climb", "slope", "steep", "elevation", "坡", "爬坡"],
                "traffic": ["traffic", "busy road", "busy roads", "堵", "车多"],
                "time": ["how long", "how much time", "多久", "多长时间"]}


def _triage(prompt: str, text: str) -> str:
    """A message before a route is ticked: a question, or a wish (merged with the earlier one when it builds on the routes)."""
    weights, must_have = _keywords(text)
    shorter = any(_has(text, w) for w in SHORTER)
    longer = any(_has(text, w) for w in LONGER)
    changes = shorter or longer or any(_has(text, w) for w in CHANGES)
    asking = text.rstrip().endswith(("?", "？", "吗")) or text.lstrip().startswith(QUESTION_STARTS)
    if asking and not (weights or changes):
        topic = next((t for t, words in ROUTE_TOPICS.items() if any(_has(text, w) for w in words)), "none")
        return json.dumps({"intent": "question", "route_topic": topic})
    earlier = json.loads(prompt.split("Earlier weights JSON: ", 1)[1].split("\n", 1)[0]) if "Earlier weights JSON: " in prompt else None
    builds_on = earlier is not None and (changes or any(_has(text, w) for w in BUILDS_ON))
    merged = ({w["dimension"]: w for w in earlier.get("weights", [])} if builds_on else {}) | weights
    return json.dumps({"intent": "wish", "builds_on": builds_on, "weights": list(merged.values()),
                       "must_have": sorted((set(earlier.get("must_have", [])) if builds_on else set()) | set(must_have)),
                       "length": "shorter" if shorter else "longer" if longer else "same", "asked_for": sorted(weights),
                       "unsupported": sorted({label for word, label in UNSUPPORTED.items() if _has(text, word)})},
                      ensure_ascii=False)


def fake_ask(user_prompt: str, system_instruction: str = "", response_schema=None) -> str:
    text = user_prompt.split("User description:\n", 1)[-1]
    text = text.split("\n\nYour previous answer was rejected", 1)[0].lower()
    if getattr(response_schema, "__name__", "") == "FollowUp":
        return _followup(user_prompt, text)
    if getattr(response_schema, "__name__", "") == "Triage":
        return _triage(user_prompt, text)
    weights, must_have = _keywords(text)
    return json.dumps({"weights": list(weights.values()), "must_have": must_have}, ensure_ascii=False)
