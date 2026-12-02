"""ISO country and first-level subdivision choices for Care profiles."""

from functools import cache

import pycountry


def country_name(code):
    if code == "other":
        return "Other"
    country = pycountry.countries.get(alpha_2=code)
    return getattr(country, "common_name", country.name) if country else ""


@cache
def countries():
    return sorted(
        (
            {"code": country.alpha_2, "name": getattr(country, "common_name", country.name)}
            for country in pycountry.countries
        ),
        key=lambda item: item["name"].casefold(),
    )


@cache
def regions(country):
    divisions = pycountry.subdivisions.get(country_code=country) or ()
    return sorted(
        (
            {"code": division.code, "name": division.name}
            for division in divisions
            if not getattr(division, "parent_code", None)
        ),
        key=lambda item: item["name"].casefold(),
    )


def region_name(country, code):
    options = regions(country)
    for option in options:
        suffix = option["code"].split("-", 1)[1]
        if code.casefold() in {
            option["code"].casefold(),
            suffix.casefold(),
            option["name"].casefold(),
        }:
            return option["name"]
    return code
