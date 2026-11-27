"""The second set of Sahachar films: three 1-minute explainers (16:9) and seven ads (9:16).

Same rules as content.py: every string is T(english, telugu); `say` lists the spoken segments; `at: n` shows a
thing when segment n starts. Owner lines are Telugu in both versions (the English version shows a gloss).
Kept true to the product: Sahachar talks only to the owner, so anything for a customer is a message it writes
for the owner to forward; it never messages customers itself. Names and figures are samples.
"""
from content import OWNER, T, TAGLINE

SAMPLE = T("Sample names and figures", "నమూనా పేర్లు, అంకెలు")
SAMPLE_AD = T("Sample conversation", "నమూనా సంభాషణ", "नमूना बातचीत")
HOURS = [T("7 AM", "ఉ. 7"), T("10 AM", "ఉ. 10"), T("1 PM", "మ. 1"), T("4 PM", "సా. 4"), T("7 PM", "రా. 7"), T("10 PM", "రా. 10")]


def close(line, sub=None, say=None, cta=None):
    s = {"kind": "close", "line": line,
         "say": say or [T("Sahachar. The one who walks with you.", "సహచర. మీతో పాటు నడిచే తోడు.")]}
    if sub:
        s["sub"] = sub
    if cta:
        s["cta"] = cta
    return s


def hour(i, time, chapter, bubbles, say):
    return {"kind": "hour", "num": i + 1, "hours": HOURS, "hour": i, "time": time, "chapter": chapter,
            "bubbles": bubbles, "sample": SAMPLE, "say": say}


# ---------------------------------------------------------------- explainer 1: a day with Sahachar
DAY = {
    "id": "day", "format": "landscape",
    "title": T("A day with Sahachar", "సహచరతో ఒక రోజు"),
    "foot": T("Sahachar · A day with Sahachar", "సహచర · సహచరతో ఒక రోజు"),
    "scenes": [
        {"kind": "title", "kicker": T("Explainer", "వివరణ"), "title": T("A day with Sahachar", "సహచరతో ఒక రోజు"),
         "sub": T("One shop owner, from 7 in the morning to 10 at night", "ఒక షాపు యజమాని, ఉదయం 7 నుండి రాత్రి 10 వరకు"),
         "say": [T("Let's spend one day with a shop owner, and Sahachar.", "ఒక షాపు యజమానితో, సహచరతో, ఒక రోజు గడుపుదాం.")]},
        hour(0, T("7 AM", "ఉదయం 7"), T("Morning brief", "ఉదయం బ్రీఫ్"),
             [{"who": "bot", "at": 0,
               "text": T("Good morning! Today:\n6 orders to pack\n₹3,200 due from 3 customers\nMango stock is running low",
                         "శుభోదయం! ఈ రోజు:\n6 ఆర్డర్లు ప్యాక్ చేయాలి\nముగ్గురి నుండి ₹3,200 రావాలి\nమామిడికాయల స్టాక్ తక్కువగా ఉంది")}],
             [T("Seven in the morning. Before the shop opens, the day arrives in one message:",
                "ఉదయం ఏడు గంటలు. షాపు తెరిచే ముందే, రోజంతా ఒక్క మెసేజ్‌లో వస్తుంది:"),
              T("what to pack, who owes money, and what is running low.",
                "ఏం ప్యాక్ చేయాలి, ఎవరు డబ్బు ఇవ్వాలి, ఏ స్టాక్ తక్కువగా ఉంది.")]),
        hour(1, T("10 AM", "ఉదయం 10"), T("Orders by voice", "మాటతో ఆర్డర్లు"),
             [{"who": "owner", "at": 0, "delay": 1.2, "text": "సాయికి 2 కిలోల గోంగూర, సాయంత్రం డెలివరీ.",
               "gloss": T("“2 kg gongura for Sai, delivery this evening.”", "")},
              {"who": "bot", "at": 1, "text": T("Saved: Sai · Gongura 1 kg × 2 = ₹1,200\nDelivery today, 6 pm.",
                                                "సేవ్ చేశాను: సాయి · గోంగూర 1 కిలో × 2 = ₹1,200\nఈ రోజు సాయంత్రం 6 కి డెలివరీ.")}],
             [T("Ten o'clock. An order comes in, and the owner just says it, in Telugu.",
                "పది గంటలు. ఒక ఆర్డర్ వచ్చింది. యజమాని తెలుగులో చెప్తే చాలు."),
              T("Sahachar saves it, with the right price.", "సహచర సరైన ధరతో సేవ్ చేస్తుంది.")]),
        hour(2, T("1 PM", "మధ్యాహ్నం 1"), T("Customer memory", "కస్టమర్ గుర్తు"),
             [{"who": "owner", "at": 0, "delay": 1.5, "text": "లక్ష్మి గారు ఎప్పుడూ ఏం తీసుకుంటారు?",
               "gloss": T("“What does Lakshmi garu usually take?”", "")},
              {"who": "bot", "at": 1, "text": T("1 kg avakaya and 500 g gongura, once a month.\nLast order: 28 days ago.",
                                                "1 కిలో ఆవకాయ, 500 గ్రా గోంగూర, నెలకోసారి.\nచివరి ఆర్డర్: 28 రోజుల క్రితం.")}],
             [T("One in the afternoon. A regular walks in. What does she usually take?",
                "మధ్యాహ్నం ఒంటిగంట. ఒక రెగ్యులర్ కస్టమర్ వచ్చారు. ఆమె ఎప్పుడూ ఏం తీసుకుంటారు?"),
              T("Sahachar remembers every customer, and when they last ordered.",
                "ప్రతి కస్టమర్‌ని, వాళ్ళ చివరి ఆర్డర్‌ని సహచర గుర్తుంచుకుంటుంది.")]),
        hour(3, T("4 PM", "సాయంత్రం 4"), T("Dues", "బాకీలు"),
             [{"who": "owner", "at": 0, "delay": 0.8, "text": "ఎవరెవరు డబ్బులు ఇవ్వాలి?",
               "gloss": T("“Who still owes me?”", "")},
              {"who": "bot", "at": 1, "action": T("Write the reminder", "రిమైండర్ రాయి"),
               "text": T("3 customers, ₹3,200 in all.\nRavi: ₹2,000, for 3 weeks.\nShall I write him a polite reminder?",
                         "3 మంది, మొత్తం ₹3,200.\nరవి: ₹2,000, 3 వారాలుగా.\nమర్యాదగా ఒక రిమైండర్ రాయనా?")}],
             [T("Four o'clock. Who still owes money?", "సాయంత్రం నాలుగు. ఎవరు ఇంకా డబ్బులు ఇవ్వాలి?"),
              T("The list comes with exact amounts, worked out by code, and a polite reminder the owner can forward.",
                "కోడ్ వేసిన కచ్చితమైన లెక్కలతో లిస్ట్ వస్తుంది. యజమాని ఫార్వర్డ్ చేయడానికి మర్యాదైన రిమైండర్ కూడా.")]),
        hour(4, T("7 PM", "రాత్రి 7"), T("A festival offer", "పండగ ఆఫర్"),
             [{"who": "owner", "at": 0, "delay": 0.8, "text": "సంక్రాంతి ఆఫర్ మెసేజ్ రాయి.",
               "gloss": T("“Write a Sankranti offer message.”", "")},
              {"who": "bot", "at": 1, "action": T("Forward to customers", "కస్టమర్లకు ఫార్వర్డ్"),
               "text": T("Sankranti special!\n10% off on all pickles till 15 January.\nOrder on WhatsApp.",
                         "సంక్రాంతి స్పెషల్!\nజనవరి 15 వరకు అన్ని పచ్చళ్ళపై 10% తగ్గింపు.\nWhatsApp లో ఆర్డర్ చేయండి.")}],
             [T("Seven in the evening. Time for a festival offer.", "రాత్రి ఏడు. పండగ ఆఫర్ పెట్టే సమయం."),
              T("Sahachar writes it, and the owner shares it with customers.", "సహచర రాస్తుంది, యజమాని కస్టమర్లతో షేర్ చేస్తారు.")]),
        hour(5, T("10 PM", "రాత్రి 10"), T("Night summary", "రాత్రి సారాంశం"),
             [{"who": "owner", "at": 0, "delay": 1.6, "text": "ఈ రోజు ఎలా ఉంది?", "gloss": T("“How was today?”", "")},
              {"who": "bot", "at": 1, "text": T("12 orders · ₹8,400 received · ₹1,200 still due\nTomorrow: 5 deliveries.\nRest well!",
                                                "12 ఆర్డర్లు · ₹8,400 వచ్చింది · ఇంకా ₹1,200 రావాలి\nరేపు: 5 డెలివరీలు.\nహాయిగా విశ్రాంతి తీసుకోండి!")}],
             [T("Ten at night. Shutter down. How was today?", "రాత్రి పది. షటర్ దించారు. ఈ రోజు ఎలా ఉంది?"),
              T("The whole day, in one answer. And the owner goes home on time.",
                "రోజంతా, ఒక్క జవాబులో. యజమాని సమయానికి ఇంటికి వెళ్తారు.")]),
        close(TAGLINE, T("A day with Sahachar", "సహచరతో ఒక రోజు")),
    ],
}

