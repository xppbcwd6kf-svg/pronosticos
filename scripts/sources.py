"""Fuentes de datos. Cada una es opcional: si falla, el robot sigue con las demás."""
import csv
import difflib
import io
import os
import time
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

HEADERS = {"User-Agent": "Mozilla/5.0 (pronosticos robot)"}
UK = ZoneInfo("Europe/London")

# código: (nombre, país en ClubElo, competición en football-data.org, tipo)
# tipo "main": archivos por temporada con córners/tarjetas; "extra": un archivo por país, solo resultados y cuotas
LEAGUES = {
    "E0": ("Premier League", "ENG", "PL", "main"),
    "SP1": ("LaLiga", "ESP", "PD", "main"),
    "I1": ("Serie A", "ITA", "SA", "main"),
    "D1": ("Bundesliga", "GER", "BL1", "main"),
    "F1": ("Ligue 1", "FRA", "FL1", "main"),
    "E1": ("Championship", "ENG", "ELC", "main"),
    "D2": ("2. Bundesliga", "GER", None, "main"),
    "I2": ("Serie B", "ITA", None, "main"),
    "F2": ("Ligue 2", "FRA", None, "main"),
    "N1": ("Eredivisie", "NED", "DED", "main"),
    "P1": ("Liga Portugal", "POR", "PPL", "main"),
    "T1": ("Süper Lig", "TUR", None, "main"),
    "B1": ("Pro League Bélgica", "BEL", None, "main"),
    "SC0": ("Premiership Escocia", "SCO", None, "main"),
    "G1": ("Super League Grecia", "GRE", None, "main"),
    "DNK": ("Superliga Dinamarca", "DEN", None, "extra"),
    "NOR": ("Eliteserien Noruega", "NOR", None, "extra"),
    "SWZ": ("Super League Suiza", "SUI", None, "extra"),
    "AUT": ("Bundesliga Austria", "AUT", None, "extra"),
    "SWE": ("Allsvenskan Suecia", "SWE", None, "extra"),
    "POL": ("Ekstraklasa Polonia", "POL", None, "extra"),
    "ROU": ("Liga 1 Rumania", "ROM", None, "extra"),
    "FIN": ("Veikkausliiga Finlandia", "FIN", None, "extra"),
    "IRL": ("Premier Division Irlanda", "IRL", None, "extra"),
    "BRA": ("Brasileirão", "BRA", "BSA", "extra"),
    "ARG": ("Liga Profesional Argentina", "ARG", None, "extra"),
    "MEX": ("Liga MX", "MEX", None, "extra"),
    "USA": ("MLS", "USA", None, "extra"),
    "JPN": ("J1 League Japón", "JPN", None, "extra"),
    "CHN": ("Superliga China", "CHN", None, "extra"),
}
EXTRA_COUNTRY = {"DNK": "Denmark", "NOR": "Norway", "SWZ": "Switzerland", "AUT": "Austria", "SWE": "Sweden",
                 "POL": "Poland", "ROU": "Romania", "FIN": "Finland", "IRL": "Ireland", "BRA": "Brazil",
                 "ARG": "Argentina", "MEX": "Mexico", "USA": "USA", "JPN": "Japan", "CHN": "China"}


# ---------- utilidades ----------

