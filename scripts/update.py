"""Robot diario: junta varias fuentes, recalcula pronósticos, califica los anteriores y genera index.html."""
import hashlib

import numpy as np
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
import match_analysis  # noqa: E402
import model  # noqa: E402
import sources as S  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HIST = ROOT / "data" / "history.json"
PASSWORD = os.environ.get("ACCESS_PASSWORD", "").strip()
TZ = ZoneInfo("America/Bogota")
SALT = "pronosticos-v1"
DAYS_AHEAD = 8
WEIGHTS = {"model": 0.4, "market": 0.4, "elo": 0.2}   # cómo se mezclan las probabilidades 1X2
XG_W = 0.0   # peso del xG frente a los goles reales al entrenar
OU_W = 0.0   # peso de las casas en más/menos 2.5 goles
BACKTEST = ROOT / "data" / "backtest.json"
if BACKTEST.exists():   # pesos elegidos por la prueba con la temporada pasada (scripts/backtest.py)
    try:
        _bt = json.loads(BACKTEST.read_text(encoding="utf-8"))
        _mw = float(_bt["market"]["best"])
        WEIGHTS = {"model": 0.8 * (1 - _mw), "market": 0.8 * _mw, "elo": 0.2}
        XG_W = float(_bt["xg"]["best"])
        OU_W = float(_bt["over"]["best"])
    except (KeyError, TypeError, ValueError):
        pass
GOALS_FROM_MARKET = bool(BACKTEST.exists() and _bt.get("goles_fuente", {}).get("best") == "casas") if BACKTEST.exists() else False
COUNTS_METHOD = {}
if BACKTEST.exists():
    try:
        COUNTS_METHOD = {k: _bt["conteos"][k]["best"] for k in ("corners", "cards")}
    except (KeyError, TypeError, NameError):
        COUNTS_METHOD = {}

status = {}   # estado de cada fuente para mostrarlo en la página


def note(src, ok, detail=""):
    prev = status.get(src)
    if prev and prev["ok"] and not ok:
        return
    status[src] = dict(ok=ok, detail=detail)
    print(f"[{src}] {'OK' if ok else 'FALLÓ'} {detail}")


def seasons():
    t = datetime.now(TZ)
    y = t.year if t.month >= 7 else t.year - 1
    code = lambda a: f"{a % 100:02d}{(a + 1) % 100:02d}"
    return code(y - 1), code(y), y


# ---------- datos ----------

def load_results(prev, cur, year):
    out = {}
    for code, (name, *_rest) in S.LEAGUES.items():
        rows, cur_rows = [], []
        if S.LEAGUES[code][3] == "extra":
            try:
                rows = S.fdco_extra_results(code)
                cur_rows = [r for r in rows if r["ts"] > S.now_utc().timestamp() - 200 * 86400]
                note("football-data.co.uk", True, "resultados, córners, tarjetas y cuotas")
            except Exception as e:
                note("football-data.co.uk", False, str(e)[:120])
        for s in (() if S.LEAGUES[code][3] == "extra" else (prev, cur)):
            try:
                got = S.fdco_results(code, s)
                rows += got
                if s == cur:
                    cur_rows = got
                note("football-data.co.uk", True, "resultados, córners, tarjetas y cuotas")
            except Exception as e:
                note("football-data.co.uk", False, str(e)[:120])
        if not cur_rows:   # respaldo: resultados de la temporada actual desde la API oficial
            try:
                fm = S.fdorg_matches(code, year)
                if fm is not None:
                    names = {r["home"] for r in rows} | {r["away"] for r in rows}
                    for m in fm:
                        if m["status"] == "FINISHED" and m["hg"] is not None:
                            m["home"] = S.best_match(m["home"], names)[0] or m["home"]
                            m["away"] = S.best_match(m["away"], names)[0] or m["away"]
                            rows.append(m)
                    note("football-data.org", True, f"respaldo de resultados en {name}")
            except Exception as e:
                note("football-data.org", False, str(e)[:120])
        rows.sort(key=lambda r: r["ts"])
        out[code] = rows
        print(f"{name}: {len(rows)} partidos jugados")
    return out


