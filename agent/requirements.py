"""The form's answers, and the checkable requirements built from them.

Requirements are built by code, not by a model, so their keys are identical on every run: the
analyzer judges each one by key, and the scorer and evals compare them by key.
"""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

Diet = Literal["vegetarian", "vegan", "gluten_free", "halal"]
DIET_LABEL = {"vegetarian": "vegetarian", "vegan": "vegan", "gluten_free": "gluten-free", "halal": "halal"}

# US holidays when restaurant hours often differ (covers Nov 2026 to Dec 2027).
HOLIDAYS = {
    "2026-11-26": "Thanksgiving Day", "2026-12-24": "Christmas Eve", "2026-12-25": "Christmas Day",
    "2026-12-31": "New Year's Eve", "2027-01-01": "New Year's Day", "2027-01-18": "Martin Luther King Jr. Day",
    "2027-02-15": "Presidents' Day", "2027-05-31": "Memorial Day", "2027-06-19": "Juneteenth",
    "2027-07-04": "Independence Day", "2027-09-06": "Labor Day", "2027-11-25": "Thanksgiving Day",
    "2027-12-24": "Christmas Eve", "2027-12-25": "Christmas Day", "2027-12-31": "New Year's Eve",
}
LARGE_PARTY = 5


def mentions_holiday(text: str, date_str: str | None, holiday_name: str | None) -> bool:
    """Does evidence speak about this holiday? It must name it ("Christmas") or its date
    ("December 25th", "Dec 25", "12/25"). A bare "holiday" is not enough: "Holiday Parties" says
    nothing about opening hours. Shared by the analyzer and the eval grader so they can't disagree."""
    if not holiday_name:
        return False
    t = " ".join(re.sub(r"[^a-z0-9/ ]+", " ", text.lower()).split())
    forms = [holiday_name.lower().replace("'s", "").split(" day")[0].split(" eve")[0]]
    if date_str:
        d = date.fromisoformat(date_str)
        forms += [f"{d:%B} {d.day}".lower(), f"{d:%b} {d.day}".lower(), f"{d.month}/{d.day}"]
    return any(re.search(rf"\b{re.escape(f)}(st|nd|rd|th)?\b", t) for f in forms)


class PlanRequest(BaseModel):
    neighborhood: str = "Mission"
    near_lat: float | None = Field(None, description="Where the group is starting from, for distance.")
    near_lon: float | None = None
    near_label: str | None = None
    party_size: int = Field(ge=1, le=40)
    cuisines: list[str] = []
    diets: list[Diet] = []
    allergies: list[str] = []
    budget: Literal["$", "$$", "$$$", "$$$$"] | None = None
    style: str | None = None
    note: str | None = Field(None, max_length=500,
                             description="Free text: any special requirement, e.g. 'we're craving birria tacos'.")
    date: str | None = Field(None, description="YYYY-MM-DD")
    time: str | None = Field(None, description="HH:MM, 24-hour")


def holiday(req: PlanRequest) -> str | None:
    return HOLIDAYS.get(req.date or "")


def build_requirements(req: PlanRequest) -> list[dict]:
    reqs = []
    if req.party_size >= LARGE_PARTY:
        reqs.append({"key": "party", "text": f"can seat a group of {req.party_size} together", "hard": True})
    for d in req.diets:
        reqs.append({"key": f"diet_{d}", "text": f"has {DIET_LABEL[d]} options", "hard": True})
    if req.date:
        weekday = date.fromisoformat(req.date).strftime("%A")
        when = f"{weekday} {req.date}" + (f" at {req.time}" if req.time else "")
        h = holiday(req)
        reqs.append({"key": "open", "text": f"open on {when}" + (f" ({h})" if h else ""), "hard": True})
    if req.budget:
        reqs.append({"key": "budget", "text": f"typical main course within {req.budget}", "hard": True})
    if req.cuisines:
        # Hard: the knowledge-base search already filters on cuisine, so the web lane must not offer
        # Chinese food to someone who asked for Guamanian (eval closed_day, run 20261210-170556).
        reqs.append({"key": "cuisine", "text": "serves " + " or ".join(req.cuisines) + " food", "hard": True})
    if req.style:
        reqs.append({"key": "style", "text": f"{req.style} atmosphere", "hard": False})
    return reqs


MAX_DISHES = 3


def request_text(req: PlanRequest) -> str:
    """Everything the group wrote, for checking that a dish came from them."""
    return " ".join([req.note or "", *req.cuisines, req.style or ""]).lower()


def grounded_dishes(dishes: list[str], req: PlanRequest) -> tuple[list[str], list[str]]:
    """Keep a dish the model picked only if each of its words is in what the group wrote, so the
    model cannot add a dish nobody asked for ('something warm' -> 'pho'). Returns (kept, dropped)."""
    said = set(re.findall(r"[a-z0-9]+", request_text(req)))
    kept, dropped = [], []
    for d in dishes:
        w = re.findall(r"[a-z0-9]+", d.lower())
        ok = w and all(x in said or x.rstrip("s") in said or x + "s" in said for x in w)
        (kept if ok and d.lower() not in [k.lower() for k in kept] else dropped).append(d.strip())
    return kept[:MAX_DISHES], dropped + kept[MAX_DISHES:]


def dish_key(dish: str) -> str:
    return "dish_" + "_".join(re.findall(r"[a-z0-9]+", dish.lower()))


def dish_requirements(dishes: list[str]) -> list[dict]:
    """Soft: a craving ranks places, it never rules one out (only about half the menus are stored)."""
    return [{"key": dish_key(d), "text": f"has {d} on the menu", "hard": False} for d in dishes]