def norm(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(fc|cf|afc|ac|as|ssc|sc|rc|cd|ud|sv|vfb|vfl|tsg|fsv|1\.|club|de|calcio|ogc|olympique|stade|rcd)\b", " ", s)
    s = s.replace("munchen", "munich").replace("koln", "koeln").replace("utd", "united")
    return re.sub(r"[^a-z0-9]", "", s)


def best_match(name, candidates, cutoff=0.6):
    """Empareja el nombre de un equipo entre fuentes distintas ("Man United" ↔ "Manchester United FC")."""
    n = norm(name)
    best, score = None, 0.0
    for c in candidates:
        m = norm(c)
        if not n or not m:
            continue
        s = 1.0 if (n in m or m in n) else difflib.SequenceMatcher(None, n, m).ratio()
        if s > score:
            best, score = c, s
    return (best, score) if score >= cutoff else (None, score)


def _get(url, **kw):
    r = requests.get(url, headers={**HEADERS, **kw.pop("headers", {})}, timeout=60, **kw)
    r.raise_for_status()
    return r


def _csv(text):
    return list(csv.DictReader(io.StringIO(text)))


def _decode(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def ref_key(name):
    return (name or "").split(",")[0].strip()


# ---------- 1. football-data.co.uk: resultados, córners, tarjetas, árbitros, cuotas ----------

FDCO = "https://www.football-data.co.uk"


def _fdco_ts(row):
    d = row["Date"].strip()
    fmt = "%d/%m/%Y" if len(d.split("/")[-1]) == 4 else "%d/%m/%y"
    t = (row.get("Time") or "").strip() or "15:00"
    return datetime.strptime(f"{d} {t}", f"{fmt} %H:%M").replace(tzinfo=UK).timestamp()


def fdco_results(code, season):
    if LEAGUES[code][3] == "extra":
        return []   # estas ligas se leen todas juntas con fdco_extra_results
    r = requests.get(f"{FDCO}/mmz4281/{season}/{code}.csv", headers=HEADERS, timeout=60)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    out = []
    for row in _csv(_decode(r.content)):
        hg, ag = _int(row.get("FTHG")), _int(row.get("FTAG"))
        if not row.get("HomeTeam") or not row.get("Date") or hg is None or ag is None:
            continue
        m = dict(home=row["HomeTeam"].strip(), away=row["AwayTeam"].strip(), hg=hg, ag=ag,
                 ts=_fdco_ts(row), ref=ref_key(row.get("Referee")))
        c = [_int(row.get(k)) for k in ("HC", "AC", "HY", "AY", "HR", "AR")]
        if None not in c[:4]:
            m.update(c_h=c[0], c_a=c[1], k_h=c[2] + (c[4] or 0), k_a=c[3] + (c[5] or 0))
        xh, xa = _float(row.get("HxG")), _float(row.get("AxG"))
        if xh is not None and xa is not None and xh >= 0 and xa >= 0:
            m.update(xh=xh, xa=xa)
        mk, ou = _odds(row), _ou(row)
        if mk:
            m["market"] = mk
        if ou is not None:
            m["market_o25"] = ou
        out.append(m)
    return out


def fdco_extra_results(code, days=500):
    """Dinamarca, Noruega, Suiza: un solo archivo con todas las temporadas (sin córners ni tarjetas)."""
    rows = _csv(_decode(_get(f"{FDCO}/new/{code}.csv").content))
    limit = datetime.now(timezone.utc).timestamp() - days * 86400
    out = []
    for row in rows:
        hg, ag = _int(row.get("HG")), _int(row.get("AG"))
        if not row.get("Home") or not row.get("Date") or hg is None or ag is None:
            continue
        ts = _fdco_ts(row)
        if ts >= limit:
            out.append(dict(home=row["Home"].strip(), away=row["Away"].strip(), hg=hg, ag=ag, ts=ts, ref=""))
    return out


def _ou(row):
    """Probabilidad de más de 2.5 goles según las casas, sin margen."""
    for o_k, u_k in (("Avg>2.5", "Avg<2.5"), ("B365>2.5", "B365<2.5"), ("Max>2.5", "Max<2.5"), ("BbAv>2.5", "BbAv<2.5")):
        o, u = _float(row.get(o_k)), _float(row.get(u_k))
        if o and u and o > 1 and u > 1:
            return (1 / o) / (1 / o + 1 / u)
    return None


def _odds(row):
    for keys in (("AvgH", "AvgD", "AvgA"), ("B365H", "B365D", "B365A"), ("MaxH", "MaxD", "MaxA")):
        o = [_float(row.get(k)) for k in keys]
        if None not in o and min(o) > 1:
            inv = [1 / x for x in o]
            s = sum(inv)
            return [x / s for x in inv]   # sin el margen de la casa
    return None


def fdco_fixtures():
    rows = _csv(_decode(_get(f"{FDCO}/fixtures.csv").content))
    out = []
    for row in rows:
        if row.get("Div") in LEAGUES and LEAGUES[row["Div"]][3] == "main" and row.get("HomeTeam") and row.get("Date"):
            out.append(dict(code=row["Div"], home=row["HomeTeam"].strip(), away=row["AwayTeam"].strip(),
                            ts=_fdco_ts(row), ref=ref_key(row.get("Referee")), market=_odds(row),
                            market_o25=_ou(row), src="fdco"))
    return out


def fdco_extra_fixtures():
    rows = _csv(_decode(_get(f"{FDCO}/new_league_fixtures.csv").content))
    by_country = {v: k for k, v in EXTRA_COUNTRY.items()}
    out = []
    for row in rows:
        code = by_country.get((row.get("Country") or "").strip())
        if code and row.get("Home") and row.get("Date"):
            out.append(dict(code=code, home=row["Home"].strip(), away=row["Away"].strip(), ts=_fdco_ts(row),
                            ref="", market=_odds(row), market_o25=_ou(row), src="fdco"))
    return out


# ---------- 2. ClubElo: ranking Elo y su propio pronóstico de cada partido ----------

def _gd(col):
    m = re.match(r"GD([<>=])(-?\d+)", col)
    if not m:
        return None
    op, n = m.group(1), int(m.group(2))
    return n - 1 if op == "<" else n + 1 if op == ">" else n


def clubelo_fixtures():
    last = None
    for url in ("http://api.clubelo.com/Fixtures", "https://api.clubelo.com/Fixtures"):
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            r.raise_for_status()
            rows = _csv(r.text)
            break
        except Exception as e:   # el servidor de ClubElo a veces tarda: se reintenta
            last = e
    else:
        raise last
    out = []
    countries = {v[1] for v in LEAGUES.values()}
    for row in rows:
        country = row.get("Country")
        if country not in countries:
            continue
        ph = pd = pa = 0.0
        for col, v in row.items():
            g = _gd(col or "")
            p = _float(v)
            if g is None or p is None:
                continue
            if g > 0:
                ph += p
            elif g == 0:
                pd += p
            else:
                pa += p
        s = ph + pd + pa
        if s <= 0:
            continue
        out.append(dict(country=country, home=row["Home"], away=row["Away"], date=row["Date"],
                        probs=[ph / s, pd / s, pa / s]))
    return out


# ---------- 3. football-data.org: API oficial (respaldo de partidos y resultados) ----------

FDORG_KEY = os.environ.get("FOOTBALL_DATA_ORG_KEY", "").strip()


def fdorg_matches(code, season_year):
    comp = LEAGUES[code][2]
    if not FDORG_KEY or not comp:
        return None
    time.sleep(6.5)   # plan gratis: máximo 10 consultas por minuto
    j = _get(f"https://api.football-data.org/v4/competitions/{comp}/matches",
             params={"season": season_year}, headers={"X-Auth-Token": FDORG_KEY}).json()
    out = []
    for m in j.get("matches", []):
        ts = datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00")).timestamp()
        ft = (m.get("score") or {}).get("fullTime") or {}
        out.append(dict(code=code, home=m["homeTeam"].get("shortName") or m["homeTeam"]["name"],
                        away=m["awayTeam"].get("shortName") or m["awayTeam"]["name"], ts=ts,
                        status=m["status"], hg=ft.get("home"), ag=ft.get("away"),
                        ref=ref_key(((m.get("referees") or [{}])[0] or {}).get("name")), market=None, src="fdorg"))
    return out


def now_utc():
    return datetime.now(timezone.utc)


def day_of(ts):
    return datetime.fromtimestamp(ts, timezone.utc).date()


def near(ts, date_str, days=1):
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return False
    return abs((day_of(ts) - d).days) <= days


__all__ = ["LEAGUES", "best_match", "fdco_results", "fdco_extra_results", "fdco_fixtures", "fdco_extra_fixtures", "clubelo_fixtures", "fdorg_matches",
           "now_utc", "near", "ref_key", "timedelta"]
