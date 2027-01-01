"""Builds site/index.html: US + Canada ASOS/AWOS map for the last hour, with two tabs:
freezing fog, and freezing precip & mist. Run by the GitHub Actions workflow on a schedule;
you can also run it locally: python build_map.py"""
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


# Canadian icing remarks: ICG (older AWOS wording), ICE (MANOBS standard since Dec 2021; "ICE FOG/CRYSTALS/PELLETS"
# are not icing), each optionally INTMT / PAST HR, and FROIN (frost on the ice accretion indicator).
ICE_RMK = r"ICG(?: INTMT| PAST HR)?|ICE(?!\s+(?:CRYSTALS|FOG|PELLETS|PLTS)\b)(?: INTMT| PAST HR)?|FROIN"
PC_CODES = r"(?:^|\s)([-+]?FZ(?:RA|DZ)|" + ICE_RMK + r"|I[136]\d{3}|BR)(?=\s|=|$)"


def classify(df, now, lookback_min):
    """Per station, two classifications from the same METARs (any report in the lookback window counts):
    Freezing fog tab ("cat"): 0 reporting, no FZFG · 1 FZFG · 2 FZFG with snow only (likely misreport)
        · 3 FZFG with ice evidence (US I-group, Canadian ICG/ICE/FROIN remark, FZDZ or FZRA) · 4 no recent report
    Freezing precip & mist tab ("pc"): 0 none · 1 BR with T < 32 F · 2 FZRA / FZDZ (no ice reported)
        · 3 ice confirmed (US I-group or Canadian ICG/ICE/FROIN remark, with or without FZRA/FZDZ) · 4 no recent report."""
    df = df.copy()
    wx = df["wxcodes"].fillna("")
    ice_amt = pd.to_numeric(df["ice_accretion_1hr"].fillna("").replace("T", "0.0001"), errors="coerce").fillna(0)
    df["fz"] = wx.str.contains("FZFG")
    rmk = df["metar"].fillna("").str.split(" RMK ", n=1).str[1].fillna("")
    df["icg"] = rmk.str.contains(r"(?:^|\s)(?:" + ICE_RMK + r")(?=\s|=|$)")     # Canadian icing remarks (see ICE_RMK)
    df["ice"] = df["fz"] & ((ice_amt > 0) | df["icg"] | wx.str.contains("FZDZ|FZRA"))
    df["snow"] = wx.apply(_is_snow)
    # ---- freezing precip & mist ----
    df["amt"] = ice_amt
    df["fzra"] = wx.str.contains("FZRA")
    df["fzdz"] = wx.str.contains("FZDZ")
    df["icing"] = (ice_amt > 0) | df["icg"]
    t = pd.to_numeric(df["tmpf"], errors="coerce")
    cold = (t < 32) | df["metar"].fillna("").str.contains(r" M00/")          # M00 = just below 0 C
    df["brc"] = wx.apply(lambda w: "BR" in str(w).split()) & cold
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
            codes = re.findall(r"(?:^|\s)([-+]?FZ(?:RA|DZ)|" + ICE_RMK + r"|I1\d{3})(?=\s|=|$)", str(ir.metar))
            ice_codes = " ".join(dict.fromkeys(codes)) or ("I1 trace" if str(ir.ice_accretion_1hr) == "T" else "")
        pc, pc_ms, pc_codes, pc_rank = (4 if not len(recent) else 0), None, "", 9
        iced = bool(len(recent) and recent["icing"].any())
        masks = ((3, recent["icing"]), (2, recent["fzra"] | recent["fzdz"]), (1, recent["brc"])) if len(recent) else ()
        for code, mask in masks:
            if mask is not None and mask.any():
                pr = recent[mask].iloc[0]                           # newest report that meets this category
                pc, pc_ms = code, int(pr.valid.timestamp() * 1000)
                pc_codes = " ".join(dict.fromkeys(re.findall(PC_CODES, str(pr.metar))))
                if str(pr.ice_accretion_1hr) == "T" and "I1" not in pc_codes:
                    pc_codes = (pc_codes + " I1 trace").strip()
                pc_rank = 1 if code == 2 and not recent["fzra"].any() else 0       # FZRA listed before FZDZ
                break
        amt = float(recent["amt"].max()) if len(recent) else 0.0
        ice_in = None if amt <= 0 else ("T" if amt < 0.001 else round(amt, 2))   # 1-h accretion, inches
        num = lambda v: None if pd.isna(pd.to_numeric(v, errors="coerce")) else float(v)
        out.append(dict(pc=pc, pc_ms=pc_ms, pc_codes=pc_codes, pc_rank=pc_rank, iced=iced, ice_in=ice_in, ice_ms=ice_ms, ice_codes=ice_codes, ice_t=(pd.Timestamp(ice_ms, unit="ms").strftime("%H:%MZ") if ice_ms else ""),
                        id=icao, ca=bool(len(icao) == 4 and icao.startswith("C")), lat=round(last.lat, 3), lon=round(last.lon, 3), cat=cat,
                        age=int((now - last.valid).total_seconds() // 60),
                        t=num(last.tmpf), td=num(last.dwpf), vis=num(last.vsby), wind=num(last.sknt),
                        wx=str(last.wxcodes) if pd.notna(last.wxcodes) else "",
                        metars=[f"{r.valid:%H:%M}Z  {r.metar}" for r in (recent if len(recent) else g.head(1)).itertuples()]))
    return out


# ============================== VIEWER PAGE ==============================
# One page, two tabs sharing the same map and the same METAR download:
#   "Freezing fog"            -> station field  cat  (FZFG categories)
#   "Freezing precip & mist"  -> station field  pc   (FZRA / FZDZ / icing / BR below 32 F)
ASOS_TEMPLATE = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>ASOS/AWOS freezing fog & freezing precip — US & Canada</title>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<style>
  html,body{margin:0;height:100%;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1d2430}
  #wrap{position:relative;height:760px;border:1px solid #d5dae1;border-radius:8px;overflow:hidden}
  #wrap.site{height:100vh;border:0;border-radius:0}
  #map{position:absolute;inset:0;background:#dbe5ee}
  .box{position:absolute;z-index:1000;background:rgba(255,255,255,.95);border-radius:8px;
       box-shadow:0 1px 6px rgba(0,0,0,.18);padding:9px 11px;font-size:13px}
  #top{left:56px;top:10px;right:10px;display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center}
  #top b{font-size:14px}
  #tabs{display:flex;gap:4px}
  #tabs button{border:1px solid #c5ccd6;background:#fff;border-radius:6px;padding:4px 10px;cursor:pointer;font-size:13px;color:#1d2430}
  #tabs button:hover{background:#f1f4f7}
  #tabs button.on{background:#1d2430;color:#fff;border-color:#1d2430}
  #find{border:1px solid #c5ccd6;border-radius:6px;padding:4px 8px;font-size:13px;width:110px;text-transform:uppercase}
  #legend{right:10px;bottom:22px}
  .row{display:flex;align-items:center;gap:7px;line-height:21px}
  .dot{width:11px;height:11px;border-radius:50%;border:1.5px solid #fff;box-shadow:0 0 0 1px rgba(0,0,0,.35);flex:none}
  .dot.out{border:2px solid #1d2430;box-shadow:none}
  .ring{width:9px;height:9px;border-radius:50%;border:1.5px solid #7f8a99;background:transparent;flex:none}
  .n{margin-left:auto;padding-left:14px;font-variant-numeric:tabular-nums;color:#5b6573}
  #list{left:10px;top:64px;bottom:22px;width:240px;overflow:auto;display:flex;flex-direction:column;gap:2px}
  #list .lt{font-weight:600;margin:4px 0}
  #list .it{cursor:pointer;padding:3px 5px;border-radius:5px;display:flex;flex-wrap:wrap;gap:7px;align-items:center;font-variant-numeric:tabular-nums}
  #list .it:hover{background:#f1f4f7}
  .subln{flex-basis:100%;margin-left:18px;font-size:12px}
  .mut{color:#5b6573}
  #credit{left:262px;bottom:22px;padding:4px 8px;font-size:11px}
  .leaflet-popup-content code{font-size:12px;white-space:pre-wrap;word-break:break-word;display:block;margin-top:3px}
</style></head><body>
<div id="wrap">
  <div id="map"></div>
  <div id="top" class="box">
    <b>ASOS/AWOS · US & Canada</b>
    <span id="tabs"></span>
    <span id="when"></span>
    <span style="margin-left:auto;display:flex;gap:8px;align-items:center">
      <input id="find" placeholder="Find KXXX"><span id="findmsg" class="mut"></span>
    </span>
  </div>
  <div id="list" class="box"></div>
  <div id="legend" class="box"></div>
  <div id="credit" class="box">Data: <a href="https://mesonet.agron.iastate.edu/" target="_blank" rel="noopener">Iowa Environmental Mesonet</a>
    · borders &amp; lakes: Natural Earth · times in Central<span id="cadence"></span></div>
</div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/topojson-client@3/dist/topojson-client.min.js"></script>
<script>
const META = __META__;
const STN = __STN__;
(function(){
  const $ = id => document.getElementById(id);
  if (META.site) { $('wrap').classList.add('site'); $('cadence').textContent = ' · updates about every 15 min'; }

  // ---------- times: always US Central (CST/CDT switches automatically) ----------
  const _ct = new Intl.DateTimeFormat('en-US', {timeZone: 'America/Chicago', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'});
  const _ctNoZone = new Intl.DateTimeFormat('en-US', {timeZone: 'America/Chicago', hour: 'numeric', minute: '2-digit'});
  const _ctDay = new Intl.DateTimeFormat('en-US', {timeZone: 'America/Chicago', weekday: 'short', month: 'short', day: 'numeric'});
  const ct = ms => _ct.format(new Date(ms));
  const ctWindow = () => _ctNoZone.format(new Date(META.builtMs - META.lookback * 60000)) + ' – ' + ct(META.builtMs) +
                         ', ' + _ctDay.format(new Date(META.builtMs));
  const ago = ms => { const m = Math.max(0, Math.round((Date.now() - ms) / 60000));
                      return m < 60 ? m + ' min ago' : Math.floor(m / 60) + ' h ' + (m % 60) + ' min ago'; };
  const f1 = x => x === null ? 'M' : Math.round(x);
  const vis = s => s.vis === null ? 'M' : s.vis;
  const NOREP = 'No report in last ' + META.lookback + ' min';

  // ---------- the two tabs ----------
  const VIEWS = {
    fog: {
      label: 'Freezing fog', field: 'cat', listTitle: 'FZFG stations',
      empty: 'No FZFG reported in the last ' + META.lookback + ' min.',
      cats: [
        {name: 'Reporting, no FZFG', col: '#7f8a99', r: 2.8, base: true},
        {name: 'FZFG', col: META.fzColor, r: 5.5},
        {name: 'FZFG + snow (likely misreport)', col: '#f2c200', txt: '#a67c00', r: 5.5},
        {name: 'FZFG + ice (I-group / ICE / ICG / FROIN / FZDZ / FZRA)', col: '#d62728', r: 6.5, out: true},
        {name: NOREP, col: '#7f8a99', r: 3.2, hollow: true}],
      draw: [4, 0, 2, 1, 3], legendOrder: [1, 3, 2, 0, 4], listCats: [3, 1, 2],
      timeOf: s => s.ice_ms, codesOf: s => s.ice_codes, subLineCats: [3], subLabel: 'ice',
      subRank: s => 0, outlined: s => s.cat === 3, popLabel: s => 'ice'},
    pcp: {
      label: 'Freezing precip & mist', field: 'pc', listTitle: 'Freezing precip / icing / cold BR',
      empty: 'No FZRA, FZDZ, icing or BR below 32°F in the last ' + META.lookback + ' min.',
      cats: [
        {name: 'Reporting, none of these', col: '#7f8a99', r: 2.8, base: true},
        {name: 'BR, temperature below 32°F', col: '#f2c200', txt: '#a67c00', r: 5},
        {name: 'FZRA / FZDZ', col: META.fzColor, r: 6},
        {name: 'Ice confirmed (I-group / ICE / ICG / FROIN)', col: '#d62728', r: 6.5, out: true},
        {name: NOREP, col: '#7f8a99', r: 3.2, hollow: true}],
      draw: [4, 0, 1, 2, 3], legendOrder: [3, 2, 1, 0, 4], listCats: [3, 2, 1],
      timeOf: s => s.pc_ms, codesOf: s => s.pc_codes, subLineCats: [3, 2, 1], subLabel: '',
      subRank: s => s.pc_rank, popLabel: s => ['', 'BR below 32°F', 'FZRA / FZDZ', 'ice'][s.pc],
      outlined: s => s.pc === 3},
  };

  // ---------- base map: land + coastline, lakes, borders ----------
  const map = L.map('map', {zoomSnap: 0.25, minZoom: 3, maxZoom: 12, attributionControl: false});
  map.fitBounds([[24.3, -128.0], [56.5, -56.0]]);
  [['land', 300], ['lakes', 310], ['lines', 640], ['obs', 660]].forEach(([p, z]) => {
    map.createPane(p); map.getPane(p).style.zIndex = z;
    if (p !== 'obs') map.getPane(p).style.pointerEvents = 'none';
  });
  const cdn = 'https://cdn.jsdelivr.net/npm/';
  fetch(cdn + 'world-atlas@2/countries-50m.json').then(r => r.json()).then(w => {
    L.geoJSON(topojson.feature(w, w.objects.land), {pane: 'land', interactive: false,
      style: {color: '#6f7b88', weight: 0.8, opacity: 0.9, fillColor: '#f6f6f3', fillOpacity: 1}}).addTo(map);
    L.geoJSON(topojson.mesh(w, w.objects.countries, (a, b) => a !== b), {pane: 'lines', interactive: false,
      style: {color: '#2f3640', weight: 1.1, opacity: 0.9}}).addTo(map);
  }).catch(() => {});
  if (META.lakes) L.geoJSON(META.lakes, {pane: 'lakes', interactive: false,
      style: {color: '#6f7b88', weight: 0.7, opacity: 0.9, fillColor: '#dbe5ee', fillOpacity: 1}}).addTo(map);
  if (META.provinces) L.geoJSON(META.provinces, {pane: 'lines', interactive: false,
      style: {color: '#4a5462', weight: 0.8, opacity: 0.85}}).addTo(map);
  fetch(cdn + 'us-atlas@3/states-10m.json').then(r => r.json()).then(us => {
    L.geoJSON(topojson.mesh(us, us.objects.states, (a, b) => a !== b), {pane: 'lines', interactive: false,
      style: {color: '#4a5462', weight: 0.8, opacity: 0.85}}).addTo(map);
  }).catch(() => {});

  // ---------- header ----------
  const missing = META.missing && META.missing.length ?
    ' · <b style="color:#d62728">missing: ' + META.missing.join(', ') + ' (rerun to retry)</b>' : '';
  const stamp = () => { $('when').innerHTML = 'METARs ' + ctWindow() + ' (last ' + META.lookback + ' min)' +
      (META.site ? ' · updated ' + ago(META.builtMs) : '') + missing; };
  stamp();

  // ---------- popup: raw METARs with codes highlighted ----------
  const esc = t => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  function markCodes(m) {
    return esc(m).replace(/(^|\s)([-+]?FZ(?:RA|DZ)|ICG(?: INTMT| PAST HR)?|ICE(?!\s+(?:CRYSTALS|FOG|PELLETS|PLTS)\b)(?: INTMT| PAST HR)?|FROIN|I[136]\d{3}|[-+]?FZFG|BR)(?=\s|=|$)/g, (all, sp, code) => {
      const col = code === 'BR' ? '#a67c00' : /FZ(FG|RA|DZ)/.test(code) ? META.fzColor : '#d62728';   // same as the dots
      return sp + '<b style="color:' + col + '">' + code + '</b>';
    });
  }
  const accr = s => s.ice_in === null ? '' : (s.ice_in === 'T' ? 'trace' : s.ice_in.toFixed(2) + ' in');
  function popup(s) {
    const V = VIEWS[view], k = V.cats[s[V.field]], t = V.timeOf(s);
    let h = '<b>' + s.id + '</b> · ' + k.name +
      '<br>' + f1(s.t) + '/' + f1(s.td) + '°F · vis ' + vis(s) + ' mi · ' +
      (s.wind === null ? 'M' : Math.round(s.wind)) + ' kt' + (s.wx ? ' · ' + s.wx : '') +
      '<br><span class="mut">last report ' + s.age + ' min ago</span>';
    if (t && V.subLineCats.indexOf(s[V.field]) >= 0)
      h += '<br><b style="color:' + (k.txt || k.col) + '">last ' + V.popLabel(s) + ' report ' + ct(t) + '</b>' +
           (V.codesOf(s) ? ' (' + V.codesOf(s) + ')' : '');
    if (s.ice_in !== null) h += '<br>ice accretion past hour: <b>' + accr(s) + '</b>';
    s.metars.forEach(m => { h += '<code>' + markCodes(m) + '</code>'; });
    return h;
  }

  // ---------- markers, legend, list for the active tab ----------
  const renderer = L.canvas({pane: 'obs', padding: 0.3});
  let view = location.hash === '#precip' ? 'pcp' : 'fog', groups = [], marker = {};
  function legendState() {
    const st = {};
    $('legend').querySelectorAll('input').forEach(cb => st[cb.dataset.c] = cb.checked);
    return st;
  }
  function applyToggles() {                  // re-add in draw order so the important dots stay on top
    const V = VIEWS[view], st = legendState();
    groups.forEach(g => map.removeLayer(g));
    V.draw.forEach(c => { if (st[c]) groups[c].addTo(map); });
  }
  function build() {
    const V = VIEWS[view], F = V.field;
    groups.forEach(g => map.removeLayer(g));
    groups = V.cats.map(() => L.layerGroup()); marker = {};
    V.draw.forEach(c => STN.filter(s => s[F] === c).forEach(s => {
      const k = V.cats[c], out = V.outlined(s);
      const mk = L.circleMarker([s.lat, s.lon], {renderer, radius: k.r + (out ? 1.5 : 0),
        color: k.hollow ? '#5b6573' : out ? '#1d2430' : (k.base ? '#7f8a99' : '#ffffff'),
        weight: k.hollow ? 1.3 : out ? 2.4 : (k.base ? 0.5 : 1.5),
        fillColor: k.col, fillOpacity: k.hollow ? 0 : (k.base ? 0.85 : 1)}).bindPopup(() => popup(s), {maxWidth: 440});
      mk.addTo(groups[c]); marker[s.id] = mk;
    }));
    // legend with counts + on/off toggles
    const counts = V.cats.map((_, c) => STN.filter(s => s[F] === c).length);
    const nRep = STN.length - counts[V.cats.length - 1];
    let lg = '<div style="font-weight:600;margin-bottom:3px">' + nRep.toLocaleString() + ' stations reporting</div>';
    V.legendOrder.forEach(c => {
      const k = V.cats[c], on = k.hollow ? false : (k.base ? META.showNoFz : true);
      lg += '<label class="row"><input type="checkbox" data-c="' + c + '"' + (on ? ' checked' : '') + '>' +
        (k.hollow ? '<span class="ring"></span>' : '<span class="dot' + (k.out ? ' out' : '') + '" style="background:' + k.col + '"></span>') +
        k.name + '<span class="n">' + counts[c] + '</span></label>';
    });
    $('legend').innerHTML = lg + (V.note ? V.note() : '');
    $('legend').querySelectorAll('input').forEach(cb => cb.addEventListener('change', applyToggles));
    applyToggles();
    // station list: most important category first, newest report first within it
    const rank = c => V.listCats.indexOf(c);
    const items = STN.filter(s => rank(s[F]) >= 0)
      .sort((a, b) => rank(a[F]) - rank(b[F]) || V.subRank(a) - V.subRank(b) ||
                      (V.timeOf(b) || 0) - (V.timeOf(a) || 0) || a.id.localeCompare(b.id));
    let lh = '<div class="lt">' + V.listTitle + ' (' + items.length + ')</div>';
    if (!items.length) lh += '<div class="mut">' + V.empty + '</div>';
    items.forEach(s => {
      const c = s[F], k = V.cats[c], t = V.timeOf(s), out = V.outlined(s);
      let sub = '';
      if (t && V.subLineCats.indexOf(c) >= 0)
        sub = '<span class="subln" style="color:' + (k.txt || k.col) + '" data-ms="' + t + '">' + (V.subLabel ? V.subLabel + ' ' : '') +
              ct(t) + ' · ' + ago(t) + (V.codesOf(s) ? ' · ' + V.codesOf(s) : '') +
              (view === 'pcp' && s.ice_in !== null ? ' · ice ' + accr(s) : '') + '</span>';
      lh += '<div class="it" data-id="' + s.id + '"><span class="dot' + (out ? ' out' : '') + '" style="background:' + k.col + '"></span>' +
        '<b>' + s.id + '</b><span class="mut">' + f1(s.t) + '°F · ' + vis(s) + ' mi' + (s.ca ? ' · CA' : '') + '</span>' + sub + '</div>';
    });
    $('list').innerHTML = lh;
    $('list').querySelectorAll('.it').forEach(el => el.onclick = () => goTo(el.dataset.id));
    document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.v === view));
  }
  function goTo(id) {
    const m = marker[id];
    if (!m) return false;
    const V = VIEWS[view], s = STN.find(x => x.id === id), c = s[V.field];
    const cb = $('legend').querySelector('input[data-c="' + c + '"]');
    if (cb && !cb.checked) { cb.checked = true; applyToggles(); }
    map.setView(m.getLatLng(), Math.max(map.getZoom(), 8)); m.openPopup(); return true;
  }
  Object.entries(VIEWS).forEach(([key, V]) => {
    const b = document.createElement('button');
    b.textContent = V.label; b.dataset.v = key;
    b.onclick = () => { if (view === key) return; view = key; map.closePopup();
      history.replaceState(null, '', key === 'pcp' ? '#precip' : '#fog'); build(); };
    $('tabs').appendChild(b);
  });
  build();

  setInterval(() => {                                    // keep "N min ago" current
    stamp();
    document.querySelectorAll('.subln').forEach(el => {
      el.innerHTML = el.innerHTML.replace(/· [^·]*ago/, '· ' + ago(+el.dataset.ms));
    });
  }, 60000);
  if (META.site) setTimeout(() => location.reload(), 10 * 60000);   // pick up the next scheduled update (keeps the tab)
  $('find').addEventListener('keydown', e => {
    if (e.key !== 'Enter') return;
    const id = e.target.value.trim().toUpperCase();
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
pcs = pd.Series([s["pc"] for s in stations]).value_counts().to_dict()
n_ca = sum(s["ca"] for s in stations)
print(f"{len(stations)} stations ({n_ca} Canadian) · FZFG {cats.get(1,0)} · FZFG+ice {cats.get(3,0)} · "
      f"FZFG+snow {cats.get(2,0)} · no recent report {cats.get(4,0)}")
print(f"Freezing precip & mist: ice confirmed {pcs.get(3,0)} · FZRA/FZDZ {pcs.get(2,0)} · BR < 32F {pcs.get(1,0)}")
meta = dict(start=f"{now - pd.Timedelta(minutes=LOOKBACK_MIN):%H:%M}Z", end=f"{now:%H:%M}Z {now:%d %b %Y}",
            built=f"{now:%H:%M}Z", builtMs=int(now.timestamp() * 1000), lookback=LOOKBACK_MIN, fzColor=HIGH_COLOR, showNoFz=SHOW_NO_FZFG,
            missing=df.attrs.get("missing", []),
            provinces=canada_province_lines() if INCLUDE_CANADA else None,
            lakes=north_america_lakes(), site=True)
html = ASOS_TEMPLATE.replace("__META__", json.dumps(meta)).replace("__STN__", json.dumps(stations))
os.makedirs(os.path.dirname(OUTPUT_HTML), exist_ok=True)
with open(OUTPUT_HTML, "w") as f:
    f.write(html)
print(f"Wrote {OUTPUT_HTML} ({len(html)/1e6:.1f} MB)")