# ---------------------------------------------------------------- explainer 2: how Sahachar works
HOW = {
    "id": "how", "format": "landscape",
    "title": T("How Sahachar works", "సహచర ఎలా పనిచేస్తుంది"),
    "foot": T("Sahachar · How it works", "సహచర · ఎలా పనిచేస్తుంది"),
    "scenes": [
        {"kind": "title", "kicker": T("Explainer", "వివరణ"), "title": T("How Sahachar works", "సహచర ఎలా పనిచేస్తుంది"),
         "sub": T("From one sentence to the right action", "ఒక్క మాట నుండి సరైన పని వరకు"),
         "say": [T("How does Sahachar work? Let's follow one sentence.", "సహచర ఎలా పనిచేస్తుంది? ఒక్క మాటను వెంబడిద్దాం.")]},
        {"kind": "statement", "num": 1, "kicker": T("You speak", "మీరు మాట్లాడతారు"),
         "title": T("Speak the way you always do", "ఎప్పటిలాగే మాట్లాడండి"),
         "chips": [{"at": 1, "text": T("Telugu", "తెలుగు")}, {"at": 1, "text": T("Tenglish", "తెంగ్లీష్")},
                   {"at": 1, "text": T("Hindi", "హిందీ")}, {"at": 1, "text": T("English", "ఇంగ్లీష్")},
                   {"at": 1, "text": T("Voice notes", "వాయిస్ నోట్లు")}, {"at": 1, "text": T("Typed messages", "టైప్ చేసిన మెసేజ్‌లు")},
                   {"at": 1, "text": T("Photos of bills", "బిల్లుల ఫోటోలు")}],
         "say": [T("It starts with you, speaking the way you always do:", "మొదలు మీతోనే. మీరు ఎప్పటిలాగే మాట్లాడండి:"),
                 T("in Telugu, Tenglish, Hindi or English. Voice notes, typed messages, even photos of bills.",
                   "తెలుగు, తెంగ్లీష్, హిందీ లేదా ఇంగ్లీష్‌లో. వాయిస్ నోట్లు, టైప్ చేసిన మెసేజ్‌లు, బిల్లుల ఫోటోలు కూడా.")]},
        {"kind": "parse", "num": 2, "kicker": T("It understands", "అర్థం చేసుకుంటుంది"),
         "title": T("One sentence, read like a person would", "ఒక్క మాట, మనిషి చదివినట్టు"),
         "said": "రవికి రెండు పెద్ద డబ్బాలు ఆవకాయ, రేపు ఇవ్వాలి.",
         "tags": [{"k": T("Customer", "కస్టమర్"), "v": T("Ravi", "రవి")},
                  {"k": T("Product", "ప్రోడక్ట్"), "v": T("Avakaya · 500 g jar", "ఆవకాయ · 500 గ్రా జార్")},
                  {"k": T("Quantity", "ఎంత"), "v": "2"},
                  {"k": T("When", "ఎప్పుడు"), "v": T("Tomorrow", "రేపు")}],
         "note": {"at": 1, "text": T("“Pedda dabba” is this owner's word for the 500 g jar. Sahachar learned it.",
                                     "‘పెద్ద డబ్బా’ అంటే ఈ యజమాని దృష్టిలో 500 గ్రా జార్. సహచర నేర్చుకుంది.")},
         "say": [T("Then it understands. In one sentence it finds the customer, the product, how many, and when,",
                   "తర్వాత అర్థం చేసుకుంటుంది. ఒక్క మాటలో కస్టమర్, ప్రోడక్ట్, ఎన్ని, ఎప్పుడు అన్నది కనుక్కుంటుంది,"),
                 T("even when you use your own words, like pedda dabba for the big jar.",
                   "పెద్ద డబ్బా లాంటి మీ సొంత మాటలు వాడినా సరే.")]},
        {"kind": "grid", "num": 3, "cols": 2, "kicker": T("It remembers", "గుర్తుంచుకుంటుంది"),
         "title": T("Everything about your business, in one place", "మీ వ్యాపారం గురించి అంతా, ఒకే చోట"),
         "items": [{"at": 0, "h": T("Customers", "కస్టమర్లు"), "p": T("Who buys what, and who owes what", "ఎవరు ఏం కొంటారు, ఎవరు ఎంత ఇవ్వాలి")},
                   {"at": 0, "h": T("Products", "ప్రోడక్ట్‌లు"), "p": T("Prices, sizes, and your words for them", "ధరలు, సైజులు, వాటికి మీ మాటలు")},
                   {"at": 0, "h": T("Past orders & payments", "గత ఆర్డర్లు, చెల్లింపులు"), "p": T("Every one kept, never lost", "ప్రతిదీ భద్రం, ఏదీ పోదు")},
                   {"at": 1, "h": T("You can see and correct it", "మీరు చూసి సరిచేయొచ్చు"), "p": T("Nothing is hidden from the owner", "యజమానికి ఏదీ దాచదు")}],
         "say": [T("Then it remembers: your customers, your products and prices, and every past order and payment.",
                   "తర్వాత గుర్తుంచుకుంటుంది: మీ కస్టమర్లు, ప్రోడక్ట్‌లు, ధరలు, గత ఆర్డర్లు, చెల్లింపులు అన్నీ."),
                 T("Nothing is lost, and you can see and correct all of it.", "ఏదీ పోదు. మీరు అన్నీ చూసి సరిచేయొచ్చు.")]},
        {"kind": "pills", "num": 4, "kicker": T("It acts", "పని చేస్తుంది"), "title": T("Then it gets things done", "తర్వాత పని పూర్తి చేస్తుంది"),
         "pills": [{"at": 0, "text": T("Saves orders", "ఆర్డర్లు సేవ్")}, {"at": 0, "text": T("Sets reminders", "రిమైండర్లు")},
                   {"at": 0, "text": T("Makes bills", "బిల్లులు")}, {"at": 0, "text": T("Writes offers", "ఆఫర్ మెసేజ్‌లు")},
                   {"at": 0, "text": T("Shares price lists", "ధరల లిస్ట్")}, {"at": 0, "text": T("Plans what to make", "ఏం తయారు చేయాలి")}],
         "say": [T("Then it acts. It saves the order, sets a reminder, makes a bill, or writes an offer for you to share.",
                   "తర్వాత పని చేస్తుంది. ఆర్డర్ సేవ్ చేస్తుంది, రిమైండర్ పెడుతుంది, బిల్లు చేస్తుంది, మీరు షేర్ చేయడానికి ఆఫర్ రాస్తుంది.")]},
        {"kind": "card", "num": 5, "kicker": T("It reports back", "మీకు చెప్తుంది"), "title": T("And tells you what matters", "ముఖ్యమైనది మీకు చెప్తుంది"),
         "text": T("This week: 46 orders · ₹31,500 received\n₹4,200 still due, from 3 customers\nMake 8 kg gongura for next week's orders.",
                   "ఈ వారం: 46 ఆర్డర్లు · ₹31,500 వచ్చింది\nముగ్గురి నుండి ఇంకా ₹4,200 రావాలి\nవచ్చే వారం ఆర్డర్లకు 8 కిలోల గోంగూర చేయాలి."),
         "say": [T("And it reports back with what matters: what came in, what is still due, and what to make next.",
                   "ఇంకా ముఖ్యమైనవి మీకు చెప్తుంది: ఎంత వచ్చింది, ఇంకా ఎంత రావాలి, తర్వాత ఏం తయారు చేయాలి.")]},
        {"kind": "flow", "num": 6, "kicker": T("The rule", "నియమం"), "title": T("AI proposes, code decides", "AI సూచిస్తుంది, కోడ్ నిర్ణయిస్తుంది"),
         "ai_at": 0, "code_at": 0,
         "steps": [{"at": 0, "delay": 0.4, "h": T("Speak", "మాట"), "p": T("Your words, your language", "మీ మాట, మీ భాష")},
                   {"at": 0, "delay": 0.9, "h": T("Understand", "అర్థం"), "p": T("The AI proposes what it means", "అర్థం ఏమిటో AI సూచిస్తుంది")},
                   {"at": 0, "delay": 1.4, "h": T("Remember", "గుర్తు"), "p": T("Checked by code, then kept", "కోడ్ సరిచూశాకే భద్రం")},
                   {"at": 0, "delay": 1.9, "h": T("Act", "పని"), "p": T("Sums and stock done in code", "లెక్కలు, స్టాక్ కోడ్‌లోనే")},
                   {"at": 0, "delay": 2.4, "h": T("Report", "సమాచారం"), "p": T("Plain answers, exact figures", "సూటి జవాబు, కచ్చితమైన అంకెలు")}],
         "banner": {"at": 1, "text": T("Every rupee and every count is worked out in code. Never guessed.",
                                       "ప్రతి రూపాయి, ప్రతి లెక్క కోడ్‌లోనే. ఊహించడం ఉండదు.")},
         "say": [T("Five steps, one rule: AI proposes, code decides.", "ఐదు అడుగులు, ఒకే నియమం: AI సూచిస్తుంది, కోడ్ నిర్ణయిస్తుంది."),
                 T("Every rupee and every count is worked out in code, never guessed.", "ప్రతి రూపాయి, ప్రతి లెక్క కోడ్‌లోనే. ఊహించడం ఉండదు.")]},
        close(TAGLINE, T("How Sahachar works", "సహచర ఎలా పనిచేస్తుంది")),
    ],
}

