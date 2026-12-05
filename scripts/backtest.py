"""Prueba del modelo contra la temporada pasada completa (backtesting), semana a semana y sin mirar el futuro.

Para cada bloque de dos semanas se entrena solo con los partidos anteriores y se pronostican los siguientes.
Mide qué tan bien acierta cada combinación y guarda los pesos que mejor funcionan en data/backtest.json,
que luego usa el robot diario.
"""
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import model  # noqa: E402
import sources as S  # noqa: E402
import update as U  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "backtest.json"
STEP = 14 * 86400
XG_WEIGHTS = (0.0, 0.5)
MARKET_WEIGHTS = (0.0, 0.25, 0.4, 0.5, 0.6, 0.75, 1.0)
OU_WEIGHTS = (0.0, 0.25, 0.5, 0.75, 1.0)
EPS = 1e-9


def logloss3(p, k):
    return -math.log(max(p[k], EPS))


def logloss2(p, y):
    return -math.log(max(p if y else 1 - p, EPS))


def probs_from(lh, la, rho):
    g = model.goal_grid(lh, la, rho)
    tri = np.add.outer(np.arange(g.shape[0]), np.arange(g.shape[0]))
    ph = float(np.tril(g, -1).sum()); pd = float(np.trace(g))
    return [ph, pd, 1 - ph - pd], float(g[tri > 2].sum()), float(g[1:, 1:].sum())


def run_league(code, prev2, prev):
    """Prueba la temporada `prev` (la última completa); entrena con lo anterior a cada bloque, incluida `prev2`."""
    name = S.LEAGUES[code][0]
    try:
        old, last = S.fdco_results(code, prev2), S.fdco_results(code, prev)
    except Exception as e:
        print(f"{name}: {e}")
        return []
    if not last:
        return []
    rows = sorted(old + last, key=lambda r: r["ts"])
    season_start = min(r["ts"] for r in last)
    test = [r for r in last if r["ts"] >= season_start + 30 * 86400]   # el primer mes sirve de arranque
    test.sort(key=lambda r: r["ts"])
    if len(test) < 50:
        return []
    has_xg = sum(1 for r in rows if "xh" in r) > 100
    out = []
    t = test[0]["ts"]
    end = test[-1]["ts"] + 1
    while t < end:
        block = [r for r in test if t <= r["ts"] < t + STEP]
        train = [r for r in rows if r["ts"] < t and r["ts"] > t - 450 * 86400]
        if block and len(train) >= 100:
            fits = {xw: model.fit_goals(train, t, xg_w=xw) for xw in (XG_WEIGHTS if has_xg else (0.0,))}
            stat_rows = [r for r in train if "c_h" in r]
            cm = model.fit_counts(stat_rows, name, t)
            rates = None
            if len(stat_rows) >= 150:
                rates = dict(c=model.fit_rates(stat_rows, "c_h", "c_a", t),
                             k=model.fit_rates(stat_rows, "k_h", "k_a", t))
            for r in block:
                rec = dict(liga=name, code=code, hg=r["hg"], ag=r["ag"], market=r.get("market"),
                           market_o25=r.get("market_o25"), corners=(r["c_h"] + r["c_a"]) if "c_h" in r else None,
                           cards=(r["k_h"] + r["k_a"]) if "k_h" in r else None, model={})
                for xw, gm in fits.items():
                    if r["home"] not in gm["att"] or r["away"] not in gm["att"]:
                        continue
                    lh = math.exp(gm["att"][r["home"]] + gm["de"][r["away"]] + gm["home"])
                    la = math.exp(gm["att"][r["away"]] + gm["de"][r["home"]])
                    p3, o25, btts = probs_from(lh, la, gm["rho"])
                    rec["model"][str(xw)] = dict(p=p3, o25=o25, btts=btts, lh=lh, la=la, rho=gm["rho"])
                fx = dict(home=r["home"], away=r["away"], ts=r["ts"], ref=r.get("ref"))
                ok = r["home"] in fits[0.0]["att"] and r["away"] in fits[0.0]["att"]
                if ok and cm["n"] >= 15:
                    for meth, rt in (("simple", None), ("equipos", rates)):
                        if meth == "equipos" and not rt:
                            continue
                        pr = model.predict(fx, fits[0.0], cm, name, rates=rt)
                        rec.setdefault("counts", {})[meth] = {k: pr["corners"][k] / 100 for k in ("o85", "o95", "o105")}
                        rec["counts"][meth].update({k: pr["cards"][k] / 100 for k in ("o35", "o45", "o55")})
                    rec["c95"] = rec["counts"]["simple"]["o95"]
                    rec["k45"] = rec["counts"]["simple"]["o45"]
                if r.get("market") and r.get("market_o25") is not None:
                    lh, la = model.market_lambdas(r["market"], r["market_o25"])
                    p3, o25, btts = probs_from(lh, la, -0.05)
                    rec["mkt_lam"] = dict(lh=lh, la=la, btts=btts, o25=o25, rho=-0.05)
                if rec["model"]:
                    out.append(rec)
        t += STEP
    print(f"{name}: {len(out)} partidos de prueba (xG: {'sí' if has_xg else 'no'})")
    return out


