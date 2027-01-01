"""Turn a one-line idea and a shot recipe into a full prompt for one target model.

    write(idea, recipe_id, model_id)  ->  Shot (prompt, negative, tokens, problems, ...)

Two ways to write:
  - compose(): plain assembly of the recipe's fields and the filled slots. No LLM, repeatable.
  - draft():   a local LLM through Ollama writes the prose from the same brief, following the
               model profile's rules (shots/models.json); the result is checked and sent back for
               revision when it misses the length target or breaks a rule.

Every prompt is counted with the target model's own tokenizer (tokens.py) and checked for:
negations on models that draw every noun, names from the private sources notes, phrases that
point at a borrowed style, text/logo/brand words, religious imagery, retired subjects, quality
tags, parentheses on encoders that read them as weights, and a receding road behind a driver seen
from beside the car. A prompt with problems is never
returned as clean.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import book
from .tokens import count as count_tokens

OLLAMA_URL = os.environ.get("CANE_OLLAMA_URL", "http://127.0.0.1:11434")
DEFAULT_LLM = os.environ.get("CANE_SHOT_LLM", "gemma4:12b")
TOKENS_PER_WORD = 1.25      # measured on long English prose: Qwen3/Qwen3.5 1.19, UMT5 1.21

NEGATION = re.compile(r"\b(no|not|without|never|nothing|none|nobody|avoid(?:s|ing)?|lacking|free of)\b|n't\b",
                      re.IGNORECASE)
CHECKS: Dict[str, re.Pattern] = {
    "text or branding": re.compile(r"\b(text|lettering|letters|typography|caption|captions|logo|logos|brand|"
                                   r"brands|branded|trademark|watermark|signature|slogan|headline|label(?:s|led)?)\b",
                                   re.IGNORECASE),
    "religious imagery": re.compile(r"\b(church|chapel|cathedral|crucifix|rosary|angel|angels|angelic|halo|"
                                    r"saint|prayer|praying|mosque|buddha|jesus|madonna|altar|shrine|monk|nun|"
                                    r"priest|holy|sacred|divine)\b", re.IGNORECASE),
    "retired subject": re.compile(r"\b(dragon|dragons|fox|foxes|lighthouse|lighthouses|sailboat|sailboats|"
                                  r"unicorn|phoenix|griffin|mermaid)\b", re.IGNORECASE),
    "likeness": re.compile(r"\b(celebrity|celebrities|famous|lookalike|look-alike|doppelg\w*|iconic star|"
                           r"movie star|film star|pop star)\b", re.IGNORECASE),
    "quality tag": re.compile(r"\b(masterpiece|best quality|8k|4k|ultra[- ]detailed|highly detailed|"
                              r"trending on|award[- ]winning|hdr)\b", re.IGNORECASE),
}

# Scene geometry the models get wrong. A driver seen from beside the car has the land sliding sideways
# behind them; a road running away from the lens behind that driver draws the car parked across the road
# (Hey Babe, 2026-11-20: five cuts rejected for it, all from one phrase in the prompt).
SIDE_ON_VEHICLE = re.compile(
    r"\b(beside|outside|alongside|next to|level with)\b[^.]{0,40}\b(car|cars|door|driver|convertible|roadster|"
    r"truck|pickup|van)\b|\bside[- ](view|on|profile)\b[^.]{0,40}\b(car|driver|convertible|roadster|truck)\b|"
    r"\b(car|convertible|roadster|truck|driver)\b[^.]{0,30}\bfrom the side\b", re.IGNORECASE)
ROAD_BEHIND = re.compile(
    r"\b(road|highway|freeway|street|lane|asphalt|tarmac|blacktop)\b[^.,;]{0,40}\bbehind (her|him|them|the driver)\b|"
    r"\bbehind (her|him|them|the driver)\b[^.,;]{0,40}\b(road|highway|freeway|street|asphalt|tarmac|blacktop)\b|"
    r"\b(road|highway|freeway|street)\b[^.]{0,30}\b(receding|vanishing point|stretching away|running away|"
    r"disappearing)\b", re.IGNORECASE)


def road_behind_side_on(prompt: str) -> List[str]:
    """The phrases that put a receding road behind a driver seen from beside the car; [] when the shot
    is not side-on to a vehicle or keeps the road out of the background."""
    if not SIDE_ON_VEHICLE.search(prompt):
        return []
    return sorted({m.group(0) for m in ROAD_BEHIND.finditer(prompt)})


GLOBAL_LIMITS = [
    "Original people only: give each person an age range, build, skin tone and heritage, hair and face details, and never describe or name a real person, a celebrity, or anyone's signature look.",
    "No film, director, cinematographer, actor, artist, franchise, character, brand or product names, and no phrases like 'in the style of' or 'inspired by'.",
    "No readable text anywhere: signs and neon are abstract glowing shapes, screens are colour fields, tattoos are ornamental line-work of named shapes.",
    "No religious imagery. No dragons, foxes, lighthouses, sailboats or fantasy creatures.",
    "Glamour and attitude are welcome; nothing sexual, no nudity, no lingerie. Swimwear is a one-piece.",
]


@dataclass
class Shot:
    recipe: str
    model: str
    aspect: str
    idea: str
    slots: Dict[str, str]
    prompt: str
    negative: Optional[str]
    tokens: int
    limit: Optional[int]
    budget: Optional[int]
    target: Tuple[int, int]
    method: str
    problems: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    revisions: int = 0

    @property
    def clean(self) -> bool:
        return not self.problems

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["clean"] = self.clean
        return d


# --- checks -------------------------------------------------------------------------------------

def budget_for(profile: Dict[str, Any]) -> Optional[int]:
    """Tokens the prompt itself may use: the model's limit minus what the app appends."""
    limit = profile.get("limit")
    return None if limit is None else int(limit) - int(profile.get("reserve") or 0)