# ---------------------------------------------------------------- explainer 3: six apps, one conversation
ONE = {
    "id": "oneconvo", "format": "landscape",
    "title": T("Six apps, one conversation", "ఆరు యాప్‌లు, ఒక్క సంభాషణ"),
    "foot": T("Sahachar · Six apps, one conversation", "సహచర · ఆరు యాప్‌లు, ఒక్క సంభాషణ"),
    "scenes": [
        {"kind": "clutter", "num": 1, "kicker": T("The mess every owner knows", "ప్రతి యజమానికీ తెలిసిన గందరగోళం"),
         "title": T("Six places to look. One memory holding it together.", "చూడాల్సినవి ఆరు చోట్లు. కలిపి ఉంచేది ఒక్క జ్ఞాపకం."),
         "fold_at": 2,
         "items": [{"icon": "book", "text": T("Ledger book", "ఖాతా పుస్తకం")},
                   {"icon": "chat", "text": T("WhatsApp: Orders", "WhatsApp: ఆర్డర్లు")},
                   {"icon": "chat", "text": T("WhatsApp: Suppliers", "WhatsApp: సప్లయర్లు")},
                   {"icon": "chat", "text": T("WhatsApp: Customers", "WhatsApp: కస్టమర్లు")},
                   {"icon": "bill", "text": T("Billing app", "బిల్లింగ్ యాప్")},
                   {"icon": "note", "text": T("Sticky notes", "స్టిక్కీ నోట్లు")},
                   {"icon": "calc", "text": T("Calculator", "క్యాలిక్యులేటర్")}],
         "reply": T("Namaste! Tell me anything about your business.", "నమస్తే! మీ బిజినెస్ గురించి ఏదైనా చెప్పండి."),
         "say": [T("Every owner knows this mess. A ledger book. Three WhatsApp groups. A billing app. Sticky notes. A calculator.",
                   "ప్రతి యజమానికీ తెలిసిన గందరగోళం ఇది. ఒక ఖాతా పుస్తకం. మూడు WhatsApp గ్రూపులు. ఒక బిల్లింగ్ యాప్. స్టిక్కీ నోట్లు. ఒక క్యాలిక్యులేటర్."),
                 T("Six places to look, and the owner's memory holding it all together.",
                   "చూడాల్సినవి ఆరు చోట్లు. అన్నిటినీ కలిపి ఉంచేది యజమాని జ్ఞాపకం ఒక్కటే."),
                 T("Now, fold it all into one conversation.", "ఇప్పుడు, అదంతా ఒక్క సంభాషణలోకి.")]},
        {"kind": "grid", "num": 2, "cols": 3, "kicker": T("One conversation", "ఒక్క సంభాషణ"),
         "title": T("What one conversation can do", "ఒక్క సంభాషణ ఏం చేయగలదు"),
         "items": [{"at": 1, "h": T("Take orders", "ఆర్డర్లు తీసుకుంటుంది"), "p": T("By voice, in your language", "మాటతో, మీ భాషలో"), "tag": T("Instead of: WhatsApp groups", "బదులు: WhatsApp గ్రూపులు")},
                   {"at": 1, "h": T("Keep the khata", "ఖాతా రాస్తుంది"), "p": T("Every payment and due, exact", "ప్రతి చెల్లింపు, బాకీ కచ్చితంగా"), "tag": T("Instead of: ledger book", "బదులు: ఖాతా పుస్తకం")},
                   {"at": 2, "h": T("Make bills", "బిల్లులు చేస్తుంది"), "p": T("A link to share in seconds", "సెకన్లలో షేర్ చేసే లింక్"), "tag": T("Instead of: billing app", "బదులు: బిల్లింగ్ యాప్")},
                   {"at": 2, "h": T("Remember customers", "కస్టమర్లను గుర్తుంచుకుంటుంది"), "p": T("Who buys what, and when", "ఎవరు ఏం, ఎప్పుడు కొంటారు"), "tag": T("Instead of: your memory", "బదులు: మీ జ్ఞాపకం")},
                   {"at": 2, "h": T("Track stock", "స్టాక్ చూస్తుంది"), "p": T("And what to make next", "తర్వాత ఏం తయారు చేయాలో"), "tag": T("Instead of: calculator", "బదులు: క్యాలిక్యులేటర్")},
                   {"at": 2, "h": T("Remind you", "గుర్తు చేస్తుంది"), "p": T("Before anything slips", "ఏదీ మరచిపోకముందే"), "tag": T("Instead of: sticky notes", "బదులు: స్టిక్కీ నోట్లు")}],
         "say": [T("Now one conversation does it all.", "ఇప్పుడు ఒక్క సంభాషణే అన్నీ చేస్తుంది."),
                 T("It takes orders and keeps the khata, with every payment exact.", "ఆర్డర్లు తీసుకుంటుంది, ఖాతా రాస్తుంది, ప్రతి చెల్లింపు కచ్చితంగా."),
                 T("It makes bills, remembers customers, tracks stock, and reminds you before anything slips.",
                   "బిల్లులు చేస్తుంది, కస్టమర్లను గుర్తుంచుకుంటుంది, స్టాక్ చూస్తుంది, ఏదీ మరచిపోకుండా గుర్తు చేస్తుంది.")]},
        {"kind": "chat", "num": 3, "kicker": T("In practice", "నిజంగా ఇలా"), "title": T("One message. Three jobs done.", "ఒక్క మెసేజ్. మూడు పనులు."),
         "sample": SAMPLE,
         "bubbles": [{"who": "owner", "at": 0, "delay": 0.6, "text": "రవి 500 ఇచ్చాడు, ఇంకో 2 పెద్ద డబ్బాలు కావాలంట.",
                      "gloss": T("“Ravi paid 500, and wants 2 more big jars.”", "")},
                     {"who": "bot", "at": 1, "action": T("Share the bill", "బిల్లు షేర్ చేయి"),
                      "text": T("Done:\n₹500 from Ravi saved · ₹1,500 still due\nNew order: Avakaya 500 g × 2 = ₹900\nBill link ready to share.",
                                "అయిపోయింది:\nరవి ₹500 సేవ్ · ఇంకా ₹1,500 రావాలి\nకొత్త ఆర్డర్: ఆవకాయ 500 గ్రా × 2 = ₹900\nబిల్లు లింక్ సిద్ధం.")}],
         "notes": [{"at": 1, "text": T("A payment recorded", "చెల్లింపు నమోదు")},
                   {"at": 1, "text": T("A new order saved", "కొత్త ఆర్డర్ సేవ్")},
                   {"at": 1, "text": T("A bill ready to share", "షేర్ చేయడానికి బిల్లు")}],
         "say": [T("Here, the owner sends one message.", "ఇక్కడ యజమాని ఒక్క మెసేజ్ పంపుతారు."),
                 T("The payment, the new order and the bill are all handled, in one reply.",
                   "చెల్లింపు, కొత్త ఆర్డర్, బిల్లు, అన్నీ ఒక్క జవాబులో అయిపోతాయి.")]},
        {"kind": "statement", "num": 4, "dark": True, "kicker": T("In short", "క్లుప్తంగా"),
         "title": T("Six apps. One conversation. In your language.", "ఆరు యాప్‌లు. ఒక్క సంభాషణ. మీ భాషలో."),
         "say": [T("Six apps. One conversation. In your language.", "ఆరు యాప్‌లు. ఒక్క సంభాషణ. మీ భాషలో.")]},
        close(TAGLINE, T("Six apps, one conversation", "ఆరు యాప్‌లు, ఒక్క సంభాషణ")),
    ],
}