def day_start():
    """Inicio del día de hoy en Colombia: los partidos de hoy se muestran todo el día, aunque ya hayan empezado."""
    t = datetime.now(TZ)
    return t.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def load_fixtures(results, year):
    now = S.now_utc().timestamp()
    since = min(now - 3 * 3600, day_start())
    end = now + DAYS_AHEAD * 86400
    fx = []
    try:
        fx = [f for f in S.fdco_fixtures() if since <= f["ts"] <= end]
        note("football-data.co.uk", True, "resultados, córners, tarjetas y cuotas")
    except Exception as e:
        note("football-data.co.uk", False, str(e)[:120])
    try:
        fx += [f for f in S.fdco_extra_fixtures() if since <= f["ts"] <= end]
    except Exception as e:
        print(f"Ligas adicionales sin próximos partidos: {e}")
    # respaldo y días adicionales desde la API oficial
    for code in S.LEAGUES:
        try:
            fm = S.fdorg_matches(code, year)
            if fm is None:
                continue
            names = {r["home"] for r in results[code]} | {r["away"] for r in results[code]}
            for m in fm:
                if m["status"] not in ("SCHEDULED", "TIMED") or not (since <= m["ts"] <= end):
                    continue
                h, a = S.best_match(m["home"], names)[0], S.best_match(m["away"], names)[0]
                if not h or not a:
                    continue
                dup = any(f["code"] == code and f["home"] == h and f["away"] == a for f in fx)
                if not dup:
                    fx.append(dict(m, home=h, away=a))
            note("football-data.org", True, "partidos de los próximos días")
        except Exception as e:
            note("football-data.org", False, str(e)[:120])
    if "football-data.org" not in status:
        status["football-data.org"] = dict(ok=None, detail="sin clave (opcional)")
    return fx


def attach_elo(fixtures):
    try:
        elo = S.clubelo_fixtures()
        note("ClubElo", True, "pronóstico por ranking Elo")
    except Exception as e:
        note("ClubElo", False, str(e)[:120])
        return
    for f in fixtures:
        cands = [e for e in elo if e["country"] == S.LEAGUES[f["code"]][1] and S.near(f["ts"], e["date"])]
        best, score = None, 0
        for e in cands:
            sh = S.best_match(f["home"], [e["home"]], 0)[1]
            sa = S.best_match(f["away"], [e["away"]], 0)[1]
            if min(sh, sa) > score:
                best, score = e, min(sh, sa)
        if best and score >= 0.6:
            f["elo"] = best["probs"]


def form(rows, team, n=5):
    out = []
    for r in reversed(rows):
        if team in (r["home"], r["away"]):
            gf, ga = (r["hg"], r["ag"]) if r["home"] == team else (r["ag"], r["hg"])
            out.append("G" if gf > ga else "E" if gf == ga else "P")
            if len(out) == n:
                break
    return out


# ---------- pronósticos ----------

def blend(parts):
    tot = sum(WEIGHTS[k] for k, v in parts.items() if v)
    if tot <= 0:   # sin cuotas ni Elo y con peso 0 al modelo: se usa el modelo propio
        parts = {"model": parts["model"]}
        return [round(x * 100, 1) for x in parts["model"]]
    return [round(sum(WEIGHTS[k] * v[i] for k, v in parts.items() if v) / tot * 100, 1) for i in range(3)]


def candidates(p):
    h, a = p["home"], p["away"]
    P = p["p"]
    c = [("win_h", f"Gana {h}", P[0]), ("win_a", f"Gana {a}", P[2]),
         ("dc_h", f"{h} o empate", P[0] + P[1]), ("dc_a", f"{a} o empate", P[2] + P[1]),
         ("o15", "Más de 1.5 goles", p["over15"]), ("o25", "Más de 2.5 goles", p["over25"]),
         ("u25", "Menos de 2.5 goles", 100 - p["over25"]), ("u35", "Menos de 3.5 goles", 100 - p["over35"]),
         ("btts", "Ambos anotan", p["btts"]), ("nobtts", "No anotan ambos", 100 - p["btts"])]
    if p["counts_ok"]:
        c += [("c85", "Más de 8.5 córners", p["corners"]["o85"]), ("c95", "Más de 9.5 córners", p["corners"]["o95"]),
              ("uc105", "Menos de 10.5 córners", 100 - p["corners"]["o105"]),
              ("k35", "Más de 3.5 tarjetas", p["cards"]["o35"]), ("k45", "Más de 4.5 tarjetas", p["cards"]["o45"]),
              ("uk55", "Menos de 5.5 tarjetas", 100 - p["cards"]["o55"])]
    return c


