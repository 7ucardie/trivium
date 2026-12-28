"""Phone numbers written without a country code, and national identification numbers, per country.

Every country is checked, but worldwide about 30% of all nine-digit numbers are valid somewhere. So a
number counts when its shape gives it away, or when a word such as "id" or "tel" stands before it. For the
countries in `sensitivity.countries` a valid number is enough.

phones.json holds the number plans, taken from libphonenumber by scripts/update_countries.py.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from importlib.resources import files


def _digits(s: str) -> list[int]:
    return [int(c) for c in s if c.isdigit()]


def _weighted(d: list[int], weights: str) -> int:
    return sum(n * int(w) for n, w in zip(d, weights))


def _luhn(d: list[int]) -> bool:
    return sum(n if i % 2 == 0 else (n * 2 - 9 if n > 4 else n * 2) for i, n in enumerate(reversed(d))) % 10 == 0


def _mod11_10(d: list[int]) -> bool:
    """ISO 7064 mod 11,10."""
    check = 5
    for n in d:
        check = ((check or 10) * 2 % 11 + n) % 10
    return check == 1


def _date(day: int, month: int) -> bool:
    return 1 <= day <= 31 and 1 <= month <= 12


def _num(d: list[int], start: int, end: int) -> int:
    return int("".join(map(str, d[start:end])))


def _at(s):
    d = _digits(s)
    return d[0] != 0 and (_weighted(d[:3], "379") + _weighted(d[4:], "584216")) % 11 == d[3] and _date(_num(d, 4, 6), (_num(d, 6, 8) - 1) % 12 + 1)


def _be(s):
    d = _digits(s)
    n, check = _num(d, 0, 9), _num(d, 9, 11)
    return _num(d, 2, 4) % 20 <= 12 and check in (97 - n % 97, 97 - (2 * 10**9 + n) % 97)


def _bg(s):
    d = _digits(s)
    return _date(_num(d, 4, 6), _num(d, 2, 4) % 20) and (
        2*d[0] + 4*d[1] + 8*d[2] + 5*d[3] + 10*d[4] + 9*d[5] + 7*d[6] + 3*d[7] + 6*d[8]) % 11 % 10 == d[9]


def _br(s):
    d = _digits(s)
    if len(set(d)) == 1:
        return False
    a = sum((10 - i) * d[i] for i in range(9)) * 10 % 11 % 10
    b = sum((11 - i) * d[i] for i in range(10)) * 10 % 11 % 10
    return d[9:] == [a, b]


def _ch(s):
    d = _digits(s)
    return (sum(d[::2]) + 3 * sum(d[1::2])) % 10 == 0


def _cz(s):
    d = _digits(s)
    month = _num(d, 2, 4) % 50
    return _date(_num(d, 4, 6), month - 20 if month > 20 else month) and _num(d, 0, 9) % 11 % 10 == d[9]


def _de(s):
    d = _digits(s)
    counts = sorted(d[:10].count(n) for n in set(d[:10]))
    return d[0] != 0 and counts[-1] in (2, 3) and counts.count(1) == len(counts) - 1 and _mod11_10(d)


def _dk(s):
    d = _digits(s)
    return _date(_num(d, 0, 2), _num(d, 2, 4))


def _ee(s):
    d = _digits(s)
    check = _weighted(d, "1234567891") % 11
    if check == 10:
        check = _weighted(d, "3456789123") % 11 % 10
    return 1 <= d[0] <= 8 and _date(_num(d, 5, 7), _num(d, 3, 5)) and check == d[10]


def _es(s):
    s = re.sub(r"[ .-]", "", s.upper())
    number = s[:-1].translate(str.maketrans("XYZ", "012"))
    return "TRWAGMYFPDXBNJZSQVHLCKE"[int(number) % 23] == s[-1]


def _fi(s):
    return _date(int(s[:2]), int(s[2:4])) and "0123456789ABCDEFHJKLMNPRSTUVWXY"[int(s[:6] + s[7:10]) % 31] == s[10].upper()


def _fr(s):
    s = re.sub(r"[ .-]", "", s.upper()).replace("2A", "19", 1).replace("2B", "18", 1)
    return s.isdigit() and 97 - int(s[:13]) % 97 == int(s[13:])


def _gr(s):
    d = _digits(s)
    return _date(_num(d, 0, 2), _num(d, 2, 4)) and _luhn(d)


def _ie(s):
    s = s.replace(" ", "").upper()
    extra = "WABCDEFGHI".find(s[8]) if len(s) > 8 else 0
    return "WABCDEFGHIJKLMNOPQRSTUV"[(sum((8 - i) * int(s[i]) for i in range(7)) + 9 * max(extra, 0)) % 23] == s[7]


def _is(s):
    d = _digits(s)
    return _date(_num(d, 0, 2) % 40, _num(d, 2, 4)) and d[9] in (0, 8, 9) and (_weighted(d, "32765432") + d[8]) % 11 == 0


_IT_ODD = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                   [1, 0, 5, 7, 9, 13, 15, 17, 19, 21] * 2 + [2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]))


def _it(s):
    s = s.replace(" ", "").upper()
    total = sum(_IT_ODD[c] if i % 2 == 0 else (int(c) if c.isdigit() else ord(c) - 65) for i, c in enumerate(s[:15]))
    return chr(65 + total % 26) == s[15]


def _lv(s):
    d = _digits(s)
    if d[:2] == [3, 2]:
        return "-" in s  # issued since 2017, without a check digit
    total = sum(w * n for w, n in zip((10, 5, 8, 4, 2, 1, 6, 3, 7, 9), d))
    return _date(_num(d, 0, 2), _num(d, 2, 4)) and (1 + total) % 11 % 10 == d[10]


def _no(s):
    d = _digits(s)
    return (_date(_num(d, 0, 2) % 40, _num(d, 2, 4) % 40) and (_weighted(d, "376189452") + d[9]) % 11 == 0
            and (_weighted(d, "5432765432") + d[10]) % 11 == 0)


def _pl(s):
    d = _digits(s)
    return _date(_num(d, 4, 6), _num(d, 2, 4) % 20) and (_weighted(d, "1379137913") + d[10]) % 10 == 0


def _pt(s):
    d = _digits(s)
    return d[0] in (1, 2, 3) and (11 - sum((9 - i) * d[i] for i in range(8)) % 11) % 11 % 10 == d[8]


def _ro(s):
    d = _digits(s)
    return d[0] != 0 and _date(_num(d, 5, 7), _num(d, 3, 5)) and _weighted(d, "279146358279") % 11 in (
        (d[12],) if d[12] != 1 else (1, 10))


def _se(s):
    d = _digits(s)[-10:]
    return _date(_num(d, 4, 6) % 60, _num(d, 2, 4)) and _luhn(d)


def _si(s):
    d = _digits(s)
    return _date(_num(d, 0, 2), _num(d, 2, 4)) and (-_weighted(d, "765432765432")) % 11 % 10 == d[12]


def _tr(s):
    d = _digits(s)
    return d[0] != 0 and (7 * sum(d[0:9:2]) - sum(d[1:8:2])) % 10 == d[9] and sum(d[:10]) % 10 == d[10]


def _us(s):
    a, b, c = re.split("[- ]", s)
    return a not in ("000", "666") and a < "900" and b != "00" and c != "0000"


def _nl(s):
    d = _digits(s)
    return any(d) and (_weighted(d, "98765432") - d[8]) % 11 == 0


def _ar(s):
    d = _digits(s)
    return [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 0][11 - _weighted(d, "5432765432") % 11] == d[10]


def _au(s):
    d = _digits(s)
    return any(d) and sum(n * w for n, w in zip(d, (1, 4, 3, 7, 5, 8, 6, 9, 10))) % 11 == 0


def _cl(s):
    s = re.sub(r"[.-]", "", s).upper()
    return "0123456789K0"[(11 - sum(int(c) * (i % 6 + 2) for i, c in enumerate(reversed(s[:-1]))) % 11)] == s[-1]


def _cn(s):
    return _date(int(s[12:14]), int(s[10:12])) and s[6:8] in ("18", "19", "20") and "10X98765432"[
        sum(int(c) * (2 ** (17 - i) % 11) for i, c in enumerate(s[:17])) % 11] == s[17].upper()


def _ec(s):
    d = _digits(s)
    return (1 <= _num(d, 0, 2) <= 24 or _num(d, 0, 2) == 30) and d[2] <= 6 and _luhn(d)


def _id(s):
    d = _digits(s)
    return _date(_num(d, 6, 8) % 40, _num(d, 8, 10))


_V_MUL = [[(a + b) % 5 if a < 5 and b < 5 else (a + b - 5) % 5 + 5 if a < 5 else (a - b) % 5 + 5 if b < 5
           else (a - b) % 5 for b in range(10)] for a in range(10)]
_V_PERM = [list(range(10)), [1, 5, 7, 6, 2, 8, 3, 0, 9, 4]]
while len(_V_PERM) < 8:
    _V_PERM.append([_V_PERM[-1][n] for n in _V_PERM[1]])


def _in(s):
    """Aadhaar: Verhoeff."""
    d, check = _digits(s), 0
    for i, n in enumerate(reversed(d)):
        check = _V_MUL[check][_V_PERM[i % 8][n]]
    return d[0] > 1 and d != d[::-1] and check == 0


def _jp(s):
    d = _digits(s)
    return len(set(d)) > 1 and (11 - _weighted(d, "65432765432") % 11) % 11 % 10 == d[11]


def _kr(s):
    d = _digits(s)
    return _date(_num(d, 4, 6), _num(d, 2, 4))


def _mx(s):
    order = "0123456789ABCDEFGHIJKLMNÑOPQRSTUVWXYZ"
    s = s.upper()
    return _date(int(s[8:10]), int(s[6:8])) and -sum(order.index(c) * (18 - i) for i, c in enumerate(s[:17])) % 10 == int(s[17])


def _nz(s):
    d = _digits(s)
    base = [0] * (9 - len(d)) + d
    check = -_weighted(base, "32765432") % 11
    if check == 10:
        check = -_weighted(base, "74325276") % 11
    return 10_000_000 < _num(d, 0, len(d)) < 150_000_000 and check == d[-1]


def _ru(s):
    d = _digits(s)
    return any(d) and sum(n * w for n, w in zip(d, (7, 2, 4, 10, 3, 5, 9, 4, 6, 8))) % 11 % 10 == d[10] and sum(
        n * w for n, w in zip(d, (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8))) % 11 % 10 == d[11]


def _th(s):
    d = _digits(s)
    return d[0] != 0 and (11 - sum((13 - i) * d[i] for i in range(12)) % 11) % 10 == d[12]


def _tw(s):
    n = "ABCDEFGHJKLMNPQRSTUVXYWZIO".index(s[0].upper()) + 10
    return (n // 10 + n % 10 * 9 + _weighted(_digits(s[1:]), "87654321") + int(s[9])) % 10 == 0


def _ua(s):
    d = _digits(s)
    return any(d) and sum(n * w for n, w in zip(d, (-1, 5, 7, 9, 4, 6, 10, 5, 7))) % 11 % 10 == d[9]


def _za(s):
    d = _digits(s)
    return _date(_num(d, 4, 6), _num(d, 2, 4)) and d[10] in (0, 1) and _luhn(d)


def _any(s):
    return True


# Country, name, shape, check and when the shape gives the number away by itself: always (True), never
# (False), or when written with its separators (SEP).
SEP = re.compile(r"[-./+ ]")
_IDS = [
    ("AR", "cuit", r"(?:20|23|24|27)(?:\d{9}|-\d{8}-\d)", _ar, SEP),
    ("AT", "vsnr", r"\d{4} ?\d{6}", _at, False),
    ("AU", "tfn", r"\d{9}|\d{3} \d{3} \d{3}", _au, False),
    ("BE", "rijksregister", r"\d{11}|\d{2}[. ]\d{2}[. ]\d{2}[- ]\d{3}[. ]\d{2}", _be, SEP),
    ("BG", "egn", r"\d{10}", _bg, False),
    ("BR", "cpf", r"\d{11}|\d{3}\.\d{3}\.\d{3}-\d{2}", _br, SEP),
    ("CA", "sin", r"[1-79]\d{8}|[1-79]\d{2}(?: \d{3} \d{3}|-\d{3}-\d{3})", lambda s: _luhn(_digits(s)), False),
    ("CH", "ahv", r"756\d{10}|756\.\d{4}\.\d{4}\.\d{2}", _ch, True),
    ("CL", "rut", r"\d{7,8}-[\dKk]|\d{1,2}\.\d{3}\.\d{3}-[\dKk]", _cl, re.compile(r"\.")),
    ("CN", "resident-id", r"[1-9]\d{16}[\dXx]", _cn, True),
    ("CZ", "rodne-cislo", r"\d{6}/?\d{4}", _cz, SEP),
    ("DE", "steuer-id", r"\d{11}|\d{2} \d{3} \d{3} \d{3}", _de, SEP),
    ("DK", "cpr", r"\d{6}-\d{4}", _dk, True),
    ("DO", "cedula", r"\d{11}|\d{3}-\d{7}-\d", lambda s: _luhn(_digits(s)), SEP),
    ("EC", "cedula", r"\d{10}|\d{9}-\d", _ec, False),
    ("EE", "isikukood", r"\d{11}", _ee, False),
    ("ES", "dni", r"(?:\d{8}|\d{2}\.\d{3}\.\d{3}|[XYZxyz][- ]?\d{7})[- ]?[A-Za-z]", _es, True),
    ("FI", "hetu", r"\d{6}[-+A-FU-Ya-fu-y]\d{3}[0-9A-Za-z]", _fi, True),
    ("FR", "nir", r"[1-478] ?\d{2} ?\d{2} ?(?:\d{2}|2[ABab]) ?\d{3} ?\d{3} ?\d{2}", _fr, True),
    ("GB", "nino", r"(?!BG|GB|NK|KN|TN|NT|ZZ)[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z] ?\d{2} ?\d{2} ?\d{2} ?[A-D]", _any, True),
    ("GR", "amka", r"\d{11}", _gr, False),
    ("HR", "oib", r"\d{11}", lambda s: _mod11_10(_digits(s)), False),
    ("ID", "nik", r"[1-9]\d{15}", _id, False),
    ("IE", "pps", r"\d{7}[A-Wa-w][A-IWTa-iwt]?", _ie, False),
    ("IL", "teudat-zehut", r"\d{9}|\d{7,8}-\d", lambda s: _luhn(_digits(s)), False),
    ("IN", "aadhaar", r"[2-9]\d{11}|[2-9]\d{3} \d{4} \d{4}", _in, False),
    ("IN", "pan", r"[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]", _any, True),
    ("IS", "kennitala", r"\d{6}-?\d{4}", _is, SEP),
    ("IT", "codice-fiscale", r"[A-Za-z]{6}[0-9L-NP-Vl-np-v]{2}[A-EHLMPR-Ta-ehlmpr-t][0-9L-NP-Vl-np-v]{2}[A-Za-z][0-9L-NP-Vl-np-v]{3}[A-Za-z]", _it, True),
    ("JP", "my-number", r"\d{12}|\d{4}[- ]\d{4}[- ]\d{4}", _jp, False),
    ("KR", "rrn", r"\d{6}-[1-8]\d{6}", _kr, True),
    ("LT", "asmens-kodas", r"\d{11}", _ee, False),
    ("LV", "personas-kods", r"\d{6}-?\d{5}", _lv, SEP),
    ("MX", "curp", r"[A-Za-z]{4}\d{6}[HMXhmx][A-Za-z]{5}[A-Za-z0-9]\d", _mx, True),
    ("MY", "nric", r"\d{6}-\d{2}-\d{4}", _kr, True),
    ("NL", "bsn", r"\d{9}|\d{4}(?:\.\d{2}\.| \d{2} )\d{3}", _nl, False),
    ("NO", "fodselsnummer", r"\d{6} ?\d{5}", _no, True),
    ("NZ", "ird", r"\d{8,9}|\d{2,3}-\d{3}-\d{3}|\d{7,8}-\d", _nz, False),
    ("PK", "cnic", r"[1-7]\d{4}-\d{7}-\d", _any, True),
    ("PL", "pesel", r"\d{11}", _pl, False),
    ("PT", "nif", r"\d{9}|\d{3} \d{3} \d{3}", _pt, False),
    ("RO", "cnp", r"\d{13}", _ro, True),
    ("RU", "inn", r"\d{12}", _ru, False),
    ("SE", "personnummer", r"(?:\d{2})?\d{6}[-+]?\d{4}", _se, SEP),
    ("SK", "rodne-cislo", r"\d{6}/?\d{4}", _cz, SEP),
    ("TH", "id-card", r"\d{13}|\d-\d{4}-\d{5}-\d{2}-\d", _th, SEP),
    ("TR", "kimlik", r"\d{11}", _tr, False),
    ("TW", "id-card", r"[A-Za-z][1289]\d{8}", _tw, False),
    ("UA", "rnokpp", r"\d{10}", _ua, False),
    ("US", "ssn", r"\d{3}-\d{2}-\d{4}", _us, True),
    ("ZA", "id-number", r"\d{13}", _za, True),
] + [(c, "jmbg", r"\d{13}", _si, True) for c in ("BA", "ME", "MK", "RS", "SI")]
IDS = [(c, name, re.compile(rf"(?<![\w.,+-])(?:{shape})(?![\w-]|[.,]\d)"), check, strong)
       for c, name, shape, check, strong in _IDS]
ID_COUNTRIES = {row[0] for row in _IDS}

# A word before a number that says what it is, at most 40 characters earlier on the same line.
_ID_LABEL = re.compile(
    r"(?i)(?:(?<![a-z])(?:id|nin|bsn|ssn|sin|tfn|ird|tin|nif|dni|nie|pps|pan|cpf|cuit|rut|egn|oib|cnp|jmbg|pesel|amka|"
    r"nik|inn|nric|curp|emso|nir|cpr)(?![a-z])|social (?:security|insurance)|national|identi|citizen|burgerservice|"
    r"rijksregister|person|steuer|tax|insurance|versicherung|aadhaar|kimlik|isikukood|asmens|c[eé]dula|kennitala|"
    r"rodn|f[oø]dsels|my number|sofi|инн|снилс|рнокпп|егн|身分證|身份证|マイナンバー|주민|เลขประจำตัว|זהות|الهوية)[^\n]{0,40}$")
_PHONE_LABEL = re.compile(
    r"(?i)(?:(?<![a-z_])(?:tel|mob|mobile|cell|call|gsm|fax|sms|text|bel|ring|ph)(?![a-z_])|phone|whatsapp|telef|t[eé]l[eé]f|handy|rufnummer|"
    r"m[oó]vil|puhelin|celular|тел|моб|τηλ|電話|电话|手机|携帯|전화|휴대|โทร|هاتف|جوال|טלפון|נייד)[^\n\d]{0,20}$")


# Shorter numbers, as small countries have, only after one of these.
_SHORT_LABEL = re.compile(r"(?i)(?:(?<![a-z_])tel(?![a-z_])|phone|telef)[^\n\d]{0,20}$")


def _labelled(label: re.Pattern, text: str, start: int) -> bool:
    return bool(label.search(text[max(0, start - 60):start]))


@lru_cache(maxsize=1)
def phone_plans() -> dict:
    return json.loads((files("trivium") / "phones.json").read_text())


def known() -> set[str]:
    return set(phone_plans()) | ID_COUNTRIES


def national_ids(text: str, home: tuple[str, ...] = (), doubtful: bool = False) -> list[tuple[str, int, int]]:
    """(name, start, end) per national identification number; with doubtful, instead the plain numbers that
    are valid somewhere while nothing else says they are one."""
    found: dict[tuple[int, int], set[str]] = {}
    for country, name, shape, check, strong in IDS:
        for m in shape.finditer(text):
            evident = (country in home or strong is True or bool(strong and strong.search(m.group()))
                       or _labelled(_ID_LABEL, text, m.start()))
            if evident != doubtful and len(set(_digits(m.group()))) > 1 and check(m.group()):
                found.setdefault(m.span(), set()).add(name)
    # Valid in more than one country: do not claim to know which.
    return [(min(names) if len(names) == 1 else "national-id", *span) for span, names in found.items()]


# Groups of digits as people write them: 030 1234567, (02) 1234-5678, 06/12345678.
_GROUPS = re.compile(r"(?<![\w.,+:/-])\(?\d+(?:(?: - |[ .-]|\) ?|/| ?\(|\)-)\d+)*(?![\w-]|[,:/]\d)")
# Dates and spans of years; and, as a whole, IP addresses and decimal numbers.
_DATE = re.compile(r"(?<!\d)(?:\d{4}([-./])\d{1,2}\1\d{1,2}|\d{1,2}([-./])\d{1,2}\2\d{4}|(?:19|20)\d\d-(?:19|20)\d\d)(?!\d)")
_NOT_PHONE = re.compile(r"\(?(?:\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,3}(?:\.\d{1,3}){0,3})?|\d+\.\d+)")


@lru_cache(maxsize=8)
def _plan(countries: tuple[str, ...]) -> tuple[re.Pattern, re.Pattern]:
    """(numbers written with their leading 0 or 1, numbers without) for these countries."""
    plans = [phone_plans()[c] for c in countries if c in phone_plans()]
    with_prefix = "|".join(f"(?:{p['prefix']})(?:{p['number']})" for p in plans if p["prefix"]) or r"(?!)"
    return re.compile(with_prefix), re.compile("|".join(f"(?:{p['number']})" for p in plans) or r"(?!)")


def phones(text: str, home: tuple[str, ...] = ()) -> list[tuple[int, int]]:
    """(start, end) of phone numbers written without a country code."""
    found = []
    text = _DATE.sub(lambda m: "x" * len(m.group()), text)  # same length: positions stay right
    for m in _GROUPS.finditer(text):
        if _NOT_PHONE.fullmatch(m.group()) and not _labelled(_PHONE_LABEL, text, m.start()):
            continue
        groups = [(m.start() + g.start(), m.start() + g.end()) for g in re.finditer(r"\d+", m.group())]
        i = 0
        while i < len(groups):
            start, hit = groups[i][0], None
            labelled = _labelled(_PHONE_LABEL, text, start)
            if labelled or home:
                prefixed, bare = _plan(tuple(sorted(phone_plans())) if labelled else home)
                for j in range(min(len(groups), i + 7), i, -1):  # the longest number that starts here
                    part = text[start:groups[j - 1][1]]
                    number = re.sub(r"\D", "", part)
                    if (not 4 <= len(number) <= 14
                            or len(number) < 7 and not _labelled(_SHORT_LABEL, text, start)):
                        continue
                    # In one run and without a leading 0 it could be any number, also at home.
                    if prefixed.fullmatch(number) or bare.fullmatch(number) and (labelled or j - i > 1 and len(number) > 6):
                        hit = j
                        break
            if hit:
                found.append((start - (text[start - 1:start] == "("), groups[hit - 1][1]))
            i = hit or i + 1
    return found
