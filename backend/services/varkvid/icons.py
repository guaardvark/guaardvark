"""Simple pictures for shots: Material icons chosen from the words on screen.

icons.json holds SVG path data from @mui/icons-material (MIT; the artwork is
Google's Material icons, Apache 2.0), without brand marks or religious symbols.
The planner never names an icon: a word on screen picks one, so a small model
cannot ask for a picture that does not exist.
"""

from __future__ import annotations

import functools
import json
import math
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from PIL import Image, ImageChops, ImageDraw

ICON_FILE = Path(__file__).parent / "icons.json"
VIEW = 24.0

# Words that mean something an icon shows under another name.
SYNONYMS = {
    "photo": "PhotoCamera", "picture": "PhotoLibrary", "image": "Image", "camera": "PhotoCamera",
    "video": "Videocam", "film": "Movie", "song": "MusicNote", "music": "MusicNote", "sound": "Headphones",
    "voice": "Mic", "speak": "Mic", "listen": "Hearing", "talk": "Forum", "chat": "Chat", "message": "Email",
    "mail": "Email", "phone": "Smartphone", "mobile": "Smartphone", "computer": "Laptop", "machine": "Memory",
    "drive": "Storage", "disk": "Storage", "storage": "Storage", "copy": "ContentCopy", "backup": "Backup",
    "cloud": "Cloud", "internet": "Public", "web": "Public", "online": "Public", "world": "Public",
    "global": "Public", "money": "AttachMoney", "cost": "AttachMoney", "price": "AttachMoney", "pay": "CreditCard",
    "free": "CardGiftcard", "save": "Savings", "saving": "Savings", "budget": "Savings", "bank": "AccountBalance",
    "growth": "TrendingUp", "grow": "TrendingUp", "rise": "TrendingUp", "fall": "TrendingDown", "drop": "TrendingDown",
    "chart": "BarChart", "data": "BarChart", "number": "Calculate", "time": "Schedule", "hour": "Schedule",
    "minute": "Timer", "day": "Today", "night": "NightsStay", "week": "CalendarMonth", "month": "CalendarMonth",
    "year": "CalendarMonth", "morning": "WbSunny", "sun": "WbSunny", "wait": "HourglassBottom", "fast": "Speed",
    "quick": "Speed", "speed": "Speed", "slow": "HourglassBottom", "safe": "Shield", "safety": "Shield",
    "protect": "Shield", "secure": "Lock", "private": "Lock", "privacy": "Lock", "password": "Password",
    "risk": "Warning", "danger": "Warning", "fail": "ReportProblem", "failure": "ReportProblem", "broken": "ReportProblem",
    "lost": "Search", "find": "Search", "search": "Search", "idea": "Lightbulb", "think": "Psychology",
    "brain": "Psychology", "mind": "Psychology", "learn": "School", "teach": "School", "school": "School",
    "study": "MenuBook", "read": "MenuBook", "book": "MenuBook", "write": "Edit", "draw": "Brush", "paint": "Palette",
    "design": "Palette", "art": "Palette", "build": "Build", "fix": "Build", "repair": "Handyman", "tool": "Handyman",
    "make": "Construction", "work": "Engineering", "job": "Engineering", "team": "Groups", "people": "Groups",
    "person": "Person", "customer": "Groups", "friend": "Handshake", "family": "Groups", "help": "Handshake",
    "love": "Favorite", "heart": "Favorite", "like": "ThumbUp", "best": "EmojiEvents", "win": "EmojiEvents",
    "goal": "Flag", "plan": "Checklist", "list": "Checklist", "step": "Checklist", "check": "CheckCircle",
    "yes": "CheckCircle", "done": "CheckCircle", "water": "WaterDrop", "rain": "Thunderstorm", "storm": "Thunderstorm",
    "cold": "AcUnit", "ice": "AcUnit", "hot": "LocalFireDepartment", "fire": "LocalFireDepartment", "heat": "LocalFireDepartment",
    "energy": "Bolt", "power": "Bolt", "electric": "ElectricBolt", "battery": "BatteryFull", "solar": "SolarPower",
    "wind": "WindPower", "plant": "Grass", "garden": "Yard", "tree": "Forest", "nature": "Park", "earth": "Public",
    "food": "Restaurant", "eat": "Restaurant", "cook": "Kitchen", "meal": "LunchDining", "coffee": "LocalCafe",
    "tea": "LocalCafe", "drink": "LocalDrink", "health": "HealthAndSafety", "doctor": "MedicalServices",
    "sleep": "Bedtime", "bed": "Bedtime", "run": "DirectionsRun", "walk": "DirectionsWalk", "exercise": "FitnessCenter",
    "gym": "FitnessCenter", "fitness": "FitnessCenter", "travel": "Flight", "trip": "Luggage", "car": "DirectionsCar",
    "bike": "DirectionsBike", "ship": "LocalShipping", "deliver": "LocalShipping", "shop": "ShoppingCart", "buy": "ShoppingCart",
    "sell": "Storefront", "store": "Storefront", "market": "Campaign", "home": "Home", "house": "Home", "city": "Apartment",
    "company": "Business", "business": "Business", "factory": "Factory", "farm": "Agriculture", "dog": "Pets", "cat": "Pets",
    "pet": "Pets", "code": "Code", "software": "Code", "app": "Smartphone", "robot": "SmartToy", "ai": "SmartToy",
    "science": "Science", "experiment": "Science", "rocket": "RocketLaunch", "launch": "RocketLaunch", "start": "RocketLaunch",
    "gift": "CardGiftcard", "birthday": "Cake", "party": "Celebration", "law": "Gavel", "rule": "Policy", "news": "Newspaper",
    "map": "Map", "place": "Place", "where": "Place", "language": "Translate", "translate": "Translate",
    "delete": "Close",
    "recycle": "Recycling", "waste": "Recycling", "sync": "Sync", "repeat": "Autorenew", "again": "Autorenew",
    "compare": "CompareArrows", "balance": "Balance", "key": "VpnKey", "secret": "VisibilityOff", "see": "Visibility",
    "happy": "SentimentSatisfied", "sad": "SentimentDissatisfied", "star": "Star", "light": "Lightbulb",
}

