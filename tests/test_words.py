"""Pure functions: number words and fractions in three languages, and the phonetic key that
matches a name however it was spelt."""
from __future__ import annotations

import pytest

from mcp_server.util import best_mention, fold, romanise, spoken_numbers


def figure(text: str) -> str:
    """The largest figure in the text: the one the words add up to."""
    return max(spoken_numbers(text), key=float)


# ---------------------------------------------------------------- number words


@pytest.mark.parametrize("text, expected", [
    # Telugu, Roman
    ("okati", "1"), ("oka kilo", "1"), ("rendu", "2"), ("moodu", "3"), ("naalugu", "4"), ("aidu", "5"),
    ("aaru", "6"), ("edu", "7"), ("enimidi", "8"), ("tommidi", "9"), ("padi", "10"),
    ("padakondu", "11"), ("pannendu", "12"), ("iravai", "20"), ("muppai", "30"), ("nalabhai", "40"),
    ("yaabhai", "50"), ("aravai", "60"), ("debbai", "70"), ("enabhai", "80"), ("tombhai", "90"),
    ("vanda", "100"), ("rendu vandalu", "200"), ("aidu vela", "5000"), ("veyyi", "1000"),
    ("okati nara laksha", "150000"), ("rendu lakshalu", "200000"), ("koti", "10000000"), ("moodu kotlu", "30000000"),
    # Telugu, script
    ("రెండు వందలు", "200"), ("ఐదు వేల", "5000"), ("మూడు", "3"), ("ఒకటి నర లక్ష", "150000"), ("తొంభై", "90"),
    # Hindi, Roman
    ("ek", "1"), ("do", "2"), ("teen", "3"), ("chaar", "4"), ("paanch", "5"), ("chhe", "6"), ("saat", "7"),
    ("aath", "8"), ("nau", "9"), ("das", "10"), ("bees", "20"), ("tees", "30"), ("chaalis", "40"),
    ("pachaas", "50"), ("saath", "60"), ("sattar", "70"), ("assi", "80"), ("nabbe", "90"),
    ("sau", "100"), ("do lakh", "200000"), ("dedh sau", "150"), ("dhai hazaar", "2500"),
    ("teen hajaar", "3000"), ("paanch crore", "50000000"), ("das karod", "100000000"),
    # Hindi, Devanagari
    ("दो लाख", "200000"), ("डेढ़ सौ", "150"), ("ढाई हज़ार", "2500"), ("सात", "7"), ("साठ", "60"), ("चार", "4"),
    ("पाँच", "5"), ("सवा सौ", "125"), ("पौने दो", "1.75"),
    # Spelling variants land on the same word
    ("mudu", "3"), ("nalugu", "4"), ("thommidi", "9"), ("hajar", "1000"), ("lac", "100000"), ("chalis", "40"),
    ("okka", "1"), ("ayidu", "5"),
])
def test_number_words(text, expected):
    assert figure(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("sava sau", "125"), ("sava do", "2.25"), ("sava", "1.25"),
    ("paune do", "1.75"), ("paune sau", "75"), ("paune", "0.75"),
    ("saadhe teen", "3.5"), ("saadhe teen sau", "350"),
    ("aadha", "0.5"), ("aadha kilo", "0.5"), ("paav", "0.25"), ("dedh", "1.5"), ("dhai", "2.5"),
    ("ara kilo", "0.5"), ("paavu", "0.25"), ("mukkaalu", "0.75"), ("sagam", "0.5"),
    ("okati nara", "1.5"), ("rendu nara", "2.5"), ("అర కిలో", "0.5"), ("రెండు నర", "2.5"),
])
def test_fractions(text, expected):
    assert figure(text) == expected


def test_a_fraction_before_its_number_shifts_only_that_number():
    assert spoken_numbers("sava do") == {"2.25"}           # not 1.25 and 2 as well
    assert spoken_numbers("paune sau") == {"75"}
    assert spoken_numbers("nara") == set()                  # "and a half" of nothing


