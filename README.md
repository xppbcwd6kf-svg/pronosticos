# Pronósticos · Grandes ligas

Página con pronósticos de goles, córners y tarjetas para Premier League, LaLiga, Serie A, Bundesliga y Ligue 1. Se actualiza sola todos los días con GitHub Actions.

## Cómo funciona

- `scripts/update.py` descarga partidos y estadísticas de [API-Football](https://www.api-football.com) (plan gratis, 100 consultas al día), recalcula y genera `index.html`.
- `scripts/model.py` tiene los modelos: Dixon-Coles para goles; tasas por equipo y por árbitro para córners y tarjetas.
- `data/cache.json` guarda lo ya descargado para no gastar consultas.
- `.github/workflows/actualizar.yml` corre todo a las 6:17 a. m. (hora Colombia).

## Secretos (Settings → Secrets and variables → Actions)

- `API_FOOTBALL_KEY`: la clave de API-Football.
- `ACCESS_PASSWORD`: la clave que se pide para entrar a la página. Sin ella la página queda abierta.

La clave de acceso es una barrera sencilla, no seguridad fuerte: los datos van dentro de la página.
