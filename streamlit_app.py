import hmac
import hashlib
import json
from decimal import Decimal, InvalidOperation
import re
from io import BytesIO
import pandas as pd
import streamlit as st
import psycopg

st.set_page_config(page_title='Colección numismática', layout='wide')
st.markdown('''<style>.stApp {background:#fff;color:#172033} [data-testid="stSidebar"] {background:#f5f7fa} [data-testid="stMetric"] {border:1px solid #e1e6ed;border-radius:12px;padding:16px} .block-container {padding-top:2rem}</style>''', unsafe_allow_html=True)

def texto(v):
    return '' if pd.isna(v) else str(v).strip()

def numero(v):
    s=texto(v).replace(',','.')
    try:
        n=float(s)
        return int(n) if n.is_integer() and n>=0 else None
    except ValueError:
        return None

def analizar(data):
    df=pd.read_excel(BytesIO(data),engine='odf',header=None)
    encabezado=[texto(v).lower() for v in df.iloc[0]]
    dani='nº de copias' in encabezado
    if not dani and not {'trini','javi','laura'}.issubset(encabezado):
        raise ValueError('Formato no reconocido')
    piezas=[]; avisos=[]
    originales={}
    for i,r in df.iterrows():
        a=[texto(v) for v in r]; a+=['']*(12-len(a))
        if i==0 or (dani and i<3): continue
        orden,pais,fecha=a[1:4]
        if not pais or not fecha or pais.lower() in ('pais','moneda') or fecha.lower() in ('año','total:') or pais.lower().startswith(('total','número de monedas','valor medio')): continue
        originales[i+1]=[texto(v) for v in r]
        if dani and a[1:9]==list('BILLETES'): continue
        if not orden and not (not dani and (pais,fecha) in [('Grecia','2019'),('Alemania','2012 A')]): avisos.append({'Fila':i+1,'Motivo':'Sin número de orden; revisar','Datos':' | '.join(a)})
        if dani:
            q=numero(a[4]); nominal=a[5]; divisa=a[6]; comentario=a[8]; propietarios=[('Dani',q)]
            if orden=='Billete' and pais=='Reino Unido' and fecha=='2018' and nominal=='20' and divisa=='Libras' and q is None: q=1; propietarios=[('Dani',q)]
            if orden=='Billete' and pais=='España' and fecha=='1992' and nominal=='2000' and not divisa: divisa='Pesetas'
            tipo='Billete' if 'billete' in orden.lower() or 'billete' in divisa.lower() else 'Moneda'
            if not nominal or not divisa or q is None or q==0:
                avisos.append({'Fila':i+1,'Motivo':'Cantidad o denominación incompleta','Datos':' | '.join(a)}); continue
        else:
            tipo='Moneda'; comentario=a[7]; valores=[v for v in a[4:7] if v]
            if not valores: 
                if a[9]: avisos.append({'Fila':i+1,'Motivo':'Repetidas sin denominación','Datos':' | '.join(a)})
                continue
            if orden=='p41' and fecha=='2000' and a[4:7]==['1 pts.','2 pts.',''] and not a[9]:
                for propietario,nominal in [('Trini','1'),('Javi','2')]:
                    piezas.append({'Fila':i+1,'Referencia':orden,'Colección':propietario,'País':pais,'Año / ceca':fecha,'Tipo':tipo,'Nominal':nominal,'Divisa':'Pesetas','Cantidad':1,'Comentarios':comentario})
                continue
            if len(set(valores))>1:
                avisos.append({'Fila':i+1,'Motivo':'Denominaciones distintas entre propietarios','Datos':' | '.join(a)}); continue
            m=re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*(pts?\.?|€)?',valores[0],re.I)
            if not m:
                avisos.append({'Fila':i+1,'Motivo':'Denominación no reconocida','Datos':' | '.join(a)}); continue
            nominal=m.group(1); divisa='Pesetas' if (m.group(2) or '').lower().startswith('pt') else 'EUR'
            propietarios=[(p,1) for p,v in zip(['Trini','Javi','Laura'],a[4:7]) if v]
            if a[9]:
                q=numero(a[9]);
                if a[9]=='ç' and ((orden=='187' and pais=='Estonia (X aniversario del Euro)' and fecha=='2012') or (orden=='1188' and pais=='Italia' and fecha=='2012')): q=0
                if q is None: avisos.append({'Fila':i+1,'Motivo':'Cantidad de repetidas no válida','Datos':' | '.join(a)})
                elif q: propietarios.append(('Repetidas',q))
        for propietario,q in propietarios:
            piezas.append({'Fila':i+1,'Referencia':orden,'Colección':propietario,'País':pais,'Año / ceca':fecha,'Tipo':tipo,'Nominal':nominal,'Divisa':divisa,'Cantidad':q,'Comentarios':comentario})
    return pd.DataFrame(piezas),pd.DataFrame(avisos),originales


APROBADOS = ['4d377ed93028f292f5d9b9dfd73280285fb1e9ff20b8af1a2e5ffbe746e62ec8', '79f1e8951dc56741806abebae4d508f91bcc2f0bedde061e6f7a73313711fb0e']

