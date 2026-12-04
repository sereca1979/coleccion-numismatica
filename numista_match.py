"""Conservative, offline type matching. No database or API dependencies."""
import re, unicodedata

def norm(s):
    s=''.join(c for c in unicodedata.normalize('NFKD',str(s).lower()) if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[a-z0-9]+',s))

# Language equivalents, not reference IDs or country-specific assignments.
ALIASES={'tratado de roma':'treaty of rome','uem':'economic and monetary union','30 anos bandera ue':'30 years of european union flag','x aniversario del euro':'10 years of euro cash','caida del muro':'berlin wall','programa erasmus':'erasmus programme','acueducto':'aqueduct','catedral':'cathedral','cueva':'cave','monasterio':'monastery','policia nacional':'national police','quijote':'quixote','hamburgo':'hamburg','brandenburgo':'brandenburg','sevilla':'seville','inclusion':'inclusion','olimpiadas':'olympic games','constituzione europea':'european constitution','deretti umani':'human rights','25 anos unidad alemana':'25 years of german unity','copa mundial de rugby':'rugby world cup','iglesias del reino de asturias':'churches of the kingdom of asturias','arquitectura mudejar aragonesa':'mudejar architecture of aragon'}
STOP={'de','del','la','el','los','las','of','the','aniv','aniversario','centenario','unesco','programa'}
def tokens(s):
    s=norm(s)
    for a,b in sorted(ALIASES.items(),key=lambda x:-len(x[0])):
        s=re.sub(r'\b'+re.escape(a)+r'\b',b,s)
    return set(s.split())-STOP

def special(s):
    return bool(re.search(r'\b(pattern|prototype|essai|prototipo|prueba|mule|error|replica)\b',norm(s)))

def choose(candidates, description):
    """Return unique supported ID or None; never infer missing descriptions."""
    d=norm(description)
    if not d:
        return next(iter(candidates)) if len(candidates)==1 and not special(next(iter(candidates.values()))) else None
    if special(d): return None
    dt=tokens(d)
    if not dt: return None
    hits=[]
    for ref,title in candidates.items():
        if special(title): continue
        tt=tokens(title)
        if dt <= tt and any(len(t)>=4 and not t.isdigit() for t in dt): hits.append(ref)
    return hits[0] if len(hits)==1 else None
