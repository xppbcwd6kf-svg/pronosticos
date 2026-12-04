"""Robot diario: descarga datos de API-Football, recalcula pronósticos y genera index.html."""
import hashlib
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, str(Path(__file__).parent))
import model  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache.json"
API = "https://v3.football.api-sports.io"
KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()
PASSWORD = os.environ.get("ACCESS_PASSWORD", "").strip()
TZ = ZoneInfo("America/Bogota")
LEAGUES = {39: "Premier League", 140: "LaLiga", 135: "Serie A", 78: "Bundesliga", 61: "Ligue 1"}
FINISHED = {"FT", "AET", "PEN"}
UPCOMING = {"NS", "TBD"}
DAYS_AHEAD = 8
MAX_STAT_CALLS = 55      # el plan gratis da 100 consultas al día
SALT = "pronosticos-v1"

calls = 0


def api(path, **params):
    global calls
    for attempt in range(3):
        r = requests.get(API + path, headers={"x-apisports-key": KEY}, params=params, timeout=40)
        calls += 1
        if r.status_code == 429:
            time.sleep(65)
            continue
        r.raise_for_status()
        j = r.json()
        errs = j.get("errors")
        if errs and (isinstance(errs, dict) and errs or isinstance(errs, list) and errs):
            if "rateLimit" in json.dumps(errs):
                time.sleep(65)
                continue
            txt = json.dumps(errs, ensure_ascii=False)
            if any(k in txt for k in ('"token"', '"requests"', '"plan"', '"access"')):
                # clave mala, límite diario agotado o plan sin acceso: no tiene sentido seguir gastando consultas
                raise SystemExit(f"ERROR API-Football: {txt}")
            raise RuntimeError(f"API-Football: {txt}")
        time.sleep(7)  # máximo 10 por minuto en el plan gratis
        return j.get("response", [])
    raise RuntimeError("API-Football: demasiados intentos")


def season_now():
    t = datetime.now(TZ)
    return t.year if t.month >= 7 else t.year - 1


def slim(f):
    fx, tm, gl = f["fixture"], f["teams"], f["goals"]
    return dict(id=fx["id"], ts=fx["timestamp"], status=fx["status"]["short"], ref=fx.get("referee"),
                home=tm["home"]["name"], away=tm["away"]["name"], hg=gl["home"], ag=gl["away"])


def parse_stats(f):
    out = {}
    for blk in f.get("statistics") or []:
        vals = {s["type"]: s["value"] for s in blk["statistics"]}
        side = "h" if blk["team"]["id"] == f["teams"]["home"]["id"] else "a"
        num = lambda v: int(v) if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()) else 0
        corners = vals.get("Corner Kicks")
        out["c_" + side] = None if corners is None else num(corners)
        out["k_" + side] = num(vals.get("Yellow Cards")) + num(vals.get("Red Cards"))
    if "c_h" not in out or "c_a" not in out or out["c_h"] is None or out["c_a"] is None:
        return None
    return out


def load_cache():
    if CACHE.exists():
        return json.loads(CACHE.read_text(encoding="utf-8"))
    return {"fixtures": {}, "stats": {}, "tries": {}}


def refresh(cache):
    season = season_now()
    ok = 0
    for lid, name in LEAGUES.items():
        for s in (season - 1, season):
            key = f"{lid}-{s}"
            # la temporada anterior no cambia: se descarga una sola vez
            if s < season and key in cache["fixtures"]:
                continue
            try:
                cache["fixtures"][key] = [slim(f) for f in api("/fixtures", league=lid, season=s)]
                print(f"{name} {s}: {len(cache['fixtures'][key])} partidos")
                ok += 1
            except Exception as e:  # una liga con error no tumba a las demás
                print(f"ERROR {name} {s}: {e}")
    # estadísticas pendientes: primero la temporada actual, después la anterior
    pending = []
    for s in (season, season - 1):
        for lid in LEAGUES:
            for f in cache["fixtures"].get(f"{lid}-{s}", []):
                fid = str(f["id"])
                if f["status"] in FINISHED and fid not in cache["stats"] and cache["tries"].get(fid, 0) < 3:
                    pending.append(fid)
    if ok == 0:
        # sin datos nuevos: se avisa con error para que GitHub mande correo y la página no se toque
        raise SystemExit("ERROR: API-Football no devolvió datos. Revisa la clave API_FOOTBALL_KEY o el límite diario.")
    budget = MAX_STAT_CALLS
    for i in range(0, len(pending), 20):
        if budget <= 0:
            break
        batch = pending[i:i + 20]
        try:
            got = {str(f["fixture"]["id"]): f for f in api("/fixtures", ids="-".join(batch))}
        except Exception as e:
            print(f"ERROR estadísticas: {e}")
            break
        budget -= 1
        for fid in batch:
            st = parse_stats(got[fid]) if fid in got else None
            if st:
                cache["stats"][fid] = st
            else:
                cache["tries"][fid] = cache["tries"].get(fid, 0) + 1
    left = sum(1 for fid in pending if fid not in cache["stats"] and cache["tries"].get(fid, 0) < 3)
    print(f"Estadísticas guardadas: {len(cache['stats'])} · pendientes para próximos días: {left}")


