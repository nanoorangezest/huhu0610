from __future__ import annotations

import importlib
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Iterable, Mapping, Sequence

from langdetect import DetectorFactory, LangDetectException
from langdetect.detector_factory import PROFILES_DIRECTORY

# Aliases deliberately exclude generic body-style words such as "wagon", "estate",
# "avant" and "touring" on their own.  A match must contain a distinctive model
# name/code or a brand + model phrase, which keeps the product table useful instead
# of turning ordinary automotive vocabulary into entities.
DEFAULT_PRODUCT_ALIASES: dict[str, dict[str, Any]] = {
    "Volvo V60": {
        "brand": "Volvo",
        "aliases": ("volvo v60", "v60 cross country", "v60 cc", "v60"),
    },
    "Volvo V90": {
        "brand": "Volvo",
        "aliases": ("volvo v90", "v90 cross country", "v90 cc", "v90"),
    },
    "Volvo V70": {
        "brand": "Volvo",
        "aliases": ("volvo v70", "v70 r", "v70"),
    },
    "BMW 3 Series Touring": {
        "brand": "BMW",
        "aliases": (
            "bmw 3 series touring",
            "3 series touring",
            "bmw 330i touring",
            "bmw 330d touring",
            "bmw 320i touring",
            "bmw 320d touring",
            "bmw m340i touring",
            "m340i touring",
        ),
    },
    "BMW 5 Series Touring": {
        "brand": "BMW",
        "aliases": (
            "bmw 5 series touring",
            "5 series touring",
            "bmw 530i touring",
            "bmw 530d touring",
            "bmw 540i touring",
            "bmw i5 touring",
            "i5 touring",
        ),
    },
    "BMW M3 Touring": {
        "brand": "BMW",
        "aliases": ("bmw m3 touring", "m3 touring", "g81 m3"),
    },
    "BMW M5 Touring": {
        "brand": "BMW",
        "aliases": ("bmw m5 touring", "m5 touring"),
    },
    "Audi A4 Avant": {
        "brand": "Audi",
        "aliases": ("audi a4 avant", "a4 avant", "audi a4 wagon"),
    },
    "Audi A6 Avant": {
        "brand": "Audi",
        "aliases": ("audi a6 avant", "a6 avant", "audi a6 wagon"),
    },
    "Audi A4 Allroad": {
        "brand": "Audi",
        "aliases": ("audi a4 allroad", "a4 allroad"),
    },
    "Audi A6 Allroad": {
        "brand": "Audi",
        "aliases": ("audi a6 allroad", "a6 allroad"),
    },
    "Audi RS4 Avant": {
        "brand": "Audi",
        "aliases": ("audi rs4 avant", "rs4 avant", "audi rs4"),
    },
    "Audi RS6 Avant": {
        "brand": "Audi",
        "aliases": ("audi rs6 avant", "rs6 avant", "audi rs6"),
    },
    "Mercedes-Benz C-Class Estate": {
        "brand": "Mercedes-Benz",
        "aliases": (
            "mercedes c class estate",
            "mercedes-benz c-class estate",
            "c-class estate",
            "c class wagon",
        ),
    },
    "Mercedes-Benz E-Class Estate": {
        "brand": "Mercedes-Benz",
        "aliases": (
            "mercedes e class estate",
            "mercedes-benz e-class estate",
            "e-class estate",
            "e class wagon",
            "e200d estate",
            "e200d wagon",
            "e200d sw",
            "e220d estate",
            "e450 all terrain",
        ),
    },
    "Mercedes-Benz CLA Shooting Brake": {
        "brand": "Mercedes-Benz",
        "aliases": (
            "mercedes cla shooting brake",
            "cla shooting brake",
        ),
    },
    "Volkswagen Passat Variant": {
        "brand": "Volkswagen",
        "aliases": (
            "volkswagen passat variant",
            "vw passat variant",
            "passat variant",
            "passat estate",
            "passat wagon",
        ),
    },
    "Volkswagen Golf Estate": {
        "brand": "Volkswagen",
        "aliases": (
            "volkswagen golf estate",
            "vw golf estate",
            "golf variant",
            "golf sportwagen",
            "golf alltrack",
            "volkswagen golf r wagon",
            "golf r wagon",
            "golf r estate",
        ),
    },
    "Volkswagen Arteon Shooting Brake": {
        "brand": "Volkswagen",
        "aliases": (
            "volkswagen arteon shooting brake",
            "vw arteon shooting brake",
            "arteon shooting brake",
        ),
    },
    "Skoda Octavia Estate": {
        "brand": "Skoda",
        "aliases": (
            "skoda octavia estate",
            "skoda octavia combi",
            "octavia estate",
            "octavia combi",
        ),
    },
    "Skoda Superb Estate": {
        "brand": "Skoda",
        "aliases": (
            "skoda superb estate",
            "skoda superb combi",
            "superb estate",
            "superb combi",
        ),
    },
    "Peugeot 508 SW": {
        "brand": "Peugeot",
        "aliases": ("peugeot 508 sw", "508 sw"),
    },
    "Peugeot 308 SW": {
        "brand": "Peugeot",
        "aliases": ("peugeot 308 sw", "308 sw"),
    },
    "Renault Megane Estate": {
        "brand": "Renault",
        "aliases": (
            "renault megane estate",
            "megane estate",
            "megane sport tourer",
        ),
    },
    "Opel/Vauxhall Insignia Sports Tourer": {
        "brand": "Opel/Vauxhall",
        "aliases": (
            "opel insignia sports tourer",
            "vauxhall insignia sports tourer",
            "insignia sports tourer",
            "insignia estate",
        ),
    },
    "Ford Focus Estate": {
        "brand": "Ford",
        "aliases": ("ford focus estate", "focus estate", "focus wagon"),
    },
    "Ford Mondeo Estate": {
        "brand": "Ford",
        "aliases": ("ford mondeo estate", "mondeo estate", "mondeo wagon"),
    },
    "Jaguar XF Sportbrake": {
        "brand": "Jaguar",
        "aliases": ("jaguar xf sportbrake", "xf sportbrake"),
    },
    "Kia Ceed Sportswagon": {
        "brand": "Kia",
        "aliases": ("kia ceed sportswagon", "ceed sportswagon", "ceed sw"),
    },
    "Toyota Corolla Touring Sports": {
        "brand": "Toyota",
        "aliases": (
            "toyota corolla touring sports",
            "corolla touring sports",
            "corolla estate",
        ),
    },
    "Porsche Taycan Sport Turismo": {
        "brand": "Porsche",
        "aliases": ("porsche taycan sport turismo", "taycan sport turismo"),
    },
    "Porsche Panamera Sport Turismo": {
        "brand": "Porsche",
        "aliases": (
            "porsche panamera sport turismo",
            "panamera sport turismo",
        ),
    },
    "Genesis G70 Shooting Brake": {
        "brand": "Genesis",
        "aliases": (
            "genesis g70 shooting brake",
            "g70 shooting brake",
        ),
    },
    "Saab 9-3 SportCombi": {
        "brand": "Saab",
        "aliases": ("saab 9-3 sportcombi", "saab 9 3 sportcombi", "9-3 sportcombi"),
    },
    "Saab 9-5 SportCombi": {
        "brand": "Saab",
        "aliases": ("saab 9-5 sportcombi", "saab 9 5 sportcombi", "9-5 sportcombi"),
    },
    "Cupra Leon Sportstourer": {
        "brand": "Cupra",
        "aliases": (
            "cupra leon sportstourer",
            "cupra leon sport tourer",
            "leon sportstourer",
        ),
    },
    "MG5 EV": {
        "brand": "MG",
        "aliases": ("mg5 ev", "mg 5 ev", "mg5 electric"),
    },
    "Subaru Outback": {
        "brand": "Subaru",
        "aliases": ("subaru outback",),
    },
    "Tesla Model Y": {"brand": "Tesla", "aliases": ("model y", "特斯拉model y")},
    "Tesla Model 3": {"brand": "Tesla", "aliases": ("model 3", "特斯拉model 3")},
    "Toyota RAV4": {"brand": "Toyota", "aliases": ("rav4", "rav 4", "荣放")},
    "Toyota Camry": {"brand": "Toyota", "aliases": ("camry", "凯美瑞")},
    "Honda CR-V": {"brand": "Honda", "aliases": ("cr-v", "crv")},
    "Honda Civic": {"brand": "Honda", "aliases": ("honda civic", "civic type r", "思域")},
    "Mazda CX-5": {"brand": "Mazda", "aliases": ("cx-5", "cx5")},
    "Hyundai Ioniq 5": {"brand": "Hyundai", "aliases": ("ioniq 5",)},
    "Kia EV6": {"brand": "Kia", "aliases": ("kia ev6", "ev6")},
    "Volkswagen ID.4": {"brand": "Volkswagen", "aliases": ("id.4", "id4")},
    "Ford F-150 Lightning": {"brand": "Ford", "aliases": ("f-150 lightning", "f150 lightning")},
    "BYD Seal": {"brand": "BYD", "aliases": ("byd seal", "比亚迪海豹")},
}