# ---------------------------------------------------------------- ads (9:16)


def ad(id_, title, scenes):
    return {"id": id_, "format": "portrait", "title": title, "scenes": scenes}


def adchat(title, bubbles, say):
    return {"kind": "chat", "title": title, "sample": SAMPLE_AD, "bubbles": bubbles, "say": say}


def lines(*pairs):
    return {"kind": "lines", "lines": [{"at": i, "text": p[0]} for i, p in enumerate(pairs)], "say": [p[1] for p in pairs]}


ADAGALEKA = ad("ad-adagaleka", T("Adagaleka", "అడగలేక", "माँगने में झिझक"), [
    lines((T("Ravi is a regular.", "రవి మన రెగ్యులర్ కస్టమర్.", "रवि हमारा पक्का ग्राहक है।"),
           T("Ravi is a regular.", "రవి మన రెగ్యులర్ కస్టమర్.", "रवि हमारा पक्का ग्राहक है।")),
          (T("He owes ₹2,000.", "₹2,000 బాకీ.", "₹2,000 बाकी हैं।"),
           T("He owes two thousand rupees.", "రెండు వేలు బాకీ ఉన్నాడు.", "उस पर दो हज़ार रुपये बाकी हैं।")),
          (T("Adagaleka.", "అడగలేక.", "माँगने में झिझक।"),
           T("But asking feels awkward.", "కానీ అడగాలంటే మొహమాటం.", "पर माँगने में झिझक होती है।"))),
    adchat(T("Sahachar finds the words.", "సహచర మాటలు చెప్తుంది.", "सहचर सही शब्द ढूँढ देता है।"),
           [{"who": "owner", "at": 0, "delay": 0.3,
             "text": T("రవిని డబ్బులు అడగాలి, కానీ మొహమాటం.", "రవిని డబ్బులు అడగాలి, కానీ మొహమాటం.", "रवि से पैसे माँगने हैं, पर झिझक हो रही है।"),
             "gloss": T("“I need to ask Ravi for the money, but it feels awkward.”", "", "")},
            {"who": "bot", "at": 1, "action": T("Forward to Ravi", "రవికి ఫార్వర్డ్", "रवि को फ़ॉरवर्ड"),
             "text": T("Here's a friendly note:\n“Ravi garu, namaste! Whenever convenient, could you send the ₹2,000 for last month's order? Thank you!”",
                       "ఇలా పంపండి:\n“రవి గారు, నమస్తే! వీలైనప్పుడు గత నెల ఆర్డర్ ₹2,000 పంపగలరా? ధన్యవాదాలు!”",
                       "ऐसे भेजिए:\n“रवि जी, नमस्ते! सुविधा हो तो पिछले महीने के ऑर्डर के ₹2,000 भेज देंगे? धन्यवाद!”")}],
           [T("Sahachar writes a warm reminder,", "సహచర మర్యాదగా ఒక రిమైండర్ రాస్తుంది,", "सहचर प्यार से एक याद-संदेश लिखता है,"),
            T("and you forward it with one tap.", "మీరు ఒక్క ట్యాప్‌తో ఫార్వర్డ్ చేస్తారు.", "और आप एक टैप में फ़ॉरवर्ड कर देते हैं।")]),
    close(T("The friendship stays. The money comes.", "స్నేహం నిలుస్తుంది. డబ్బు వస్తుంది.", "दोस्ती बनी रहती है। पैसा आ जाता है।"),
          say=[T("The friendship stays. The money comes. Sahachar.", "స్నేహం నిలుస్తుంది. డబ్బు వస్తుంది. సహచర.",
                 "दोस्ती बनी रहती है। पैसा आ जाता है। सहचर।")]),
])

