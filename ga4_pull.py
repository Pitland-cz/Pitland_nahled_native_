#!/usr/bin/env python3
"""Obnoví čísla z GA4 v data.json (nativní kampaň Seznam) a sklik-data.json (Sklik).

Spouští ho GitHub Actions (.github/workflows/ga4-refresh.yml). Mění jen klíč "ga"
a u Skliku ještě objednávky, jejich hodnotu a leady u kampaní. Náklady nemění.
Klíč ke GA4 se bere z proměnné GA4_SA_KEY (obsah JSON klíče), v repozitáři není.
Když GA4 nevrátí data, skript skončí chybou a soubory nechá být.
"""
import datetime
import json
import os
import sys
import unicodedata
from zoneinfo import ZoneInfo

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import (
    DateRange, Dimension, Filter, FilterExpression, FilterExpressionList, Metric, RunReportRequest)

PROPERTY = "properties/351483239"
START = "2026-06-11"
WINDOW = "od startu kampaně (11. 6.)"
NATIVE = {"sessionCampaignName": "leto2026_juniori"}
SKLIK = {"sessionSource": "seznam", "sessionMedium": "cpc"}

# začátek utm_content -> název kreativy (stejný jako v data.json)
KREATIVY = {
    "01": "Jezdíte na motorce? Vezměte juniora s sebou",
    "02": "První jízda na motorce už od deseti let",
    "03": "Váš junior sní o motorkách? Řešení je v Praze",
    "04": "Začněte spolu jezdit už od 10ti let",
    "05": "Chce být jako ty? Ukaž mu bezpečnou cestu",
    "06": "Chce na motorku? Ať se to naučí v bezpečí haly.",
    "07": "Bezpečný start pro nejmenší motorkáře",
}


def klient():
    klic = os.environ.get("GA4_SA_KEY", "").strip()
    if not klic:
        sys.exit("CHYBA: chybí klíč ke GA4 (secret GA4_SA_KEY v nastavení repozitáře)")
    try:
        return BetaAnalyticsDataClient.from_service_account_info(json.loads(klic))
    except ValueError:
        sys.exit("CHYBA: secret GA4_SA_KEY není platný JSON klíč, vlož ho znovu celý")


def dotaz(c, metriky, rozpad=None, kde=None):
    podminky = [FilterExpression(filter=Filter(field_name=k, string_filter=Filter.StringFilter(value=v)))
                for k, v in (kde or {}).items()]
    r = c.run_report(RunReportRequest(
        property=PROPERTY, date_ranges=[DateRange(start_date=START, end_date="today")],
        dimensions=[Dimension(name=rozpad)] if rozpad else [], metrics=[Metric(name=m) for m in metriky],
        dimension_filter=FilterExpression(and_group=FilterExpressionList(expressions=podminky)) if podminky else None))
    return [(x.dimension_values[0].value if rozpad else None, [float(m.value or 0) for m in x.metric_values]) for x in r.rows]


NAVSTEVY = ["sessions", "engagementRate", "keyEvents", "totalRevenue"]


def souhrn(m):
    return {"sess": int(m[0]), "engRate": round(m[1] * 100, 1), "conv": int(m[2]), "rev": round(m[3])}


def celkem(c, co, kde=None):
    r = dotaz(c, NAVSTEVY, kde=kde)
    if not r or not r[0][1][0]:
        sys.exit("CHYBA: GA4 nevrátila žádné návštěvy (%s), soubory zůstávají beze změny" % co)
    return souhrn(r[0][1])


def nativ(c, web, dnes):
    skup, bez = {}, [0, 0.0]
    for obsah, m in dotaz(c, NAVSTEVY, "sessionManualAdContent", NATIVE):
        nazev = KREATIVY.get((obsah or "")[:2])
        if nazev:
            a = skup.setdefault(nazev, [0, 0.0, 0, 0.0])
            a[0] += m[0]; a[1] += m[1] * m[0]; a[2] += m[2]; a[3] += m[3]
        else:
            bez[0] += m[0]; bez[1] += m[1] * m[0]
    cre = [dict(n=n, **souhrn([a[0], a[1] / a[0] if a[0] else 0, a[2], a[3]])) for n, a in skup.items()]
    return {"date": dnes, "window": WINDOW, "site": web, "campaign": celkem(c, "nativní kampaň", NATIVE),
            "notset": {"sess": int(bez[0]), "engRate": round(bez[1] / bez[0] * 100, 1) if bez[0] else 0},
            "cre": sorted(cre, key=lambda x: -x["engRate"])}


def sklik(c, web, dnes):
    cre = [dict(n=n, **souhrn(m)) for n, m in dotaz(c, NAVSTEVY, "sessionCampaignName", SKLIK) if m[0] > 0]
    return {"date": dnes, "window": WINDOW, "site": web, "campaign": celkem(c, "Sklik", SKLIK),
            "cre": sorted(cre, key=lambda x: -x["sess"])}


def norm(s):
    s = "".join(z for z in unicodedata.normalize("NFD", s or "") if unicodedata.category(z) != "Mn")
    return " ".join(s.lower().split())


def udalosti(c, nazev):
    return {norm(n): m for n, m in dotaz(c, ["eventCount", "totalRevenue"], "sessionCampaignName", dict(SKLIK, eventName=nazev))}


def main():
    slozka = sys.argv[1] if len(sys.argv) > 1 else "."
    cesty = {n: os.path.join(slozka, n) for n in ("data.json", "sklik-data.json")}
    data = {n: json.load(open(p, encoding="utf-8")) for n, p in cesty.items()}

    c = klient()
    dnes = datetime.datetime.now(ZoneInfo("Europe/Prague")).date().isoformat()
    web = celkem(c, "celý web")
    data["data.json"]["ga"] = nativ(c, web, dnes)
    data["sklik-data.json"]["ga"] = sklik(c, web, dnes)

    nakupy, leady = udalosti(c, "purchase"), udalosti(c, "generate_lead")
    kampane = data["sklik-data.json"].get("campaigns", [])
    for k in kampane:
        n = nakupy.get(norm(k.get("n")), [0, 0])
        k["orders"], k["orderVal"] = int(n[0]), round(n[1])
        k["leads"] = int(leady.get(norm(k.get("n")), [0])[0])
    if data["sklik-data.json"].get("summary") is not None:
        for pole in ("orders", "orderVal", "leads"):
            data["sklik-data.json"]["summary"][pole] = sum(k[pole] for k in kampane)

    # zapisuje se až teď, když jsou všechna čísla pohromadě
    for n, p in cesty.items():
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data[n], f, ensure_ascii=False, indent=2)
        g = data[n]["ga"]["campaign"]
        print("%s: %s relací, zapojení %s %%, %s konverzí, %s Kč" % (n, g["sess"], g["engRate"], g["conv"], g["rev"]))


if __name__ == "__main__":
    main()
