from numista_match import choose
from numista_currency import denomination, nominal_matches, supported
import os, time, logging, json, re
from decimal import Decimal, InvalidOperation
import pandas as pd
import psycopg

logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
state = {}
remote_calls = 0
REMOTE_LIMIT = 25
def texto(v):
    return '' if pd.isna(v) else str(v).strip()

def consulta(sql, params=()):
    with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])

def fmt(n):
    return f'{int(n):,}'.replace(',', '.')

def ejecutar(sql, params=()):
    with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if cur.rowcount != 1: raise ValueError('Registro no encontrado o modificado')


def numista_get(path, params, modo):
    global remote_calls
    if remote_calls >= REMOTE_LIMIT:
        raise PausaNumista("Presupuesto de 25 consultas por ejecución alcanzado")
    import requests
    state.pop('numista_error',None)
    # Reserve a request before contacting the remote service; shared across sessions.
    try:
        with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(713825)')
                cur.execute("""SELECT count(*), count(*) FILTER (WHERE modo='automatico'), count(*) FILTER (WHERE codigo_http=429) FROM numista_consultas WHERE fecha >= date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""")
                total, auto, bloqueos=cur.fetchone()
                if bloqueos or total>=1900 or (modo=='automatico' and auto>=1700):
                    state['numista_error']='Límite interno alcanzado o respuesta 429 registrada este mes.'; logging.warning('Límite de consultas alcanzado'); return None
                cur.execute("INSERT INTO numista_consultas(endpoint,modo) VALUES (%s,%s) RETURNING id",(path,modo))
                rid=cur.fetchone()[0]
    except Exception as e:
        state['numista_error']='No se pudo reservar la consulta: '+type(e).__name__; logging.error('Consulta no completada'); return None
    status=None; resultado=None
    try:
        remote_calls += 1
        r=requests.get('https://api.numista.com/v3/'+path,params=params,headers={'Numista-API-Key':str(os.environ['NUMISTA_API_KEY'])},timeout=20,allow_redirects=False)
        status=r.status_code
        if status==200: resultado=r.json()
        else: state['numista_error']=f'Numista: HTTP {status}'; logging.error('Consulta no completada')
    except Exception as e:
        state['numista_error']='Consulta fallida: '+type(e).__name__; logging.error('Consulta no completada')
    try:
        ejecutar('UPDATE numista_consultas SET codigo_http=%s,estado=%s WHERE id=%s',(status,'completada' if resultado is not None else 'error',rid))
    except Exception:
        state['numista_error']='No se pudo actualizar el registro de la consulta.'; logging.error('Consulta no completada'); return None
    return resultado


def nominal_euro_titulo(titulo):
    # Reconocer también fracciones Unicode sin confundir 1½ con 1.
    m=re.match(r'^\s*(\d+(?:[.,]\d+)?)(?:\s*([½¼¾⅓⅔⅛⅜⅝⅞]))?\s+(euro\s+cents?|c[eé]ntimos?(?:\s+de\s+euro)?|euros?)\b', str(titulo), re.I)
    if not m: return None
    n=Decimal(m.group(1).replace(',', '.'))
    fracciones={'½':(1,2),'¼':(1,4),'¾':(3,4),'⅓':(1,3),'⅔':(2,3),'⅛':(1,8),'⅜':(3,8),'⅝':(5,8),'⅞':(7,8)}
    if m.group(2):
        a,b=fracciones[m.group(2)]; n+=Decimal(a)/Decimal(b)
    unidad=m.group(3).lower()
    return n/100 if 'cent' in normalizar_numista(unidad) else n


def normalizar_numista(s):
    import unicodedata
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD',str(s).lower()) if not unicodedata.combining(c)).split())


