"""Sorts what a company reports, such as medicines or product lines, into broad business areas.

sort(company, names, text)   returns {name: broad area, or "" if none fits}, and whether everything could be asked

The broad areas are those of Business_Categories.py. Well-known medicines and the usual names of
medical fields are recognised with the lists below. Suppliers, such as makers of chips or car parts,
often name their areas by where the product is used ("Data center", "Automotive"). They still sell chips
or car parts, so they are sorted by their industry. For everything else, the AI on this computer chooses
an area from the fixed list. If its answers leave out the main business of the company's industry, they
are not used. It never changes the figures. Its answers are kept in Sorted_Areas.json.
"""
import json
import re
from pathlib import Path

import Business_Categories
import Local_AI

SAVED_FILE = Path(__file__).with_name("Sorted_Areas.json")
MOST_NAMES = 30  # the largest ones, for one question to the AI

INSTRUCTIONS = """A company reports its revenue by business area or product.
Say for each name which entry of the list fits best, by what customers buy.
Rules:
- Sort by what this company sells, not by where it is used or who buys it. Chips for data centres, cars or phones
  are chips, not computers, cars or smartphones.
- Use the text and what you know about the company and its products.
- Answer "none" if the name covers several unrelated businesses or if no entry fits.
Reply in JSON.

List:
""" + "\n".join("; ".join(group) for group in Business_Categories.GROUPS)

