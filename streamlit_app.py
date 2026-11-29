import hmac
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
    for i,r in df.iterrows():
        a=[texto(v) for v in r]; a+=['']*(12-len(a))
        if i==0 or (dani and i<3): continue
        orden,pais,fecha=a[1:4]
        if not pais or not fecha or pais.lower() in ('pais','moneda') or fecha.lower() in ('año','total:') or pais.lower().startswith(('total','número de monedas','valor medio')): continue
        if not orden: avisos.append({'Fila':i+1,'Motivo':'Sin número de orden; revisar','Datos':' | '.join(a)})
        if dani:
            q=numero(a[4]); nominal=a[5]; divisa=a[6]; comentario=a[8]; propietarios=[('Dani',q)]
            tipo='Billete' if 'billete' in orden.lower() or 'billete' in divisa.lower() else 'Moneda'
            if not nominal or not divisa or q is None or q==0:
                avisos.append({'Fila':i+1,'Motivo':'Cantidad o denominación incompleta','Datos':' | '.join(a)}); continue
        else:
            tipo='Moneda'; comentario=a[7]; valores=[v for v in a[4:7] if v]
            if not valores: 
                if a[9]: avisos.append({'Fila':i+1,'Motivo':'Repetidas sin denominación','Datos':' | '.join(a)})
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
                if q is None: avisos.append({'Fila':i+1,'Motivo':'Cantidad de repetidas no válida','Datos':' | '.join(a)})
                elif q: propietarios.append(('Repetidas',q))
        for propietario,q in propietarios:
            piezas.append({'Fila':i+1,'Referencia':orden,'Colección':propietario,'País':pais,'Año / ceca':fecha,'Tipo':tipo,'Nominal':nominal,'Divisa':divisa,'Cantidad':q,'Comentarios':comentario})
    return pd.DataFrame(piezas),pd.DataFrame(avisos)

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
        d,a=analizar(archivo.getvalue())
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
st.info('Modo previsualización: no se escribe ningún dato en Neon.')
