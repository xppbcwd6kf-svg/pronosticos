# Pronósticos · Grandes ligas

Página con pronósticos de goles, córners y tarjetas para Premier League, LaLiga, Serie A, Bundesliga y Ligue 1. Se actualiza sola todos los días con GitHub Actions.

## Cómo funciona

- `scripts/update.py` descarga resultados, córners, tarjetas, árbitros, próximos partidos y cuotas de [football-data.co.uk](https://www.football-data.co.uk) (gratis, sin clave), recalcula y genera `index.html`.
- `scripts/model.py` tiene los modelos: Dixon-Coles para goles; tasas por equipo y por árbitro para córners y tarjetas.
- `.github/workflows/actualizar.yml` corre todo a las 6:17 a. m. (hora Colombia).

## Secretos (Settings → Secrets and variables → Actions)

- `ACCESS_PASSWORD`: la clave que se pide para entrar a la página. Sin ella la página queda abierta.

La clave de acceso es una barrera sencilla, no seguridad fuerte: los datos van dentro de la página.
