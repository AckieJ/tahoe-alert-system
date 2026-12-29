import io, os, smtplib, sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
import requests

PT = ZoneInfo("America/Los_Angeles")
NOW = datetime.now(timezone.utc)
UA = {"User-Agent": "(tahoe-alert, " + os.getenv("GMAIL_USER", "personal project").strip() + ")"}
BUSY = 12          # vehicles in one snapshot; tune after watching a few days
CAMS_PER_ROAD = 4
ROADS = {"I-80": (-121.00, -120.10), "US-50": (-120.75, -119.98)}  # west/east longitude
POINTS = {"Donner Summit": (39.316, -120.33), "Echo Summit": (38.812, -120.033),
          "South Lake Tahoe": (38.934, -119.984), "Truckee": (39.328, -120.183)}
FEED = "https://cwwp2.dot.ca.gov/data/d3/{0}/{1}StatusD03.json"
errors = []

def get(url):
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    return r

def parse(t):
    return datetime.fromisoformat(t.replace("Z", "+00:00")) if t else None

def weather():
    lines, alerts, snow6, snow12 = [], [], 0.0, 0.0
    for name, (lat, lon) in POINTS.items():
        try:
            meta = get(f"https://api.weather.gov/points/{lat},{lon}").json()["properties"]
            grid = get(meta["forecastGridData"]).json()["properties"]
            totals = {6: 0.0, 12: 0.0}
            values = grid["snowfallAmount"]["values"]
            if not values:
                raise ValueError("no snowfall data")
            for v in values:
                start, dur = v["validTime"].split("/")
                start = parse(start)
                days, _, clock = dur[1:].partition("T")
                hours = int(days.rstrip("D") or 0) * 24 + int(clock.split("H")[0] if "H" in clock else 0)
                end = start + timedelta(hours=hours)
                for h in totals:
                    overlap = (min(end, NOW + timedelta(hours=h)) - max(start, NOW)).total_seconds()
                    if overlap > 0 and hours:
                        totals[h] += (v["value"] or 0) / 25.4 * overlap / (hours * 3600)
            snow6, snow12 = max(snow6, totals[6]), max(snow12, totals[12])
            lines.append(f"{name}: {totals[6]:.1f} in next 6h, {totals[12]:.1f} in next 12h")
        except Exception as e:
            try:
                hourly = get("https://api.open-meteo.com/v1/forecast?"
                             f"latitude={lat}&longitude={lon}&hourly=snowfall"
                             "&forecast_hours=12&precipitation_unit=inch").json()["hourly"]["snowfall"]
                if len(hourly) < 12 or None in hourly:
                    raise ValueError("incomplete data")
                six, twelve = sum(hourly[:6]), sum(hourly[:12])
                snow6, snow12 = max(snow6, six), max(snow12, twelve)
                lines.append(f"{name}: {six:.1f} in next 6h, {twelve:.1f} in next 12h (backup: Open-Meteo)")
            except Exception as e2:
                errors.append(f"Forecast {name}: {e} / backup: {e2}")
        try:
            for f in get(f"https://api.weather.gov/alerts/active?point={lat},{lon}").json()["features"]:
                p = f["properties"]
                alerts.append((p["event"], parse(p.get("onset") or p.get("effective")), name))
        except Exception as e:
            errors.append(f"Alerts {name}: {e}")
    return lines, alerts, snow6, snow12

CODES = {
    "R-1": "chains or snow tires required; 4WD/AWD exempt",
    "R-2": "chains required unless 4WD/AWD with snow tires on all 4 wheels (still carry chains)",
    "R-3": "chains required on ALL vehicles, no exceptions",
    "ESC": "CHP is escorting traffic",
    "HT": "all traffic is being held at the checkpoint",
    "RC": "road closed",
}
TRUCK_ONLY = ("R-1 MODIFIED", "R-1M", "MIN", "MAX", "TH", "TS", "TTA", "TTS", "TTSD")

def chains():
    found, level = {}, 0
    try:
        rows = get(FEED.format("cc", "cc")).json()["data"]
        matched = [r["cc"] for r in rows if r["cc"]["location"]["route"] in ROADS]
        if not matched:
            raise ValueError("no I-80/US-50 records")
        for c in matched:
            status = c["statusData"]["status"].strip()
            if str(c.get("inService")).lower() != "true" or status in ("R-0", "") or status.upper() in TRUCK_ONLY:
                continue
            level = max(level, {"R-1": 1, "R-2": 2, "R-3": 3, "HT": 3, "RC": 3}.get(status, 1))
            loc = c["location"]
            found.setdefault((loc["route"], status), {})[loc["locationName"]] = True
    except Exception as e:
        errors.append(f"Chain control: {e}")
        return ["UNAVAILABLE - check QuickMap"], 0
    lines = [f"{road} {code} = {CODES.get(code, 'see QuickMap')}\n  at: {', '.join(places)}"
             for (road, code), places in sorted(found.items(), reverse=True)]
    return lines, level