def evaluate(recs):
    res = {}
    # 1) xG: qué peso del xG da mejor log loss en el modelo solo
    xg_scores = {}
    for xw in XG_WEIGHTS:
        k = str(xw)
        sub = [r for r in recs if k in r["model"] and "0.5" in r["model"]]
        if sub:
            xg_scores[xw] = float(np.mean([logloss3(r["model"][k]["p"], real(r)) for r in sub]))
    best_xg = min(xg_scores, key=xg_scores.get) if len(xg_scores) > 1 else 0.0
    res["xg"] = dict(scores=xg_scores, best=best_xg)

    def mp(r):
        return r["model"].get(str(best_xg)) or r["model"]["0.0"]

    # 2) peso de las casas de apuestas en el 1X2
    with_mk = [r for r in recs if r["market"]]
    mk_scores = {}
    for w in MARKET_WEIGHTS:
        mk_scores[w] = float(np.mean([logloss3(blend3(mp(r)["p"], r["market"], w), real(r)) for r in with_mk])) if with_mk else None
    best_mw = min((w for w in mk_scores if mk_scores[w] is not None), key=mk_scores.get) if with_mk else 0.5
    res["market"] = dict(scores=mk_scores, best=best_mw, n=len(with_mk))

    # 3) peso de las casas en más/menos 2.5 goles
    with_ou = [r for r in recs if r["market_o25"] is not None]
    ou_scores = {}
    for w in OU_WEIGHTS:
        ou_scores[w] = float(np.mean([logloss2((1 - w) * mp(r)["o25"] + w * r["market_o25"], r["hg"] + r["ag"] > 2.5)
                                      for r in with_ou])) if with_ou else None
    best_ow = min((w for w in ou_scores if ou_scores[w] is not None), key=ou_scores.get) if with_ou else 0.0
    res["over"] = dict(scores=ou_scores, best=best_ow, n=len(with_ou))

    # 4) pronóstico final con los mejores pesos: aciertos, calibración y destacados
    finals = []
    for r in recs:
        m = mp(r)
        p3 = blend3(m["p"], r["market"], best_mw) if r["market"] else m["p"]
        o25 = (1 - best_ow) * m["o25"] + best_ow * r["market_o25"] if r["market_o25"] is not None else m["o25"]
        finals.append((r, p3, o25, m))
    res["n"] = len(finals)
    res["acierto_ganador"] = pct(np.mean([int(np.argmax(p3) == real(r)) for r, p3, _, _ in finals]))
    res["acierto_o25"] = pct(np.mean([int((o25 >= 0.5) == (r["hg"] + r["ag"] > 2.5)) for r, _, o25, _ in finals]))
    res["acierto_btts"] = pct(np.mean([int((m["btts"] >= 0.5) == (r["hg"] > 0 and r["ag"] > 0)) for r, _, _, m in finals]))
    if with_mk:
        res["acierto_ganador_casas"] = pct(np.mean([int(np.argmax(r["market"]) == real(r)) for r in with_mk]))

    cal = []
    for lo in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        sel = [(max(p3), int(np.argmax(p3) == real(r))) for r, p3, _, _ in finals if lo <= max(p3) < lo + 0.1]
        if len(sel) >= 20:
            cal.append(dict(rango=f"{int(lo * 100)}-{int(lo * 100) + 10} %", pred=pct(np.mean([s[0] for s in sel])),
                            real=pct(np.mean([s[1] for s in sel])), n=len(sel)))
    res["calibracion"] = cal

    bands = {"alta": [], "media": [], "baja": []}
    per_league = {}
    for r, p3, o25, m in finals:
        p = dict(home="L", away="V", p=[x * 100 for x in p3], over15=round(over_k(m, 1, o25) * 100),
                 over25=round(o25 * 100), over35=round(over_k(m, 3, o25) * 100), btts=round(m["btts"] * 100),
                 counts_ok=False, corners={}, cards={})
        pk = U.best_pick(p)
        hit = U.grade(pk["key"], r["hg"], r["ag"], None, None)
        sk = U.safe_pick(p)
        res.setdefault("_safe", []).append(int(bool(U.grade(sk["key"], r["hg"], r["ag"], None, None))))
        if hit is None:
            continue
        band = "alta" if pk["p"] >= 75 else "media" if pk["p"] >= 62 else "baja"
        bands[band].append(int(hit))
        L = per_league.setdefault(r["liga"], dict(n=0, pick=[], win=[]))
        L["n"] += 1
        L["pick"].append(int(hit))
        L["win"].append(int(np.argmax(p3) == real(r)))
    sv = res.pop("_safe", [])
    res["seguro_total"] = dict(n=len(sv), pct=pct(np.mean(sv)) if sv else None)
    res["destacados"] = {b: dict(n=len(v), pct=pct(np.mean(v)) if v else None) for b, v in bands.items()}
    allp = sum(bands.values(), [])
    res["destacados_total"] = dict(n=len(allp), pct=pct(np.mean(allp)) if allp else None)
    res["ligas"] = {k: dict(n=v["n"], destacado=pct(np.mean(v["pick"])), ganador=pct(np.mean(v["win"])))
                    for k, v in sorted(per_league.items(), key=lambda kv: -np.mean(kv[1]["pick"]))}

    # 5) ¿de dónde sacar los goles esperados para marcador, ambos anotan y otras líneas: modelo o casas?
    sub = [r for r in recs if "mkt_lam" in r]
    if sub:
        def lines(lh, la, rho):
            g = model.goal_grid(lh, la, rho)
            tri = np.add.outer(np.arange(g.shape[0]), np.arange(g.shape[0]))
            return float(g[1:, 1:].sum()), float(g[tri > 1].sum()), float(g[tri > 3].sum())
        sc = {"modelo": [], "casas": []}
        for r in sub:
            tg, both = r["hg"] + r["ag"], r["hg"] > 0 and r["ag"] > 0
            m = mp(r)
            for src, (lh, la, rho) in (("modelo", (m["lh"], m["la"], m["rho"])),
                                       ("casas", (r["mkt_lam"]["lh"], r["mkt_lam"]["la"], -0.05))):
                b, o15, o35 = lines(lh, la, rho)
                sc[src].append(logloss2(b, both) + logloss2(o15, tg > 1.5) + logloss2(o35, tg > 3.5))
        gs = {k: round(float(np.mean(v)), 4) for k, v in sc.items()}
        res["goles_fuente"] = dict(scores=gs, best=min(gs, key=gs.get), n=len(sub))
        res["acierto_btts_casas"] = pct(np.mean([int((r["mkt_lam"]["btts"] >= 0.5) == (r["hg"] > 0 and r["ag"] > 0)) for r in sub]))

    # 5b) marcador: el exacto más probable contra el más probable dentro del resultado favorito
    sub = [r for r in recs if "mkt_lam" in r]
    if sub:
        from collections import Counter
        hit = {"moda": 0, "dentro_del_resultado": 0}
        res_ok = {"moda": 0, "dentro_del_resultado": 0}
        shown = Counter()
        for r in sub:
            g = model.goal_grid(r["mkt_lam"]["lh"], r["mkt_lam"]["la"], -0.05)
            i, j = np.unravel_index(int(np.argmax(g[:7, :7])), (7, 7))
            ps = model.predicted_score(g, r["market"])
            a, b = map(int, ps["s"].split("-"))
            for k, (x, y) in (("moda", (i, j)), ("dentro_del_resultado", (a, b))):
                hit[k] += int((x, y) == (r["hg"], r["ag"]))
                res_ok[k] += int((0 if x > y else 1 if x == y else 2) == real(r))
            shown[ps["s"]] += 1
        real_sc = Counter(f"{r['hg']}-{r['ag']}" for r in recs)
        res["marcador"] = dict(n=len(sub), exacto={k: pct(v / len(sub)) for k, v in hit.items()},
                               resultado={k: pct(v / len(sub)) for k, v in res_ok.items()},
                               mas_mostrados=shown.most_common(6),
                               reales_mas_frecuentes=[(s_, pct(c / len(recs))) for s_, c in real_sc.most_common(8)])

    # 6) córners y tarjetas: método simple contra el modelo por equipos (y contra usar solo el promedio)
    sub = [r for r in recs if "counts" in r and "equipos" in r["counts"] and r["corners"] is not None and r["cards"] is not None]
    if sub:
        out = {}
        for stat, keys, real_key in (("corners", (("o85", 8.5), ("o95", 9.5), ("o105", 10.5)), "corners"),
                                     ("cards", (("o35", 3.5), ("o45", 4.5), ("o55", 5.5)), "cards")):
            sc = {}
            for meth in ("simple", "equipos"):
                sc[meth] = round(float(np.mean([np.mean([(r["counts"][meth][k] - (r[real_key] > ln)) ** 2 for k, ln in keys]) for r in sub])), 4)
            base = {k: np.mean([r[real_key] > ln for r in sub]) for k, ln in keys}
            sc["promedio"] = round(float(np.mean([np.mean([(base[k] - (r[real_key] > ln)) ** 2 for k, ln in keys]) for r in sub])), 4)
            best = min(("simple", "equipos", "promedio"), key=sc.get)   # si nada le gana al promedio, se usa el promedio
            out[stat] = dict(scores=sc, best=best, mejora=round((1 - sc[best] / sc["promedio"]) * 100, 1) if sc["promedio"] else 0.0)
        res["conteos"] = dict(out, n=len(sub))

    # 7) córners y tarjetas frente a usar solo el promedio (resumen para la página)
    for key, real_key, line in (("c95", "corners", 9.5), ("k45", "cards", 4.5)):
        sub = [r for r in recs if key in r and r[real_key] is not None]
        if sub:
            base = np.mean([r[real_key] > line for r in sub])
            res[key] = dict(n=len(sub), brier_modelo=round(float(np.mean([(r[key] - (r[real_key] > line)) ** 2 for r in sub])), 4),
                            brier_promedio=round(float(np.mean([(base - (r[real_key] > line)) ** 2 for r in sub])), 4))
    return res


