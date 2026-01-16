import network
import utime
import usocket as socket
import gc
import machine

try:
    import urequests as requests
except ImportError:
    raise RuntimeError("Install urequests (or use a firmware build that includes it).")

from Pico_ePaper_7_5_B import EPD_7in5_B
import PTSerif32



REQUIRED_KEYS = ("SSID", "PASS", "API_KEY", "STOP_A", "STOP_B", "REFRESH_SEC")
UTC_OFFSET_SEC = 8 * 3600
WEATHER_REFRESH_SEC = 1800
WEATHER_CACHE = ""
WEATHER_LAST_EPOCH = 0



def draw_text_big(fb, font, text, x, y, color=0x00, bg=None):
    cx = x
    font_h = font.height()
    fallback_w = font.max_width()

    hmap = font.hmap()
    rev = font.reverse()

    for ch in text:
        if ch == "\n":
            y += font_h
            cx = x
            continue

        g = font.get_ch(ch)
        if not g:
            cx += fallback_w
            continue

        bmp, gh, gw = g

        if hmap:
            bpr = (gw + 7) >> 3
            for yy in range(gh):
                row = yy * bpr
                for xx in range(gw):
                    idx = row + (xx >> 3)
                    if idx >= len(bmp):
                        break
                    b = bmp[idx]
                    mask = (1 << (xx & 7)) if rev else (0x80 >> (xx & 7))
                    if b & mask:
                        fb.pixel(cx + xx, y + yy, color)
                    elif bg is not None:
                        fb.pixel(cx + xx, y + yy, bg)
        else:
            bpc = (gh + 7) >> 3
            for xx in range(gw):
                col = xx * bpc
                for yy in range(gh):
                    idx = col + (yy >> 3)
                    if idx >= len(bmp):
                        break
                    b = bmp[idx]
                    mask = (1 << (yy & 7)) if rev else (0x80 >> (yy & 7))
                    if b & mask:
                        fb.pixel(cx + xx, y + yy, color)
                    elif bg is not None:
                        fb.pixel(cx + xx, y + yy, bg)

        cx += gw


def display_error(epd, msg):
    epd.imageblack.fill(0xFF)
    epd.imagered.fill(0x00)

    draw_text_big(epd.imageblack, PTSerif32, "Error:", 10, 10, color=0x00)

    line_len = 34
    y = 46
    for i in range(0, len(msg), line_len):
        draw_text_big(epd.imageblack, PTSerif32, msg[i:i + line_len], 10, y, color=0x00)
        y += 36
        if y > epd.height - 40:
            break

    draw_text_big(epd.imageblack, PTSerif32, "Open config page", 10, epd.height - 36, color=0x00)
    epd.display()


def display_info(epd, title, msg):
    epd.imageblack.fill(0xFF)
    epd.imagered.fill(0x00)
    draw_text_big(epd.imageblack, PTSerif32, title, 10, 10, color=0x00)

    line_len = 34
    y = 46
    for i in range(0, len(msg), line_len):
        draw_text_big(epd.imageblack, PTSerif32, msg[i:i + line_len], 10, y, color=0x00)
        y += 36
        if y > epd.height - 12:
            break
    epd.display()

def html_escape(s):
    if s is None:
        return ""
    s = str(s)
    return (s.replace("&", "&amp;")
             .replace("<", "&lt;")
             .replace(">", "&gt;")
             .replace('"', "&quot;")
             .replace("'", "&#39;"))

def get_current_settings():
    defaults = {"ssid":"", "pass":"", "api":"", "stop_a":"", "stop_b":"", "refresh":"300"}
    try:
        import secrets
        defaults["ssid"] = getattr(secrets, "SSID", "") or ""
        defaults["pass"] = getattr(secrets, "PASS", "") or ""
        defaults["api"]  = getattr(secrets, "API_KEY", "") or ""
        defaults["stop_a"] = getattr(secrets, "STOP_A", "") or ""
        defaults["stop_b"] = getattr(secrets, "STOP_B", "") or ""
        defaults["refresh"] = str(getattr(secrets, "REFRESH_SEC", 300) or 300)
    except Exception:
        pass
    return defaults

