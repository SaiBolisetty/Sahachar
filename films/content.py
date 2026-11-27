"""What the three Sahachar films show and say, in English and Telugu.

Every on-screen string is T(english, telugu). Every scene has `say`: the narration, one entry per spoken
segment. Things on screen that carry `at: n` appear when segment n starts, so the picture follows the voice.
A segment written as OWNER(...) is the shop owner's own voice note (a second voice, always Telugu).

Names and figures in the example conversations are samples, and are labelled so on screen.
"""


def T(en, te, hi=None) -> dict:
    """One thing in each language. Hindi is optional: a film rendered in Hindi needs it on every line."""
    return {"en": en, "te": te} if hi is None else {"en": en, "te": te, "hi": hi}


def OWNER(text: str, who: str = "man", hi: str | None = None) -> dict:
    """The owner's voice note: Telugu, or Hindi in a Hindi film when `hi` is given."""
    seg = {"voice": "owner", "who": who, "lang": "te", "text": text}
    if hi:
        seg["hi"] = hi
    return seg


# chosen by ear on 2026-11-11 from audition samples (films/audition.py); 0.8 is more expressive than the default
NARRATOR = {"speaker": "ritu", "pace": 1.0, "temperature": 0.8}
OWNER_VOICE = {"speaker": "shubh", "pace": 1.0, "temperature": 0.8}
OWNER_VOICES = {"man": OWNER_VOICE, "woman": {"speaker": "ritu", "pace": 1.0, "temperature": 0.8}}

FOOT_BRIEF = T("Sahachar · Team briefing", "సహచర · టీమ్ బ్రీఫింగ్")
FOOT_ROAD = T("Sahachar · Vision & roadmap", "సహచర · విజన్ & రోడ్‌మ్యాప్")
DRAFT = T("Draft · for discussion", "డ్రాఫ్ట్ · చర్చ కోసం")
TAGLINE = T("The one who walks with you.", "మీతో పాటు నడిచే తోడు.")

PHASES = [
    {"name": T("Prepare", "సిద్ధం"), "when": T("Month 0–1", "నెల 0–1")},
    {"name": T("Pilot", "పైలట్"), "when": T("Months 1–3", "నెలలు 1–3")},
    {"name": T("Prove & partner", "నిరూపణ & భాగస్వాములు"), "when": T("Months 3–4", "నెలలు 3–4")},
    {"name": T("Launch", "లాంచ్"), "when": T("Months 4–7", "నెలలు 4–7")},
    {"name": T("Traction", "ట్రాక్షన్"), "when": T("Months 7–12", "నెలలు 7–12")},
    {"name": T("Expand", "విస్తరణ"), "when": T("Year 2", "2వ సంవత్సరం")},
]

# ---------------------------------------------------------------- film 1: the briefing

