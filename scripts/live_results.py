"""Marcadores rápidos desde football-data.org (plan gratis, clave en el secreto FOOTBALL_DATA_ORG_KEY).

Corre cada 10 minutos. Si no hay partidos pronosticados que ya debieron terminar y siguen sin resultado,
sale sin consultar la API. Si encuentra marcadores finales, los agrega a data/resultados.json con los
nombres exactos del historial; el robot principal los califica al regenerar la página.
Sale con código 0 siempre; imprime CAMBIOS=1 cuando agregó algo.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, str(Path(__file__).parent))
import sources as S  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HIST = ROOT / "data" / "history.json"
RES = ROOT / "data" / "resultados.json"
TZ = ZoneInfo("America/Bogota")
KEY = os.environ.get("FOOTBALL_DATA_ORG_KEY", "").strip()
# ligas cubiertas por el plan gratis de football-data.org
FREE = {"Premier League", "Championship", "LaLiga", "Serie A", "Bundesliga", "Ligue 1", "Eredivisie",
        "Liga Portugal", "Champions League", "Brasileirão", "Serie A Brasil", "Brasil"}


def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def pending(hist, have, now):
    out = []
    for h in hist.values():
        if h.get("result") or not h.get("ts"):
            continue
        if not (now - 48 * 3600 < h["ts"] < now - 105 * 60):
            continue
        liga = h.get("liga", "")
        if liga not in FREE and "Brasil" not in liga:
            continue
        fecha = datetime.fromtimestamp(h["ts"], TZ).strftime("%Y-%m-%d")
        if (h["home"], h["away"], fecha) in have:
            continue
        out.append(dict(home=h["home"], away=h["away"], ts=h["ts"], fecha=fecha))
    return out


def main():
    if not KEY:
        print("Sin clave FOOTBALL_DATA_ORG_KEY: nada que hacer.")
        return
    now = datetime.now(timezone.utc).timestamp()
    res = load(RES, {"nota": "", "resultados": []})
    rows = res.setdefault("resultados", [])
    have = {(r.get("home"), r.get("away"), r.get("fecha")) for r in rows}
    todo = pending(load(HIST, {}), have, now)
    if not todo:
        print("Sin partidos terminados pendientes de las ligas cubiertas.")
        return
    d0 = (datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat()
    d1 = (datetime.now(timezone.utc) + timedelta(days=1)).date().isoformat()  # dateTo no incluye ese día
    r = requests.get("https://api.football-data.org/v4/matches", params={"dateFrom": d0, "dateTo": d1},
                     headers={"X-Auth-Token": KEY}, timeout=30)
    r.raise_for_status()
    done = []
    api = r.json().get("matches", [])
    print(f"API: {len(api)} partidos entre {d0} y {d1}; " + ", ".join(sorted({m.get('status', '?') for m in api})))
    for m in api:
        if m.get("status") not in ("FINISHED", "AWARDED"):
            continue
        ft = (m.get("score") or {}).get("fullTime") or {}
        if ft.get("home") is None or ft.get("away") is None:
            continue
        ts = datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00")).timestamp()
        names = [m["homeTeam"].get(k) for k in ("shortName", "name") if m["homeTeam"].get(k)]
        anames = [m["awayTeam"].get(k) for k in ("shortName", "name") if m["awayTeam"].get(k)]
        for p in todo:
            if abs(p["ts"] - ts) > 3 * 3600 or p in done:
                continue
            hit_h = any(S.best_match(n, [p["home"]], 0.7)[0] for n in names)
            hit_a = any(S.best_match(n, [p["away"]], 0.7)[0] for n in anames)
            if hit_h and hit_a:
                rows.append(dict(home=p["home"], away=p["away"], fecha=p["fecha"], hg=int(ft["home"]), ag=int(ft["away"])))
                done.append(p)
                print(f"Resultado: {p['home']} {ft['home']}-{ft['away']} {p['away']}")
                break
    if os.environ.get("SOLO_VER"):
        for m in api:
            if m.get("status") != "SCHEDULED":
                print("  ", m.get("status"), m["homeTeam"].get("shortName"), "-", m["awayTeam"].get("shortName"), (m.get("score") or {}).get("fullTime"))
        return
    if done:
        res["actualizado"] = datetime.now(TZ).strftime("%Y-%m-%d")
        RES.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print("CAMBIOS=1")
    else:
        print(f"{len(todo)} partidos pendientes; la API todavía no tiene su marcador final.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # nunca romper el flujo por la API
        print(f"football-data.org no respondió: {e}")