def test_dozens_and_pairs():
    assert spoken_numbers("dozen") == {"12"}
    assert spoken_numbers("2 dozen") == {"2", "24"}
    assert spoken_numbers("aaru dozen") == {"6", "72"}
    assert spoken_numbers("jodi") == {"2"}
    assert spoken_numbers("ek jodu chappal") == {"1", "2"}


def test_digits_still_work_as_before():
    assert spoken_numbers("1,200") == {"1200"}
    assert spoken_numbers("१२००") == {"1200"}
    assert spoken_numbers("౪౫౦ రూపాయలు") == {"450"}
    assert spoken_numbers("2.5k") == {"2.5", "2500"}
    assert spoken_numbers("2 k") == {"2", "2000"}
    assert spoken_numbers("5 vandalu") == {"5", "500"}
    assert spoken_numbers("2 vela 500") == {"2", "2000", "500", "2500"}
    assert spoken_numbers("1.2 lakh") == {"1.2", "120000"}
    assert spoken_numbers("2.5 kg avakaya") == {"2.5"}      # a weight is not 2500
    assert spoken_numbers("rate 450.00") == {"450"}
    assert spoken_numbers("Lakshmi 1,200 ichindi") == {"1200"}


def test_mixed_digits_and_words():
    assert "2500" in spoken_numbers("2 vela aidu vandalu")
    assert "2550" in spoken_numbers("2 vela 5 vandalu 50")
    assert "120000" in spoken_numbers("1 lakh 20 hazaar")
    assert spoken_numbers("do 500") == {"2", "500"}         # two figures, not one
    assert spoken_numbers("rendu moodu rojulu") == {"2", "3"}


def test_scale_words_that_need_a_count():
    assert spoken_numbers("Sai K ki 500") == {"500"}        # an initial, not a thousand
    assert spoken_numbers("aa vela vastanu") == set()       # "vela" alone is a time of day
    assert spoken_numbers("vandalu") == set()
    assert spoken_numbers("sau") == {"100"}                 # a singular scale alone is one of itself
    assert spoken_numbers("lakh") == {"100000"}


def test_words_between_figures_keep_them_apart():
    got = spoken_numbers("Ravi ki 2 vela ichanu, Sai ki 500")
    assert "2000" in got and "500" in got and "2500" not in got


def test_ordinary_words_are_not_numbers():
    for text in ("so what", "car", "kal", "sab", "ok", "oil", "kaise ho"):
        assert spoken_numbers(text) == set(), text


# ---------------------------------------------------------------- the phonetic key


@pytest.mark.parametrize("a, b", [
    ("Lakshmi", "Laxmi"), ("Lakshmi", "లక్ష్మి"), ("lakshmi", "Lakshmi"),
    ("Sunitha", "Sunita"), ("Sunitha", "सुनीता"),
    ("Ramesh", "Ramesu"), ("Ramesh", "Rameshu"), ("Ramesh", "रमेश"),
    ("Gowri", "Gauri"), ("Gowri", "Gouri"),
    ("Srinivas", "Shrinivas"),
    ("Avakaya", "Aavakaaya"), ("Avakaya", "ఆవకాయ"),
    ("Ameerpet", "Amirpet"),
    ("Zubair", "Jubair"),
    ("Farhan", "Pharhan"),
    ("Qasim", "Kasim"), ("Vicky", "Vikki"), ("Kaushik", "Kowshik"),
    ("Sai", "Sayi"), ("Sai", "సాయి"), ("Sai", "साई"),
])
def test_spellings_that_fold_together(a, b):
    assert fold(a) == fold(b), (fold(a), fold(b))


@pytest.mark.parametrize("a, b", [
    ("Sai", "Se"), ("Ravi", "Ramu"), ("Lakshmi", "Lakshman"), ("Sunitha", "Sunil"), ("Gauri", "Giri"),
])
def test_names_that_stay_apart(a, b):
    assert fold(a) != fold(b)


