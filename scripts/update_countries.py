"""Write src/trivium/phones.json and tests/fixtures/countries.json.

    uv run --no-project --with phonenumbers --with python-stdnum python scripts/update_countries.py

Trivium itself needs neither package. The phone data comes from Google's libphonenumber (Apache 2.0); the
examples of identification numbers are the ones in the documentation of python-stdnum.
"""

import importlib
import json
import re
from pathlib import Path

import phonenumbers as pn

ROOT = Path(__file__).parent.parent
STDNUM = {
    "AR": "ar.cuit", "AT": "at.vnr", "AU": "au.tfn", "BE": "be.nn", "BG": "bg.egn", "BR": "br.cpf", "CA": "ca.sin",
    "CH": "ch.ssn", "CL": "cl.rut", "CN": "cn.ric", "CZ": "cz.rc", "DE": "de.idnr", "DK": "dk.cpr", "DO": "do.cedula",
    "EC": "ec.ci", "EE": "ee.ik", "ES": "es.dni", "FI": "fi.hetu", "FR": "fr.nir", "GR": "gr.amka", "HR": "hr.oib",
    "ID": "id.nik", "IE": "ie.pps", "IL": "il.idnr", "IN": "in_.aadhaar", "IS": "is_.kennitala",
    "IT": "it.codicefiscale", "JP": "jp.in_", "LT": "lt.asmens", "MX": "mx.curp", "MY": "my.nric", "NL": "nl.bsn",
    "NO": "no.fodselsnummer", "NZ": "nz.ird", "PK": "pk.cnic", "PL": "pl.pesel", "PT": "pt.nif", "RO": "ro.cnp",
    "RU": "ru.inn", "SE": "se.personnummer", "SI": "si.emso", "SK": "sk.rc", "TH": "th.pin", "TR": "tr.tckimlik",
    "UA": "ua.rntrc", "US": "us.ssn", "ZA": "za.idnr",
}


def squeeze(pattern: str | None) -> str:
    pattern = re.sub(r"\s", "", pattern or "")
    return re.sub(r"(?<!\\)\((?!\?)", "(?:", pattern)  # no numbered groups: the plans are joined into one


def plans() -> dict:
    out = {}
    for region in sorted(pn.SUPPORTED_REGIONS):
        m = pn.PhoneMetadata.metadata_for_region(region)
        numbers = [squeeze(d.national_number_pattern) for d in (m.fixed_line, m.mobile) if d and d.national_number_pattern]
        out[region] = {"prefix": squeeze(m.national_prefix), "number": "|".join(dict.fromkeys(numbers))}
    return out


def phone_examples() -> dict:
    out = {}
    for region in sorted(pn.SUPPORTED_REGIONS):
        found = []
        for kind in (pn.PhoneNumberType.MOBILE, pn.PhoneNumberType.FIXED_LINE):
            if number := pn.example_number_for_type(region, kind):
                found.append([pn.format_number(number, f) for f in (
                    pn.PhoneNumberFormat.INTERNATIONAL, pn.PhoneNumberFormat.NATIONAL)])
        out[region] = found
    return out


def id_examples() -> dict:
    out = {}
    for country, name in STDNUM.items():
        module = importlib.import_module(f"stdnum.{name}")
        documented = re.findall(r"""validate\(['"]([^'"]+)['"]\)""", module.__doc__ or "")
        valid = [n for n in documented if module.is_valid(n)]
        out[country] = {"valid": valid, "invalid": [n for n in documented if not module.is_valid(n)]}
    return out


if __name__ == "__main__":
    (ROOT / "src/trivium/phones.json").write_text(json.dumps(plans(), indent=0) + "\n")
    (ROOT / "tests/fixtures/countries.json").write_text(json.dumps(
        {"phones": phone_examples(), "ids": id_examples()}, indent=1, ensure_ascii=False) + "\n")