def web_page(prefill=None):
    p = prefill or {}

    ssid = html_escape(p.get("ssid", ""))
    pw   = html_escape(p.get("pass", ""))
    api  = html_escape(p.get("api", ""))
    a    = html_escape(p.get("stop_a", ""))
    b    = html_escape(p.get("stop_b", ""))
    ref  = html_escape(p.get("refresh", "300"))

    return f"""\
HTTP/1.1 200 OK
Content-Type: text/html; charset=utf-8
Cache-Control: no-store

<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Bus Timing Setup</title>

  <style>
    :root {{
      --bg:#0b1220;
      --card:#111a2e;
      --text:#e2e8f0;
      --muted:#94a3b8;
      --border:rgba(148,163,184,.22);
      --accent:#22c55e;
      --shadow:0 12px 28px rgba(0,0,0,.35);
      --radius:16px;
    }}

    * {{ box-sizing:border-box }}

    body {{
      margin:0;
      font-family:system-ui,-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;
      background:var(--bg);
      color:var(--text);
      padding:18px;
    }}

    .wrap {{ max-width:720px; margin:0 auto }}

    h1 {{
      margin:0 0 6px;
      font-size:20px;
    }}

    .sub {{
      color:var(--muted);
      font-size:13px;
      margin-bottom:16px;
    }}

    .card {{
      background:var(--card);
      border:1px solid var(--border);
      border-radius:var(--radius);
      box-shadow:var(--shadow);
      padding:16px;
    }}

    label {{
      display:block;
      margin:12px 0 6px;
      font-size:13px;
      color:var(--muted);
    }}

    input {{
      width:100%;
      padding:12px;
      border-radius:12px;
      border:1px solid var(--border);
      background:rgba(255,255,255,.03);
      color:var(--text);
      font-size:14px;
    }}

    input:focus {{
      outline:none;
      border-color:var(--accent);
    }}

    .grid {{
      display:grid;
      grid-template-columns:1fr;
      gap:12px;
    }}

    @media (min-width:680px) {{
      .two {{ grid-template-columns:1fr 1fr }}
    }}

    .actions {{
      margin-top:18px;
      display:flex;
      gap:10px;
      flex-wrap:wrap;
    }}

    button {{
      padding:12px 16px;
      border-radius:12px;
      border:none;
      cursor:pointer;
      font-weight:600;
      background:var(--accent);
      color:#04130a;
    }}

    .ghost {{
      background:transparent;
      color:var(--text);
      border:1px solid var(--border);
    }}

    .note {{
      margin-top:14px;
      font-size:12px;
      color:var(--muted);
      line-height:1.4;
    }}
  </style>
</head>

<body>
  <div class="wrap">
    <h1>Bus Timing Setup</h1>
    <div class="sub">
      Configure Wi-Fi, LTA DataMall key, bus stops and refresh interval.
    </div>

    <div class="card">
      <form action="/save" method="POST">

        <div class="grid two">
          <div>
            <label>Wi-Fi SSID</label>
            <input name="ssid" value="{ssid}" required>
          </div>
          <div>
            <label>Wi-Fi Password</label>
            <input name="pass" type="password" value="{pw}">
          </div>
        </div>

        <label>LTA DataMall API Key</label>
        <input name="api" value="{api}" required>

        <div class="grid two">
          <div>
            <label>Bus Stop A (Downstairs)</label>
            <input name="stop_a" value="{a}" inputmode="numeric" required>
          </div>
          <div>
            <label>Bus Stop B (Opposite)</label>
            <input name="stop_b" value="{b}" inputmode="numeric" required>
          </div>
        </div>

        <label>Refresh Interval (seconds)</label>
        <input name="refresh" type="number" min="30" value="{ref}" required>

        <div class="actions">
          <button type="submit">Save & Reboot</button>
          <button type="reset" class="ghost">Reset</button>
        </div>

        <div class="note">
          After saving, the device will reboot and reconnect using the new settings.
          If Wi-Fi fails, AP setup mode will start automatically.
        </div>
      </form>
    </div>
  </div>
</body>
</html>
"""


