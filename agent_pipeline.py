"""
agent_pipeline.py - Step 0 Viral Hook Strategist & Per-Step Expert Agent Pipeline
Lightweight, Cloud-safe (zero PyTorch/OpenCLIP/Ollama) expert agents that review,
self-critique, and auto-upgrade every stage of documentary video production:

- Step 0: ViralHookAgent (finds/creates a script-grounded cold-open viral hook)
- Step 1: ScriptDirectorAgent (splits bloated lines, locks hook, balances shot variety)
- Step 2: VisualCuratorAgent (self-retries weak match scores with contextual fallback queries)
- Step 3/4: QualitySelfRepairAgent (repairs fallback slides & duplicate visuals BEFORE FFmpeg encode)
"""

import re
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests


_WEAK_OPENING_PATTERNS = (
    r"^(?:hello|hi|hey)\b",
    r"^welcome\b",
    r"^today[\s,]+(?:i am|i'm|we are|we'll|we will)\s+(?:going to\s+)?(?:talk|discuss|share|tell)",
    r"^in this video\b",
    r"^namaste\b",
    r"^namaskar\b",
    r"^dosto\b",
    r"^aaj\s+(?:hum|main|aapan|apan)\b",
    r"^नमस्कार",
    r"^नमस्ते",
    r"^हॅलो",
    r"^आज\s+(?:आपण|हम|मैं)",
    r"^या\s+व्हिडिओ",
    r"^इस\s+वीडियो",
)

_GREETING_ONLY_PATTERNS = (
    r"^(?:hello|hi|hey)\s*(?:everyone|guys|friends|all|viewers|dosto)?[!.\s]*$",
    r"^(?:welcome\s+(?:back|to my channel|everyone))[!.\s]*$",
    r"^(?:namaste|namaskar)\s*(?:friends|dosto|mitrano)?[!।.\s]*$",
    r"^(?:नमस्कार|नमस्ते)\s*(?:मित्रांनो|दोस्तों)?[!।.\s]*$",
)

_STRONG_HOOK_SIGNALS = (
    "?",
    "what if",
    "secret",
    "hidden",
    "never told",
    "truth",
    "impossible",
    "deadliest",
    "shocking",
    "mystery",
    "banned",
    "classified",
    "एक रहस्य",
    "चौंकाने",
    "धक्कादायक",
    "काय होईल जर",
    "क्या सचमुच",
)