def check(prompt: str, model_id: str) -> Tuple[int, List[str], List[str]]:
    """(tokens, problems, warnings) for a prompt aimed at model_id."""
    profile = book.model(model_id)
    problems: List[str] = []
    warnings: List[str] = []
    tokens = count_tokens(profile["tokenizer"], prompt)
    budget = budget_for(profile)
    lo, hi = profile["target"]
    if budget is not None and tokens > budget:
        problems.append(f"{tokens} tokens is over the {budget}-token budget for {model_id}")
    elif tokens > hi:
        warnings.append(f"{tokens} tokens is above the {lo}-{hi} target")
    if tokens < lo:
        warnings.append(f"{tokens} tokens is below the {lo}-{hi} target")

    lowered = prompt.lower()
    for term in book.named_sources(prompt):
        problems.append(f"names a source: '{term}'")
    for phrase in book.REFERENCE_PHRASES:
        if phrase in lowered:
            problems.append(f"points at a borrowed style: '{phrase}'")
    for label, rx in CHECKS.items():
        hits = sorted({m.group(0).lower() for m in rx.finditer(prompt)})
        if hits:
            problems.append(f"{label}: {', '.join(hits)}")
    negs = sorted({m.group(0).lower() for m in NEGATION.finditer(prompt)})
    if negs:
        rule = profile.get("negations", "allowed")
        msg = f"negation words ({', '.join(negs)}): the model draws what they name"
        if rule == "forbidden":
            problems.append(msg)
        elif rule == "avoid":
            warnings.append(msg)
    if profile["tokenizer"] == "umt5" and ("(" in prompt or ")" in prompt):
        problems.append("parentheses: ComfyUI reads them as prompt weights on UMT5")
    road = road_behind_side_on(prompt)
    if road:
        problems.append("a road behind a driver seen from beside the car, which turns the car across the road: "
                        + ", ".join(road))
    return tokens, problems, warnings


# --- composing without an LLM ------------------------------------------------------------------

def _cap(s: str) -> str:
    s = s.strip().rstrip(".")
    return s[:1].upper() + s[1:] if s else s


def _sentence(s: str) -> str:
    s = _cap(s)
    return f"{s}." if s else ""


def _given(v: str) -> bool:
    """False for recipe fields that say there is nothing there ('none', 'almost none')."""
    v = (v or "").strip().lower()
    return bool(v) and not v.startswith(("none", "almost none", "nothing", "no "))


ASPECT_PHRASE = {"portrait": "composed for a tall vertical frame", "landscape": "composed for a wide horizontal frame"}


