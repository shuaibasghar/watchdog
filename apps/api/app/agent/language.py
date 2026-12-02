"""Which language the owner wrote in, and a check that the answer is not in some other language.

The owner writes English, Roman Urdu (Urdu in English letters), Urdu script, or a mix. A model that does not recognise Roman Urdu
sometimes answers in another language altogether (Dutch, for example). So code decides the language, tells the model, and the critic
refuses an answer that is plainly in a language the owner did not use. Word lists only: no model, no network.
"""

import re

# Roman Urdu words that are not also common English words (so "me", "to", "ho", "par" and similar are left out on purpose).
ROMAN_URDU = frozenset(
    "hai hain hoon hogi hogee hoga hota hoti kya kia ka ki ke ko mein main nahi nahin ni aap aapka aapki mujhe mera meri mere hamara humara bata batao batana "
    "sakte sakta sakti kab kyun kyu kyon kaise kaisa kaisi karo kro karna karein karen kar kiya daikho dekho dekhna abhi aur tha thi thay thy wala wali wale koi sab "
    "yeh ye wo woh bhi bhee lekin magar agar phir kuch kitne kitna kitni kahan kaun kon jawab chahiye chahye hamein humein wahan yahan jaldi bohat bahut zyada "
    "ziada kam theek acha achha masla maslay dikhao dikha bhejo samajh paya paye sake sakein hua hui hue raha rahi rahe liye lye saath sath".split()
)
ENGLISH = frozenset(
    "the is are was were my your what why how can could you please show tell me of in on and it do does did this that with for have has not from there their its "
    "any all some which when where who will would should about".split()
)
_OTHER = {
    "Dutch": frozenset("ik je jij het een niet kunt kun van voor geen heb hebt ben bent maar naar verder deze zijn wordt wij ons mijn zeker gaf bruikbaar antwoord".split()),
    "German": frozenset("ich du nicht und der die das ist ein eine mit für kein keine sind wir ihr aber auch noch nach über".split()),
    "French": frozenset("je tu le la les est pas une des pour vous avec sur dans nous mais aussi ceci cela très".split()),
    "Spanish": frozenset("el los las es una para pero por con que muy está también esto cómo".split()),
    "Turkish": frozenset("bir ve bu için ile değil çok ama daha var yok".split()),
    "Indonesian": frozenset("yang dan tidak untuk dengan ini itu saya anda dari ke adalah".split()),
}
_WORD = re.compile(r"[a-zA-ZÀ-ɏ']+")
_ARABIC = re.compile(r"[؀-ۿ]")
_OTHER_SCRIPT = re.compile(r"[Ѐ-ӿऀ-ॿ぀-ヿ一-鿿가-힯]")  # Cyrillic, Devanagari, Japanese, Chinese, Korean


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text)]


def owner_language(text: str) -> str:
    """english, roman_urdu, urdu (Arabic script) or mixed."""
    if _ARABIC.search(text):
        return "urdu"
    words = _words(text)
    roman = sum(1 for w in words if w in ROMAN_URDU)
    english = sum(1 for w in words if w in ENGLISH)
    if roman >= 2 and english >= 2:
        return "mixed"
    if roman >= 2 or (roman >= 1 and len(words) <= 3 and english == 0):
        return "roman_urdu"
    return "english"


_HINT = {
    "english": "Reply language: English.",
    "roman_urdu": "Reply language: Roman Urdu (Urdu written in English letters, like the owner's message). Not Hindi script, not any other language.",
    "urdu": "Reply language: Urdu in Urdu script, like the owner's message.",
    "mixed": "Reply language: the same mix of Roman Urdu and English the owner used. No other language.",
}


def language_hint(question: str) -> str:
    """One line for the model: the language the answer must be in (decided by code, from the owner's message)."""
    return _HINT[owner_language(question)]


def foreign_language(text: str) -> str | None:
    """The name of a language the owner never uses, when the text is plainly written in it; None when it is English, Roman Urdu or Urdu."""
    if _OTHER_SCRIPT.search(text):
        return "a script the owner does not use"
    words = _words(text)
    if len(words) < 4:
        return None
    english = sum(1 for w in words if w in ENGLISH)
    roman = sum(1 for w in words if w in ROMAN_URDU)
    best, hits = None, 0
    for name, vocabulary in _OTHER.items():
        count = sum(1 for w in words if w in vocabulary)
        if count > hits:
            best, hits = name, count
    # Several words of that language, and more of them than of English and Roman Urdu together.
    return best if best and hits >= 3 and hits > english + roman else None