def cameras():
    lines, images = [], []
    try:
        from ultralytics import YOLO
        model = YOLO("yolo11n.pt")
        from PIL import Image
        rows = [r["cctv"] for r in get(FEED.format("cctv", "cctv")).json()["data"]]
    except Exception as e:
        errors.append(f"Cameras: {e}")
        return lines, images
    for road, (west, east) in ROADS.items():
        cams = sorted((c for c in rows if c["location"]["route"] == road
                       and str(c["inService"]).lower() == "true"
                       and west <= float(c["location"]["longitude"]) <= east),
                      key=lambda c: float(c["location"]["longitude"]))
        if not cams:
            errors.append(f"No cameras found for {road}")
        step = max(1, len(cams) // CAMS_PER_ROAD)
        for c in cams[::step][:CAMS_PER_ROAD]:
            name = f"{road} {c['location']['locationName']}"
            try:
                r = get(c["imageData"]["static"]["currentImageURL"])
                modified = r.headers.get("Last-Modified")
                if modified and NOW - parsedate_to_datetime(modified) > timedelta(minutes=30):
                    lines.append(f"{name}: image is old, ignored")
                    continue
                img = Image.open(io.BytesIO(r.content)).convert("RGB")
                n = len(model.predict(img, classes=[2, 3, 5, 7], conf=0.25, verbose=False)[0].boxes)
                lines.append(f"{name}: {n} vehicles seen" + (" (BUSY)" if n >= BUSY else ""))
                images.append((name, r.content))
            except Exception as e:
                errors.append(f"Camera {name}: {e}")
    return lines, images

def urgency(alerts, snow6, snow12, chain_level):
    severe = [(e, t) for e, t, _ in alerts if e in ("Blizzard Warning", "Winter Storm Warning")]
    if chain_level >= 3 or snow6 >= 8 or any(e == "Blizzard Warning" and t and t <= NOW for e, t in severe):
        return "DO NOT DRIVE - stay put and check official sources"
    if chain_level >= 2 or snow12 >= 4 or any(t and t <= NOW + timedelta(hours=36) for _, t in severe):
        return "LEAVE NOW if roads are open"
    if errors:
        return "UNKNOWN - some data failed, check QuickMap"
    if chain_level or snow12 >= 1 or severe or any("Winter" in e for e, _, _ in alerts):
        return "LEAVE SOON"
    return "No urgent signal"

def main():
    test = "--dry-run" in sys.argv
    w_lines, alerts, snow6, snow12 = weather()
    chain_lines, level = chains()
    cam_lines, images = cameras()
    verdict = urgency(alerts, snow6, snow12, level)
    alert_lines = sorted({f"{e} at {n}, starts {t.astimezone(PT):%a %I:%M %p}" if t else f"{e} at {n}"
                          for e, t, n in alerts})
    sections = [("WEATHER ALERTS", alert_lines or (["UNAVAILABLE"] if any(x.startswith("Alerts") for x in errors) else ["none returned"])), ("SNOW FORECAST", w_lines),
                ("CHAIN CONTROLS", chain_lines or ["none returned"]), ("CAMERAS", cam_lines),
                ("PROBLEMS", errors or ["none"])]
    body = f"{verdict}\nChecked {NOW.astimezone(PT):%a %b %d %I:%M %p} PT\n"
    warned = sorted({e for e, _, _ in alerts})
    failed = any(x.startswith("Alerts") for x in errors)
    snow = f"up to {snow6:.1f} in (6h), {snow12:.1f} in (12h)" if w_lines else "UNAVAILABLE"
    body += (f"\nSUMMARY\nNew snow: {snow}\n"
             f"Warnings: {', '.join(warned) or ('UNAVAILABLE - check weather.gov' if failed else 'none returned')}\n")
    for title, lines in sections:
        body += f"\n{title}\n" + "\n".join(lines or ["no data"]) + "\n"
    body += ("\nThis does NOT detect full road closures. Before driving, check "
             "https://quickmap.dot.ca.gov or call 511.\n")
    print(body)
    if test:
        return
    msg = EmailMessage()
    msg["Subject"] = f"Tahoe: {verdict.split(' - ')[0]} ({NOW.astimezone(PT):%I:%M %p})"
    msg["From"] = os.environ["GMAIL_USER"]
    msg["To"] = os.getenv("EMAIL_TO") or os.environ["GMAIL_USER"]
    msg.set_content(body)
    for name, data in images[:8]:
        msg.add_attachment(data, maintype="image", subtype="jpeg",
                           filename="".join(ch if ch.isalnum() else "_" for ch in name) + ".jpg")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"])
        s.send_message(msg)

if __name__ == "__main__":
    main()
