"""Modelos de pronóstico: goles (Dixon-Coles), córners y tarjetas (tasas por equipo y árbitro)."""
import math
from datetime import datetime, timezone

import numpy as np
from scipy.optimize import minimize
from scipy.stats import nbinom, poisson

MAX_GOALS = 10
XI = 0.006          # decaimiento temporal por día (vida media ≈ 115 días)
SHRINK = 5          # partidos "ficticios" con el promedio de la liga para estabilizar equipos con pocos datos
REF_SHRINK = 6

# Promedios de referencia por liga si aún no hay estadísticas descargadas
DEFAULTS = {
    "Premier League": dict(ch=5.6, ca=4.6, kh=1.85, ka=2.05),
    "LaLiga": dict(ch=5.1, ca=4.3, kh=2.3, ka=2.6),
    "Serie A": dict(ch=5.3, ca=4.3, kh=2.15, ka=2.45),
    "Bundesliga": dict(ch=5.2, ca=4.3, kh=1.95, ka=2.15),
    "Ligue 1": dict(ch=5.1, ca=4.1, kh=1.9, ka=2.1),
}

DERBIES = {frozenset(p) for p in [
    ("Arsenal", "Tottenham"), ("Liverpool", "Everton"), ("Man United", "Man City"),
    ("Newcastle", "Sunderland"), ("Chelsea", "Tottenham"), ("Arsenal", "Chelsea"),
    ("Real Madrid", "Ath Madrid"), ("Barcelona", "Real Madrid"), ("Barcelona", "Espanol"),
    ("Sevilla", "Betis"), ("Ath Bilbao", "Sociedad"), ("Valencia", "Levante"),
    ("Inter", "Milan"), ("Lazio", "Roma"), ("Juventus", "Torino"), ("Genoa", "Sampdoria"),
    ("Juventus", "Inter"), ("Dortmund", "Schalke 04"), ("Bayern Munich", "Dortmund"),
    ("Hamburg", "Werder Bremen"), ("FC Koln", "M'gladbach"),
    ("Paris SG", "Marseille"), ("Lyon", "St Etienne"), ("Rennes", "Nantes"),
    ("Nice", "Monaco"), ("Lens", "Lille"),
]}


def is_derby(h, a):
    return frozenset((h, a)) in DERBIES


def _weight(ts, now):
    days = max(0.0, (now - ts) / 86400)
    return math.exp(-XI * days)


def _tau(x, y, lh, la, rho):
    t = np.ones_like(lh)
    m00 = (x == 0) & (y == 0)
    m01 = (x == 0) & (y == 1)
    m10 = (x == 1) & (y == 0)
    m11 = (x == 1) & (y == 1)
    t[m00] = 1 - lh[m00] * la[m00] * rho
    t[m01] = 1 + lh[m01] * rho
    t[m10] = 1 + la[m10] * rho
    t[m11] = 1 - rho
    return np.clip(t, 1e-6, None)


def fit_goals(matches, now, xg_w=0.0):
    """matches: lista de dict con home, away, hg, ag, ts (y xh, xa si hay xG). Devuelve ratings Dixon-Coles.
    xg_w: cuánto pesa el xG frente a los goles reales (0 = solo goles)."""
    teams = sorted({m["home"] for m in matches} | {m["away"] for m in matches})
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)
    hi = np.array([idx[m["home"]] for m in matches])
    ai = np.array([idx[m["away"]] for m in matches])
    hg = np.array([m["hg"] for m in matches])   # goles reales: para la corrección de marcadores bajos
    ag = np.array([m["ag"] for m in matches])
    # objetivo del ajuste: mezcla de goles reales y xG cuando el partido lo tiene
    th = np.array([(1 - xg_w) * m["hg"] + xg_w * m["xh"] if xg_w and "xh" in m else m["hg"] for m in matches], dtype=float)
    ta = np.array([(1 - xg_w) * m["ag"] + xg_w * m["xa"] if xg_w and "xa" in m else m["ag"] for m in matches], dtype=float)
    w = np.array([_weight(m["ts"], now) for m in matches])
    lg_h = np.array([math.lgamma(g + 1) for g in th])
    lg_a = np.array([math.lgamma(g + 1) for g in ta])

    def nll(p):
        att = p[:n] - p[:n].mean()
        de = p[n:2 * n]
        home, rho = p[2 * n], p[2 * n + 1]
        lh = np.exp(att[hi] + de[ai] + home)
        la = np.exp(att[ai] + de[hi])
        ll = (np.log(_tau(hg, ag, lh, la, rho))
              + th * np.log(lh) - lh - lg_h
              + ta * np.log(la) - la - lg_a)
        return -(w * ll).sum() + 0.05 * (att ** 2).sum() + 0.05 * (de ** 2).sum()

    x0 = np.concatenate([np.zeros(n), np.zeros(n), [0.25, -0.05]])
    bounds = [(-3, 3)] * (2 * n) + [(-1, 1), (-0.3, 0.3)]
    r = minimize(nll, x0, method="L-BFGS-B", bounds=bounds)
    p = r.x
    att = p[:n] - p[:n].mean()
    return dict(att={t: att[i] for t, i in idx.items()}, de={t: p[n + i] for t, i in idx.items()},
                home=p[2 * n], rho=p[2 * n + 1], base_goals=float(np.average(hg + ag, weights=w)))


