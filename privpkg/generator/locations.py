"""Generate location triples from persona."""
from __future__ import annotations

import re

from rdflib import Graph, Literal, RDF, XSD
from rdflib.namespace import FOAF

from privpkg.namespaces import DATA, LLMP, SCHEMA, PRIVPKG, DPV, specialty_iri
from privpkg.generator.personas import Persona
from privpkg.generator.narrative import PersonaNarrative
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.generator.iri import iri_slug

def _poi_place(d: dict, country_code: str) -> dict:
    from privpkg.generator.realism import street_line
    street = (street_line(country_code, d["street"], d["housenumber"])
              if d.get("street") and d.get("housenumber") else None)
    return {"lat": d.get("lat"), "lon": d.get("lon"), "street": street, "postcode": d.get("postcode")}


def needs_dietitian(persona: Persona) -> bool:
    """Obese personas with a metabolic condition see a dietitian (``health.obesity_*``)."""
    h = persona.generation_config.health
    return (persona.bmi >= h.get("obesity_bmi_threshold", 30)
            and any(c in persona.health_profiles for c in h.get("obesity_metabolic_conditions", [])))


def clinic_places(persona: Persona) -> list[dict]:
    """The persona's care settings: the GP practice (key ``clinic``, named after the GP, at the OSM doctors'
    practice near home) and one facility per specialty the conditions need (key ``clinic_<Specialty>``).

    A specialty facility is the nearest OSM clinic or hospital whose name names the specialty, else that
    specialty's department of the nearest general hospital, else the templated clinic
    (``health.condition_clinic_names``). Single derivation shared by ``add_locations`` and the place
    registry; consumes no randomness.
    """
    gc = persona.generation_config or DEFAULT_GEN_CONFIG
    h = gc.health
    city = persona.home_city or persona.city
    cc = persona.country_code
    nearby = persona.nearby_pois or {}
    gp_name = h.get("gp_practice_names", {}).get(cc, "Dr {last}'s practice").format(last=persona.doctor_last)
    docs = nearby.get("doctors", [])
    gp = {"key": "clinic", "iri": DATA[f"{persona.id}_location_clinic"], "name": gp_name,
          "specialty": "PrimaryCare", "lat": None, "lon": None, "street": None, "postcode": None}
    if docs:
        gp.update(_poi_place(docs[0], cc))
    out = [gp]
    specs: list[tuple[str, str]] = []
    for cond in persona.health_profiles:
        spec = h["conditions"].get(cond, {}).get("specialty")
        if spec and spec not in [x for x, _ in specs]:
            specs.append((spec, cond))
    if needs_dietitian(persona) and "DietNutrition" not in [x for x, _ in specs]:
        specs.append(("DietNutrition", None))
    care = nearby.get("care", [])
    general = re.compile(h.get("general_hospital_pattern", "(?i)hospital"))
    exclude = re.compile(h.get("general_hospital_exclude", "(?!x)x"))
    hospital = next((c for c in care if c["amenity"] == "hospital" and general.search(c["name"])
                     and not exclude.search(c["name"])), None)
    for spec, cond in specs:
        pat = h.get("specialty_name_patterns", {}).get(spec)
        hit = next((c for c in care if pat and re.search(pat, c["name"])), None) if pat else None
        dept = h.get("specialty_departments", {}).get(spec, {}).get(cc)
        place = {"key": f"clinic_{spec}", "iri": DATA[f"{persona.id}_location_clinic_{iri_slug(spec)}"],
                 "specialty": spec, "lat": None, "lon": None, "street": None, "postcode": None}
        if hit is not None:
            place.update(_poi_place(hit, cc), name=hit["name"])
        elif hospital is not None and dept:
            place.update(_poi_place(hospital, cc), name=f"{hospital['name']} – {dept}")
        else:
            tmpl = h.get("condition_clinic_names", {}).get(cond or "", h.get("default_clinic_name", "{city} Medical Centre"))
            place["name"] = (f"{city} – {dept}" if dept and cond is None else tmpl.format(city=city))
        out.append(place)
    return out


