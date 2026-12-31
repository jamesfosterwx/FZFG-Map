"""Builds site/index.html: US + Canada ASOS/AWOS freezing-fog map for the last hour.
Run by the GitHub Actions workflow on a schedule; you can also run it locally: python build_map.py"""
# ============================== SETTINGS ==============================
LOOKBACK_MIN = 60          # a station is "reporting" if it has a METAR in the last this-many minutes
STALE_HOURS = 3            # stations seen in the last 3 h but not in LOOKBACK_MIN are shown as "no recent report"
SHOW_NO_FZFG = True        # start with the gray (no FZFG) stations visible
HIGH_COLOR = "#ff1fb4"     # FZFG color, same as the model viewer
INCLUDE_CANADA = True     # add Canadian AWOS / staffed stations (NAV CANADA, ECCC, DND)
OUTPUT_HTML = "site/index.html"


# ============================== FETCH + CLASSIFY METARs ==============================
import io, json, re, time
import numpy as np
import pandas as pd
import requests

IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
CONUS_STATES = ("AL AZ AR CA CO CT DE DC FL GA ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ "
                "NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY").split()
# IEM names Canadian networks CA_<province>_ASOS (e.g. CA_AB_ASOS, CA_ON_ASOS, CA_NF_ASOS for Newfoundland & Labrador)
CANADA_PROVINCES = "BC AB SK MB ON QC NB NS PE NF YT NT NU".split()


def _networks(states, canada=False):
    return ",".join((f"CA_{s}_ASOS" if canada else f"{s}_ASOS") for s in states)


def _fetch_iem(sts, ets, states, canada=False):
    params = [("network", _networks(states, canada)),
              ("sts", sts.strftime("%Y-%m-%dT%H:%MZ")), ("ets", ets.strftime("%Y-%m-%dT%H:%MZ")),
              ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "yes"), ("missing", "empty"),
              ("report_type", "3"), ("report_type", "4")]
    params += [("data", d) for d in ("tmpf", "dwpf", "vsby", "sknt", "wxcodes", "ice_accretion_1hr", "metar")]
    last_err = None
    for attempt in range(5):
        try:
            r = requests.get(IEM_URL, params=params, timeout=120)
            if r.status_code == 200:
                return pd.read_csv(io.StringIO(r.text), dtype=str)
            last_err = f"HTTP {r.status_code}"          # 503 = server busy / rate limit
            if 400 <= r.status_code < 500 and r.status_code != 429:
                break                                 # bad request (e.g. unknown network): retrying won't help
        except requests.RequestException as ex:      # dropped connection, DNS hiccup, timeout
            last_err = type(ex).__name__
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"IEM request failed ({last_err})")


def fetch_recent(hours):
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    sts = now - pd.Timedelta(hours=hours)
    groups = [(CONUS_STATES[i:i + 8], False) for i in range(0, len(CONUS_STATES), 8)]
    if INCLUDE_CANADA:
        groups += [(CANADA_PROVINCES[i:i + 7], True) for i in range(0, len(CANADA_PROVINCES), 7)]
    parts, failed = [], []
    for chunk, ca in groups:
        try:
            parts.append(_fetch_iem(sts, now + pd.Timedelta(minutes=5), chunk, ca))
        except Exception:
            failed += [(st, ca) for st in chunk]
        time.sleep(0.5)
    missing = []
    for st, ca in failed:                           # second chance, one state/province at a time
        try:
            parts.append(_fetch_iem(sts, now + pd.Timedelta(minutes=5), [st], ca))
        except Exception as ex:
            missing.append(("CA-" if ca else "") + st)
            print(f"   could not get {('CA_' if ca else '') + st}: {ex}")
        time.sleep(0.5)
    if missing:
        print(f"WARNING: no data for {', '.join(missing)} — rerun this cell to try again")
    df = pd.concat(parts, ignore_index=True)
    df.attrs["missing"] = missing
    df["valid"] = pd.to_datetime(df["valid"])
    df["lat"], df["lon"] = df["lat"].astype(float), df["lon"].astype(float)
    return df, now


def _is_snow(wx):
    return any("SN" in tok for tok in str(wx).split())          # SN, -SN, +SN, BLSN, SHSN …