def scale_to_over(lh, la, rho, target):
    """Escala los goles esperados de ambos equipos para que P(más de 2.5) sea `target` (mantiene la proporción)."""
    lo, hi = 0.4, 2.5
    for _ in range(30):
        mid = (lo + hi) / 2
        g = goal_grid(lh * mid, la * mid, rho)
        tri = np.add.outer(np.arange(g.shape[0]), np.arange(g.shape[0]))
        if float(g[tri > 2].sum()) < target:
            lo = mid
        else:
            hi = mid
    k = (lo + hi) / 2
    return lh * k, la * k


def market_lambdas(p3, o25, rho=-0.05, start=(1.4, 1.1)):
    """Goles esperados de cada equipo que reproducen a la vez el 1X2 y el más/menos 2.5 de las casas.
    Así el marcador, ambos anotan y las otras líneas de goles quedan coherentes con el mercado."""
    def loss(x):
        lh, la = math.exp(x[0]), math.exp(x[1])
        g = goal_grid(lh, la, rho)
        tri = np.add.outer(np.arange(g.shape[0]), np.arange(g.shape[0]))
        ph = float(np.tril(g, -1).sum()); pd = float(np.trace(g)); pa = 1 - ph - pd
        ov = float(g[tri > 2].sum())
        return (ph - p3[0]) ** 2 + (pa - p3[2]) ** 2 + 0.5 * (pd - p3[1]) ** 2 + (ov - o25) ** 2
    r = minimize(loss, [math.log(start[0]), math.log(start[1])], method="Nelder-Mead",
                 options=dict(xatol=1e-4, fatol=1e-9, maxiter=300))
    return math.exp(r.x[0]), math.exp(r.x[1])


def fit_rates(rows, kh, ka, now, ridge=2.0, ref_key_name="ref"):
    """Modelo de conteos (córners o tarjetas) como el de goles: cada equipo tiene una fuerza 'a favor' y una
    'en contra', más la localía y, opcionalmente, el efecto del árbitro. Poisson con decaimiento temporal."""
    teams = sorted({r["home"] for r in rows} | {r["away"] for r in rows})
    refs = sorted({r.get(ref_key_name) for r in rows if r.get(ref_key_name)})
    ti = {t: i for i, t in enumerate(teams)}
    ri = {t: i for i, t in enumerate(refs)}
    n, m = len(teams), len(refs)
    hi = np.array([ti[r["home"]] for r in rows]); ai = np.array([ti[r["away"]] for r in rows])
    rr = np.array([ri.get(r.get(ref_key_name), -1) for r in rows])
    yh = np.array([r[kh] for r in rows], dtype=float); ya = np.array([r[ka] for r in rows], dtype=float)
    w = np.array([_weight(r["ts"], now) for r in rows])
    has_ref = rr >= 0

    def unpack(p):
        return p[:n], p[n:2 * n], p[2 * n], p[2 * n + 1], p[2 * n + 2], p[2 * n + 3:]

    def nll(p):
        fo, ag, base, home, _unused, ref = unpack(p)
        re = np.where(has_ref, ref[np.clip(rr, 0, None)] if m else 0, 0)
        mh = np.exp(base + home + fo[hi] + ag[ai] + re)
        ma = np.exp(base + fo[ai] + ag[hi] + re)
        ll = yh * np.log(mh) - mh + ya * np.log(ma) - ma
        pen = ridge * ((fo ** 2).sum() + (ag ** 2).sum()) + (ridge * 2 * (ref ** 2).sum() if m else 0)
        return -(w * ll).sum() + pen

    x0 = np.concatenate([np.zeros(2 * n), [math.log(max((yh.mean() + ya.mean()) / 2, 0.1)), 0.1, 0.0], np.zeros(m)])
    res = minimize(nll, x0, method="L-BFGS-B")
    fo, ag, base, home, _u, ref = unpack(res.x)
    return dict(fo={t: fo[i] for t, i in ti.items()}, ag={t: ag[i] for t, i in ti.items()}, base=base, home=home,
                ref={t: ref[i] for t, i in ri.items()})