def compose(r: Dict[str, Any], slots: Dict[str, str], model_id: str, aspect: str) -> str:
    """Assemble the recipe and slots into prose without an LLM."""
    profile = book.model(model_id)
    f, l, m = r["frame"], r["light"], r["motion"]
    if profile["kind"] == "motion":
        parts = [
            _sentence(f"{slots['subject']}, {slots['setting']}"),
            _sentence(slots["action"]),
            _sentence(m["subject"]),
            _sentence(f"the camera makes a {m['camera']}" if not m["camera"].startswith(("the ", "camera"))
                      else m["camera"]),
            _sentence(m["world"]) if _given(m["world"]) else "",
            _sentence(f"{l['key']}, {r['atmosphere']}"),
            _sentence(f"the pace is {m['pace']}, {r['grade']}"),
        ]
        text = " ".join(p for p in parts if p)
        return text.replace("(", "").replace(")", "")
    opening = profile.get("opening") or "Cinematic film still."
    lead = (f"{opening} a {f['shot']}, {ASPECT_PHRASE.get(aspect, '')}." if opening.endswith(" of")
            else f"{opening} A {f['shot']}, {ASPECT_PHRASE.get(aspect, '')}.")
    if opening.endswith(" of"):
        lead = f"{opening} {slots['subject']}, a {f['shot']} {ASPECT_PHRASE.get(aspect, '')}."
        who = ""
    else:
        who = _sentence(slots["subject"])
    paras = [
        " ".join(x for x in [lead, who, _sentence(slots["wardrobe"]), _sentence(slots["action"]),
                             _sentence(slots["detail"])] if x),
        " ".join(x for x in [_sentence(slots["setting"]), _sentence(f["composition"])] if x),
        " ".join(x for x in [_sentence(f"the camera is a {f['lens']}, {f['height']}, {f['angle']}"),
                             _sentence(f["focus"])] if x),
        " ".join(x for x in [_sentence(f"the key light is {l['key']}"),
                             _sentence(f"the fill is {l['fill']}") if _given(l["fill"]) else "",
                             _sentence(f"the rim light is {l['rim']}") if _given(l["rim"]) else "",
                             _sentence(f"practical lights in the frame: {l['practicals']}")
                             if _given(l["practicals"]) else "",
                             _sentence(f"the hour is {l['time']}")] if x),
        " ".join(x for x in [_sentence(r["atmosphere"]), _sentence(f"the colour grade is {r['grade']}"),
                             _sentence(r["texture"])] if x),
    ]
    return "\n\n".join(p for p in paras if p)


# --- the LLM path ------------------------------------------------------------------------------

def ollama_chat(model: str, system: str, user: str, *, json_mode: bool = False, temperature: float = 0.7,
                keep_alive: str = "10m", timeout: float = 600) -> str:
    body: Dict[str, Any] = {
        "model": model, "stream": False, "keep_alive": keep_alive, "think": False,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "options": {"temperature": temperature, "num_ctx": 8192},
    }
    if json_mode:
        body["format"] = "json"
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        out = json.load(resp)
    return (out.get("message") or {}).get("content", "").strip()


def _prose(llm: str, system: str, user: str, temperature: float = 0.7) -> str:
    """The prompt text a model writes: through Guaardvark's planner inside Guaardvark, else from Ollama itself."""
    director = _director()
    if not director:
        return _clean(ollama_chat(llm, system, user, temperature=temperature))
    shape = {"type": "object", "properties": {"prompt": {"type": "string"}}, "required": ["prompt"]}
    reply, _ = director.ask([{"role": "system", "content": system}, {"role": "user", "content": user}], shape,
                            model=llm, reply_tokens=2000, temperature=temperature)
    return _clean(str((reply or {}).get("prompt") or ""))


