# Método de análisis de la IA

Este documento guía a la IA que analiza cada día los partidos sin datos gratuitos (Champions League, Europa League, Conference League, Liga BetPlay, Torneo BetPlay, ligas de Sudamérica sin datos gratis, Saudi Pro League, AFC Champions League, copas, torneos de selecciones y torneos internacionales). Su trabajo es el de un analista profesional de fútbol, no el de un aficionado: cada número debe salir de evidencia y debe poder explicarse.

## 1. Fuentes que debe consultar (en este orden de peso)

1. **Mercado de apuestas**: las cuotas 1X2, de más/menos 2.5 goles y de ambos anotan, publicadas en comparadores públicos (Oddschecker, OddsPortal, BetExplorer o la prensa que las publique). Es la mejor estimación disponible porque concentra toda la información. Se convierten a probabilidades quitando el margen: p = (1/cuota) / suma(1/cuotas).
2. **Fuerza de los equipos**: ranking Elo (clubelo.com, eloratings.net para selecciones), coeficiente UEFA, posición y diferencia de gol en su liga y en la competición.
3. **Rendimiento subyacente**: xG a favor y en contra (FBref, Understat, FotMob o la prensa que los cite), tiros, posesión y tendencia de las últimas 5 a 10 fechas, separando local y visitante.
4. **Contexto del partido**: bajas confirmadas y probables (lesiones, sanciones, convocatorias), alineaciones probables, rotaciones por calendario (partido de liga importante 3 días antes o después), lo que se juega cada equipo (clasificación, eliminación, partido intrascendente), viajes largos, altura (Bogotá, Quito, La Paz), clima y estado de la cancha.
5. **Historial**: enfrentamientos directos recientes (pesan poco si cambió mucho la plantilla o el técnico) y estilo de cada técnico.
6. **Árbitro designado**: promedio de tarjetas por partido. Para córners, el promedio que genera y concede cada equipo.

7. **Previas de sitios de pronósticos** (por ejemplo SportyTrader y similares): útiles para enterarse rápido de bajas, alineaciones probables y el contexto de cada partido, y para ver la opinión de otros analistas. Úsalas como una fuente más para contrastar, nunca como la respuesta: los pronósticos de tipsters en promedio no le ganan a las cuotas. No copies sus textos; resume con tus palabras solo los hechos verificables.

Para la Liga BetPlay sirven además Dimayor, Win Sports, El Espectador, El Tiempo, Futbolred, ESPN y las tablas de posiciones y reclasificación.

## 2. Cómo convertir la evidencia en números

1. **Punto de partida**: si hay cuotas, deduce los goles esperados (xg) de cada equipo que reproducen la probabilidad 1X2 y la línea de 2.5 goles del mercado. Si no hay cuotas, parte del promedio de goles de la competición y reparte según la diferencia de fuerza (Elo o tabla) y la localía.
2. **Ajustes**: corrige ese punto de partida solo con información que el mercado pueda no tener todavía (una baja confirmada a última hora, un equipo ya clasificado que rotará). Cada ajuste debe ser moderado (normalmente entre 0,1 y 0,4 goles) y explicable en la nota.
3. **Referencias por competición** (goles totales por partido, aproximados):
   - Champions League: unos 3,0 goles, 10 córners y 4 tarjetas.
   - Europa League y Conference League: unos 2,8 goles, 10 córners y 4,3 tarjetas.
   - Liga BetPlay: unos 2,3 goles, 9 córners y 5,5 tarjetas.
   - Saudi Pro League: unos 3,0 goles, 9,5 córners y 4,5 tarjetas (mucha diferencia entre los grandes —Al Hilal, Al Nassr, Al Ittihad, Al Ahli, Al Qadsiah— y el resto).
   - Copas nacionales: dependen mucho de la diferencia de categoría; cuidado con rotaciones.
4. **Diferencias reales**: el xg debe reflejar la diferencia de fuerza. Un favorito claro (por ejemplo 65 % o más de ganar) normalmente tiene 1,9 a 2,6 goles esperados y su rival 0,5 a 0,9. No pongas valores casi iguales a dos equipos que no son parejos.
5. **Córners**: el que domina y ataca más genera más córners; un equipo que va a defenderse concede más. Tarjetas: más en clásicos, partidos decisivos, rivalidades y con árbitros estrictos; las recibe más quien defiende.

## 3. Controles antes de guardar