AMMA = ad("ad-amma", T("Amma's Avakaya", "అమ్మ ఆవకాయ", "अम्मा का आवकाया"), [
    lines((T("Amma's avakaya.", "అమ్మ ఆవకాయ.", "अम्मा का आवकाया।"), T("Amma's avakaya.", "అమ్మ ఆవకాయ.", "अम्मा का आवकाया।")),
          (T("Made in her kitchen.", "తన వంటింట్లో తయారీ.", "उनकी अपनी रसोई में बना।"),
           T("Made in her kitchen.", "తన వంటింట్లో తయారీ.", "उनकी अपनी रसोई में बना।")),
          (T("Sold on WhatsApp.", "WhatsApp లో అమ్మకం.", "WhatsApp पर बिकता है।"),
           T("Sold on WhatsApp.", "WhatsApp లో అమ్మకం.", "व्हाट्सऐप पर बिकता है।"))),
    adchat(T("Hands busy? Just say it.", "చేతులు బిజీనా? ఊరికే చెప్పండి.", "हाथ व्यस्त हैं? बस बोल दीजिए।"),
           [{"who": "owner", "at": 1, "voice": "0:04",
             "text": T("పద్మకి అర కిలో ఆవకాయ, శనివారం పంపాలి.", "పద్మకి అర కిలో ఆవకాయ, శనివారం పంపాలి.", "पद्मा को आधा किलो आवकाया, शनिवार को भेजना है।"),
             "gloss": T("“Half a kilo of avakaya for Padma, to send on Saturday.”", "", "")},
            {"who": "bot", "at": 2, "text": T("Saved: Padma · Avakaya 500 g = ₹450\nDelivery Saturday. I'll remind you on Friday evening.",
                                              "సేవ్ చేశాను: పద్మ · ఆవకాయ 500 గ్రా = ₹450\nశనివారం డెలివరీ. శుక్రవారం సాయంత్రం గుర్తు చేస్తాను.",
                                              "सेव किया: पद्मा · आवकाया 500 ग्राम = ₹450\nशनिवार को डिलीवरी। शुक्रवार शाम याद दिलाऊँगा।")}],
           [T("She talks while she cooks.", "వంట చేస్తూనే మాట్లాడుతుంది.", "वह खाना बनाते-बनाते बोलती हैं।"),
            OWNER("పద్మకి అర కిలో ఆవకాయ, శనివారం పంపాలి.", who="woman", hi="पद्मा को आधा किलो आवकाया, शनिवार को भेजना है।"),
            T("Sahachar saves the order, and remembers the delivery.", "సహచర ఆర్డర్ సేవ్ చేసి, డెలివరీ గుర్తుంచుకుంటుంది.",
              "सहचर ऑर्डर सेव करता है और डिलीवरी याद रखता है।")]),
    {"kind": "stack", "title": T("By Friday, she knows", "శుక్రవారానికి తనకు తెలుసు", "शुक्रवार तक उन्हें पता है"),
     "chips": [{"at": 0, "text": T("18 orders", "18 ఆర్డర్లు", "18 ऑर्डर")}, {"at": 0, "text": T("₹9,200 received", "₹9,200 వచ్చింది", "₹9,200 मिले")},
               {"at": 0, "text": T("6 kg to make", "6 కిలోలు చేయాలి", "6 किलो बनाना है")}],
     "say": [T("By Friday she knows: eighteen orders, nine thousand two hundred rupees received, and six kilos to make.",
               "శుక్రవారానికి తనకు తెలుసు: పద్దెనిమిది ఆర్డర్లు, తొమ్మిది వేల రెండు వందలు వచ్చాయి, ఆరు కిలోలు తయారు చేయాలి.",
               "शुक्रवार तक उन्हें पता है: अठारह ऑर्डर, नौ हज़ार दो सौ रुपये मिले, और छह किलो बनाना है।")]},
    close(T("Not just for shops. For every home business too.", "షాపులకే కాదు. ప్రతి ఇంటి వ్యాపారానికీ.",
            "सिर्फ़ दुकानों के लिए नहीं। हर घरेलू कारोबार के लिए भी।"),
          say=[T("Not just for shops. For every home business too. Sahachar.", "షాపులకే కాదు. ప్రతి ఇంటి వ్యాపారానికీ. సహచర.",
                 "सिर्फ़ दुकानों के लिए नहीं। हर घरेलू कारोबार के लिए भी। सहचर।")]),
])