_NUMBER = re.compile(r"[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")
_COMMAND = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")


@functools.lru_cache(maxsize=1)
def _catalog() -> Dict[str, List[str]]:
    return json.loads(ICON_FILE.read_text(encoding="utf-8"))


def _stem(word: str) -> str:
    word = "".join(c for c in word.lower() if c.isalnum())
    for suffix in ("ing", "ies", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[:-len(suffix)] + ("y" if suffix == "ies" else "")
    return word


@functools.lru_cache(maxsize=1)
def _names() -> Dict[str, str]:
    return {name.lower(): name for name in _catalog()}


def find(text: str, taken: Iterable[str] = ()) -> Optional[str]:
    """The icon a piece of text suggests, longest word first, or None."""
    catalog = _catalog()
    names = _names()
    used = set(taken)
    # In reading order before the sort: of two words the same length the earlier one wins,
    # and the same text picks the same icon on every run.
    words = sorted(dict.fromkeys(re.findall(r"[A-Za-z]+", text)), key=len, reverse=True)
    for word in words:
        for key in (word.lower(), _stem(word)):
            name = SYNONYMS.get(key) or names.get(key)
            if name and name in catalog and name not in used:
                return name
    return None


def _arc(x0, y0, rx, ry, angle, large, sweep, x1, y1, steps=24) -> List[Tuple[float, float]]:
    """Points along an SVG elliptical arc, by the endpoint-to-centre conversion."""
    if rx == 0 or ry == 0:
        return [(x1, y1)]
    phi = math.radians(angle)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx, dy = (x0 - x1) / 2, (y0 - y1) / 2
    x1p, y1p = cos_p * dx + sin_p * dy, -sin_p * dx + cos_p * dy
    rx, ry = abs(rx), abs(ry)
    lam = (x1p ** 2) / (rx ** 2) + (y1p ** 2) / (ry ** 2)
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    top = rx ** 2 * ry ** 2 - rx ** 2 * y1p ** 2 - ry ** 2 * x1p ** 2
    bottom = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    factor = math.sqrt(max(0.0, top / bottom)) if bottom else 0.0
    if large == sweep:
        factor = -factor
    cxp, cyp = factor * rx * y1p / ry, -factor * ry * x1p / rx
    cx = cos_p * cxp - sin_p * cyp + (x0 + x1) / 2
    cy = sin_p * cxp + cos_p * cyp + (y0 + y1) / 2

    def angle_of(ux, uy):
        return math.atan2(uy, ux)

    start = angle_of((x1p - cxp) / rx, (y1p - cyp) / ry)
    end = angle_of((-x1p - cxp) / rx, (-y1p - cyp) / ry)
    delta = end - start
    if sweep and delta < 0:
        delta += 2 * math.pi
    elif not sweep and delta > 0:
        delta -= 2 * math.pi
    points = []
    for i in range(1, steps + 1):
        t = start + delta * i / steps
        x, y = rx * math.cos(t), ry * math.sin(t)
        points.append((cos_p * x - sin_p * y + cx, sin_p * x + cos_p * y + cy))
    return points


def _polygons(path: str) -> List[List[Tuple[float, float]]]:
    """An SVG path flattened to closed polygons."""
    tokens = _COMMAND.findall(path)
    shapes: List[List[Tuple[float, float]]] = []
    points: List[Tuple[float, float]] = []
    x = y = start_x = start_y = 0.0
    last_control: Optional[Tuple[float, float]] = None
    last_kind = ""
    i = 0
    command = ""

    def number() -> float:
        nonlocal i
        value = float(tokens[i])
        i += 1
        return value

    def flag() -> int:
        """Arc flags can run into the next number with no separator."""
        nonlocal i
        token = tokens[i]
        if len(token) > 1 and token[0] in "01":
            tokens[i] = token[1:]
            return int(token[0])
        i += 1
        return int(float(token))

    while i < len(tokens):
        if tokens[i].isalpha():
            command = tokens[i]
            i += 1
            if command in "zZ":
                if points:
                    shapes.append(points)
                    points = []
                x, y = start_x, start_y
                last_kind = "z"
                continue
        relative = command.islower()
        kind = command.upper()
        base_x, base_y = (x, y) if relative else (0.0, 0.0)
        if kind == "M":
            if points:
                shapes.append(points)
            x, y = number() + base_x, number() + base_y
            start_x, start_y = x, y
            points = [(x, y)]
            command = "l" if relative else "L"
        elif kind == "L":
            x, y = number() + base_x, number() + base_y
            points.append((x, y))
        elif kind == "H":
            x = number() + base_x
            points.append((x, y))
        elif kind == "V":
            y = number() + base_y
            points.append((x, y))
        elif kind in ("C", "S"):
            if kind == "C":
                c1 = (number() + base_x, number() + base_y)
            else:
                c1 = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control and last_kind in "CS" else (x, y)
            c2 = (number() + base_x, number() + base_y)
            end = (number() + base_x, number() + base_y)
            for step in range(1, 13):
                t = step / 12
                u = 1 - t
                points.append((u ** 3 * x + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t ** 3 * end[0],
                               u ** 3 * y + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t ** 3 * end[1]))
            last_control = c2
            x, y = end
        elif kind in ("Q", "T"):
            if kind == "Q":
                c = (number() + base_x, number() + base_y)
            else:
                c = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control and last_kind in "QT" else (x, y)
            end = (number() + base_x, number() + base_y)
            for step in range(1, 11):
                t = step / 10
                u = 1 - t
                points.append((u * u * x + 2 * u * t * c[0] + t * t * end[0], u * u * y + 2 * u * t * c[1] + t * t * end[1]))
            last_control = c
            x, y = end
        elif kind == "A":
            rx, ry, angle = number(), number(), number()
            large, sweep = flag(), flag()
            end_x, end_y = number() + base_x, number() + base_y
            points.extend(_arc(x, y, rx, ry, angle, large, sweep, end_x, end_y))
            x, y = end_x, end_y
        else:
            i += 1
        last_kind = kind
    if points:
        shapes.append(points)
    return shapes


def draw(name: str, size: int, colour: Tuple[int, int, int, int], scale: int = 3) -> Image.Image:
    """The icon at ``size`` pixels, as an RGBA picture."""
    big = size * scale
    k = big / VIEW
    mask = Image.new("1", (big, big), 0)
    for path in _catalog()[name]:
        layer = Image.new("1", (big, big), 0)
        for polygon in _polygons(path):
            shape = Image.new("1", (big, big), 0)
            if len(polygon) >= 3:
                ImageDraw.Draw(shape).polygon([(px * k, py * k) for px, py in polygon], fill=1)
            layer = ImageChops.logical_xor(layer, shape)
        mask = ImageChops.logical_or(mask, layer)
    alpha = mask.convert("L").resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), colour[:3] + (0,))
    out.putalpha(alpha.point(lambda v: v * colour[3] // 255))
    return out
