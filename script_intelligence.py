"""
script_intelligence.py - Fast Contextual Documentary Script Intelligence Engine
Analyzes the complete script (not isolated sentences) to extract:
- Timeline continuity, historical periods, locations, people, objects, and entities
- Structured SceneSpec metadata (visual_intent, subject, period, environment, mood, camera_angle, shot_type, duration)
- Epistemic claim classification (fact, disputed_theory, speculation, unknown) without inventing evidence
- Contextual multi-query search strings for high-precision visual discovery
- Viewer-retention pacing & shot-variety progression
"""

import re
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field

EpistemicTag = Literal["fact", "disputed_theory", "speculation", "unknown"]
ShotType = Literal[
    "establishing",
    "medium_context",
    "close_up_detail",
    "archival_document",
    "map_timeline",
    "dramatic_reveal",
]
RetentionBeat = Literal["hook", "context", "escalation", "evidence", "twist", "payoff"]


class SceneSpec(BaseModel):
    no: str
    text: str
    visual_intent: str
    subject: str
    historical_period: str = "Timeless / Undated"
    environment: str = "Documentary Scene"
    mood: str = "Intriguing & Cinematic"
    camera_angle: str = "Eye-Level Medium"
    shot_type: ShotType = "medium_context"
    epistemic_tag: EpistemicTag = "unknown"
    epistemic_reason: str = ""
    retention_beat: RetentionBeat = "context"
    timeline_label: str = ""
    entities: List[str] = Field(default_factory=list)
    search_queries: List[str] = Field(default_factory=list)
    duration: float = 4.0


class DocumentaryPlan(BaseModel):
    topic: str
    era_summary: str = "Historical / Documentary"
    locations: List[str] = Field(default_factory=list)
    key_entities: List[str] = Field(default_factory=list)
    narrative_arc: str = "Hook -> Historical Context -> Investigation -> Climax"
    scenes: List[SceneSpec] = Field(default_factory=list)


_PERIOD_PATTERNS = [
    (r"\b(\d{1,2},?\d{3})\s*(?:years?\s+ago|bce|bc)\b", "Ancient Era ({m})"),
    (r"\b(\d{3,4})\s*(?:bce|bc|ce|ad)\b", "Historical Era ({m})"),
    (r"\b(1[0-9]{3}|20[0-2][0-9])\b", "Year {m}"),
    (r"\b(ancient|antiquity|bronze age|stone age|vedic|sumerian|pharaoh|dynasty|medieval|प्राचीन|सदियों|इतिहास)\b", "Ancient / Historical Era"),
    (r"\b(cold war|world war|19th century|20th century|soviet)\b", "Modern History (19th–20th Century)"),
    (r"\b(james webb|quantum|future|ai|autonomous|satellite|modern|आधुनिक|सैटेलाइट)\b", "Modern / Contemporary Science"),
]

_ENVIRONMENT_KEYWORDS = [
    (["pyramid", "desert", "sand", "sphinx", "egypt", "रेगिस्तान"], "Sun-baked desert monumental landscape"),
    (["ocean", "sea", "underwater", "submerged", "dwarka", "seabed", "समुद्र", "नदी"], "Deep underwater ocean & coastal ruins"),
    (["space", "galaxy", "black hole", "nebula", "cosmos", "star", "अंतरिक्ष", "ग्रह"], "Deep space cosmic void & astronomical phenomena"),
    (["mountain", "snow", "ural", "forest", "alpine", "पहाड़", "जंगल"], "Dramatic mountain & wilderness terrain"),
    (["chamber", "tomb", "vault", "underground", "subterranean", "tunnel", "तहखाना", "कमरा"], "Subterranean stone chamber & shadowed vault"),
    (["temple", "ruins", "monument", "megalith", "fort", "castle", "मंदिर", "किला", "महल"], "Ancient stone temple & weathered megalithic ruins"),
    (["manuscript", "tablet", "file", "record", "classified", "document", "पांडुलिपि", "दस्तावेज"], "Archival library, weathered manuscripts & sealed dossiers"),
    (["lab", "radar", "lidar", "telescope", "technology", "server", "विज्ञान", "तकनीक"], "Scientific research observatory & scanning laboratory"),
    (["war", "battle", "soldiers", "military", "army", "invaded", "surrendered", "bomb", "atomic", "युद्ध", "सैनिक"], "Historical warfare, cities & documentary archives"),
]