BRIEFING = {
    "id": "briefing",
    "title": T("What is Sahachar? Team briefing", "సహచర అంటే ఏమిటి? టీమ్ బ్రీఫింగ్"),
    "format": "landscape",
    "foot": FOOT_BRIEF,
    "scenes": [
        {
            "kind": "title",
            "kicker": T("Team briefing", "టీమ్ బ్రీఫింగ్"),
            "title": T("What is Sahachar?", "సహచర అంటే ఏమిటి?"),
            "sub": T("A companion for owner-run businesses in India",
                     "భారతదేశంలో యజమానులే నడిపే వ్యాపారాలకు ఒక తోడు"),
            "say": [T("This is Sahachar. In two minutes: what it is, who it is for, and where we take it next.",
                      "ఇది సహచర. రెండు నిమిషాల్లో, ఇది ఏమిటి, ఎవరి కోసం, ఇక ముందు ఎటు తీసుకెళ్తాం అన్నది చూద్దాం.")],
        },
        {
            "kind": "statement", "num": 1,
            "kicker": T("The problem", "సమస్య"),
            "title": T("Crores of businesses run on one person's memory",
                       "కోట్ల వ్యాపారాలు ఒక్కరి జ్ఞాపకం మీదే నడుస్తున్నాయి"),
            "chips": [
                {"text": T("Orders lost in WhatsApp chats", "WhatsApp చాట్లలో కలిసిపోయే ఆర్డర్లు"), "at": 1},
                {"text": T("Dues kept in the head", "తలలోనే ఉండే బాకీలు"), "at": 1},
                {"text": T("A notebook nobody else can read", "ఇంకెవరికీ అర్థం కాని నోటు పుస్తకం"), "at": 2},
                {"text": T("Counting late into the night", "రాత్రి పొద్దుపోయే దాకా లెక్కలు"), "at": 2},
            ],
            "say": [
                T("India has over six crore small businesses, and most are run by the owner, from memory.",
                  "భారతదేశంలో ఆరు కోట్లకు పైగా చిన్న వ్యాపారాలు ఉన్నాయి. చాలా వరకు యజమాని జ్ఞాపకం మీదే నడుస్తున్నాయి."),
                T("Orders sit in WhatsApp chats. Who owes what lives in the owner's head.",
                  "ఆర్డర్లు WhatsApp చాట్లలో ఉంటాయి. ఎవరు ఎంత బాకీ అన్నది యజమాని తలలోనే ఉంటుంది."),
                T("And every night, the counting starts again.",
                  "ప్రతి రాత్రీ, మళ్ళీ లెక్కలు మొదలు."),
            ],
        },
        {
            "kind": "pair", "num": 2,
            "kicker": T("The insight", "మేము గమనించింది"),
            "title": T("Owners already talk. They won't fill forms.",
                       "యజమానులు ఇప్పటికే మాట్లాడుతున్నారు. ఫారాలు నింపరు."),
            "cards": [
                {"tone": "bad", "icon": "form", "at": 1,
                 "h": T("Forms and apps", "ఫారాలు, యాప్‌లు"),
                 "p": T("Tried, then dropped", "కొన్ని రోజులకే వదిలేస్తారు")},
                {"tone": "good", "icon": "voice", "at": 0,
                 "h": T("Voice notes, in their own language", "సొంత భాషలో వాయిస్ నోట్లు"),
                 "p": T("Sent all day, every day", "రోజంతా, ప్రతి రోజూ పంపుతారు")},
            ],
            "say": [
                T("Here is what we learned: owners already talk all day, in voice notes, in their own language.",
                  "మేము నేర్చుకున్నది ఇది: యజమానులు రోజంతా మాట్లాడుతూనే ఉంటారు, వాయిస్ నోట్లలో, తమ సొంత భాషలో."),
                T("They will not fill forms. So the software has to listen.",
                  "వాళ్ళు ఫారాలు నింపరు. అందుకే సాఫ్ట్‌వేర్ వినాలి."),
            ],
        },
        {
            "kind": "product", "num": 3,
            "kicker": T("The product", "ప్రోడక్ట్"),
            "title": T("Sahachar: just say it, and it keeps track",
                       "సహచర: మీరు చెప్పండి, అది గుర్తుంచుకుంటుంది"),
            "sub": T("Speak in Telugu, Hindi or English.", "తెలుగు, హిందీ లేదా ఇంగ్లీష్‌లో మాట్లాడండి."),
            "sub_at": 1,
            "chips": [
                {"text": T("Orders", "ఆర్డర్లు"), "at": 2}, {"text": T("Money", "డబ్బులు"), "at": 2},
                {"text": T("Customers", "కస్టమర్లు"), "at": 2}, {"text": T("Stock", "స్టాక్"), "at": 2},
                {"text": T("Reminders", "రిమైండర్లు"), "at": 2},
            ],
            "say": [
                T("Sahachar is a companion for the owner.", "సహచర, యజమానికి ఒక తోడు."),
                T("The owner simply speaks, in Telugu, Hindi or English.",
                  "యజమాని ఊరికే మాట్లాడితే చాలు, తెలుగులో, హిందీలో, లేదా ఇంగ్లీష్‌లో."),
                T("Sahachar keeps track of orders, money, customers, stock and reminders, and answers like a helper who knows the trade.",
                  "ఆర్డర్లు, డబ్బులు, కస్టమర్లు, స్టాక్, రిమైండర్లు అన్నీ సహచర గుర్తుంచుకుంటుంది. వ్యాపారం తెలిసిన సహాయకుడిలా జవాబిస్తుంది."),
            ],
        },
        {
            "kind": "chat", "num": 4,
            "kicker": T("A real conversation", "ఒక సంభాషణ"),
            "title": T("One voice note. Four things done.", "ఒక్క వాయిస్ నోట్. నాలుగు పనులు."),
            "sample": T("Sample names and figures", "నమూనా పేర్లు, అంకెలు"),
            "bubbles": [
                {"who": "owner", "at": 1, "voice": "0:06",
                 "text": "రవికి రెండు పెద్ద డబ్బాలు ఆవకాయ, రేపు ఇవ్వాలి. ఐదు వందలు అడ్వాన్స్ ఇచ్చాడు.",
                 "gloss": T("“Two big jars of avakaya for Ravi, due tomorrow. He paid 500 advance.”", "")},
                {"who": "bot", "at": 2,
                 "text": T("Saved: Ravi · Avakaya 500 g × 2 = ₹900\nAdvance ₹500 · ₹400 still due\nDelivery tomorrow. I'll remind you at 9 am.",
                           "సేవ్ చేశాను: రవి · ఆవకాయ 500 గ్రా × 2 = ₹900\nఅడ్వాన్స్ ₹500 · ఇంకా ₹400 రావాలి\nరేపు డెలివరీ. ఉదయం 9 కి గుర్తు చేస్తాను.")},
            ],
            "notes": [
                {"at": 2, "text": T("“Pedda dabba” means the 500 g jar: a word it learned from this owner",
                                    "‘పెద్ద డబ్బా’ అంటే 500 గ్రా జార్: ఈ యజమాని నుండి నేర్చుకున్న మాట")},
                {"at": 3, "text": T("Price and balance worked out by code, never guessed",
                                    "ధర, బాకీ లెక్క కోడ్ చేస్తుంది, ఊహించదు")},
                {"at": 3, "text": T("Tomorrow's reminder set on its own", "రేపటి రిమైండర్ తనంతట తానే పెట్టింది")},
            ],
            "say": [
                T("Here the owner sends one voice note, in Telugu.",
                  "ఇక్కడ యజమాని తెలుగులో ఒక్క వాయిస్ నోట్ పంపుతారు."),
                OWNER("రవికి రెండు పెద్ద డబ్బాలు ఆవకాయ, రేపు ఇవ్వాలి. ఐదు వందలు అడ్వాన్స్ ఇచ్చాడు."),
                T("Sahachar saves the order, and knows that a big jar means the five hundred gram jar.",
                  "సహచర ఆర్డర్ సేవ్ చేస్తుంది. పెద్ద డబ్బా అంటే ఐదు వందల గ్రాముల జార్ అని దానికి తెలుసు."),
                T("Code works out the price and the balance, and a reminder is set for tomorrow.",
                  "ధర, బాకీ లెక్కలు కోడ్ వేస్తుంది. రేపటికి రిమైండర్ కూడా పెడుతుంది."),
                T("The owner did not type a single word.", "యజమాని ఒక్క అక్షరం కూడా టైప్ చేయలేదు."),
            ],
        },
        {
            "kind": "flow", "num": 5,
            "kicker": T("How it works", "ఇది ఎలా పనిచేస్తుంది"),
            "title": T("AI proposes, code decides", "AI సూచిస్తుంది, కోడ్ నిర్ణయిస్తుంది"),
            "steps": [
                {"at": 1, "h": T("Listen", "వింటుంది"), "p": T("Speech in Indian languages", "భారతీయ భాషల్లో మాట")},
                {"at": 1, "h": T("Understand", "అర్థం చేసుకుంటుంది"), "p": T("The AI proposes what to save", "ఏం సేవ్ చేయాలో AI సూచిస్తుంది")},
                {"at": 2, "h": T("Check", "సరిచూస్తుంది"), "p": T("Code checks prices, sums and stock", "ధరలు, లెక్కలు, స్టాక్ కోడ్ సరిచూస్తుంది")},
                {"at": 3, "h": T("Remember", "గుర్తుంచుకుంటుంది"), "p": T("Business, customers, words, money", "వ్యాపారం, కస్టమర్లు, మాటలు, డబ్బులు")},
                {"at": 3, "h": T("Act", "చేస్తుంది"), "p": T("Reply, reminder, bill or list to share", "జవాబు, రిమైండర్, బిల్లు, షేర్ చేసే లిస్ట్")},
            ],
            "banner": {"at": 4, "text": T("Money and stock are always worked out in code. Never guessed.",
                                          "డబ్బు, స్టాక్ లెక్కలు ఎప్పుడూ కోడ్‌లోనే. ఊహించడం ఉండదు.")},
            "say": [
                T("Under the hood, one rule: AI proposes, code decides.",
                  "లోపల ఒకే ఒక్క నియమం: AI సూచిస్తుంది, కోడ్ నిర్ణయిస్తుంది."),
                T("Sahachar listens in Indian languages, and the AI proposes what to save.",
                  "సహచర భారతీయ భాషల్లో వింటుంది, ఏం సేవ్ చేయాలో AI సూచిస్తుంది."),
                T("Then plain code checks it: the product, the price, the sums and the stock.",
                  "తర్వాత మామూలు కోడ్ సరిచూస్తుంది: ప్రోడక్ట్, ధర, లెక్కలు, స్టాక్."),
                T("Only then is it remembered, and the owner gets a reply, a reminder, or a bill to share.",
                  "అప్పుడే అది గుర్తుంచుకుంటుంది. యజమానికి జవాబు, రిమైండర్, లేదా షేర్ చేయడానికి బిల్లు వస్తుంది."),
                T("Money and stock are never guessed.", "డబ్బు, స్టాక్ విషయంలో ఊహలు ఉండవు."),
            ],
        },
        {
            "kind": "grid", "num": 6,
            "kicker": T("Capabilities", "ఏమేం చేస్తుంది"),
            "title": T("Built today, in the pilot version", "ఇప్పటి పైలట్ వెర్షన్‌లో ఉన్నవి"),
            "items": [
                {"at": 1, "h": T("Orders & stages", "ఆర్డర్లు, దశలు"), "p": T("Received, paid, packed, delivered", "వచ్చింది, డబ్బు, ప్యాక్, డెలివరీ")},
                {"at": 1, "h": T("Money & dues", "డబ్బులు, బాకీలు"), "p": T("Who owes what, with corrections and undo", "ఎవరు ఎంత, సవరణలు, అన్డు")},
                {"at": 2, "h": T("Customers", "కస్టమర్లు"), "p": T("Every person remembered", "ప్రతి ఒక్కరూ గుర్తుంటారు")},
                {"at": 2, "h": T("Stock & planning", "స్టాక్, ప్లానింగ్"), "p": T("What to make, how long it lasts", "ఏం తయారు చేయాలి, ఎన్ని రోజులు సరిపోతుంది")},
                {"at": 2, "h": T("Reminders", "రిమైండర్లు"), "p": T("They move when the numbers change", "అంకెలు మారితే అవీ మారతాయి")},
                {"at": 3, "h": T("Bills & price lists", "బిల్లులు, ధరల లిస్ట్"), "p": T("Links to share on WhatsApp", "WhatsApp లో షేర్ చేసే లింకులు")},
                {"at": 3, "h": T("Morning brief", "ఉదయం బ్రీఫ్"), "p": T("The day, in one message", "రోజంతా, ఒక్క మెసేజ్‌లో")},
                {"at": 3, "h": T("Photos & forwards", "ఫోటోలు, ఫార్వర్డ్‌లు"), "p": T("Read, then saved only on the owner's yes", "యజమాని ఒప్పుకున్నాకే సేవ్")},
            ],
            "note": {"at": 3, "text": T("The WhatsApp channel is built; going live needs Meta's approval.",
                                        "WhatsApp ఛానల్ సిద్ధంగా ఉంది; లైవ్ కావాలంటే Meta అనుమతి కావాలి.")},
            "say": [
                T("What is built today, in the pilot version:", "ఇప్పుడు పైలట్ వెర్షన్‌లో ఉన్నవి ఇవి:"),
                T("orders and their stages; money and dues, with corrections and undo;",
                  "ఆర్డర్లు, వాటి దశలు; డబ్బులు, బాకీలు, సవరణలు, అన్డు;"),
                T("customers, stock, and reminders that move when the numbers change;",
                  "కస్టమర్లు, స్టాక్; అంకెలు మారితే అవే మారే రిమైండర్లు;"),
                T("bills and price lists to share, a morning brief, and photos that are saved only when the owner says yes.",
                  "షేర్ చేసే బిల్లులు, ధరల లిస్ట్‌లు, ఉదయం బ్రీఫ్, యజమాని ఒప్పుకున్నాకే సేవ్ అయ్యే ఫోటోలు."),
            ],
        },
        {
            "kind": "pills", "num": 7,
            "kicker": T("Who it serves", "ఎవరి కోసం"),
            "title": T("Any business the owner runs", "యజమాని నడిపే ఏ వ్యాపారానికైనా"),
            "pills": [
                {"at": 1, "text": T("Pickles & sweets", "పచ్చళ్ళు, స్వీట్లు")},
                {"at": 1, "text": T("Kirana shops", "కిరాణా షాపులు")},
                {"at": 1, "text": T("Tailors", "టైలర్లు")},
                {"at": 1, "text": T("Hostels", "హాస్టళ్ళు")},
                {"at": 1, "text": T("Tiffin centres", "టిఫిన్ సెంటర్లు")},
                {"at": 1, "text": T("Tuition classes", "ట్యూషన్లు")},
                {"at": 1, "text": T("Traders", "హోల్‌సేల్ వ్యాపారులు")},
            ],
            "line": {"at": 2, "text": T("If the owner runs it, Sahachar walks with them.",
                                        "యజమాని నడిపే ప్రతి వ్యాపారంతో, సహచర తోడుగా నడుస్తుంది.")},
            "say": [
                T("Sahachar is not tied to one trade.", "సహచర ఒక్క వ్యాపారానికే పరిమితం కాదు."),
                T("Pickle and sweet makers, kirana shops, tailors, hostels, tiffin centres, tuition classes and traders.",
                  "పచ్చళ్ళు, స్వీట్లు చేసేవాళ్ళు, కిరాణా షాపులు, టైలర్లు, హాస్టళ్ళు, టిఫిన్ సెంటర్లు, ట్యూషన్లు, హోల్‌సేల్ వ్యాపారులు."),
                T("If the owner runs it, Sahachar can walk with them.",
                  "యజమాని నడిపే ప్రతి వ్యాపారంతో, సహచర తోడుగా నడుస్తుంది."),
            ],
        },
        {
            "kind": "compare", "num": 8,
            "kicker": T("Before and after", "ఇంతకుముందు, ఇప్పుడు"),
            "title": T("From one memory to one companion", "ఒక్కరి జ్ఞాపకం నుండి ఒక తోడు వరకు"),
            "before": {"label": T("Before", "ఇంతకుముందు"), "at": 0, "items": [
                T("Orders scattered across chats", "చాట్లలో చెల్లాచెదురుగా ఆర్డర్లు"),
                T("Dues forgotten, or remembered late", "మరచిపోయే బాకీలు"),
                T("Stock counted by hand at night", "రాత్రి చేత్తో స్టాక్ లెక్క"),
                T("Everything rests on one memory", "అంతా ఒక్కరి జ్ఞాపకం మీదే")]},
            "after": {"label": T("With Sahachar", "సహచరతో"), "at": 1, "items": [
                T("One voice note, everything recorded", "ఒక్క వాయిస్ నోట్, అంతా రికార్డ్"),
                T("Dues reminded on time", "బాకీలు సమయానికి గుర్తు"),
                T("Stock and what to make, worked out", "స్టాక్, ఏం చేయాలి, లెక్క సిద్ధం"),
                T("A morning brief before the shop opens", "షాపు తెరిచే ముందే ఉదయం బ్రీఫ్")]},
            "say": [
                T("Before: orders scattered across chats, dues forgotten, and stock counted by hand.",
                  "ఇంతకుముందు: చాట్లలో చెల్లాచెదురుగా ఆర్డర్లు, మరచిపోయిన బాకీలు, చేత్తో స్టాక్ లెక్కలు."),
                T("With Sahachar: one voice note, and everything is recorded. Dues are reminded on time, and a brief arrives before the shop opens.",
                  "సహచరతో: ఒక్క వాయిస్ నోట్ చాలు, అంతా రికార్డ్ అవుతుంది. బాకీలు సమయానికి గుర్తు వస్తాయి, షాపు తెరిచే ముందే బ్రీఫ్ వస్తుంది."),
            ],
        },
        {
            "kind": "timeline", "num": 9, "stamp": DRAFT,
            "kicker": T("Roadmap", "రోడ్‌మ్యాప్"),
            "title": T("Where we go next", "ఇక ముందు"),
            "phases": PHASES,
            "phase_at": [1, 1, 1, 1, 1, 1],
            "spans": [
                {"text": T("Prove it in Telugu · year 1", "తెలుగులో నిరూపణ · 1వ సంవత్సరం"), "from": 0, "to": 4, "at": 1},
                {"text": T("India · year 2", "భారతదేశమంతా"), "from": 5, "to": 5, "at": 1},
            ],
            "line": {"at": 2, "text": T("The full plan is in the Vision & roadmap film.",
                                        "పూర్తి ప్లాన్ విజన్ & రోడ్‌మ్యాప్ వీడియోలో ఉంది.")},
            "say": [
                T("Next, a careful path.", "తర్వాత, జాగ్రత్తగా ఒక్కో అడుగు."),
                T("Prepare, then a pilot with twenty five shops in one town, prove it, find partners, launch, build traction, and expand language by language.",
                  "సిద్ధం చేసుకోవడం, ఒకే ఊరిలో ఇరవై ఐదు షాపులతో పైలట్, నిరూపించడం, భాగస్వాములు, లాంచ్, ట్రాక్షన్, ఆ తర్వాత ఒక్కో భాషగా విస్తరణ."),
                T("The full roadmap has its own film.", "పూర్తి రోడ్‌మ్యాప్ వేరే వీడియోలో ఉంది."),
            ],
        },
        {
            "kind": "points", "num": 10,
            "kicker": T("In short", "క్లుప్తంగా"),
            "title": T("Three things to remember", "గుర్తుంచుకోవాల్సినవి మూడు"),
            "points": [
                {"at": 1, "h": T("It speaks the owner's language", "యజమాని భాషలో మాట్లాడుతుంది"),
                 "p": T("Voice first, Telugu first, never a form", "ముందు మాట, ముందు తెలుగు, ఫారాలు ఉండవు")},
                {"at": 2, "h": T("Numbers you can trust", "నమ్మదగిన అంకెలు"),
                 "p": T("AI proposes, code decides", "AI సూచిస్తుంది, కోడ్ నిర్ణయిస్తుంది")},
                {"at": 3, "h": T("Built to grow", "ఎదగడానికే తయారైంది"),
                 "p": T("Any owner-run business, any Indian language", "యజమాని నడిపే ఏ వ్యాపారానికైనా, ఏ భారతీయ భాషకైనా")},
            ],
            "say": [
                T("Three things to remember.", "గుర్తుంచుకోవాల్సినవి మూడు."),
                T("It speaks the owner's language.", "ఇది యజమాని భాషలో మాట్లాడుతుంది."),
                T("Its numbers can be trusted, because code decides.", "కోడ్ నిర్ణయిస్తుంది కాబట్టి, దీని అంకెలు నమ్మొచ్చు."),
                T("And it is built to grow: to any owner-run business, in any Indian language.",
                  "ఇది ఎదగడానికే తయారైంది: యజమాని నడిపే ఏ వ్యాపారానికైనా, ఏ భారతీయ భాషకైనా."),
            ],
        },
        {
            "kind": "close",
            "line": TAGLINE,
            "sub": T("Team briefing · November 2026", "టీమ్ బ్రీఫింగ్ · నవంబర్ 2026"),
            "say": [T("Sahachar. The one who walks with you.", "సహచర. మీతో పాటు నడిచే తోడు.")],
        },
    ],
}

