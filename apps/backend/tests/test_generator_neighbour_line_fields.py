"""Fields of an offer come from the watch's own line, never from a neighbouring line (Dec 2026).

Every message here is a real production message whose stored offer carried the year of another watch's line
(an unknown reference, a section header or decoration in between glued the lines together).
"""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc


def _w(ws_code, reference, brand="Rolex", oem=()):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "M", "reference": reference, "dial": "",
                       "bracelet": "", "aliases": [], "oem_references": list(oem), "list_prices": {}, "status": "active"})


CATALOG = "\n".join([
    _w("5711/1R-001", "5711/1R-001", "Patek Philippe"),
    _w("4000E/000R-B065", "4000E/000R-B065", "Vacheron Constantin"),
    _w("4010U/000G-H070", "4010U/000G-H070", "Vacheron Constantin"),
    _w("5000T/000P-B975", "5000T/000P-B975", "Vacheron Constantin"),
    _w("279458RBR", "279458RBR"),
    _w("228398TBR Champ Baguette", "228398TBR"),
    _w("228239A Meteorit", "228239A", oem=["m228239-0055"]),
    _w("126610LN", "126610LN"),
    _w("126710BLNR", "126710BLNR", oem=["m126710blnr-0003"]),
    _w("6000V/110A-B544", "6000V/110A-B544", "Vacheron Constantin"),
    _w("4000U/000R-B516", "4000U/000R-B516", "Vacheron Constantin"),
    _w("91651", "M91651-0004", "Tudor", oem=["91651"]),
    _w("268621 Choco", "268621"),
    _w("CBL2113.FC6177", "CBL2113.FC6177", "Longines"),
    _w("RM07-01 WG Snow Diamond Black Lip", "RM07-01", "Richard Mille"),
    _w("116518LN Meteorite", "116518LN"),
    _w("126680", "126680"),
    _w("RM11-03 Ultimate", "RM11-03", "Richard Mille"),
    _w("26240CE", "26240CE", "Audemars Piguet"),
])


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    async def none(*a, **k):
        return []

    async def no_peers(ws_codes, rates):
        return {}

    monkeypatch.setattr(svc, "batch_ai_match", none)
    monkeypatch.setattr(svc, "batch_ai_verify", none)
    monkeypatch.setattr(svc, "_load_app_peers", no_peers)


def run(text, month=12, year=2026):
    txt = f"[08.12.26, 12:38:00] +85200000003: {text}\n"
    res = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=month, ref_year=year,
                                             group_name="Test", jsonl_content=CATALOG))
    out = {}
    for bucket in ("matched", "needs_review"):
        for r in res["rows"][bucket]:
            out[r["WS-Code"]] = r
    return out


CASES = [
    ("🪀New 140.032 22y full set HKD:640000\n🛰🛰PP Stock🛰🛰\n🔮Used 5711/1R-001 18y full set HKD:1520000",
     "5711/1R-001", "2018", "1,520,000 HKD"),
    ("30130/000R-9754\n31693/206G-8738 04y hkd90K\n31693/454G-8797 Naked hkd79K\n31693/454J-8800 09y hkd115K\n"
     "4000E/000R-B065 21y hkd202K", "4000E/000R-B065", "2021", "202,000 HKD"),
    ("💛 6006405, 2014 full set, like new - hkd 1.68m\n💛 279458rbr, 2023 like new - hkd 735k",
     "279458RBR", "2023", "735,000 HKD"),
    ("336259 2024 new 1.32m hkd\n228398tbr A champ 2021 new 638000hkd", "228398TBR Champ Baguette", "2021",
     "638,000 HKD"),
    ("33158/000G-9394 hkd101k 2017y\n4000e/000r-b065 hkd202k 2023y", "4000E/000R-B065", "2023", "202,000 HKD"),
    ("4000U/000G-B112 hkd140k 2018y\n4010U/000G-H070 hkd275k 2025y", "4010U/000G-H070", "2025", "275,000 HKD"),
    ("5000A/000R-B1 hkd1k 2016y\n5000B/000R-B2 hkd2k 2017y\n5000C/000R-B3 hkd3k 2018y\n5000D/000R-B4 hkd4k 2019y\n"
     "5000E/000R-B5 hkd5k 2020y\n5000T/000P-B975 hkd742k 2023y", "5000T/000P-B975", "2023", "742,000 HKD"),
    ("🍳🍹🥨🌯~HK~🌮🍔🍕🍪\n🦭🦭Cartier🦭🦭\n🎼🎼Used HPI01784 25y full set HKD:985000\n🖤🤍\nrolex\n"
     "☃☃Used m228239-0055 24y full set HKD:491000", "228239A Meteorit", "2024", "491,000 HKD"),
]