def over_k(m, k, o25):
    """Probabilidad de más de k goles, reescalando los goles esperados a la probabilidad final de más de 2.5."""
    lh, la = model.scale_to_over(m["lh"], m["la"], m["rho"], o25)
    g = model.goal_grid(lh, la, m["rho"])
    tri = np.add.outer(np.arange(g.shape[0]), np.arange(g.shape[0]))
    return float(g[tri > k].sum())


def real(r):
    return 0 if r["hg"] > r["ag"] else 1 if r["hg"] == r["ag"] else 2


def blend3(p, mk, w):
    if not mk:
        return p
    return [(1 - w) * a + w * b for a, b in zip(p, mk)]


def pct(x):
    return round(float(x) * 100, 1)


def main():
    t = datetime.now(timezone.utc)
    y = t.year if t.month >= 7 else t.year - 1
    code = lambda a: f"{a % 100:02d}{(a + 1) % 100:02d}"
    prev2, prev = code(y - 2), code(y - 1)
    leagues = [c for c, v in S.LEAGUES.items() if v[3] == "main"]
    recs = []
    for c in leagues:
        recs += run_league(c, prev2, prev)
    if len(recs) < 300:
        raise SystemExit("ERROR: muy pocos partidos para la prueba")
    res = evaluate(recs)
    res.update(generado=t.strftime("%Y-%m-%d"), temporada=f"20{prev[:2]}-20{prev[2:]}")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: res.get(k) for k in ("n", "xg", "market", "over", "goles_fuente", "marcador", "conteos", "acierto_ganador",
                                              "acierto_o25", "acierto_btts", "acierto_btts_casas", "destacados_total", "seguro_total")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