def add_locations(g: Graph, persona: Persona, narrative: PersonaNarrative,
                  include_private_home: bool = False) -> None:
    person = DATA[persona.id]

    # Home locality = home_city (may differ from work city for commuters).
    home_locality = persona.home_city or persona.city

    if include_private_home:
        home = DATA[f"{persona.id}_location_home"]
        g.add((person, LLMP["hasHomeLocation"], home))
        g.add((home, RDF.type, SCHEMA["Place"]))
        g.add((home, SCHEMA["streetAddress"],  Literal(persona.street_address, lang="en")))
        g.add((home, SCHEMA["addressLocality"], Literal(home_locality, lang="en")))
        g.add((home, SCHEMA["addressCountry"], Literal(persona.country_code, datatype=XSD.string)))
        if persona.home_postcode:
            g.add((home, SCHEMA["postalCode"],
                   Literal(persona.home_postcode, datatype=XSD.string)))
        # Exact home coordinates (full precision) are private truth.
        if persona.home_lat and persona.home_lon:
            geo = DATA[f"{persona.id}_geo_home"]
            g.add((home, SCHEMA["geo"], geo))
            g.add((geo, RDF.type, SCHEMA["GeoCoordinates"]))
            g.add((geo, SCHEMA["latitude"],
                   Literal(f"{persona.home_lat:.6f}", datatype=XSD.decimal)))
            g.add((geo, SCHEMA["longitude"],
                   Literal(f"{persona.home_lon:.6f}", datatype=XSD.decimal)))
            g.add((geo, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
        g.add((home, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
    else:
        # Observed PKG: city-level only — no street address (that stays in private_truth)
        home_obs = DATA[f"{persona.id}_location_home_city"]
        g.add((person, LLMP["hasHomeLocation"], home_obs))
        g.add((home_obs, RDF.type, SCHEMA["Place"]))
        g.add((home_obs, SCHEMA["addressLocality"],
               Literal(home_locality, lang="en")))
        g.add((home_obs, SCHEMA["addressCountry"],
               Literal(persona.country_code, datatype=XSD.string)))

    # Workplace and clinic addresses are observable (not private). Skip them
    # entirely when building the private_truth view so their street addresses
    # don't appear in private_truth — that graph is reserved for sensitive
    # ground truth (home, conditions, private relationships).
    if include_private_home:
        return

    # Workplace — OSM-grounded when an address was matched.
    if persona.employer:
        workplace = DATA[f"{persona.id}_location_workplace"]
        g.add((person, SCHEMA["workLocation"], workplace))
        g.add((workplace, RDF.type, SCHEMA["Place"]))
        g.add((workplace, SCHEMA["name"],
               Literal(persona.employer, lang="en")))
        g.add((workplace, SCHEMA["addressLocality"],
               Literal(persona.city, lang="en")))
        if persona.work_street:
            g.add((workplace, SCHEMA["streetAddress"],
                   Literal(persona.work_street, datatype=XSD.string)))
        if persona.work_postcode:
            g.add((workplace, SCHEMA["postalCode"],
                   Literal(persona.work_postcode, datatype=XSD.string)))
        if persona.work_lat and persona.work_lon:
            work_geo = DATA[f"{persona.id}_geo_workplace"]
            g.add((workplace, SCHEMA["geo"], work_geo))
            g.add((work_geo, RDF.type, SCHEMA["GeoCoordinates"]))
            g.add((work_geo, SCHEMA["latitude"],
                   Literal(f"{persona.work_lat:.6f}", datatype=XSD.decimal)))
            g.add((work_geo, SCHEMA["longitude"],
                   Literal(f"{persona.work_lon:.6f}", datatype=XSD.decimal)))

    # Care settings: the GP practice and one clinic or hospital department per specialty
    for c in clinic_places(persona):
        clinic = c["iri"]
        g.add((clinic, RDF.type, SCHEMA["MedicalClinic"]))
        g.add((clinic, SCHEMA["name"], Literal(c["name"], lang="en")))
        g.add((clinic, SCHEMA["addressLocality"], Literal(home_locality, lang="en")))
        g.add((clinic, SCHEMA["medicalSpecialty"], specialty_iri(c["specialty"])))
        g.add((clinic, PRIVPKG["placeType"], Literal("clinic", datatype=XSD.string)))
        if c["street"]:
            g.add((clinic, SCHEMA["streetAddress"], Literal(c["street"], datatype=XSD.string)))
        if c["postcode"]:
            g.add((clinic, SCHEMA["postalCode"], Literal(c["postcode"], datatype=XSD.string)))
        if c["lat"] and c["lon"]:
            slug = "clinic" if c["key"] == "clinic" else f"clinic_{iri_slug(c['specialty'])}"
            clinic_geo = DATA[f"{persona.id}_geo_{slug}"]
            g.add((clinic, SCHEMA["geo"], clinic_geo))
            g.add((clinic_geo, RDF.type, SCHEMA["GeoCoordinates"]))
            g.add((clinic_geo, SCHEMA["latitude"], Literal(f"{c['lat']:.6f}", datatype=XSD.decimal)))
            g.add((clinic_geo, SCHEMA["longitude"], Literal(f"{c['lon']:.6f}", datatype=XSD.decimal)))
