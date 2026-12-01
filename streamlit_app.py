import hmac
import time
import logging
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

def consulta(sql, params=()):
    with psycopg.connect(st.secrets['DATABASE_URL'], connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])

def fmt(n):
    return f'{int(n):,}'.replace(',', '.')

def ejecutar(sql, params=()):
    with psycopg.connect(st.secrets['DATABASE_URL'], connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if cur.rowcount != 1: raise ValueError('Registro no encontrado o modificado')


def campos_ficha(k=None):
    def v(c):
        x = None if k is None else k[c]
        return '' if x is None or pd.isna(x) else str(x)
    tipo=st.selectbox('Tipo de pieza',['moneda','billete'],index=int(v('tipo')=='billete'))
    pais=st.text_input('País',v('pais')).strip()
    fecha=st.text_input('Año / ceca original',v('anio_original')).strip()
    anio=st.text_input('Año numérico',v('anio')).strip()
    ceca=st.text_input('Ceca',v('ceca')).strip()
    nominal=st.text_input('Valor nominal',v('denominacion_original')).strip()
    divisa=st.text_input('Divisa',v('divisa')).strip()
    variante=st.text_input('Variante',v('variante'))
    descripcion=st.text_area('Descripción',v('descripcion'))
    return tipo,pais,fecha,anio,ceca,nominal,divisa,variante,descripcion


def validar_ficha(campos):
    tipo,pais,fecha,anio,ceca,nominal,divisa,variante,descripcion=campos
    if not pais or not nominal or not divisa: raise ValueError('Completa país, nominal y divisa')
    n=Decimal(nominal.replace(',','.'))
    if not n.is_finite() or n<=0: raise ValueError('Nominal no válido')
    return tipo,pais,fecha or None,int(anio) if anio else None,ceca or None,n,nominal,divisa,variante,descripcion


def alta_ui():
    colecciones=consulta('SELECT id,nombre FROM colecciones ORDER BY nombre')
    nombres=dict(zip(colecciones.id,colecciones.nombre))
    modo=st.radio('Tipo de alta',['Ficha existente','Ficha nueva'],horizontal=True)
    fid=None
    if modo=='Ficha existente':
        q=st.text_input('Buscar ficha por país, año o nominal')
        if not q.strip(): st.info('Introduce un término para buscar.'); return
        d=consulta("SELECT id,concat_ws(' · ',pais,anio_original,denominacion_original,divisa) AS etiqueta FROM catalogo WHERE concat_ws(' ',pais,anio_original,denominacion_original,divisa) ILIKE %s ORDER BY pais,anio,id LIMIT 200",('%'+q+'%',))
        if d.empty: st.info('Sin resultados'); return
        etiquetas=dict(zip(d.id,d.etiqueta))
        fid=st.selectbox('Ficha',d.id.tolist(),format_func=lambda x:f'{etiquetas[x]} (#{x})')
    with st.form('alta_manual'):
        campos=campos_ficha() if modo=='Ficha nueva' else None
        cid=st.selectbox('Colección',list(nombres),format_func=nombres.get)
        cantidad=st.number_input('Ejemplares',1,1000,1)
        comentario=st.text_area('Comentarios')
        if st.form_submit_button('Guardar ejemplares'):
            try:
                with psycopg.connect(st.secrets['DATABASE_URL'],connect_timeout=15) as conn:
                    with conn.cursor() as cur:
                        if campos is not None:
                            cur.execute('INSERT INTO catalogo(tipo,pais,anio_original,anio,ceca,valor_nominal,denominacion_original,divisa,variante,descripcion) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id',validar_ficha(campos)); fid=cur.fetchone()[0]
                        cur.executemany('INSERT INTO inventario(catalogo_id,coleccion_id,comentarios) VALUES (%s,%s,%s)',[(int(fid),int(cid),comentario)]*int(cantidad))
                st.success(f'{cantidad} ejemplares guardados.')
            except Exception as e: st.error(f'Alta cancelada ({type(e).__name__}). Comprueba los campos.')


def storage():
    import boto3
    from botocore.config import Config
    return boto3.client('s3',endpoint_url=st.secrets['AWS_ENDPOINT_URL_S3'],aws_access_key_id=st.secrets['AWS_ACCESS_KEY_ID'],aws_secret_access_key=st.secrets['AWS_SECRET_ACCESS_KEY'],region_name=st.secrets['AWS_REGION'],config=Config(signature_version='s3v4',s3={'addressing_style':'path'},request_checksum_calculation='when_required',response_checksum_validation='when_required'))


def gestionar_ficha(fid,k,ejemplares):
    with st.expander('Editar ficha común'):
        st.warning('Los cambios afectan a todos los ejemplares de esta ficha.')
        with st.form(f'editar_ficha_{fid}'):
            campos=campos_ficha(k)
            confirmar=st.checkbox('Confirmo el cambio de la ficha común')
            if st.form_submit_button('Guardar ficha'):
                if not confirmar: st.warning('Confirma el cambio.')
                else:
                    try:
                        ejecutar('UPDATE catalogo SET tipo=%s,pais=%s,anio_original=%s,anio=%s,ceca=%s,valor_nominal=%s,denominacion_original=%s,divisa=%s,variante=%s,descripcion=%s WHERE id=%s',(*validar_ficha(campos),int(fid)))
                        st.rerun()
                    except Exception as e: st.error(f'No se guardó ({type(e).__name__}).')
    if ejemplares.empty: return
    etiquetas={r['id']:f"#{r['id']} · {r['Colección']}" for r in ejemplares.to_dict('records')}
    eid=int(st.selectbox('Seleccionar ejemplar físico',list(etiquetas),format_func=etiquetas.get,key=f'ej_{fid}'))
    i=consulta('SELECT * FROM inventario WHERE id=%s',(eid,)).iloc[0]
    cs=consulta('SELECT id,nombre FROM colecciones ORDER BY nombre'); nombres=dict(zip(cs.id,cs.nombre))
    def v(c): return '' if pd.isna(i[c]) else str(i[c])
    with st.expander('Editar o trasladar ejemplar'):
        with st.form(f'editar_ej_{eid}'):
            cid=st.selectbox('Colección de destino',list(nombres),index=list(nombres).index(i.coleccion_id),format_func=nombres.get)
            conservacion=st.text_input('Conservación',v('estado_conservacion'))
            procedencia=st.text_input('Procedencia',v('procedencia'))
            ubicacion=st.text_input('Ubicación',v('ubicacion'))
            comentarios=st.text_area('Comentarios',v('comentarios'))
            if st.form_submit_button('Guardar ejemplar'):
                try:
                    ejecutar('UPDATE inventario SET coleccion_id=%s,estado_conservacion=%s,procedencia=%s,ubicacion=%s,comentarios=%s WHERE id=%s',(int(cid),conservacion,procedencia,ubicacion,comentarios,eid)); st.rerun()
                except Exception as e: st.error(f'No se guardó ({type(e).__name__}).')
    with st.expander('Fotografías del ejemplar'):
        fotos=consulta('SELECT tipo,ruta_storage FROM fotografias WHERE inventario_id=%s ORDER BY id',(eid,))
        for r in fotos.itertuples():
            try:
                body=storage().get_object(Bucket=st.secrets['AWS_BUCKET'],Key=r.ruta_storage)['Body']
                try: st.image(body.read(),caption=r.tipo,width=240)
                finally: body.close()
            except Exception: st.warning('No se pudo recuperar una fotografía.')
        lado=st.selectbox('Cara',['anverso','reverso','canto','otra'],key=f'lado_{eid}')
        foto=st.file_uploader('Seleccionar fotografía',type=['jpg','jpeg','png'],key=f'foto_{eid}')
        if foto and st.button('Guardar fotografía',key=f'subir_{eid}'):
            import uuid
            from PIL import Image,ImageOps
            ruta=f'ejemplares/{eid}/{uuid.uuid4()}.jpg'; subido=False
            try:
                with Image.open(foto) as im:
                    im=ImageOps.exif_transpose(im).convert('RGB'); im.thumbnail((1600,1600)); buf=BytesIO(); im.save(buf,format='JPEG',quality=85)
                storage().put_object(Bucket=st.secrets['AWS_BUCKET'],Key=ruta,Body=buf.getvalue(),ContentType='image/jpeg'); subido=True
                ejecutar('INSERT INTO fotografias(inventario_id,tipo,ruta_storage) VALUES (%s,%s,%s)',(eid,lado,ruta))
            except Exception as e:
                # Preserve the object if the database commit outcome is uncertain.
                st.error(f'No se pudo confirmar la fotografía ({type(e).__name__}).')
            else: st.rerun()
    with st.expander('Valoración económica del ejemplar'):
        historial=consulta('SELECT fecha_valoracion,valor_estimado,divisa,fuente,comentarios FROM valoraciones WHERE inventario_id=%s ORDER BY fecha_valoracion DESC,id DESC',(eid,))
        st.dataframe(historial,hide_index=True)
        with st.form(f'valoracion_{eid}'):
            importe=st.number_input('Valor estimado (EUR)',min_value=0.0,step=0.5)
            fuente=st.text_input('Fuente de la valoración')
            notas=st.text_area('Observaciones de valoración')
            fecha=st.date_input('Fecha de valoración')
            if st.form_submit_button('Guardar valoración'):
                if not fuente.strip(): st.warning('Indica la fuente, incluso si es una estimación propia.')
                else:
                    try:
                        ejecutar('INSERT INTO valoraciones(inventario_id,valor_estimado,divisa,fuente,fecha_valoracion,comentarios) VALUES (%s,%s,%s,%s,%s,%s)',(eid,Decimal(str(importe)),'EUR',fuente,fecha,notas))
                        st.rerun()
                    except Exception: st.error('No se pudo guardar la valoración.')
    with st.expander('Eliminar ejemplar'):
        st.warning('Elimina únicamente este ejemplar. No elimina la ficha común.')
        if st.checkbox(f'Confirmo eliminar el ejemplar #{eid}',key=f'confirm_del_{eid}'):
            if st.button('Eliminar definitivamente',key=f'del_{eid}'):
                try:
                    ejecutar('DELETE FROM inventario WHERE id=%s AND NOT EXISTS (SELECT 1 FROM fotografias WHERE inventario_id=%s) AND NOT EXISTS (SELECT 1 FROM valoraciones WHERE inventario_id=%s)',(eid,eid,eid)); st.rerun()
                except Exception: st.error('No eliminado. Los ejemplares con fotografías o valoraciones están protegidos.')


def colecciones_ui(resumen):
    st.caption('Gestiona el inventario de cada propietario.')
    nombres=resumen.nombre.tolist()
    for col,r in zip(st.columns(len(nombres)),resumen.itertuples()):
        with col:
            with st.container(border=True):
                st.markdown('**'+r.nombre+'**')
                st.metric('Ejemplares',fmt(r.ejemplares))
                if st.button('Consultar',key='coleccion_'+r.nombre):
                    st.session_state['coleccion_activa']=r.nombre
    if st.session_state.get('coleccion_activa') not in nombres:
        st.session_state['coleccion_activa']=nombres[0]
    nombre=st.selectbox('Colección seleccionada',nombres,key='coleccion_activa')
    d=consulta("""SELECT i.id AS ejemplar,k.id AS ficha,k.pais,k.anio_original,k.tipo,k.denominacion_original,k.divisa,k.ceca,k.variante,i.estado_conservacion,i.procedencia,i.ubicacion,i.comentarios,
        v.valor_estimado,v.divisa AS divisa_valor,v.fecha_valoracion
        FROM inventario i JOIN catalogo k ON k.id=i.catalogo_id JOIN colecciones c ON c.id=i.coleccion_id
        LEFT JOIN LATERAL (SELECT valor_estimado,divisa,fecha_valoracion FROM valoraciones WHERE inventario_id=i.id ORDER BY fecha_valoracion DESC NULLS LAST,id DESC LIMIT 1) v ON TRUE
        WHERE c.nombre=%s ORDER BY k.pais,k.anio NULLS LAST,i.id""",(nombre,))
    st.subheader(nombre)
    eur=d[(d.divisa_valor=='EUR') & d.valor_estimado.notna()]
    cols=st.columns(4)
    cols[0].metric('Fichas',fmt(d.ficha.nunique()))
    cols[1].metric('Países / etiquetas',fmt(d.pais.nunique()))
    cols[2].metric('Billetes',fmt((d.tipo=='billete').sum()))
    cols[3].metric('Valor registrado (EUR)',f'{eur.valor_estimado.sum():,.2f}' if len(eur) else 'Sin valorar')
    st.caption(f'{len(eur)} de {len(d)} ejemplares con última valoración estimada en EUR. No es una tasación de toda la colección.')
    t1,t2,t3=st.tabs(['Resumen','Inventario y exportación','Completar con repetidas'])
    with t1:
        if not d.empty:
            st.bar_chart(d.groupby('pais').size().sort_values(ascending=False).head(15))
            st.dataframe(d.groupby(['pais','tipo']).size().reset_index(name='Ejemplares'),hide_index=True)
        else: st.info('Colección vacía.')
    with t2:
        filtro=st.multiselect('Países',sorted(d.pais.unique()),key='paises_coleccion_'+nombre)
        vista=d[d.pais.isin(filtro)] if filtro else d
        st.dataframe(vista,hide_index=True,use_container_width=True)
        buf=BytesIO()
        # Avoid spreadsheet formula injection from imported or user-entered text.
        export=vista.copy()
        for c in export.select_dtypes(include=['object','string']).columns:
            export[c]=export[c].map(lambda x: "'"+x if isinstance(x,str) and x.lstrip().startswith(('=','+','-','@')) else x)
        with pd.ExcelWriter(buf,engine='openpyxl') as writer:
            export.to_excel(writer,index=False,sheet_name='Inventario')
        st.download_button('Descargar inventario Excel',buf.getvalue(),file_name=f'{nombre}.xlsx',mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    with t3:
        if nombre=='Repetidas':
            st.info('Selecciona una colección de propietario para buscar ejemplares disponibles.'); return
        st.caption('Coincidencias por ficha común. No se consideran equivalentes fichas distintas sin verificar sus variantes.')
        disponibles=consulta("""SELECT k.id AS ficha,k.pais,k.anio_original,k.denominacion_original,k.divisa,count(*) AS disponibles
            FROM inventario i JOIN catalogo k ON k.id=i.catalogo_id JOIN colecciones c ON c.id=i.coleccion_id
            WHERE c.nombre='Repetidas' AND NOT EXISTS (SELECT 1 FROM inventario j JOIN colecciones cj ON cj.id=j.coleccion_id WHERE j.catalogo_id=k.id AND cj.nombre=%s)
            GROUP BY k.id ORDER BY k.pais,k.anio NULLS LAST,k.id""",(nombre,))
        st.metric('Fichas disponibles que faltan',len(disponibles))
        if disponibles.empty: return
        st.dataframe(disponibles,hide_index=True,use_container_width=True)
        etiquetas={int(r.ficha):f'#{r.ficha} · {r.pais} · {r.anio_original} · {r.denominacion_original} {r.divisa}' for r in disponibles.itertuples()}
        fid=st.selectbox('Ficha para trasladar',list(etiquetas),format_func=etiquetas.get)
        ej=consulta("SELECT i.id,i.estado_conservacion,i.comentarios FROM inventario i JOIN colecciones c ON c.id=i.coleccion_id WHERE c.nombre='Repetidas' AND i.catalogo_id=%s ORDER BY i.id",(int(fid),))
        if ej.empty: return
        st.dataframe(ej,hide_index=True)
        eid=st.selectbox('Ejemplar físico',ej.id.tolist())
        if st.checkbox(f'Confirmo trasladar el ejemplar a {nombre}') and st.button('Trasladar ejemplar'):
            try:
                ejecutar("UPDATE inventario SET coleccion_id=(SELECT id FROM colecciones WHERE nombre=%s) WHERE id=%s AND coleccion_id=(SELECT id FROM colecciones WHERE nombre='Repetidas')",(nombre,int(eid)))
                st.rerun()
            except Exception: st.error('No se pudo trasladar el ejemplar.')


def catalogo_ui(pagina):
    resumen=consulta('SELECT c.nombre, count(i.id) AS ejemplares FROM colecciones c LEFT JOIN inventario i ON i.coleccion_id=c.id GROUP BY c.nombre ORDER BY c.nombre')
    if pagina=='Inicio':
        st.title('Mi colección numismática')
        st.caption('Inventario familiar · Resumen general')
        datos=consulta('SELECT count(DISTINCT k.id) AS fichas, count(DISTINCT k.pais) AS paises, count(*) FILTER (WHERE k.tipo=\'billete\') AS billetes FROM inventario i JOIN catalogo k ON k.id=i.catalogo_id').iloc[0]
        cols=st.columns(4)
        for col,label,val in zip(cols,['Ejemplares','Fichas de catálogo','Países / etiquetas','Billetes'],[resumen.ejemplares.sum(),datos.fichas,datos.paises,datos.billetes]): col.metric(label,fmt(val))
        st.subheader('Mis colecciones')
        for col,r in zip(st.columns(5),resumen.itertuples()):
            with col:
                with st.container(border=True):
                    st.markdown('**'+r.nombre+'**'); st.title(fmt(r.ejemplares)); st.caption('Ejemplares')
        st.bar_chart(resumen.set_index('nombre').ejemplares)
        return
    st.title(pagina)
    if pagina=='Colecciones':
        colecciones_ui(resumen); return
    if pagina=='Estadísticas':
        st.bar_chart(resumen.set_index('nombre').ejemplares)
        st.subheader('Distribución por país')
        st.dataframe(consulta('SELECT k.pais AS "País", count(*) AS "Ejemplares" FROM inventario i JOIN catalogo k ON k.id=i.catalogo_id GROUP BY k.pais ORDER BY count(*) DESC'),hide_index=True,use_container_width=True)
        return
    if pagina=='Añadir moneda':
        alta_ui(); return
    st.caption('Explora las fichas y los ejemplares de tu colección.')
    opciones=consulta('SELECT DISTINCT pais FROM catalogo ORDER BY pais').pais.tolist()
    a,b,c=st.columns(3)
    propietarios=a.multiselect('Colecciones',resumen.nombre.tolist(),default=resumen.nombre.tolist())
    paises=b.multiselect('País',opciones,placeholder='Seleccionar países')
    tipo=c.selectbox('Tipo',['Todos','moneda','billete'])
    a,b,c=st.columns(3)
    anio=a.text_input('Año o ceca'); nominal=b.text_input('Valor nominal'); divisa=c.text_input('Divisa')
    buscar=st.text_input('Buscar por país, descripción o comentarios')
    identificacion=st.radio('Identificación Numista',['Todas','Identificadas','Pendientes de identificar'],horizontal=True)
    where=['c.nombre = ANY(%s)']; params=[propietarios]
    if identificacion=='Identificadas': where.append("coalesce(trim(k.referencia_numista),'')<>''")
    elif identificacion=='Pendientes de identificar': where.append("coalesce(trim(k.referencia_numista),'')=''")
    if paises: where.append('k.pais = ANY(%s)'); params.append(paises)
    if tipo!='Todos': where.append('k.tipo=%s'); params.append(tipo)
    for value,expr in [(anio,'k.anio_original'),(nominal,'k.denominacion_original'),(divisa,'k.divisa')]:
        if value: where.append(f'COALESCE({expr},\'\') ILIKE %s'); params.append('%'+value+'%')
    if buscar: where.append("concat_ws(' ',k.pais,k.descripcion,k.variante,i.comentarios) ILIKE %s"); params.append('%'+buscar+'%')
    base=' FROM inventario i JOIN catalogo k ON k.id=i.catalogo_id JOIN colecciones c ON c.id=i.coleccion_id WHERE '+' AND '.join(where)
    total=consulta('SELECT count(DISTINCT k.id) AS fichas,count(*) AS ejemplares'+base,params).iloc[0]
    st.caption(f'{fmt(total.fichas)} fichas · {fmt(total.ejemplares)} ejemplares')
    if not total.fichas: st.info('No hay resultados.'); return
    vista=st.radio('Vista',['Tarjetas','Tabla'],horizontal=True)
    orden=st.selectbox('Ordenar por',['País y año','Año','Valor nominal'])
    orden_sql={'País y año':'k.pais,k.anio NULLS LAST,k.id','Año':'k.anio NULLS LAST,k.pais,k.id','Valor nominal':'k.valor_nominal NULLS LAST,k.pais,k.id'}[orden]
    limite=24
    st.caption(f'{(int(total.fichas)+limite-1)//limite} páginas')
    pagina_num=st.number_input('Página',min_value=1,max_value=max(1,(int(total.fichas)+limite-1)//limite),value=1,key='pag_'+hashlib.sha256(repr(params).encode()).hexdigest()[:16])
    d=consulta("SELECT k.id,k.pais,k.anio_original,k.tipo,k.denominacion_original,k.divisa,k.referencia_numista,count(*) AS cantidad,string_agg(DISTINCT c.nombre, ', ' ORDER BY c.nombre) AS propietarios"+base+' GROUP BY k.id ORDER BY '+orden_sql+' LIMIT %s OFFSET %s',params+[limite,(int(pagina_num)-1)*limite])
    if vista=='Tabla':
        tabla=d.copy()
        tabla['referencia_numista']=tabla['referencia_numista'].map(lambda x: 'Identificada' if texto(x) else 'Pendiente')
        st.dataframe(tabla.rename(columns={'id':'Ficha','pais':'País','anio_original':'Año / ceca','tipo':'Tipo','denominacion_original':'Nominal','divisa':'Divisa','cantidad':'Ejemplares','propietarios':'Colecciones','referencia_numista':'Numista'}),hide_index=True,use_container_width=True)
        seleccionado=st.selectbox('Abrir ficha',d.id.tolist(),format_func=lambda x: f'Ficha {x}')
        if st.button('Ver ficha'): st.session_state.ficha=int(seleccionado)
    else:
        referencias=list(dict.fromkeys(texto(x) for x in d.referencia_numista if texto(x).isdigit()))
        cache=st.session_state.setdefault('numista_fotos_cache',{})
        faltantes=[x for x in referencias if x not in cache]
        if faltantes and st.button('Cargar fotografías de referencia (puede consumir consultas)',key='cargar_fotos_catalogo'):
            with st.spinner('Cargando fotografías de referencia de Numista…'):
                for ref in faltantes:
                    detalle=cache_numista('types/'+ref,{'lang':'es'})
                    if not isinstance(detalle,dict): break
                    cache[ref]=detalle
        for start in range(0,len(d),4):
            for col,r in zip(st.columns(4),d.iloc[start:start+4].itertuples()):
                with col:
                    with st.container(border=True):
                        ref=texto(r.referencia_numista)
                        detalle=cache.get(ref,{})
                        fotos=0
                        for lado, columna in zip(('obverse','reverse'),st.columns(2)):
                            datos=detalle.get(lado) or {}
                            url=datos.get('thumbnail') or datos.get('picture')
                            if isinstance(url,str) and url.startswith('https://'):
                                columna.image(url,caption='Anverso' if lado=='obverse' else 'Reverso')
                                if datos.get('picture_copyright'): columna.caption(str(datos['picture_copyright']))
                                fotos+=1
                        if fotos: st.caption('Fotografías de referencia · Numista')
                        else: st.caption('Sin fotografía disponible' if ref else 'Pendiente de identificar')
                        if ref: st.caption('Referencia Numista '+ref)
                        st.markdown('**'+str(r.pais)+'**')
                        st.write(f'{r.denominacion_original or ""} {r.divisa or ""} · {r.anio_original or "Sin año"}')
                        st.caption(f'{fmt(r.cantidad)} ejemplares · {r.propietarios}')
                        if st.button('Ver ficha',key=f'ficha_{r.id}'): st.session_state.ficha=int(r.id)
    if st.session_state.get('ficha') in d.id.tolist():
        fid=st.session_state.ficha
        st.divider(); st.subheader(f'Ficha {fid}')
        k=consulta('SELECT * FROM catalogo WHERE id=%s',(fid,)).iloc[0]
        st.write(f"**{k.pais} · {k.denominacion_original or ''} {k.divisa or ''} · {k.anio_original or ''}**")
        st.caption('Ceca: '+str(k.ceca or 'No registrada'))
        if texto(k.referencia_numista).isdigit():
            st.markdown(f'[Ver moneda en Numista](https://en.numista.com/catalogue/pieces{int(k.referencia_numista)}.html)')
            ref=texto(k.referencia_numista)
            cache=st.session_state.setdefault('numista_fotos_cache',{})
            if ref not in cache and st.button('Ver fotografías y características de referencia',key=f'ref_{fid}'):
                resultado=numista_get('types/'+ref,{'lang':'es'},'manual')
                if isinstance(resultado,dict): cache[ref]=resultado
            detalle=cache.get(ref)
            if isinstance(detalle,dict):
                for col,lado in zip(st.columns(2),['obverse','reverse']):
                    datos=detalle.get(lado) or {}; url=datos.get('picture') or datos.get('thumbnail')
                    if isinstance(url,str) and url.startswith('https://'): col.image(url,caption=('Anverso' if lado=='obverse' else 'Reverso')+' · Numista')
                    if datos.get('picture_copyright'): col.caption(str(datos['picture_copyright']))
                st.write('Material:',(detalle.get('composition') or {}).get('text','No disponible'),' · Peso:',detalle.get('weight'),' · Tamaño:',detalle.get('size'))
        ejemplares=consulta('SELECT i.id,c.nombre AS "Colección",i.estado_conservacion AS "Conservación",i.comentarios AS "Comentarios" FROM inventario i JOIN colecciones c ON c.id=i.coleccion_id WHERE i.catalogo_id=%s ORDER BY c.nombre,i.id',(fid,))
        st.dataframe(ejemplares,hide_index=True,use_container_width=True)
        st.caption('La ficha muestra todos los ejemplares asociados, incluso los de otras colecciones.')
        gestionar_ficha(fid,k,ejemplares)
        if st.button('Cerrar ficha'): st.session_state.pop('ficha',None); st.rerun()


def numista_get(path, params, modo):
    import requests
    st.session_state.pop('numista_error',None)
    # Reserve a request before contacting the remote service; shared across sessions.
    try:
        with psycopg.connect(st.secrets['DATABASE_URL'], connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(713825)')
                cur.execute("""SELECT count(*), count(*) FILTER (WHERE modo='automatico'), count(*) FILTER (WHERE codigo_http=429) FROM numista_consultas WHERE fecha >= date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""")
                total, auto, bloqueos=cur.fetchone()
                if bloqueos or total>=1900 or (modo=='automatico' and auto>=1700):
                    st.session_state['numista_error']='Límite interno alcanzado o respuesta 429 registrada este mes.'; st.warning(st.session_state['numista_error']); return None
                cur.execute("INSERT INTO numista_consultas(endpoint,modo) VALUES (%s,%s) RETURNING id",(path,modo))
                rid=cur.fetchone()[0]
    except Exception as e:
        st.session_state['numista_error']='No se pudo reservar la consulta: '+type(e).__name__; st.error(st.session_state['numista_error']); return None
    status=None; resultado=None
    try:
        r=requests.get('https://api.numista.com/v3/'+path,params=params,headers={'Numista-API-Key':str(st.secrets['NUMISTA_API_KEY'])},timeout=20,allow_redirects=False)
        status=r.status_code
        if status==200: resultado=r.json()
        else: st.session_state['numista_error']=f'Numista: HTTP {status}'; st.error(st.session_state['numista_error'])
    except Exception as e:
        st.session_state['numista_error']='Consulta fallida: '+type(e).__name__; st.error(st.session_state['numista_error'])
    try:
        ejecutar('UPDATE numista_consultas SET codigo_http=%s,estado=%s WHERE id=%s',(status,'completada' if resultado is not None else 'error',rid))
    except Exception:
        st.session_state['numista_error']='No se pudo actualizar el registro de la consulta.'; st.error(st.session_state['numista_error']); return None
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
    }
    clave=normalizar_numista(pais.split('(',1)[0])
    # Only resolve the issuer; the full label remains for conservative matching.
    nombres={clave, *(normalizar_numista(x) for x in equivalencias.get(clave,()))}
    with psycopg.connect(st.secrets['DATABASE_URL'],connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS numista_emisores_cache (idioma TEXT PRIMARY KEY, datos JSONB NOT NULL, actualizado TIMESTAMPTZ NOT NULL DEFAULT now())")
            cur.execute("SELECT idioma,datos FROM numista_emisores_cache WHERE actualizado > now()-interval '30 days'")
            cache=dict(cur.fetchall())
    for idioma in ('es','en'):
        if idioma not in cache:
            if antes_consulta: antes_consulta()
            respuesta=numista_get('issuers',{'lang':idioma},'automatico')
            if respuesta is None: return None, {'error':st.session_state.get('numista_error','Consulta fallida')}
            lista=respuesta.get('issuers') if isinstance(respuesta,dict) else respuesta
            if not isinstance(lista,list): return None, {'error':'Formato inesperado de emisores'}
            with psycopg.connect(st.secrets['DATABASE_URL'],connect_timeout=15) as conn:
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
    return sorted(set(matches)), len(set(matches))==1 and not texto(descripcion)


def cache_numista(path, params, antes_consulta=None):
    st.session_state.pop('numista_error',None)
    clave=json.dumps([path,params],sort_keys=True,ensure_ascii=False)
    with psycopg.connect(st.secrets['DATABASE_URL'],connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS numista_cache_v3 (clave TEXT PRIMARY KEY, datos JSONB NOT NULL, fecha TIMESTAMPTZ NOT NULL DEFAULT now())")
            cur.execute("DELETE FROM numista_cache_v3 WHERE fecha < now()-interval '30 days'")
            cur.execute("SELECT datos FROM numista_cache_v3 WHERE clave=%s",(clave,))
            row=cur.fetchone()
    if row: return row[0]
    if antes_consulta: antes_consulta()
    result=numista_get(path,params,'automatico')
    if result is not None:
        with psycopg.connect(st.secrets['DATABASE_URL'],connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO numista_cache_v3(clave,datos) VALUES (%s,%s::jsonb) ON CONFLICT(clave) DO UPDATE SET datos=EXCLUDED.datos,fecha=now()",(clave,json.dumps(result)))
    return result


def revision_local_numista():
    st.subheader('Revisión local de candidatos')
    st.caption('No consume consultas Numista. Una coincidencia única es una propuesta, no una confirmación.')
    filas=consulta("""SELECT c.id,c.pais,c.anio_original,c.valor_nominal,c.ceca,c.variante,n.candidatos FROM catalogo c JOIN numista_identificaciones n ON n.catalogo_id=c.id WHERE n.estado='revision' AND coalesce(trim(c.referencia_numista),'')='' ORDER BY c.pais,c.valor_nominal,c.anio,c.id""")
    titulos={}
    cache=consulta("SELECT datos FROM numista_cache_v3 WHERE fecha > now()-interval '30 days'") if consulta("SELECT to_regclass('numista_cache_v3') IS NOT NULL AS existe").iloc[0].existe else pd.DataFrame()
    for datos in cache.get('datos',[]):
        if isinstance(datos,dict):
            for item in datos.get('types',[]):
                if isinstance(item,dict) and item.get('id') is not None:
                    titulos[str(item['id'])]=item.get('title','')
    registros=[]; opciones={}
    for r in filas.itertuples():
        ids=sorted({str(x) for x in r.candidatos if str(x).isdigit() and int(x)>0}) if isinstance(r.candidatos,list) else []
        if not ids: continue
        opciones[int(r.id)]=ids
        registros.append({'ID':int(r.id),'País':r.pais,'Año':r.anio_original,'Nominal':float(r.valor_nominal),'Ceca':texto(r.ceca),'Variante':texto(r.variante),'Candidatos':len(ids),'Referencias':' | '.join(x+' '+titulos.get(x,'') for x in ids),'Elegir':ids[0] if len(ids)==1 else '', 'Confirmar':False})
    if not registros:
        st.info('No hay candidatos guardados para revisar.'); return
    df=pd.DataFrame(registros)
    a,b,c=st.columns(3); a.metric('Con candidatos',len(df)); b.metric('Candidato único',int((df.Candidatos==1).sum())); c.metric('Sin candidatos',len(filas)-len(df))
    filtro=st.radio('Mostrar',['Candidato único','Varios candidatos','Todos'],horizontal=True,key='local_filtro')
    vista=df[df.Candidatos==1] if filtro=='Candidato único' else df[df.Candidatos>1] if filtro=='Varios candidatos' else df
    st.caption('Comprueba las referencias en Numista antes de marcar Confirmar. Para varias coincidencias, escribe el ID elegido. Las fichas no marcadas no cambian.')
    edit=st.data_editor(vista,hide_index=True,use_container_width=True,disabled=[x for x in df.columns if x not in ('Elegir','Confirmar')],column_config={'Elegir':st.column_config.TextColumn('ID Numista'),'Confirmar':st.column_config.CheckboxColumn('Confirmar')},key='revision_local_'+filtro)
    ref=st.selectbox('Abrir referencia para comprobar',sorted({x for ids in opciones.values() for x in ids},key=int),format_func=lambda x:x+' '+titulos.get(x,''),key='local_ref')
    st.link_button('Ver ficha en Numista','https://en.numista.com/catalogue/pieces'+ref+'.html')
    if st.button('Guardar únicamente las fichas confirmadas',key='local_guardar'):
        seleccion=edit[edit.Confirmar==True]
        if seleccion.empty: st.warning('No has confirmado ninguna ficha.'); return
        if any(str(r.Elegir).strip() not in opciones[int(r.ID)] for r in seleccion.itertuples()):
            st.error('Alguna referencia elegida no pertenece a sus candidatos. No se ha guardado nada.'); return
        try:
            with psycopg.connect(st.secrets['DATABASE_URL'],connect_timeout=15) as conn:
                with conn.cursor() as cur:
                    for r in seleccion.itertuples():
                        ref=str(r.Elegir).strip(); fid=int(r.ID)
                        cur.execute('SELECT referencia_numista FROM catalogo WHERE id=%s FOR UPDATE',(fid,)); actual=cur.fetchone()
                        if not actual or (actual[0] or '').strip(): raise ValueError('Ficha modificada')
                        cur.execute("SELECT candidatos FROM numista_identificaciones WHERE catalogo_id=%s AND estado='revision' FOR UPDATE",(fid,)); actual=cur.fetchone()
                        if not actual or ref not in {str(x) for x in actual[0]}: raise ValueError('Candidatos modificados')
                        cur.execute("UPDATE numista_identificaciones SET estado='confirmada',referencia_confirmada=%s,referencia_propuesta=%s,metodo='revision_local_manual' WHERE catalogo_id=%s",(ref,ref,fid))
                        cur.execute('UPDATE catalogo SET referencia_numista=%s WHERE id=%s',(ref,fid))
            st.session_state['local_resultado']=f'{len(seleccion)} fichas confirmadas sin consultas API.'
        except Exception as e:
            st.error('No se guardó el lote: '+type(e).__name__); return
        st.rerun()


class PausaNumista(Exception):
    pass


def comprobar_presupuesto(inicio, consultas, ahora=None):
    if consultas >= 12 or (time.monotonic() if ahora is None else ahora)-inicio >= 45:
        raise PausaNumista('Pausa controlada; el progreso y la caché se conservan')


def identificacion_ui():
    st.title('Identificar monedas')
    if st.session_state.get('local_resultado'): st.success(st.session_state.pop('local_resultado'))
    if st.radio('Método',['Revisión local (sin API)','Búsqueda Numista'],horizontal=True,key='metodo_identificacion')=='Revisión local (sin API)':
        revision_local_numista()
        return
    st.caption('Datos de referencia de Numista en caché privada durante 30 días. Las coincidencias ambiguas quedan pendientes.')
    uso=consulta("""SELECT count(*) AS total,count(*) FILTER (WHERE modo='automatico') AS auto FROM numista_consultas WHERE fecha >= date_trunc('month',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""").iloc[0]
    resumen=consulta("""SELECT count(*) AS total,count(*) FILTER (WHERE coalesce(trim(referencia_numista),'')<>'') AS vinculadas FROM catalogo""").iloc[0]
    d=consulta("""SELECT c.id,c.pais,c.valor_nominal,c.divisa,c.tipo,c.anio,c.ceca,c.variante FROM catalogo c LEFT JOIN numista_identificaciones n ON n.catalogo_id=c.id WHERE upper(trim(c.divisa))='EUR' AND c.tipo='moneda' AND c.valor_nominal>0 AND coalesce(trim(c.referencia_numista),'')='' AND (n.catalogo_id IS NULL OR n.estado='revision') ORDER BY c.pais,c.valor_nominal,c.anio,c.id""")
    grupos={}
    for r in d.itertuples():
        grupos.setdefault((r.pais.strip(),Decimal(str(r.valor_nominal))),[]).append(r)
    estados=consulta("SELECT clave_grupo,estado FROM numista_grupos")
    procesados=set(estados.loc[estados.estado=='procesado','clave_grupo'])
    def clave_de(k): return json.dumps([k[0],str(k[1].normalize()),'EUR','moneda','v3'],ensure_ascii=False)
    grupos={k:v for k,v in grupos.items() if clave_de(k) not in procesados}
    a,b,c=st.columns(3); a.metric('Fichas identificadas',f'{resumen.vinculadas} / {resumen.total}'); b.metric('Grupos pendientes (euros)',len(grupos)); c.metric('Consultas del mes',f'{uso.total} / 1900')
    st.progress(float(resumen.vinculadas/resumen.total) if resumen.total else 0.)
    errores=set(estados.loc[estados.estado=='error','clave_grupo'])
    opciones=list(grupos)
    modo=st.radio('Modo de procesamiento',['Automático','Un grupo'],horizontal=True)
    elegido=st.selectbox('Grupo',opciones,format_func=lambda k:f'{k[0]} · {k[1]:f} €') if opciones and modo=='Un grupo' else None
    reintentar=st.checkbox('Reintentar también grupos con error',value=False) if modo=='Automático' else True
    disponibles=[(k,v) for k,v in grupos.items() if reintentar or clave_de(k) not in errores]
    if modo=='Automático': st.caption(f'{len(disponibles)} grupos disponibles para continuar; {len(grupos)-len(disponibles)} errores anteriores reservados para revisión.')
    if st.button('Identificar monedas automáticamente' if modo=='Automático' else 'Probar identificación de un grupo',type='primary',disabled=not grupos or (modo=='Automático' and not disponibles) or uso.total>=1900 or uso.auto>=1700):
        progreso=st.progress(0.); mensaje=st.empty(); vinculadas=0; dudas=0; omitidos_lote=0
        lote=disponibles if modo=='Automático' else [(elegido,grupos[elegido])]
        motivo="Lote finalizado; pulsa de nuevo para continuar" if modo=='Automático' else "Procesamiento finalizado"
        st.session_state.pop("auto_mensaje",None)
        st.session_state.pop("numista_error",None)
        st.session_state.pop('numista_diagnostico',None)
        clave=None
        cache_lote={}
        inicio=time.monotonic()
        consultas_nuevas=0
        def antes_consulta():
            nonlocal consultas_nuevas
            comprobar_presupuesto(inicio, consultas_nuevas)
            consultas_nuevas+=1
        def get_lote(path,params):
            k=(path,tuple(sorted(params.items())))
            if k not in cache_lote:
                resultado=cache_numista(path,params,antes_consulta)
                if resultado is not None: cache_lote[k]=resultado
                return resultado
            return cache_lote[k]
        try:
            for pos,((pais,n),filas) in enumerate(lote):
                clave=None
                comprobar_presupuesto(inicio, consultas_nuevas)
                clave=json.dumps([pais,str(n.normalize()),'EUR','moneda','v3'],ensure_ascii=False)
                ejecutar("""INSERT INTO numista_grupos(clave_grupo,pais,valor_nominal,divisa,tipo,estado,intentos,ultima_consulta) VALUES (%s,%s,%s,'EUR','moneda','en_curso',1,NOW()) ON CONFLICT(clave_grupo) DO UPDATE SET estado='en_curso',intentos=numista_grupos.intentos+1,ultima_consulta=NOW(),observaciones=NULL""",(clave,pais,n))
                mensaje.write(f'Grupo {pos+1}/{len(lote)} · {pais} · {n:f} €…')
                denominacion=f'{(n*100).normalize():f} euro cent' if n<1 else f'{n.normalize():f} euro'
                codigos, diagnostico_emisor=resolver_emisor_euro(pais,antes_consulta)
                st.session_state['numista_diagnostico']=diagnostico_emisor
                if not codigos:
                    motivo=f'Emisor no inequívoco: {pais}'
                    ejecutar("UPDATE numista_grupos SET estado='error',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
                    if diagnostico_emisor.get('error'): break
                    omitidos_lote+=1; progreso.progress((pos+1)/len(lote)); motivo='Procesamiento finalizado'; continue
                params={'q':denominacion,'lang':'en','count':100,'order':'relevance','object_type':147}
                por_id={}; fallo_busqueda=False
                detalle_fallo=''
                for codigo in codigos:
                    encontrados=[]; total=None
                    for pagina_busqueda in range(1,6):
                        result=get_lote('types',{**params,'issuer':codigo,'page':pagina_busqueda})
                        if not isinstance(result,dict) or not isinstance(result.get('types'),list) or not isinstance(result.get('count'),int):
                            fallo_busqueda=True; detalle_fallo=st.session_state.get('numista_error') or 'Formato inesperado de búsqueda'; break
                        if total is None: total=result['count']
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
                    st.session_state['numista_diagnostico']={**diagnostico_emisor,'error':motivo}
                    if st.session_state.get('numista_error'): break
                    omitidos_lote+=1; progreso.progress((pos+1)/len(lote)); motivo='Lote finalizado'; continue
                todos=list(por_id.values())
                aliases={ 'alemania':{'alemania','alemania, republica federal de','germany','germany, federal republic of'}, 'espana':{'espana','spain'}, 'francia':{'francia','france'} }
                nombres=aliases.get(normalizar_numista(pais),{normalizar_numista(pais)})
                items=[i for i in todos if nominal_numista(i)==n and (i.get('issuer') or {}).get('code') in codigos]
                # Never auto-link if an unverified title from the same issuer could hide another type.
                incierto=any((i.get('issuer') or {}).get('code') in codigos and nominal_numista(i) is None for i in todos)
                emisiones={}; fallo=False
                items=[i for i in items if any(pd.notna(r.anio) and (i.get('min_year') is None or int(r.anio)>=i['min_year']) and (i.get('max_year') is None or int(r.anio)<=i['max_year']) for r in filas)]
                if len(items)>100:
                    motivo=f'Demasiados candidatos ({len(items)}); prueba detenida para ahorrar consultas'; ejecutar("UPDATE numista_grupos SET estado='error',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
                    omitidos_lote+=1; progreso.progress((pos+1)/len(lote)); motivo='Procesamiento finalizado'; continue
                for i in items:
                    if not any(pd.notna(r.anio) and (i.get('min_year') is None or int(r.anio)>=i['min_year']) and (i.get('max_year') is None or int(r.anio)<=i['max_year']) for r in filas): continue
                    ref=int(i['id']); issues=get_lote(f'types/{ref}/issues',{'lang':'es'})
                    if not isinstance(issues,list): fallo=True; break
                    if not issues: incierto=True
                    emisiones[ref]=issues
                if fallo:
                    motivo=st.session_state.get('numista_error','Formato inesperado de emisiones')
                    ejecutar("UPDATE numista_grupos SET estado='error',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
                    st.session_state['numista_diagnostico']={**diagnostico_emisor,'error':motivo}
                    if st.session_state.get('numista_error'): break
                    omitidos_lote+=1; progreso.progress((pos+1)/len(lote)); motivo='Lote finalizado'; continue
                with psycopg.connect(st.secrets['DATABASE_URL'],connect_timeout=15) as conn:
                    with conn.cursor() as cur:
                        cur.execute('SELECT id FROM numista_grupos WHERE clave_grupo=%s',(clave,)); gid=cur.fetchone()[0]
                        for r in filas:
                            matches, claro=candidatos_ficha(items,emisiones,r.anio,r.ceca,texto(r.variante) or (pais if '(' in pais else ''))
                            # Unparsed types only block a match if their date range overlaps.
                            incierto_ficha=any(nominal_numista(i) is None and coincide_anio(i,r.anio) for i in todos)
                            claro=claro and not incierto_ficha and all(emisiones.get(int(i['id'])) for i in items if coincide_anio(i,r.anio))
                            estado='confirmada' if claro else 'revision'
                            cur.execute("SELECT referencia_numista FROM catalogo WHERE id=%s FOR UPDATE",(int(r.id),)); actual=cur.fetchone()
                            if not actual or (actual[0] or '').strip(): continue
                            cur.execute("INSERT INTO numista_identificaciones(catalogo_id,grupo_id,estado,referencia_propuesta,referencia_confirmada,candidatos,metodo) VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s) ON CONFLICT(catalogo_id) DO UPDATE SET grupo_id=EXCLUDED.grupo_id,estado=EXCLUDED.estado,referencia_propuesta=EXCLUDED.referencia_propuesta,referencia_confirmada=EXCLUDED.referencia_confirmada,candidatos=EXCLUDED.candidatos,metodo=EXCLUDED.metodo WHERE numista_identificaciones.estado='revision'",(int(r.id),gid,estado,str(matches[0]) if len(matches)==1 else None,str(matches[0]) if claro else None,json.dumps(matches),'tipo_euro_v3'))
                            if cur.rowcount!=1: continue
                            if claro:
                                cur.execute('UPDATE catalogo SET referencia_numista=%s WHERE id=%s',(str(matches[0]),int(r.id))); vinculadas+=1
                            else: dudas+=1
                        cur.execute("UPDATE numista_grupos SET estado='procesado',observaciones=NULL WHERE id=%s",(gid,))
                st.session_state['numista_diagnostico']={'resultados':len(todos),'tipos_compatibles':len(items),'emisiones_consultadas':{str(k):len(v) for k,v in emisiones.items()},'titulos':[{'id':i.get('id'),'titulo':i.get('title'),'emisor':(i.get('issuer') or {}).get('code')} for i in todos], 'ejemplos_emisiones':{str(k):v[:2] for k,v in emisiones.items()},'codigos_emisor':list(codigos),'titulos_inciertos':incierto,'titulos_no_interpretados':[i.get('title') for i in todos if (i.get('issuer') or {}).get('code') in codigos and nominal_numista(i) is None]}
                progreso.progress((pos+1)/len(lote))
        except PausaNumista as e:
            motivo=str(e)
            if clave:
                try: ejecutar("UPDATE numista_grupos SET observaciones=%s WHERE clave_grupo=%s AND estado='en_curso'",(motivo,clave))
                except Exception: logging.exception("No se pudo registrar la pausa")
        except Exception as e:
            logging.exception('Fallo interno durante identificación Numista')
            motivo='Error interno: '+type(e).__name__
            if clave:
                try: ejecutar("UPDATE numista_grupos SET estado='error',observaciones=%s WHERE clave_grupo=%s",(motivo,clave))
                except Exception: pass
        st.session_state['auto_mensaje']=f'{motivo}. {vinculadas} fichas vinculadas y {dudas} pendientes de revisión en esta ejecución. {omitidos_lote} grupos omitidos.'
        st.rerun()
    if st.session_state.get('auto_mensaje'): st.info(st.session_state['auto_mensaje'])
    if st.session_state.get('numista_diagnostico'):
        with st.expander('Diagnóstico de la última prueba'):
            st.json(st.session_state['numista_diagnostico'])
    pendientes=consulta("SELECT c.id,c.pais,c.anio_original,c.valor_nominal,n.candidatos FROM numista_identificaciones n JOIN catalogo c ON c.id=n.catalogo_id WHERE n.estado='revision' AND coalesce(trim(c.referencia_numista),'')='' ORDER BY c.id")
    st.caption(f'{len(pendientes)} fichas necesitan revisión. No se han modificado sus referencias.')
    if not pendientes.empty:
        with st.expander('Fichas pendientes y candidatos Numista'):
            st.dataframe(pendientes,hide_index=True,use_container_width=True)
    ultimo=consulta("SELECT pais,valor_nominal,estado,observaciones FROM numista_grupos ORDER BY ultima_consulta DESC NULLS LAST LIMIT 1")
    if not ultimo.empty:
        u=ultimo.iloc[0]; st.caption(f'Último grupo registrado: {u.pais} · {u.valor_nominal} EUR · {u.estado}. {texto(u.observaciones)}')
    st.caption('Cada ejecución admite hasta 12 consultas nuevas y comprueba un presupuesto de 45 segundos antes de iniciar otro grupo o consulta. Pulsa de nuevo para continuar; las respuestas guardadas se reutilizan. Omite errores locales y se detiene ante fallos de consulta o límites (1700 automáticas, 1900 totales). Los grupos ya procesados no se repiten; las dudas quedan para revisión. El contador no incluye peticiones externas ni anteriores a su instalación.')


def numista_ui():
    import requests
    st.title('Catálogo Numista')
    st.caption('Consulta externa de referencia · Fuente: Numista. No modifica el inventario.')
    def get(path, params):
        return numista_get(path, params, 'manual')
    with st.form('numista_search'):
        a,b,c=st.columns(3)
        pais=a.text_input('País','España')
        nominal=b.text_input('Denominación','2 euros')
        anio=c.text_input('Año','1999')
        buscar=st.form_submit_button('Buscar en Numista')
    if buscar:
        st.session_state.pop('numista_result',None); st.session_state.pop('numista_detail',None)
        q=' '.join(x.strip() for x in (pais,nominal) if x.strip())
        if not q: st.warning('Introduce país o denominación.'); return
        params={'q':q,'lang':'es','count':20,'order':'relevance'}
        if anio.strip(): params['year']=anio.strip()
        with st.spinner('Consultando Numista…'): result=get('types',params)
        if result is not None: st.session_state.numista_result=result
    result=st.session_state.get('numista_result')
    if result is None: return
    st.success(f'Conexión correcta. {result.get("count",0)} coincidencias.')
    for item in result.get('types',[]):
        with st.container(border=True):
            st.subheader(str(item.get('title','Sin título')))
            st.caption(f'N#{item["id"]} · {(item.get("issuer") or {}).get("name","")} · {item.get("min_year", "")}–{item.get("max_year", "")}')
            if st.button('Consultar ficha de referencia',key=f'numista_{item["id"]}'):
                detail=get('types/'+str(int(item['id'])),{'lang':'es'})
                if detail is not None: st.session_state.numista_detail=detail
            detail=st.session_state.get('numista_detail',{})
            if detail.get('id')==item['id']:
                cols=st.columns(2)
                for col,side,label in zip(cols,['obverse','reverse'],['Anverso','Reverso']):
                    side_data=detail.get(side) or {}
                    url=side_data.get('picture') or side_data.get('thumbnail')
                    if isinstance(url,str) and url.startswith('https://'): col.image(url,caption=label+' · Numista')
                    else: col.caption(label+': imagen no disponible')
                    if side_data.get('picture_copyright'): col.caption(str(side_data['picture_copyright']))
                st.write('Material:',(detail.get('composition') or {}).get('text','No disponible'))
                st.write('Peso (g):',detail.get('weight','No disponible'),' · Tamaño (mm):',detail.get('size','No disponible'))
                if detail.get('url'): st.write('Fuente:',detail['url'])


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
    pagina=st.radio('Navegación',['Inicio','Colecciones','Catálogo','Añadir moneda','Importar','Estadísticas','Numista','Identificación Numista'],index=0)
    if st.button('Cerrar sesión'):
        st.session_state.clear(); st.rerun()
if pagina=='Identificación Numista':
    identificacion_ui()
    st.stop()
if pagina=='Numista':
    numista_ui()
    st.stop()
if pagina!='Importar':
    try:
        catalogo_ui(pagina)
    except Exception as e:
        st.error(f'No se pudo consultar el catálogo ({type(e).__name__}).')
    st.stop()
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

