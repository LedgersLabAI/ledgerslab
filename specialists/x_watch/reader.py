"""Reads one post with fixed rules: its mood, what it is about, and how sure that is.

Patterns are matched against ``plain`` text: lower case, no accents. Rules can't tell a
post with no opinion from an opinion they don't know, so both are "unclear", never "neutral".
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

POSITIVE, NEGATIVE, UNCLEAR = "positive", "negative", "unclear"

GOOD = {
    "en": r"love|loving|great|good|best|amazing|excellent|awesome|smooth|legit|fast|instant|goated|"
          r"w site|lfg|fire|recommend|happy|thanks|thank you|congrats|brilliant|fantastic|trust|"
          r"actually pays|paid (?:me )?(?:out )?(?:instantly|in minutes)|big win",
    "es": r"genial|excelente|bueno|buena|mejor|encanta|rapido|rapida|gracias|recomiendo|increible",
    "pt": r"otimo|otima|excelente|bom|boa|melhor|adoro|amei|rapido|rapida|obrigado|obrigada|recomendo",
    "de": r"super|toll|gut|beste|bester|liebe|schnell|danke|empfehle|klasse",
    "tr": r"harika|guzel|iyi|mukemmel|hizli|tesekkurler|en iyi|tavsiye ederim|super",
}
BAD = {
    "en": r"scam|scammers?|scammed|trash|garbage|awful|terrible|worst|bad|hate|avoid|joke|rekt|rugged|rug ?pull|"
          r"cooked|mid|shady|sketchy|thieves|stole|robbed|disgusting|useless|l (?:site|casino)|fraud|angry|slow|"
          r"robbing|don'?t touch|stay away|keep your (?:deposit|money)|way better than",
    "es": r"estafa|estafadores|basura|malo|mala|peor|horrible|odio|robaron|ladrones|verguenza|fatal",
    "pt": r"golpe|golpistas|lixo|ruim|pior|horrivel|odeio|roubaram|ladroes|vergonha|pessimo",
    "de": r"betrug|betruger|mull|schlecht|schlimmste|furchtbar|hasse|abzocke|gestohlen|schrott",
    "tr": r"dolandirici|dolandiricilar|cop|kotu|berbat|rezalet|nefret|calindi|hirsiz",
}
# A problem is a phrase, not a word: "withdrawal" alone says nothing about how it went.
_CASH = r"(?:withdrawals?|withdraw|cash ?outs?|payouts?|payment|money|winnings|funds)"
_LATE = (r"(?:stuck|pending|delayed|frozen|blocked|denied|refused|missing|late|(?:still )?(?:not|never) "
         r"(?:arrived|paid|received|processed)|(?:has|have|did)n'?t (?:arrived?|come|been paid)|on hold)")
PROBLEMS = {
    "payouts": rf"(?:still )?no {_CASH}(?! (?:issues?|problems?|limits?|fees?))|(?:when|ever) (?:are you )?(?:going to |gonna )?pay(?:ing)? me|"
               rf"(?:took|takes?|taking)\b[^.!?]{{0,20}}\b(?:days|weeks|months)\b[^.!?]{{0,25}}\b{_CASH}|"
               rf"{_CASH}\b[^.!?]{{0,40}}\b{_LATE}|(?:waiting|waited)\b[^.!?]{{0,40}}\b{_CASH}|"
               rf"(?:won'?t|refuse[sd]? to|not) pay(?:ing)?(?: me| us| out)?|(?:can'?t|cannot|unable to) (?:withdraw|cash ?out)|"
               r"retiro\b[^.!?]{0,40}\b(?:pendiente|bloqueado|retrasado|no llega)|no (?:me )?(?:pagan|han pagado|puedo retirar)|"
               r"saque\b[^.!?]{0,40}\b(?:pendente|travado|bloqueado|atrasado|nao caiu)|nao (?:pagam|consigo sacar)|"
               r"auszahlung\b[^.!?]{0,40}\b(?:ausstehend|blockiert|verzogert|nicht angekommen)|zahlen nicht aus|"
               r"cekim\b[^.!?]{0,40}\b(?:bekliyor|gelmedi|beklemede)|param(?:i)? (?:gelmedi|alamiyorum|vermiyorlar)",
    "accounts": r"(?:locked|closed|banned|suspended|limited) (?:my|our) account|kept my balance|"
                r"(?:locked|closed|banned|suspended|limited)\b[^.!?]{0,15}\baccount|account\b[^.!?]{0,20}\b(?:locked|closed|banned|suspended|limited)|"
                r"cuenta\b[^.!?]{0,20}\b(?:bloqueada|cerrada)|conta\b[^.!?]{0,20}\b(?:bloqueada|encerrada)|"
                r"konto\b[^.!?]{0,20}\b(?:gesperrt|geschlossen)|hesab\w*\b[^.!?]{0,20}\b(?:kapatildi|askiya)",
    "fairness": r"rigged|(?:fake|manipulated) (?:odds|games?|results?|rtp)|amanad[oa]s?|manipulad[oa]s?|manipuliert|hileli",
    "hack": r"hacked|got drained|(?:wallets?|funds|accounts?) (?:were |was |got |being )?(?:drained|compromised)|exploited|data (?:breach|leak)|"
            r"hackead[oa]|hackearon|hackearam|gehackt|datenleck|hacklendi",
    "outage": r"(?:site|app|website|platform|servers?) (?:is |are |keeps? |kept )?(?:down|crash(?:ed|ing|es)?|offline|not (?:working|loading))|"
              r"fora do ar|no funciona|caiu o site|nao funciona|site caiu|funktioniert nicht|site acilmiyor|calismiyor",
    "support": r"support (?:is |are )?(?:ignor\w+|useless|ghost\w+|(?:never|not) (?:repl\w+|answer\w*)|(?:has |have )?ignored)|(?:no|zero) (?:reply|response|answer) from support|"
               r"soporte no responde|suporte nao responde|(?:support|kundendienst) (?:antwortet|reagiert) nicht|destek cevap vermiyor",
    "bonuses": r"bonus\b[^.!?]{0,25}\b(?:voided|removed|confiscated|cancell?ed|denied|not credited)|bono\b[^.!?]{0,20}\b(?:cancelado|quitaron)|"
               r"bonus\b[^.!?]{0,20}\b(?:cancelado|gestrichen|iptal)",
    "settlement": r"voided (?:my|our) (?:\w+ )?bet|(?:market|bet) (?:resolved|settled) to\b[^.!?]{0,40}\bsource|"
                  r"(?:bet|market)\b[^.!?]{0,25}\b(?:settled wrong\w*|wrongly settled|resolved wrong\w*|wrongly resolved|voided)|"
                  r"(?:settled|resolved) (?:it |my bet |the market )?(?:wrong|incorrectly)|apuesta mal liquidada|aposta anulada|falsch gewertet",
}
ACTIVITY = {
    "campaign": r"bonus code|promo ?code|free (?:spins|bets?)|deposit (?:bonus|match)|giveaway|leaderboard|tournament|sponsor(?:s|ed|ship)|cashback|"
                r"codigo promocional|tiradas gratis|sorteo|rodadas gratis|sorteio|freispiele|gewinnspiel|bedava|cekilis",
    "launch": r"(?:now|we'?re|is|are|going|goes) live (?:in|on|with)|launch(?:es|ed|ing)|introducing|just (?:released|shipped)|"
              r"lanzamos|nuevo lanzamiento|lancamos|lancamento|jetzt verfugbar|neu bei uns|yayinda",
}
PAID = (r"#(?:ad|ads|sponsored|partner|publi|publicidad|publicidade|anzeige|werbung|reklam)\b|paid partnership|"
        r"(?:use|with) (?:my )?(?:ref(?:erral)? )?code\b|(?:my|ref|referral|affiliate) link")
NEGATORS = (r"(?:not|no|never|isn'?t|wasn'?t|aren'?t|weren'?t|don'?t|didn'?t|can'?t|cannot|wouldn'?t|without|"
             r"nunca|sin|nao|sem|nicht|kein|keine|nie|ohne)")
MOCKING = r"(?:^|\s)/s(?:\s|$)|🙄|🤡|yeah right|thanks for nothing|si claro|ja klar|so-called"
FIXED = r"fixed|sorted|resolved now|finally (?:arrived|paid|got)|arrived now|solucionado|resolvido|gelost|cozuldu"
CLAIM = r"\b(?:my|mine|me|i|i'?m|anyone else'?s?|mi|meu|minha|mein|meine)\b"
# The only words that are ever kept, so that nobody's name can be. Leave out any word that is also a name.
SUBJECTS = frozenset("""
account affiliate app baccarat banned bet bets betting blackjack bonus bonuses bookmaker breach cashback cashout casino
casinos closed complaint compliance court crash crypto customers deposit deposits dividend down esports exploit fairness
fees fined football fraud giveaway hack hacked jackpot jackpots kyc launch lawsuit leaderboard leak legal licence
license licenced licensed limits livestream lottery maintenance market markets merger odds outage partnership payout
payouts poker prediction refund refunds regulation regulator regulators rewards rigged roulette rtp sanctions scam
settlement slots sponsor sponsorship sportsbook stablecoin stablecoins streamer streamers support tax token
tokens tournament unlicensed update verification vip voided wager wagering withdrawal withdrawals
apuesta apuestas cuenta estafa fraude licencia multa regulador retiro retiros torneo
aposta apostas conta golpe imposto licenca saque saques torneio
auszahlung einzahlung gluckspiel konto lizenz steuer strafe wette wetten
bahis bonusu cekim hesap lisans vergi yatirim""".split())
CHEER, ANGER = r"🔥|🚀|🎉|❤|😍", r"😡|🤬|🤮|👎"


def plain(text: str) -> str:
    """Lower case, one kind of apostrophe, no accents, so that one pattern fits every spelling."""
    text = unicodedata.normalize("NFKD", text.replace("’", "'").replace("ı", "i")).casefold()
    return re.sub(r"\s+", " ", "".join(c for c in text if unicodedata.category(c) not in ("Mn", "Cf"))).strip()


@dataclass(frozen=True)
class Reading:
    mood: str
    sure: bool
    problems: tuple[str, ...] = ()
    activity: tuple[str, ...] = ()
    paid: bool = False


def _hits(pattern: str, text: str) -> tuple[int, int]:
    """How often it is said, and how often it is said and denied ("not a scam")."""
    said = denied = 0
    for match in re.finditer(rf"(?<!\w)(?:{pattern})(?!\w)", text):
        if re.search(rf"\b{NEGATORS}(?: \w+){{0,2}} $", text[:match.start()]):
            denied += 1
        else:
            said += 1
    return said, denied


def read(text: str, lang: str) -> Reading:
    text = plain(re.sub(r"https?://\S+", " ", text))
    activity = tuple(k for k, p in ACTIVITY.items() if _hits(p, text)[0])
    paid = bool(re.search(PAID, text))
    if lang not in GOOD and lang != "und":
        return Reading(UNCLEAR, False, (), activity, paid)
    # English slang turns up in every language.
    langs = {"en"} if lang == "und" else {"en", lang}
    good, not_good = map(sum, zip(*(_hits(GOOD[x], text) for x in langs)))
    bad, not_bad = map(sum, zip(*(_hits(BAD[x], text) for x in langs)))
    problems = tuple(k for k, p in PROBLEMS.items() if _hits(p, text)[0])
    good, bad = good + len(re.findall(CHEER, text)), bad + not_good + len(re.findall(ANGER, text))
    mocking = bool(re.search(MOCKING, text))

    def result(mood, sure):
        return Reading(mood, sure, problems, activity, paid)

    if problems and re.search(FIXED, text):
        return result(UNCLEAR, False)
    if text.endswith("?") and (problems or bad) and not re.search(CLAIM, text):
        return result(UNCLEAR, False)       # "Is it a scam?" asks. It doesn't say so.
    if problems or mocking:
        # Praise beside a problem is usually sarcasm: "great, day nine of waiting for my withdrawal".
        return result(NEGATIVE, bool(problems) and not good and not mocking)
    if good and bad:
        return result(UNCLEAR, False)
    if bad:
        return result(NEGATIVE, True)
    if good:
        return result(POSITIVE, True)
    if not_bad:
        return result(POSITIVE, False)
    return result(UNCLEAR, False)
