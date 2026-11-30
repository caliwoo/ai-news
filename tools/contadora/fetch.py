#!/usr/bin/env python3
"""Contadora / Las Perlas live dashboard fetcher.

Writes into OUT (default: ./contadora-data):
  live.json   - every run: SERVIR IR/GLM, NHC charts, PMZ117, status, errors
  model.json  - GFS/GFS-Wave/HYCOM/CAPE series + motor window; recomputed only
                when a newer GFS or HYCOM cycle is on the server
  ir_gulf.png, ir_close.png, nhc_*.gif, pmz117.txt

Never invents numbers: if a source fails, the error is recorded and the
previous value (with its own timestamp/cycle) is kept and labelled as such.
"""
import argparse, datetime as dt, io, json, math, os, re, sys, time, traceback, glob, shutil
import requests
import numpy as np
from PIL import Image, ImageDraw

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) contadora-dashboard"}
UTC = dt.timezone.utc
PTY = dt.timezone(dt.timedelta(hours=-5))
KT = 1.943844
CONTADORA = (8.627, -79.037)
AMADOR = (8.92, -79.53)
ROUTE_NM = 34.1
MOTOR_KT = 7.5
BRG = 121.0  # Amador -> Contadora course used in the brief's window scripts (~118-121 T)
SERVIR_BBOX = dict(xmin=-121.0, ymin=-2.2, xmax=-44.9, ymax=33.2)
WIN_DAYS = ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"]
FORECAST_END_UTC = dt.datetime(2026, 12, 10, 5, tzinfo=UTC)  # end of Tue 9 Dec PTY
ROUTE_PTS = {"start": (8.92, -79.53), "mid": (8.78, -79.28), "contadora": (8.627, -79.037)}
# GFS cell choice, same as the 2-hourly routine's window (gfs18_route_nn): start = nearest
# GFS cell to Amador (9.00N 79.50W, land-flagged); mid/Contadora = nearest water cell.
# Extra "bahia" = open-bay cell 8.75N 79.50W, shown as a warning, not used for the verdict.
GFS_PTS = {"start": ((8.92, -79.53), False), "bahia": ((8.75, -79.50), False),
           "mid": ((8.78, -79.28), True), "contadora": ((8.627, -79.037), True)}
CAPE_PTS = {
    "Ciudad (Amador) 9.00N 79.50W": (9.00, -79.50),
    "Intermedio 1 8.75N 79.50W": (8.75, -79.50),
    "Intermedio 2 8.75N 79.25W": (8.75, -79.25),
    "Contadora 8.75N 79.00W": (8.75, -79.00),
    "Contadora alt 8.50N 79.00W": (8.50, -79.00),
}
NHC_CHARTS = {
    "pyee79": ("https://tgftp.nws.noaa.gov/fax/PYEE79.gif", "NHC 24 h superficie (fax PYEE79)"),
    "atlsfc24": ("https://www.nhc.noaa.gov/tafb_latest/atlsfc24_latestBW.gif", "NHC/TAFB 24 h superficie (más reciente)"),
    "pyee10": ("https://tgftp.nws.noaa.gov/fax/PYEE10.gif", "NHC 24 h superficie (fax PYEE10)"),
    "atlsfc72": ("https://www.nhc.noaa.gov/tafb_latest/atlsfc72_latestBW.gif", "NHC/TAFB 72 h superficie"),
}
PMZ_URL = "https://tgftp.nws.noaa.gov/data/raw/fz/fzpn28.knhc.off.pz8.txt"
NOMADS = "https://nomads.ncep.noaa.gov"
HYCOM_BASE = ("https://tds.hycom.org/thredds/dodsC/datasets/ESPC-D-V02/data/forecasts/"
              "US058GCOM-OPSnce.espc-d-031-hycom_fcst_glby008_{init}_t{tau:04d}_{var}.nc")

def now_utc():
    return dt.datetime.now(UTC).replace(microsecond=0)

def iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None

DIAS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]

def pty_str(t):
    if not t:
        return None
    l = t.astimezone(PTY)
    return f"{DIAS[l.weekday()]} {l.day} {MESES[l.month - 1]} {l:%H:%M} PTY"

def get(url, timeout=60, **kw):
    last = None
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=timeout, **kw)
            return r
        except Exception as e:
            last = e
            time.sleep(2 + 3 * i)
    raise last

def load_json(p, default):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return default

def save_json(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, default=str)
    os.replace(tmp, p)

def cape_range(c):
    if c is None or (isinstance(c, float) and math.isnan(c)):
        return None
    return "bajo" if c < 500 else "moderado" if c <= 1500 else "alto" if c <= 2500 else "extremo"

def rnd(x, n=1):
    try:
        if x is None or math.isnan(x):
            return None
    except TypeError:
        return None
    return round(float(x), n)

