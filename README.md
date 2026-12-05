# Pronósticos · Grandes ligas

Página con pronósticos de goles, córners y tarjetas para Premier League, LaLiga, Serie A, Bundesliga y Ligue 1. Se actualiza sola todos los días con GitHub Actions.

## Cómo funciona

`scripts/update.py` corre solo todos los días (6:17 a. m., hora Colombia) y junta varias fuentes. Si una falla, sigue con las demás:

| Fuente | Qué aporta | Clave |
|---|---|---|
| [football-data.co.uk](https://www.football-data.co.uk) | Resultados, córners, tarjetas, árbitros, próximos partidos y cuotas | No |
| [ClubElo](http://clubelo.com) | Pronóstico propio por ranking Elo | No |
| [football-data.org](https://www.football-data.org) | Respaldo de partidos y resultados | Sí, gratis (opcional) |
| IA (tarea programada de Claude) | Champions, Europa League, Conference League, Liga BetPlay y otros torneos sin datos gratis → `data/ia.json` | No |

- `scripts/model.py`: Dixon-Coles para goles; tasas por equipo y árbitro para córners y tarjetas.
- El resultado 1X2 mezcla modelo (40 %), casas de apuestas (40 %) y Elo (20 %).
- `data/history.json` guarda los pronósticos y los califica con los resultados reales (pestaña "Aciertos").

## Secretos (Settings → Secrets and variables → Actions)

- `ACCESS_PASSWORD`: clave para entrar a la página. Sin ella la página queda abierta.
- `FOOTBALL_DATA_ORG_KEY` (opcional): clave gratis de football-data.org para tener respaldo.

La clave de acceso es una barrera sencilla, no seguridad fuerte: los datos van dentro de la página.
