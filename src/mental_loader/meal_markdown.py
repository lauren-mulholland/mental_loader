"""A small, line-oriented Markdown format used for meal plan drafts."""

import base64
import binascii
import re
from datetime import date
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from mental_loader.application import ApplicationError
from mental_loader.planner import Input

FORMAT = """Repeat the dinner section for each planned date in the same Monday–Sunday week.
Recipe URL, Recipe reference and Photo are optional. Omit any unavailable field.
For a reused recipe, use the plan ID and date returned by list_most_cooked_recipes.

## YYYY-MM-DD | Dinner name
Recipe URL: https://example.com/recipe
Recipe reference: PLAN_UUID:YYYY-MM-DD
Photo: filename.jpg | Short alt text
### Ingredients
- Pasta | 300 g
- Lemon | 2
### Method
1. Cook the pasta.
2. Toss with lemon.
"""


class PlanPhoto(Input):
    media_type: str = Field(pattern=r"^image/(jpeg|png|webp)$")
    base64: str = Field(min_length=16, max_length=700_000)

    @field_validator("base64")
    @classmethod
    def valid_base64(cls, value, info):
        try:
            content = base64.b64decode(value, validate=True)
        except binascii.Error as error:
            raise ValueError("Photo must be base64 encoded.") from error
        media_type = info.data.get("media_type")
        matches = {
            "image/jpeg": content.startswith(b"\xff\xd8\xff"),
            "image/png": content.startswith(b"\x89PNG\r\n\x1a\n"),
            "image/webp": content.startswith(b"RIFF") and content[8:12] == b"WEBP",
        }
        if not matches.get(media_type):
            raise ValueError("Photo bytes do not match the media type.")
        return value


def parse_markdown(markdown, photos):
    sections = re.split(r"(?m)^##\s+(?=\d{4}-\d{2}-\d{2}\s*\|)", markdown)
    if not 2 <= len(sections) <= 8:
        raise ApplicationError(
            422, "Use one dated dinner heading per day: ## YYYY-MM-DD | Dinner name."
        )
    meals = []
    used_photos = set()
    if any(
        not re.fullmatch(r"[^/\\\x00-\x1f]{1,120}", name) or name in {".", ".."} for name in photos
    ):
        raise ApplicationError(422, "Use simple photo filenames without folder paths.")
    for section in sections[1:]:
        heading, _, content = section.partition("\n")
        date_text, _, title = map(str.strip, heading.partition("|"))
        try:
            day = date.fromisoformat(date_text)
        except ValueError as error:
            raise ApplicationError(422, "A dinner date is invalid.") from error
        if not title or len(title) > 200:
            raise ApplicationError(422, "Each dinner needs a title of up to 200 characters.")
        meal = {
            "day": day.isoformat(),
            "title": title,
            "ingredients": [],
            "steps": [],
            "source_url": None,
            "reference": None,
            "photo": None,
        }
        group = None
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line == "### Ingredients":
                group = "ingredients"
            elif line == "### Method":
                group = "steps"
            elif line.startswith("Recipe URL:"):
                url = line.partition(":")[2].strip()
                try:
                    parsed = urlsplit(url)
                    valid = parsed.scheme == "https" and parsed.hostname and not parsed.username
                except ValueError:
                    valid = False
                if not valid:
                    raise ApplicationError(422, "Recipe links must use HTTPS.")
                meal["source_url"] = url
            elif line.startswith("Recipe reference:"):
                meal["reference"] = line.partition(":")[2].strip()
            elif line.startswith("Photo:"):
                name, _, alt = map(str.strip, line.partition(":")[2].partition("|"))
                if name not in photos or not alt or len(alt) > 200:
                    raise ApplicationError(
                        422, "A recipe photo needs a supplied file and short alt text."
                    )
                meal["photo"] = {"name": name, "alt": alt}
                used_photos.add(name)
            elif group == "ingredients" and line.startswith("- "):
                name, _, amount = map(str.strip, line[2:].partition("|"))
                if not name or len(name) > 120 or len(amount) > 80:
                    raise ApplicationError(
                        422, "Use a short ingredient name and quantity separated by |."
                    )
                meal["ingredients"].append({"name": name, "amount": amount})
            elif group == "steps":
                meal["steps"].append(re.sub(r"^(?:\d+\.\s+|-\s+)", "", line))
            else:
                raise ApplicationError(422, "Use Ingredients and Method headings for each recipe.")
        if not meal["ingredients"]:
            raise ApplicationError(422, "Each dinner needs an ingredient list for grocery review.")
        meals.append(meal)
    if set(photos) != used_photos:
        raise ApplicationError(422, "Every supplied photo must be referenced by a dinner.")
    days = [date.fromisoformat(meal["day"]) for meal in meals]
    weeks = {day.toordinal() - day.weekday() for day in days}
    if len(weeks) != 1 or len(set(days)) != len(days):
        raise ApplicationError(422, "Use one dinner per day in a single Monday-to-Sunday week.")
    return date.fromordinal(weeks.pop()), sorted(meals, key=lambda meal: meal["day"])
