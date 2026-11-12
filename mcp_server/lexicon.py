"""Trade words in English, Telugu and Hindi, so the same thing said in another language
still finds the saved node: "lemon pickle", "nimmakaya" and "nimbu ka achar" are one thing.

`fold` in util.py handles script and spelling; this file handles meaning. Each tuple in
GROUPS is one concept. The first word is its plain English name; after it come the Telugu
and Hindi words in Roman and native script, and the spellings owners actually type. Words
are matched after `fold`, so "Nimmakaya", "nimmakaia" and "నిమ్మకాయ" land on one concept.

A compound concept ("mango pickle") whose English name is made of other concepts (mango,
pickle) is known to be made of them, so "avakaya" also counts as mango and as pickle.
"""
from __future__ import annotations

from typing import Iterable

from .util import fold

GROUPS: tuple[tuple[str, ...], ...] = (
    # --- pickles and condiments -------------------------------------------------------------
    ("pickle", "achar", "achaar", "अचार", "pachadi", "పచ్చడి", "ooragaya", "oorgaya", "uragaya", "ఊరగాయ"),
    ("mango pickle", "avakaya", "avakai", "aavakaya", "ఆవకాయ", "mamidikaya pachadi", "mamidikaya ooragaya",
     "మామిడికాయ పచ్చడి", "aam ka achar", "aam achar", "आम का अचार", "mango achar"),
    ("lemon pickle", "nimmakaya pachadi", "nimmakaya ooragaya", "nimmakaya pickle", "నిమ్మకాయ పచ్చడి",
     "nimbu ka achar", "nimbu achar", "nimbu pickle", "नींबू का अचार", "lime pickle"),
    ("gongura pickle", "gongura pachadi", "gongura achar", "గోంగూర పచ్చడి", "ambadi ka achar", "ambadi achar",
     "अंबाडी का अचार", "sorrel pickle"),
    ("tomato pickle", "tomato pachadi", "tamata pachadi", "టమాటా పచ్చడి", "tamatar ka achar", "tamatar achar",
     "टमाटर का अचार"),
    ("ginger pickle", "allam pachadi", "allam pickle", "allam ooragaya", "అల్లం పచ్చడి", "adrak ka achar",
     "adrak achar", "अदरक का अचार"),
    ("garlic pickle", "vellulli pachadi", "vellulli pickle", "vellulli karam", "వెల్లుల్లి పచ్చడి",
     "lahsun ka achar", "lahsun achar", "लहसुन का अचार"),
    ("chilli pickle", "chili pickle", "mirapakaya pachadi", "mirchi pachadi", "మిరపకాయ పచ్చడి", "mirchi ka achar",
     "mirchi achar", "मिर्च का अचार"),
    ("mixed pickle", "mix pickle", "mixed achar", "mix achar", "मिक्स अचार", "mixed veg pickle"),
    ("chutney", "chatni", "चटनी", "చట్నీ", "pachadi"),
    ("podi", "పొడి", "karam podi", "karampodi", "chutney powder", "gunpowder", "gun powder", "idli podi"),
    ("masala", "మసాలా", "मसाला", "spices", "spice mix", "garam masala"),
    ("chilli powder", "karam", "kaaram", "కారం", "mirchi powder", "lal mirch", "lal mirch powder", "लाल मिर्च"),
    # --- vegetables, fruit and the kitchen basket ----------------------------------------------
    ("lemon", "lime", "nimmakaya", "nimmakai", "nimma", "నిమ్మకాయ", "నిమ్మ", "nimbu", "neembu", "नींबू", "निम्बू"),
    ("mango", "mamidikaya", "mamidi", "mamidipandu", "మామిడికాయ", "మామిడి", "మామిడిపండు", "aam", "आम"),
    ("gongura", "గోంగూర", "ambadi", "अंबाडी", "sorrel leaves", "sorrel"),
    ("tomato", "tamata", "tamato", "టమాటా", "టమోటా", "tamatar", "टमाटर"),
    ("onion", "ullipaya", "ulli", "ullipayalu", "ఉల్లిపాయ", "ఉల్లి", "pyaz", "pyaaz", "kanda", "प्याज़", "प्याज"),
    ("potato", "bangaladumpa", "bangala dumpa", "urlagadda", "బంగాళదుంప", "aloo", "alu", "आलू"),
    ("ginger", "allam", "అల్లం", "adrak", "adarak", "अदरक"),
    ("garlic", "vellulli", "velluli", "వెల్లుల్లి", "lahsun", "lehsun", "लहसुन"),
    ("chilli", "chili", "mirapakaya", "mirapakayalu", "mirchi", "మిరపకాయ", "మిర్చి", "मिर्च", "मिर्ची",
     "green chilli", "red chilli"),
    ("tamarind", "chintapandu", "chinta", "చింతపండు", "imli", "इमली"),
    ("coriander", "kothimeera", "kothimira", "కొత్తిమీర", "dhaniya", "dhania", "धनिया"),
    ("curry leaves", "karivepaku", "karivepaaku", "కరివేపాకు", "kadi patta", "kadhi patta", "कड़ी पत्ता"),
    ("coconut", "kobbari", "kobbarikaya", "కొబ్బరి", "కొబ్బరికాయ", "nariyal", "नारियल"),
    ("banana", "arati", "aratipandu", "arati pandu", "అరటి", "అరటిపండు", "kela", "केला"),
    ("groundnut", "peanut", "pallilu", "palli", "verusenaga", "పల్లీలు", "వేరుశనగ", "moongphali", "mungfali",
     "मूंगफली"),
    ("greens", "leafy vegetables", "aakukuralu", "aakukura", "aku kura", "ఆకుకూరలు", "ఆకుకూర", "saag", "साग"),
    ("spinach", "palakura", "palak", "పాలకూర", "पालक"),
    ("brinjal", "eggplant", "vankaya", "vankayalu", "వంకాయ", "baingan", "baigan", "बैंगन"),
    ("okra", "ladies finger", "bendakaya", "bendakayalu", "బెండకాయ", "bhindi", "भिंडी"),
    ("drumstick", "munakkaya", "mulakkada", "munaga", "మునగకాయ", "మునక్కాయ", "sahjan", "saijan", "सहजन"),
    ("carrot", "క్యారెట్", "gajar", "gaajar", "गाजर"),
    ("pumpkin", "gummadikaya", "gummadi", "గుమ్మడికాయ", "kaddu", "कद्दू"),
    ("cucumber", "dosakaya", "keera", "దోసకాయ", "కీర", "kheera", "खीरा"),
    ("cabbage", "kosu", "కోస", "patta gobi", "band gobi", "पत्ता गोभी"),
    ("cauliflower", "కాలీఫ్లవర్", "phool gobi", "gobi", "फूल गोभी", "गोभी"),
    ("apple", "యాపిల్", "seb", "सेब"),
    ("grapes", "draksha", "ద్రాక్ష", "angoor", "angur", "अंगूर"),
    ("orange", "kamala", "kamalapandu", "కమలా", "కమలాపండు", "santra", "narangi", "संतरा", "नारंगी"),
    ("guava", "jama", "jamakaya", "జామ", "జామకాయ", "amrood", "amrud", "अमरूद"),
    ("papaya", "boppayi", "boppai", "బొప్పాయి", "papita", "पपीता"),
    ("pomegranate", "danimma", "దానిమ్మ", "anar", "anaar", "अनार"),
    ("watermelon", "puchakaya", "puchchakaya", "పుచ్చకాయ", "tarbooz", "tarbuj", "तरबूज़", "तरबूज"),
    ("sapota", "chikoo", "chiku", "సపోటా", "चीकू"),
    ("vegetables", "veggies", "kuragayalu", "kooragayalu", "kuragaya", "కూరగాయలు", "sabzi", "sabji", "sabziyan",
     "सब्ज़ी", "सब्जी", "सब्ज़ियां"),
    ("fruits", "pandlu", "పండ్లు", "phal", "फल"),
    # --- staples ----------------------------------------------------------------------------
    ("rice", "biyyam", "biyam", "బియ్యం", "chawal", "chaval", "चावल", "annam", "అన్నం"),
    ("wheat", "godhuma", "godhumalu", "గోధుమ", "గోధుమలు", "gehu", "gehun", "gehoon", "गेहूं", "गेहूँ"),
    ("flour", "pindi", "పిండి", "atta", "aata", "आटा", "maida", "మైదా", "मैदा"),
    ("dal", "daal", "lentils", "pappu", "పప్పు", "दाल"),
    ("toor dal", "kandipappu", "kandi pappu", "కందిపప్పు", "arhar dal", "tuvar dal", "अरहर दाल", "तुअर दाल"),
    ("urad dal", "minapappu", "minapa pappu", "మినపప్పు", "udad dal", "उड़द दाल"),
    ("oil", "noone", "nune", "నూనె", "tel", "tail", "तेल"),
    ("ghee", "neyyi", "neyi", "నెయ్యి", "घी", "desi ghee"),
    ("milk", "paalu", "palu", "పాలు", "doodh", "dudh", "दूध"),
    ("curd", "yogurt", "yoghurt", "perugu", "పెరుగు", "dahi", "दही"),
    ("buttermilk", "majjiga", "మజ్జిగ", "chaas", "chhaas", "chhach", "छाछ"),
    ("butter", "venna", "వెన్న", "makhan", "makkhan", "मक्खन"),
    ("paneer", "పనీర్", "पनीर", "cottage cheese"),
    ("sugar", "panchadara", "chakkera", "పంచదార", "చక్కెర", "cheeni", "chini", "shakkar", "चीनी", "शक्कर"),
    ("jaggery", "bellam", "బెల్లం", "gur", "gud", "गुड़", "गुड"),
    ("salt", "uppu", "ఉప్పు", "namak", "नमक"),
    ("honey", "tene", "thene", "తేనె", "shahad", "शहद"),
    ("tea", "chai", "chaai", "చాయ్", "టీ", "चाय", "tea powder", "chai patti", "चाय पत्ती", "tea leaves"),
    ("coffee", "kaapi", "kafi", "కాఫీ", "कॉफ़ी", "कॉफी", "coffee powder"),
    ("water", "neellu", "nillu", "neeru", "నీళ్ళు", "నీళ్లు", "నీరు", "paani", "pani", "पानी"),
    ("juice", "జ్యూస్", "जूस", "sharbat", "sarbath", "शरबत"),
    ("cashew", "cashew nuts", "jeedipappu", "jidipappu", "జీడిపప్పు", "kaju", "काजू"),
    ("almond", "badam", "baadam", "బాదం", "बादाम"),
    ("dry fruits", "dryfruits", "nuts", "డ్రై ఫ్రూట్స్", "ड्राई फ्रूट्स", "meva", "मेवा"),
    ("cardamom", "elakulu", "yalakulu", "ఏలకులు", "elaichi", "ilaichi", "इलायची"),
    ("turmeric", "pasupu", "పసుపు", "haldi", "हल्दी"),
    ("cumin", "jeera", "jilakarra", "జీలకర్ర", "जीरा"),
    ("mustard", "avalu", "aavalu", "ఆవాలు", "sarson", "rai", "सरसों", "राई"),
    ("pepper", "black pepper", "miriyalu", "మిరియాలు", "kali mirch", "काली मिर्च"),
    # --- meat, eggs and fish ----------------------------------------------------------------
    ("egg", "guddu", "guddlu", "kodiguddu", "గుడ్డు", "గుడ్లు", "కోడిగుడ్డు", "anda", "ande", "अंडा", "अंडे"),
    ("chicken", "kodi", "కోడి", "murgi", "murga", "मुर्गी", "मुर्गा"),
    ("mutton", "meat", "mamsam", "మాంసం", "gosht", "gost", "bakra", "गोश्त", "बकरा"),
    ("fish", "chepa", "chepalu", "చేప", "చేపలు", "machli", "machhli", "मछली"),
    ("prawns", "prawn", "shrimp", "royyalu", "రొయ్యలు", "jhinga", "झींगा"),
    # --- cooked food and sweets -------------------------------------------------------------
    ("sweets", "sweet", "mithai", "mitai", "మిఠాయి", "मिठाई", "swetlu", "sweetlu", "స్వీట్లు", "teepi", "tipi",
     "తీపి"),
    ("laddu", "laddoo", "ladoo", "లడ్డు", "लड्डू"),
    ("jalebi", "jilebi", "జిలేబీ", "జలేబీ", "जलेबी"),
    ("kaju katli", "kaju barfi", "काजू कतली", "కాజు కట్లీ", "cashew barfi"),
    ("barfi", "burfi", "బర్ఫీ", "बर्फी"),
    ("halwa", "halva", "హల్వా", "हलवा"),
    ("payasam", "kheer", "పాయసం", "खीर", "paramannam", "పరమాన్నం"),
    ("biscuits", "biscuit", "cookies", "bisketlu", "బిస్కెట్లు", "biskut", "बिस्कुट"),
    ("snacks", "snack", "namkeen", "नमकीन", "chips", "చిప్స్", "चिप्स", "chirutindi", "చిరుతిండి", "mixture",
     "మిక్చర్"),
    ("murukulu", "murukku", "మురుకులు", "chakli", "chakali", "चकली", "jantikalu", "జంతికలు"),
    ("samosa", "సమోసా", "समोसा"),
    ("bajji", "బజ్జీ", "pakoda", "pakora", "पकोड़ा", "bonda", "బోండా", "bhajiya", "भजिया"),
    ("idli", "idly", "ఇడ్లీ", "इडली"),
    ("dosa", "dosai", "dose", "దోస", "డోసా", "डोसा"),
    ("vada", "vadai", "garelu", "gaarelu", "వడ", "గారెలు", "वड़ा", "वडा"),
    ("upma", "uppindi", "ఉప్మా", "ఉప్పిండి", "उपमा"),
    ("puri", "poori", "పూరీ", "पूरी"),
    ("chapati", "chapathi", "roti", "చపాతీ", "రొట్టె", "rotte", "चपाती", "रोटी", "phulka"),
    ("biryani", "biriyani", "బిర్యానీ", "बिरयानी"),
    ("pulihora", "tamarind rice", "పులిహోర", "puliyogare", "imli chawal"),
    ("pongal", "pongali", "పొంగల్", "పొంగలి", "पोंगल", "ven pongal"),
    ("sambar", "sambhar", "సాంబార్", "सांबर"),
    ("rasam", "chaaru", "charu", "రసం", "చారు", "रसम"),
    ("curry", "koora", "kura", "కూర", "sabzi", "sabji", "सब्ज़ी", "सब्जी", "gravy"),
    ("chicken curry", "kodi koora", "kodi kura", "kodi curry", "కోడి కూర", "murgi ki sabzi", "chicken masala"),
    ("mutton curry", "mamsam koora", "mamsam kura", "mutton kura", "మాంసం కూర", "gosht ki sabzi", "mutton masala"),
    ("egg curry", "guddu koora", "guddu kura", "guddu curry", "గుడ్డు కూర", "anda curry", "anda masala"),
    ("fish curry", "chepala pulusu", "chepa koora", "chepala kura", "చేపల పులుసు", "machli curry", "machli ka salan"),
    ("tiffin", "tiffins", "టిఫిన్", "nashta", "nasta", "नाश्ता", "breakfast"),
    ("meals", "meal", "bhojanam", "భోజనం", "khana", "खाना", "bhojan", "भोजन", "lunch", "thali", "थाली"),
    ("cake", "కేక్", "केक"),
    ("bread", "బ్రెడ్", "ब्रेड", "pav", "पाव", "double roti", "डबल रोटी"),
    ("ice cream", "icecream", "ఐస్ క్రీం", "आइसक्रीम"),
    # --- flowers and pooja ------------------------------------------------------------------
    ("flowers", "flower", "puvvulu", "poolu", "puvvu", "పువ్వులు", "పూలు", "phool", "phul", "फूल"),
    ("jasmine", "malle", "mallepoolu", "malli", "మల్లె", "మల్లెపూలు", "mogra", "मोगरा", "chameli", "चमेली"),
    ("marigold", "banthi", "banthi poolu", "బంతి", "బంతిపూలు", "genda", "गेंदा"),
    ("garland", "mala", "danda", "puvvula danda", "మాల", "దండ", "माला", "haar", "हार"),
    ("agarbatti", "incense", "incense sticks", "agarbathi", "అగరబత్తి", "अगरबत्ती", "dhoop", "धूप"),
    ("kumkum", "kunkuma", "కుంకుమ", "sindoor", "सिंदूर", "कुमकुम"),
    ("camphor", "karpooram", "karpuram", "కర్పూరం", "kapoor", "कपूर"),
    ("pooja items", "puja items", "pooja samagri", "puja samagri", "పూజా సామగ్రి", "पूजा सामग्री", "pooja saman"),
    # --- clothes and tailoring --------------------------------------------------------------
    ("saree", "sari", "cheera", "chira", "చీర", "साड़ी", "साडी"),
    ("blouse", "ravika", "ravike", "రవిక", "ब्लाउज़", "ब्लाउज", "choli", "चोली"),
    ("dress", "frock", "gown", "డ్రెస్", "ఫ్రాక్", "ड्रेस", "फ्रॉक"),
    ("shirt", "chokka", "చొక్కా", "షర్ట్", "शर्ट", "kameez", "कमीज़"),
    ("pant", "trouser", "trousers", "ప్యాంట్", "पैंट", "patloon", "पतलून"),
    ("kurta", "kurti", "కుర్తా", "कुर्ता", "कुर्ती"),
    ("cloth", "fabric", "gudda", "batta", "battalu", "గుడ్డ", "బట్ట", "బట్టలు", "kapda", "kapde", "कपड़ा", "कपड़े"),
    ("stitching", "stitch", "kuttu", "kutta", "కుట్టు", "silai", "सिलाई", "tailoring", "tailor", "darji", "दर्जी",
     "టైలర్"),
    ("measurement", "measurements", "kolata", "kolathalu", "కొలత", "కొలతలు", "naap", "nap", "नाप"),
    ("embroidery", "maggam", "maggam work", "మగ్గం", "kadhai", "कढ़ाई", "zari"),
    ("thread", "daaram", "daram", "దారం", "dhaga", "धागा"),
    ("needle", "soodi", "sudi", "సూది", "sui", "सुई"),
    ("button", "gundi", "gundilu", "గుండీ", "బటన్", "बटन"),
    ("zip", "zipper", "జిప్", "ज़िप"),
    ("ironing", "iron", "press", "pressing", "istri", "istree", "ఇస్త్రీ", "इस्त्री"),
    ("laundry", "washing", "dhulai", "धुलाई", "utikadam", "ఉతకడం"),
    # --- jewellery and beauty ---------------------------------------------------------------
    ("bangles", "bangle", "gajulu", "gaju", "గాజులు", "chudi", "choodi", "chudiyan", "चूड़ी", "चूड़ियां", "kangan",
     "कंगन"),
    ("gold", "bangaram", "బంగారం", "sona", "सोना", "swarnam", "స్వర్ణం"),
    ("silver", "vendi", "వెండి", "chandi", "chaandi", "चांदी", "चाँदी"),
    ("earrings", "earring", "kammalu", "కమ్మలు", "jhumka", "jhumke", "झुमका", "bali", "बाली", "dudulu", "దుద్దులు"),
    ("necklace", "chain", "haram", "హారం", "golusu", "గొలుసు", "haar", "हार", "चेन"),
    ("ring", "ungaram", "ఉంగరం", "anguthi", "angoothi", "अंगूठी"),
    ("haircut", "hair cut", "cutting", "hair cutting", "కటింగ్", "कटिंग", "baal katwana", "బాల్ కటింగ్"),
    ("shave", "shaving", "షేవింగ్", "शेविंग", "dadhi", "दाढ़ी", "gaddam", "గడ్డం"),
    ("facial", "ఫేషియల్", "फेशियल"),
    ("mehendi", "mehndi", "henna", "gorintaku", "gorinta", "గోరింటాకు", "मेहंदी", "मेहँदी", "మెహందీ"),
    ("soap", "sabbu", "సబ్బు", "sabun", "साबुन"),
    # --- packing ----------------------------------------------------------------------------
    ("jar", "seesa", "sisa", "సీసా", "jaadi", "జాడీ", "martaban", "मर्तबान", "barni", "बरनी"),
    ("box", "dabba", "dabbalu", "డబ్బా", "డబ్బాలు", "dibba", "dibbe", "डिब्बा", "डिब्बे", "petti", "pette", "పెట్టె"),
    ("packet", "pack", "pouch", "ప్యాకెట్", "ప్యాక్", "पैकेट"),
    ("bag", "sanchi", "సంచి", "thaili", "thaila", "थैली", "थैला", "cover", "covers", "కవర్"),
    ("bottle", "seesa", "సీసా", "botal", "bottal", "बोतल", "బాటిల్"),
    ("gas cylinder", "cylinder", "gas", "lpg", "గ్యాస్", "సిలిండర్", "गैस", "सिलेंडर", "गैस सिलेंडर"),
    # --- money and the shop -----------------------------------------------------------------
    ("rent", "adde", "addhe", "అద్దె", "kiraya", "kiraaya", "kirayi", "किराया", "bhada", "भाड़ा"),
    ("salary", "wages", "jeetham", "jeetam", "జీతం", "tankhwah", "tankha", "तनख्वाह", "pagar", "पगार", "vetanam",
     "వేతనం", "वेतन"),
    ("advance", "advance payment", "అడ్వాన్స్", "एडवांस", "peshgi", "पेशगी", "bayana", "बयाना"),
    ("balance", "baaki", "baki", "బాకీ", "बाकी", "pending", "udhaar", "udhar", "उधार"),
    ("loan", "appu", "అప్పు", "runam", "ఋణం", "karz", "karza", "कर्ज़", "कर्ज"),
    ("bill", "billu", "బిల్లు", "बिल", "invoice"),
    ("receipt", "raseedu", "rasidu", "రసీదు", "raseed", "rasid", "रसीद"),
    ("discount", "tagginpu", "తగ్గింపు", "chhoot", "chut", "छूट", "offer", "ఆఫర్", "ऑफर"),
    ("delivery", "home delivery", "డెలివరీ", "डिलीवरी", "courier", "కొరియర్", "कूरियर"),
    ("electricity", "current", "karentu", "కరెంట్", "bijli", "बिजली", "current bill", "power bill"),
    ("petrol", "fuel", "పెట్రోల్", "पेट्रोल", "diesel", "డీజిల్", "डीज़ल"),
    ("auto", "auto rickshaw", "rickshaw", "ఆటో", "रिक्शा"),
    ("repair", "repairs", "repairing", "రిపేర్", "marammat", "marammath", "मरम्मत", "service", "సర్వీస్", "सर्विस"),
    ("cleaning", "safai", "सफाई", "shubram", "శుభ్రం"),
    # --- rooms, mess, hostel ----------------------------------------------------------------
    ("room", "gadi", "గది", "kamra", "कमरा", "रूम", "రూమ్"),
    ("bed", "cot", "mancham", "మంచం", "palang", "पलंग", "bistar", "बिस्तर"),
    ("mess", "mess food", "మెస్", "मेस"),
    ("hostel", "హాస్టల్", "हॉस्टल", "paying guest", "lodge", "లాడ్జి", "लॉज"),
    # --- tuition and stationery -------------------------------------------------------------
    ("tuition", "tution", "ట్యూషన్", "ट्यूशन", "coaching", "కోచింగ్", "कोचिंग"),
    ("fees", "fee", "fiju", "ఫీజు", "ఫీస్", "फीस", "shulk", "शुल्क"),
    ("class", "క్లాస్", "क्लास", "kaksha", "कक्षा", "tharagathi", "taragati", "తరగతి"),
    ("book", "pustakam", "pusthakam", "pustakalu", "పుస్తకం", "పుస్తకాలు", "kitab", "kitaab", "किताब"),
    ("notebook", "note book", "నోట్ బుక్", "नोटबुक", "long book"),
    ("pen", "pennu", "పెన్ను", "పెన్", "kalam", "कलम", "पेन"),
    ("paper", "kagitam", "kagitham", "కాగితం", "kagaz", "कागज़", "कागज"),
    ("photocopy", "xerox", "zerox", "జిరాక్స్", "ज़ेरॉक्स", "ज़ेरोक्स"),
    ("printout", "print", "prints", "ప్రింట్", "प्रिंट"),
    ("photo", "photograph", "ఫోటో", "फोटो", "tasveer", "तस्वीर", "passport photo"),
    # --- phone, medicine ----------------------------------------------------------------------
    ("phone", "mobile", "mobile phone", "cell phone", "ఫోన్", "మొబైల్", "फ़ोन", "फोन", "मोबाइल"),
    ("recharge", "top up", "topup", "రీఛార్జ్", "రీచార్జ్", "रिचार्ज"),
    ("medicine", "mandu", "mandulu", "మందు", "మందులు", "dawa", "dawai", "दवा", "दवाई", "tablet", "tablets",
     "టాబ్లెట్", "टैबलेट"),
)