def test_fold_trims_only_what_is_safe():
    assert fold("Rameshu") == fold("Ramesu") == "rames"     # a final u on a longer word
    assert fold("Ramu") == "ramu" and fold("Babu") == "babu"  # not on a short one
    assert fold("Harsh") == "hars"                          # a final h after a consonant
    assert fold("Shah") == "sah"                            # but not after a vowel
    assert fold("Sai") == "sai"                             # "ai" is never flattened


def test_devanagari_drops_the_unsaid_final_vowel():
    assert romanise("रमेश") == "rames"
    assert romanise("कल") == "kal"
    assert romanise("सुनीता") == "sunita"
    assert romanise("రేపు") == "repu"                        # Telugu says its final vowel and spells it


# ---------------------------------------------------------------- suffixes glued onto a name


@pytest.mark.parametrize("utterance, names", [
    ("lakshmi garu vachindi", ["Lakshmi"]),
    ("lakshmigaru vachindi", ["Lakshmi"]),
    ("sunithagaaru ki cheppu", ["Sunitha"]),
    ("sunithaku cheppu", ["Sunitha"]),
    ("sunithadaggara undi", ["Sunitha"]),
    ("sunithanunchi vachindi", ["Sunitha"]),
    ("ravigaadu vachadu", ["Ravi"]),
    ("saiji ko bolo", ["Sai"]),
    ("saiko paise dene hain", ["Sai"]),
    ("saise pucho", ["Sai"]),
    ("saiwala order", ["Sai"]),
    ("rameshbhai ne diya", ["Ramesh"]),
    ("rameshbhaiya aaye", ["Ramesh"]),
    ("sunithadidi ko bhejo", ["Sunitha"]),
    ("ravisahab aaye", ["Ravi"]),
    ("lakshmiamma vachindi", ["Lakshmi"]),
    ("రమేష్‌గారు వచ్చారు", ["Ramesh"]),
])
def test_a_name_with_a_suffix_glued_on_is_still_found(utterance, names):
    score, _ = best_mention(names, fold(utterance).split())
    assert score >= 0.9, score


def test_a_different_name_that_starts_the_same_is_not_a_suffix_match():
    assert best_mention(["Sai"], fold("saira banu called").split())[0] < 0.75
    assert best_mention(["Sai"], fold("saima aayi").split())[0] < 0.75


@pytest.mark.parametrize("text, expected", [
    ("rendunnara", {"2.5"}), ("moodunnara kilo", {"3.5"}), ("okatinnara", {"1.5"}), ("onnara kilo", {"1.5"}),
    ("nalugunnara", {"4.5"}), ("రెండున్నర", {"2.5"}), ("rendunnara vandalu", {"2.5", "250"}),
    ("మూడున్నర కిలో", {"3.5"}),
])
def test_telugu_halves_said_as_one_word(text, expected):
    assert spoken_numbers(text) == expected


def test_a_word_that_merely_ends_in_nara_is_not_a_number():
    assert spoken_numbers("kannara") == set() and spoken_numbers("sunnara") == set()


@pytest.mark.parametrize("native, latin", [
    ("కాల్", "call"), ("ఆర్డర్ చేయాలి", "ardar cheyali"), ("ऑर्डर", "ordar"), ("कॉल", "kol"),
    ("సునీతకి", "Sunithaki"), ("సిటీ", "city"), ("చావల్", "chawal"), ("సెంటర్", "sentar"),
])
def test_native_script_loanwords_fold_like_their_latin_spelling(native, latin):
    from mcp_server.util import fold
    assert fold(native) == fold(latin)


def test_the_skeleton_of_a_word_is_its_consonants():
    from mcp_server.util import fold, skeleton
    assert skeleton(fold("ట్రేడర్స్")) == skeleton(fold("Traders")) == "trdrs"
    assert skeleton(fold("ఆర్డర్")) == skeleton(fold("order")) == "rdr"
    assert skeleton(fold("Meena")) != skeleton(fold("Sunitha"))