# ---------------------------------------------------------------- SERVIR IR / GLM
def servir_list(d, cant=8):
    r = get(f"https://www.servir.net/goes1/soap.php?dir={d}&cant={cant}", timeout=40)
    r.raise_for_status()
    j = r.json()
    files = ["https:" + f.replace("\\/", "/").replace("//www", "//www", 1) if f.startswith("//") else f for f in j["files"]]
    return files, j.get("bbox")

def fname_time(url):
    m = re.search(r"(\d{4})\.(\d{2})\.(\d{2})\.(\d{2})\.(\d{2})\.cathalac", url)
    return dt.datetime(*map(int, m.groups()), tzinfo=UTC) if m else None

def lonlat_px(W, H, lon, lat):
    b = SERVIR_BBOX
    return (lon - b["xmin"]) / (b["xmax"] - b["xmin"]) * W, (b["ymax"] - lat) / (b["ymax"] - b["ymin"]) * H

def ir_level(px):
    """SERVIR IR scale: transparent/black = clear; gray = bajo; cyan/blue = medio;
    green-yellow-red-magenta = more cloud / higher rain signal. Automatic pixel colour read."""
    r, g, b, a = [int(v) for v in px]
    if a < 30 or max(r, g, b) < 25:
        return 0
    mx, mn = max(r, g, b), min(r, g, b)
    if mx - mn < 30:
        return 1  # gray
    import colorsys
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    h *= 360
    if 160 <= h < 260:
        return 2  # cyan/blue
    if 75 <= h < 160:
        return 3  # green
    if 40 <= h < 75:
        return 4  # yellow
    if h < 40 or h >= 340:
        return 5  # orange/red
    return 6  # magenta/purple

LEVEL_NAMES = {0: "despejado (negro)", 1: "gris (bajo)", 2: "cian/azul (medio)", 3: "verde",
               4: "amarillo", 5: "naranja/rojo", 6: "magenta"}

def do_servir(out, live, prev):
    sec = {"fuente": "SERVIR.net GOES-19 banda 14 IR + GLM (CATHALAC)",
           "metodo": "soap.php?dir=goes16-ir14 / goes16-glm; extensión del mapa xmin=-121 ymin=-2.2 xmax=-44.9 ymax=33.2"}
    irs, bbox = servir_list("goes16-ir14", 8)
    if bbox:
        # order [ymin, xmax, xmin, ymax]
        SERVIR_BBOX.update(ymin=bbox[0], xmax=bbox[1], xmin=bbox[2], ymax=bbox[3])
    irs = sorted(irs, key=lambda u: fname_time(u) or dt.datetime.min.replace(tzinfo=UTC))
    try:
        glms, _ = servir_list("goes16-glm", 8)
        glm_by_t = {fname_time(u): u for u in glms}
    except Exception as e:
        glms, glm_by_t = [], {}
        live["errores"].append(f"SERVIR GLM lista: {e}")
    ir_url = irs[-1]
    t = fname_time(ir_url)
    sec["ir_archivo"] = ir_url
    sec["ir_utc"] = iso(t)
    sec["ir_pty"] = pty_str(t)
    old = (prev or {}).get("satelite", {})
    if old.get("ir_utc") == iso(t) and os.path.exists(os.path.join(out, "ir_gulf.png")):
        old["nuevo_cuadro"] = False
        old["revisado_utc"] = iso(now_utc())
        return old
    r = get(ir_url, timeout=90); r.raise_for_status()
    ir = Image.open(io.BytesIO(r.content)).convert("RGBA")
    W, H = ir.size
    glm_url = glm_by_t.get(t) or (sorted(glms, key=lambda u: fname_time(u))[-1] if glms else None)
    g = None
    if glm_url:
        try:
            rg = get(glm_url, timeout=60); rg.raise_for_status()
            g = Image.open(io.BytesIO(rg.content)).convert("RGBA")
            sec["glm_archivo"] = glm_url
            sec["glm_utc"] = iso(fname_time(glm_url))
            sec["glm_pty"] = pty_str(fname_time(glm_url))
        except Exception as e:
            live["errores"].append(f"SERVIR GLM imagen: {e}")
    a = np.array(ir)
    X, Y = lonlat_px(W, H, CONTADORA[1], CONTADORA[0])
    km_per_px = (SERVIR_BBOX["xmax"] - SERVIR_BBOX["xmin"]) / W * 111 * math.cos(math.radians(8.6))
    sec["km_por_pixel"] = round(km_per_px, 1)
    sec["isla_pixel"] = LEVEL_NAMES[ir_level(a[int(Y), int(X)])]
    def maxlev(rkm):
        rp = int(math.ceil(rkm / km_per_px)); best = 0
        for dy in range(-rp, rp + 1):
            for dx in range(-rp, rp + 1):
                if math.hypot(dx, dy) * km_per_px <= rkm:
                    best = max(best, ir_level(a[int(Y) + dy, int(X) + dx]))
        return best
    sec["max_10km"] = LEVEL_NAMES[maxlev(10)]
    sec["max_50km"] = LEVEL_NAMES[maxlev(50)]
    ax, ay = lonlat_px(W, H, AMADOR[1], AMADOR[0])
    sec["ciudad_pixel"] = LEVEL_NAMES[ir_level(a[int(ay), int(ax)])]
    comp = Image.alpha_composite(Image.new("RGBA", ir.size, (0, 0, 0, 255)), ir)
    if g is not None:
        g2 = g.resize(ir.size, Image.NEAREST)
        comp = Image.alpha_composite(comp, g2)
        ga = np.array(g); gW, gH = g.size
        ys, xs = np.nonzero(ga[..., 3] > 0)
        if len(xs):
            b = SERVIR_BBOX
            lons = b["xmin"] + xs / gW * (b["xmax"] - b["xmin"])
            lats = b["ymax"] - ys / gH * (b["ymax"] - b["ymin"])
            dist = np.hypot((lons - CONTADORA[1]) * math.cos(math.radians(8.6)), lats - CONTADORA[0]) * 111
            i = int(dist.argmin())
            sec["glm_mas_cercano_km"] = int(round(dist[i]))
            sec["glm_mas_cercano"] = f"{lats[i]:.2f}N {-lons[i]:.2f}W"
            sec["glm_px_50km"] = int((dist < 50).sum())
            sec["glm_px_150km"] = int((dist < 150).sum())
        else:
            sec["glm_mas_cercano_km"] = None
            sec["glm_nota"] = "sin rayos en el cuadro GLM"
    for name, d, sc in (("ir_close.png", 1.0, 8), ("ir_gulf.png", 3.0, 3)):
        x0, y0 = lonlat_px(W, H, CONTADORA[1] - d, CONTADORA[0] + d)
        x1, y1 = lonlat_px(W, H, CONTADORA[1] + d, CONTADORA[0] - d)
        c = comp.crop((int(x0), int(y0), int(x1), int(y1)))
        c = c.resize((c.width * sc, c.height * sc), Image.NEAREST)
        dr = ImageDraw.Draw(c)
        cx, cy = (X - int(x0)) * sc, (Y - int(y0)) * sc
        dr.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), outline=(255, 255, 255, 255), width=3)
        dr.text((cx + 12, cy - 6), "Contadora", fill=(255, 255, 255, 255))
        px_, py_ = (ax - int(x0)) * sc, (ay - int(y0)) * sc
        dr.rectangle((px_ - 6, py_ - 6, px_ + 6, py_ + 6), outline=(255, 0, 255, 255), width=3)
        dr.text((px_ + 9, py_ - 16), "Amador", fill=(255, 0, 255, 255))
        dr.rectangle((0, 0, c.width, 18), fill=(0, 0, 0, 255))
        dr.text((4, 3), f"SERVIR GOES-19 IR {pty_str(t)}" + (" + GLM" if g is not None else ""), fill=(255, 255, 255, 255))
        c.convert("RGB").save(os.path.join(out, name), optimize=True)
    sec["nuevo_cuadro"] = True
    sec["revisado_utc"] = iso(now_utc())
    return sec