_EMPTY: frozenset[int] = frozenset()
_MAX_WORDS = 4

# Folded word or phrase -> the concepts it belongs to. A few words mean two things ("pachadi"
# is a pickle and a chutney, "seesa" a jar and a bottle) and belong to both.
_INDEX: dict[str, frozenset[int]] = {}
for _i, _group in enumerate(GROUPS):
    for _word in _group:
        _f = fold(_word)
        if _f:
            _INDEX[_f] = _INDEX.get(_f, _EMPTY) | {_i}


def _concepts(folded: str) -> frozenset[int]:
    """Concepts of one folded word or phrase, allowing an English or Telugu plural."""
    hit = _INDEX.get(folded)
    if hit:
        return hit
    for suffix in ("s", "es", "lu"):
        if folded.endswith(suffix) and len(folded) - len(suffix) >= 3:
            hit = _INDEX.get(folded[: -len(suffix)])
            if hit:
                return hit
    return _EMPTY


# A compound's parts, read off its English name when every word of it is a concept of its own:
# "mango pickle" is made of mango and pickle, so "avakaya" counts as both. A word is taken
# as a part only where it is written in that concept's group as it is, so "fish curry" is not
# made of fees although "fish" and "fees" fold alike.
_COMPOUNDS: dict[int, frozenset[int]] = {}
for _i, _group in enumerate(GROUPS):
    _words = _group[0].split()
    if len(_words) > 1:
        _parts = [frozenset(c for c in _concepts(fold(w)) if c != _i and w in GROUPS[c]) for w in _words]
        if all(_parts):
            _COMPOUNDS[_i] = frozenset().union(*_parts)