# ---------------------------------------------------------------- film 2: vision and roadmap


def phase(i, goal, work, gate, say, note=None):
    s = {"kind": "phase", "num": i + 3, "stamp": DRAFT, "phase": i, "phases": PHASES,
         "kicker": T(f"Phase {i + 1} of 6", f"దశ {i + 1} / 6"),
         "goal": goal, "work": work, "gate": gate, "say": say}
    if note:
        s["note"] = note
    return s


ROADMAP = {
    "id": "roadmap",
    "title": T("Sahachar: vision and roadmap (draft)", "సహచర: విజన్, రోడ్‌మ్యాప్ (డ్రాఫ్ట్)"),
    "format": "landscape",
    "foot": FOOT_ROAD,
    "stamp": DRAFT,
    "scenes": [
        {
            "kind": "title",
            "kicker": T("Vision & roadmap", "విజన్ & రోడ్‌మ్యాప్"),
            "title": T("Sahachar: the road ahead", "సహచర: ముందున్న దారి"),
            "sub": DRAFT,
            "say": [T("Sahachar, the road ahead. This is a draft plan, for the team to discuss.",
                      "సహచర, ముందున్న దారి. ఇది టీమ్ చర్చించడానికి ఒక డ్రాఫ్ట్ ప్లాన్.")],
        },
        {
            "kind": "statement", "num": 1, "dark": True, "stamp": DRAFT,
            "kicker": T("The vision", "మా విజన్"),
            "title": T("Every owner-run business in India, with a companion that speaks its language.",
                       "భారతదేశంలో యజమాని నడిపే ప్రతి వ్యాపారానికి, వాళ్ళ భాష మాట్లాడే ఒక తోడు."),
            "say": [T("Our vision: every owner-run business in India, with a companion that speaks its language.",
                      "మా విజన్: భారతదేశంలో యజమాని నడిపే ప్రతి వ్యాపారానికి, వాళ్ళ భాష మాట్లాడే ఒక తోడు.")],
        },
        {
            "kind": "statement", "num": 2, "stamp": DRAFT,
            "kicker": T("The approach", "మా పద్ధతి"),
            "title": T("Prove it small, then grow.", "ముందు చిన్నగా నిరూపించు, తర్వాత పెంచు."),
            "sub": T("Six phases. Each ends with a gate: we move on only when the numbers say so.",
                     "ఆరు దశలు. ప్రతి దశ చివర ఒక గేట్: అంకెలు ఒప్పుకుంటేనే ముందుకు."),
            "sub_at": 1,
            "say": [
                T("The approach: prove it small, then grow.", "మా పద్ధతి: ముందు చిన్నగా నిరూపించడం, తర్వాత పెంచడం."),
                T("Six phases. Each one ends with a gate, and we move on only when the numbers say so.",
                  "ఆరు దశలు. ప్రతి దశ చివర ఒక గేట్ ఉంటుంది. అంకెలు ఒప్పుకుంటేనే ముందుకు వెళ్తాం."),
            ],
        },
        phase(0, T("Ready for real shops", "నిజమైన షాపులకు సిద్ధం"),
              [T("Finish the Telugu experience, end to end", "తెలుగు అనుభవం మొదటి నుండి చివరి దాకా పూర్తి"),
               T("Consent and privacy checked by a lawyer", "అనుమతి, ప్రైవసీ లాయర్ చేత సరిచూడటం"),
               T("Sign up 25 pilot shops in one town", "ఒకే ఊరిలో 25 పైలట్ షాపులు")],
              T("Core works in Telugu · 25 pilot shops signed", "తెలుగులో కోర్ పనిచేయాలి · 25 షాపులు ఒప్పుకోవాలి"),
              [T("Phase one: prepare, in the first month.", "మొదటి దశ: సిద్ధం, మొదటి నెలలో."),
               T("Finish the Telugu experience, have consent and privacy checked by a lawyer, and sign up twenty five pilot shops in one town.",
                 "తెలుగు అనుభవం పూర్తి చేయడం, అనుమతి, ప్రైవసీ లాయర్ చేత సరిచూడటం, ఒకే ఊరిలో ఇరవై ఐదు పైలట్ షాపులను చేర్చుకోవడం."),
               T("The gate: the core works in Telugu, and twenty five shops have signed.",
                 "గేట్: తెలుగులో కోర్ పనిచేయాలి, ఇరవై ఐదు షాపులు ఒప్పుకోవాలి.")]),
        phase(1, T("Learn from real owners", "నిజమైన యజమానుల నుండి నేర్చుకోవడం"),
              [T("Visit shops weekly; watch how they really use it", "ప్రతి వారం షాపులకు వెళ్ళి వాడకం చూడటం"),
               T("Fix what confuses them, every week", "ఇబ్బంది పెట్టేది ప్రతి వారం సరిచేయడం"),
               T("Measure use, trust and willingness to pay", "వాడకం, నమ్మకం, డబ్బు కట్టే ఇష్టం కొలవడం")],
              T("6 in 10 shops still using it weekly after 8 weeks · 1 in 3 willing to pay",
                "8 వారాల తర్వాత 10 లో 6 షాపులు ప్రతి వారం వాడాలి · 3 లో 1 డబ్బు కట్టడానికి సిద్ధం"),
              [T("Phase two: the pilot, months one to three.", "రెండో దశ: పైలట్, ఒకటి నుండి మూడో నెల వరకు."),
               T("Visit the shops every week, see how owners really use it, and fix what confuses them.",
                 "ప్రతి వారం షాపులకు వెళ్ళి, యజమానులు నిజంగా ఎలా వాడుతున్నారో చూసి, ఇబ్బంది పెట్టేది సరిచేస్తాం."),
               T("The gate: after eight weeks, six in ten shops still use it every week, and one in three is willing to pay.",
                 "గేట్: ఎనిమిది వారాల తర్వాత కూడా పదిలో ఆరు షాపులు ప్రతి వారం వాడాలి, మూడిట్లో ఒకరు డబ్బు కట్టడానికి సిద్ధంగా ఉండాలి.")]),
        phase(2, T("Turn the pilot into proof", "పైలట్‌ను రుజువుగా మార్చడం"),
              [T("Test pricing with the pilot shops", "పైలట్ షాపులతో ధర పరీక్షించడం"),
               T("Approach partners such as Google for Startups and Sarvam AI", "Google for Startups, Sarvam AI లాంటి భాగస్వాములను సంప్రదించడం"),
               T("Raise a pre-seed round on the pilot's results", "పైలట్ ఫలితాలతో ప్రీ-సీడ్ నిధులు")],
              T("Pricing tested · pre-seed round closed", "ధర పరీక్ష పూర్తి · ప్రీ-సీడ్ రౌండ్ పూర్తి"),
              [T("Phase three: prove and partner, months three to four.", "మూడో దశ: నిరూపణ, భాగస్వాములు, మూడు నుండి నాలుగో నెల."),
               T("Test pricing, approach partners such as Google for Startups and Sarvam AI, and raise a pre-seed round on the pilot's results.",
                 "ధర పరీక్షిస్తాం, Google for Startups, Sarvam AI లాంటి భాగస్వాములను సంప్రదిస్తాం, పైలట్ ఫలితాలతో ప్రీ-సీడ్ నిధులు సేకరిస్తాం."),
               T("The gate: pricing tested, and the pre-seed round closed.", "గేట్: ధర పరీక్ష పూర్తి, ప్రీ-సీడ్ రౌండ్ పూర్తి.")],
              note=T("Partners named here are ones to approach, not existing partnerships.",
                     "ఇక్కడ చెప్పినవి సంప్రదించాల్సిన భాగస్వాములు, ఇప్పటికే ఉన్న ఒప్పందాలు కావు.")),
        phase(3, T("Open to the public in the Telugu states", "తెలుగు రాష్ట్రాల్లో అందరికీ"),
              [T("Launch in Andhra Pradesh and Telangana", "ఆంధ్రప్రదేశ్, తెలంగాణలో లాంచ్"),
               T("Owners invite owners: referrals first", "యజమానులే యజమానులను ఆహ్వానించడం"),
               T("Switch on paid plans", "పెయిడ్ ప్లాన్లు మొదలు")],
              T("Referral sign-ups steady · paying shops growing every month",
                "రెఫరల్ సైన్-అప్‌లు స్థిరంగా · డబ్బు కట్టే షాపులు ప్రతి నెలా పెరగాలి"),
              [T("Phase four: launch, months four to seven.", "నాలుగో దశ: లాంచ్, నాలుగు నుండి ఏడో నెల."),
               T("Open to the public in Andhra Pradesh and Telangana, grow through owners inviting owners, and switch on paid plans.",
                 "ఆంధ్రప్రదేశ్, తెలంగాణలో అందరికీ తెరుస్తాం, యజమానులే యజమానులను ఆహ్వానించేలా పెంచుతాం, పెయిడ్ ప్లాన్లు మొదలుపెడతాం."),
               T("The gate: steady referral sign-ups, and paying shops growing every month.",
                 "గేట్: రెఫరల్ సైన్-అప్‌లు స్థిరంగా ఉండాలి, డబ్బు కట్టే షాపులు ప్రతి నెలా పెరగాలి.")]),
        phase(4, T("Build a business that lasts", "నిలిచే వ్యాపారం నిర్మించడం"),
              [T("A small team for support and sales", "సపోర్ట్, సేల్స్ కోసం చిన్న టీమ్"),
               T("Owners coming back month after month", "యజమానులు నెల నెలా తిరిగి వచ్చేలా"),
               T("Raise a seed round on traction", "ట్రాక్షన్‌తో సీడ్ రౌండ్")],
              T("Seed round closed · healthy retention", "సీడ్ రౌండ్ పూర్తి · యజమానులు నిలిచి ఉండాలి"),
              [T("Phase five: traction, months seven to twelve.", "ఐదో దశ: ట్రాక్షన్, ఏడు నుండి పన్నెండో నెల."),
               T("Build a small support and sales team, keep owners coming back month after month, and raise a seed round.",
                 "సపోర్ట్, సేల్స్ కోసం చిన్న టీమ్, యజమానులు నెల నెలా తిరిగి వచ్చేలా చూడటం, సీడ్ రౌండ్ సేకరించడం."),
               T("The gate: the seed round closed, with healthy retention.", "గేట్: సీడ్ రౌండ్ పూర్తి, యజమానులు నిలిచి ఉండాలి.")]),
        phase(5, T("India, one language at a time", "ఒక్కో భాషగా భారతదేశమంతా"),
              [T("Hindi, Tamil, Kannada and more", "హిందీ, తమిళం, కన్నడ, ఇంకా"),
               T("Every new language runs its own small pilot first", "ప్రతి కొత్త భాషకు ముందు సొంత చిన్న పైలట్"),
               T("More trades, the same companion", "మరిన్ని వ్యాపారాలు, అదే తోడు")],
              T("Every new language passes its own pilot gate", "ప్రతి కొత్త భాష తన పైలట్ గేట్ దాటాలి"),
              [T("Phase six: expand, in year two.", "ఆరో దశ: విస్తరణ, రెండో సంవత్సరంలో."),
               T("Hindi, Tamil, Kannada and more, and every new language runs its own small pilot first.",
                 "హిందీ, తమిళం, కన్నడ, ఇంకా ఎన్నో. ప్రతి కొత్త భాషకు ముందు సొంత చిన్న పైలట్."),
               T("The same companion, for more of India.", "అదే తోడు, ఇంకా ఎక్కువ భారతదేశానికి.")]),
        {
            "kind": "timeline", "num": 9, "stamp": DRAFT,
            "kicker": T("The whole plan", "పూర్తి ప్లాన్"),
            "title": T("A year to prove it in Telugu. Then India.", "తెలుగులో నిరూపణకు ఒక సంవత్సరం. తర్వాత భారతదేశం."),
            "phases": PHASES,
            "phase_at": [0, 0, 0, 0, 0, 1],
            "spans": [
                {"text": T("Prove it in Telugu · year 1", "తెలుగులో నిరూపణ · 1వ సంవత్సరం"), "from": 0, "to": 4, "at": 0},
                {"text": T("India · year 2", "భారతదేశమంతా"), "from": 5, "to": 5, "at": 1},
            ],
            "say": [
                T("The whole plan, on one line: a year to prove it in Telugu,", "పూర్తి ప్లాన్ ఒకే గీతలో: తెలుగులో నిరూపించడానికి ఒక సంవత్సరం,"),
                T("then India.", "ఆ తర్వాత భారతదేశం."),
            ],
        },
        {
            "kind": "statement", "num": 10, "dark": True, "stamp": DRAFT,
            "kicker": T("The first step", "మొదటి అడుగు"),
            "title": T("Start the pilot: 25 shops, one town, 8 weeks.", "పైలట్ మొదలు: 25 షాపులు, ఒకే ఊరు, 8 వారాలు."),
            "sub": T("Agree the pilot's gate numbers first. They decide everything after.",
                     "ముందు పైలట్ గేట్ అంకెలు ఒప్పుకుందాం. తర్వాత అన్నీ వాటి మీదే."),
            "sub_at": 1,
            "say": [
                T("The first step: start the pilot. Twenty five shops, one town, eight weeks.",
                  "మొదటి అడుగు: పైలట్ మొదలుపెట్టడం. ఇరవై ఐదు షాపులు, ఒకే ఊరు, ఎనిమిది వారాలు."),
                T("Let us agree the pilot's gate numbers first, because they decide everything after.",
                  "ముందు పైలట్ గేట్ అంకెల మీద ఒప్పందానికి వద్దాం, ఎందుకంటే తర్వాత అన్నీ వాటి మీదే ఆధారపడతాయి."),
            ],
        },
        {
            "kind": "close",
            "line": TAGLINE,
            "sub": T("Vision & roadmap · draft for discussion · November 2026",
                     "విజన్ & రోడ్‌మ్యాప్ · చర్చ కోసం డ్రాఫ్ట్ · నవంబర్ 2026"),
            "say": [T("Sahachar. The one who walks with you.", "సహచర. మీతో పాటు నడిచే తోడు.")],
        },
    ],
}