# Medicines by what they are mainly used for
MEDICINES = {
    "Diabetes and obesity medicines": """mounjaro zepbound trulicity jardiance humalog humulin basaglar glyxambi trajenta
        ozempic wegovy rybelsus victoza saxenda levemir tresiba novorapid novolog lantus toujeo admelog apidra soliqua tzield
        farxiga forxiga onglyza xigduo bydureon januvia janumet steglatro invokana""",
    "Heart and kidney medicines": """eliquis xarelto repatha praluent entresto leqvio diovan crestor brilinta lokelma seloken
        plavix lovenox aprovel multaq vyndaqel vyndamax amvuttra vascepa lipitor norvasc aranesp epogen parsabiv sensipar opsumit
        opsynvi uptravi winrevair adempas verquvo kerendia camzyos corlanor nexletol nexlizet lasix coreg inspra tekturna
        letairis tracleer procrit eprex mircera jynarque samsca activase tnkase""",
    "Cancer medicines": """keytruda opdivo yervoy opdualag revlimid pomalyst imbruvica venclexta darzalex carvykti tecvayli talvey
        erleada zytiga rybrevant lazcluze balversa tagrisso imfinzi imjudo lynparza calquence enhertu datroway truqap zoladex
        ibrance xtandi padcev adcetris tukysa tivdak lorbrena inlyta bosulif braftovi mektovi talzenna orgovyx elrexfio aromasin
        verzenio jaypirca cyramza erbitux retevmo alimta tyvyt kisqali pluvicto scemblix tafinlar mekinist jakavi piqray votrient
        tasigna gleevec glivec kymriah lutathera tecentriq perjeta phesgo kadcyla herceptin avastin alecensa polivy columvi
        lunsumio gazyva rituxan mabthera xgeva kyprolis blincyto vectibix lumakras imdelltra abraxane sprycel reblozyl abecma
        breyanzi krazati trodelvy yescarta tecartus lenvima welireg cabometyx jevtana sarclisa mozobil zejula jemperli blenrep
        ojjaara neulasta nubeqa xofigo stivarga elahere epkinly brukinsa libtayo gilotrif monjuvi pemazyre fasturtec""",
    "Immunology and respiratory medicines": """humira skyrizi rinvoq stelara tremfya simponi remicade enbrel otezla tezspire cosentyx
        ilaris xolair dupixent kevzara taltz olumiant omvoh ebglyss orencia sotyktu zeposia actemra roactemra xeljanz cibinqo
        inflectra remsima litfulo eucrisa entyvio cimzia bimzelx benlysta nucala trelegy breo relvar anoro seretide advair ventolin
        symbicort fasenra breztri pulmicort airsupra saphnelo spiriva ofev esbriet zenpep lebrikizumab wezlana amjevita
        rezurock thymoglobulin""",
    "Neuroscience medicines": """vraylar botox qulipta ubrelvy nurtec ocrevus evrysdi enspryng kesimpta zolgensma aimovig mayzent gilenya
        tysabri tecfidera vumerity plegridy avonex spinraza leqembi kisunla emgality cymbalta zyprexa invega risperdal spravato
        concerta caplyta aubagio austedo ajovy copaxone lyrica cobenfy ingrezza xenazine duodopa vyalev topamax zoloft vyvanse
        latuda abilify rexulti briumvi vyvgart ultomiris* skyclarys qalsody""",
    "Eye medicines": "eylea vabysmo lucentis beovu susvimo restasis lumigan alphagan ozurdex xiidra izervay syfovre",
    "HIV and infection medicines": """biktarvy genvoya descovy odefsey truvada stribild symtuza complera yeztugo sunlenca veklury epclusa
        harvoni vemlidy ambisome dovato tivicay triumeq juluca cabenuva apretude rukobia isentress pifeltro delstrigo prezista
        prezcobix edurant paxlovid lagevrio prevymis mavyret zavicefta sulperazon cresemba zithromax vfend xofluza tamiflu dificid
        bridion* baxdela""",
    "Vaccines": """prevnar prevenar comirnaty abrysvo fsme nimenrix trumenba gardasil proquad varivax vaxneuvance capvaxive rotateq
        pneumovax shingrix arexvy bexsero menveo boostrix infanrix cervarix beyfortus synagis flumist spikevax mresvia fluzone
        zostavax enflonsia""",
    "Rare and blood disease medicines": """tepezza nplate krystexxa uplizna tavneos soliris ultomiris strensiq koselugo hemlibra altuviiio
        eloctate alprolix fabrazyme cerezyme cerdelga myozyme lumizyme nexviazyme nexviadyme aldurazyme cablivi xenpozyme ayvakit
        ayvakyt promacta revolade fabhalta tegsedi onpattro givlaari trikafta kaftrio alyftrek symdeko kalydeco casgevy
        takhzyro advate adynovate vonvendi crysvita voxzogo vimizim naglazyme palynziq genotropin oxbryta ngenla""",
    "Bone medicines": "prolia evenity forteo actonel fosamax",
}
_MEDICINE = {word: area for area, words in MEDICINES.items() for word in words.split() if not word.endswith("*")}

# How companies name medical fields. Only used for makers of medicines.
FIELDS = [(re.compile(pattern, re.I), area) for pattern, area in (
    (r"vaccin", "Vaccines"), (r"biosimilar|generic", "Generic medicines"),
    (r"oncolog|cancer|tumou?r", "Cancer medicines"), (r"cardiometab|diabet|obes|insulin|glp-?1", "Diabetes and obesity medicines"),
    (r"cardio|heart|renal|kidney|pulmonary hypert", "Heart and kidney medicines"),
    (r"immunolog|inflamm|respirat|rheumat|dermat|asthma", "Immunology and respiratory medicines"),
    (r"neuro|psychiat|central nervous|\bcns\b|migraine", "Neuroscience medicines"),
    (r"ophthalm|eye", "Eye medicines"), (r"infect|\bhiv|virolog|hepatitis|antiviral", "HIV and infection medicines"),
    (r"rare|h(a)?emophil|h(a)?ematolog|blood", "Rare and blood disease medicines"), (r"\bbone\b|osteopor", "Bone medicines"),
)]
DEVICES = re.compile(r"surg|orthop|vision|device|medtech", re.I)
MEDICINE_MAKER = re.compile(r"drug manufacturers|biotech|pharma", re.I)
# These names of units say who buys, not what is sold
VAGUE = re.compile(r"(primary|specialty|special|hospital) care|(established|mature|older|key|core|innovative|specialty|general|"
                   r"growth|legacy) (products?|medicines?|brands?|portfolio)|pharmaceuticals?|biopharma\w*|hospital", re.I)