SHUTTER = ad("ad-shutter", T("Shutter Down", "షటర్ డౌన్"), [
    # drawn scenes (stage/art.js): the spoken lines are unchanged, so the voice clips are reused
    {"kind": "art", "art": "shopNight", "hold": 2.4, "time": T("10:00 PM", "రాత్రి 10:00"), "shop": T("Sai Pickles", "సాయి పచ్చళ్ళు"),
     "say": [T("Ten at night. The shutter comes down.", "రాత్రి పది. షటర్ దించారు.")]},
    {"kind": "art", "art": "phoneTalk", "hold": 1.2,
     "bubbles": [{"who": "owner", "at": 1, "voice": "0:02", "text": "ఈ రోజు ఎలా ఉంది?", "gloss": T("“How was today?”", "")},
                 {"who": "bot", "at": 2, "text": T("A good day!\n14 orders · ₹9,600 received\nOnly ₹800 still due, from Sai.\nTomorrow: 4 deliveries before noon.",
                                                   "మంచి రోజు!\n14 ఆర్డర్లు · ₹9,600 వచ్చింది\nసాయి దగ్గర ₹800 మాత్రమే రావాలి.\nరేపు: మధ్యాహ్నం లోపు 4 డెలివరీలు.")}],
     "say": [T("One question.", "ఒక్క ప్రశ్న."), OWNER("ఈ రోజు ఎలా ఉంది?"),
             T("The whole day, counted and ready. Nothing left to tally.", "రోజంతా లెక్కతో సిద్ధం. ఇంకేమీ లెక్కపెట్టక్కర్లేదు.")]},
    {"kind": "art", "art": "rideHome", "hold": 2.6, "time": T("10:05 PM", "రాత్రి 10:05"), "time2": T("10:15 PM", "రాత్రి 10:15"),
     "say": [T("Home by a quarter past ten.", "పది పదిహేనుకి ఇంట్లో."), T("Dinner with the kids.", "పిల్లలతో భోజనం.")]},
    close(T("Get your evenings back.", "మీ సాయంత్రాలు మీకే."),
          say=[T("Get your evenings back. Sahachar.", "మీ సాయంత్రాలు మీకే. సహచర.")]),
])