def rate_means(rm, h, a, ref=None):
    if h not in rm["fo"] or a not in rm["fo"]:
        return None
    re = rm["ref"].get(ref, 0.0) if ref else 0.0
    return (math.exp(rm["base"] + rm["home"] + rm["fo"][h] + rm["ag"][a] + re),
            math.exp(rm["base"] + rm["fo"][a] + rm["ag"][h] + re))


def predicted_score(g, p3):
    """Marcador pronosticado: el más probable DENTRO del resultado más probable (local, empate o visita).
    Evita que casi todo salga 1-1 aunque haya un favorito claro."""
    k = max(range(3), key=lambda i: p3[i])
    best, bp = (1, 1), -1.0
    for i in range(7):
        for j in range(7):
            if (0 if i > j else 1 if i == j else 2) == k and g[i, j] > bp:
                best, bp = (i, j), float(g[i, j])
    return dict(s=f"{best[0]}-{best[1]}", p=round(bp * 100, 1))


def goal_grid(lh, la, rho):
    x = np.arange(MAX_GOALS + 1)
    g = np.outer(poisson.pmf(x, lh), poisson.pmf(x, la))
    g[0, 0] *= 1 - lh * la * rho
    g[0, 1] *= 1 + lh * rho
    g[1, 0] *= 1 + la * rho
    g[1, 1] *= 1 - rho
    return g / g.sum()


def _rates(rows, key_for, key_against, now):
    """Tasas por equipo (a favor / en contra) con contracción hacia la media de la liga."""
    tot_f, tot_a, cnt = {}, {}, {}
    sw = sv = 0.0
    for r in rows:
        w = _weight(r["ts"], now)
        for side, opp in (("h", "a"), ("a", "h")):
            team = r["home"] if side == "h" else r["away"]
            f, a = r[key_for + side], r[key_for + opp]
            tot_f[team] = tot_f.get(team, 0) + w * f
            tot_a[team] = tot_a.get(team, 0) + w * a
            cnt[team] = cnt.get(team, 0) + w
            sw += w
            sv += w * f
    mean = sv / sw if sw else 0
    rf = {t: (tot_f[t] + SHRINK * mean) / (cnt[t] + SHRINK) / mean for t in cnt} if mean else {}
    ra = {t: (tot_a[t] + SHRINK * mean) / (cnt[t] + SHRINK) / mean for t in cnt} if mean else {}
    return rf, ra


def _dispersion(values, lo=1.05, hi=2.0):
    if len(values) < 20:
        return 1.35
    v = np.array(values, dtype=float)
    return float(np.clip(v.var() / max(v.mean(), 1e-6), lo, hi))


def fit_counts(stats_rows, liga, now):
    """stats_rows: partidos con córners (c_h, c_a) y tarjetas (k_h, k_a). Devuelve modelo de conteos."""
    d = DEFAULTS.get(liga, dict(ch=5.2, ca=4.3, kh=2.0, ka=2.3))
    rows = [r for r in stats_rows if r.get("c_h") is not None]
    if len(rows) < 15:
        return dict(n=len(rows), ch=d["ch"], ca=d["ca"], kh=d["kh"], ka=d["ka"],
                    cf={}, cag={}, kr={}, kp={}, ref={}, disp_c=1.35, disp_k=1.3)
    W = [_weight(r["ts"], now) for r in rows]
    avg = lambda k: float(np.average([r[k] for r in rows], weights=W))
    cf, cag = _rates(rows, "c_", "c_", now)
    kr, kp = _rates(rows, "k_", "k_", now)
    tot_k = avg("k_h") + avg("k_a")
    ref_sum, ref_n = {}, {}
    for r, w in zip(rows, W):
        if r.get("ref"):
            ref_sum[r["ref"]] = ref_sum.get(r["ref"], 0) + w * (r["k_h"] + r["k_a"])
            ref_n[r["ref"]] = ref_n.get(r["ref"], 0) + w
    ref = {k: (ref_sum[k] + REF_SHRINK * tot_k) / (ref_n[k] + REF_SHRINK) / tot_k for k in ref_n}
    return dict(n=len(rows), ch=avg("c_h"), ca=avg("c_a"), kh=avg("k_h"), ka=avg("k_a"),
                cf=cf, cag=cag, kr=kr, kp=kp, ref=ref,
                disp_c=_dispersion([r["c_h"] + r["c_a"] for r in rows]),
                disp_k=_dispersion([r["k_h"] + r["k_a"] for r in rows]))


