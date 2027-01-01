# Freezing Fog & Freezing Precip Map: US & Canada

**Live map: https://jamesfosterwx.github.io/FZFG-Map/**

A live map of every ASOS/AWOS weather station in the lower 48 United States and Canada that has reported in the past hour. It highlights freezing fog, freezing rain and drizzle, confirmed ice accretion, and mist at below-freezing temperatures.

The map updates about every 15 minutes. If you leave the page open, it reloads itself every 10 minutes.

---

## The two tabs

Switch tabs with the buttons at the top of the map. You can also link straight to a tab:
- Freezing fog: `…/#fog`
- Freezing precip & mist: `…/#precip`

### Freezing fog
| Dot | Meaning |
|---|---|
| 🔴 **Bold red** (bigger, dark outline) | FZFG **with ice evidence**: an ice accretion group, a Canadian ICE / ICG / FROIN remark, FZDZ or FZRA |
| 🟣 **Magenta** | FZFG (freezing fog) |
| 🟡 **Yellow** | FZFG reported only together with snow. This is often an automated misreport, because snow can reduce visibility the same way fog does. |
| ⚪ **Gray** | Reporting, no FZFG |

### Freezing precip & mist
| Dot | Meaning |
|---|---|
| 🔴 **Bold red** (bigger, dark outline) | **Ice confirmed**: ice accretion reported (US I-group) or icing reported in the remarks (Canadian ICE, ICG or FROIN), with or without FZRA/FZDZ |
| 🟣 **Magenta** | FZRA or FZDZ reported, but no ice confirmed yet |
| 🟡 **Yellow** | BR (mist) with the temperature below 32°F |
| ⚪ **Gray** | Reporting, none of these |

**On both tabs**, a hollow ring means the station has reported in the past 3 hours but not in the past 60 minutes. This layer is off by default; turn it on in the legend.

A station counts in a category if **any** of its reports in the past hour qualifies, so specials between hourly reports are included. When several apply, the most significant one is shown.

---

## How to use the map
- **Zoom and pan** with the mouse wheel, pinch or drag.
- **Click a dot** to see the station's latest temperature, dewpoint, visibility and wind, plus **every METAR it sent in the past hour**. Key codes are bolded in the dot colors: ice accretion groups, ICE/ICG and FROIN in red, FZFG, FZRA and FZDZ in magenta, BR in dark gold.
- **The list on the left** shows the stations that matter most first, with ice confirmed at the top. Each entry shows when the condition was last reported, how long ago, the codes, and any 1-hour ice accretion amount. Click a station to zoom to it.
- **The Find box** (top right): type a station ID such as `KDSM`, `DSM` or `CYEG` and press Enter.
- **The legend checkboxes** (bottom right) turn each category on or off. The number beside each one is how many stations are in it right now.
- **All times are US Central** (CST/CDT). The raw METAR lines keep their original Z (UTC) times.

---

## Good to know
- **Ice codes differ by country.**
  - **US ASOS** reports measured ice accretion as I-groups: `I1003` means 0.03 in in the past hour, and I3/I6 groups cover the past 3 and 6 hours. These come from a sensor designed for freezing rain, so light rime from fog may not register.
  - **Canadian stations** report icing as remarks with no amount. `ICE` is the current standard wording (it replaced `ICG` in 2021, though some automated stations still send `ICG`). Either can be followed by `INTMT` (intermittent) or `PAST HR` (in the past hour). Observers may also report `FROIN`, frost on the ice accretion indicator. These show that ice is forming and can be triggered by fog or mist with no precipitation. `ICE FOG`, `ICE CRYSTALS` and `ICE PELLETS` describe weather, not ice building up, so they're not counted.
- **How ASOS reports FZFG:** visibility under 5/8 mile, temperature below 32°F and a small dewpoint spread. Heavy snow can meet those rules too, which is why FZFG with snow is shown separately in yellow.
- **Automated stations have limits.** US ASOS can't identify freezing drizzle, so it may report it as FZRA or not at all. Canadian AWOS reports drizzle as rain. That's why FZRA and FZDZ share one color.
- **Stations missing from the map:** if a state or province fails to download, the header lists it in red, and the next update usually fills it in.

---

## Disclaimer
This map is for **situational awareness only**. It is not an official product, and it can be delayed, incomplete or wrong if a station or data feed has problems. For aviation, road or safety decisions, use official sources such as your national weather service, aviation weather briefings, and NAV CANADA / Environment and Climate Change Canada.

## Data sources
- **Station observations (METARs):** [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/), Iowa State University
- **Borders, coastlines and lakes:** [Natural Earth](https://www.naturalearthdata.com/) (public domain), with US states from [us-atlas](https://github.com/topojson/us-atlas) and countries from [world-atlas](https://github.com/topojson/world-atlas)
- **Map display:** [Leaflet](https://leafletjs.com/)

---

<details>
<summary><b>For the maintainer</b></summary>

- `build_map.py` downloads the METARs and borders and writes the page. Settings are at the top: lookback window, Canada on/off, colors.
- `.github/workflows/update-map.yml` rebuilds and publishes the page through GitHub Actions and GitHub Pages. It runs on a schedule, when triggered by cron-job.org every 15 minutes, or from **Actions → Update FZFG map → Run workflow**.
- **If the map stops updating:** check the **Actions** tab for a red X, and cron-job.org's **History** for errors. A 401 means the GitHub token expired: regenerate it and paste it after `Bearer ` in the cron-job.org Authorization header.
</details>