MAIN_KEYS = {"win_h", "win_a", "o25", "u25", "btts", "nobtts", "k35", "k45", "uk55"}
SAFE_KEYS = {"dc_h", "dc_a", "o15", "u35"}
# los córners no entran en los destacados: la prueba mostró que casi no se pueden predecir


def best_pick(p):
    """Pronóstico principal: el mercado informativo más probable (ganador, más/menos 2.5, ambos anotan, tarjetas)."""
    ok = [(k, l, v) for k, l, v in candidates(p) if k in MAIN_KEYS and v <= 93]
    k, l, v = max(ok, key=lambda x: x[2])
    return dict(key=k, label=l, p=round(v))


def safe_pick(p):
    """Opción más segura: doble oportunidad, más de 1.5 o menos de 3.5 goles (cuota baja, acierta más)."""
    ok = [(k, l, v) for k, l, v in candidates(p) if k in SAFE_KEYS and v <= 95]
    k, l, v = max(ok, key=lambda x: x[2])
    return dict(key=k, label=l, p=round(v))


def grade(key, hg, ag, corners, cards):
    t = hg + ag
    g = {"win_h": hg > ag, "win_a": ag > hg, "dc_h": hg >= ag, "dc_a": ag >= hg,
         "o15": t > 1.5, "o25": t > 2.5, "u25": t < 2.5, "u35": t < 3.5,
         "btts": hg > 0 and ag > 0, "nobtts": not (hg > 0 and ag > 0)}
    if corners is not None:
        g.update(c85=corners > 8.5, c95=corners > 9.5, uc105=corners < 10.5)
    if cards is not None:
        g.update(k35=cards > 3.5, k45=cards > 4.5, uk55=cards < 5.5)
    return g.get(key)


def estimate_counts(p, cm):
    """Ligas sin córners ni tarjetas publicados: estimación con el promedio de la liga, ajustada por los goles
    esperados (quien domina genera más córners) y por lo parejo del partido (más tarjetas). Solo orientativo."""
    lh, la = p["xg"]
    tot = lh + la
    c_tot = (cm["ch"] + cm["ca"]) * (1 + 0.08 * (tot - 2.7))
    sh = lh ** 0.6 / (lh ** 0.6 + la ** 0.6)
    close = 1 - abs(p["p"][0] - p["p"][2]) / 100
    k_tot = (cm["kh"] + cm["ka"]) * (0.85 + 0.3 * close) * (1.12 if p.get("derby") else 1)
    k_h = k_tot * (0.5 - 0.2 * (sh - 0.5))
    nb = lambda mean, line, d: round(model.nb_over(mean, line, d) * 100)
    p["counts_est"] = True
    p["corners"] = dict(total=round(c_tot, 1), home=round(c_tot * sh, 1), away=round(c_tot * (1 - sh), 1),
                        o85=nb(c_tot, 8.5, 1.35), o95=nb(c_tot, 9.5, 1.35), o105=nb(c_tot, 10.5, 1.35))
    p["cards"] = dict(total=round(k_tot, 1), home=round(k_h, 1), away=round(k_tot - k_h, 1),
                      o35=nb(k_tot, 3.5, 1.3), o45=nb(k_tot, 4.5, 1.3), o55=nb(k_tot, 5.5, 1.3))


