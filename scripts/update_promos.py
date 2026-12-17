#!/usr/bin/env python3
"""Mise à jour automatique de promos.json à partir des flux RSS Dealabs.
Lancé par GitHub Actions toutes les 4 heures (voir .github/workflows/update.yml).
Règles : sites pour particuliers uniquement, pas de coupons / ODR / cashback / cagnotte."""
import json, re, sys, datetime as dt, urllib.request, xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

GROUPS = ["epicerie-courses-supermarches", "epicerie", "cafe-en-grain", "papier-toilette",
          "lessive", "couches", "pampers", "sante-et-cosmetiques"]
# Groupes larges : on ne garde que les produits de consommation courante
CONSO = re.compile(r"gel douche|douche|shampo|dentifrice|d[ée]odorant|savon|lames? de rasoir|rasoir jetable|coton|"
                   r"mouchoir|lingette|protection|serviettes? hygi|tampon|brosse [àa] dents|bain de bouche|cr[èe]me hydrat|"
                   r"essuie|papier|lessive|adoucissant|vaisselle|nettoyant|javel|[ée]ponge|sac poubelle|couche|croquette|"
                   r"liti[èe]re|p[âa]t[ée]e", re.I)
EXCLUDE = re.compile(r"\bodr\b|rembours|cashback|cash back|cagnotte|bon d.achat|coupon|code promo|"
                     r"metro\b|promocash|professionnel|parrainage|offert pour l.achat|gratuit apr[èe]s", re.I)
IN_STORE = {"intermarche": "Intermarché", "lidl": "Lidl", "auchan": "Auchan", "super u": "Super U",
            "hyper u": "Super U", "systeme u": "Super U", "coursesu": "Super U", "u express": "Super U",
            "aldi": "Aldi", "netto": "Netto", "action": "Action"}
ONLINE = {"amazon": "Amazon", "cdiscount": "Cdiscount", "carrefour": "Carrefour.fr",
          "leclerc": "Leclerc Drive", "e.leclerc": "Leclerc Drive"}
UA = {"User-Agent": "Mozilla/5.0 (compatible; ChasseAuxPromos/1.0; +https://drsteack.github.io/chasse-aux-promos/)"}

def strip_acc(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()

def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def price_of(s):
    m = re.search(r"(\d+(?:[.,]\d{1,2})?)\s*€", s or "")
    return float(m.group(1).replace(",", ".")) if m else None

def fr(x, d=2):
    return f"{x:.{d}f}".replace(".", ",")

def size_unit(title, price):
    t = title.lower().replace(",", ".")
    n = 1
    m = re.search(r"(?:lot de|pack de|x\s?)(\d+)\b|\b(\d+)\s?x\b", t)
    if m: n = int(m.group(1) or m.group(2))
    for pat, per, mult in [(r"(\d+(?:\.\d+)?)\s?kg\b", "kg", 1), (r"(\d+(?:\.\d+)?)\s?g\b", "kg", .001),
                           (r"(\d+(?:\.\d+)?)\s?l\b", "L", 1), (r"(\d+(?:\.\d+)?)\s?cl\b", "L", .01),
                           (r"(\d+(?:\.\d+)?)\s?ml\b", "L", .001)]:
        m = re.search(pat, t)
        if m:
            q = float(m.group(1)) * mult * n
            size = (f"{n} x " if n > 1 else "") + m.group(0).replace(".", ",")
            return size, (f"{fr(price / q)} €/{per}" if q > 0 else "")
    m = re.search(r"(\d+)\s?(lavages?|doses?|capsules?|pastilles?|tablettes?)", t)
    if m:
        q = int(m.group(1)) * (n if n > 1 and n < 20 else 1)
        return m.group(0), f"{fr(price / q)} €/lavage"
    m = re.search(r"(\d+)\s?(?:maxi |m[ée]ga |double )?rouleaux", t)
    if m:
        q = int(m.group(1))
        return m.group(0), f"{fr(price / q)} €/rouleau"
    m = re.search(r"(\d+)\s?couches", t)
    if m:
        return m.group(0), f"{fr(price / int(m.group(1)))} €/couche"
    return "", ""

def store_of(merchant):
    k = strip_acc(merchant or "")
    for key, v in IN_STORE.items():
        if key in k: return v, False
    for key, v in ONLINE.items():
        if key in k: return v, True
    return "En ligne", True

def clean_title(t):
    t = re.sub(r"\s*[-–(]?\s*(?:à|a|pour|au prix de)?\s*\d+(?:[.,]\d{1,2})?\s*€\s*\)?\s*$", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -–:")

def main(path="promos.json"):
    data = json.load(open(path, encoding="utf-8"))
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=1)))
    today = now.date().isoformat()
    keep = [o for o in data["offers"] if not o.get("auto") and (o.get("to") or "9999") >= today]
    seen, new, errors = set(), [], []
    for g in GROUPS:
        try:
            root = ET.fromstring(fetch(f"https://www.dealabs.com/rss/groupe/{g}"))
        except Exception as e:
            errors.append(f"{g}: {e}"); continue
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("guid") or it.findtext("link") or "").strip()
            desc = it.findtext("description") or ""
            if not title or link in seen: continue
            merchant, price = "", None
            for el in it:
                if el.tag.endswith("merchant"):
                    merchant = el.get("name", ""); price = price_of(el.get("price", ""))
            if price is None: price = price_of(title)
            if price is None or price <= 0: continue
            if EXCLUDE.search(title) or re.search(r"\bcode\b", title, re.I) or EXCLUDE.search(merchant) or EXCLUDE.search(re.sub("<[^>]+>", " ", desc)[:1500]):
                continue
            # Offres sous condition d'achat, bons d'achat, ou magasins hors Haute-Garonne
            if re.match(r"\W*(d[èe]s \d|bon de|bon d.achat|\d+\s*€ offerts?)", title, re.I): continue
            dep = re.search(r"\((\d{2}|2[AB])\)", title)
            if dep and dep.group(1) != "31": continue
            if g == "sante-et-cosmetiques" and not CONSO.search(title): continue
            try: pub = parsedate_to_datetime(it.findtext("pubDate"))
            except Exception: pub = now
            age = (now - pub).days
            if age > 7: continue
            # Offres expirées : Dealabs l'indique dans le titre ou la description
            if re.search(r"expir|termin[ée]", title, re.I): continue
            seen.add(link)
            store, online = store_of(merchant)
            size, unit = size_unit(title, price)
            new.append({"store": store, "product": clean_title(title) or title, "brand": merchant if store == "En ligne" else "",
                        "size": size, "lot": 1, "base": None, "promo": price, "final": price,
                        "mech": "Bon plan Dealabs", "odr": "", "from": pub.date().isoformat(),
                        "to": (pub + dt.timedelta(days=7)).date().isoformat(), "card": "", "unit": unit,
                        "note": ("Vendu par " + merchant + " · " if store == "En ligne" and merchant else "") +
                                "Date de fin non précisée : vérifier l'offre",
                        "url": link, "auto": True})
    if not new and errors:
        print("Aucun flux lisible :", errors); sys.exit(1)
    offers = keep + new
    for i, o in enumerate(offers): o["id"] = i
    data["offers"] = offers
    data["updated"] = now.strftime("%Y-%m-%dT%H:%M")
    mdd = data.pop("mdd", []); data["mdd"] = mdd
    json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"{len(keep)} offres conservées, {len(new)} offres Dealabs, erreurs : {errors}")

