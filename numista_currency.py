from decimal import Decimal
import re
from numista_match import norm
# Explicit denomination vocabulary; ambiguous minor units remain review-only.
WORDS={'pesetas':'peseta','zloty':'zloty','penique':'penny','libras':'pound','pound':'pound','franco frances':'franc','franco suizo':'franc','franco belga':'franc','escudos':'escudo','liras':'lira','lira turca':'lira','pfennig':'pfennig','marco':'mark','yuan':'yuan','yen':'yen','jiao':'jiao','fen':'fen','centavo':'centavo','centavos':'centavo','centimos':'centime','centimo':'centime','corona danesa':'krone','corona noruega':'krone','corona checa':'koruna','coronas suecas':'krona','kronor':'krona','corona islandesa':'krona','florin hungaro':'forint','rublo ruso':'rouble','rublos rusos':'rouble','dolar':'dollar','dolares':'dollar','dollars':'dollar','peso':'peso','pesos':'peso','peso mexicano':'peso','peso colombiano':'peso','peso argentino':'peso','peso cubano':'peso','peso filipino':'peso','peso uruguayo':'peso','baht tailandes':'baht','dracma':'drachma','kuna croata':'kuna','rupiah':'rupiah','dong':'dong','real':'real','lev':'lev','birr':'birr','dinar':'dinar','dinares':'dinar','dinars':'dinar','sol':'sol','soles':'sol','bolivianos':'boliviano','eur':'euro'}
def supported(currency): return norm(currency) in WORDS
def denomination(n,currency):
    if norm(currency)=='eur': return f'{(n*100).normalize():f} euro cent' if n<1 else f'{n.normalize():f} euro'
    return f'{n.normalize():f} {WORDS[norm(currency)]}'
def nominal_matches(item,n,currency):
    word=WORDS.get(norm(currency))
    if not word: return False
    title=str(item.get('title','')).lower()
    m=re.match(r'^\s*(\d+(?:[.,]\d+)?)\s+([a-z]+)',title)
    if not m: return False
    return Decimal(m[1].replace(',','.'))==n and m[2] in {word,word+'s',word+'es',*({'pence'} if word=='penny' else set())}
