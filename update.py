"""Fantasy NBA pipeline: ESPN JSON + RSS -> site/data.json (yalnız standart kütüphane)."""
import sys, json, re, hashlib, html, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
FEEDS = {"CBS Sports": "https://www.cbssports.com/rss/headlines/nba/",
         "Hoops Rumors": "https://www.hoopsrumors.com/feed",
         "RealGM": "https://basketball.realgm.com/rss/wiretap/0/0.xml"}
NY = ZoneInfo("America/New_York")
NOW = datetime.now(timezone.utc)
health = {}

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 fnba-bulten"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def load(p, default):
    return json.loads(Path(p).read_text("utf-8")) if Path(p).exists() else default

def save(p, obj):
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), "utf-8")

def day(dt):
    return dt.astimezone(NY).date().isoformat()

def parse_dt(s):
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        d = parsedate_to_datetime(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

def event(eid, date, cat, title, text, score, source, url, **extra):
    return dict(id=eid, date=date, cat=cat, title=title, text=text, score=score,
                source=source, url=url, seen=NOW.isoformat(), **extra)

# ---------- box score ----------
def num(x):
    try: return float(str(x).split("-")[0])
    except ValueError: return 0.0

KEYS = ["fgm","fga","ftm","fta","tpm","pts","reb","ast","stl","blk","to"]

def line(s):
    pair = lambda k: [num(v) for v in (s.get(k, "0-0") + "-0").split("-")[:2]]
    return [*pair("FG"), *pair("FT"), pair("3PT")[0]] + [num(s.get(k, 0)) for k in ("PTS","REB","AST","STL","BLK","TO")]

def box(gid):
    out = []
    data = json.loads(get(f"{ESPN}/summary?event={gid}"))
    for team in data["boxscore"]["players"]:
        abbr = team["team"]["abbreviation"]
        block = team["statistics"][0]
        for a in block["athletes"]:
            s = dict(zip(block["labels"], a.get("stats") or []))
            if num(s.get("MIN", 0)) > 0:
                out.append(dict(name=a["athlete"]["displayName"], team=abbr,
                                pos=a["athlete"].get("position", {}).get("abbreviation", ""),
                                min=num(s["MIN"]), s=line(s)))
    return out

def update_games(games):
    first = not games
    for back in range(21 if first else 3, -1, -1):
        d = (NOW.astimezone(NY) - timedelta(days=back)).strftime("%Y%m%d")
        try:
            for e in json.loads(get(f"{ESPN}/scoreboard?dates={d}"))["events"]:
                done = e["status"]["type"]["completed"]
                regular = e.get("season", {}).get("type") != 1  # hazırlık maçlarını atla
                if done and regular and e["id"] not in games:
                    games[e["id"]] = {"date": day(parse_dt(e["date"])), "players": box(e["id"])}
            health["Box score"] = True
        except Exception as ex:
            health["Box score"] = False
            print("box", d, ex)

def logs(games):
    out = {}
    for gid, g in sorted(games.items(), key=lambda kv: kv[1]["date"]):
        for p in g["players"]:
            out.setdefault(p["name"], []).append(dict(p, gid=gid, date=g["date"]))
    return out

SPIKE = {"pts": 12, "reb": 6, "ast": 5, "stl": 3, "blk": 3, "tpm": 3}

def mean(rows, k):
    return sum(r["s"][KEYS.index(k)] for r in rows) / len(rows)

def anomalies(players):
    cut = day(NOW - timedelta(days=3))
    for name, rows in players.items():
        last, prev = rows[-1], rows[-11:-1]
        if len(prev) < 4 or last["date"] < cut: continue
        mins = sum(r["min"] for r in prev) / len(prev)
        dmin = last["min"] - mins
        diff = {k: mean([last], k) - mean(prev, k) for k in SPIKE}
        spikes = [k for k, t in SPIKE.items() if diff[k] >= t]
        base = sum(mean(prev, k) for k in ("pts","reb","ast"))
        now = sum(mean([last], k) for k in ("pts","reb","ast"))
        if dmin >= 8 and now >= base + 5: trend, title = "up", "rol büyüyor"
        elif len(spikes) >= 2: trend, title = "up", "kategori patlaması: " + ", ".join(k.upper() for k in spikes)
        elif dmin <= -10 and mins >= 24: trend, title = "down", "dakika çöküşü"
        else: continue
        stats = ", ".join(f"{k.upper().replace('TPM','3PM')} {mean([last],k):.0f} (ort. {mean(prev,k):.1f})" for k in SPIKE)
        text = f"{last['min']:.0f} dk (ort. {mins:.0f}). {stats}."
        score = min(90, int(50 + abs(dmin) + 6*len(spikes)))
        yield event(f"an-{last['gid']}-{name}", last["date"], "anomaly", f"{name}: {title}", text,
                    score, "ESPN box score", f"https://www.espn.com/nba/boxscore/_/gameId/{last['gid']}",
                    player=name, team=last["team"], pos=last["pos"], trend=trend)

# ---------- kadrolar, haftalık fikstür, 9 kategori değeri ----------
def rosters():
    info, full = load("data/rosters.json", [{}, {}])
    try:
        new, names = {}, {}
        for t in json.loads(get(f"{ESPN}/teams"))["sports"][0]["leagues"][0]["teams"]:
            t = t["team"]
            names[t["displayName"]] = t["abbreviation"]
            for a in json.loads(get(f"{ESPN}/teams/{t['id']}/roster"))["athletes"]:
                new[a["displayName"]] = [t["abbreviation"], a.get("position", {}).get("abbreviation", "")]
        if new: info, full = new, names
        health["Kadrolar"] = bool(new)
    except Exception as ex:
        health["Kadrolar"] = False
        print("roster", ex)
    save("data/rosters.json", [info, full])
    return info, full

def week():
    today = NOW.astimezone(NY).date()
    if today.weekday() == 6: today += timedelta(1)  # pazar günü gelecek haftaya bak
    monday = today - timedelta(days=today.weekday())
    left = {}
    try:
        for i in range(7):
            for e in json.loads(get(f"{ESPN}/scoreboard?dates={monday + timedelta(i):%Y%m%d}"))["events"]:
                if e["status"]["type"].get("state") == "post": continue
                for c in e["competitions"][0]["competitors"]:
                    ab = c["team"]["abbreviation"]
                    left[ab] = left.get(ab, 0) + 1
        health["Fikstür"] = True
    except Exception as ex:
        health["Fikstür"] = False
        print("week", ex)
    return {"end": (monday + timedelta(6)).isoformat(), "left": left}

def values(players, info):
    cats = ["fg","ft","tpm","pts","reb","ast","stl","blk","to"]
    rows = {}
    for n, r in players.items():
        r = r[-10:]
        if len(r) >= 3 and r[-1]["date"] >= day(NOW - timedelta(days=14)):
            rows[n] = ({k: mean(r, k) for k in KEYS}, sum(x["min"] for x in r)/len(r), r[-1])
    if not rows: return []
    lg = {k: sum(v[0][k] for v in rows.values()) for k in KEYS}
    pct = {c: lg[c+"m"] / max(lg[c+"a"], 1) for c in ("fg","ft")}
    raw = {n: [s["fgm"] - pct["fg"]*s["fga"], s["ftm"] - pct["ft"]*s["fta"]] + [s[c] for c in cats[2:]]
           for n, (s, _, _) in rows.items()}
    z = {n: [] for n in raw}
    for i, c in enumerate(cats):
        col = [v[i] for v in raw.values()]
        m = sum(col)/len(col)
        sd = (sum((x-m)**2 for x in col)/len(col))**.5 or 1
        for n in raw: z[n].append(round((raw[n][i]-m)/sd * (-1 if c == "to" else 1), 2))
    out = []
    for n, (s, mins, last) in rows.items():
        team, pos = info.get(n, [last["team"], last["pos"]])
        out.append({"n": n, "t": team, "p": pos, "m": round(mins), "z": round(sum(z[n]), 1), "zz": z[n],
                    "s": [round(100*s["fgm"]/max(s["fga"],1)), round(100*s["ftm"]/max(s["fta"],1))] + [round(s[c],1) for c in cats[2:]]})
    return sorted(out, key=lambda p: -p["z"])

# ---------- ESPN lig import (herkese açık ligler) ----------
LEAGUES = [1030033393, 1777909063]
SEASON = 2027  # ESPN sezonu bitiş yılıyla adlandırır (2026-27)
STATS = {19: "fg", 20: "ft", 17: "tpm", 0: "pts", 6: "reb", 3: "ast", 2: "stl", 1: "blk", 11: "to"}

def leagues():
    old = {l["id"]: l for l in load("site/data.json", {}).get("leagues", [])}
    out = []
    for lid in LEAGUES:
        try:
            d = json.loads(get(f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/fba/seasons/{SEASON}"
                               f"/segments/0/leagues/{lid}?view=mTeam&view=mRoster&view=mSettings"))
            cfg = d["settings"]["scoringSettings"]
            ids = [i["statId"] for i in cfg["scoringItems"]]
            teams = [{"id": t["id"],
                      "name": t.get("name") or f"{t.get('location', '')} {t.get('nickname', '')}".strip() or f"Takım {t['id']}",
                      "players": [e["playerPoolEntry"]["player"]["fullName"] for e in t["roster"]["entries"]]}
                     for t in d["teams"]]
            out.append({"id": lid, "name": d["settings"]["name"], "type": cfg.get("scoringType", ""),
                        "cats": [STATS[i] for i in ids if i in STATS],
                        "other": [i for i in ids if i not in STATS], "teams": teams})
            health[f"Lig {lid}"] = True
        except Exception as ex:
            health[f"Lig {lid}"] = False
            print("league", lid, ex)
            if lid in old: out.append(old[lid])
    return out

# ---------- akıllı zamanlama ----------
def due():
    """İlk maçtan 1 saat önce ve son maç bittikten 2 saat sonra True döner."""
    d = (NOW.astimezone(NY) - timedelta(hours=6)).date()
    st = load("data/schedule.json", {})
    if st.get("day") != d.isoformat(): st = {"day": d.isoformat()}
    games = json.loads(get(f"{ESPN}/scoreboard?dates={d:%Y%m%d}"))["events"]
    run = False
    if not games:
        if NOW.hour >= 15 and not st.get("pre"): run = st["pre"] = True
    else:
        if not st.get("pre") and NOW >= min(parse_dt(g["date"]) for g in games) - timedelta(hours=1):
            run = st["pre"] = True
        if all(g["status"]["type"].get("state") == "post" for g in games):
            st.setdefault("ended", NOW.isoformat())
            if not st.get("post") and NOW >= parse_dt(st["ended"]) + timedelta(hours=2):
                run = st["post"] = True
    return run, st

# ---------- sakatlık: yalnız durum DEĞİŞİNCE kayıt ----------
def injuries(old, players):
    try:
        data = json.loads(get(f"{ESPN}/injuries"))["injuries"]
        if not data: raise ValueError("boş liste")
    except Exception as ex:
        health["Sakatlık"] = False
        print("injury", ex)
        return [], old
    health["Sakatlık"] = True
    new, out = {}, []
    url = "https://www.espn.com/nba/injuries"
    for team in data:
        for i in team["injuries"]:
            name, status = i["athlete"]["displayName"], i.get("status", "?")
            rows = players.get(name, [])
            abbr = rows[-1]["team"] if rows else team.get("displayName", "")
            pos = i["athlete"].get("position", {}).get("abbreviation", "")
            new[name] = {"status": status, "team": abbr, "pos": pos}
            was = old.get(name, {}).get("status")
            when = parse_dt(i["date"]) if i.get("date") else NOW
            if was == status or (not old and when < NOW - timedelta(days=3)):
                continue
            mates = []
            if status.lower() in ("out", "doubtful"):
                for n, r in players.items():
                    m = sum(x["min"] for x in r[-5:]) / len(r[-5:])
                    if n != name and r[-1]["team"] == abbr and 14 <= m <= 28:
                        mates.append((m, n))
            change = f"Durum: {was} → {status}. " if was else f"Durum: {status}. "
            out.append(event(f"inj-{name}-{status}-{day(when)}", day(NOW), "injury", f"{name}: {status}",
                             change + i.get("shortComment", ""),
                             85 if status.lower() == "out" else 65, "ESPN Injuries", url,
                             player=name, team=abbr, pos=pos,
                             stream=[n for _, n in sorted(mates, reverse=True)[:3]]))
    for name, v in old.items():
        if name not in new:
            out.append(event(f"ret-{name}-{day(NOW)}", day(NOW), "injury", f"{name}: listeden çıktı",
                             "Sakatlık raporunda artık yok; dönüş ihtimalini doğrula.", 60,
                             "ESPN Injuries", url, player=name, team=v["team"], pos=v["pos"]))
    return out, new

# ---------- haber akışları ----------
JUNK = r"promo|odds|parlay|betting|best bets|bonus|kalshi|polymarket|expert picks|prediction|mock|gift idea|glossary"
RULES = [("trade", 75, r"\b(traded|trades? for|waiv\w*|signs|signed|signing|released|acquir\w*|buyout)\b"),
         ("injury", 65, r"\b(injur\w*|out for|surgery|sprain\w*|strain\w*|fracture\w*|questionable|return\w*)\b"),
         ("role", 60, r"\b(starting|starter|lineup|rotation|minutes|bench)\b")]

def items(source, url):
    if source == "ESPN":
        for a in json.loads(get(url))["articles"]:
            yield a["headline"], a["links"]["web"]["href"], a.get("description", ""), a.get("published")
        return
    for it in ET.fromstring(get(url).strip()).iter("item"):
        yield (it.findtext("title") or ""), (it.findtext("link") or ""), (it.findtext("description") or ""), it.findtext("pubDate")

def news(players):
    for source, url in {"ESPN": f"{ESPN}/news?limit=50", **FEEDS}.items():
        try:
            for title, link, desc, pub in items(source, url):
                title, link = html.unescape(title.strip()), link.strip()
                desc = html.unescape(re.sub("<[^>]+>", "", desc or "")).strip()
                when = parse_dt(pub) if pub else NOW
                if not title or when < NOW - timedelta(days=4) or re.search(JUNK, title, re.I): continue
                cat, score = next(((c, s) for c, s, rx in RULES if re.search(rx, title, re.I)), ("news", 35))
                name = next((n for n in players if n in title), "")
                last = players[name][-1] if name else {}
                yield event("n-" + hashlib.sha1(link.encode()).hexdigest()[:12], day(when), cat, title,
                            desc[:220], score, source, link, player=name,
                            team=last.get("team", ""), pos=last.get("pos", ""))
            health[source] = True
        except Exception as ex:
            health[source] = False
            print(source, ex)

def main(auto=False):
    Path("data").mkdir(exist_ok=True)
    if auto:
        run, st = due()
        save("data/schedule.json", st)
        if not run:
            print("Henüz zamanı değil", st); return
    else:
        st = None
    games = load("data/games.json", {})
    games = {k: v for k, v in games.items() if v["players"] and "s" in v["players"][0]}  # eski biçimi yeniden çek
    update_games(games)
    games = {k: v for k, v in games.items() if v["date"] >= day(NOW - timedelta(days=30))}
    info, full = rosters()
    players = logs(games)
    for n, rows in players.items():
        if n in info: rows[-1]["team"], rows[-1]["pos"] = info[n]
    inj, state = injuries(load("data/injuries.json", {}), players)
    events = {e["id"]: e for e in load("site/data.json", {}).get("events", []) if e["cat"] != "anomaly"}
    names = {n: [{"team": t, "pos": p}] for n, (t, p) in info.items()}
    for e in [*anomalies(players), *inj, *news({**names, **players})]:
        events.setdefault(e["id"], e)
    if not any(health.values()):
        raise SystemExit("Hiçbir kaynağa ulaşılamadı; mevcut veri korunuyor.")
    mine = leagues()
    keep = [e for e in events.values() if e["date"] >= day(NOW - timedelta(days=45))
            and not (e["cat"] in ("news","trade","role","injury") and re.search(JUNK, e["title"], re.I))]
    for e in keep:
        t, p = info.get(e.get("player"), [full.get(e.get("team"), e.get("team", "")), e.get("pos", "")])
        e["team"], e["pos"] = t, p
    save("data/games.json", games)
    save("data/injuries.json", state)
    save("site/data.json", {"updated": NOW.isoformat(), "health": health, "events": keep,
                            "week": week(), "players": values(players, info), "leagues": mine})
    print(len(keep), "kayıt", health)

if __name__ == "__main__":
    main("--auto" in sys.argv)