def guardar(archivo, d, originales):
    huella=hashlib.sha256(archivo.getvalue()).hexdigest()
    if huella not in APROBADOS: raise ValueError('Archivo no validado')
    with psycopg.connect(st.secrets['DATABASE_URL'],connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(713824)")
            cur.execute("SELECT id FROM importaciones WHERE hash_archivo=%s",(huella,))
            if cur.fetchone(): return False
            cur.execute("INSERT INTO importaciones(nombre_archivo,hash_archivo) VALUES (%s,%s) RETURNING id",(archivo.name,huella))
            imp=cur.fetchone()[0]
            cur.execute('SELECT nombre,id FROM colecciones'); colecciones=dict(cur.fetchall())
            registros={}; contadores={}; cache={}; inventario=[]
            for r in d.to_dict('records'):
                fila=int(r['Fila'])
                if fila not in registros:
                    cur.execute('INSERT INTO registros_originales(importacion_id,hoja,fila,datos_originales) VALUES (%s,%s,%s,%s::jsonb) RETURNING id',(imp,'Hoja 1',fila,json.dumps(originales[fila],ensure_ascii=False)))
                    registros[fila]=cur.fetchone()[0]; contadores[fila]=0
                fecha=r['Año / ceca']; m=re.fullmatch(r'(\d{4})(?:\s+([A-Za-z]+))?',fecha)
                anio=int(m.group(1)) if m else None; ceca=m.group(2) if m else None
                try:
                    nominal=Decimal(r['Nominal'].replace(',','.'))
                    if not nominal.is_finite(): nominal=None
                except InvalidOperation: nominal=None
                clave=(r['Tipo'].lower(),r['País'],anio,fecha,ceca,nominal,r['Divisa'],r['Nominal'])
                # Agrupar únicamente ejemplares de la misma fila y denominación;
                # no fusionar variantes distintas sin identificación numismática.
                k=(fila,clave)
                if k not in cache:
                    cur.execute('INSERT INTO catalogo(tipo,pais,anio,anio_original,ceca,valor_nominal,divisa,denominacion_original) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id',clave)
                    cache[k]=cur.fetchone()[0]
                for _ in range(int(r['Cantidad'])):
                    contadores[fila]+=1
                    inventario.append((cache[k],colecciones[r['Colección']],registros[fila],contadores[fila],r['Comentarios']))
            cur.executemany('INSERT INTO inventario(catalogo_id,coleccion_id,registro_original_id,numero_ejemplar,comentarios) VALUES (%s,%s,%s,%s,%s)',inventario)
            cur.execute('SELECT c.nombre,count(*) FROM inventario i JOIN colecciones c ON c.id=i.coleccion_id JOIN registros_originales r ON r.id=i.registro_original_id WHERE r.importacion_id=%s GROUP BY c.nombre',(imp,))
            if dict(cur.fetchall()) != {k:int(v) for k,v in d.groupby('Colección').Cantidad.sum().items()}: raise RuntimeError('Recuento incorrecto')
            cur.execute("UPDATE importaciones SET estado='completada',registros_importados=%s WHERE id=%s",(len(inventario),imp))
    return True

if not st.session_state.get('autenticado',False):
    st.title('Colección numismática')
    with st.form('login'):
        u=st.text_input('Usuario'); p=st.text_input('Contraseña',type='password')
        if st.form_submit_button('Entrar'):
            if hmac.compare_digest(u.encode(),str(st.secrets['APP_USER']).encode()) and hmac.compare_digest(p.encode(),str(st.secrets['APP_PASSWORD']).encode()):
                st.session_state.autenticado=True; st.rerun()
            else: st.error('Usuario o contraseña incorrectos')
    st.stop()
with st.sidebar:
    st.title('Numismática')
    pagina=st.radio('Navegación',['Inicio','Colecciones','Catálogo','Añadir moneda','Importar','Estadísticas'],index=4)
    if st.button('Cerrar sesión'):
        st.session_state.clear(); st.rerun()
if pagina!='Importar':
    st.title(pagina); st.info('Sección pendiente de desarrollo.'); st.stop()
st.title('Importar colección')
st.caption('Revisa tus archivos antes de incorporarlos al catálogo.')
archivos=st.file_uploader('Archivos originales ODS',type=['ods'],accept_multiple_files=True)
for archivo in archivos:
    st.subheader(archivo.name)
    try:
        d,a,originales=analizar(archivo.getvalue())
    except Exception as e:
        st.error(f'No se pudo interpretar el archivo ({type(e).__name__}).'); continue
    if d.empty: st.warning('No se encontraron piezas'); continue
    c=st.columns(3); c[0].metric('Ejemplares detectados',int(d.Cantidad.sum())); c[1].metric('Filas de origen',d.Fila.nunique()); c[2].metric('Avisos',len(a))
    st.dataframe(d.groupby('Colección',as_index=False).Cantidad.sum(),hide_index=True,use_container_width=True)
    filtro=st.multiselect('Filtrar colecciones',sorted(d['Colección'].unique()),default=sorted(d['Colección'].unique()),key=archivo.name)
    st.dataframe(d[d['Colección'].isin(filtro)],hide_index=True,use_container_width=True)
    if not a.empty:
        with st.expander('Registros que requieren revisión',expanded=True): st.dataframe(a,hide_index=True,use_container_width=True)
    st.download_button('Descargar previsualización CSV',d.to_csv(index=False).encode('utf-8-sig'),file_name=archivo.name+'.csv',key='csv'+archivo.name)
    huella=hashlib.sha256(archivo.getvalue()).hexdigest()
    if huella not in APROBADOS: st.warning('Este archivo no coincide exactamente con los originales revisados. No se permite guardar.')
    elif not a.empty: st.warning('Resuelve los avisos antes de guardar.')
    else:
        confirmado=st.checkbox('Confirmo el inventario completo de este archivo',key='confirm'+huella)
        if st.button('Importar a la base de datos',key='guardar'+huella,disabled=not confirmado):
            try:
                with st.spinner('Guardando inventario…'):
                    ok=guardar(archivo,d,originales)
                if ok: st.success(f'Importación completada: {int(d.Cantidad.sum())} ejemplares verificados.')
                else: st.info('Este archivo ya está importado. No se ha duplicado el inventario.')
            except Exception as e: st.error(f'Importación cancelada; no se han guardado cambios ({type(e).__name__}).')