REMEMBERS = ad("ad-remembers", T("It Remembers", "అది గుర్తుంచుకుంటుంది"), [
    adchat(T("A regular walks in.", "రెగ్యులర్ కస్టమర్ వచ్చారు."),
           [{"who": "owner", "at": 1, "voice": "0:03", "text": "లక్ష్మి గారు ఎప్పుడూ ఏం తీసుకుంటారు?",
             "gloss": T("“What does Lakshmi garu usually take?”", "")},
            {"who": "bot", "at": 2, "text": T("1 kg avakaya and 500 g gongura, every month.\nLast order: 28 days ago.",
                                              "1 కిలో ఆవకాయ, 500 గ్రా గోంగూర, ప్రతి నెలా.\nచివరి ఆర్డర్: 28 రోజుల క్రితం.")}],
           [T("A regular walks in.", "రెగ్యులర్ కస్టమర్ వచ్చారు."), OWNER("లక్ష్మి గారు ఎప్పుడూ ఏం తీసుకుంటారు?"),
            T("Sahachar remembers. So you can greet her like family.", "సహచర గుర్తుంచుకుంటుంది. మీరు ఇంట్లో మనిషిలా పలకరించొచ్చు.")]),
    close(T("It remembers, so you don't have to.", "మీ బదులు అది గుర్తుంచుకుంటుంది."),
          say=[T("It remembers, so you don't have to. Sahachar.", "మీ బదులు అది గుర్తుంచుకుంటుంది. సహచర.")]),
])

PANDAGA = ad("ad-pandaga", T("Pandaga Rush", "పండగ రద్దీ"), [
    lines((T("Sankranti is tomorrow.", "రేపే సంక్రాంతి."), T("Sankranti is tomorrow.", "రేపే సంక్రాంతి.")),
          (T("Orders are piling up.", "ఆర్డర్లు పేరుకుపోతున్నాయి."), T("Orders are piling up.", "ఆర్డర్లు పేరుకుపోతున్నాయి.")),
          (T("Stock is running low.", "స్టాక్ తగ్గిపోతోంది."), T("Stock is running low.", "స్టాక్ తగ్గిపోతోంది."))),
    adchat(T("One question.", "ఒక్క ప్రశ్న."),
           [{"who": "owner", "at": 1, "voice": "0:03", "text": "రేపు సంక్రాంతి, ఏం సిద్ధం చేయాలి?",
             "gloss": T("“Sankranti is tomorrow. What should I get ready?”", "")},
            {"who": "bot", "at": 2, "text": T("Sunnundalu: 34 pre-orders, 20 in stock. Make 14 more.\nAriselu: 12 ordered, 15 ready.\nBuy 3 kg jaggery.",
                                              "సున్నుండలు: 34 ప్రీ-ఆర్డర్లు, స్టాక్ 20. ఇంకా 14 చేయాలి.\nఅరిసెలు: 12 ఆర్డర్లు, 15 సిద్ధం.\n3 కిలోల బెల్లం కొనాలి.")}],
           [T("The day before the festival, one question.", "పండగ ముందు రోజు, ఒక్క ప్రశ్న."), OWNER("రేపు సంక్రాంతి, ఏం సిద్ధం చేయాలి?"),
            T("Sahachar checks every pre-order against your stock, and tells you what to make and what to buy.",
              "ప్రతి ప్రీ-ఆర్డర్‌ని స్టాక్‌తో పోల్చి, ఏం చేయాలో, ఏం కొనాలో సహచర చెప్తుంది.")]),
    close(T("Festival rush, handled.", "పండగ రద్దీ, ప్రశాంతంగా."),
          say=[T("Festival rush, handled. Sahachar.", "పండగ రద్దీ, ప్రశాంతంగా. సహచర.")]),
])