# ---------------------------------------------------------------- film 3: the 30-second ad (vertical, for phones)

AD = {
    "id": "ad30",
    "title": T("Sahachar: 30-second ad", "సహచర: 30 సెకన్ల యాడ్"),
    "format": "portrait",
    "scenes": [
        {
            "kind": "lines",
            "lines": [
                {"at": 0, "text": T("Orders in WhatsApp.", "ఆర్డర్లు WhatsApp లో.")},
                {"at": 1, "text": T("Dues in your head.", "బాకీలు తలలో.")},
                {"at": 2, "text": T("Accounts in a notebook, somewhere.", "లెక్కలు ఎక్కడో నోటు పుస్తకంలో.")},
            ],
            "say": [
                T("Orders in WhatsApp.", "ఆర్డర్లు WhatsApp లో."),
                T("Dues in your head.", "బాకీలు తలలో."),
                T("Accounts in a notebook, somewhere.", "లెక్కలు ఎక్కడో నోటు పుస్తకంలో."),
            ],
        },
        {
            "kind": "chat",
            "title": T("Now, just say it.", "ఇక, ఊరికే చెప్పండి."),
            "sample": T("Sample conversation", "నమూనా సంభాషణ"),
            "bubbles": [
                {"who": "owner", "at": 1, "voice": "0:04",
                 "text": "సాయి నాకు ఐదు వందలు ఇవ్వాలి. రేపు గుర్తు చెయ్యి.",
                 "gloss": T("“Sai owes me 500. Remind me tomorrow.”", "")},
                {"who": "bot", "at": 2,
                 "text": T("Noted: Sai owes you ₹500.\nI'll remind you tomorrow at 10 am.",
                           "నోట్ చేశాను: సాయి మీకు ₹500 ఇవ్వాలి.\nరేపు ఉదయం 10 కి గుర్తు చేస్తాను.")},
            ],
            "say": [
                T("Now, just say it.", "ఇక, ఊరికే చెప్పండి."),
                OWNER("సాయి నాకు ఐదు వందలు ఇవ్వాలి. రేపు గుర్తు చెయ్యి."),
                T("Sahachar remembers it, and reminds you on time.", "సహచర గుర్తుంచుకుంటుంది. సమయానికి గుర్తు చేస్తుంది."),
            ],
        },
        {
            "kind": "stack",
            "title": T("It keeps track of", "ఇది గుర్తుంచుకుంటుంది"),
            "chips": [
                {"at": 0, "text": T("Orders", "ఆర్డర్లు")}, {"at": 0, "text": T("Dues", "బాకీలు")},
                {"at": 0, "text": T("Stock", "స్టాక్")}, {"at": 0, "text": T("Reminders", "రిమైండర్లు")},
            ],
            "line": {"at": 1, "text": T("In Telugu, Hindi and English", "తెలుగు, హిందీ, ఇంగ్లీష్‌లో")},
            "say": [
                T("Orders, dues, stock and reminders.", "ఆర్డర్లు, బాకీలు, స్టాక్, రిమైండర్లు."),
                T("In Telugu, Hindi and English.", "తెలుగు, హిందీ, ఇంగ్లీష్‌లో."),
            ],
        },
        {
            "kind": "close",
            "line": TAGLINE,
            "cta": T("Pilot starting soon", "పైలట్ త్వరలో"),
            "say": [T("Sahachar. The one who walks with you.", "సహచర. మీతో పాటు నడిచే తోడు.")],
        },
    ],
}

FILMS = {f["id"]: f for f in (BRIEFING, ROADMAP, AD)}

from content_more import MORE  # noqa: E402  (the second set: explainers and ads)
FILMS.update(MORE)


def pick(value, lang):
    """Resolve every T(...) inside a scene to one language."""
    if isinstance(value, dict):
        if set(value) in ({"en", "te"}, {"en", "te", "hi"}):
            if lang not in value:
                raise KeyError(f"no {lang} words for: {value['en']!r}")
            return value[lang]
        return {k: pick(v, lang) for k, v in value.items()}
    if isinstance(value, list):
        return [pick(v, lang) for v in value]
    return value