def build_predictions(cache):
    now = model.now_ts()
    season = season_now()
    end = now + DAYS_AHEAD * 86400
    preds, info = [], {}
    for lid, name in LEAGUES.items():
        allf = cache["fixtures"].get(f"{lid}-{season - 1}", []) + cache["fixtures"].get(f"{lid}-{season}", [])
        done = [f for f in allf if f["status"] in FINISHED and f["hg"] is not None]
        if len(done) < 30:
            print(f"{name}: pocos partidos ({len(done)}), se omite")
            continue
        gm = model.fit_goals(done, now)
        rows = []
        for f in done:
            st = cache["stats"].get(str(f["id"]))
            if st:
                rows.append(dict(st, home=f["home"], away=f["away"], ts=f["ts"], ref=model.ref_key(f.get("ref"))))
        cm = model.fit_counts(rows, name, now)
        cur = cache["fixtures"].get(f"{lid}-{season}", [])
        current_teams = {f["home"] for f in cur} | {f["away"] for f in cur}
        n_up = 0
        for f in cur:
            if f["status"] in UPCOMING and now - 3 * 3600 <= f["ts"] <= end:
                if f["home"] in current_teams:
                    p = model.predict(f, gm, cm, name)
                    if p:
                        preds.append(p)
                        n_up += 1
        info[name] = dict(partidos=len(done), estadisticas=cm["n"], proximos=n_up)
        print(f"{name}: modelo con {len(done)} partidos y {cm['n']} con córners/tarjetas · {n_up} próximos")
    preds.sort(key=lambda p: p["ts"])
    return preds, info


DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def label(ts):
    t = datetime.fromtimestamp(ts, TZ)
    h = t.hour % 12 or 12
    return dict(day=f"{DIAS[t.weekday()]} {t.day} {MESES[t.month - 1]}",
                hour=f"{h}:{t.minute:02d} {'am' if t.hour < 12 else 'pm'}")


def render(preds, info):
    for p in preds:
        p.update(label(p["ts"]))
    tpl = (ROOT / "scripts" / "template.html").read_text(encoding="utf-8")
    upd = datetime.now(TZ)
    meta = dict(updated=f"{upd.day} {MESES[upd.month - 1]} {upd.year}, {upd.hour % 12 or 12}:{upd.minute:02d} {'am' if upd.hour < 12 else 'pm'}",
                info=info)
    gate = hashlib.sha256((SALT + PASSWORD).encode()).hexdigest() if PASSWORD else ""
    html = (tpl.replace("__DATA__", json.dumps(preds, ensure_ascii=False))
               .replace("__META__", json.dumps(meta, ensure_ascii=False))
               .replace("__GATE__", gate).replace("__SALT__", SALT))
    (ROOT / "index.html").write_text(html, encoding="utf-8")
    print(f"index.html generado con {len(preds)} partidos")


def main():
    cache = load_cache()
    if KEY:
        refresh(cache)
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"Consultas usadas hoy: {calls}")
    else:
        print("Falta API_FOOTBALL_KEY: se usan los datos guardados")
    preds, info = build_predictions(cache)
    render(preds, info)


if __name__ == "__main__":
    main()