ACCESSORY_ALIASES = {
    "Roof rack": ("roof rack", "roof racks", "roof crossbars", "车顶行李架"),
    "Dash cam": ("dash cam", "dash cams", "dashcam", "dashcams", "行车记录仪"),
    "Winter tires": ("winter tire", "winter tires", "winter tyres", "snow tires", "冬季轮胎", "雪地胎"),
    "Charging adapter": ("charging adapter", "charging adapters", "nacs adapter", "充电转接头"),
    "Floor mats": ("floor mats", "floor liners", "脚垫"),
}

BRAND_ALIASES = {
    "BMW": ("宝马",), "Volvo": ("沃尔沃",), "Audi": ("奥迪",),
    "Mercedes-Benz": ("mercedes", "奔驰"), "Volkswagen": ("vw", "大众"),
    "Tesla": ("特斯拉",), "Toyota": ("丰田",), "Honda": ("本田",),
    "Mazda": ("马自达",), "Hyundai": ("现代汽车",), "Kia": ("起亚",),
    "Ford": ("福特",), "BYD": ("比亚迪",), "Subaru": ("斯巴鲁",),
}

_ENGLISH_STOP_WORDS = {
    "a", "about", "after", "again", "all", "also", "am", "an", "and",
    "any", "are", "as", "at", "be", "because", "been", "but", "by",
    "can", "car", "cars", "comment", "could", "did", "do", "does", "for",
    "from", "get", "got", "had", "has", "have", "he", "her", "here", "him",
    "his", "how", "i", "if", "in", "into", "is", "it", "its", "just",
    "like", "me", "more", "my", "no", "not", "of", "on", "one", "or",
    "our", "out", "post", "really", "reddit", "she", "so", "some", "than",
    "that", "the", "their", "them", "there", "they", "this", "to", "too",
    "up", "very", "was", "we", "were", "what", "when", "which", "who",
    "will", "with", "would", "you", "your",
}

_CHINESE_STOP_WORDS = {
    "一个", "一些", "这个", "那个", "这些", "那些", "因为", "所以", "但是",
    "而且", "还是", "就是", "已经", "可以", "可能", "觉得", "比较", "没有",
    "不是", "什么", "怎么", "这样", "这种", "我们", "你们", "他们", "自己",
    "汽车", "车辆", "帖子", "评论",
}

_POSITIVE_TERMS: dict[str, float] = {
    "amazing": 2.2, "awesome": 2.1, "best": 1.8, "comfortable": 1.4,
    "excellent": 2.2, "fantastic": 2.2, "good": 1.3, "great": 1.8,
    "happy": 1.5, "love": 2.0, "loved": 2.0, "perfect": 2.1,
    "practical": 1.2, "reliable": 1.5, "recommend": 1.5, "safe": 1.2,
    "solid": 1.0, "spacious": 1.2, "满意": 1.7, "喜欢": 1.8,
    "舒适": 1.4, "实用": 1.3, "可靠": 1.5, "安全": 1.2, "推荐": 1.5,
    "优秀": 1.8, "很好": 1.6, "不错": 1.2, "省油": 1.2,
}

_NEGATIVE_TERMS: dict[str, float] = {
    "awful": 2.2, "bad": 1.4, "broke": 1.5, "broken": 1.7,
    "crash": 2.3, "crashed": 2.3, "dangerous": 2.5, "defect": 1.8,
    "disappointing": 1.6, "failure": 2.1, "fault": 1.7, "fire": 2.5,
    "hate": 2.1, "horrible": 2.3, "leak": 1.4, "problem": 1.2,
    "recall": 1.5, "stranded": 1.8, "terrible": 2.3, "unreliable": 1.9,
    "worst": 2.4, "issue": 0.9, "事故": 2.4, "危险": 2.5,
    "故障": 2.1, "失灵": 2.4, "起火": 2.6, "自燃": 2.7, "召回": 1.6,
    "漏油": 1.7, "异响": 1.2, "抛锚": 2.0, "糟糕": 2.2, "问题": 1.1,
    "投诉": 1.3, "维修": 0.9, "失望": 1.7,
}

_NEGATORS = {
    "no", "not", "never", "neither", "nor", "hardly", "without",
    "isn't", "wasn't", "aren't", "weren't", "don't", "doesn't", "didn't",
    "没有", "并不", "不是", "从未", "不", "无",
}

_SEVERITY_TERMS: dict[str, tuple[str, ...]] = {
    "制动/安全": (
        "brake failure", "brakes failed", "brake failed", "lost braking",
        "won't stop", "would not stop", "制动失灵", "刹车失灵", "刹不住",
    ),
    "碰撞/失控": (
        "crash", "crashed", "collision", "nearly crashed", "lost control",
        "unintended acceleration", "steering failure", "steering locked",
        "事故", "碰撞", "差点撞", "失控", "转向失灵", "方向盘锁死",
    ),
    "起火/电池": (
        "caught fire", "battery fire", "thermal runaway", "smoke from battery",
        "燃烧", "起火", "自燃", "电池冒烟", "热失控",
    ),
    "动力/结构故障": (
        "engine failure", "transmission failure", "power loss", "sudden power loss",
        "wheel came off", "axle broke", "airbag failed", "seat belt failed",
        "发动机故障", "变速箱故障", "动力中断", "车轮脱落", "断轴",
        "安全气囊失效", "安全带失效",
    ),
    "人员风险": (
        "injury", "injured", "hospitalized", "taken to the hospital", "could have killed", "nearly killed",
        "受伤", "住院", "差点丧命", "险些死亡",
    ),
}

