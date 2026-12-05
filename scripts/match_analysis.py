"""Análisis reproducible a partir de los datos anteriores al partido."""

from statistics import mean

MIN_SAMPLE = 3


def recent_split(rows, home, away, cutoff, limit=6):
    def side(team, local):
        key = "home" if local else "away"
        gf, ga = ("hg", "ag") if local else ("ag", "hg")
        played = sorted(
            (r for r in rows if r["ts"] < cutoff and r[key] == team),
            key=lambda r: r["ts"], reverse=True,
        )[:limit]
        if len(played) < MIN_SAMPLE:
            return None
        return dict(n=len(played), wins=sum(r[gf] > r[ga] for r in played),
                    gf=mean(r[gf] for r in played), ga=mean(r[ga] for r in played))

    return side(home, True), side(away, False)


def describe(match, rows=(), as_of=None):
    h, a = match["home"], match["away"]
    home, draw, away = match["p"]
    xh, xa = match["xg"]

    def n(value):
        return f"{value:.1f}".replace(".", ",")

    goals = f"Goles proyectados: {h} {n(xh)}, {a} {n(xa)}."
    if match.get("ia"):
        return [
            ("Base del análisis", "La proyección parte de estimaciones de IA y no está respaldada por el modelo histórico de esta competición."),
            ("Goles proyectados", goals),
            ("Datos insuficientes", "No hay respaldo histórico verificado para mostrar probabilidades de córners o tarjetas."),
        ]

    cutoff = match["ts"] if as_of is None else min(as_of, match["ts"])
    left, right = recent_split(rows, h, a, cutoff)
    sections = []
    for team, sample, venue in ((h, left, "en casa"), (a, right, "fuera")):
        if sample:
            sentence = (f"Ganó {sample['wins']} de sus últimos {sample['n']} partidos {venue}, "
                        f"con {n(sample['gf'])} goles a favor y {n(sample['ga'])} en contra por partido.")
        else:
            sentence = "No hay suficientes partidos previos para comparar su rendimiento en esta condición."
        sections.append((f"{team} {venue}", sentence))

    if abs(home - away) < 8 or draw >= max(home, away):
        verdict = "La proyección no marca un favorito claro entre los dos equipos."
    else:
        verdict = f"La proyección favorece a {h if home > away else a}."
    sections.append(("Lectura del partido", verdict + " " + goals))
    src = match.get("src") or {}
    model, elo = src.get("model"), src.get("elo")
    if model and elo:
        i = max((0, 2), key=lambda i: abs(model[i] - elo[i]))
        if abs(model[i] - elo[i]) >= 10:
            team = h if i == 0 else a
            sections.append(("Señales distintas",
                             f"Para la victoria de {team}, el modelo estima {model[i]} % y Elo {elo[i]} %."))
    if not match.get("counts_ok"):
        sections.append(("Datos insuficientes", "La muestra disponible no respalda pronósticos de córners o tarjetas."))
    return sections