def _scan(tokens: list[str]) -> list[tuple[int, int, frozenset[int]]]:
    """(start, length, concepts) for each lexicon phrase in a folded token list, longest first,
    left to right, without overlap."""
    out = []
    i = 0
    while i < len(tokens):
        for n in range(min(_MAX_WORDS, len(tokens) - i), 0, -1):
            found = _concepts(" ".join(tokens[i : i + n]))
            if found:
                out.append((i, n, found))
                i += n
                break
        else:
            i += 1
    return out


def bag(text: str) -> tuple[frozenset[int], frozenset[str]]:
    """(concepts, other words) of a name or a mention.

    A compound carries its parts, so "mango pickle" and "avakaya" are both the mango pickle,
    mango and pickle. Words the lexicon does not know are kept as they are; words with digits
    are left out, because sizes are compared by the caller.
    """
    tokens = fold(text).split()
    concepts: set[int] = set()
    covered: set[int] = set()
    for start, n, found in _scan(tokens):
        concepts |= found
        for c in found:
            concepts |= _COMPOUNDS.get(c, _EMPTY)
        covered.update(range(start, start + n))
    words = {t for i, t in enumerate(tokens) if i not in covered and not any(ch.isdigit() for ch in t)}
    return frozenset(concepts), frozenset(words)