# Suppliers (Yahoo's industry) sell one kind of product to many markets, unless the name says something else
SUPPLIERS = re.compile(r"semiconductor|electronic components|auto parts|medical devices|packaging", re.I)
SOMETHING_ELSE = re.compile(r"software|nutrition|pharma|medicine|vaccin|drug|diagnos|imaging|laborator|life science|consumer (health|products)|"
                            r"financ|insur|aerospace|defen[cs]e|solar|energy|chemical|tyre|tire", re.I)

# What kind of chips the large chip makers mainly sell. For others, the AI decides, but only between kinds of chips.
CHIP_MAKERS = [(re.compile(r"\b(%s)" % pattern, re.I), area) for pattern, area in (
    ("nvidia|advanced micro devices|amd\\b|intel\\b|arm holdings", "Processors and AI chips"),
    ("micron|sk hynix|sandisk|kioxia|nanya", "Memory chips"),
    ("texas instruments|analog devices|infineon|stmicro|nxp|on semi|microchip|monolithic power|renesas|rohm",
     "Analogue and power chips"),
    ("qualcomm|broadcom|marvell|skyworks|qorvo|mediatek|nordic semi|silicon lab|realtek", "Wireless and network chips"),
    ("taiwan semi|tsmc|globalfoundries|united micro|semiconductor manufacturing|tower semi", "Chip manufacturing for others"),
)]
# Names of areas that say themselves what kind of chips are meant
CHIP_KINDS = [(re.compile(pattern, re.I), area) for pattern, area in (
    (r"foundry", "Chip manufacturing for others"), (r"\b(dram|nand|memory|flash)\b", "Memory chips"),
    (r"^networking", "Wireless and network chips"), (r"^analog", "Analogue and power chips"),
)]

# Short names in the reports of chip makers, in plain words
CHIP_NAMES = [(re.compile(pattern, re.I), plain) for pattern, plain in (
    (r"compute", "Chips for AI and data centres"), (r"networking", "Network technology for data centres"),
    (r"data ?cent(er|re)( group| segment)?", "Chips for data centres"),
    (r"(data ?cent(er|re) and ai|dcai)( group)?", "Chips for data centres and AI"),
    (r"gaming", "Graphics chips for games"), (r"client and gaming", "Chips for PCs and games"),
    (r"client( computing)?( group)?", "Chips for PCs"), (r"embedded( processing)?", "Chips built into other devices"),
    (r"professional visualization", "Graphics chips for design and 3D"), (r"automotive", "Chips for cars"),
    (r"industrial", "Chips for industry"), (r"consumer", "Chips for consumer electronics"),
    (r"communications?", "Chips for communication networks"), (r"handsets?|smartphones?", "Chips for smartphones"),
    (r"iot|internet of things", "Chips for connected devices"), (r"analog", "Analogue chips (power, sensors, signals)"),
    (r"high performance computing", "Chips for computers and AI"), (r"oem and other", "Other chips"),
    (r"(intel )?foundry( services)?", "Making chips (foundry)"), (r"semiconductor solutions", "Chips"),
)]
VERSION = "2 "  # raise this number after changing the rules: older answers are then left out

_saved = {}


