"""Fantasy NBA pipeline: ESPN JSON + RSS -> site/data.json (yalnız standart kütüphane)."""
import json, re, hashlib, html, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
FEEDS = {"ESPN": "https://www.espn.com/espn/rss/nba/news",
         "CBS Sports": "https://www.cbssports.com/rss/headlines/nba/",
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

def fantasy(s):
    """ESPN varsayılan puan ligi. Kendi ligine göre değiştir."""
    pair = lambda k: [num(v) for v in (s.get(k, "0-0") + "-0").split("-")[:2]]
    (fgm, fga), (ftm, fta), tpm = pair("FG"), pair("FT"), pair("3PT")[0]
    g = lambda k: num(s.get(k, 0))
    return (g("PTS") + tpm + 2*fgm - fga + ftm - fta + g("REB") + 2*g("AST")
            + 4*g("STL") + 4*g("BLK") - 2*g("TO"))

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
                                min=num(s["MIN"]), fp=fantasy(s)))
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

def anomalies(players):
    cut = day(NOW - timedelta(days=4))
    for name, rows in players.items():
        for i in range(4, len(rows)):
            last, prev = rows[i], rows[max(0, i-10):i]
            if last["date"] < cut: continue
            avg = sum(r["fp"] for r in prev) / len(prev)
            mins = sum(r["min"] for r in prev) / len(prev)
            dfp, dmin = last["fp"] - avg, last["min"] - mins
            if dfp >= 15 and last["fp"] >= 1.4 * max(avg, 1):
                kind, title = "up", "beklenmedik çıkış"
            elif dfp <= -15 and avg >= 25:
                kind, title = "down", "beklenmedik düşüş"
            elif dmin >= 10:
                kind, title = "up", "dakika sıçraması"
            else:
                continue
            why = ("Dakika da arttı, rol değişimi olabilir." if dmin >= 6 else
                   "Dakika da düştü; faul, sakatlık veya maç farkını kontrol et." if dmin <= -6 else
                   "Dakika benzer; büyük ölçüde şut/verim dalgalanması olabilir.")
            text = (f"{last['fp']:.0f} fantasy puanı (önceki {len(prev)} maç ort. {avg:.1f}), "
                    f"{last['min']:.0f} dk (ort. {mins:.1f}). {why}")
            score = min(95, int(45 + abs(dfp) + max(dmin, 0)))
            yield event(f"an-{last['gid']}-{name}", last["date"], "anomaly", f"{name}: {title}", text,
                        score, "ESPN box score", f"https://www.espn.com/nba/boxscore/_/gameId/{last['gid']}",
                        player=name, team=last["team"], pos=last["pos"], trend=kind)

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
RULES = [("trade", 75, r"\b(trad(e|ed|es|ing)|waiv\w*|sign(s|ed|ing)?|acquir\w*|buyout)\b"),
         ("injury", 65, r"\b(injur\w*|out for|surgery|sprain\w*|strain\w*|fracture\w*|questionable|return\w*)\b"),
         ("role", 60, r"\b(starting|starter|lineup|rotation|minutes|bench)\b")]

def news(players):
    for source, url in FEEDS.items():
        try:
            root = ET.fromstring(get(url).strip())
            for it in root.iter("item"):
                title = html.unescape((it.findtext("title") or "").strip())
                link = (it.findtext("link") or "").strip()
                desc = html.unescape(re.sub("<[^>]+>", "", it.findtext("description") or "")).strip()
                when = parse_dt(it.findtext("pubDate")) if it.findtext("pubDate") else NOW
                if not title or when < NOW - timedelta(days=4): continue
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

def main():
    Path("data").mkdir(exist_ok=True)
    games = load("data/games.json", {})
    update_games(games)
    games = {k: v for k, v in games.items() if v["date"] >= day(NOW - timedelta(days=30))}
    players = logs(games)
    inj, state = injuries(load("data/injuries.json", {}), players)
    events = {e["id"]: e for e in load("site/data.json", {}).get("events", [])}
    for e in [*anomalies(players), *inj, *news(players)]:
        events.setdefault(e["id"], e)
    if not any(health.values()):
        raise SystemExit("Hiçbir kaynağa ulaşılamadı; mevcut veri korunuyor.")
    keep = [e for e in events.values() if e["date"] >= day(NOW - timedelta(days=45))]
    save("data/games.json", games)
    save("data/injuries.json", state)
    save("site/data.json", {"updated": NOW.isoformat(), "health": health, "events": keep})
    print(len(keep), "kayıt", health)

if __name__ == "__main__":
    main()