if __name__ == "__main__":
    main(*sys.argv[1:])
#!/usr/bin/env python3
"""Mise à jour automatique de promos.json à partir des flux RSS Dealabs.
Lancé par GitHub Actions toutes les 4 heures (voir .github/workflows/update.yml).
Règles : sites pour particuliers uniquement, pas de coupons / ODR / cashback / cagnotte."""
import json, re, sys, datetime as dt, urllib.request, xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

GROUPS = ["epicerie-courses-supermarches", "epicerie", "cafe-en-grain", "papier-toilette",
          "lessive", "couches", "pampers", "sante-et-cosmetiques"]
# Groupes larges : on ne garde que les produits de consommation courante
CONSO = re.compile(r"gel douche|douche|shampo|dentifrice|d[ée]odorant|savon|lames? de rasoir|rasoir jetable|coton|"
                   r"mouchoir|lingette|protection|serviettes? hygi|tampon|brosse [àa] dents|bain de bouche|cr[èe]me hydrat|"
                   r"essuie|papier|lessive|adoucissant|vaisselle|nettoyant|javel|[ée]ponge|sac poubelle|couche|croquette|"
                   r"liti[èe]re|p[âa]t[ée]e", re.I)
EXCLUDE = re.compile(r"\bodr\b|rembours|cashback|cash back|cagnotte|bon d.achat|coupon|code promo|"
                     r"metro\b|promocash|professionnel|parrainage|offert pour l.achat|gratuit apr[èe]s", re.I)
IN_STORE = {"intermarche": "Intermarché", "lidl": "Lidl", "auchan": "Auchan", "super u": "Super U",
            "hyper u": "Super U", "systeme u": "Super U", "coursesu": "Super U", "u express": "Super U",
            "aldi": "Aldi", "netto": "Netto", "action": "Action"}
ONLINE = {"amazon": "Amazon", "cdiscount": "Cdiscount", "carrefour": "Carrefour.fr",
          "leclerc": "Leclerc Drive", "e.leclerc": "Leclerc Drive"}
UA = {"User-Agent": "Mozilla/5.0 (compatible; ChasseAuxPromos/1.0; +https://drsteack.github.io/chasse-aux-promos/)"}