CASES += [
    ("6000T-000P-B347 white card hkd623k\n6000V/110A-B544 26y hkd1.177m", "6000V/110A-B544", "2026", "1,177,000 HKD"),
    ("118346 A blue  naked  K serial  390000hkd\n1680  watch only  108000hkd\n268621 choco 8/2020 used  114000hkd",
     "268621 Choco", "08/20", "114,000 HKD"),
    ("🩵New WBP2110.BA0627 26y 20100hkd\n🩵New WBP231C.BA0626 26y 14400hkd\n🩵New CBL2113.FC6177 26y 32300hkd",
     "CBL2113.FC6177", "2026", "32,300 HKD"),
    ("4000E/000A-B438 18y hkd176k\n4000U/000R-B516 21y hkd159k", "4000U/000R-B516", "2021", "159,000 HKD"),
    ("🌹Used RM 11-03 ultimate 2020y 365k usdt\n🌹Used RM07-01 wg snow black lip naked 284k usdt",
     "RM07-01 WG Snow Diamond Black Lip", "", "284,000 USD"),
    ("Rolex m126710blnr-0003\n2023year full set full links\nUSD 16100", "126710BLNR", "2023", "16,100 USD"),
    ("26240CE\n🆕2026y   HKD 869K", "26240CE", "2026", "869,000 HKD"),
    ("126680 W10\n$171,000", "126680", "10/26", "171,000 HKD"),
]


@pytest.mark.parametrize("text,ws,yr,price", CASES)
def test_fields_come_from_the_watchs_own_line(text, ws, yr, price):
    rows = run(text)
    assert ws in rows, list(rows)
    r = rows[ws]
    assert (r["Monat/Jahr"], r["Preis"]) == (yr, price)
    # the stored source text is the offer's own line(s) only
    assert len(r["Original Text"].split("\n")) <= 3 and "HPI01784" not in r["Original Text"]


def test_month_condition_remarks_currency_come_from_the_own_line_too():
    # the line above is an unknown watch: new, full set, N5, USDT. The 126610LN line says none of it.
    rows = run("Q357842J new full set N5 usdt 9.5k\n126610LN hkd 80k")
    r = rows["126610LN"]
    assert r["Preis"] == "80,000 HKD"
    assert r["Monat/Jahr"] == ""
    assert r["Zustand"] != "Unworn"
    assert "full set" not in (r["Bemerkungen"] or "").lower()


def test_unknown_watch_below_does_not_donate_either():
    rows = run("126610LN hkd 80k\n336259 2024 new full set 1.32m hkd")
    r = rows["126610LN"]
    assert (r["Monat/Jahr"], r["Preis"]) == ("", "80,000 HKD")
    assert "full set" not in (r["Bemerkungen"] or "").lower()


def test_price_on_the_next_line_still_belongs_to_the_watch():
    rows = run("5711/1R-001 18y full set\nHKD 1,520,000")
    r = rows["5711/1R-001"]
    assert (r["Monat/Jahr"], r["Preis"]) == ("2018", "1,520,000 HKD")


def test_condition_comes_from_the_own_line():
    rows = run("💚Used 16599 sapphire naked 480k usdt\n💚New 116518 mete 2021y 600k hkd ready hk 🏷")
    r = rows["116518LN Meteorite"]
    assert r["Zustand"] == "Unworn"
    assert r["Preis"] == "600,000 HKD"


def test_bare_price_line_below_is_not_a_foreign_reference():
    rows = run("Rolex Submariner No Date 126610LN\nNew Whitetag Full Sticker\nFull Set\n*11.200*", )
    r = rows["126610LN"]
    assert r["Preis"].startswith("11,200") or r["Preis"].startswith("11.200") or "11200" in r["Preis"].replace(",", "")