def same_thing(mention: str, name: str) -> bool:
    """Whether a mention means the same thing as a saved name, through the lexicon.

    True when they share a concept and either everything the mention says, words included,
    is in the name ("nimmakaya" for "Lemon pickle 500g"), or the name is within the mention
    and what the mention adds is only what a known compound of the shared thing would add
    ("lemon pickle" or "nimmakaya achar" for "Nimmakaya", but not "lemon rice"). Numbers are
    not looked at here; the caller keeps sizes apart.
    """
    m_concepts, m_words = bag(mention)
    if not m_concepts:
        return False
    n_concepts, n_words = bag(name)
    if not m_concepts & n_concepts:
        return False
    if m_concepts <= n_concepts:
        return m_words <= n_words
    if not n_concepts <= m_concepts:
        return False
    extra = m_concepts - n_concepts
    return any(extra <= parts | {c} for c, parts in _COMPOUNDS.items() if parts & n_concepts)


def synonyms(word: str) -> set[str]:
    """Every word of the concept(s) a word or short phrase belongs to, in all three languages
    and both scripts, itself included. Empty when the lexicon does not know it."""
    folded = fold(word)
    if not folded:
        return set()
    return {w for c in _concepts(folded) for w in GROUPS[c]}


def expand(words: Iterable[str]) -> set[str]:
    """The words themselves and every synonym of each, for widening a search."""
    out: set[str] = set()
    for w in words:
        if w and w.strip():
            out.add(w.strip())
            out |= synonyms(w)
    return out


def _within(part: list[str], whole: list[str]) -> bool:
    return any(whole[i : i + len(part)] == part for i in range(len(whole) - len(part) + 1))


def translations(name: str) -> list[str]:
    """The other-language names of a product whose name is about one thing: "Nimmakaya 500g"
    gives lemon, nimbu, नींबू...; "Nimmakaya pickle 500g" gives lemon pickle, nimbu ka achar...

    A name about two things ("Kodi biryani") gives nothing, since a word for one part alone
    would be a wrong name for the whole; so does a word that means two things ("Pachadi"). Words the
    name already contains are left out, as are two-letter words, which would light up in
    ordinary talk ("aam" folds to "am").
    """
    tokens = fold(name).split()
    spans = _scan(tokens)
    if len(spans) != 1 or len(spans[0][2]) != 1:
        return []
    (concept,) = spans[0][2]
    out: list[str] = []
    seen: set[str] = set()
    for word in GROUPS[concept]:
        f = fold(word)
        if not f or f in seen or len(f.replace(" ", "")) < 3 or _within(f.split(), tokens):
            continue
        seen.add(f)
        out.append(word)
    return out