def url_decode(s):
    res = ""
    i = 0
    while i < len(s):
        c = s[i]
        if c == '+':
            res += ' '
            i += 1
        elif c == '%' and i + 2 < len(s):
            try:
                hex_val = s[i+1:i+3]
                res += chr(int(hex_val, 16))
                i += 3
            except ValueError:
                res += c
                i += 1
        else:
            res += c
            i += 1
    return res


def parse_post(body):
    params = {}
    for pair in body.split("&"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            params[url_decode(k)] = url_decode(v)
    return params


def save_secrets(p):
    with open("secrets.py", "w") as f:
        f.write("SSID = {!r}\n".format(p.get("ssid", "")))
        f.write("PASS = {!r}\n".format(p.get("pass", "")))
        f.write("API_KEY = {!r}\n".format(p.get("api", "")))
        f.write("STOP_A = {!r}\n".format(p.get("stop_a", "")))
        f.write("STOP_B = {!r}\n".format(p.get("stop_b", "")))
        try:
            refresh = int(p.get("refresh", "300"))
        except Exception:
            refresh = 300
        f.write("REFRESH_SEC = {}\n".format(refresh))


def start_web_server(bind_ip="0.0.0.0", port=80):
    addr = socket.getaddrinfo(bind_ip, port)[0][-1]
    s = socket.socket()
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    except Exception:
        pass
    s.bind(addr)
    s.listen(1)
    try:
        s.settimeout(0.1)
    except Exception:
        pass
    print("Web server listening on {}:{}".format(bind_ip, port))
    return s


def _get_header(req, name):
    name = name.lower()
    for line in req.split("\r\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            if k.strip().lower() == name:
                return v.strip()
    return None


def serve_once(server_sock):
    try:
        cl, addr = server_sock.accept()
    except OSError:
        return

    try:
        try:
            cl.settimeout(2)
        except Exception:
            pass

        req = cl.recv(2048).decode()
        if not req:
            return

        if "POST /save" in req:
            content_len = _get_header(req, "Content-Length")
            need = int(content_len) if content_len else 0

            body = ""
            if "\r\n\r\n" in req:
                head, body = req.split("\r\n\r\n", 1)
            else:
                head = req

            while len(body) < need:
                chunk = cl.recv(512)
                if not chunk:
                    break
                body += chunk.decode()

            params = parse_post(body)
            save_secrets(params)

            cl.send("HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\nSaved. Rebooting...")
            cl.close()
            utime.sleep(1)
            machine.reset()

        else:
            defaults = get_current_settings()
            cl.send(web_page(defaults))

    except Exception as e:
        try:
            cl.send("HTTP/1.1 500 OK\r\nContent-Type: text/plain\r\n\r\nError: {}".format(e))
        except Exception:
            pass
    finally:
        try:
            cl.close()
        except Exception:
            pass


def wifi_connect(ssid, password, timeout_ms=20000):
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)

    if wlan.isconnected():
        print("WiFi already connected:", wlan.ifconfig())
        return wlan

    print("WiFi connecting to:", ssid)
    wlan.connect(ssid, password)

    t0 = utime.ticks_ms()
    last_print = utime.ticks_ms()

    while not wlan.isconnected():
        if utime.ticks_diff(utime.ticks_ms(), last_print) > 1000:
            last_print = utime.ticks_ms()
            try:
                print(" status =", wlan.status())
            except Exception:
                print(" status = (n/a)")

        if utime.ticks_diff(utime.ticks_ms(), t0) > timeout_ms:
            raise RuntimeError("WiFi connect timeout, status={}".format(wlan.status()))

        utime.sleep_ms(200)

    print("WiFi OK:", wlan.ifconfig())
    return wlan


def start_ap(essid="BusTiming-Setup"):
    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    ap.config(essid=essid, security=0)

    while not ap.active():
        utime.sleep_ms(100)

    print("AP active:", ap.ifconfig())
    return ap


def sync_time_utc_best_effort(retries=3, delay_s=2):
    try:
        import ntptime
        try:
            ntptime.host = "sg.pool.ntp.org"
        except Exception:
            pass
    except Exception as e:
        print("ntptime not available:", repr(e))
        return False

    for attempt in range(1, retries + 1):
        try:
            print("NTP attempt", attempt)
            ntptime.settime()
            print("NTP OK, epoch:", utime.time())
            return True
        except Exception as e:
            print("NTP failed attempt", attempt, ":", repr(e))
            if attempt < retries:
                utime.sleep(delay_s)

    return False



def _parse_int(s, a, b):
    return int(s[a:b])


def iso8601_to_utc_epoch(iso):
    if not iso:
        return None

    year = _parse_int(iso, 0, 4)
    month = _parse_int(iso, 5, 7)
    day = _parse_int(iso, 8, 10)
    hour = _parse_int(iso, 11, 13)
    minute = _parse_int(iso, 14, 16)
    second = _parse_int(iso, 17, 19)

    tz_off_min = 0
    if len(iso) >= 25:
        sign = iso[19]
        if sign in ['+', '-']:
            tzh = _parse_int(iso, 20, 22)
            tzm = _parse_int(iso, 23, 25)
            tz_off_min = (tzh * 60 + tzm)
            if sign == '-':
                tz_off_min = -tz_off_min

    t_local_assumed_utc = utime.mktime((year, month, day, hour, minute, second, 0, 0))
    return t_local_assumed_utc - (tz_off_min * 60)


def minutes_until(eta_iso, now_epoch):
    t_utc = iso8601_to_utc_epoch(eta_iso)
    if t_utc is None:
        return None
    diff_s = t_utc - now_epoch
    if diff_s < 0:
        diff_s = 0
    return int((diff_s + 30) // 60)


def format_local_time(epoch):
    if not epoch:
        return "--:--"
    try:
        t = utime.localtime(epoch + UTC_OFFSET_SEC)
        return "{:02d}:{:02d}".format(t[3], t[4])
    except Exception:
        return "--:--"


def get_weather_forecast(retries=2):
    global WEATHER_CACHE, WEATHER_LAST_EPOCH
    now = utime.time()
    if WEATHER_CACHE and WEATHER_LAST_EPOCH and (now - WEATHER_LAST_EPOCH) < WEATHER_REFRESH_SEC:
        return WEATHER_CACHE
    url = "https://api.data.gov.sg/v1/environment/24-hour-weather-forecast"
    for attempt in range(retries):
        r = None
        try:
            r = requests.get(url)
            if r.status_code != 200:
                return WEATHER_CACHE
            data = r.json()
            items = data.get("items", [])
            if not items:
                return WEATHER_CACHE
            general = items[0].get("general", {})
            forecast = general.get("forecast", "")
            temp = general.get("temperature", {})
            low = temp.get("low", None)
            high = temp.get("high", None)

            parts = []
            if low is not None and high is not None:
                parts.append("{}-{}C".format(low, high))
            if forecast:
                parts.append(forecast)
            if not parts:
                return WEATHER_CACHE
            WEATHER_CACHE = "Weather: " + " ".join(parts)
            WEATHER_LAST_EPOCH = now
            return WEATHER_CACHE
        except OSError as e:
            print("Weather OSError attempt", attempt + 1, ":", repr(e))
            utime.sleep(1)
        except Exception as e:
            print("Weather error:", repr(e))
            return WEATHER_CACHE
        finally:
            try:
                if r:
                    r.close()
            except Exception:
                pass
            gc.collect()
    return WEATHER_CACHE


def get_bus_arrival(api_key, bus_stop_code, retries=3):
    url = "https://datamall2.mytransport.sg/ltaodataservice/v3/BusArrival?BusStopCode=" + str(bus_stop_code)
    headers = {"AccountKey": api_key, "accept": "application/json"}

    for attempt in range(retries):
        r = None
        try:
            r = requests.get(url, headers=headers)
            print("HTTP", r.status_code, "stop", bus_stop_code)

            if r.status_code != 200:
                try:
                    print("Body:", r.text)
                except Exception:
                    pass
                return []

            data = r.json()
            services = data.get("Services", [])
            now_epoch = utime.time()

            bus_info = []
            for svc in services:
                svc_no = svc.get("ServiceNo", "")
                times, loads, types = [], [], []

                for key in ("NextBus", "NextBus2", "NextBus3"):
                    nb = svc.get(key, None)
                    if not nb:
                        continue
                    eta = nb.get("EstimatedArrival", "")
                    if eta:
                        m = minutes_until(eta, now_epoch)
                        if m is not None:
                            times.append(m)
                    load = nb.get("Load", "")
                    if load:
                        loads.append(load)
                    typ = nb.get("Type", "")
                    if typ:
                        types.append(typ)

                if times and loads and types:
                    bus_info.append((svc_no, times, loads, types))

            bus_info.sort(key=lambda x: x[0])
            return bus_info

        except OSError as e:
            print("BusArrival OSError attempt", attempt + 1, "stop", bus_stop_code, ":", repr(e))
            utime.sleep(1)
        except Exception as e:
            print("BusArrival error:", repr(e))
            return []
        finally:
            try:
                if r:
                    r.close()
            except Exception:
                pass
            gc.collect()

    return []


def draw_single_bus(epd, x, y, w=20, h=40, color=0x00):
    epd.imageblack.rect(x, y, w, h, color)


def draw_double_bus(epd, x, y, w=20, h=40, color=0x00, split_color=0x00):
    epd.imageblack.rect(x, y, w, h, color)
    mid_y = y + (h // 2)
    epd.imageblack.hline(x, mid_y, w, split_color)


def draw_header(epd, title_left, title_right):
    epd.imageblack.fill(0xFF)
    epd.imagered.fill(0x00)

    draw_text_big(epd.imageblack, PTSerif32, title_left, 10, 10, color=0x00)
    draw_text_big(epd.imageblack, PTSerif32, title_right, epd.width // 2 + 10, 10, color=0x00)
    epd.imageblack.vline(epd.width // 2, 0, epd.height - 85, 0x00)


def draw_bus_column(epd, x0, y0, bus_info, max_rows=7):
    row_h = 60
    badge_w = 80
    badge_h = 40

    for i, (svc_no, times, loads, types) in enumerate(bus_info[:max_rows]):
        y = y0 + i * row_h

        epd.imageblack.fill_rect(x0 + 5, y, badge_w, badge_h, 0x00)
        draw_text_big(epd.imageblack, PTSerif32, svc_no, x0 + 10, y + 6, color=0xFF)

        for j, (t, load, typ) in enumerate(zip(times[:3], loads[:3], types[:3])):
            eta_txt = str(t)
            x = x0 + 5 + badge_w + 10 + j * 65
            eta_y = y + 6

            if load == "SEA":
                draw_text_big(epd.imageblack, PTSerif32, eta_txt, x, eta_y, color=0x00)
                if typ == "DD":
                    draw_double_bus(epd, x + 38, y - 2)
                else:
                    draw_single_bus(epd, x + 38, y - 2)

            elif load in ("SDA", "LSD"):
                draw_text_big(epd.imagered, PTSerif32, eta_txt, x, eta_y, color=0xFF)
                if typ == "DD":
                    draw_double_bus(epd, x + 38, y)
                else:
                    draw_single_bus(epd, x + 38, y)

        epd.imageblack.hline(x0 + 5, y + badge_h + 8, (epd.width // 2) - 10, 0x00)


def display_bus_arrivals(epd, bus_A, bus_B, ip=None, weather_text=None, refreshed_text=None):
    draw_header(epd, "Downstairs", "Opposite")
    y_start = 50
    draw_bus_column(epd, 0, y_start, bus_A, max_rows=6)
    draw_bus_column(epd, epd.width // 2, y_start, bus_B, max_rows=6)

    if weather_text:
        draw_text_big(epd.imageblack, PTSerif32, weather_text, 10, epd.height - 72, color=0x00)

    if refreshed_text:
        draw_text_big(epd.imageblack, PTSerif32, refreshed_text, 10, epd.height - 36, color=0x00)

    if ip:
        draw_text_big(epd.imageblack, PTSerif32, "Cfg {}".format(ip), epd.width // 2 + 10, epd.height - 36, color=0x00)

    epd.display()

def secrets_exist():
    try:
        import secrets
    except ImportError:
        return False

    for name in REQUIRED_KEYS:
        if not hasattr(secrets, name):
            return False
        v = getattr(secrets, name)
        if v in (None, "", 0):
            return False
    return True


def load_secrets():
    import secrets
    return secrets.SSID, secrets.PASS, secrets.API_KEY, secrets.STOP_A, secrets.STOP_B, secrets.REFRESH_SEC


def validate_settings(api_key, stop_a, stop_b):
    try:
        a = get_bus_arrival(api_key, stop_a, retries=1)
        b = get_bus_arrival(api_key, stop_b, retries=1)

        if not a and not b:
            return False, "Invalid API key or wrong Bus Stop codes"
        return True, ""
    except Exception as e:
        return False, str(e)



def run_ap_mode(epd, reason="WiFi not connected"):
    display_error(epd, reason + "\nStarting AP...")
    ap = start_ap("BusTiming-Setup")
    server = start_web_server("0.0.0.0", 80)
    try:
        ap_ip = ap.ifconfig()[0]
        display_info(epd, "AP Setup", "Connect to BusTiming-Setup.\nOpen: http://{}\n".format(ap_ip))
    except Exception:
        pass
    while True:
        serve_once(server)
        utime.sleep_ms(20)


def run_sta_mode(epd, ssid, password, api_key, stop_a, stop_b, refresh_sec):
    wlan = wifi_connect(ssid, password)
    ip = wlan.ifconfig()[0]

    server = start_web_server("0.0.0.0", 80)

    sync_time_utc_best_effort()

    ok, msg = validate_settings(api_key, stop_a, stop_b)
    if not ok:
        display_error(epd, msg + "\nConfig: http://{}".format(ip))
        while True:
            serve_once(server)
            utime.sleep_ms(20)

    while True:
        serve_once(server)

        try:

            bus_A = get_bus_arrival(api_key, stop_a)
            bus_B = get_bus_arrival(api_key, stop_b)
            weather = get_weather_forecast()
            refreshed = utime.time()
            weather_text = weather or "Weather: --"
            refreshed_text = "Updated {}".format(format_local_time(refreshed))

            if not bus_A and not bus_B:
                display_error(epd, "No data\nConfig: http://{}".format(ip))
            else:
                display_bus_arrivals(epd, bus_A, bus_B, ip=ip, weather_text=weather_text, refreshed_text=refreshed_text)


        except Exception as e:
            display_error(epd, "Loop error: {}\nConfig: http://{}".format(e, ip))

        sleep_with_server(server, refresh_sec)

def main():
    print("Boot...")
    epd = EPD_7in5_B()
    epd.init_Fast()
    display_info(epd, "Bus Arrival", "Booting...")

    

    if not secrets_exist():
        run_ap_mode(epd, "No config found")
        return

    try:
        ssid, password, api_key, stop_a, stop_b, refresh_sec = load_secrets()
    except Exception:
        run_ap_mode(epd, "Config load failed")
        return

    try:
        run_sta_mode(epd, ssid, password, api_key, stop_a, stop_b, refresh_sec)
    except Exception as e:
        run_ap_mode(epd, "STA failed: {}".format(e))
def sleep_with_server(server, total_s):
    end = utime.ticks_add(utime.ticks_ms(), int(total_s * 1000))
    while utime.ticks_diff(end, utime.ticks_ms()) > 0:
        serve_once(server)
        utime.sleep_ms(50)

try:
    main()
except KeyboardInterrupt:
    try:
        epd = EPD_7in5_B()
        epd.sleep()
    except Exception:
        pass
except Exception as e:
    try:
        epd = EPD_7in5_B()
        display_error(epd, "Fatal: {}".format(e))
        epd.sleep()
    except Exception:
        pass