_MOOD_RULES = [
    (["terrifying", "nightmare", "panic", "cursed", "horror", "dead", "fear", "भयानक", "मौत"], "Dark, Tense & Foreboding"),
    (["secret", "classified", "forbidden", "sealed", "hidden", "mystery", "रहस्य", "गुप्त", "सीलबंद"], "Mysterious & Investigative Noir"),
    (["shocking", "impossible", "lie", "backwards", "broke", "चौंकाने", "असंभव"], "High-Impact Pattern Interrupt"),
    (["cosmic", "universe", "infinite", "breathtaking", "wonder", "अंतरिक्ष"], "Awe-Inspiring & Vast"),
    (["war", "battle", "cataclysm", "flood", "collapse", "युद्ध"], "Epic & Dramatic"),
]

_SPECULATION_MARKERS = [
    "what if", "could ", "might ", "perhaps", "hypothesis", "theory", "legend",
    "myth", "believe", "speculate", "aliens", "extraterrestrial", "another dimension",
    "wireless power", "क्या सचमुच", "शायद", "मान्यता", "दावा", "हो सकता है", "का मानना है",
]

_DISPUTED_MARKERS = [
    "controversial", "debate", "disputed", "dismiss", "refuse to tell", "mathematically impossible",
    "official explanation", "mainstream historians", "cannot explain", "unexplained",
    "मतभेद", "विसंगति", "रहस्यमयी", "चुनौती",
]

_FACT_MARKERS = [
    "in 19", "in 20", "in 18", "unearthed", "discovered", "recorded", "measured",
    "documented", "university", "nasa", "telescope", "built", "located", "साल 19",
    "खोजा", "दर्ज है", "वैज्ञानिकों ने", "पुरातत्वविदों",
]

_SHOT_SEQUENCE: List[tuple[ShotType, str]] = [
    ("dramatic_reveal", "Sweeping Wide Aerial Push-In"),
    ("establishing", "Wide Establishing Pan"),
    ("medium_context", "Eye-Level Documentary Medium Shot"),
    ("close_up_detail", "Macro Close-Up Texture Detail"),
    ("archival_document", "Overhead Archival / Artifact Frame"),
    ("map_timeline", "Top-Down Spatial / Timeline Graphic"),
]


def _trigger_hit(trigger: str, text_lower: str) -> bool:
    """Whole-word match for ASCII triggers so 'star' does not match 'started'."""
    if trigger.isascii():
        return bool(re.search(r"\b" + re.escape(trigger) + r"\b", text_lower))
    return trigger in text_lower


def _classify_epistemic(text: str) -> tuple[EpistemicTag, str]:
    low = text.lower()
    if any(_trigger_hit(m.strip(), low) for m in _SPECULATION_MARKERS) or "?" in text:
        if any(_trigger_hit(m.strip(), low) for m in _DISPUTED_MARKERS):
            return "disputed_theory", "Presents a contested hypothesis or alternative interpretation."
        return "speculation", "Frames a hypothetical question or speculative claim."
    if any(_trigger_hit(m.strip(), low) for m in _DISPUTED_MARKERS):
        return "disputed_theory", "Highlights disagreement between mainstream consensus and anomalies."
    if any(_trigger_hit(m.strip(), low) for m in _FACT_MARKERS) or re.search(r"\b(1[0-9]{3}|20[0-2][0-9])\b", text):
        return "fact", "References a dated historical record, site, or empirical observation."
    return "unknown", "Narrative transition or unverified general statement."


