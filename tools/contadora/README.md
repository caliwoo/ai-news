# Contadora / Las Perlas live dashboard

Live page: https://caliwoo.github.io/ai-news/contadora/

- `static/contadora/` — the page (HTML/CSS/JS). Hugo copies it as-is, so every
  `./publish.sh` digest deploy ships it again. `static/contadora/data/` is a seed
  copy used only if the live data branch can't be reached.
- `tools/contadora/fetch.py` — fetches SERVIR GOES-19 IR + GLM, NHC surface charts,
  PMZ117 (OFFPZ8), and, only when a newer cycle exists, GFS 0.25° + GFS-Wave global
  0.16° (wind, gust, Hs, CAPE SB/ML/MU, 10 m–500 hPa shear) and HYCOM ESPC-D-V02
  currents, then recomputes the motor window (7.5 kt, 34.1 nm, daylight by 18:18).
- `.github/workflows/contadora.yml` — runs `fetch.py` every ~15 min and commits the
  result to the **`contadora-data`** branch only. It never pushes to `main` or
  `gh-pages`, so `publish.sh` keeps working. The page reads that branch through
  raw.githubusercontent.com.
- `notas.json` — the 2-hourly routine's notes (Cali's forecast status, observed
  day, 22:00 verdict, delivered window). The Action copies it to the data branch
  only if missing; update it on the `contadora-data` branch.

Run locally: `pip install -r tools/contadora/requirements.txt && python tools/contadora/fetch.py --out /tmp/cdata`
