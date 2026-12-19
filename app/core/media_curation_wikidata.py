"""Content ratings from Wikidata, the source Curation asks after TMDb (movies only).

Wikidata needs no key and its data is CC0. It has ratings for tens of thousands of
films but almost no series. A rating there is an item (Q20644796 is "FSK 12"), so
each country keeps a fixed table of the items it knows, written like TMDb writes
them. Any other item (old systems, the CNC "warning", "X" or banned) is ignored.
"""

from __future__ import annotations

import re

import requests

SPARQL_URL = "https://query.wikidata.org/sparql"
USER_AGENT = "VODUM-Curation/1.0 (https://github.com/Nexius2/VODUM)"
TIMEOUT = (5, 15)

# country: (Wikidata property, {item: rating as TMDb writes it})
RATINGS = {
    "US": ("P1657", {"Q18665330": "G", "Q18665334": "PG", "Q18665339": "PG-13", "Q18665344": "R",
                     "Q18665349": "NC-17"}),
    "FR": ("P2758", {"Q23817729": "U", "Q23817740": "12", "Q23817741": "16", "Q23817742": "18"}),
    "DE": ("P1981", {"Q20644794": "0", "Q20644795": "6", "Q20644796": "12", "Q20644797": "16", "Q20644798": "18"}),
    "ES": ("P3306", {"Q27253939": "A", "Q27253957": "A", "Q27253940": "7", "Q27253945": "12", "Q27253947": "16",
                     "Q27253952": "18"}),
    "GB": ("P2629", {"Q23301853": "U", "Q23301854": "PG", "Q23301855": "12A", "Q23301856": "12", "Q4550895": "15",
                     "Q4557532": "18", "Q7274429": "R18"}),
    "CA": ("P6657", {"Q62383722": "G", "Q62383683": "PG", "Q62383650": "14A", "Q62383151": "18A"}),
    "AU": ("P3156", {"Q26708075": "G", "Q26708076": "PG", "Q26708077": "M", "Q26708078": "MA15+",
                     "Q26708079": "R18+"}),
    "IE": ("P7573", {"Q74434523": "G", "Q74434526": "PG", "Q74434531": "12A", "Q74434535": "15A", "Q74434540": "16",
                     "Q74434545": "18"}),
    "NZ": ("P7327", {"Q57737154": "G", "Q57737319": "PG", "Q66812880": "M", "Q66812892": "R13", "Q66812927": "R16",
                     "Q66813043": "R18"}),
    "NL": ("P2684", {"Q23649980": "AL", "Q23649981": "6", "Q23649982": "9", "Q23649983": "12", "Q83154238": "14",
                     "Q23649984": "16", "Q83154241": "18"}),
}
_COUNTRY_OF_PROPERTY = {prop: country for country, (prop, _) in RATINGS.items()}
_ENTITY = re.compile(r"^http://www\.wikidata\.org/entity/(Q\d+)$")
_PROPERTY = re.compile(r"^http://www\.wikidata\.org/prop/direct/(P\d+)$")


def build_query(imdb_id=None, tmdb_id=None):
    """The SPARQL query for one film, or None without a valid id."""
    imdb_id = str(imdb_id or "").strip().lower()
    tmdb_id = str(tmdb_id or "").strip()
    found = []
    if re.fullmatch(r"tt\d{1,10}", imdb_id):
        found.append(f'{{ ?item wdt:P345 "{imdb_id}" }}')
    if re.fullmatch(r"\d{1,10}", tmdb_id):
        found.append(f'{{ ?item wdt:P4947 "{tmdb_id}" }}')
    if not found:
        return None
    properties = " ".join(f"wdt:{prop}" for prop, _ in RATINGS.values())
    return ("PREFIX wdt: <http://www.wikidata.org/prop/direct/> "
            f"SELECT DISTINCT ?p ?v WHERE {{ {' UNION '.join(found)} "
            f"VALUES ?p {{ {properties} }} ?item ?p ?v . }}")


def parse_ratings(payload):
    """{country: [ratings]} from a SPARQL JSON answer, keeping only known items."""
    result = {}
    bindings = ((payload or {}).get("results") or {}).get("bindings") or []
    for binding in bindings:
        prop = _PROPERTY.match(str((binding.get("p") or {}).get("value") or ""))
        item = _ENTITY.match(str((binding.get("v") or {}).get("value") or ""))
        if not prop or not item:
            continue
        country = _COUNTRY_OF_PROPERTY.get(prop.group(1))
        value = RATINGS[country][1].get(item.group(1)) if country else None
        if value and value not in result.setdefault(country, []):
            result[country].append(value)
    return {country: values for country, values in result.items() if values}


def film_ratings(imdb_id=None, tmdb_id=None, session=None):
    """{country: [ratings]} for one film. Raises requests.RequestException or ValueError on failure."""
    query = build_query(imdb_id, tmdb_id)
    if query is None:
        return {}
    http = session or requests.Session()
    try:
        response = http.get(SPARQL_URL, params={"query": query, "format": "json"}, timeout=TIMEOUT,
                            headers={"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"})
        response.raise_for_status()
        return parse_ratings(response.json())
    finally:
        if session is None:
            http.close()