KHATA_TE = [["రవి", "450"], ["సాయి", "1,200"], ["లక్ష్మి", "800 జమ"], ["పద్మ", "300"], ["శ్రీను", "2,150"]]
KHATA = ad("ad-khata", T("Khata to Conversation", "ఖాతా నుండి సంభాషణ", "खाते से बातचीत तक"), [
    {"kind": "khata", "title": T("Nanna's khata. Thirty years of trust.", "నాన్న ఖాతా పుస్తకం. ముప్పై ఏళ్ళ నమ్మకం.", "पिताजी का खाता। तीस साल का भरोसा।"),
     "entries": T(KHATA_TE, KHATA_TE, [["रवि", "450"], ["साई", "1,200"], ["लक्ष्मी", "800 जमा"], ["पद्मा", "300"], ["श्रीनु", "2,150"]]),
     "say": [T("My father's khata. Thirty years of customers, written by hand.", "నాన్న ఖాతా పుస్తకం. ముప్పై ఏళ్ళ కస్టమర్లు, చేత్తో రాసినవి.",
               "पिताजी का खाता। तीस साल के ग्राहक, हाथ से लिखे हुए।")]},
    lines((T("The same care.", "అదే శ్రద్ధ.", "वही परवाह।"), T("The same care,", "అదే శ్రద్ధ,", "वही परवाह,")),
          (T("A new way to keep it.", "కొత్త పద్ధతిలో.", "रखने का नया तरीका।"), T("in a new way.", "కొత్త పద్ధతిలో.", "नए तरीके से।"))),
    adchat(T("Say it once.", "ఒక్కసారి చెప్తే చాలు.", "एक बार बोल दीजिए।"),
           [{"who": "owner", "at": 1, "voice": "0:04",
             "text": T("నాన్న ఖాతాలో రవి 450 బాకీ, అది కూడా ఎక్కించు.", "నాన్న ఖాతాలో రవి 450 బాకీ, అది కూడా ఎక్కించు.",
                       "पिताजी के खाते में रवि के 450 बाकी हैं, वो भी चढ़ा दो।"),
             "gloss": T("“Ravi owes 450 in Nanna's khata. Add that too.”", "", "")},
            {"who": "bot", "at": 2, "text": T("Added: ₹450 due from Ravi, from the old khata.\nI'll keep it with his account.",
                                              "చేర్చాను: పాత ఖాతా నుండి రవి ₹450 బాకీ.\nఅతని అకౌంట్‌తో ఉంచుతాను.",
                                              "जोड़ दिया: पुराने खाते से रवि के ₹450 बाकी।\nउनके खाते के साथ रखूँगा।")}],
           [T("The son says it once,", "కొడుకు ఒక్కసారి చెప్తాడు,", "बेटा एक बार बोलता है,"),
            OWNER("నాన్న ఖాతాలో రవి 450 బాకీ, అది కూడా ఎక్కించు.", hi="पिताजी के खाते में रवि के 450 बाकी हैं, वो भी चढ़ा दो।"),
            T("and Sahachar keeps it, the way his father always did.", "నాన్న ఎప్పుడూ ఉంచినట్టే, సహచర జాగ్రత్తగా ఉంచుతుంది.",
              "और सहचर उसे वैसे ही सँभालकर रखता है, जैसे पिताजी रखते थे।")]),
    close(T("From khata to conversation.", "ఖాతా నుండి సంభాషణ వరకు.", "खाते से बातचीत तक।"),
          say=[T("From khata to conversation. Sahachar.", "ఖాతా నుండి సంభాషణ వరకు. సహచర.", "खाते से बातचीत तक। सहचर।")]),
])

NEXTLEVEL = ad("ad-nextlevel", T("Next Level", "నెక్స్ట్ లెవల్"), [
    lines((T("Up at 6.", "ఉదయం 6 కే లేచి."), T("Up at six.", "ఉదయం ఆరుకే లేచి.")),
          (T("Orders. Stock. Dues. Customers.", "ఆర్డర్లు. స్టాక్. బాకీలు. కస్టమర్లు."), T("Orders, stock, dues, customers.", "ఆర్డర్లు, స్టాక్, బాకీలు, కస్టమర్లు.")),
          (T("All in one head.", "అన్నీ ఒక్క తలలో."), T("All in one head.", "అన్నీ ఒక్క తలలో."))),
    adchat(T("Then, a companion.", "అప్పుడు, ఒక తోడు."),
           [{"who": "bot", "at": 0, "delay": 0.4,
             "text": T("Good morning! Ravi's ₹2,000 is due today.\nShall I write him a friendly reminder?",
                       "శుభోదయం! ఈ రోజు రవి ₹2,000 ఇవ్వాలి.\nమర్యాదగా ఒక రిమైండర్ రాయనా?")},
            {"who": "owner", "at": 1, "voice": "0:05", "text": "సరే, రాయి. ఇంకా, మన నెక్స్ట్ బిజినెస్ ఐడియా కూడా ప్లాన్ చేద్దాం.",
             "gloss": T("“Sure, write it. And let's plan our next business idea too.”", "")},
            {"who": "bot", "at": 2, "text": T("Sure! Let's take our business to the next level.\nShall we start with what sells best?",
                                              "తప్పకుండా! మన బిజినెస్‌ని నెక్స్ట్ లెవల్‌కి తీసుకెళ్దాం.\nముందు ఏది బాగా అమ్ముడవుతుందో చూద్దామా?")}],
           [T("Then one day, a companion that thinks ahead.", "అప్పుడు ఒక రోజు, ముందే ఆలోచించే ఒక తోడు."),
            OWNER("సరే, రాయి. ఇంకా, మన నెక్స్ట్ బిజినెస్ ఐడియా కూడా ప్లాన్ చేద్దాం."),
            T("Not a machine taking commands. A partner who understands the dream.",
              "ఆర్డర్లు తీసుకునే మెషిన్ కాదు. మీ కలను అర్థం చేసుకునే భాగస్వామి.")]),
    close(T("Your business. Your AI companion.", "మీ బిజినెస్. మీ AI తోడు."),
          sub=T("Think about your business. Leave the rest to Sahachar.", "బిజినెస్ గురించి ఆలోచించండి. మిగతాది సహచరతో."),
          say=[T("Think about your business. Leave the rest to Sahachar.", "బిజినెస్ గురించి ఆలోచించండి. మిగతాది సహచరతో.")]),
])

MORE = {f["id"]: f for f in (DAY, HOW, ONE, ADAGALEKA, AMMA, SHUTTER, REMEMBERS, PANDAGA, KHATA, NEXTLEVEL)}