_TOKEN_RE = re.compile(r"[a-z][a-z0-9+]*(?:[-'][a-z0-9]+)*|[\u4e00-\u9fff]{2,8}", re.I)
_DELETED_VALUES = {"", "[deleted]", "[removed]", "deleted", "removed"}


def _normalise_text(value: Any) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def _tokenize(text: str) -> list[str]:
    tokens = [match.group(0).lower() for match in _TOKEN_RE.finditer(text)]
    return [
        token
        for token in tokens
        if token not in _ENGLISH_STOP_WORDS
        and token not in _CHINESE_STOP_WORDS
        and not token.isdigit()
    ]


def _rounded(value: float, digits: int = 4) -> float:
    # JSON has no useful representation for NaN/Infinity.  Every public numeric
    # result passes through here so downstream APIs can safely call json.dumps.
    return round(value if math.isfinite(value) else 0.0, digits)


def _iso_timestamp(value: Any) -> str | None:
    try:
        timestamp = float(value)
    except (TypeError, ValueError):
        return None
    try:
        return datetime.fromtimestamp(timestamp, tz=UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _safe_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _alias_pattern(alias: str) -> re.Pattern[str]:
    pieces = re.findall(r"[\w]+", unicodedata.normalize("NFKC", alias).lower(), re.UNICODE)
    # Permit the punctuation variants commonly used in model names (C-Class,
    # C Class, MG-5), while enforcing alphanumeric boundaries around the alias.
    body = r"[-\s/]*".join(re.escape(piece) for piece in pieces)
    if not pieces:
        return re.compile(r"(?!)")
    left = "" if re.match(r"[\u3400-\u9fff]", pieces[0]) else r"(?<![a-z0-9_])"
    right = "" if re.search(r"[\u3400-\u9fff]$", pieces[-1]) else r"(?![a-z0-9_])"
    return re.compile(f"{left}{body}{right}", re.IGNORECASE)


def _clean_text(value: Any) -> str:
    text = _normalise_text(value)
    text = re.sub(r"(?m)^\s{0,3}>(?:.*)$", "", text)
    text = re.sub(r"\[([^\]]+)\]\(https?://[^\s)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+|(?<!\w)/?u/[\w-]+", "", text)
    return " ".join(text.split())


@lru_cache(maxsize=1)
def _language_factory() -> DetectorFactory:
    factory = DetectorFactory()
    factory.set_seed(0)
    factory.load_profile(PROFILES_DIRECTORY)
    return factory


def _language(text: str) -> str:
    letters = sum(char.isalpha() for char in text)
    han = len(re.findall(r"[\u3400-\u9fff]", text))
    if letters < 12 and han < 4:
        return "und"
    try:
        detector = _language_factory().create()
        detector.append(text)
        guesses = detector.get_probabilities()
    except LangDetectException:
        return "und"
    if not guesses or guesses[0].prob < 0.8:
        return "und"
    return guesses[0].lang.split("-")[0]


class AutomotiveAnalyzer:
    """Automotive-domain analysis over normalized Reddit thread/comment rows.

    The public result is composed only of dict/list/string/number/bool/None values.
    Optional NLP packages are discovered lazily and never download a model.

    ``product_aliases`` extends or overrides :data:`DEFAULT_PRODUCT_ALIASES`.
    Each value may be ``{"brand": "...", "aliases": ["..."]}`` or simply a
    sequence of aliases.
    """

    positive_threshold = 0.05
    negative_threshold = -0.05
    def __init__(
        self,
        *,
        product_aliases: Mapping[str, Mapping[str, Any] | Sequence[str]] | None = None,
        max_keywords: int = 20,
        max_clusters: int = 5,
        representative_quote_limit: int = 3,
        max_features: int = 1000,
    ) -> None:
        aliases: dict[str, dict[str, Any]] = {
            name: {"brand": row["brand"], "aliases": tuple(row["aliases"])}
            for name, row in DEFAULT_PRODUCT_ALIASES.items()
        }
        for name, definition in (product_aliases or {}).items():
            if isinstance(definition, Mapping):
                brand = str(definition.get("brand") or name.split()[0])
                values = definition.get("aliases") or ()
            else:
                brand = name.split()[0]
                values = definition
            aliases[str(name)] = {
                "brand": brand,
                "aliases": tuple(str(value) for value in values if str(value).strip()),
            }
        self.product_aliases = aliases
        self.max_keywords = max(1, int(max_keywords))
        self.max_clusters = max(1, int(max_clusters))
        self.representative_quote_limit = max(1, int(representative_quote_limit))
        self.max_features = max(20, int(max_features))
        self._product_patterns = {
            name: tuple(_alias_pattern(alias) for alias in definition["aliases"])
            for name, definition in aliases.items()
        }
        self._accessory_patterns = {
            name: tuple(_alias_pattern(alias) for alias in aliases)
            for name, aliases in ACCESSORY_ALIASES.items()
        }
        self._brand_patterns = {
            brand: tuple(_alias_pattern(alias) for alias in (brand, *BRAND_ALIASES.get(brand, ())))
            for brand in {definition["brand"] for definition in self.product_aliases.values()}
        }
        self._vader = self._load_vader()

    @staticmethod
    def _load_vader() -> Any | None:
        try:
            module = importlib.import_module("vaderSentiment.vaderSentiment")
            return module.SentimentIntensityAnalyzer()
        except (ImportError, LookupError, OSError):
            return None

    @property
    def sentiment_engine(self) -> str:
        return "vaderSentiment+zh-lexicon" if self._vader is not None else "builtin-lexicon"

    def analyze(
        self,
        threads: Sequence[Mapping[str, Any]],
        comments: Sequence[Mapping[str, Any]],
        collection_results: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
        keywords: Sequence[str] | str | None = None,
    ) -> dict[str, Any]:
        keyword_values = self._normalise_keywords(keywords)
        targets = {value: (_alias_pattern(value),) for value in keyword_values}
        thread_by_id: dict[str, dict[str, Any]] = {}
        for index, source in enumerate(threads):
            thread_id = str(source.get("id") or f"thread-{index + 1}")
            if thread_id in thread_by_id:
                continue
            row = {**source, "id": thread_id, "thread_id": thread_id, "kind": "post"}
            original = "\n".join(str(row.get(field) or "") for field in ("title", "body")).strip()
            clean = _clean_text(original)
            self._annotate(row, clean, original, targets)
            thread_by_id[thread_id] = row
        normalized_threads = list(thread_by_id.values())
        normalized_comments: list[dict[str, Any]] = []
        skipped_comments = 0
        duplicate_comments = 0
        seen_ids: set[str] = set()
        seen_texts: set[tuple[str, str, str]] = set()
        for index, source in enumerate(comments):
            row = dict(source)
            original = str(row.get("body") or "")
            body = _clean_text(original)
            if bool(row.get("is_deleted")) or body.casefold() in _DELETED_VALUES:
                skipped_comments += 1
                continue
            row["body"] = body
            row["id"] = str(row.get("id") or f"comment-{index + 1}")
            row["thread_id"] = str(row.get("thread_id") or "")
            identity = (row["thread_id"], str(row.get("author_key") or row["id"]), body.casefold())
            if row["id"] in seen_ids or identity in seen_texts:
                duplicate_comments += 1
                continue
            seen_ids.add(row["id"])
            seen_texts.add(identity)
            self._annotate(row, body, original, targets)
            normalized_comments.append(row)

        product_rows = self._product_metrics(
            normalized_threads, normalized_comments, thread_by_id
        )
        brand_rows = self._product_metrics(
            normalized_threads, normalized_comments, thread_by_id, "brands"
        )
        target_rows = self._product_metrics(
            normalized_threads, normalized_comments, thread_by_id, "targets"
        )
        sentiment = self._overall_sentiment(normalized_comments)
        keyword_rows, vector_state = self._keyword_analysis(normalized_comments)
        clusters = self._cluster_analysis(normalized_comments, vector_state)
        severity_cases = self._global_severity_cases(
            [*normalized_threads, *normalized_comments], thread_by_id
        )
        coverage = self._coverage(
            normalized_threads,
            normalized_comments,
            skipped_comments,
            duplicate_comments,
            comments,
            collection_results,
            keyword_values,
        )
        conclusions = self._conclusions(product_rows, sentiment, severity_cases, coverage)

        return {
            "schema_version": "2.0",
            "generated_at": datetime.now(UTC).isoformat(),
            "query_keywords": keyword_values,
            "summary": {
                "product_count": len(product_rows),
                "thread_count": len(normalized_threads),
                "analyzed_comment_count": len(normalized_comments),
                "high_severity_case_count": len(severity_cases),
                "average_sentiment": sentiment["average_sentiment"],
            },
            "products": product_rows,
            "brands": brand_rows,
            "targets": target_rows,
            "sentiment": sentiment,
            "keywords": keyword_rows,
            "clusters": clusters,
            "severity_cases": severity_cases,
            "coverage": coverage,
            "annotations": {
                "threads": {row["id"]: row["language"] for row in normalized_threads},
                "comments": {row["id"]: row["language"] for row in normalized_comments},
            },
            "conclusions": conclusions,
            "methodology": {
                "product_mentions": (
                    "基于可扩展车型别名字典的大小写不敏感精确边界匹配；"
                    "同一帖子或评论重复出现同一车型只记 1 次；"
                    "普通词 wagon/estate/avant/touring 不会单独作为车型。"
                ),
                "language_detection": "langdetect；置信度不足或文字过短时标为未识别。",
                "sentiment_engine": self.sentiment_engine,
                "sentiment_denominator": "负面占比和平均情感使用已评分的英文及中文评论。",
                "sentiment_thresholds": {
                    "positive": f"> {self.positive_threshold}",
                    "neutral": (
                        f"{self.negative_threshold} .. {self.positive_threshold}"
                    ),
                    "negative": f"< {self.negative_threshold}",
                },
                "high_severity_rule": "命中安全事件词组后进行局部否定筛查，供人工复核。",
                "tfidf": (
                    "优先 sklearn TfidfVectorizer；不可用时使用内置平滑 IDF。"
                ),
                "clustering": (
                    "优先 sklearn KMeans(random_state=42)；"
                    "不可用时使用确定性的稀疏向量 KMeans。"
                ),
                "limitations": [
                    "词典方法可能漏掉未收录车型、隐喻、拼写错误与代词指代。",
                    "情感按评论语气估计，同一句比较多款车时可能共享情感线索。",
                    "高严重度是自动筛查信号，需要回看代表性原文人工复核。",
                ],
            },
        }

    @staticmethod
    def _conclusions(
        products: Sequence[Mapping[str, Any]],
        sentiment: Mapping[str, Any],
        severity_cases: Sequence[Mapping[str, Any]],
        coverage: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        """Create concise, evidence-linked statements for the dashboard.

        These are deterministic summaries rather than generative claims: every
        sentence carries the counts used to produce it, so a UI can expose the
        evidence and avoid presenting model speculation as a finding.
        """
        conclusions: list[dict[str, Any]] = []
        if products:
            leading = products[0]
            conclusions.append(
                {
                    "type": "product",
                    "title": f"{leading['product']} 提及度最高",
                    "text": (
                        f"共出现 {leading['mention_count']} 次，覆盖 "
                        f"{leading['thread_count']} 个帖子。"
                    ),
                    "evidence": {
                        "product": leading["product"],
                        "mention_count": leading["mention_count"],
                        "thread_count": leading["thread_count"],
                    },
                }
            )
        label_names = {"positive": "正面", "neutral": "中性", "negative": "负面"}
        overall_label = str(sentiment.get("overall_label") or "neutral")
        if sentiment.get("analyzed_count"):
            conclusions.append(
                {
                    "type": "sentiment",
                    "title": f"整体情感偏{label_names.get(overall_label, '中性')}",
                    "text": (
                        f"平均情感分为 {sentiment.get('average_sentiment', 0)}，"
                        f"负面评论占比为 "
                        f"{_rounded(float((sentiment.get('ratios') or {}).get('negative', 0)) * 100, 1)}%。"
                    ),
                    "evidence": {
                        "average_sentiment": sentiment.get("average_sentiment", 0),
                        "negative_ratio": (sentiment.get("ratios") or {}).get("negative", 0),
                        "analyzed_count": sentiment.get("analyzed_count", 0),
                    },
                }
            )
        if severity_cases:
            conclusions.append(
                {
                    "type": "risk",
                    "title": f"发现 {len(severity_cases)} 条高严重度线索",
                    "text": "这些帖子或评论命中安全事件词组，可打开原文复核。",
                    "evidence": {"high_severity_case_count": len(severity_cases)},
                }
            )
        if coverage.get("truncated_thread_count") or coverage.get("unresolved_more_count"):
            conclusions.append(
                {
                    "type": "coverage",
                    "title": "数据覆盖存在截断",
                    "text": (
                        f"{coverage.get('truncated_thread_count', 0)} 个帖子触发采集上限，"
                        f"尚有 {coverage.get('unresolved_more_count', 0)} 个“更多评论”占位未展开。"
                    ),
                    "evidence": {
                        "truncated_thread_count": coverage.get("truncated_thread_count", 0),
                        "unresolved_more_count": coverage.get("unresolved_more_count", 0),
                    },
                }
            )
        return conclusions

    @staticmethod
    def _normalise_keywords(keywords: Sequence[str] | str | None) -> list[str]:
        if keywords is None:
            return []
        values = [keywords] if isinstance(keywords, str) else list(keywords)
        result: list[str] = []
        for value in values:
            keyword = _normalise_text(value)
            if keyword and keyword.casefold() not in {item.casefold() for item in result}:
                result.append(keyword)
        return result[:3]

    def _annotate(
        self, row: dict[str, Any], text: str, original: str,
        targets: Mapping[str, Sequence[re.Pattern[str]]],
    ) -> None:
        language = _language(text)
        row["original_body"] = original
        row["language"] = language
        row["sentiment"] = self._sentiment(text) if language in {"en", "zh"} else None
        row["severity_categories"] = self._severity_categories(text)
        row["high_severity"] = bool(row["severity_categories"])
        models = self._extract_entities(text, self._product_patterns)
        row["products"] = {**models, **self._extract_entities(text, self._accessory_patterns)}
        row["brands"] = {
            **self._extract_entities(text, self._brand_patterns),
            **{self.product_aliases[model]["brand"]: 1 for model in models},
        }
        row["targets"] = self._extract_entities(text, targets)
        if len(row["products"]) > 1:
            sentences = re.split(r"(?<=[.!?])\s+|[。！？]", text)
            patterns = self._product_patterns | self._accessory_patterns
            row["scoped_products"] = {
                product: self._entity_evidence(row, sentences, patterns[product])
                for product in row["products"]
            }

    def _entity_evidence(
        self, row: dict[str, Any], sentences: Sequence[str],
        patterns: Sequence[re.Pattern[str]],
    ) -> dict[str, Any]:
        context = " ".join(line for line in sentences if any(pattern.search(line) for pattern in patterns))
        categories = self._severity_categories(context)
        return {
            **row,
            "sentiment": self._sentiment(context) if row["sentiment"] is not None else None,
            "severity_categories": categories,
            "high_severity": bool(categories),
        }

    def _sentiment(self, text: str) -> float:
        fallback_score = self._fallback_sentiment(text)
        if self._vader is not None:
            try:
                vader_score = float(self._vader.polarity_scores(text)["compound"])
                # VADER is English-oriented.  Retain its score for Reddit's usual
                # English prose, while allowing the bundled Chinese lexicon to
                # supply a signal when Chinese text is present.
                if re.search(r"[\u4e00-\u9fff]", text) and abs(fallback_score) > abs(vader_score):
                    return fallback_score
                return _rounded(vader_score)
            except (KeyError, TypeError, ValueError):
                pass
        return fallback_score

    @staticmethod
    def _fallback_sentiment(text: str) -> float:
        lowered = text.lower()
        # Unlike the TF-IDF tokenizer, sentiment must retain stop words such as
        # "not", "without" and "没有" because they reverse nearby polarity.
        tokens = [match.group(0).lower() for match in _TOKEN_RE.finditer(lowered)]
        score = 0.0
        for index, token in enumerate(tokens):
            value = _POSITIVE_TERMS.get(token)
            direction = 1.0
            if value is None:
                value = _NEGATIVE_TERMS.get(token)
                direction = -1.0
            if value is None:
                continue
            window = tokens[max(0, index - 3):index]
            if any(previous in _NEGATORS for previous in window):
                direction *= -0.75
            score += direction * value

        # Chinese phrases and English multiword expressions do not always survive
        # tokenisation as a single token, so score phrase occurrences separately.
        for term, value in _POSITIVE_TERMS.items():
            if (
                (" " in term or any("\u4e00" <= char <= "\u9fff" for char in term))
                and term not in tokens
                and term in lowered
            ):
                score += value
        for term, value in _NEGATIVE_TERMS.items():
            if (
                (" " in term or any("\u4e00" <= char <= "\u9fff" for char in term))
                and term not in tokens
                and term in lowered
            ):
                score -= value
        # Squashing makes long comments comparable while preserving direction.
        return _rounded(math.tanh(score / 3.0))

    @staticmethod
    @lru_cache(maxsize=1)
    def _severity_patterns() -> dict[str, tuple[re.Pattern[str], ...]]:
        return {
            category: tuple(_alias_pattern(term) for term in terms)
            for category, terms in _SEVERITY_TERMS.items()
        }

    def _severity_categories(self, text: str) -> list[str]:
        def reported(pattern: re.Pattern[str]) -> bool:
            for match in pattern.finditer(text):
                leading = text[max(0, match.start() - 42):match.start()].lower()
                if not re.search(
                    r"(?:\b(?:no|never|not|without|didn't|hasn't|haven't)\b(?:[\w' -]+)?|"
                    r"(?:没有|从未|并未|未发生)[^。！？；，]{0,8})\s*$",
                    leading,
                ):
                    return True
            return False

        return [
            category
            for category, patterns in self._severity_patterns().items()
            if any(reported(pattern) for pattern in patterns)
        ]

    @staticmethod
    def _extract_entities(
        text: str, entity_patterns: Mapping[str, Sequence[re.Pattern[str]]]
    ) -> dict[str, int]:
        result: dict[str, int] = {}
        for name, patterns in entity_patterns.items():
            spans: set[tuple[int, int]] = set()
            for pattern in patterns:
                spans.update(match.span() for match in pattern.finditer(text))
            # If a long alias and a short alias overlap, they describe one mention.
            retained: list[tuple[int, int]] = []
            for span in sorted(spans, key=lambda item: (item[0], -(item[1] - item[0]))):
                if any(span[0] < other[1] and other[0] < span[1] for other in retained):
                    continue
                retained.append(span)
            if retained:
                result[name] = len(retained)
        return result

    def _product_metrics(
        self,
        threads: list[dict[str, Any]],
        comments: list[dict[str, Any]],
        thread_by_id: Mapping[str, Mapping[str, Any]],
        entity_field: str = "products",
    ) -> list[dict[str, Any]]:
        source: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "comment_mentions": 0,
                "post_mentions": 0,
                "posts": [],
                "comments": [],
                "thread_ids": set(),
                "subreddits": set(),
            }
        )
        for thread in threads:
            thread_id = str(thread.get("id") or "")
            for product in thread[entity_field]:
                source[product]["post_mentions"] += 1
                scoped = thread.get("scoped_products", {}) if entity_field == "products" else {}
                source[product]["posts"].append(scoped.get(product, thread))
                source[product]["thread_ids"].add(thread_id)
                if thread.get("subreddit"):
                    source[product]["subreddits"].add(str(thread["subreddit"]))

        for comment in comments:
            thread_id = str(comment.get("thread_id") or "")
            thread = thread_by_id.get(thread_id, {})
            for product in comment[entity_field]:
                source[product]["comment_mentions"] += 1
                scoped = comment.get("scoped_products", {}) if entity_field == "products" else {}
                source[product]["comments"].append(scoped.get(product, comment))
                source[product]["thread_ids"].add(thread_id)
                if thread.get("subreddit"):
                    source[product]["subreddits"].add(str(thread["subreddit"]))

        product_rows: list[dict[str, Any]] = []
        total_comments = len(comments)
        total_threads = len(threads)
        for product, data in source.items():
            related = data["comments"]
            sentiments = [row["sentiment"] for row in related if row["sentiment"] is not None]
            negative_count = sum(
                score < self.negative_threshold for score in sentiments
            )
            severe = self._global_severity_cases([*related, *data["posts"]], thread_by_id)
            thread_ids = {value for value in data["thread_ids"] if value}
            quotes = self._representative_quotes(related or data["posts"], thread_by_id)
            comment_mentions = int(data["comment_mentions"])
            post_mentions = int(data["post_mentions"])
            product_rows.append(
                {
                    "product": product,
                    "brand": self.product_aliases.get(product, {}).get("brand") or (
                        product if entity_field == "brands" else None
                    ),
                    "entity_type": (
                        "model" if product in self.product_aliases and entity_field == "products"
                        else "accessory" if entity_field == "products" else entity_field
                    ),
                    "mention_count": comment_mentions + post_mentions,
                    "comment_mention_count": comment_mentions,
                    "post_mention_count": post_mentions,
                    "mentioning_comment_count": len(related),
                    "sentiment_comment_count": len(sentiments),
                    "thread_count": len(thread_ids),
                    "average_sentiment": (
                        _rounded(sum(sentiments) / len(sentiments)) if sentiments else None
                    ),
                    "negative_ratio": (
                        _rounded(negative_count / len(sentiments)) if sentiments else None
                    ),
                    "negative_comment_count": negative_count,
                    "high_severity_count": len(severe),
                    "severity_cases": severe,
                    "representative_quotes": quotes,
                    "coverage": {
                        "comment_count": len(related),
                        "comment_share": (
                            _rounded(len(related) / total_comments) if total_comments else 0.0
                        ),
                        "thread_count": len(thread_ids),
                        "thread_share": (
                            _rounded(len(thread_ids) / total_threads) if total_threads else 0.0
                        ),
                        "subreddits": sorted(data["subreddits"]),
                        "date_range": self._date_range(related),
                    },
                }
            )
        return sorted(
            product_rows,
            key=lambda row: (
                -int(row["mention_count"]),
                -int(row["thread_count"]),
                str(row["product"]),
            ),
        )

    def _representative_quotes(
        self,
        comments: Sequence[Mapping[str, Any]],
        thread_by_id: Mapping[str, Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        ranked = sorted(
            comments,
            key=lambda row: (
                not bool(row.get("high_severity")),
                float(row.get("sentiment") or 0.0),
                -float(_safe_number(row.get("score")) or 0.0),
                str(row.get("id") or ""),
            ),
        )
        result: list[dict[str, Any]] = []
        seen_text: set[str] = set()
        for row in ranked:
            text = str(row.get("original_body") or "")
            signature = _clean_text(text).casefold()
            if not text or signature in seen_text:
                continue
            seen_text.add(signature)
            thread_id = str(row.get("thread_id") or "")
            thread = thread_by_id.get(thread_id, {})
            result.append(
                {
                    "comment_id": None if row.get("kind") == "post" else str(row.get("id") or ""),
                    "thread_id": thread_id,
                    "thread_title": _normalise_text(thread.get("title")),
                    "text": text[:600],
                    "sentiment": row.get("sentiment"),
                    "score": row.get("score"),
                    "permalink": row.get("permalink") or row.get("url"),
                    "high_severity": bool(row.get("high_severity")),
                    "severity_categories": list(row.get("severity_categories") or []),
                }
            )
            if len(result) >= self.representative_quote_limit:
                break
        return result

    def _overall_sentiment(self, comments: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        distribution = {"positive": 0, "neutral": 0, "negative": 0}
        scores: list[float] = []
        for row in comments:
            score = row["sentiment"]
            if score is None:
                continue
            scores.append(score)
            if score > self.positive_threshold:
                distribution["positive"] += 1
            elif score < self.negative_threshold:
                distribution["negative"] += 1
            else:
                distribution["neutral"] += 1
        total = len(scores)
        percentages = {
            name: _rounded(count / total) if total else 0.0
            for name, count in distribution.items()
        }
        average = _rounded(sum(scores) / total) if total else None
        overall = (
            "positive"
            if average is not None and average > self.positive_threshold
            else "negative"
            if average is not None and average < self.negative_threshold
            else "neutral"
        )
        return {
            "engine": self.sentiment_engine,
            "analyzed_count": total,
            "unscored_count": len(comments) - total,
            "average_sentiment": average,
            "overall_label": overall,
            "distribution": distribution,
            "ratios": percentages,
        }

    def _keyword_analysis(
        self, comments: Sequence[Mapping[str, Any]]
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        documents = [str(row["body"]) for row in comments]
        if not documents:
            return [], {"engine": "none", "terms": [], "vectors": []}
        try:
            feature_module = importlib.import_module("sklearn.feature_extraction.text")
            vectorizer = feature_module.TfidfVectorizer(
                tokenizer=_tokenize,
                preprocessor=None,
                token_pattern=None,
                lowercase=False,
                max_features=self.max_features,
                min_df=1,
                sublinear_tf=True,
            )
            matrix = vectorizer.fit_transform(documents)
            terms = [str(term) for term in vectorizer.get_feature_names_out()]
            scores = matrix.sum(axis=0).A1.tolist()
            document_frequency = (matrix > 0).sum(axis=0).A1.tolist()
            ranked = sorted(
                range(len(terms)), key=lambda index: (-scores[index], terms[index])
            )[: self.max_keywords]
            rows = [
                {
                    "term": terms[index],
                    "score": _rounded(float(scores[index])),
                    "document_count": int(document_frequency[index]),
                }
                for index in ranked
            ]
            return rows, {
                "engine": "sklearn",
                "terms": terms,
                "vectors": matrix,
                "vectorizer": vectorizer,
            }
        except (ImportError, ValueError, AttributeError):
            rows, terms, vectors = self._fallback_tfidf(documents)
            return rows, {
                "engine": "builtin-tfidf",
                "terms": terms,
                "vectors": vectors,
            }

    def _fallback_tfidf(
        self, documents: Sequence[str]
    ) -> tuple[list[dict[str, Any]], list[str], list[dict[int, float]]]:
        tokenized = [_tokenize(document) for document in documents]
        document_frequency = Counter(
            token for tokens in tokenized for token in set(tokens)
        )
        global_frequency = Counter(token for tokens in tokenized for token in tokens)
        vocabulary = sorted(
            document_frequency,
            key=lambda term: (-global_frequency[term], term),
        )[: self.max_features]
        term_index = {term: index for index, term in enumerate(vocabulary)}
        vectors: list[dict[int, float]] = []
        score_sums = [0.0] * len(vocabulary)
        for tokens in tokenized:
            counts = Counter(token for token in tokens if token in term_index)
            vector: dict[int, float] = {}
            if counts:
                for term, count in counts.items():
                    index = term_index[term]
                    tf = 1.0 + math.log(count)
                    idf = math.log((1 + len(documents)) / (1 + document_frequency[term])) + 1.0
                    vector[index] = tf * idf
                norm = math.sqrt(sum(value * value for value in vector.values())) or 1.0
                for index in list(vector):
                    vector[index] /= norm
                    score_sums[index] += vector[index]
            vectors.append(vector)
        ranked = sorted(
            range(len(vocabulary)),
            key=lambda index: (-score_sums[index], vocabulary[index]),
        )[: self.max_keywords]
        rows = [
            {
                "term": vocabulary[index],
                "score": _rounded(score_sums[index]),
                "document_count": int(document_frequency[vocabulary[index]]),
            }
            for index in ranked
        ]
        return rows, vocabulary, vectors

    def _cluster_analysis(
        self,
        comments: Sequence[Mapping[str, Any]],
        vector_state: Mapping[str, Any],
    ) -> dict[str, Any]:
        count = len(comments)
        if count == 0 or not vector_state.get("terms"):
            return {"engine": "none", "cluster_count": 0, "items": []}
        cluster_count = min(
            self.max_clusters,
            count,
            max(1, int(round(math.sqrt(count / 2)))) if count > 1 else 1,
        )
        if vector_state.get("engine") == "sklearn":
            try:
                return self._sklearn_clusters(comments, vector_state, cluster_count)
            except (ImportError, ValueError, AttributeError, TypeError):
                # Convert the scipy sparse rows to dictionaries before the safe
                # built-in implementation. This branch also handles a partial or
                # incompatible sklearn installation.
                matrix = vector_state["vectors"]
                vectors = [
                    {int(index): float(value) for index, value in zip(row.indices, row.data)}
                    for row in matrix
                ]
                return self._builtin_clusters(
                    comments, list(vector_state["terms"]), vectors, cluster_count
                )
        return self._builtin_clusters(
            comments,
            list(vector_state.get("terms") or []),
            list(vector_state.get("vectors") or []),
            cluster_count,
        )

    def _sklearn_clusters(
        self,
        comments: Sequence[Mapping[str, Any]],
        vector_state: Mapping[str, Any],
        cluster_count: int,
    ) -> dict[str, Any]:
        cluster_module = importlib.import_module("sklearn.cluster")
        model = cluster_module.KMeans(
            n_clusters=cluster_count,
            random_state=42,
            n_init=10,
        )
        matrix = vector_state["vectors"]
        labels = model.fit_predict(matrix).tolist()
        centers = model.cluster_centers_
        terms = list(vector_state["terms"])
        items = self._format_clusters(
            comments,
            terms,
            labels,
            [list(map(float, center)) for center in centers],
            lambda row_index, center: self._sparse_distance(matrix[row_index], center),
        )
        return {
            "engine": "sklearn-kmeans",
            "cluster_count": len(items),
            "items": items,
        }

    @staticmethod
    def _sparse_distance(row: Any, center: Sequence[float]) -> float:
        center_norm = sum(value * value for value in center)
        row_norm = float(row.multiply(row).sum())
        dot = float(row.dot(center)[0])
        return math.sqrt(max(0.0, row_norm + center_norm - 2.0 * dot))

    def _builtin_clusters(
        self,
        comments: Sequence[Mapping[str, Any]],
        terms: list[str],
        vectors: list[dict[int, float]],
        cluster_count: int,
    ) -> dict[str, Any]:
        if not vectors:
            return {"engine": "builtin-kmeans", "cluster_count": 0, "items": []}
        centroid_indexes = [
            max(range(len(vectors)), key=lambda index: (self._norm(vectors[index]), -index))
        ]
        while len(centroid_indexes) < cluster_count:
            candidate = max(
                (index for index in range(len(vectors)) if index not in centroid_indexes),
                key=lambda index: (
                    min(
                        self._dict_distance(vectors[index], vectors[chosen])
                        for chosen in centroid_indexes
                    ),
                    -index,
                ),
            )
            centroid_indexes.append(candidate)
        centers = [dict(vectors[index]) for index in centroid_indexes]
        labels = [0] * len(vectors)
        for _ in range(12):
            new_labels = [
                min(
                    range(len(centers)),
                    key=lambda center_index: (
                        self._dict_distance(vector, centers[center_index]), center_index
                    ),
                )
                for vector in vectors
            ]
            new_centers: list[dict[int, float]] = []
            for center_index in range(len(centers)):
                members = [
                    vectors[index]
                    for index, label in enumerate(new_labels)
                    if label == center_index
                ]
                new_centers.append(
                    self._mean_vector(members) if members else centers[center_index]
                )
            if new_labels == labels and new_centers == centers:
                labels = new_labels
                centers = new_centers
                break
            labels, centers = new_labels, new_centers

        dense_centers = [
            [center.get(index, 0.0) for index in range(len(terms))]
            for center in centers
        ]
        items = self._format_clusters(
            comments,
            terms,
            labels,
            dense_centers,
            lambda row_index, center: self._dict_dense_distance(
                vectors[row_index], center
            ),
        )
        return {
            "engine": "builtin-kmeans",
            "cluster_count": len(items),
            "items": items,
        }

    def _format_clusters(
        self,
        comments: Sequence[Mapping[str, Any]],
        terms: Sequence[str],
        labels: Sequence[int],
        centers: Sequence[Sequence[float]],
        distance: Any,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        total = len(comments)
        for cluster_index, center in enumerate(centers):
            members = [index for index, label in enumerate(labels) if label == cluster_index]
            if not members:
                continue
            top_indexes = sorted(
                range(len(terms)), key=lambda index: (-center[index], terms[index])
            )
            top_terms = [
                {"term": terms[index], "weight": _rounded(float(center[index]))}
                for index in top_indexes
                if center[index] > 0
            ][:8]
            representatives = sorted(
                members,
                key=lambda index: (distance(index, center), str(comments[index].get("id"))),
            )[:2]
            sentiments = [
                comments[index]["sentiment"] for index in members
                if comments[index]["sentiment"] is not None
            ]
            items.append(
                {
                    "cluster_id": cluster_index,
                    "label": " / ".join(row["term"] for row in top_terms[:3]) or "其他",
                    "size": len(members),
                    "share": _rounded(len(members) / total) if total else 0.0,
                    "average_sentiment": _rounded(sum(sentiments) / len(sentiments)) if sentiments else None,
                    "top_terms": top_terms,
                    "representative_comments": [
                        {
                            "comment_id": str(comments[index].get("id") or ""),
                            "thread_id": str(comments[index].get("thread_id") or ""),
                            "text": comments[index]["original_body"][:600],
                            "sentiment": comments[index]["sentiment"],
                            "permalink": comments[index].get("permalink"),
                        }
                        for index in representatives
                    ],
                }
            )
        return sorted(items, key=lambda row: (-int(row["size"]), int(row["cluster_id"])))

    @staticmethod
    def _norm(vector: Mapping[int, float]) -> float:
        return math.sqrt(sum(value * value for value in vector.values()))

    @staticmethod
    def _dict_distance(
        left: Mapping[int, float], right: Mapping[int, float]
    ) -> float:
        keys = set(left) | set(right)
        return math.sqrt(sum((left.get(key, 0.0) - right.get(key, 0.0)) ** 2 for key in keys))

    @staticmethod
    def _dict_dense_distance(
        left: Mapping[int, float], right: Sequence[float]
    ) -> float:
        right_norm = sum(value * value for value in right)
        left_norm = sum(value * value for value in left.values())
        dot = sum(value * right[index] for index, value in left.items())
        return math.sqrt(max(0.0, left_norm + right_norm - 2.0 * dot))

    @staticmethod
    def _mean_vector(vectors: Sequence[Mapping[int, float]]) -> dict[int, float]:
        if not vectors:
            return {}
        sums: dict[int, float] = defaultdict(float)
        for vector in vectors:
            for index, value in vector.items():
                sums[index] += value
        return {index: value / len(vectors) for index, value in sums.items()}

    def _global_severity_cases(
        self,
        comments: Sequence[Mapping[str, Any]],
        thread_by_id: Mapping[str, Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        deduplicated: dict[tuple[Any, ...], Mapping[str, Any]] = {}
        for row in comments:
            if not row.get("high_severity"):
                continue
            key = self._severity_case_key(row)
            existing = deduplicated.get(key)
            if existing is None or float(row.get("sentiment") or 0.0) < float(
                existing.get("sentiment") or 0.0
            ):
                deduplicated[key] = row
        cases = list(deduplicated.values())
        cases.sort(
            key=lambda row: (
                float(row.get("sentiment") or 0.0),
                -float(_safe_number(row.get("score")) or 0.0),
                str(row.get("id") or ""),
            )
        )
        result: list[dict[str, Any]] = []
        for row in cases:
            thread_id = str(row.get("thread_id") or "")
            thread = thread_by_id.get(thread_id, {})
            result.append(
                {
                    "comment_id": None if row.get("kind") == "post" else str(row.get("id") or ""),
                    "thread_id": thread_id,
                    "thread_title": _normalise_text(thread.get("title")),
                    "products": sorted(row.get("products") or {}),
                    "sentiment": row.get("sentiment"),
                    "severity_categories": list(row.get("severity_categories") or []),
                    "text": str(row.get("original_body") or "")[:1000],
                    "permalink": row.get("permalink") or row.get("url"),
                    "score": row.get("score"),
                }
            )
        return result

    @staticmethod
    def _severity_case_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
        # Multiple replies by the same pseudonymous author about the same risk in
        # one thread represent one review case. Anonymous/deleted authors retain
        # the comment id so unrelated reports are not collapsed together.
        author_or_comment = row.get("author_key") or row.get("id")
        return (
            str(row.get("thread_id") or ""),
            str(author_or_comment or ""),
            tuple(sorted(str(item) for item in row.get("severity_categories") or [])),
            tuple(sorted(str(item) for item in (row.get("products") or {}))),
        )

    @staticmethod
    def _date_range(rows: Iterable[Mapping[str, Any]]) -> dict[str, str | None]:
        timestamps = [
            number
            for row in rows
            if (number := _safe_number(row.get("created_utc"))) is not None
        ]
        return {
            "start": _iso_timestamp(min(timestamps)) if timestamps else None,
            "end": _iso_timestamp(max(timestamps)) if timestamps else None,
        }

    def _coverage(
        self,
        threads: Sequence[Mapping[str, Any]],
        comments: Sequence[Mapping[str, Any]],
        skipped_comments: int,
        duplicate_comments: int,
        received_comments: Sequence[Mapping[str, Any]],
        collection_results: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None,
        keywords: Sequence[str],
    ) -> dict[str, Any]:
        if collection_results is None:
            results = list(threads)
        elif isinstance(collection_results, Mapping):
            items = collection_results.get("items")
            results = list(items) if isinstance(items, Sequence) and not isinstance(items, (str, bytes)) else [collection_results]
        else:
            results = list(collection_results)

        reported_by_thread = {
            str(row["id"]): int(number)
            for row in threads
            if (number := _safe_number(row.get("reported_comment_count"))) is not None
            and number >= 0
        }
        reported = sum(reported_by_thread.values())
        actual = sum(str(row.get("thread_id")) in reported_by_thread for row in received_comments)
        estimated_ratio = (
            _rounded(min(1.0, actual / reported)) if reported > 0 else None
        )
        truncated_ids = {
            str(row.get("thread_id") or row.get("id") or "")
            for row in results
            if bool(row.get("truncated"))
        }
        incomplete_ids = truncated_ids | {
            str(row.get("thread_id") or row.get("id") or "")
            for row in results
            if row.get("unresolved_more_count") or row.get("warnings") or row.get("warnings_json")
        }
        unresolved_more = sum(
            int(number or 0)
            for row in results
            if (number := _safe_number(row.get("unresolved_more_count"))) is not None
        )
        warnings: list[str] = []
        for row in results:
            value = row.get("warnings")
            if value is None and row.get("warnings_json"):
                try:
                    value = json.loads(str(row["warnings_json"]))
                except (TypeError, ValueError, json.JSONDecodeError):
                    value = [str(row["warnings_json"])]
            if isinstance(value, str):
                value = [value]
            for warning in value or []:
                text = _normalise_text(warning)
                if text and text not in warnings:
                    warnings.append(text)
        subreddit_counts = Counter(
            str(row["subreddit"])
            for row in threads
            if row.get("subreddit")
        )
        source_counts = Counter(
            str(row.get("source") or "reddit_oauth_praw") for row in threads
        )
        return {
            "query_keywords": list(keywords),
            "thread_count": len(threads),
            "comment_count_received": len(received_comments),
            "analyzed_comment_count": len(comments),
            "skipped_comment_count": skipped_comments,
            "duplicate_comment_count": duplicate_comments,
            "sentiment_comment_count": sum(row["sentiment"] is not None for row in comments),
            "languages": [
                {"name": name, "comment_count": count}
                for name, count in Counter(row["language"] for row in comments).most_common()
            ],
            "subreddits": [
                {"name": name, "thread_count": count}
                for name, count in sorted(
                    subreddit_counts.items(), key=lambda item: (-item[1], item[0])
                )
            ],
            "sources": [
                {"name": name, "thread_count": count}
                for name, count in sorted(
                    source_counts.items(), key=lambda item: (-item[1], item[0])
                )
            ],
            "date_range": self._date_range([*threads, *comments]),
            "reported_comment_count": reported if reported_by_thread else None,
            "reported_thread_count": len(reported_by_thread),
            "estimated_comment_coverage_ratio": estimated_ratio,
            "truncated_thread_count": len(truncated_ids),
            "complete_thread_count": max(0, len(threads) - len(incomplete_ids)),
            "unresolved_more_count": unresolved_more,
            "collection_warnings": warnings,
            "coverage_note": (
                "采集覆盖率为已保存评论数 / 有报告总量的帖子的 Reddit 评论数；"
                "删除、折叠、限流和采集时间差会造成偏差。"
            ),
        }


__all__ = ["AutomotiveAnalyzer", "DEFAULT_PRODUCT_ALIASES"]