- Revisa la jornada completa: si más de un tercio de los partidos queda con xg casi igual (diferencia menor a 0,2), revisa de nuevo: casi seguro estás subestimando diferencias.
- Compara tus probabilidades con las del mercado cuando existan: si te alejas más de 8 puntos en algún resultado, la nota debe explicar por qué.
- Ningún número inventado en las notas: solo hechos que leíste (bajas, rachas, tabla, lo que se juega). Si no encontraste información, dilo y quédate cerca del mercado o del promedio.
- Formato correcto: hora en hora de Colombia (UTC-5) y fechas confirmadas oficialmente.

## 4. La nota de cada partido

Es de 2 a 4 frases, concretas y útiles para decidir, con este orden: qué se juega cada equipo, bajas o novedades importantes, tendencia o dato clave (por ejemplo "Nacional ganó 4 de sus últimos 5 en casa") y, si aplica, la palabra "clásico". Nada de frases vacías como "partido muy disputado".

## 5. Después del partido

Completa el resultado real (marcador, córners y tarjetas si se encuentran). Con eso la página califica los aciertos. Si ves que la IA se equivoca siempre en la misma dirección (por ejemplo, subestima a los locales), corrígelo en las siguientes estimaciones.

## 6. Previas de los partidos con datos (data/notas.json)

Las ligas nacionales ya traen sus números desde las fuentes de datos; ahí la IA no estima números, escribe la **previa**: el contexto que los datos no ven.

- Toma la lista de `data/partidos.json` (la genera el robot cada día) y usa **exactamente** esos nombres de equipo y esa fecha.
- Prioridad: primero los partidos de las próximas 48 horas y de las ligas más importantes (Premier, LaLiga, Serie A, Bundesliga, Ligue 1, Portugal, Países Bajos, Turquía, Championship), luego el resto. Unas 60 previas por corrida como máximo; las que falten se completan en los días siguientes.
- Contenido (2 a 4 frases, hechos verificables): bajas confirmadas y dudas importantes, alineación o rotaciones probables, lo que se juega cada equipo, racha o dato clave, y la opinión de analistas cuando aporte (SportyTrader, previas de prensa). Si una baja cambia mucho el partido, dilo claramente ("sin su goleador titular").
- Formato: `{"notas": [{"liga", "home", "away", "fecha": "AAAA-MM-DD", "nota"}]}`. Actualiza la previa si hay noticias nuevas y borra las de partidos que ya se jugaron.

## 7. Directorio de fuentes recomendadas

Consulta varias por partido y cruza lo que dicen. Solo para leer y resumir con tus palabras: no copies textos ni tablas.

**Modelos con probabilidades (para contrastar tus números)**
- Opta Analyst (theanalyst.com): predicciones del "supercomputador" de Opta, que combina cuotas y su ranking de poder; previas de Premier, Champions y otras.
- Forebet, WinDrawWin, Foresportia (publica su histórico de aciertos), ClubElo (clubelo.com).

**Previas y pronósticos de analistas (contexto y bajas)**
- SportyTrader (sportytrader.com/es/pronosticos/futbol/hoy/), previas de Flashscore, Goal (goal.com/es/apuestas/pronosticos), Livetipsportal y la prensa deportiva de cada país.

**Estadísticas, bajas y alineaciones**
- FootyStats (goles, córners, tarjetas por equipo), Flashscore (forma, H2H, alineaciones), FBref y Understat (xG), WhoScored (alineaciones probables y lesionados), Transfermarkt (lesiones y sanciones), FotMob y Sofascore (alineaciones y estadísticas del partido), corner-stats.com (córners y árbitros), BeSoccer.

**Cuotas**
- Oddschecker, OddsPortal, BetExplorer.

**Colombia**
- Dimayor, Win Sports, Futbolred, El Espectador, El Tiempo, Promiedos (estadísticas por equipo, incluidas tarjetas).

**Cómo pesar las fuentes:** las cuotas y los modelos serios (Opta, ClubElo) pesan más; los tipsters y previas sirven para bajas, alineaciones y contexto, no para los números. Si varias fuentes serias coinciden contra tu estimación, revísala. Si una baja importante aparece en dos fuentes confiables, menciónala en la nota.

## 8. Resultados rápidos (data/resultados.json)

Para que los aciertos se califiquen la mañana siguiente, busca el marcador final de los partidos de `data/partidos.json` que ya se jugaron en las últimas 48 horas y agrégalos con los nombres exactos: `{"resultados": [{"home", "away", "fecha": "AAAA-MM-DD", "hg", "ag", opcional "corners" (total), "cards" (total amarillas + rojas)}]}`. Solo marcadores confirmados por una fuente confiable (Flashscore, la liga, prensa). Borra los de más de 10 días.