def _detect_period(text: str) -> tuple[str, str]:
    """Returns (historical_period, timeline_label)."""
    for pat, template in _PERIOD_PATTERNS:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            val = m.group(1) if m.lastindex else m.group(0)
            label = ""
            if re.search(r"\d", val):
                label = val.upper()
            return template.format(m=val), label
    return "", ""


def _detect_environment(text: str, fallback: str) -> str:
    low = text.lower()
    for triggers, desc in _ENVIRONMENT_KEYWORDS:
        if any(_trigger_hit(t, low) for t in triggers):
            return desc
    return fallback


def _detect_mood(text: str, is_hook: bool = False) -> str:
    low = text.lower()
    for triggers, mood in _MOOD_RULES:
        if any(_trigger_hit(t, low) for t in triggers):
            return mood
    return "High-Tension Curiosity Hook" if is_hook else "Cinematic Documentary Intrigue"


def _extract_entities(text: str) -> List[str]:
    # Extract capitalized multi-word proper nouns (ignoring sentence-initial common words) and years
    candidates = re.findall(r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){0,2})\b", text)
    stop_caps = {"The", "And", "But", "For", "What", "When", "Why", "How", "Modern", "Even", "Today", "Some", "Every", "Wait", "Stop"}
    entities: List[str] = []
    for c in candidates:
        if c.split()[0] not in stop_caps and c not in entities:
            entities.append(c)
    for yr in re.findall(r"\b(1[0-9]{3}|20[0-2][0-9])\b", text):
        if yr not in entities:
            entities.append(yr)
    return entities[:6]


def _pick_retention_beat(idx: int, total: int) -> RetentionBeat:
    if idx == 0:
        return "hook"
    if total <= 3:
        return "payoff" if idx == total - 1 else "context"
    ratio = idx / max(1, total - 1)
    if ratio < 0.25:
        return "context"
    if ratio < 0.55:
        return "evidence"
    if ratio < 0.80:
        return "escalation"
    if idx == total - 1:
        return "payoff"
    return "twist"


def _build_contextual_queries(
    topic: str,
    subject: str,
    environment: str,
    period: str,
    entities: List[str],
    translated_text: str,
) -> List[str]:
    """Builds 3 contextual multi-word queries (never isolated single-word queries)."""
    queries: List[str] = []
    clean_topic = re.sub(r"[^a-zA-Z0-9\s-]", " ", topic or "").strip()
    clean_subj = re.sub(r"[^a-zA-Z0-9\s-]", " ", subject or "").strip()

    if clean_topic and clean_subj and clean_subj.lower() not in clean_topic.lower():
        queries.append(f"{clean_topic} {clean_subj}".strip()[:80])

    # Entity-anchored query
    en_entities = [e for e in entities if re.match(r"^[A-Za-z0-9\s-]+$", e)]
    if en_entities:
        q_ent = f"{clean_topic} {' '.join(en_entities[:2])}".strip()
        if q_ent and q_ent not in queries:
            queries.append(q_ent[:80])

    # Environment + period contextual query
    env_words = [w for w in re.findall(r"[a-zA-Z]{4,}", environment.lower()) if w not in {"scene", "with", "from"}][:3]
    if clean_topic and env_words:
        q_env = f"{clean_topic} {' '.join(env_words)} documentary".strip()
        if q_env not in queries:
            queries.append(q_env[:80])

    # Fallback from translated text substantive nouns
    if len(queries) < 2 and translated_text:
        words = [
            w for w in re.findall(r"[a-zA-Z]{4,}", translated_text.lower())
            if w not in {"that", "this", "with", "from", "were", "have", "they", "their", "about", "what", "when", "which"}
        ]
        if words:
            q_txt = f"{clean_topic} {' '.join(words[:3])}".strip()
            if q_txt and q_txt not in queries:
                queries.append(q_txt[:80])

    if not queries and clean_topic:
        queries.append(f"{clean_topic} historical documentary")

    return queries[:3]