def predictions(results, fixtures):
    now = model.now_ts()
    preds, info = [], {}
    for code, (name, *_r) in S.LEAGUES.items():
        rows = results[code]
        if len(rows) < 30:
            print(f"{name}: pocos datos, se omite")
            continue
        gm = model.fit_goals(rows, now, xg_w=XG_W)
        stat_rows = [r for r in rows if "c_h" in r]
        cm = model.fit_counts(stat_rows, name, now)
        rates = {}
        if len(stat_rows) >= 150:
            if COUNTS_METHOD.get("corners") == "equipos":
                rates["c"] = model.fit_rates(stat_rows, "c_h", "c_a", now)
            if COUNTS_METHOD.get("cards") == "equipos":
                rates["k"] = model.fit_rates(stat_rows, "k_h", "k_a", now)
        if COUNTS_METHOD.get("corners") == "promedio":   # la prueba dijo que el promedio de la liga funciona mejor
            cm = dict(cm, cf={}, cag={})
        if COUNTS_METHOD.get("cards") == "promedio":
            cm = dict(cm, kr={}, kp={})
        n = 0
        for f in fixtures:
            if f["code"] != code:
                continue
            lam = None
            if GOALS_FROM_MARKET and f.get("market") and f.get("market_o25") is not None:
                lam = model.market_lambdas(f["market"], f["market_o25"])
            p = model.predict(f, gm, cm, name, ou_w=OU_W, lam=lam, rates=rates or None)
            if not p:
                print(f"  sin datos para {f['home']} - {f['away']}")
                continue
            pm = [x / 100 for x in p["p"]]
            p["src"] = {"model": [round(x * 100) for x in pm],
                        "market": [round(x * 100) for x in f["market"]] if f.get("market") else None,
                        "elo": [round(x * 100) for x in f["elo"]] if f.get("elo") else None}
            p["p"] = blend({"model": pm, "market": f.get("market"), "elo": f.get("elo")})
            p["pred_score"] = model.predicted_score(model.goal_grid(p["xg"][0], p["xg"][1], gm["rho"]), p["p"])
            p["code"] = code
            p["counts_ok"] = cm["n"] >= 15
            if not p["counts_ok"]:
                estimate_counts(p, cm)
            p["form"] = [form(rows, p["home"]), form(rows, p["away"])]
            p["analysis"] = match_analysis.describe(p, rows, as_of=now)
            p["pick"] = best_pick(p)
            p["safe"] = safe_pick(p)
            preds.append(p)
            n += 1
        info[name] = dict(partidos=len(rows), estadisticas=cm["n"], proximos=n)
    preds.sort(key=lambda p: p["ts"])
    return preds, info


# ---------- competiciones sin datos gratis: análisis hecho por IA (data/ia.json) ----------

IA_FILES = [ROOT / "data" / "ia.json"]


