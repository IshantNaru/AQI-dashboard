"""
WAQI (aqicn.org) API client.

Endpoints used:
  GET /feed/{city}/?token=...           -> city-level feed
  GET /feed/geo:{lat};{lng}/?token=...  -> nearest-station feed
  GET /feed/@{uid}/?token=...           -> feed by station uid
  GET /map/bounds/?latlng=...&token=... -> all stations in bounding box
"""
import re

import requests

from aqi_math import waqi_to_us2024

# Every AQI this client returns is on the 2024 US scale (same as the rest of the app); WAQI's own
# number is kept as "aqi_waqi" / "iaqi_waqi" for reference and verification.


_SECRET_RES = (re.compile(r"((?:token|appid|key|api_key)=)[^&\s'\")]+", re.I),      # query-string keys
               re.compile(r"(/api/area/csv/)[^/\s]+", re.I))                        # NASA FIRMS map key


def redact(text):
    """Hide API keys in error text and log lines (token=abc… → token=***). Used by this client and by
    the dashboard's log formatter, since request errors quote the full URL."""
    text = str(text)
    for rx in _SECRET_RES:
        text = rx.sub(r"\1***", text)
    return text


class WAQIClient:
    BASE = "https://api.waqi.info"

    def __init__(self, token: str):
        if not token or token == "YOUR_WAQI_TOKEN_HERE":
            raise ValueError(
                "WAQI token not configured. "
                "Get one free at https://aqicn.org/data-platform/token/"
            )
        self.token = token

    def _get(self, url, params=None, timeout=10):
        """requests.get + raise_for_status, with the token removed from any error text: requests puts
        the full URL (token included) in its exceptions, which would end up in dashboard.log."""
        try:
            r = requests.get(url, params=params, timeout=timeout)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            raise RuntimeError(redact(str(e))) from None

    def by_city(self, city: str):
        if not city:
            return None
        r = self._get(
            f"{self.BASE}/feed/{city}/",
            params={"token": self.token}, timeout=10,
        )
        d = r.json()
        if d.get("status") != "ok":
            return None
        return self._parse_feed(d["data"])

    def by_geo(self, lat: float, lng: float):
        r = self._get(
            f"{self.BASE}/feed/geo:{lat};{lng}/",
            params={"token": self.token}, timeout=10,
        )
        d = r.json()
        if d.get("status") != "ok":
            return None
        return self._parse_feed(d["data"])

    def by_uid(self, uid: int):
        r = self._get(
            f"{self.BASE}/feed/@{uid}/",
            params={"token": self.token}, timeout=10,
        )
        d = r.json()
        if d.get("status") != "ok":
            return None
        return self._parse_feed(d["data"])

    def stations_in_bounds(self, latlng_box):
        """
        latlng_box = [lat1, lng1, lat2, lng2].
        Returns list of station dicts with lat, lon, uid, aqi, station.
        """
        r = self._get(
            f"{self.BASE}/map/bounds/",
            params={
                "latlng":   ",".join(str(x) for x in latlng_box),
                "token":    self.token,
                "networks": "all",
            },
            timeout=15,
        )
        d = r.json()
        if d.get("status") != "ok":
            return []
        out = d.get("data") or []
        for s in out:
            try:
                raw = float(s.get("aqi"))
            except (TypeError, ValueError):
                continue                      # "-" = offline
            s["aqi_waqi"] = raw
            s["aqi"] = str(waqi_to_us2024(raw))   # map listing has no pollutant: PM2.5 assumed
            s["scale"] = "us2024"
        return out

    @staticmethod
    def _parse_feed(data):
        city  = data.get("city") or {}
        geo   = city.get("geo") or [None, None]
        iaqi  = data.get("iaqi") or {}
        sub = {k: v.get("v") for k, v in iaqi.items() if isinstance(v, dict)}
        raw = data.get("aqi")
        conv = dict(sub)
        if sub.get("pm25") is not None:
            conv["pm25"] = waqi_to_us2024(sub["pm25"])
        try:
            raw_f = float(raw)
            dom = data.get("dominentpol")
            if dom and dom != "pm25" and sub.get(dom) is not None:
                aqi = max(float(sub[dom]), conv.get("pm25") or 0)     # another pollutant leads
            else:
                aqi = conv.get("pm25") if conv.get("pm25") is not None else waqi_to_us2024(raw_f)
            aqi = round(aqi)
        except (TypeError, ValueError):
            aqi = raw
        return {
            "aqi":          aqi,
            "aqi_waqi":     raw,
            "iaqi_waqi":    sub,
            "scale":        "us2024",
            "uid":          data.get("idx"),
            "station":      city.get("name"),
            "lat":          geo[0] if len(geo) > 0 else None,
            "lng":          geo[1] if len(geo) > 1 else None,
            "dominant":     data.get("dominentpol"),
            "iaqi":         conv,
            "time":         (data.get("time") or {}).get("s"),
            "url":          city.get("url"),
            "attributions": [a.get("name") for a in (data.get("attributions") or []) if isinstance(a, dict)],
        }
