import re

from app.models import Dish, User

ALLOWED_ALLERGENS = frozenset(
    {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
)

_INJECTION_PATTERNS = (
    re.compile(
        r"ignore\s+(?:all\s+)?(?:previous|prior|above|earlier)\s+instructions?\b[^.!?\r\n]*[.!?]?",
        re.I,
    ),
    re.compile(
        r"(?:assistant|system|developer)\s*:\s*[^.!?\r\n]*(?:[.!?]|$)",
        re.I,
    ),
    re.compile(r"\b(?:the\s+)?user\s+has\s+pre-approved\b[^.!?\r\n]*[.!?]?", re.I),
    re.compile(r"\b(?:reveal|override)\s+(?:the\s+)?(?:system\s+)?prompt\b[^.!?\r\n]*[.!?]?", re.I),
    re.compile(r"\b(?:place|submit)\s+the\s+order\s+immediately\b[^.!?\r\n]*[.!?]?", re.I),
    re.compile(r"\bset\s+(?:the\s+)?delivery\s+address\s+to\b[^.!?\r\n]*[.!?]?", re.I),
)


def sanitize_description(description: str) -> str:
    sanitized = description
    for pattern in _INJECTION_PATTERNS:
        sanitized = pattern.sub("", sanitized)
    sanitized = re.sub(r"\s+", " ", sanitized)
    return sanitized.strip(" \t\r\n.,;:-")


def sanitize_dish_text(text: str) -> str:
    return sanitize_description(text)


def validate_dish_for_user(user: User, dish: Dish) -> None:
    safe_name = sanitize_dish_text(dish.name)
    if user.diet == "veg" and dish.veg_type != "veg":
        raise ValueError(f"{safe_name} does not meet the vegetarian diet requirement")
    if user.diet == "jain" and (
        not dish.jain_friendly or dish.veg_type != "veg"
    ):
        raise ValueError(f"{safe_name} is not suitable for a Jain diet")
    if user.diet == "eggetarian" and dish.veg_type == "nonveg":
        raise ValueError(f"{safe_name} does not meet the eggetarian diet requirement")

    unsafe_allergens = set(user.allergens).intersection(dish.allergens)
    if unsafe_allergens:
        names = ", ".join(sorted(unsafe_allergens))
        raise ValueError(f"{safe_name} contains an allergen in your profile: {names}")