def sort(company, names, text="", ask=True):
    """company = {"symbol", "name", "industry"}, names = the largest first. With ask=False, only the lists are used."""
    result = {name: _recognise(name) for name in names}
    is_maker = makes_medicines(company) or any(result.values())
    has_devices = any(DEVICES.search(name) for name in names)  # then "Cardiovascular" can mean heart valves, too
    if is_maker:
        for name in names:
            if has_devices and re.fullmatch(r"cardiovascular|cardiology", name.strip(), re.I):
                continue
            if not result[name] and not VAGUE.fullmatch(name.strip()):
                result[name] = next((area for pattern, area in FIELDS if pattern.search(name)), "")

    industry = company.get("industry") or ""
    main = Business_Categories.main_areas(industry)
    makes_chips = _makes_chips(company)
    if SUPPLIERS.search(industry) and main:
        usual = (next((area for pattern, area in CHIP_MAKERS if pattern.search(str(company["name"]))), "")
                 if makes_chips else main[0])
        for name in names:
            if not result[name] and not SOMETHING_ELSE.search(name):
                kind = next((area for pattern, area in CHIP_KINDS if pattern.search(name)), "") if makes_chips else ""
                result[name] = kind or usual
            elif not result[name] and re.search("software", name, re.I):
                result[name] = "Business software"

    listed = {name for name in names if result[name]}  # sorted without the AI
    kept = _load(company["symbol"])
    unknown = []
    for name in names:
        if not result[name] and name in kept:
            result[name] = kept[name]
        elif not result[name] and not (is_maker and VAGUE.fullmatch(name.strip())):
            unknown.append(name)
    if not unknown or not ask:
        return _check(result, listed, main), True
    unknown = unknown[:MOST_NAMES]
    choices = main if makes_chips else Business_Categories.CATEGORIES
    question = "Company: %s%s\n%s\nNames: %s" % (
        str(company["name"])[:100], " (%s)" % company["industry"][:80] if company.get("industry") else "",
        text, "; ".join(unknown))
    try:
        answer = Local_AI.ask(INSTRUCTIONS, question.strip(), {
            "type": "object", "required": unknown,
            "properties": {name: {"type": "string", "enum": choices + ["none"]} for name in unknown},
        }, max_words=60 + 12 * len(unknown))
    except Local_AI.AIError:
        return result, False
    found = {name: answer.get(name) if answer.get(name) in choices else "" for name in unknown}
    result.update(found)
    _save(company["symbol"], {**kept, **found})
    return _check(result, listed, main), True


def _check(result, listed, main):
    """If the AI left out the company's main business, it probably sorted by customers. Then its answers aren't used."""
    areas = set(filter(None, result.values()))
    if len(main) != 1 or not areas or any(area == main[0] or Business_Categories.are_similar(area, main[0]) for area in areas):
        return result
    return {name: area if name in listed or not area else main[0] for name, area in result.items()}


def in_plain_words(company, name):
    """"Embedded" of a chip maker -> "Chips built into other devices". Other names stay as they are."""
    if not _makes_chips(company):
        return name
    return next((plain for pattern, plain in CHIP_NAMES if pattern.fullmatch(name.strip())), name)


def _makes_chips(company):
    return bool(re.match(r"semiconductors?$", (company.get("industry") or "").strip(), re.I))


def makes_medicines(company):
    return bool(MEDICINE_MAKER.search(company.get("industry") or ""))


def _recognise(name):
    """The use of a medicine. "Prevnar family" and "Braftovi/Mektovi" are recognised by their first known word."""
    return next((_MEDICINE[word] for word in re.findall(r"[a-z0-9]+", name.lower()) if word in _MEDICINE), "")


def _load(symbol):
    if not _saved:
        try:
            with open(SAVED_FILE, encoding="utf-8") as file:
                _saved.update(json.load(file))
        except (OSError, ValueError, TypeError):
            pass  # the file is only a memory: without it, the AI is asked again
    entry = _saved.get(VERSION + symbol)
    return entry if isinstance(entry, dict) else {}


def _save(symbol, entry):
    _saved[VERSION + symbol] = entry
    try:
        with open(SAVED_FILE, "w", encoding="utf-8") as file:
            json.dump(dict(_saved), file, ensure_ascii=False)
    except OSError:
        pass
