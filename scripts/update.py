"""Robot diario: descarga datos de football-data.co.uk (gratis, sin clave), recalcula y genera index.html."""
import csv
import hashlib
import io
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, str(Path(__file__).parent))
import model  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://www.football-data.co.uk"
PASSWORD = os.environ.get("ACCESS_PASSWORD", "").strip()
TZ = ZoneInfo("America/Bogota")
UK = ZoneInfo("Europe/London")   # las horas del archivo vienen en hora del Reino Unido
LEAGUES = {"E0": "Premier League", "SP1": "LaLiga", "I1": "Serie A", "D1": "Bundesliga", "F1": "Ligue 1"}
SALT = "pronosticos-v1"
HEADERS = {"User-Agent": "Mozilla/5.0 (pronosticos robot)"}


def season_codes():
    t = datetime.now(TZ)
    y = t.year if t.month >= 7 else t.year - 1
    code = lambda a: f"{a % 100:02d}{(a + 1) % 100:02d}"
    return code(y - 1), code(y)


def get_csv(path):
    r = requests.get(f"{BASE}/{path}", headers=HEADERS, timeout=60)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    raw = r.content
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return [row for row in csv.DictReader(io.StringIO(text)) if row.get("HomeTeam")]


def ts_of(row):
    d = row["Date"].strip()
    fmt = "%d/%m/%Y" if len(d.split("/")[-1]) == 4 else "%d/%m/%y"
    t = (row.get("Time") or "15:00").strip() or "15:00"
    return datetime.strptime(f"{d} {t}", f"{fmt} %H:%M").replace(tzinfo=UK).timestamp()


def to_int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def results():
    prev, cur = season_codes()
    out = {}
    for div, name in LEAGUES.items():
        rows = []
        for code in (prev, cur):
            try:
                got = get_csv(f"mmz4281/{code}/{div}.csv")
            except Exception as e:  # una liga con error no tumba a las demás
                print(f"ERROR {name} {code}: {e}")
                got = []
            print(f"{name} {code}: {len(got)} partidos")
            for r in got:
                hg, ag = to_int(r.get("FTHG")), to_int(r.get("FTAG"))
                if hg is None or ag is None or not r.get("Date"):
                    continue
                m = dict(home=r["HomeTeam"].strip(), away=r["AwayTeam"].strip(), hg=hg, ag=ag, ts=ts_of(r),
                         ref=model.ref_key(r.get("Referee")))
                c = [to_int(r.get(k)) for k in ("HC", "AC", "HY", "AY", "HR", "AR")]
                if None not in c[:4]:
                    m.update(c_h=c[0], c_a=c[1], k_h=c[2] + (c[4] or 0), k_a=c[3] + (c[5] or 0))
                rows.append(m)
        out[div] = rows
    return out


def market_probs(r):
    for keys in (("AvgH", "AvgD", "AvgA"), ("B365H", "B365D", "B365A")):
        odds = [to_float(r.get(k)) for k in keys]
        if None not in odds and min(odds) > 1:
            inv = [1 / o for o in odds]
            s = sum(inv)
            return [x / s for x in inv]   # se quita el margen de la casa
    return None


def build_predictions():
    now = model.now_ts()
    data = results()
    upcoming = [r for r in get_csv("fixtures.csv") if r.get("Div") in LEAGUES]
    print(f"Próximos partidos en el archivo: {len(upcoming)}")
    preds, info = [], {}
    for div, name in LEAGUES.items():
        rows = data[div]
        if len(rows) < 30:
            print(f"{name}: pocos partidos ({len(rows)}), se omite")
            continue
        gm = model.fit_goals(rows, now)
        cm = model.fit_counts([r for r in rows if "c_h" in r], name, now)
        n = 0
        for r in upcoming:
            if r["Div"] != div or not r.get("Date"):
                continue
            ts = ts_of(r)
            if ts < now - 3 * 3600:
                continue
            fx = dict(home=r["HomeTeam"].strip(), away=r["AwayTeam"].strip(), ts=ts, ref=r.get("Referee"))
            p = model.predict(fx, gm, cm, name, market_probs(r))
            if p:
                preds.append(p)
                n += 1
            else:
                print(f"  sin datos para {fx['home']} - {fx['away']}")
        info[name] = dict(partidos=len(rows), estadisticas=cm["n"], proximos=n)
        print(f"{name}: modelo con {len(rows)} partidos ({cm['n']} con córners/tarjetas) · {n} próximos")
    preds.sort(key=lambda p: p["ts"])
    return preds, info


DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def hour(t):
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'am' if t.hour < 12 else 'pm'}"


def render(preds, info):
    for p in preds:
        t = datetime.fromtimestamp(p["ts"], TZ)
        p.update(day=f"{DIAS[t.weekday()]} {t.day} {MESES[t.month - 1]}", hour=hour(t))
    tpl = (ROOT / "scripts" / "template.html").read_text(encoding="utf-8")
    upd = datetime.now(TZ)
    meta = dict(updated=f"{upd.day} {MESES[upd.month - 1]} {upd.year}, {hour(upd)}", info=info)
    gate = hashlib.sha256((SALT + PASSWORD).encode()).hexdigest() if PASSWORD else ""
    html = (tpl.replace("__DATA__", json.dumps(preds, ensure_ascii=False))
               .replace("__META__", json.dumps(meta, ensure_ascii=False))
               .replace("__GATE__", gate).replace("__SALT__", SALT))
    (ROOT / "index.html").write_text(html, encoding="utf-8")
    print(f"index.html generado con {len(preds)} partidos")


def main():
    preds, info = build_predictions()
    if not info:
        raise SystemExit("ERROR: no se pudieron descargar datos de ninguna liga; la página no se toca.")
    render(preds, info)


if __name__ == "__main__":
    main()