def strip_acc(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()

def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def price_of(s):
    m = re.search(r"(\d+(?:[.,]\d{1,2})?)\s*€", s or "")
    return float(m.group(1).replace(",", ".")) if m else None

def fr(x, d=2):
    return f"{x:.{d}f}".replace(".", ",")

def size_unit(title, price):
    t = title.lower().replace(",", ".")
    n = 1
    m = re.search(r"(?:lot de|pack de|x\s?)(\d+)\b|\b(\d+)\s?x\b", t)
    if m: n = int(m.group(1) or m.group(2))
    for pat, per, mult in [(r"(\d+(?:\.\d+)?)\s?kg\b", "kg", 1), (r"(\d+(?:\.\d+)?)\s?g\b", "kg", .001),
                           (r"(\d+(?:\.\d+)?)\s?l\b", "L", 1), (r"(\d+(?:\.\d+)?)\s?cl\b", "L", .01),
                           (r"(\d+(?:\.\d+)?)\s?ml\b", "L", .001)]:
        m = re.search(pat, t)
        if m:
            q = float(m.group(1)) * mult * n
            size = (f"{n} x " if n > 1 else "") + m.group(0).replace(".", ",")
            return size, (f"{fr(price / q)} €/{per}" if q > 0 else "")
    m = re.search(r"(\d+)\s?(lavages?|doses?|capsules?|pastilles?|tablettes?)", t)
    if m:
        q = int(m.group(1)) * (n if n > 1 and n < 20 else 1)
        return m.group(0), f"{fr(price / q)} €/lavage"
    m = re.search(r"(\d+)\s?(?:maxi |m[ée]ga |double )?rouleaux", t)
    if m:
        q = int(m.group(1))
        return m.group(0), f"{fr(price / q)} €/rouleau"
    m = re.search(r"(\d+)\s?couches", t)
    if m:
        return m.group(0), f"{fr(price / int(m.group(1)))} €/couche"
    return "", ""

def store_of(merchant):
    k = strip_acc(merchant or "")
    for key, v in IN_STORE.items():
        if key in k: return v, False
    for key, v in ONLINE.items():
        if key in k: return v, True
    return "En ligne", True

def clean_title(t):
    t = re.sub(r"\s*[-–(]?\s*(?:à|a|pour)?\s*\d+(?:[.,]\d{1,2})?\s*€.*$", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -–:")

def main(path="promos.json"):
    data = json.load(open(path, encoding="utf-8"))
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=1)))
    today = now.date().isoformat()
    keep = [o for o in data["offers"] if not o.get("auto") and (o.get("to") or "9999") >= today]
    seen, new, errors = set(), [], []
    for g in GROUPS:
        try:
            root = ET.fromstring(fetch(f"https://www.dealabs.com/rss/groupe/{g}"))
        except Exception as e:
            errors.append(f"{g}: {e}"); continue
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("guid") or it.findtext("link") or "").strip()
            desc = it.findtext("description") or ""
            if not title or link in seen: continue
            merchant, price = "", None
            for el in it:
                if el.tag.endswith("merchant"):
                    merchant = el.get("name", ""); price = price_of(el.get("price", ""))
            if price is None: price = price_of(title)
            if price is None or price <= 0: continue
            if EXCLUDE.search(title) or re.search(r"\bcode\b", title, re.I) or EXCLUDE.search(merchant) or EXCLUDE.search(re.sub("<[^>]+>", " ", desc)[:1500]):
                continue
            if g == "sante-et-cosmetiques" and not CONSO.search(title): continue
            try: pub = parsedate_to_datetime(it.findtext("pubDate"))
            except Exception: pub = now
            age = (now - pub).days
            if age > 7: continue
            # Offres expirées : Dealabs l'indique dans le titre ou la description
            if re.search(r"expir|termin[ée]", title, re.I): continue
            seen.add(link)
            store, online = store_of(merchant)
            size, unit = size_unit(title, price)
            new.append({"store": store, "product": clean_title(title) or title, "brand": merchant if store == "En ligne" else "",
                        "size": size, "lot": 1, "base": None, "promo": price, "final": price,
                        "mech": "Bon plan Dealabs", "odr": "", "from": pub.date().isoformat(),
                        "to": (pub + dt.timedelta(days=7)).date().isoformat(), "card": "", "unit": unit,
                        "note": ("Vendu par " + merchant + " · " if store == "En ligne" and merchant else "") +
                                "Date de fin non précisée : vérifier l'offre",
                        "url": link, "auto": True})
    if not new and errors:
        print("Aucun flux lisible :", errors); sys.exit(1)
    offers = keep + new
    for i, o in enumerate(offers): o["id"] = i
    data["offers"] = offers
    data["updated"] = now.strftime("%Y-%m-%dT%H:%M")
    mdd = data.pop("mdd", []); data["mdd"] = mdd
    json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"{len(keep)} offres conservées, {len(new)} offres Dealabs, erreurs : {errors}")

if __name__ == "__main__":
    main(*sys.argv[1:])