# ---------------------------------------------------------------- NHC charts
def do_nhc(out, live, prev):
    res = {}
    old = (prev or {}).get("nhc", {})
    for k, (url, label) in NHC_CHARTS.items():
        o = old.get(k, {})
        try:
            r = get(url, timeout=60); r.raise_for_status()
            lm = r.headers.get("Last-Modified")
            fn = f"nhc_{k}.gif"
            changed = lm != o.get("last_modified") or not os.path.exists(os.path.join(out, fn))
            if changed:
                with open(os.path.join(out, fn), "wb") as f:
                    f.write(r.content)
            lmt = None
            if lm:
                lmt = dt.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S GMT").replace(tzinfo=UTC)
            res[k] = dict(titulo=label, url=url, archivo=fn, last_modified=lm,
                          last_modified_pty=pty_str(lmt) if lmt else None,
                          nueva_emision=bool(o) and lm != o.get("last_modified"),
                          cambio_utc=iso(now_utc()) if (bool(o) and lm != o.get("last_modified")) else o.get("cambio_utc"))
        except Exception as e:
            live["errores"].append(f"NHC {k}: {e}")
            if o:
                o["error"] = str(e); res[k] = o
    return res

# ---------------------------------------------------------------- PMZ117
def do_pmz(out, live, prev):
    r = get(PMZ_URL, timeout=60); r.raise_for_status()
    txt = r.text.replace("\r", "")
    lm = r.headers.get("Last-Modified")
    hdr = re.search(r"(FZPN28\s+KNHC\s+\d{6})", txt)
    issued = re.search(r"^\s*(\d{3,4} [AP]M [A-Z]{3} [A-Z]{3} [A-Z]{3} \d{1,2} \d{4})", txt, re.M | re.I)
    m = re.search(r"(PMZ117.*?)(?:\n\$\$|\Z)", txt, re.S)
    block = m.group(1).strip() if m else None
    if block:
        with open(os.path.join(out, "pmz117.txt"), "w") as f:
            f.write(block + "\n")
    else:
        live["errores"].append("PMZ117: zona no encontrada en el texto OFFPZ8")
    o = (prev or {}).get("pmz117", {})
    return dict(url=PMZ_URL, pagina="https://www.nhc.noaa.gov/text/MIAOFFPZ8.shtml",
                encabezado=hdr.group(1) if hdr else None, emitido=issued.group(1) if issued else None,
                last_modified=lm, texto=block,
                nueva_emision=bool(o) and (hdr.group(1) if hdr else None) != o.get("encabezado"),
                nota="La zona PMZ117 incluye la costa de Colombia: 'mares 3–5 ft' es para toda la zona, no una medida en la ruta Amador–Contadora. Comparar con GFS-Wave Hs en la ruta.")

