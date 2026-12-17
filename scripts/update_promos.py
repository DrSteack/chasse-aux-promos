#!/usr/bin/env python3
"""Mise à jour automatique de promos.json à partir des flux RSS Dealabs.
Lancé par GitHub Actions toutes les 4 heures (voir .github/workflows/update.yml).
Règles : sites pour particuliers uniquement, pas de coupons / ODR / cashback / cagnotte."""
import json, re, sys, datetime as dt, urllib.request, urllib.parse, xml.etree.ElementTree as ET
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
# Objets durables, jouets, restaurants : hors courses du quotidien
NOT_CONSO = re.compile(r"\bjeux?\b|jouet|peluche|construction|lego|robot|presse-|four [àa]|appareil|machine [àa]|"
                       r"cafeti[èe]re|blender|mixeur|po[êe]le|casserole|ustensile|kit de brassage|d[îi]nette|"
                       r"burger king|mcdonald|kfc|restaurant|uber eats|deliveroo|r[ée]duction d[èe]s|\d+\s*% de r[ée]duction", re.I)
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

SEARCH = {
    "Amazon": "https://www.amazon.fr/s?k={q}",
    "Cdiscount": "https://www.cdiscount.com/search/10/{p}.html",
    "Carrefour.fr": "https://www.carrefour.fr/s?q={q}",
    "Leclerc Drive": "https://www.e.leclerc/recherche?q={q}",
    "Intermarché": "https://www.intermarche.com/recherche/{p}",
    "Auchan": "https://www.auchan.fr/recherche?text={q}",
    "Lidl": "https://www.lidl.fr/q/search?q={q}",
    "Aldi": "https://www.aldi.fr/recherche.html?query={q}",
    "Netto": "https://www.netto.fr/catalogue/",
    "Action": "https://www.action.com/fr-fr/search/?q={q}",
    "Super U": "https://www.coursesu.com/recherche?q={q}",
}
SHOP_HOSTS = re.compile(r"https?://(?:www\.)?(amazon\.fr|cdiscount\.com|carrefour\.fr|e\.leclerc|auchan\.fr|"
                        r"intermarche\.com|lidl\.fr|aldi\.fr|netto\.fr|action\.com|coursesu\.com|[a-z0-9.-]+\.(?:fr|com))"
                        r"/[^\s\"'<>]+", re.I)

def store_link(store, merchant, product, desc):
    """Lien vers le site du magasin ou du vendeur, jamais vers le site où le bon plan a été repéré."""
    for m in SHOP_HOSTS.finditer(desc or ""):
        u = m.group(0)
        if "dealabs" in u or "pepper" in u or re.search(r"\.(jpe?g|png|gif|webp)\b", u, re.I):
            continue
        host = m.group(1).lower()
        tok = re.sub(r"[^a-z0-9]", "", strip_acc(merchant))
        if not tok or tok[:5] not in host.replace("-", "").replace(".", ""):
            continue  # lien vers un autre site que le vendeur
        u = u.split("?")[0].split("#")[0]
        if "amazon.fr" in u:
            dp = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", u)
            u = f"https://www.amazon.fr/dp/{dp.group(1)}" if dp else u
        return u
    words = re.sub(r"\(.*?\)|\[.*?\]", " ", product)
    words = re.sub(r"^(lot|pack|paquet|sac|sachet|bouteille|pot|bidon)s? de (\d+ )?", "", words.strip(), flags=re.I)
    kw = " ".join(words.replace(",", " ").split()[:7])
    q, p = urllib.parse.quote_plus(kw), urllib.parse.quote(kw)
    if store in SEARCH:
        return SEARCH[store].format(q=q, p=p)
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(merchant + " ") + q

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
    # Les liens doivent mener au magasin, pas au site où la promo a été repérée
    for o in keep:
        if re.search(r"dealabs|anti-crise|promocatalogues|catalogue-promo|bonial|tiendeo|ma-reduc|igraal", o.get("url") or "", re.I):
            o["url"] = store_link(o.get("store", ""), o.get("brand", ""), (o.get("brand", "") + " " + o.get("product", "")).strip(), "")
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
            if NOT_CONSO.search(title): continue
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
                        "url": store_link(store, merchant, clean_title(title) or title, desc), "auto": True})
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