class ViralHookAgent:
    """
    Step 0 Expert Strategist:
    Analyzes the opening of the user's script. If it opens with a weak greeting or flat intro,
    extracts real facts/dates/entities from the user's OWN script (zero invented evidence)
    and creates a high-retention 3-5 second cold-open Viral Hook at the very start.
    """

    @staticmethod
    def is_greeting_only(line: str) -> bool:
        low = (line or "").strip().lower()
        if not low:
            return True
        if len(low.split()) <= 5 and any(re.match(p, low) for p in _GREETING_ONLY_PATTERNS):
            return True
        return False

    @staticmethod
    def is_weak_opening(first_line: str) -> bool:
        clean = (first_line or "").strip()
        if not clean:
            return True
        low = clean.lower()
        if any(re.search(p, low) for p in _WEAK_OPENING_PATTERNS):
            return True
        if len(clean.split()) < 6 and not any(sig in low for sig in _STRONG_HOOK_SIGNALS):
            return True
        return False

    @staticmethod
    def _detect_script_language(script_text: str, preferred_language: str = "") -> str:
        devanagari_chars = sum(1 for c in (script_text or "") if "\u0900" <= c <= "\u097f")
        if devanagari_chars >= 6:
            low_pref = (preferred_language or "").lower()
            marathi_markers = ("आहे", "आहेत", "होते", "म्हणजे", "आपण", "मित्रांनो", "झाले", "त्यामुळे", "काय", "कसे")
            if "marathi" in low_pref or "mr-in" in low_pref or any(m in script_text for m in marathi_markers):
                return "Marathi"
            return "Hindi"
        return "English"

    @staticmethod
    def _extract_script_anchors(script_text: str, main_topic: str) -> Dict[str, Any]:
        years = re.findall(r"\b(1[0-9]{3}|20[0-2][0-9])\b", script_text or "")
        cap_entities = re.findall(r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){0,2})\b", script_text or "")
        stop_caps = {
            "Hello", "Today", "This", "That", "There", "These", "Two", "Many",
            "Millions", "The", "And", "But", "Wait", "Stop", "Modern", "In",
        }
        entities = []
        for e in cap_entities:
            if e.split()[0] not in stop_caps and e not in entities:
                entities.append(e)

        # Pick the highest-drama non-greeting line from the script itself
        drama_words = (
            "deadliest", "biggest", "destroyed", "invaded", "atomic", "secret",
            "mystery", "hidden", "discovered", "millions", "lost", "surrendered",
            "impossible", "ancient", "collapsed", "युद्ध", "रहस्य", "धक्कादायक", "विनाश",
        )
        lines = [l.strip() for l in (script_text or "").splitlines() if l.strip()]
        best_line = ""
        best_score = -1
        for ln in lines:
            if ViralHookAgent.is_greeting_only(ln):
                continue
            sc = sum(2 for dw in drama_words if dw in ln.lower())
            if re.search(r"\b\d{3,4}\b", ln):
                sc += 2
            if sc > best_score:
                best_score = sc
                best_line = ln

        clean_topic = (main_topic or "").strip()
        if clean_topic.lower() in ("cinematic documentary", "youtube_video", "untitled", ""):
            clean_topic = entities[0] if entities else "this story"

        return {
            "topic": clean_topic,
            "years": years[:3],
            "entities": entities[:5],
            "best_line": best_line,
        }

    @classmethod
    def _build_local_hook(cls, anchors: Dict[str, Any], language: str) -> str:
        """
        Zero-hardcode fallback: never injects canned template wording.
        Promotes the strongest non-greeting factual sentence directly from the user's own script.
        """
        best_line = (anchors.get("best_line") or "").strip()
        if best_line and not cls.is_weak_opening(best_line):
            return best_line
        return best_line

    @classmethod
    def generate_viral_hook(
        cls,
        script_text: str,
        main_topic: str = "",
        language: str = "",
        use_ai: bool = True,
    ) -> str:
        detected_lang = cls._detect_script_language(script_text, language)
        anchors = cls._extract_script_anchors(script_text, main_topic)
        local_hook = cls._build_local_hook(anchors, detected_lang)

        if not use_ai:
            return local_hook

        try:
            facts_context = anchors["best_line"] or (script_text or "")[:320]
            prompt = (
                f"Write EXACTLY ONE punchy 10-to-18 word documentary cold-open hook in {detected_lang} "
                f"about '{anchors['topic']}'. "
                f"CRITICAL RULES: Use ONLY facts/events present in this script excerpt: \"{facts_context}\". "
                f"Do NOT invent any new numbers, dates, or fake claims. NO greetings like Hello/Namaste. "
                f"NO quotes, NO emojis, NO labels."
            )
            encoded = urllib.parse.quote(prompt[:750])
            r = requests.get(
                f"https://text.pollinations.ai/{encoded}",
                timeout=5,
                headers={"User-Agent": "VideoCraftStudio/1.0"},
            )
            if r.status_code == 200 and r.text:
                cand = r.text.strip().splitlines()[0].strip().strip('"\'')
                cand = re.sub(r"^(?:Hook|Line\s*1)\s*[:\-]\s*", "", cand, flags=re.IGNORECASE).strip()
                words = cand.split()
                if (
                    6 <= len(words) <= 28
                    and not cls.is_weak_opening(cand)
                    and "pollinations" not in cand.lower()
                    and "error" not in cand.lower()
                    and not cand.startswith("{")
                ):
                    return cand
        except Exception:
            pass

        return local_hook

    @classmethod
    def upgrade_script_with_hook(
        cls,
        script_text: str,
        main_topic: str = "",
        language: str = "",
        enabled: bool = True,
        use_ai: bool = True,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Inspects the opening of script_text and sets a verified cold-open hook
        when the script starts with a weak intro or greeting — using AI or promoting
        the strongest sentence from the user's own script (zero hardcoded templates).
        """
        raw_lines = [ln.strip() for ln in (script_text or "").splitlines() if ln.strip()]
        report: Dict[str, Any] = {
            "enabled": enabled,
            "hook_added": False,
            "removed_greeting": "",
            "hook_line": "",
            "reason": "Opening already strong.",
        }
        if not enabled or not raw_lines:
            return script_text, report

        first_line = raw_lines[0]
        if not cls.is_weak_opening(first_line):
            report["hook_line"] = first_line
            return script_text, report

        hook_line = cls.generate_viral_hook(
            script_text=script_text,
            main_topic=main_topic,
            language=language,
            use_ai=use_ai,
        )
        if not hook_line:
            return script_text, report

        remaining_lines = list(raw_lines)
        if cls.is_greeting_only(first_line) and len(remaining_lines) > 1:
            report["removed_greeting"] = remaining_lines.pop(0)

        # If hook_line was promoted directly from the user's own script, move it cleanly without duplicating
        for r_idx, r_ln in enumerate(remaining_lines):
            if r_ln.strip().lower() == hook_line.strip().lower():
                if r_idx == 0 and not report["removed_greeting"]:
                    report["hook_line"] = hook_line
                    return "\n".join(remaining_lines), report
                remaining_lines.pop(r_idx)
                break

        upgraded_lines = [hook_line] + remaining_lines
        report["hook_added"] = True
        report["hook_line"] = hook_line
        report["reason"] = "Replaced weak/greeting intro with dynamic/script-grounded Cold-Open Hook."
        return "\n".join(upgraded_lines), report


class ScriptDirectorAgent:
    """
    Step 1 Expert Agent:
    Audits parsed scenes for viewer pacing, hook lock, and visual shot diversity.
    Splits overly dense multi-clause lines so viewers never stare at one frozen image >16s.
    """

    @staticmethod
    def _split_long_text(text: str, max_words: int = 38) -> List[str]:
        words = text.split()
        if len(words) <= max_words:
            return [text]
        # Prefer splitting at semicolon/colon/comma near midpoint
        parts = re.split(r"(?<=[,;:])\s+", text)
        if len(parts) >= 2:
            mid = len(parts) // 2
            left = " ".join(parts[:mid]).strip()
            right = " ".join(parts[mid:]).strip()
            if len(left.split()) >= 5 and len(right.split()) >= 5:
                return [left, right]
        mid_w = len(words) // 2
        return [" ".join(words[:mid_w]).strip(), " ".join(words[mid_w:]).strip()]

    @classmethod
    def review_and_refine_scenes(
        cls,
        scenes: List[Dict[str, Any]],
        main_topic: str = "",
        media_pref: str = "invideo_mix",
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        if not scenes:
            return scenes, {"split_count": 0, "total_scenes": 0}

        refined: List[Dict[str, Any]] = []
        split_count = 0
        shot_cycle = ["establishing", "medium_context", "close_up_detail", "archival_document", "map_timeline"]

        for sc in scenes:
            txt = (sc.get("text") or "").strip()
            chunks = cls._split_long_text(txt, max_words=38)
            if len(chunks) > 1:
                split_count += len(chunks) - 1
                orig_dur = float(sc.get("duration", 6.0))
                per_dur = round(max(2.5, orig_dur / len(chunks)), 1)
                for c_idx, ch in enumerate(chunks):
                    clone = dict(sc)
                    clone["text"] = ch
                    clone["duration"] = per_dur
                    clone["content_duration"] = per_dur
                    if c_idx > 0:
                        clone["is_hook"] = False
                    refined.append(clone)
            else:
                refined.append(dict(sc))

        # Renumber & enforce shot variety + Scene 1 hook priority
        prev_shot = ""
        repeat_run = 0
        for idx, sc in enumerate(refined):
            sc["no"] = str(idx + 1).zfill(2)
            if idx == 0:
                sc["is_hook"] = True
                sc["is_first_3_mins"] = True
                sc["retention_beat"] = "hook"
                sc["shot_type"] = "dramatic_reveal"
                if media_pref not in ("image", "ai_flux"):
                    sc["media_pref"] = "video"
            cur_shot = sc.get("shot_type", "medium_context")
            if cur_shot == prev_shot:
                repeat_run += 1
                if repeat_run >= 2:
                    sc["shot_type"] = shot_cycle[(idx + 1) % len(shot_cycle)]
                    repeat_run = 0
            else:
                repeat_run = 0
            # Pattern Interrupt reset every ~12 scenes on longer documentaries (~45-60s pacing reset)
            if len(refined) >= 15 and idx > 0 and (idx % 12 == 0):
                sc["chapter_reset"] = True
                sc["shot_type"] = "map_timeline" if sc.get("timeline_label") else "dramatic_reveal"
            prev_shot = sc.get("shot_type", "medium_context")

        return refined, {
            "split_count": split_count,
            "total_scenes": len(refined),
            "hook_locked": True,
        }


class VisualCuratorAgent:
    """
    Step 2 Expert Agent:
    Runs primary discovery and self-critiques relevance. If the top asset score is weak
    (< threshold) or empty, retries with secondary entity/historical documentary queries.
    """

    @classmethod
    def curate_scene_assets(
        cls,
        search_fn: Callable[..., List[Dict[str, Any]]],
        sc_item: Dict[str, Any],
        pb_key: str,
        pexels_key: str,
        ai_key: str,
        main_topic: str,
        orient: str,
        enable_nasa: bool = True,
        enable_archive: bool = True,
        min_acceptable_score: float = 0.38,
    ) -> Tuple[List[Dict[str, Any]], bool]:
        m_type = sc_item.get("media_pref", "both")
        topic_to_use = sc_item.get("main_topic") or sc_item.get("hook_topic") or main_topic
        primary_q = sc_item.get("contextual_query") or sc_item.get("keyword") or topic_to_use

        results = search_fn(
            query=primary_q,
            key=pb_key,
            media_type=m_type,
            orientation=orient,
            per_page=15,
            sentence=sc_item.get("text", ""),
            openai_key=ai_key,
            dalle_prompt=sc_item.get("dalle_prompt", ""),
            main_topic=topic_to_use,
            is_first_3_mins=sc_item.get("is_first_3_mins", False),
            pexels_key=pexels_key,
            search_queries=sc_item.get("search_queries"),
            scene_spec=sc_item,
            enable_nasa=enable_nasa,
            enable_archive=enable_archive,
        ) or []

        top_score = max((float(r.get("match_score") or 0.0) for r in results), default=0.0)
        retried = False

        # Agent Self-Critique: If empty or weak relevance (< min_acceptable_score), refine search!
        if not results or top_score < min_acceptable_score:
            retried = True
            alt_queries: List[str] = []
            entities = sc_item.get("entities") or []
            if entities:
                alt_queries.append(f"{topic_to_use} {' '.join(entities[:2])}".strip())
            if sc_item.get("subject"):
                alt_queries.append(f"{sc_item.get('subject')} documentary".strip())
            if topic_to_use and topic_to_use.lower() not in ("cinematic documentary", ""):
                alt_queries.append(topic_to_use.strip())

            seen_ids = {r.get("id") for r in results if r.get("id")}
            for aq in alt_queries[:2]:
                if not aq or aq.lower() == primary_q.lower():
                    continue
                extra = search_fn(
                    query=aq,
                    key=pb_key,
                    media_type="both",
                    orientation=orient,
                    per_page=10,
                    sentence=sc_item.get("text", ""),
                    openai_key=ai_key,
                    main_topic=topic_to_use,
                    pexels_key=pexels_key,
                    scene_spec=sc_item,
                    enable_nasa=enable_nasa,
                    enable_archive=enable_archive,
                    allow_ai_fallback=False,
                    min_match_score=0.15,
                ) or []
                for item in extra:
                    iid = item.get("id")
                    if iid and iid not in seen_ids:
                        seen_ids.add(iid)
                        results.append(item)
                new_top = max((float(r.get("match_score") or 0.0) for r in results), default=0.0)
                if results and new_top >= min_acceptable_score:
                    break

            results.sort(key=lambda x: (x.get("match_score", 0.0), x.get("_learning_score", 0)), reverse=True)

        return results, retried


class QualitySelfRepairAgent:
    """
    Pre-Encode QC & Self-Repair Agent:
    Inspects downloaded visuals BEFORE 1080p FFmpeg encoding.
    If any scene fell back to a graphic slide unexpectedly or downloaded a duplicate hash
    already used in another scene, swaps/re-downloads an alternative candidate automatically.
    """

    @classmethod
    def repair_before_encode(
        cls,
        prep_results: List[Dict[str, Any]],
        scene_assets_dict: Dict[str, List[Dict[str, Any]]],
        download_fn: Callable[[str, Path], bool],
        sha_fn: Callable[[Path], Optional[str]],
        dhash_fn: Callable[..., Optional[str]],
        job_dir: Path,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        seen_hashes: set[str] = set()
        seen_dhashes: set[str] = set()
        repaired_duplicates = 0
        repaired_fallbacks = 0

        for pr in prep_results:
            sc_no = pr.get("sc_no", "")
            chosen = pr.get("chosen_asset") or {}
            chosen_id = chosen.get("id", "")
            cur_sha = chosen.get("sha256")
            cur_dhash = pr.get("dhash") or chosen.get("dhash")
            is_slide = "slide_" in str(chosen_id) or "Studio Graphic Slide" in str(chosen.get("source", ""))

            def _usable_dh(val: Optional[str]) -> bool:
                return bool(val and val != ("0" * len(val)))

            is_dup = bool(
                (cur_sha and cur_sha in seen_hashes)
                or (_usable_dh(cur_dhash) and cur_dhash in seen_dhashes)
            )

            sc = pr.get("sc") or {}
            intentional_graphic = bool(sc.get("timeline_label") or sc.get("shot_type") == "archival_document")

            if is_dup or (is_slide and not intentional_graphic):
                candidates = scene_assets_dict.get(sc_no, [])
                for alt_idx, alt in enumerate(candidates):
                    if alt.get("id") == chosen_id:
                        continue
                    ext = ".jpg" if alt.get("type") == "image" else ".mp4"
                    alt_path = job_dir / f"raw_{sc_no}_repair_{alt_idx}{ext}"
                    downloaded = False
                    for url_k in ("download", "fallback_download"):
                        u = alt.get(url_k, "")
                        if u and download_fn(u, alt_path) and alt_path.exists() and alt_path.stat().st_size > 1000:
                            downloaded = True
                            break
                    if not downloaded:
                        continue

                    alt_is_img = (alt.get("type") == "image")
                    alt_sha = sha_fn(alt_path)
                    alt_dhash = dhash_fn(alt_path, is_image=alt_is_img, temp_dir=job_dir)
                    if (alt_sha and alt_sha in seen_hashes) or (_usable_dh(alt_dhash) and alt_dhash in seen_dhashes):
                        alt_path.unlink(missing_ok=True)
                        continue

                    # Successful self-repair swap!
                    alt_copy = dict(alt)
                    alt_copy["sha256"] = alt_sha
                    alt_copy["dhash"] = alt_dhash
                    pr["raw_path"] = alt_path
                    pr["is_img"] = alt_is_img
                    pr["chosen_asset"] = alt_copy
                    pr["dhash"] = alt_dhash
                    cur_sha = alt_sha
                    cur_dhash = alt_dhash
                    if is_dup:
                        repaired_duplicates += 1
                    else:
                        repaired_fallbacks += 1
                    break

            if cur_sha:
                seen_hashes.add(cur_sha)
            if _usable_dh(cur_dhash):
                seen_dhashes.add(cur_dhash)

        return prep_results, {
            "repaired_duplicates": repaired_duplicates,
            "repaired_fallbacks": repaired_fallbacks,
        }