def analyze_documentary_script(
    raw_chunks: List[str],
    topic: str = "",
    durations: Optional[List[float]] = None,
    translate_fn=None,
) -> DocumentaryPlan:
    """
    Analyzes the complete documentary script holistically so every scene inherits
    historical period, locations, and entities from the wider narrative.
    """
    full_text = "\n".join(raw_chunks)
    global_period, _ = _detect_period(full_text)
    if not global_period:
        global_period = "Historical / Documentary Context"

    global_entities = _extract_entities(full_text)
    global_env = _detect_environment(full_text, f"{topic} historical documentary setting".strip())

    running_period = global_period
    running_env = global_env
    locations: List[str] = []

    scene_specs: List[SceneSpec] = []
    total = len(raw_chunks)

    for idx, chunk in enumerate(raw_chunks):
        sc_no = str(idx + 1).zfill(2)
        translated = translate_fn(chunk) if translate_fn else chunk

        # Update running context when a scene introduces a specific period/environment
        local_period, timeline_lbl = _detect_period(f"{chunk} {translated}")
        if local_period:
            running_period = local_period
        local_env = _detect_environment(f"{chunk} {translated}", "")
        if local_env:
            running_env = local_env
            if local_env not in locations:
                locations.append(local_env)

        entities = _extract_entities(f"{chunk} {translated}")
        epistemic_tag, epistemic_reason = _classify_epistemic(chunk)
        beat = _pick_retention_beat(idx, total)

        # Shot progression for visual variety (viewer retention)
        if idx == 0:
            shot_type, camera_angle = _SHOT_SEQUENCE[0]
        elif timeline_lbl or "map" in translated.lower() or "located" in translated.lower():
            shot_type, camera_angle = "map_timeline", "Top-Down Animated Map / Timeline Graphic"
        elif epistemic_tag == "fact" and any(w in translated.lower() for w in ["record", "file", "tablet", "manuscript", "report", "inscription"]):
            shot_type, camera_angle = "archival_document", "Overhead Archival Document Highlight"
        else:
            shot_type, camera_angle = _SHOT_SEQUENCE[1 + (idx % (len(_SHOT_SEQUENCE) - 1))]

        subject_words = [
            w for w in re.findall(r"[a-zA-Z0-9-]{4,}", translated)
            if w.lower() not in {"that", "this", "with", "from", "were", "have", "they", "their", "about", "what", "which", "could", "would", "there"}
        ]
        subject = " ".join(subject_words[:4]) if subject_words else (topic or "Documentary Subject")
        mood = _detect_mood(f"{chunk} {translated}", is_hook=(idx == 0))

        queries = _build_contextual_queries(
            topic=topic or subject,
            subject=subject,
            environment=running_env,
            period=running_period,
            entities=entities or global_entities,
            translated_text=translated,
        )

        visual_intent = (
            f"{shot_type.replace('_', ' ').title()} showing {subject} in {running_env} "
            f"({running_period}, mood: {mood})"
        )

        dur = durations[idx] if (durations and idx < len(durations)) else 4.0

        scene_specs.append(
            SceneSpec(
                no=sc_no,
                text=chunk,
                visual_intent=visual_intent,
                subject=subject,
                historical_period=running_period,
                environment=running_env,
                mood=mood,
                camera_angle=camera_angle,
                shot_type=shot_type,
                epistemic_tag=epistemic_tag,
                epistemic_reason=epistemic_reason,
                retention_beat=beat,
                timeline_label=timeline_lbl,
                entities=entities,
                search_queries=queries,
                duration=dur,
            )
        )

    return DocumentaryPlan(
        topic=topic or (global_entities[0] if global_entities else "Documentary Investigation"),
        era_summary=global_period,
        locations=locations[:6],
        key_entities=global_entities[:10],
        scenes=scene_specs,
    )