# ---------------------------------------------------------------- GFS / GFS-Wave
def fhours(init):
    start = max(0, int((now_utc() - init).total_seconds() // 3600) - 1)
    end = min(384, int(math.ceil((FORECAST_END_UTC - init).total_seconds() / 3600)))
    hs = [h for h in range(start, min(end, 120) + 1)]
    hs += [h for h in range(123, end + 1, 3) if h > max(start, 120)]
    return hs

def exists(url):
    try:
        r = requests.head(url, headers=UA, timeout=30)
        return r.status_code == 200
    except Exception:
        return False

def newest_gfs():
    t = now_utc()
    base = t.replace(minute=0, second=0, hour=(t.hour // 6) * 6)
    for k in range(0, 6):
        init = base - dt.timedelta(hours=6 * k)
        d, hh = init.strftime("%Y%m%d"), init.strftime("%H")
        need = fhours(init)[-1]
        a = f"{NOMADS}/pub/data/nccf/com/gfs/prod/gfs.{d}/{hh}/atmos/gfs.t{hh}z.pgrb2.0p25.f{need:03d}.idx"
        w = f"{NOMADS}/pub/data/nccf/com/gfs/prod/gfs.{d}/{hh}/wave/gridded/gfswave.t{hh}z.global.0p16.f{need:03d}.grib2.idx"
        if exists(a) and exists(w):
            return init
    return None

def dl(url, path):
    for i in range(4):
        try:
            r = requests.get(url, headers=UA, timeout=90)
            if r.status_code == 200 and r.content[:4] == b"GRIB":
                with open(path, "wb") as f:
                    f.write(r.content)
                return True
        except Exception:
            pass
        time.sleep(3 + 5 * i)
    return False

def fetch_gfs(init, tmp, log):
    d, hh = init.strftime("%Y%m%d"), init.strftime("%H")
    os.makedirs(f"{tmp}/gfs", exist_ok=True); os.makedirs(f"{tmp}/wave", exist_ok=True)
    box = "subregion=&toplat=9.3&bottomlat=8.3&leftlon=280.2&rightlon=281.3"
    miss = []
    for fh in fhours(init):
        F = f"{fh:03d}"
        a = (f"{NOMADS}/cgi-bin/filter_gfs_0p25_1hr.pl?dir=%2Fgfs.{d}%2F{hh}%2Fatmos&file=gfs.t{hh}z.pgrb2.0p25.f{F}"
             "&var_UGRD=on&var_VGRD=on&var_GUST=on&var_CAPE=on&var_CIN=on&var_HGT=on"
             "&lev_10_m_above_ground=on&lev_surface=on&lev_90-0_mb_above_ground=on&lev_180-0_mb_above_ground=on"
             f"&lev_255-0_mb_above_ground=on&lev_500_mb=on&{box}")
        w = (f"{NOMADS}/cgi-bin/filter_gfswave.pl?dir=%2Fgfs.{d}%2F{hh}%2Fwave%2Fgridded&file=gfswave.t{hh}z.global.0p16.f{F}.grib2"
             f"&var_HTSGW=on&lev_surface=on&{box}")
        pa, pw = f"{tmp}/gfs/f{F}.grb", f"{tmp}/wave/f{F}.grb"
        if not (os.path.exists(pa) and os.path.getsize(pa) > 0):
            if not dl(a, pa): miss.append(f"gfs f{F}")
            time.sleep(0.5)
        if not (os.path.exists(pw) and os.path.getsize(pw) > 0):
            if not dl(w, pw): miss.append(f"wave f{F}")
            time.sleep(0.5)
    if miss:
        log.append(f"GFS {d} {hh}z: faltaron {len(miss)} archivos ({', '.join(miss[:6])}{'…' if len(miss) > 6 else ''})")
    return miss

def nearest(da_lat, da_lon, la, lo, mask=None):
    LA, LO = np.meshgrid(da_lat, da_lon, indexing="ij")
    dist = np.hypot(LA - la, (LO - lo % 360) * math.cos(math.radians(la)))
    if mask is not None:
        dist = np.where(mask, dist, np.inf)
    k = np.unravel_index(int(np.argmin(dist)), dist.shape)
    return k

def extract_gfs(tmp, init):
    import cfgrib, warnings
    warnings.filterwarnings("ignore")
    route, cape = [], []
    wave = {}
    for fn in sorted(glob.glob(f"{tmp}/wave/f*.grb")):
        fh = int(fn[-7:-4])
        try:
            x = cfgrib.open_dataset(fn, indexpath="")
        except Exception:
            continue
        hs = x["swh"].values
        for p, ((la, lo), _w) in GFS_PTS.items():
            k = nearest(x.latitude.values, x.longitude.values, la, lo, ~np.isnan(hs))
            wave[(fh, p)] = float(hs[k])
    for fn in sorted(glob.glob(f"{tmp}/gfs/f*.grb")):
        fh = int(fn[-7:-4])
        try:
            dss = cfgrib.open_datasets(fn, indexpath="")
        except Exception:
            continue
        d = {}
        for x in dss:
            for v in x.data_vars:
                d[(v, x[v].attrs.get("GRIB_typeOfLevel"))] = x[v]
        vt = (init + dt.timedelta(hours=fh))
        lat = dss[0].latitude.values; lon = dss[0].longitude.values
        oro = d.get(("orog", "surface"))
        oro_v = oro.values if oro is not None else None
        def val(key, k):
            a = d[key].values
            if a.ndim == 3:
                return None
            return float(a[k])
        for p, ((la, lo), water) in GFS_PTS.items():
            k = nearest(lat, lon, la, lo, (oro_v <= 1) if (water and oro_v is not None) else None)
            try:
                u = val(("u10", "heightAboveGround"), k); v = val(("v10", "heightAboveGround"), k)
                gst = val(("gust", "surface"), k)
            except KeyError:
                continue
            route.append(dict(fh=fh, utc=iso(vt), pt=p, glat=float(lat[k[0]]), glon=float(lon[k[1]]) - 360,
                              orog_m=round(float(oro_v[k])) if oro_v is not None else None,
                              ws=rnd(math.hypot(u, v) * KT, 2), wd=rnd((math.degrees(math.atan2(-u, -v))) % 360, 0),
                              g=rnd(gst * KT, 2) if gst is not None else None, hs=rnd(wave.get((fh, p)), 2)))
        for name, (la, lo) in CAPE_PTS.items():
            k = nearest(lat, lon, la, lo)
            try:
                cl = d[("cape", "pressureFromGroundLayer")]; ci = d[("cin", "pressureFromGroundLayer")]
                lev = list(cl.pressureFromGroundLayer.values)
                def L(da, pa):
                    return float(da.values[lev.index(pa)][k])
                u10 = val(("u10", "heightAboveGround"), k); v10 = val(("v10", "heightAboveGround"), k)
                uu = d[("u", "isobaricInhPa")].values; vv = d[("v", "isobaricInhPa")].values
                u5 = float(uu[k] if uu.ndim == 2 else uu[0][k]); v5 = float(vv[k] if vv.ndim == 2 else vv[0][k])
                row = dict(fh=fh, utc=iso(vt), punto=name, orog_m=round(float(oro_v[k])) if oro_v is not None else None,
                           sbcape=val(("cape", "surface"), k), sbcin=rnd(val(("cin", "surface"), k), 0),
                           mlcape_90_0=L(cl, 9000), cape_180_0=L(cl, 18000), mucape_255_0=L(cl, 25500),
                           mlcin_90_0=rnd(L(ci, 9000), 0), mucin_255_0=rnd(L(ci, 25500), 0),
                           shear_kt=rnd(math.hypot(u5 - u10, v5 - v10) * KT, 1))
                row["cape_max"] = max(row["sbcape"], row["mlcape_90_0"], row["cape_180_0"], row["mucape_255_0"])
                row["rango"] = cape_range(row["cape_max"])
                row["no_recomendable"] = bool(row["cape_max"] > 1500 and row["shear_kt"] >= 20)
                cape.append(row)
            except (KeyError, ValueError, IndexError):
                continue
    return route, cape

# ---------------------------------------------------------------- HYCOM
def hycom_url(init, tau, var):
    return HYCOM_BASE.format(init=init, tau=tau, var=var)

def newest_hycom():
    t = now_utc()
    for k in range(0, 10):
        c = (t - dt.timedelta(hours=12 * k)).replace(minute=0, second=0)
        c = c.replace(hour=12 if c.hour >= 12 else 0)
        init = c.strftime("%Y%m%d%H")
        if exists(hycom_url(init, 0, "u3z") + ".dds"):
            return init
    return None

def fetch_hycom(init):
    from netCDF4 import Dataset
    i0 = dt.datetime.strptime(init, "%Y%m%d%H").replace(tzinfo=UTC)
    targets = set()
    for day in WIN_DAYS:
        for hr in range(6, 17):
            T = dt.datetime.fromisoformat(day).replace(hour=hr, tzinfo=PTY).astimezone(UTC)
            tau = (T - i0).total_seconds() / 3600
            if tau >= 0 and tau % 3 == 0 and tau <= 180:
                targets.add(int(tau))
    tn = int(((now_utc() - i0).total_seconds() / 3600) // 3 * 3)
    for tau in range(max(0, tn), min(180, tn + 24) + 1, 3):
        targets.add(tau)
    rows, errs = [], []
    grid = None
    for tau in sorted(targets):
        try:
            out = {}
            for comp in ("u3z", "v3z"):
                ds = Dataset(hycom_url(init, tau, comp))
                if grid is None:
                    lat = ds["lat"][:]; lon = ds["lon"][:]
                    L = (lambda x: x % 360) if lon.max() > 180 else (lambda x: x)
                    j0 = int(np.argmin(abs(lat - 8.4))); j1 = int(np.argmin(abs(lat - 9.2)))
                    k0 = int(np.argmin(abs(lon - L(-79.8)))); k1 = int(np.argmin(abs(lon - L(-78.8))))
                    grid = (j0, j1, k0, k1, np.array(lat[j0:j1 + 1]), np.array(lon[k0:k1 + 1]), L)
                j0, j1, k0, k1, la, lo, L = grid
                v = [x for x in ds.variables if x.startswith("water_")][0]
                out[comp] = ds[v][0, 0, j0:j1 + 1, k0:k1 + 1]
                ds.close()
            m = np.ma.getmaskarray(out["u3z"]) | np.ma.getmaskarray(out["v3z"])
            vt = i0 + dt.timedelta(hours=tau)
            for p, (y, x) in ROUTE_PTS.items():
                LA, LO = np.meshgrid(la, lo, indexing="ij")
                dist = np.where(m, 1e9, np.hypot(LA - y, (LO - L(x)) * math.cos(math.radians(y))))
                k = np.unravel_index(int(np.argmin(dist)), dist.shape)
                u = float(out["u3z"][k]); vv = float(out["v3z"][k])
                B = math.radians(BRG)
                rows.append(dict(tau=tau, utc=iso(vt), pt=p, glat=rnd(float(la[k[0]]), 3), glon=rnd(float(lo[k[1]]) - 360 if lo.max() > 180 else float(lo[k[1]]), 3),
                                 kt=rnd(math.hypot(u, vv) * KT, 2), hacia=rnd(math.degrees(math.atan2(u, vv)) % 360, 0),
                                 along=rnd((u * math.sin(B) + vv * math.cos(B)) * KT, 2)))
        except Exception as e:
            errs.append(f"tau {tau}: {e}")
    return rows, errs

# ---------------------------------------------------------------- window
def window(route, cape, cur):
    from collections import defaultdict
    G = defaultdict(dict)
    for r in route:
        if r["pt"] in ROUTE_PTS:
            G[r["utc"]][r["pt"]] = r
    Cu = defaultdict(dict)
    for r in cur:
        Cu[r["utc"]][r["pt"]] = r
    rows = []
    for day in WIN_DAYS:
        for hr in range(6, 17):
            Tl = dt.datetime.fromisoformat(day).replace(hour=hr, tzinfo=PTY)
            T = Tl.astimezone(UTC); key = iso(T)
            if len(G.get(key, {})) < 3 or len(Cu.get(key, {})) < 3:
                continue  # only hours where GFS (hourly) and HYCOM (3-hourly) both exist
            along = sum(Cu[key][p]["along"] for p in ROUTE_PTS) / 3
            worst = min(Cu[key][p]["along"] for p in ROUTE_PTS)
            hrs = ROUTE_NM / (MOTOR_KT + along); hrsw = ROUTE_NM / (MOTOR_KT + worst)
            eta = Tl + dt.timedelta(hours=hrs); etaw = Tl + dt.timedelta(hours=hrsw)
            spanall = [r for r in route if T <= dt.datetime.fromisoformat(r["utc"].replace("Z", "+00:00")) <= T + dt.timedelta(hours=math.ceil(hrsw))]
            span = [r for r in spanall if r["pt"] in ROUTE_PTS]
            bay = [r for r in spanall if r["pt"] == "bahia"]
            mx = max(r["ws"] for r in span); mg = max((r["g"] or 0) for r in span)
            hsv = [r["hs"] for r in span if r["hs"] is not None]
            mh = max(hsv) if hsv else None
            cw = [c for c in cape if T <= dt.datetime.fromisoformat(c["utc"].replace("Z", "+00:00")) <= etaw.astimezone(UTC)]
            def s4(a, w):
                return w >= 12 if a < 40 else (w >= 8 if a <= 160 else w >= 10)
            twa = {}
            for p in ROUTE_PTS:
                g = G[key][p]; a = abs(((g["wd"] - BRG + 180) % 360) - 180); twa[p] = (a, g["ws"])
            sail = all(s4(a, w) for a, w in twa.values())
            r = dict(salida_pty=f"{DIAS[Tl.weekday()]} {Tl.day:02d} {hr:02d}:00", dia=day, hora=f"{hr:02d}:00",
                     viento_max_kt=rnd(mx), racha_max_kt=rnd(mg), hs_max_m=rnd(mh, 2),
                     corriente_media_kt=rnd(along, 2), corriente_peor_kt=rnd(worst, 2),
                     eta=eta.strftime("%H:%M"), eta_peor=etaw.strftime("%H:%M"),
                     cape_max=rnd(max((c["cape_max"] for c in cw), default=float("nan")), 0),
                     shear_max_kt=rnd(max((c["shear_kt"] for c in cw), default=float("nan")), 1),
                     no_recomendable_cape=any(c["no_recomendable"] for c in cw),
                     vela_4kt="sí" if sail else "no",
                     twa=" · ".join(f"{p[:3]} {a:.0f}° {w:.0f} kt" for p, (a, w) in twa.items()))
            r["cape_rango"] = cape_range(r["cape_max"]) if r["cape_max"] is not None else None
            if bay:
                bmx = max(b["ws"] for b in bay); bg = max((b["g"] or 0) for b in bay)
                r["bahia_viento_max_kt"] = rnd(bmx); r["bahia_racha_max_kt"] = rnd(bg)
                r["aviso_bahia"] = (bmx >= 15 or bg >= 20)
            r["viento_ok"] = mx < 15 and mg < 20 and (mh is not None and mh < 1.5)
            twl = Tl.replace(hour=18, minute=18)
            r["luz_ok"] = etaw <= twl
            r["corriente_ok"] = worst > -1.0
            motivos = []
            if mx >= 15: motivos.append("viento ≥15 kt")
            if mg >= 20: motivos.append("racha ≥20 kt")
            if mh is None: motivos.append("sin ola GFS-Wave")
            elif mh >= 1.5: motivos.append("ola ≥1,5 m")
            if not r["luz_ok"]: motivos.append("llegada de noche (después de 18:18)")
            if not r["corriente_ok"]: motivos.append("contraria ≥1 kt")
            if r["no_recomendable_cape"]: motivos.append("CAPE>1500 y cizalladura ≥20 kt")
            r["abre"] = not motivos
            r["motivos"] = motivos
            r["modo"] = "vela posible" if sail else "a motor"
            rows.append(r)
    return rows

def daily_contadora(route, cape):
    from collections import defaultdict
    D = defaultdict(list); C = defaultdict(list)
    for r in route:
        if r["pt"] == "contadora":
            D[dt.datetime.fromisoformat(r["utc"].replace("Z", "+00:00")).astimezone(PTY).date().isoformat()].append(r)
    for c in cape:
        if (c["orog_m"] or 0) <= 5:
            t = dt.datetime.fromisoformat(c["utc"].replace("Z", "+00:00")).astimezone(PTY)
            C[t.date().isoformat()].append((t.hour, c))
    out = []
    for day in sorted(D):
        rs = D[day]
        u = sum(-r["ws"] * math.sin(math.radians(r["wd"])) for r in rs); v = sum(-r["ws"] * math.cos(math.radians(r["wd"])) for r in rs)
        dday = [c for h, c in C.get(day, []) if 6 <= h <= 18]
        out.append(dict(dia=day, n=len(rs), viento_medio_kt=rnd(sum(r["ws"] for r in rs) / len(rs)),
                        viento_max_kt=rnd(max(r["ws"] for r in rs)), racha_max_kt=rnd(max((r["g"] or 0) for r in rs)),
                        dir_media=rnd(math.degrees(math.atan2(-u, -v)) % 360, 0),
                        hs_max_m=rnd(max((r["hs"] or 0) for r in rs), 2),
                        cape_agua_max_06_18=rnd(max((c["cape_max"] for c in dday), default=float("nan")), 0),
                        shear_max_06_18=rnd(max((c["shear_kt"] for c in dday), default=float("nan")), 1),
                        paso="horario" if len(rs) >= 20 else "cada 3 h"))
    return out

# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="contadora-data")
    ap.add_argument("--tmp", default="/tmp/contadora-work")
    ap.add_argument("--skip-models", action="store_true")
    a = ap.parse_args()
    out = a.out; os.makedirs(out, exist_ok=True); os.makedirs(a.tmp, exist_ok=True)
    prev = load_json(os.path.join(out, "live.json"), {})
    model = load_json(os.path.join(out, "model.json"), {})
    t0 = now_utc()
    live = dict(actualizado_utc=iso(t0), actualizado_pty=pty_str(t0), errores=[], cambios=[])
    for key, fn in (("satelite", do_servir), ("nhc", do_nhc), ("pmz117", do_pmz)):
        try:
            live[key] = fn(out, live, prev)
        except Exception as e:
            live["errores"].append(f"{key}: {type(e).__name__}: {e}")
            if prev.get(key):
                live[key] = dict(prev[key], error=str(e), nota_error="valor anterior: falló la descarga en esta corrida")
    S, P = live.get("satelite") or {}, prev.get("satelite") or {}
    sig = lambda x: (x.get("isla_pixel"), x.get("max_10km"), x.get("max_50km"), bool(x.get("glm_px_150km")), bool(x.get("glm_px_50km")))
    if S.get("nuevo_cuadro") and (not P or sig(S) != sig(P)):
        live["cambios"].append(f"satélite {S.get('ir_pty', '')}: isla {S.get('isla_pixel')}, ≤10 km {S.get('max_10km')}, ≤50 km {S.get('max_50km')}, rayos <150 km: {'sí' if S.get('glm_px_150km') else 'no'}")
    for k, v in (live.get("nhc") or {}).items():
        if v.get("nueva_emision"):
            live["cambios"].append(f"NHC {k}: nueva emisión ({v.get('last_modified')})")
    if (live.get("pmz117") or {}).get("nueva_emision"):
        live["cambios"].append("PMZ117: nueva emisión " + str(live["pmz117"].get("encabezado")))

    # ---- models: only on new cycles
    mstat = dict(revisado_utc=iso(t0), errores=[])
    if not a.skip_models:
        try:
            g = newest_gfs()
            h = newest_hycom()
            mstat["gfs_mas_nuevo"] = g.strftime("%Y%m%d %Hz") if g else None
            mstat["hycom_mas_nuevo"] = h
            gid = g.strftime("%Y%m%d%H") if g else None
            need_g = gid and gid != model.get("gfs_ciclo")
            need_h = h and h != model.get("hycom_init")
            if g is None: mstat["errores"].append("GFS: no se encontró un ciclo completo en NOMADS")
            if h is None: mstat["errores"].append("HYCOM: no se encontró init en tds.hycom.org")
            if need_g:
                mk = os.path.join(a.tmp, "cycle.txt")
                if not (os.path.exists(mk) and open(mk).read().strip() == gid):
                    shutil.rmtree(a.tmp, ignore_errors=True); os.makedirs(a.tmp)
                    open(mk, "w").write(gid)
                miss = fetch_gfs(g, a.tmp, mstat["errores"])
                route, cape = extract_gfs(a.tmp, g)
                if route and cape:
                    model.update(gfs_ciclo=gid, gfs_init_utc=iso(g), gfs_init_pty=pty_str(g), ruta=route, cape=cape,
                                 gfs_faltantes=len(miss), gfs_calculado_utc=iso(now_utc()),
                                 fuente_gfs="NOAA GFS 0.25° (filter_gfs_0p25_1hr) + GFS-Wave global 0.16° HTSGW (NOMADS)")
                    live["cambios"].append(f"GFS: ciclo nuevo {g.strftime('%Y%m%d %Hz')}")
                else:
                    mstat["errores"].append("GFS: descarga/lectura sin datos; se mantiene el ciclo anterior")
            if need_h:
                rows, errs = fetch_hycom(h)
                if errs: mstat["errores"].append(f"HYCOM {h}: {len(errs)} pasos fallaron ({errs[0][:120]})")
                if rows:
                    model.update(hycom_init=h, corrientes=rows, hycom_calculado_utc=iso(now_utc()),
                                 fuente_hycom="HYCOM ESPC-D-V02 1/12° water_u/water_v profundidad 0 (OPeNDAP tds.hycom.org)")
                    live["cambios"].append(f"HYCOM: init nueva {h}")
            if (need_g or need_h or "ventana" not in model) and model.get("ruta") and model.get("corrientes"):
                oldw = {(w["salida_pty"]): w["abre"] for w in model.get("ventana", [])}
                model["ventana"] = window(model["ruta"], model["cape"], model["corrientes"])
                model["diario_contadora"] = daily_contadora(model["ruta"], model["cape"])
                model["ventana_calculada_utc"] = iso(now_utc())
                model["ventana_base"] = f"GFS {model.get('gfs_ciclo')} + GFS-Wave mismo ciclo + HYCOM {model.get('hycom_init')}"
                neww = {w["salida_pty"]: w["abre"] for w in model["ventana"]}
                if oldw and oldw != neww:
                    live["cambios"].append("ventana: cambió qué salidas abren")
        except Exception as e:
            mstat["errores"].append(f"modelos: {type(e).__name__}: {e}")
            traceback.print_exc()
    live["modelos"] = mstat
    live["errores"] += mstat["errores"]
    save_json(os.path.join(out, "model.json"), model)
    live["modelo_ciclos"] = dict(gfs=model.get("gfs_ciclo"), hycom=model.get("hycom_init"),
                                 ventana_base=model.get("ventana_base"), ventana_calculada_utc=model.get("ventana_calculada_utc"))
    if live["cambios"]:
        live["ultimo_cambio_utc"] = iso(t0); live["ultimo_cambio"] = live["cambios"]
    else:
        live["ultimo_cambio_utc"] = prev.get("ultimo_cambio_utc"); live["ultimo_cambio"] = prev.get("ultimo_cambio", [])
    save_json(os.path.join(out, "live.json"), live)
    print(json.dumps(dict(cambios=live["cambios"], errores=live["errores"], ciclos=live["modelo_ciclos"]), ensure_ascii=False, indent=1))

if __name__ == "__main__":
    main()
