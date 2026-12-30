# ASOS/AWOS freezing fog map (last hour)

This repository builds a public map of every CONUS ASOS/AWOS station that sent a METAR in the past hour. Each station is colored by FZFG status:

* **Magenta:** FZFG.
* **Red:** FZFG with ice evidence (an ice accretion group, FZDZ or FZRA).
* **Yellow:** FZFG only together with snow, which is likely an ASOS misreport.
* **Gray:** reporting, no FZFG.
* **Hollow ring:** no report in the past 60 minutes.

GitHub Actions rebuilds the map about every 15 minutes, and GitHub Pages hosts it for free. Data comes from the [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/).

## Setup (one time, about 5 minutes)
1. Create a **public** repository on GitHub, for example `fzfg-map`.
2. Upload every file in this folder, keeping the `.github/workflows/update-map.yml` path.
3. In the repository, go to **Settings → Pages → Build and deployment → Source** and choose **GitHub Actions**.
4. Go to **Actions**, choose **Update FZFG map**, then **Run workflow** to build the map for the first time.
5. Your map will be at `https://<your-username>.github.io/<repo-name>/`.

## Notes
* **Timing:** GitHub can run scheduled jobs late during busy periods, so some updates may be 20–30 minutes apart. Visitors' pages reload on their own every 10 minutes. The header shows how old the data is.
* **Manual refresh:** go to **Actions → Update FZFG map → Run workflow**.
* **Settings:** change `LOOKBACK_MIN`, `STALE_HOURS` and the colors at the top of `build_map.py`.
