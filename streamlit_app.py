import hmac
import time
import uuid
from io import BytesIO

import streamlit as st
import psycopg
import pandas as pd
import boto3
from botocore.config import Config
from PIL import Image, ImageOps

st.set_page_config(page_title='Colección numismática', layout='wide')

if not st.session_state.get('autenticado', False):
    st.title('Colección numismática')
    st.subheader('Acceso privado')
    with st.form('login', clear_on_submit=True):
        usuario = st.text_input('Usuario')
        password = st.text_input('Contraseña', type='password')
        entrar = st.form_submit_button('Entrar')
    if entrar:
        usuario_ok = hmac.compare_digest(usuario.encode(), st.secrets['APP_USER'].encode())
        password_ok = hmac.compare_digest(password.encode(), st.secrets['APP_PASSWORD'].encode())
        if usuario_ok and password_ok:
            st.session_state['autenticado'] = True
            st.rerun()
        else:
            st.error('Usuario o contraseña incorrectos')
    st.stop()

with st.sidebar:
    if st.button('Cerrar sesión'):
        st.session_state.clear()
        st.rerun()

st.title('Colección numismática')
st.subheader('Pruebas de conexión con Neon')
if st.button('Ejecutar pruebas', type='primary'):
    try:
        inicio = time.perf_counter()
        with psycopg.connect(st.secrets['DATABASE_URL'], connect_timeout=15) as conn:
            st.success('Conexión establecida')
            st.metric('Tiempo de conexión', f'{time.perf_counter()-inicio:.3f} s')
            with conn.cursor() as cur:
                inicio = time.perf_counter()
                cur.execute('SELECT * FROM prueba_monedas ORDER BY id')
                datos = cur.fetchall()
                columnas = [c.name for c in cur.description]
                st.success('Lectura correcta')
                st.metric('Tiempo de consulta', f'{time.perf_counter()-inicio:.3f} s')
                st.dataframe(pd.DataFrame(datos, columns=columnas))
                cur.execute("INSERT INTO prueba_monedas (pais, anio, denominacion, cantidad, valor_estimado) VALUES ('Prueba', 2026, 'Test', 1, 1.00) RETURNING id")
                test_id = cur.fetchone()[0]
                st.success('Escritura correcta')
                cur.execute('UPDATE prueba_monedas SET cantidad = 2 WHERE id = %s RETURNING cantidad', (test_id,))
                if cur.fetchone()[0] != 2:
                    raise ValueError('Modificación incorrecta')
                st.success('Modificación correcta')
                cur.execute('DELETE FROM prueba_monedas WHERE id = %s RETURNING id', (test_id,))
                if cur.fetchone()[0] != test_id:
                    raise ValueError('Eliminación incorrecta')
                st.success('Eliminación correcta')
            conn.commit()
        st.success('Todas las pruebas de base de datos superadas')
    except Exception as e:
        st.error(f'Error de base de datos: {type(e).__name__}')

st.divider()
st.subheader('Pruebas de almacenamiento de fotografías')
foto = st.file_uploader('Selecciona una fotografía de prueba', type=['jpg', 'jpeg', 'png'])
if foto is not None:
    if foto.size > 10 * 1024 * 1024:
        st.warning('Selecciona una fotografía de menos de 10 MB.')
    else:
        try:
            with Image.open(foto) as original:
                if original.width * original.height > 40_000_000:
                    raise ValueError('Imagen demasiado grande')
                imagen = ImageOps.exif_transpose(original).convert('RGB')
                imagen.thumbnail((1600, 1600))
                buffer = BytesIO()
                imagen.save(buffer, format='JPEG', quality=85)
                contenido = buffer.getvalue()
            st.image(contenido, width=250)
        except Exception:
            st.error('No se pudo procesar la imagen.')
            st.stop()
        if st.button('Probar almacenamiento', type='primary'):
            s3 = None
            subida = False
            clave = f'pruebas/{uuid.uuid4()}.jpg'
            try:
                bucket = st.secrets['AWS_BUCKET']
                s3 = boto3.client('s3', endpoint_url=st.secrets['AWS_ENDPOINT_URL_S3'], aws_access_key_id=st.secrets['AWS_ACCESS_KEY_ID'], aws_secret_access_key=st.secrets['AWS_SECRET_ACCESS_KEY'], region_name=st.secrets['AWS_REGION'], config=Config(signature_version='s3v4', s3={'addressing_style': 'path'}, request_checksum_calculation='when_required', response_checksum_validation='when_required', connect_timeout=15, read_timeout=30))
                inicio = time.perf_counter()
                subida = True
                s3.put_object(Bucket=bucket, Key=clave, Body=contenido, ContentType='image/jpeg')
                st.success('Fotografía guardada en Neon')
                st.metric('Tiempo de subida', f'{time.perf_counter()-inicio:.3f} s')
                st.metric('Tamaño', f'{len(contenido)/1024:.1f} KB')
                inicio = time.perf_counter()
                respuesta = s3.get_object(Bucket=bucket, Key=clave)
                try:
                    recuperada = respuesta['Body'].read()
                finally:
                    respuesta['Body'].close()
                if recuperada != contenido:
                    raise ValueError('Contenido diferente')
                st.success('Fotografía recuperada correctamente')
                st.metric('Tiempo de descarga', f'{time.perf_counter()-inicio:.3f} s')
                st.image(recuperada, caption='Fotografía recuperada desde Neon', width=350)
                s3.delete_object(Bucket=bucket, Key=clave)
                subida = False
                st.success('Solicitud de eliminación completada')
                st.success('Todas las pruebas de almacenamiento superadas')
            except Exception as e:
                st.error(f'Error de almacenamiento: {type(e).__name__}')
                if hasattr(e, 'response'):
                    st.write(e.response.get('Error', {}).get('Code', ''))
            finally:
                if subida and s3 is not None:
                    try:
                        s3.delete_object(Bucket=bucket, Key=clave)
                    except Exception:
                        st.warning('No se pudo limpiar el archivo de prueba')