def unload(model: str = DEFAULT_LLM) -> None:
    """Drop the LLM from the GPU before a render (keep_alive 0)."""
    req = urllib.request.Request(f"{OLLAMA_URL}/api/generate",
                                 data=json.dumps({"model": model, "keep_alive": 0}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=60).read()
    except urllib.error.URLError:
        pass


def _brief(r: Dict[str, Any], slots: Dict[str, str], aspect: str, motion: bool) -> str:
    pub = book.public_recipe(r)
    lines = [f"Frame orientation: {aspect} ({ASPECT_PHRASE.get(aspect, '')})."]
    if slots.get("subject") == r["defaults"].get("subject"):
        # The story tells of the recipe's own cast. Beside another one its people, and how many, are written in too.
        lines.insert(0, f"Story of the frame: {pub['story']}")
    lines += [f"{k.capitalize()}: {slots[k]}" for k in book.SLOTS]
    lines += [f"Camera {k}: {v}" for k, v in pub["frame"].items()]
    lines += [f"Light {k}: {v}" for k, v in pub["light"].items()]
    lines += [f"Atmosphere: {pub['atmosphere']}", f"Colour grade: {pub['grade']}", f"Texture: {pub['texture']}"]
    if motion:
        # The recipe's subject motion belongs to its default cast; with slots filled for a real still, the
        # action slot is the subject's motion and the recipe line would add moves the frame cannot make
        # (a raised glass for hands written flat on the table).
        keys = ("camera", "world", "pace") if slots.get("action") != r["defaults"].get("action") else tuple(pub["motion"])
        lines += [f"Motion {k}: {pub['motion'][k]}" for k in keys if k in pub["motion"]]
    pits = list(book.load_book().get("global_pitfalls", [])) + list(pub.get("pitfalls") or [])
    if pits:
        lines.append("Known failure modes and the fix for each: " + " ".join(pits))
    return "\n".join(lines)


# Heritages offered to the slot filler when an idea names none. Left alone, gemma4:12b cast 28 of
# 52 round-1/2/3 subjects as East Asian or Korean; a suggestion drawn from the idea's hash spreads
# the cast without making it random from run to run.
HERITAGE_POOL = (
    "Nigerian", "Mexican", "Korean", "Indian", "Brazilian", "Lebanese", "Ethiopian", "Filipino", "Irish",
    "Jamaican", "Vietnamese", "Moroccan", "Peruvian", "Samoan", "Polish", "Iranian", "Ghanaian", "Japanese",
    "Puerto Rican", "Greek", "Somali", "Thai", "Colombian", "Senegalese", "Ukrainian", "Haitian", "Turkish",
    "Native Hawaiian", "Chinese", "Armenian",
)
_HERITAGE_RX = re.compile(r"\b(descent|heritage|[A-Z][a-z]+(?:an|ian|ese|ish|i))\b")


def _director():
    """Guaardvark's planner, which every video plans through, or None for a pack on its own."""
    root = os.environ.get("GUAARDVARK_ROOT")
    if root and "CANE_OLLAMA_URL" not in os.environ:
        if root not in sys.path:
            sys.path.append(root)
        try:
            from backend.services import director_service
            return director_service
        except ImportError:
            pass
    return None


def _slots_from_plan(plan: Dict[str, Any], named) -> Dict[str, str]:
    """The five slots of a one-shot plan in the Director's scene form."""
    people, shot = plan.get("people") or [], plan["shots"][0]
    def each(key: str) -> str:
        return "; ".join(f"{p['called']}: {p[key]}" if len(people) > 1 else f"{p['called']}, {p[key]}" if key == "looks"
                         else str(p[key]) for p in people)
    return {"subject": each("looks"), "wardrobe": each("wears"), "setting": str(shot.get("around") or ""),
            "action": named(shot.get("action"), people), "detail": named(shot.get("detail"), people)}


def heritage_hint(idea: str, n: int = 3) -> List[str]:
    """Heritages to suggest for an idea that names none; [] when the idea already says."""
    if _HERITAGE_RX.search(idea or ""):
        return []
    import hashlib
    h = int(hashlib.sha256((idea or "").encode()).hexdigest(), 16)
    return [HERITAGE_POOL[(h >> (8 * i)) % len(HERITAGE_POOL)] for i in range(n)]


def fill_slots(r: Dict[str, Any], idea: str, llm: str = DEFAULT_LLM) -> Dict[str, str]:
    """Cast and dress the idea into the recipe's slots; the recipe defaults when there is no idea."""
    defaults = dict(r["defaults"])
    if not idea.strip():
        return defaults
    hints = r.get("slot_hints") or {}
    system = ("You cast and dress original characters for a cinematographer's shot recipe. Return one JSON "
              "object with exactly these string keys: subject, wardrobe, setting, action, detail. Each value is "
              "one specific, visual sentence fragment as detailed as the example. Rules: " + " ".join(GLOBAL_LIMITS))
    user = (f"Shot recipe: {r['name']}. Story of the frame: {r['story']}\n"
            f"What each slot holds: {json.dumps(book.load_book()['slots'])}\n"
            f"This recipe wants: {json.dumps(hints)}\n"
            f"Example of the detail expected (a different idea): {json.dumps(defaults)}\n\n"
            f"The idea to cast: {idea}\n"
            "Every element the idea names (people, ages, looks, garments, piercings, tattoos, props, place, mood) must "
            "appear in the slots, made specific. Fill the rest so it fits the recipe's light and place. Keep the "
            "setting glamorous or dangerous rather than squalid. Signs, menus and screens in the setting are blank "
            "glowing panels of solid colour.")
    hint = heritage_hint(idea)
    if hint:
        user += ("\nThe idea names no heritage: cast the people as " + ", ".join(hint)
                 + " (in that order, as many as the shot has people; people of one family share the first).")
    avoid = cast_avoid(r)
    if avoid:
        user += ("\nSteer clear of these looks; each one, in this kind of shot, redraws a famous person or character: "
                 + "; ".join(avoid) + ".")
    director = _director()
    if director:
        rules = (f"This film is one picture, made with a cinematographer's shot recipe: {r['name']}. Its story: {r['story']} "
                 f"The recipe wants: {json.dumps(hints)}. Write as much as this example of another idea does, every "
                 f"field specific and visual: {json.dumps(defaults)} There \"subject\" is a person's \"looks\", "
                 f"\"wardrobe\" is \"wears\", \"setting\" is \"around\". Rules: " + " ".join(GLOBAL_LIMITS))
        planned = director.plan(director.DirectorBrief(
            mode=director.DirectorMode.SCENE, concept=idea, num_shots=1, model=llm,
            scene=director.SceneForm(staged=False, rules=rules, facts=user.split("\n\n", 1)[1].split("\n")[1:])))
        got = _slots_from_plan(planned.raw, director.named_text) if planned.shots else {}
        return {k: str(got.get(k) or defaults[k]).strip() for k in book.SLOTS}
    raw = ollama_chat(llm, system, user, json_mode=True, temperature=0.8)
    try:
        got = json.loads(raw)
    except json.JSONDecodeError:
        return defaults
    return {k: str(got.get(k) or defaults[k]).strip() for k in book.SLOTS}


def cast_avoid(r: Dict[str, Any]) -> List[str]:
    """Private list of looks the slot filler must not produce for this recipe."""
    ca = book.load_book().get("cast_avoid") or {}
    return list(ca.get("global") or []) + list((ca.get("recipes") or {}).get(r["id"]) or [])


def _system_for(profile: Dict[str, Any], motion: bool, words: Tuple[int, int]) -> str:
    role = ("You write motion prompts for an image-to-video model." if profile["kind"] == "motion"
            else "You write prompts for a text-to-image model as a cinematographer would describe a finished frame.")
    rules = " ".join(f"- {x}" for x in profile["rules"])
    return (f"{role} Target model: {profile['label']}. House rules for this model: {rules} "
            f"Limits for every prompt: {' '.join(GLOBAL_LIMITS)} "
            f"Length: between {words[0]} and {words[1]} words. Output only the prompt text: no title, no "
            "preamble, no notes, no markdown, no lists.")


def draft(r: Dict[str, Any], slots: Dict[str, str], model_id: str, aspect: str, llm: str = DEFAULT_LLM,
          max_revisions: int = 2) -> Tuple[str, int, List[str]]:
    """(prompt, revisions, log) written by the LLM and revised against the checks."""
    profile = book.model(model_id)
    motion = profile["kind"] == "motion"
    lo, hi = profile["target"]
    words = (int(lo / TOKENS_PER_WORD), int(hi / TOKENS_PER_WORD))
    system = _system_for(profile, motion, words)
    opening = profile.get("opening") or ""
    user = (f"Write the prompt for this shot.\n\n{_brief(r, slots, aspect, motion)}\n\n"
            + "Say what each person is in the words of the subject line (a ranger, a boxer), not only how they look.\n"
            + (f"Begin with: \"{opening}\"\n" if opening else ""))
    log: List[str] = []
    text = _prose(llm, system, user)
    for n in range(max_revisions + 1):
        tokens, problems, warnings = check(text, model_id)
        log.append(f"draft {n}: {tokens} tokens; problems={problems}; warnings={warnings}")
        length_off = tokens < lo or tokens > hi
        if not problems and not length_off:
            return text, n, log
        if n == max_revisions:
            return text, n, log
        notes = [_instruction(x) for x in problems]
        if tokens < lo:
            notes.append(f"It is {tokens} tokens, too short: add visible detail from the brief until it is "
                         f"{words[0]}-{words[1]} words, without repeating anything")
        elif tokens > hi:
            notes.append(f"It is {tokens} tokens, too long: tighten to {words[0]}-{words[1]} words, keeping every "
                         "visible fact")
        revise = (f"Here is your prompt:\n\n{text}\n\nRevise it. Fix every point: " + " | ".join(notes)
                  + "\nOutput only the revised prompt.")
        text = _prose(llm, system, user + "\n\n" + revise, temperature=0.5)
    return text, max_revisions, log


def _instruction(problem: str) -> str:
    """A check result rewritten as an editing instruction the LLM can act on."""
    if ":" in problem and not problem[0].isdigit():
        label, _, words = problem.partition(":")
        return (f"Rewrite every sentence that contains any of these words so the words are gone ({words.strip()}); "
                f"they break the rule on {label.strip()}. Describe what is visible instead")
    return problem


def _offending(text: str, model_id: str) -> List[re.Pattern]:
    """Patterns behind the word-level problems a prompt has for this model."""
    profile = book.model(model_id)
    pats = [rx for rx in CHECKS.values() if rx.search(text)]
    if profile.get("negations") == "forbidden" and NEGATION.search(text):
        pats.append(NEGATION)
    lowered = text.lower()
    for term in book.named_sources(text):
        pats.append(re.compile(r"\b" + re.escape(term) + r"\b", re.IGNORECASE))
    for phrase in book.REFERENCE_PHRASES:
        if phrase in lowered:
            pats.append(re.compile(re.escape(phrase), re.IGNORECASE))
    if road_behind_side_on(text):
        pats.append(ROAD_BEHIND)
    return pats


def repair(text: str, model_id: str) -> str:
    """Drop the sentences that carry a word-level problem, keeping the rest of the draft."""
    pats = _offending(text, model_id)
    if not pats:
        return text
    paras = []
    for para in text.split("\n\n"):
        sentences = re.split(r"(?<=[.!?])\s+", para.strip())
        kept = [x for x in sentences if not any(rx.search(x) for rx in pats)]
        if kept:
            paras.append(" ".join(kept))
    return "\n\n".join(paras)


def trim(text: str, model_id: str, max_tokens: int) -> str:
    """Drop whole sentences from the end (the prose runs from subject to texture, so the least
    load-bearing detail goes first) until the prompt fits max_tokens."""
    profile = book.model(model_id)
    paras = [re.split(r"(?<=[.!?])\s+", x.strip()) for x in text.split("\n\n") if x.strip()]
    def join():
        return "\n\n".join(" ".join(s) for s in paras if s)
    while paras and count_tokens(profile["tokenizer"], join()) > max_tokens:
        paras[-1].pop()
        if not paras[-1]:
            paras.pop()
    return join()


def _clean(text: str) -> str:
    text = text.strip().strip('"').strip()
    text = re.sub(r"^\s*(prompt|here is[^:]*):\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"[*_#`]+", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# --- the entry point ---------------------------------------------------------------------------

def write(idea: str, recipe_id: str, model_id: str, aspect: Optional[str] = None, *, use_llm: bool = True,
          llm: str = DEFAULT_LLM, slots: Optional[Dict[str, str]] = None) -> Shot:
    r = book.recipe(recipe_id)
    profile = book.model(model_id)
    aspect = aspect or r["aspect"][0]
    filled = dict(slots) if slots else (fill_slots(r, idea, llm) if use_llm else dict(r["defaults"]))
    method, revisions, log = "compose", 0, []
    if use_llm:
        text, revisions, log = draft(r, filled, model_id, aspect, llm)
        method = f"llm:{llm}"
        tokens, problems, warnings = check(text, model_id)
        if problems:
            fixed = repair(text, model_id)
            budget = budget_for(profile)
            if budget is not None:
                fixed = trim(fixed, model_id, min(budget, profile["target"][1]))
            ft, fp, fw = check(fixed, model_id)
            if len(fp) < len(problems):
                text, tokens, problems, warnings = fixed, ft, fp, fw
                method = f"llm:{llm} + sentence repair"
        if problems:
            # The LLM could not satisfy the rules; the composed prompt is built from checked recipe text.
            fallback = compose(r, filled, model_id, aspect)
            ft, fp, fw = check(fallback, model_id)
            if len(fp) < len(problems):
                text, tokens, problems, warnings = fallback, ft, fp, fw + [f"LLM draft rejected: {log[-1]}"]
                method = "compose (LLM draft rejected)"
    else:
        text = compose(r, filled, model_id, aspect)
        tokens, problems, warnings = check(text, model_id)
    return Shot(recipe=recipe_id, model=model_id, aspect=aspect, idea=idea, slots=filled, prompt=text,
                negative=profile.get("negative_prompt"), tokens=tokens, limit=profile.get("limit"),
                budget=budget_for(profile), target=tuple(profile["target"]), method=method, problems=problems,
                warnings=warnings + ([] if not log else [f"revision log: {' / '.join(log)}"]), revisions=revisions)