def ia_matches():
    """Convierte el análisis de la IA (goles, córners y tarjetas esperados) en las mismas probabilidades del resto.
    Cada partido trae su "liga"; un torneo sin partidos próximos deja de aparecer solo."""
    now = model.now_ts()
    preds, played = [], {}
    for f in IA_FILES:
        if not f.exists():
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        for m in data.get("partidos", []):
            liga = m.get("liga") or "Liga BetPlay"
            code = "IA:" + liga
            try:
                ts = datetime.strptime(f"{m['fecha']} {m.get('hora') or '18:00'}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp()
            except (KeyError, ValueError):
                print(f"IA: partido con fecha inválida, se omite: {m}")
                continue
            if m.get("resultado"):
                r = m["resultado"]
                row = dict(home=m["home"], away=m["away"], hg=r["hg"], ag=r["ag"], ts=ts)
                if r.get("corners") is not None:
                    row.update(c_h=r["corners"], c_a=0)
                if r.get("cards") is not None:
                    row.update(k_h=r["cards"], k_a=0)
                played.setdefault(code, []).append(row)
                continue
            if ts < min(now - 3 * 3600, day_start()):
                continue
            try:
                lh, la = (float(x) for x in m["xg"])
            except (KeyError, TypeError, ValueError):
                print(f"IA: partido incompleto, se omite: {m.get('home')} - {m.get('away')}")
                continue
            if not all(np.isfinite(x) and x > 0 for x in (lh, la)):
                print(f"IA: goles proyectados inválidos, se omite: {m.get('home')} - {m.get('away')}")
                continue
            g = model.goal_grid(lh, la, -0.05)
            N = g.shape[0]
            tri = np.add.outer(np.arange(N), np.arange(N))
            pH = float(np.tril(g, -1).sum()); pD = float(np.trace(g)); pA = 1 - pH - pD
            over = lambda k: round(float(g[tri > k].sum()) * 100)
            flat = sorted(((g[i, j], i, j) for i in range(6) for j in range(6)), reverse=True)[:3]
            p = dict(liga=liga, code=code, home=m["home"], away=m["away"], ts=ts,
                     derby="clásico" in (m.get("nota") or "").lower(), ref=None, ref_factor=1.0,
                     p=[round(pH * 100, 1), round(pD * 100, 1), round(pA * 100, 1)], xg=[lh, la],
                     over15=over(1), over25=over(2), over35=over(3), btts=round(float(g[1:, 1:].sum()) * 100),
                     scores=[dict(s=f"{i}-{j}", p=round(float(v) * 100, 1)) for v, i, j in flat],
                     counts_ok=False, form=[[], []],
                     src={"model": None, "market": None, "elo": None, "ia": [round(pH * 100), round(pD * 100), round(pA * 100)]},
                     ia=True, nota=m.get("nota"))
            p["pred_score"] = model.predicted_score(g, p["p"])
            try:  # córners y tarjetas de la IA: se muestran como orientación, no entran en los destacados
                ch, ca = (float(x) for x in m["corners"])
                kh, ka = (float(x) for x in m["cards"])
                if all(np.isfinite(x) and x >= 0 for x in (ch, ca, kh, ka)):
                    ct, kt = ch + ca, kh + ka
                    nb = lambda mean, line, d: round(model.nb_over(mean, line, d) * 100)
                    p.update(counts_ia=True,
                             corners=dict(total=round(ct, 1), home=ch, away=ca, o85=nb(ct, 8.5, 1.35), o95=nb(ct, 9.5, 1.35), o105=nb(ct, 10.5, 1.35)),
                             cards=dict(total=round(kt, 1), home=kh, away=ka, o35=nb(kt, 3.5, 1.3), o45=nb(kt, 4.5, 1.3), o55=nb(kt, 5.5, 1.3)))
            except (KeyError, TypeError, ValueError):
                pass
            p["analysis"] = match_analysis.describe(p)
            p["pick"] = best_pick(p)
            p["safe"] = safe_pick(p)
            preds.append(p)
    return preds, played


# ---------- previas escritas por la IA para los partidos con datos (data/notas.json) ----------

NOTAS = ROOT / "data" / "notas.json"
PARTIDOS = ROOT / "data" / "partidos.json"


def export_fixtures(preds):
    """Lista de próximos partidos con los nombres exactos, para que la IA escriba sus previas."""
    out = []
    for p in preds:
        if p.get("ia"):
            continue
        t = datetime.fromtimestamp(p["ts"], TZ)
        out.append(dict(liga=p["liga"], home=p["home"], away=p["away"], fecha=t.strftime("%Y-%m-%d"), hora=t.strftime("%H:%M")))
    PARTIDOS.parent.mkdir(exist_ok=True)
    PARTIDOS.write_text(json.dumps(dict(nota="Generado por el robot: próximos partidos con datos. La IA escribe sus previas en data/notas.json usando estos nombres exactos.",
                                        partidos=out), ensure_ascii=False, indent=1), encoding="utf-8")


def attach_notes(preds):
    if not NOTAS.exists():
        return 0
    try:
        notas = json.loads(NOTAS.read_text(encoding="utf-8")).get("notas", [])
    except ValueError:
        print("notas.json inválido, se ignora")
        return 0
    idx = {}
    for n in notas:
        if n.get("home") and n.get("away") and n.get("nota"):
            idx.setdefault((n["home"], n["away"]), []).append(n)
    k = 0
    for p in preds:
        if p.get("ia"):
            continue
        day = datetime.fromtimestamp(p["ts"], TZ).date()
        for n in idx.get((p["home"], p["away"]), []):
            try:
                d = datetime.strptime(n.get("fecha", ""), "%Y-%m-%d").date()
            except ValueError:
                continue
            if abs((d - day).days) <= 1:
                p["previa"] = n["nota"][:700]
                p["analysis"] = [("Previa IA", p["previa"])] + (p.get("analysis") or [])
                k += 1
                break
    return k


# ---------- resultados rápidos de la IA (data/resultados.json) ----------

RESULTADOS = ROOT / "data" / "resultados.json"


def ai_results():
    """Resultados que la IA busca la mañana siguiente, para calificar sin esperar a la fuente de datos.
    Formato: {"resultados": [{"home", "away", "fecha", "hg", "ag", opcional "corners", "cards"}]}."""
    if not RESULTADOS.exists():
        return []
    try:
        rows = json.loads(RESULTADOS.read_text(encoding="utf-8")).get("resultados", [])
    except ValueError:
        return []
    out = []
    for r in rows:
        try:
            ts = datetime.strptime(r["fecha"], "%Y-%m-%d").replace(hour=15, tzinfo=TZ).timestamp()
            row = dict(home=r["home"], away=r["away"], hg=int(r["hg"]), ag=int(r["ag"]), ts=ts)
        except (KeyError, TypeError, ValueError):
            continue
        if r.get("corners") is not None:
            row.update(c_h=int(r["corners"]), c_a=0)
        if r.get("cards") is not None:
            row.update(k_h=int(r["cards"]), k_a=0)
        out.append(row)
    return out


# ---------- historial de aciertos ----------

def hkey(code, home, away, ts):
    return f"{code}|{datetime.fromtimestamp(ts, TZ).date()}|{home}|{away}"


def keys_for_phone(h):
    """Lo necesario para que la app califique en el celular un resultado ingresado a mano."""
    c, k = h.get("corners") or {}, h.get("cards") or {}
    return dict(pk=h["pick"]["key"], sk=(h.get("safe") or {}).get("key"), o25=h.get("over25"),
                cl=[c.get("line"), c.get("over")] if c else None, kl=[k.get("line"), k.get("over")] if k else None,
                fav=max(range(3), key=lambda i: h["p"][i]))


def three(h):
    """Goles, córners y tarjetas de un partido del historial: lo pronosticado, lo real y si acertó."""
    r = h.get("result") or {}
    o = h.get("over25")
    goals = None
    if o is not None:
        over = o >= 50
        goals = dict(label=f"{'Más' if over else 'Menos'} de 2.5 goles", p=round(o if over else 100 - o),
                     real=(r["hg"] + r["ag"]) if r else None, hit=r.get("hit_o25") if r else None,
                     exp=round(sum(h["xg"]), 1) if h.get("xg") else None)
    out = dict(goles=goals)
    for kind in ("corners", "cards"):
        lp = h.get(kind)
        out[kind] = None if not lp else dict(label=lp["label"], p=lp["p"], exp=lp.get("total"),
                                             real=r.get(kind) if r else None, hit=r.get(f"hit_{kind}") if r else None)
    return out


LINES = {"corners": (("o85", 8.5), ("o95", 9.5), ("o105", 10.5)), "cards": (("o35", 3.5), ("o45", 4.5), ("o55", 5.5))}


def line_pick(block, kind):
    """De las tres líneas (por ejemplo 8.5, 9.5 y 10.5 córners) toma la más clara: la que más se aleja del 50 %."""
    if not block:
        return None
    best = max(LINES[kind], key=lambda kl: abs(block.get(kl[0], 50) - 50))
    pv = block.get(best[0])
    if pv is None:
        return None
    word = "córners" if kind == "corners" else "tarjetas"
    over = pv >= 50
    return dict(line=best[1], over=over, p=round(pv if over else 100 - pv),
                label=f"{'Más' if over else 'Menos'} de {best[1]} {word}", total=block.get("total"))


def line_hit(lp, real):
    if not lp or real is None:
        return None
    return (real > lp["line"]) == lp["over"]


def update_history(preds, results):
    hist = json.loads(HIST.read_text(encoding="utf-8")) if HIST.exists() else {}
    now = model.now_ts()
    for p in preds:
        k = hkey(p["code"], p["home"], p["away"], p["ts"])
        if k in hist and hist[k].get("result"):
            continue
        if p["ts"] > now:   # solo se guarda lo pronosticado antes del partido
            counts = p.get("counts_ok") or p.get("counts_est") or p.get("counts_ia")
            hist[k] = dict(liga=p["liga"], home=p["home"], away=p["away"], ts=p["ts"], p=p["p"],
                           over25=p["over25"], btts=p["btts"], pick=p["pick"], safe=p.get("safe"),
                           xg=p.get("xg"),
                           corners=line_pick(p.get("corners"), "corners") if counts else None,
                           cards=line_pick(p.get("cards"), "cards") if counts else None)
    quick = ai_results()
    for code, rows in list(results.items()) + [("*", quick)]:
        recent = [r for r in rows if r["ts"] > now - 40 * 86400]
        for k, h in hist.items():
            if code != "*" and not k.startswith(code + "|"):
                continue
            res0 = h.get("result")
            if res0 and res0.get("corners") is not None and res0.get("cards") is not None:
                continue   # ya calificado del todo
            for r in recent:
                if r["home"] == h["home"] and r["away"] == h["away"] and abs(r["ts"] - h["ts"]) < 2 * 86400:
                    corners = r["c_h"] + r["c_a"] if "c_h" in r else None
                    cards = r["k_h"] + r["k_a"] if "k_h" in r else None
                    hg, ag = r["hg"], r["ag"]
                    real = 0 if hg > ag else 1 if hg == ag else 2
                    if res0:   # ya tenía marcador: solo completar córners o tarjetas que antes no se sabían
                        if res0.get("corners") is None and corners is not None:
                            res0.update(corners=corners, hit_corners=line_hit(h.get("corners"), corners))
                        if res0.get("cards") is None and cards is not None:
                            res0.update(cards=cards, hit_cards=line_hit(h.get("cards"), cards))
                        break
                    h["result"] = dict(hg=hg, ag=ag, corners=corners, cards=cards,
                                       hit_corners=line_hit(h.get("corners"), corners),
                                       hit_cards=line_hit(h.get("cards"), cards),
                                       hit_1x2=max(range(3), key=lambda i: h["p"][i]) == real,
                                       hit_o25=(h["over25"] >= 50) == (hg + ag > 2.5),
                                       hit_btts=(h["btts"] >= 50) == (hg > 0 and ag > 0),
                                       hit_pick=grade(h["pick"]["key"], hg, ag, corners, cards),
                                       hit_safe=grade(h["safe"]["key"], hg, ag, corners, cards) if h.get("safe") else None)
                    break
    # se guardan los últimos 120 días
    hist = {k: v for k, v in hist.items() if v["ts"] > now - 120 * 86400}
    HIST.parent.mkdir(exist_ok=True)
    HIST.write_text(json.dumps(hist, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    done = sorted((h for h in hist.values() if h.get("result")), key=lambda h: -h["ts"])

    def rate(items, key):
        v = [h["result"][key] for h in items if h["result"].get(key) is not None]
        return dict(n=len(v), pct=round(100 * sum(v) / len(v)) if v else None)

    last30 = [h for h in done if h["ts"] > now - 30 * 86400]
    summary = {k: rate(last30, f"hit_{k}") for k in ("pick", "safe", "1x2", "o25", "btts", "corners", "cards")}
    recent = []
    # partidos ya jugados que esperan resultado (para que la pestaña no quede vacía mientras llega el marcador)
    pending = sorted((h for h in hist.values() if not h.get("result") and now - 3 * 86400 < h["ts"] < now - 2 * 3600),
                     key=lambda h: -h["ts"])
    for h in pending[:30]:
        t = datetime.fromtimestamp(h["ts"], TZ)
        recent.append(dict(liga=h["liga"], home=h["home"], away=h["away"], date=f"{t.day}/{t.month}", ts=h["ts"],
                           day=f"{DIAS[t.weekday()]} {t.day} {MESES[t.month - 1]}", hour=hour(t), score=None,
                           pick=h["pick"]["label"], pp=h["pick"]["p"], hit=None, pending=True,
                           safe=(h.get("safe") or {}).get("label"), sp=(h.get("safe") or {}).get("p"), hit_safe=None,
                           three=three(h), g=keys_for_phone(h)))
    for h in done[:80]:
        t = datetime.fromtimestamp(h["ts"], TZ)
        recent.append(dict(liga=h["liga"], home=h["home"], away=h["away"], date=f"{t.day}/{t.month}", ts=h["ts"],
                           day=f"{DIAS[t.weekday()]} {t.day} {MESES[t.month - 1]}", hour=hour(t),
                           score=f"{h['result']['hg']}-{h['result']['ag']}", pick=h["pick"]["label"],
                           pp=h["pick"]["p"], hit=h["result"]["hit_pick"],
                           safe=(h.get("safe") or {}).get("label"), sp=(h.get("safe") or {}).get("p"),
                           hit_safe=h["result"].get("hit_safe"), three=three(h)))
    recent.sort(key=lambda r: -r["ts"])
    return dict(summary=summary, recent=recent, total=len(done))


# ---------- página ----------

DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def hour(t):
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'am' if t.hour < 12 else 'pm'}"


def kits():
    """Colores de camiseta por equipo (scripts/teams.txt), con nombre normalizado para emparejar."""
    out = {}
    f = ROOT / "scripts" / "teams.txt"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                parts = line.split("|")
                if len(parts) == 4:
                    out[S.norm(parts[0])] = parts[1:]
    return out


def render(preds, info, track):
    for p in preds:
        t = datetime.fromtimestamp(p["ts"], TZ)
        p.update(day=f"{DIAS[t.weekday()]} {t.day} {MESES[t.month - 1]}", hour=hour(t))
    upd = datetime.now(TZ)
    bt = None
    if BACKTEST.exists():
        try:
            b = json.loads(BACKTEST.read_text(encoding="utf-8"))
            bt = {k: b.get(k) for k in ("temporada", "generado", "n", "acierto_ganador", "acierto_ganador_casas", "acierto_o25",
                                        "acierto_btts", "destacados", "destacados_total", "calibracion", "ligas", "c95", "k45")}
        except (ValueError, OSError):
            pass
    meta = dict(updated=f"{upd.day} {MESES[upd.month - 1]}, {hour(upd)}", info=info, sources=status, track=track, kits=kits(),
                backtest=bt, pesos=dict(casas=round(WEIGHTS["market"] / (WEIGHTS["market"] + WEIGHTS["model"]) * 100),
                                         xg=round(XG_W * 100), goles_casas=round(OU_W * 100)))
    gate = hashlib.sha256((SALT + PASSWORD).encode()).hexdigest() if PASSWORD else ""
    tpl = (ROOT / "scripts" / "template.html").read_text(encoding="utf-8")
    def script_json(value):
        return json.dumps(value, ensure_ascii=False).replace("<", r"\u003c")

    html = (tpl.replace("__DATA__", script_json(preds))
               .replace("__META__", script_json(meta))
               .replace("__GATE__", gate).replace("__SALT__", SALT))
    (ROOT / "index.html").write_text(html, encoding="utf-8")
    print(f"index.html generado con {len(preds)} partidos")


def main():
    prev, cur, year = seasons()
    results = load_results(prev, cur, year)
    if not any(len(v) >= 30 for v in results.values()):
        raise SystemExit("ERROR: ninguna fuente dio resultados; la página no se toca.")
    fixtures = load_fixtures(results, year)
    # ClubElo no responde desde los servidores de GitHub: se deja desactivado (attach_elo sigue disponible)
    print(f"Próximos partidos: {len(fixtures)} · con Elo: {sum(1 for f in fixtures if f.get('elo'))} · "
          f"con cuotas: {sum(1 for f in fixtures if f.get('market'))}")
    preds, info = predictions(results, fixtures)
    export_fixtures(preds)
    print(f"Previas de IA agregadas: {attach_notes(preds)}")
    ia_preds, ia_played = ia_matches()
    preds = sorted(preds + ia_preds, key=lambda p: p["ts"])
    for code, rows in ia_played.items():
        results[code] = rows
    for p in ia_preds:
        info.setdefault(p["liga"], dict(partidos=len(ia_played.get(p["code"], [])), estadisticas=0, proximos=0, ia=True))
        info[p["liga"]]["proximos"] += 1
    print(f"Partidos analizados por IA: {len(ia_preds)}")
    track = update_history(preds, results)
    render(preds, info, track)


if __name__ == "__main__":
    main()