def resolver_emisor_euro(pais, antes_consulta=None):
    # Match modern euro issuers only, never guess from a substring.
    equivalencias = {
        'alemania': ('Germany', 'Germany, Federal Republic of', 'Allemagne', 'Alemania, República Federal de'),
        'austria': ('Austria', 'Autriche'),
        'belgica': ('Belgium', 'Belgique', 'Bélgica'),
        'chipre': ('Cyprus', 'Chypre'), 'croacia': ('Croatia', 'Croatie'),
        'eslovaquia': ('Slovakia', 'Slovaquie'), 'eslovenia': ('Slovenia', 'Slovénie'),
        'espana': ('Spain', 'Espagne'), 'estonia': ('Estonia', 'Estonie'),
        'finlandia': ('Finland', 'Finlande'), 'francia': ('France',),
        'grecia': ('Greece', 'Grèce'), 'irlanda': ('Ireland', 'Irlande'),
        'italia': ('Italy', 'Italie'), 'letonia': ('Latvia', 'Lettonie'),
        'lituania': ('Lithuania', 'Lituanie'), 'luxemburgo': ('Luxembourg',),
        'malta': ('Malta', 'Malte'), 'paises bajos': ('Netherlands', 'Pays-Bas'),
        'holanda': ('Netherlands', 'Pays-Bas', 'Países Bajos'),
        'portugal': ('Portugal',), 'andorra': ('Andorra', 'Andorre'),
        'monaco': ('Monaco',), 'san marino': ('San Marino', 'Saint-Marin'),
        'vaticano': ('Vatican City', 'Vatican', 'Ciudad del Vaticano', 'Vatican City State'),
        'ciudad del vaticano': ('Vatican City', 'Vatican', 'Vatican City State'),
        'bulgaria': ('Bulgaria', 'Bulgarie'),
        'rep. checa': ('Czech Republic', 'Czechia', 'República Checa', 'Chequia'),
        'rep. dominicana': ('Dominican Republic', 'República Dominicana'),
    }
    clave=normalizar_numista(pais.split('(',1)[0])
    # Only resolve the issuer; the full label remains for conservative matching.
    nombres={clave, *(normalizar_numista(x) for x in equivalencias.get(clave,()))}
    with psycopg.connect(os.environ['DATABASE_URL'],connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS numista_emisores_cache (idioma TEXT PRIMARY KEY, datos JSONB NOT NULL, actualizado TIMESTAMPTZ NOT NULL DEFAULT now())")
            cur.execute("SELECT idioma,datos FROM numista_emisores_cache")
            cache=dict(cur.fetchall())
    for idioma in ('es','en'):
        if idioma not in cache:
            if antes_consulta: antes_consulta()
            respuesta=numista_get('issuers',{'lang':idioma},'automatico')
            if respuesta is None: return None, {'error':state.get('numista_error','Consulta fallida')}
            lista=respuesta.get('issuers') if isinstance(respuesta,dict) else respuesta
            if not isinstance(lista,list): return None, {'error':'Formato inesperado de emisores'}
            with psycopg.connect(os.environ['DATABASE_URL'],connect_timeout=15) as conn:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO numista_emisores_cache(idioma,datos) VALUES (%s,%s::jsonb) ON CONFLICT(idioma) DO UPDATE SET datos=EXCLUDED.datos,actualizado=now()",(idioma,json.dumps(lista)))
            cache[idioma]=lista
    candidatos={}
    def recorrer(lista):
        for i in lista:
            if not isinstance(i,dict): continue
            codigo=i.get('code'); nombre=i.get('name','')
            if codigo and (normalizar_numista(nombre) in nombres or normalizar_numista(codigo) in nombres):
                candidatos.setdefault(codigo,set()).add(str(nombre))
            for campo in ('children','issuers','sub_issuers'):
                if isinstance(i.get(campo),list): recorrer(i[campo])
    for lista in cache.values(): recorrer(lista)
    detalle={'pais':pais,'alias':sorted(nombres),'candidatos':{k:sorted(v) for k,v in candidatos.items()}}
    return tuple(sorted(candidatos)), detalle


def nominal_numista(item):
    valor=item.get('value')
    if isinstance(valor,dict):
        moneda=valor.get('currency') or {}
        codigo=moneda.get('code') if isinstance(moneda,dict) else moneda
        if str(codigo).upper()=='EUR' and valor.get('numeric_value') is not None:
            try: return Decimal(str(valor['numeric_value']))
            except InvalidOperation: pass
    return nominal_euro_titulo(item.get('title',''))


def coincide_anio(item, anio):
    if pd.isna(anio): return False
    try:
        return (item.get('min_year') is None or int(anio)>=int(item['min_year'])) and (item.get('max_year') is None or int(anio)<=int(item['max_year']))
    except (ValueError,TypeError): return True


def candidatos_ficha(items, emisiones, anio, ceca, descripcion):
    if pd.isna(anio): return [], False
    matches=[]
    for item in items:
        ref=int(item['id'])
        for issue in emisiones.get(ref,[]):
            year=issue.get('gregorian_year') or issue.get('year')
            if str(year)!=str(int(anio)): continue
            marca=texto(ceca).upper()
            if marca and str(issue.get('mint_letter') or '').strip().upper()!=marca: continue
            matches.append(ref); break
    # Special designs: only propose candidates; never guess translations.
    candidates = {int(i["id"]): i.get("title", "") for i in items if int(i["id"]) in matches}
    selected = choose(candidates, texto(descripcion))
    return ([selected] + sorted(set(matches)-{selected}) if selected is not None else sorted(set(matches))), selected is not None


def cache_numista(path, params, antes_consulta=None):
    state.pop('numista_error',None)
    clave=json.dumps([path,params],sort_keys=True,ensure_ascii=False)
    with psycopg.connect(os.environ['DATABASE_URL'],connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS numista_cache_v3 (clave TEXT PRIMARY KEY, datos JSONB NOT NULL, fecha TIMESTAMPTZ NOT NULL DEFAULT now())")
            # Preserve cached catalogue data for offline matching.
            cur.execute("SELECT datos FROM numista_cache_v3 WHERE clave=%s",(clave,))
            row=cur.fetchone()
    if row: return row[0]
    if antes_consulta: antes_consulta()
    result=numista_get(path,params,'automatico')
    if result is not None:
        with psycopg.connect(os.environ['DATABASE_URL'],connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO numista_cache_v3(clave,datos) VALUES (%s,%s::jsonb) ON CONFLICT(clave) DO UPDATE SET datos=EXCLUDED.datos,fecha=now()",(clave,json.dumps(result)))
    return result



class PausaNumista(Exception): pass

def run():
    d=consulta("""SELECT c.id,c.pais,c.valor_nominal,c.divisa,c.tipo,c.anio,c.ceca,c.variante FROM catalogo c LEFT JOIN numista_identificaciones n ON n.catalogo_id=c.id WHERE c.tipo='moneda' AND c.valor_nominal>0 AND coalesce(trim(c.referencia_numista),'')='' AND (n.catalogo_id IS NULL OR (n.estado='revision' AND (coalesce(n.metodo,'') NOT IN ('tipo_moneda_v6','tipo_moneda_v7','tipo_moneda_v8') OR (coalesce(n.metodo,'')='tipo_moneda_v6' AND n.candidatos='[]'::jsonb)))) ORDER BY c.pais,c.valor_nominal,c.anio,c.id""")
    grupos={}
    for r in d.itertuples():
        if supported(r.divisa) and pd.notna(r.anio): grupos.setdefault((r.pais.strip(),Decimal(str(r.valor_nominal)),r.divisa.strip(),int(r.anio)//10*10),[]).append(r)
    logging.info('Selección remota: %s fichas elegibles, %s grupos con divisa compatible',len(d),len(grupos))
    estados=consulta("SELECT clave_grupo,estado FROM numista_grupos WHERE estado <> 'error' OR ultima_consulta > now()-interval '24 hours'")
    def clave_de(k): return json.dumps([k[0],str(k[1].normalize()),k[2],'moneda','v8',k[3]],ensure_ascii=False)
    # All selected rows are new or have not been evaluated by this version.
    errores=set(estados.loc[estados.estado=='error','clave_grupo'])
    lote=[(k,v) for k,v in grupos.items() if clave_de(k) not in errores]
    logging.info('Grupos disponibles tras excluir errores recientes: %s',len(lote))
    vinculadas=dudas=omitidos_lote=0
    motivo='Procesamiento finalizado'
    clave=None
    cache_lote={}
    inicio=time.monotonic()
    def antes_consulta():
        if time.monotonic()-inicio >= 3000:
            raise PausaNumista('Tiempo de ejecución agotado; reanudar después')
    def get_lote(path,params):
        k=(path,tuple(sorted(params.items())))
        if k not in cache_lote:
            resultado=cache_numista(path,params,antes_consulta)
            if resultado is not None: cache_lote[k]=resultado
            return resultado
        return cache_lote[k]
    try:
        for pos,((pais,n,divisa,decada),filas) in enumerate(lote):
            clave=None
            antes_consulta()
            clave=json.dumps([pais,str(n.normalize()),divisa,'moneda','v8',decada],ensure_ascii=False)
            ejecutar("""INSERT INTO numista_grupos(clave_grupo,pais,valor_nominal,divisa,tipo,estado,intentos,ultima_consulta) VALUES (%s,%s,%s,%s,'moneda','en_curso',1,NOW()) ON CONFLICT(clave_grupo) DO UPDATE SET estado='en_curso',intentos=numista_grupos.intentos+1,ultima_consulta=NOW(),observaciones=NULL""",(clave,pais,n,divisa))
            logging.info('Grupo %s/%s',pos+1,len(lote))
            denominacion=denomination(n,divisa)
            codigos, diagnostico_emisor=resolver_emisor_euro(pais,antes_consulta)
            state['numista_diagnostico']=diagnostico_emisor
            if not codigos:
                motivo=f'Emisor no inequívoco: {pais}'
                ejecutar("UPDATE numista_grupos SET estado='error',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
                if diagnostico_emisor.get('error'): raise PausaNumista('Consulta de emisores interrumpida')
                omitidos_lote+=1; pass; motivo='Procesamiento finalizado'; continue
            params={'q':denominacion,'lang':'en','count':100,'order':'relevance','object_type':147}
            years=sorted({int(r.anio) for r in filas if pd.notna(r.anio)})
            if years and len(years)==1: params['date']=str(years[0])
            elif years: params['date']=f'{years[0]}-{years[-1]}'
            por_id={}; fallo_busqueda=False
            detalle_fallo=''
            for codigo in codigos:
                encontrados=[]; total=None
                for pagina_busqueda in range(1,26):
                    result=get_lote('types',{**params,'issuer':codigo,'page':pagina_busqueda})
                    if not isinstance(result,dict) or not isinstance(result.get('types'),list) or not isinstance(result.get('count'),int):
                        fallo_busqueda=True; detalle_fallo=state.get('numista_error') or 'Formato inesperado de búsqueda'; break
                    if total is None: total=result['count']
                    detalle_fallo=f'Emisor {codigo}, búsqueda {denominacion}, fecha {params.get("date")}, total {total}, página {pagina_busqueda}'
                    if total!=result['count']: fallo_busqueda=True; break
                    encontrados.extend(result['types'])
                    if len(encontrados)>=total: break
                    if not result['types']: fallo_busqueda=True; break
                if fallo_busqueda or total is None or len(encontrados)!=total or len({i.get('id') for i in encontrados})!=total:
                    fallo_busqueda=True; break
                for i in encontrados:
                    if (i.get('issuer') or {}).get('code') in codigos:
                        por_id[i['id']]=i
            if fallo_busqueda:
                motivo='Búsqueda incompleta: '+(detalle_fallo or 'Paginación o recuento no verificable'); ejecutar("UPDATE numista_grupos SET estado='error',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
                state['numista_diagnostico']={**diagnostico_emisor,'error':motivo}
                if state.get('numista_error'): raise PausaNumista('Consulta remota interrumpida')
                omitidos_lote+=1; pass; motivo='Lote finalizado'; continue
            todos=list(por_id.values())
            aliases={ 'alemania':{'alemania','alemania, republica federal de','germany','germany, federal republic of'}, 'espana':{'espana','spain'}, 'francia':{'francia','france'} }
            nombres=aliases.get(normalizar_numista(pais),{normalizar_numista(pais)})
            items=[i for i in todos if (nominal_numista(i)==n if divisa.upper()=='EUR' else nominal_matches(i,n,divisa)) and (i.get('issuer') or {}).get('code') in codigos]
            # Never auto-link if an unverified title from the same issuer could hide another type.
            incierto=any((i.get('issuer') or {}).get('code') in codigos and (nominal_numista(i) is None if divisa.upper()=='EUR' else not nominal_matches(i,n,divisa)) for i in todos)
            emisiones={}; fallo=False
            items=[i for i in items if any(pd.notna(r.anio) and (i.get('min_year') is None or int(r.anio)>=i['min_year']) and (i.get('max_year') is None or int(r.anio)<=i['max_year']) for r in filas)]
            if len(items)>100:
                motivo=f'Demasiados candidatos ({len(items)}); prueba detenida para ahorrar consultas'; ejecutar("UPDATE numista_grupos SET estado='error',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
                omitidos_lote+=1; pass; motivo='Procesamiento finalizado'; continue
            for i in items:
                if not any(pd.notna(r.anio) and (i.get('min_year') is None or int(r.anio)>=i['min_year']) and (i.get('max_year') is None or int(r.anio)<=i['max_year']) for r in filas): continue
                ref=int(i['id']); issues=get_lote(f'types/{ref}/issues',{'lang':'es'})
                if not isinstance(issues,list): fallo=True; break
                if not issues: incierto=True
                emisiones[ref]=issues
            if fallo:
                motivo=state.get('numista_error','Formato inesperado de emisiones')
                ejecutar("UPDATE numista_grupos SET estado='error',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
                state['numista_diagnostico']={**diagnostico_emisor,'error':motivo}
                if state.get('numista_error'): raise PausaNumista('Consulta remota interrumpida')
                omitidos_lote+=1; pass; motivo='Lote finalizado'; continue
            with psycopg.connect(os.environ['DATABASE_URL'],connect_timeout=15) as conn:
                with conn.cursor() as cur:
                    cur.execute('SELECT id FROM numista_grupos WHERE clave_grupo=%s',(clave,)); gid=cur.fetchone()[0]
                    for r in filas:
                        matches, claro=candidatos_ficha(items,emisiones,r.anio,r.ceca,' '.join(filter(None, [pais.split('(',1)[1].rstrip(')') if '(' in pais else '', texto(r.variante)])))
                        # Unparsed types only block a match if their date range overlaps.
                        incierto_ficha=any((nominal_numista(i) is None if divisa.upper()=='EUR' else not nominal_matches(i,n,divisa)) and coincide_anio(i,r.anio) for i in todos)
                        claro=False  # All new candidates pass the same offline validation before linking.
                        estado='confirmada' if claro else 'revision'
                        cur.execute("SELECT referencia_numista FROM catalogo WHERE id=%s FOR UPDATE",(int(r.id),)); actual=cur.fetchone()
                        if not actual or (actual[0] or '').strip(): continue
                        cur.execute("INSERT INTO numista_identificaciones(catalogo_id,grupo_id,estado,referencia_propuesta,referencia_confirmada,candidatos,metodo) VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s) ON CONFLICT(catalogo_id) DO UPDATE SET grupo_id=EXCLUDED.grupo_id,estado=EXCLUDED.estado,referencia_propuesta=EXCLUDED.referencia_propuesta,referencia_confirmada=EXCLUDED.referencia_confirmada,candidatos=EXCLUDED.candidatos,metodo=EXCLUDED.metodo WHERE numista_identificaciones.estado='revision' AND (jsonb_array_length(EXCLUDED.candidatos)>0 OR jsonb_array_length(numista_identificaciones.candidatos)=0)",(int(r.id),gid,estado,str(matches[0]) if claro or len(matches)==1 else None,str(matches[0]) if claro else None,json.dumps(matches),'tipo_moneda_v8'))
                        if cur.rowcount!=1: continue
                        if claro:
                            cur.execute('UPDATE catalogo SET referencia_numista=%s WHERE id=%s',(str(matches[0]),int(r.id))); vinculadas+=1
                        else: dudas+=1
                    cur.execute("UPDATE numista_grupos SET estado='procesado',observaciones=NULL WHERE id=%s",(gid,))
            state['numista_diagnostico']={'resultados':len(todos),'tipos_compatibles':len(items),'emisiones_consultadas':{str(k):len(v) for k,v in emisiones.items()},'titulos':[{'id':i.get('id'),'titulo':i.get('title'),'emisor':(i.get('issuer') or {}).get('code')} for i in todos], 'ejemplos_emisiones':{str(k):v[:2] for k,v in emisiones.items()},'codigos_emisor':list(codigos),'titulos_inciertos':incierto,'titulos_no_interpretados':[i.get('title') for i in todos if (i.get('issuer') or {}).get('code') in codigos and (nominal_numista(i) is None if divisa.upper()=='EUR' else not nominal_matches(i,n,divisa))]}
            pass
    except PausaNumista as e:
        motivo=str(e)
        if clave:
            try: ejecutar("UPDATE numista_grupos SET estado='en_curso',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
            except Exception: logging.error("No se pudo registrar la pausa")
    except Exception as e:
        logging.error('Fallo interno: %s',type(e).__name__)
        motivo='Error interno: '+type(e).__name__
        if clave:
            try: ejecutar("UPDATE numista_grupos SET estado='error',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
            except Exception: pass
        raise SystemExit(1)
    logging.info('Motivo de finalización: %s',motivo)
    logging.info('Fin: %s vinculadas, %s para revisión, %s grupos omitidos',vinculadas,dudas,omitidos_lote)


def cache_index(rows):
    types, issues = {}, {}
    for key, data in rows:
        path, params = json.loads(key)
        if path == 'types' and isinstance(data, dict):
            for item in data.get('types', []):
                types[int(item['id'])] = item
        elif re.fullmatch(r'types/\d+/issues', path) and isinstance(data, list) and data:
            issues[int(path.split('/')[1])] = data
    return types, issues


def offline_choice(row, types, issues):
    from numista_match import special
    refs = {int(x) for x in (row['candidatos'] or [])}
    if not refs or not refs <= types.keys() or not refs <= issues.keys(): return None
    if not row['anio'] or not row['valor_nominal']: return None
    n = Decimal(str(row['valor_nominal']))
    marca = (row['ceca'] or '').strip().upper()
    pais = row['pais'] or ''
    desc = ' '.join(filter(None, [pais.split('(',1)[1].rstrip(')') if '(' in pais else '', row['variante'], row['descripcion']]))
    candidates = {}
    for ref in refs:
        item = types[ref]
        if not (nominal_numista(item)==n if row['divisa'].upper()=='EUR' else nominal_matches(item,n,row['divisa'])): return None
        if not any(str(e.get('gregorian_year') or e.get('year'))==str(int(row['anio'])) and (not marca or str(e.get('mint_letter') or '').strip().upper()==marca) for e in issues[ref]): return None
        candidates[ref] = item.get('title','')
    if not all(candidates.values()): return None
    selected = choose(candidates, desc)
    if selected is None: return None
    # Without a description, only ordinary circulation types are safe enough.
    if not desc.strip() and (types[selected].get('object_type') or {}).get('id') != 1: return None
    if special(candidates[selected]): return None
    # Verify issuer independently of the candidate list; unknown aliases stay in review.
    from numista_match import norm
    aliases = {'alemania':'germany federal republic of','brasil':'brazil','croacia':'croatia','dinamarca':'denmark','hungria':'hungary','japon':'japan','noruega':'norway','polonia':'poland','suecia':'sweden','tailandia':'thailand','turquia':'turkey','francia':'france','finlandia':'finland','espana':'spain','italia':'italy','paises bajos':'netherlands'}
    country = norm(pais.split('(',1)[0])
    item = types[selected]
    if norm((item.get('issuer') or {}).get('name','')) != aliases.get(country,country): return None
    if item.get('category') != 'coin': return None
    if (item.get('object_type') or {}).get('id') not in (1,2): return None
    if not coincide_anio(item,row['anio']): return None
    return selected


def run_offline():
    from psycopg.rows import dict_row
    with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT clave, datos FROM numista_cache_v3 ORDER BY fecha')
            types, issues = cache_index(cur.fetchall())
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT c.id,c.pais,c.anio,c.ceca,c.valor_nominal,c.divisa,c.variante,c.descripcion,n.candidatos FROM catalogo c JOIN numista_identificaciones n ON n.catalogo_id=c.id WHERE c.tipo='moneda' AND n.estado='revision' AND coalesce(trim(c.referencia_numista),'')='' ORDER BY c.id""")
            rows=cur.fetchall()
    proposals=[(r,offline_choice(r,types,issues)) for r in rows]
    count=0
    dry=os.environ.get('NUMISTA_APPLY_OFFLINE','1')!='1'
    for row,ref in proposals:
        if ref is None: continue
        logging.info('Propuesta local: ficha %s -> %s',row['id'],ref)
        if dry: count+=1; continue
        with psycopg.connect(os.environ['DATABASE_URL'],connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT referencia_numista,pais,anio,ceca,valor_nominal,divisa,variante,descripcion,tipo FROM catalogo WHERE id=%s FOR UPDATE',(row['id'],))
                actual=cur.fetchone()
                if not actual or (actual[0] or '').strip() or actual[-1]!='moneda': continue
                if tuple(actual[1:-1]) != tuple(row[k] for k in ('pais','anio','ceca','valor_nominal','divisa','variante','descripcion')): continue
                cur.execute("""UPDATE numista_identificaciones SET estado='confirmada', referencia_propuesta=%s, referencia_confirmada=%s, metodo='cache_local_v1' WHERE catalogo_id=%s AND estado='revision' AND candidatos=%s::jsonb""",(str(ref),str(ref),row['id'],json.dumps(row['candidatos'])))
                if cur.rowcount!=1: continue
                cur.execute('UPDATE catalogo SET referencia_numista=%s WHERE id=%s',(str(ref),row['id']))
                count+=1
    logging.info('Modo local: %s fichas examinadas, %s %s, 0 consultas API',len(rows),count,'propuestas' if dry else 'vinculadas')

if __name__ == '__main__':
    # Session-level lock on a direct connection, not a transaction pooler.
    with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=15, autocommit=True) as lock:
        if not lock.execute('SELECT pg_try_advisory_lock(713826)').fetchone()[0]:
            raise SystemExit('Ya hay un motor activo')
        run_offline()
        if os.environ.get('NUMISTA_APPLY_OFFLINE','1') == '1':
            run()
            run_offline()
        logging.info('Consultas remotas realizadas: %s', remote_calls)