def nb_over(mean, line, disp):
    if disp <= 1.0001:
        return float(1 - poisson.cdf(math.floor(line), mean))
    p = 1 / disp
    n = mean * p / (1 - p)
    return float(1 - nbinom.cdf(math.floor(line), n, p))


def ref_key(name):
    return (name or "").split(",")[0].strip()


def predict(fx, gm, cm, liga, market=None, ou_w=0.0, lam=None, rates=None):
    """lam: goles esperados ya calculados (por ejemplo, desde las cuotas). rates: modelos de córners y tarjetas
    por equipo (fit_rates) para usar en vez de las tasas simples."""
    h, a = fx["home"], fx["away"]
    if h not in gm["att"] or a not in gm["att"]:
        return None
    lh = math.exp(gm["att"][h] + gm["de"][a] + gm["home"])
    la = math.exp(gm["att"][a] + gm["de"][h])
    if lam:
        lh, la = lam
    elif ou_w and fx.get("market_o25") is not None:   # los goles totales también escuchan al mercado
        g0 = goal_grid(lh, la, gm["rho"])
        tri0 = np.add.outer(np.arange(g0.shape[0]), np.arange(g0.shape[0]))
        mo = float(g0[tri0 > 2].sum())
        lh, la = scale_to_over(lh, la, gm["rho"], (1 - ou_w) * mo + ou_w * fx["market_o25"])
    g = goal_grid(lh, la, gm["rho"])
    N = g.shape[0]
    tri = np.add.outer(np.arange(N), np.arange(N))
    pH = float(np.tril(g, -1).sum()); pD = float(np.trace(g)); pA = 1 - pH - pD
    if market:  # mitad modelo, mitad lo que dicen las casas de apuestas
        pH, pD, pA = [(m + k) / 2 for m, k in zip((pH, pD, pA), market)]
    over = lambda k: round(float(g[tri > k].sum()) * 100)
    btts = round(float(g[1:, 1:].sum()) * 100)
    flat = sorted(((g[i, j], i, j) for i in range(6) for j in range(6)), reverse=True)[:3]

    derby = is_derby(h, a)
    rk = ref_key(fx.get("ref"))
    dk = 1.12 if derby else 1.0
    cr = rate_means(rates["c"], h, a) if rates and rates.get("c") else None
    kr = rate_means(rates["k"], h, a, rk) if rates and rates.get("k") else None
    if cr:
        c_h, c_a = cr
    else:
        c_h = cm["ch"] * cm["cf"].get(h, 1) * cm["cag"].get(a, 1)
        c_a = cm["ca"] * cm["cf"].get(a, 1) * cm["cag"].get(h, 1)
    if kr:
        rf = math.exp(rates["k"]["ref"].get(rk, 0.0)) if rk else 1.0
        k_h, k_a = kr[0] * dk, kr[1] * dk
    else:
        rf = cm["ref"].get(rk, 1.0)
        k_h = cm["kh"] * cm["kr"].get(h, 1) * cm["kp"].get(a, 1) * rf * dk
        k_a = cm["ka"] * cm["kr"].get(a, 1) * cm["kp"].get(h, 1) * rf * dk
    ct, kt = c_h + c_a, k_h + k_a
    return dict(
        liga=liga, home=h, away=a, ts=fx["ts"], derby=derby, ref=rk or None,
        p=[round(pH * 100, 1), round(pD * 100, 1), round(pA * 100, 1)],
        xg=[round(lh, 2), round(la, 2)],
        over15=over(1), over25=over(2), over35=over(3), btts=btts,
        scores=[dict(s=f"{i}-{j}", p=round(float(v) * 100, 1)) for v, i, j in flat],
        corners=dict(total=round(ct, 1), home=round(c_h, 1), away=round(c_a, 1),
                     o85=round(nb_over(ct, 8.5, cm["disp_c"]) * 100),
                     o95=round(nb_over(ct, 9.5, cm["disp_c"]) * 100),
                     o105=round(nb_over(ct, 10.5, cm["disp_c"]) * 100)),
        cards=dict(total=round(kt, 1), home=round(k_h, 1), away=round(k_a, 1),
                   o35=round(nb_over(kt, 3.5, cm["disp_k"]) * 100),
                   o45=round(nb_over(kt, 4.5, cm["disp_k"]) * 100),
                   o55=round(nb_over(kt, 5.5, cm["disp_k"]) * 100)),
        ref_factor=round(rf, 2), market=bool(market),
    )


def now_ts():
    return datetime.now(timezone.utc).timestamp()