def classify(df, now, lookback_min):
    """Per station: 0 reporting, no FZFG · 1 FZFG · 2 FZFG with snow only (likely misreport)
    · 3 FZFG with ice evidence (US I-group, Canadian ICG remark, FZDZ or FZRA) · 4 no report in the lookback window."""
    df = df.copy()
    wx = df["wxcodes"].fillna("")
    ice_amt = pd.to_numeric(df["ice_accretion_1hr"].fillna("").replace("T", "0.0001"), errors="coerce").fillna(0)
    df["fz"] = wx.str.contains("FZFG")
    rmk = df["metar"].fillna("").str.split(" RMK ", n=1).str[1].fillna("")
    df["icg"] = rmk.str.contains(r"\bICG\b")       # Canadian AWOS icing remark: ICG / ICG INTMT / ICG PAST HR
    df["ice"] = df["fz"] & ((ice_amt > 0) | df["icg"] | wx.str.contains("FZDZ|FZRA"))
    df["snow"] = wx.apply(_is_snow)
    cutoff = now - pd.Timedelta(minutes=lookback_min)
    out = []
    for stn, g in df.sort_values("valid", ascending=False).groupby("station", sort=False):
        recent = g[g.valid >= cutoff]
        last = g.iloc[0]
        if not len(recent):
            cat = 4
        elif recent["ice"].any():
            cat = 3
        elif (recent["fz"] & ~recent["snow"]).any():
            cat = 1
        elif recent["fz"].any():
            cat = 2
        else:
            cat = 0
        tok = str(last.metar).split()[0] if pd.notna(last.metar) and str(last.metar).strip() else ""
        icao = tok if len(tok) == 4 and tok.isalnum() and tok[-3:] == stn[-3:] else stn
        ice_ms, ice_codes = None, ""
        if cat == 3:
            ir = recent[recent["ice"]].iloc[0]                      # newest report with FZFG + ice evidence
            ice_ms = int(ir.valid.timestamp() * 1000)
            codes = re.findall(r"(?:^|\s)([-+]?FZ(?:RA|DZ)|ICG(?: INTMT| PAST HR)?|I1\d{3})(?=\s|=|$)", str(ir.metar))
            ice_codes = " ".join(dict.fromkeys(codes)) or ("I1 trace" if str(ir.ice_accretion_1hr) == "T" else "")
        num = lambda v: None if pd.isna(pd.to_numeric(v, errors="coerce")) else float(v)
        out.append(dict(ice_ms=ice_ms, ice_codes=ice_codes, ice_t=(pd.Timestamp(ice_ms, unit="ms").strftime("%H:%MZ") if ice_ms else ""),
                        id=icao, ca=bool(len(icao) == 4 and icao.startswith("C")), lat=round(last.lat, 3), lon=round(last.lon, 3), cat=cat,
                        age=int((now - last.valid).total_seconds() // 60),
                        t=num(last.tmpf), td=num(last.dwpf), vis=num(last.vsby), wind=num(last.sknt),
                        wx=str(last.wxcodes) if pd.notna(last.wxcodes) else "",
                        metars=[f"{r.valid:%H:%M}Z  {r.metar}" for r in (recent if len(recent) else g.head(1)).itertuples()]))
    return out


# ============================== VIEWER PAGE ==============================
ASOS_TEMPLATE = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>ASOS/AWOS FZFG — US & Canada, last hour</title>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<style>
  html,body{margin:0;height:100%;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1d2430}
  #wrap{position:relative;height:100vh;overflow:hidden}
  #map{position:absolute;inset:0;background:#dbe5ee}
  .box{position:absolute;z-index:1000;background:rgba(255,255,255,.95);border-radius:8px;
       box-shadow:0 1px 6px rgba(0,0,0,.18);padding:9px 11px;font-size:13px}
  #top{left:56px;top:10px;right:10px;display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center}
  #top b{font-size:14px}
  #find{border:1px solid #c5ccd6;border-radius:6px;padding:4px 8px;font-size:13px;width:110px;text-transform:uppercase}
  #legend{right:10px;bottom:22px}
  .row{display:flex;align-items:center;gap:7px;line-height:21px}
  .dot{width:11px;height:11px;border-radius:50%;border:1.5px solid #fff;box-shadow:0 0 0 1px rgba(0,0,0,.35)}
  .ring{width:9px;height:9px;border-radius:50%;border:1.5px solid #7f8a99;background:transparent}
  .n{margin-left:auto;padding-left:14px;font-variant-numeric:tabular-nums;color:#5b6573}
  #list{left:10px;top:64px;bottom:22px;width:230px;overflow:auto;display:flex;flex-direction:column;gap:2px}
  #list .lt{font-weight:600;margin-bottom:4px}
  #list .it{cursor:pointer;padding:3px 5px;border-radius:5px;display:flex;gap:7px;align-items:center;font-variant-numeric:tabular-nums}
  #list .it:hover{background:#f1f4f7}
  #list .it{flex-wrap:wrap}
  .iceln{flex-basis:100%;margin-left:18px;color:#d62728;font-size:12px}
  .mut{color:#5b6573}
  .leaflet-popup-content code{font-size:12px;white-space:pre-wrap;word-break:break-word;display:block;margin-top:3px}
</style></head><body>
<div id="wrap">
  <div id="map"></div>
  <div id="top" class="box">
    <b>ASOS/AWOS freezing fog · US & Canada</b>
    <span id="when"></span>
    <span style="margin-left:auto;display:flex;gap:8px;align-items:center">
      <input id="find" placeholder="Find KXXX"><span id="findmsg" class="mut"></span>
    </span>
  </div>
  <div id="list" class="box"></div>
  <div id="legend" class="box"></div>
  <div id="credit" class="box" style="left:272px;bottom:22px;padding:4px 8px;font-size:11px">
    Data: <a href="https://mesonet.agron.iastate.edu/" target="_blank" rel="noopener">Iowa Environmental Mesonet</a> ·
    borders &amp; lakes: Natural Earth · times in Central · updates about every 15 min</div>
</div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/topojson-client@3/dist/topojson-client.min.js"></script>
<script>
const META = __META__;
const STN = __STN__;
(function(){
  const $ = id => document.getElementById(id);
  const CAT = [
    {name: 'Reporting, no FZFG', col: '#7f8a99', r: 2.8},
    {name: 'FZFG', col: META.fzColor, r: 5.5},
    {name: 'FZFG + snow (likely misreport)', col: '#f2c200', r: 5.5},
    {name: 'FZFG + ice (I-group / ICG / FZDZ / FZRA)', col: '#d62728', r: 7},
    {name: 'No report in last ' + META.lookback + ' min', col: '#7f8a99', r: 3.2, hollow: true}];
  const DRAW_ORDER = [4, 0, 2, 1, 3];       // FZFG drawn on top
  // all displayed times in US Central (CST/CDT switches automatically)
  const _ct = new Intl.DateTimeFormat('en-US', {timeZone: 'America/Chicago', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'});
  const _ctNoZone = new Intl.DateTimeFormat('en-US', {timeZone: 'America/Chicago', hour: 'numeric', minute: '2-digit'});
  const _ctDay = new Intl.DateTimeFormat('en-US', {timeZone: 'America/Chicago', weekday: 'short', month: 'short', day: 'numeric'});
  const ct = ms => _ct.format(new Date(ms));
  const ctShort = ms => _ctNoZone.format(new Date(ms));
  const ctWindow = () => ctShort(META.builtMs - META.lookback * 60000) + ' – ' + ct(META.builtMs) + ', ' + _ctDay.format(new Date(META.builtMs));

  const map = L.map('map', {zoomSnap: 0.25, minZoom: 3, maxZoom: 12, attributionControl: false});
  map.fitBounds([[24.3, -128.0], [56.5, -56.0]]);
  map.createPane('land');  map.getPane('land').style.zIndex = 300;
  map.createPane('lines'); map.getPane('lines').style.zIndex = 640;
  map.createPane('obs');   map.getPane('obs').style.zIndex = 660;
  map.getPane('land').style.pointerEvents = 'none';
  map.getPane('lines').style.pointerEvents = 'none';
  const cdn = 'https://cdn.jsdelivr.net/npm/';
  map.createPane('lakes'); map.getPane('lakes').style.zIndex = 310;
  map.getPane('lakes').style.pointerEvents = 'none';
  fetch(cdn + 'world-atlas@2/countries-50m.json').then(r => r.json()).then(w => {
    L.geoJSON(topojson.feature(w, w.objects.land), {pane: 'land', interactive: false,       // land + coastline
      style: {color: '#6f7b88', weight: 0.8, opacity: 0.9, fillColor: '#f6f6f3', fillOpacity: 1}}).addTo(map);
    L.geoJSON(topojson.mesh(w, w.objects.countries, (a, b) => a !== b), {pane: 'lines', interactive: false,
      style: {color: '#2f3640', weight: 1.1, opacity: 0.9}}).addTo(map);
  }).catch(() => {});
  // Great Lakes and other large lakes (Natural Earth, embedded at build time): water fill + shoreline
  if (META.lakes) L.geoJSON(META.lakes, {pane: 'lakes', interactive: false,
      style: {color: '#6f7b88', weight: 0.7, opacity: 0.9, fillColor: '#dbe5ee', fillOpacity: 1}}).addTo(map);
  // Canadian province / territory borders (Natural Earth, embedded at build time)
  if (META.provinces) L.geoJSON(META.provinces, {pane: 'lines', interactive: false,
      style: {color: '#4a5462', weight: 0.8, opacity: 0.85}}).addTo(map);
  fetch(cdn + 'us-atlas@3/states-10m.json').then(r => r.json()).then(us => {
    L.geoJSON(topojson.mesh(us, us.objects.states, (a, b) => a !== b), {pane: 'lines', interactive: false,
      style: {color: '#4a5462', weight: 0.8, opacity: 0.85}}).addTo(map);
  }).catch(() => {});

  const age = () => Math.round((Date.now() - META.builtMs) / 60000);
  const stamp = () => 'METARs ' + ctWindow() + ' (last ' + META.lookback + ' min) · updated ' + age() + ' min ago';
  $('when').textContent = stamp();
  setInterval(() => { if (!META.missing || !META.missing.length) $('when').textContent = stamp(); }, 60000);
  setTimeout(() => location.reload(), 10 * 60000);      // pick up the next scheduled update
  if (META.missing && META.missing.length)
    $('when').innerHTML += ' · <b style="color:#d62728">missing: ' + META.missing.join(', ') + ' (rerun to retry)</b>';

  const renderer = L.canvas({pane: 'obs', padding: 0.3});
  const groups = CAT.map(() => L.layerGroup());
  const marker = {};
  const f1 = x => x === null ? 'M' : Math.round(x);
  // bold the ice codes (red) and FZFG (magenta) in the raw METAR text
  const esc = t => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  function markIce(m) {
    return esc(m).replace(/(^|\s)([-+]?FZ(?:RA|DZ)|ICG(?: INTMT| PAST HR)?|I[136]\d{3}|[-+]?FZFG)(?=\s|=|$)/g, (all, sp, code) =>
      sp + '<b style="color:' + (code.indexOf('FZFG') >= 0 ? META.fzColor : '#d62728') + '">' + code + '</b>');
  }
  function popup(s) {
    let h = '<b>' + s.id + '</b> · ' + CAT[s.cat].name +
      '<br>' + f1(s.t) + '/' + f1(s.td) + '°F · vis ' + (s.vis === null ? 'M' : s.vis) + ' mi · ' +
      (s.wind === null ? 'M' : Math.round(s.wind)) + ' kt' + (s.wx ? ' · ' + s.wx : '') +
      '<br><span class="mut">last report ' + s.age + ' min ago</span>' +
      (s.cat === 3 && s.ice_ms ? '<br><b style="color:#d62728">last ice report ' + ct(s.ice_ms) + '</b>' + (s.ice_codes ? ' (' + s.ice_codes + ')' : '') : '');
    s.metars.forEach(m => { h += '<code>' + markIce(m) + '</code>'; });
    return h;
  }
  DRAW_ORDER.forEach(c => {
    STN.filter(s => s.cat === c).forEach(s => {
      const k = CAT[c];
      const mk = L.circleMarker([s.lat, s.lon], {renderer, radius: k.r,
        color: k.hollow ? '#5b6573' : (c ? '#ffffff' : '#7f8a99'), weight: k.hollow ? 1.3 : (c ? 1.5 : 0.5),
        fillColor: k.col, fillOpacity: k.hollow ? 0 : (c ? 1 : 0.85)}).bindPopup(() => popup(s), {maxWidth: 420});
      mk.addTo(groups[c]); marker[s.id] = mk;
    });
  });

  // legend with counts + toggles
  const counts = CAT.map((_, c) => STN.filter(s => s.cat === c).length);
  let lg = '<div style="font-weight:600;margin-bottom:3px">' + (STN.length - counts[4]).toLocaleString() +
           ' stations reporting</div>';
  [1, 3, 2, 0, 4].forEach(c => {
    const on = c === 0 || c === 4 ? (c === 0 ? META.showNoFz : false) : true;
    lg += '<label class="row"><input type="checkbox" data-c="' + c + '"' + (on ? ' checked' : '') + '>' +
      (CAT[c].hollow ? '<span class="ring"></span>' : '<span class="dot" style="background:' + CAT[c].col + '"></span>') +
      CAT[c].name + '<span class="n">' + counts[c] + '</span></label>';
  });
  $('legend').innerHTML = lg;
  function applyToggles() {            // re-add in draw order so FZFG stays on top
    groups.forEach(g => map.removeLayer(g));
    DRAW_ORDER.forEach(c => {
      const cb = $('legend').querySelector('input[data-c="' + c + '"]');
      if (cb && cb.checked) groups[c].addTo(map);
    });
  }
  $('legend').querySelectorAll('input').forEach(cb => cb.addEventListener('change', applyToggles));
  applyToggles();

  // list of FZFG stations
  const fz = STN.filter(s => s.cat === 1 || s.cat === 2 || s.cat === 3)
                .sort((a, b) => (b.cat === 3) - (a.cat === 3) || (b.ice_ms || 0) - (a.ice_ms || 0) ||
                                (a.cat === 2) - (b.cat === 2) || a.id.localeCompare(b.id));
  const ago = ms => { const m = Math.max(0, Math.round((Date.now() - ms) / 60000)); return m < 60 ? m + ' min ago' : Math.floor(m / 60) + ' h ' + (m % 60) + ' min ago'; };
  const iceLine = s => s.cat === 3 && s.ice_ms ? '<span class="iceln" data-ms="' + s.ice_ms + '">ice ' + ct(s.ice_ms) + ' · ' + ago(s.ice_ms) +
                       (s.ice_codes ? ' · ' + s.ice_codes : '') + '</span>' : '';
  let lh = '<div class="lt">FZFG stations (' + fz.length + ')</div>';
  if (!fz.length) lh += '<div class="mut">No FZFG reported in the last ' + META.lookback + ' min.</div>';
  fz.forEach(s => {
    lh += '<div class="it" data-id="' + s.id + '"><span class="dot" style="background:' + CAT[s.cat].col + '"></span>' +
      '<b>' + s.id + '</b><span class="mut">' + f1(s.t) + '°F · ' + (s.vis === null ? 'M' : s.vis) + ' mi' +
      (s.ca ? ' · CA' : '') + '</span>' + (s.cat === 3 ? '<br>' + iceLine(s) : '') + '</div>';
  });
  $('list').innerHTML = lh;
  function goTo(id) {
    const m = marker[id];
    if (!m) return false;
    const s = STN.find(x => x.id === id);
    if (!map.hasLayer(groups[s.cat])) {
      const cb = $('legend').querySelector('input[data-c="' + s.cat + '"]'); if (cb) cb.checked = true; applyToggles(); }
    map.setView(m.getLatLng(), Math.max(map.getZoom(), 8)); m.openPopup(); return true;
  }
  $('list').querySelectorAll('.it').forEach(el => el.onclick = () => goTo(el.dataset.id));
  setInterval(() => document.querySelectorAll('.iceln').forEach(el => {      // keep "N min ago" current
    el.innerHTML = el.innerHTML.replace(/· [^·]*ago/, '· ' + ago(+el.dataset.ms));
  }), 60000);
  $('find').addEventListener('keydown', e => {
    if (e.key !== 'Enter') return;
    let id = e.target.value.trim().toUpperCase();
    const ok = goTo(id) || goTo('K' + id);
    $('findmsg').textContent = ok ? '' : 'not found';
  });
})();
</script></body></html>"""


# ============================== BUILD + SHOW ==============================
import os



def natural_earth(name):
    """Download a Natural Earth 1:50m GeoJSON layer (jsDelivr first, GitHub as backup)."""
    urls = [f"https://cdn.jsdelivr.net/gh/nvkelso/natural-earth-vector@master/geojson/{name}.geojson",
            f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/{name}.geojson"]
    for u in urls:
        try:
            r = requests.get(u, timeout=60)
            r.raise_for_status()
            return r.json()
        except Exception as ex:
            print(f"   {name}: {u.split('/')[2]} failed ({type(ex).__name__})")
    return None


def north_america_lakes():
    """Lake polygons over the map area (Great Lakes, Winnipeg, Great Salt Lake …), trimmed for size."""
    gj = natural_earth("ne_50m_lakes")
    if not gj:
        print("WARNING: could not download lakes; Great Lakes will show as land")
        return None
    rnd = lambda c: [round(c[0], 3), round(c[1], 3)]
    def rings(g):
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        return [[[rnd(c) for c in ring] for ring in poly] for poly in polys]
    feats = []
    for f in gj["features"]:
        g = f.get("geometry")
        if not g or g["type"] not in ("Polygon", "MultiPolygon"):
            continue
        polys = rings(g)
        xs = [c[0] for p in polys for ring in p for c in ring]
        ys = [c[1] for p in polys for ring in p for c in ring]
        if max(xs) < -170 or min(xs) > -50 or max(ys) < 15 or min(ys) > 75:
            continue                                             # outside North America
        feats.append({"type": "Feature", "properties": {}, "geometry": {"type": "MultiPolygon", "coordinates": polys}})
    print(f"   lakes: {len(feats)} polygons")
    return {"type": "FeatureCollection", "features": feats} if feats else None

def canada_province_lines():
    """Canadian province/territory boundary lines from Natural Earth (1:50m), trimmed for size."""
    urls = ["https://cdn.jsdelivr.net/gh/nvkelso/natural-earth-vector@master/geojson/ne_50m_admin_1_states_provinces_lines.geojson",
            "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_1_states_provinces_lines.geojson"]
    for u in urls:
        try:
            r = requests.get(u, timeout=60)
            r.raise_for_status()
            gj = r.json()
            break
        except Exception as ex:
            print(f"   province borders: {u.split('/')[2]} failed ({type(ex).__name__})")
    else:
        print("WARNING: could not download Canadian province borders; map will show country borders only")
        return None
    rnd = lambda c: [round(c[0], 3), round(c[1], 3)]
    feats = []
    for f in gj["features"]:
        props = {k.lower(): v for k, v in (f.get("properties") or {}).items()}
        if props.get("adm0_a3") != "CAN" and props.get("adm0_name") != "Canada":
            continue
        g = f["geometry"]
        lines = g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]
        feats.append({"type": "Feature", "properties": {},
                      "geometry": {"type": "MultiLineString", "coordinates": [[rnd(c) for c in ln] for ln in lines]}})
    print(f"   province borders: {len(feats)} line features")
    return {"type": "FeatureCollection", "features": feats} if feats else None

print("Fetching METARs from the Iowa Environmental Mesonet…")
df, now = fetch_recent(STALE_HOURS)
stations = classify(df, now, LOOKBACK_MIN)
cats = pd.Series([s["cat"] for s in stations]).value_counts().to_dict()
n_ca = sum(s["ca"] for s in stations)
print(f"{len(stations)} stations ({n_ca} Canadian) · FZFG {cats.get(1,0)} · FZFG+ice {cats.get(3,0)} · "
      f"FZFG+snow {cats.get(2,0)} · no recent report {cats.get(4,0)}")
meta = dict(start=f"{now - pd.Timedelta(minutes=LOOKBACK_MIN):%H:%M}Z", end=f"{now:%H:%M}Z {now:%d %b %Y}",
            built=f"{now:%H:%M}Z", builtMs=int(now.timestamp() * 1000), lookback=LOOKBACK_MIN, fzColor=HIGH_COLOR, showNoFz=SHOW_NO_FZFG,
            missing=df.attrs.get("missing", []),
            provinces=canada_province_lines() if INCLUDE_CANADA else None,
            lakes=north_america_lakes())
html = ASOS_TEMPLATE.replace("__META__", json.dumps(meta)).replace("__STN__", json.dumps(stations))
os.makedirs(os.path.dirname(OUTPUT_HTML), exist_ok=True)
with open(OUTPUT_HTML, "w") as f:
    f.write(html)
print(f"Wrote {OUTPUT_HTML} ({len(html)/1e6:.1f} MB)")
