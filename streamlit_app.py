# PRUEBAS DE ALMACENAMIENTO

import boto3
import uuid
from botocore.config import Config
from PIL import Image
from io import BytesIO

st.divider()
st.subheader("Pruebas de almacenamiento de fotografías")

foto = st.file_uploader(
    "Selecciona una fotografía de prueba",
    type=["jpg", "jpeg", "png"]
)

if foto is not None:
    st.image(foto, width=250)

    if st.button("Probar almacenamiento", type="primary"):
        s3 = None
        subida = False
        clave = f"pruebas/{uuid.uuid4()}.jpg"

        try:
            imagen = Image.open(foto).convert("RGB")
            imagen.thumbnail((1600, 1600))

            buffer = BytesIO()
            imagen.save(buffer, format="JPEG", quality=85)
            contenido = buffer.getvalue()

            bucket = st.secrets["AWS_BUCKET"]

            s3 = boto3.client(
                "s3",
                endpoint_url=st.secrets["AWS_ENDPOINT_URL_S3"],
                aws_access_key_id=st.secrets["AWS_ACCESS_KEY_ID"],
                aws_secret_access_key=st.secrets["AWS_SECRET_ACCESS_KEY"],
                region_name=st.secrets["AWS_REGION"],
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    request_checksum_calculation="when_required",
                    response_checksum_validation="when_required"
                )
            )

            inicio = time.perf_counter()

            s3.put_object(
                Bucket=bucket,
                Key=clave,
                Body=contenido,
                ContentType="image/jpeg"
            )

            subida = True
            tiempo = time.perf_counter() - inicio

            st.success("Fotografía guardada en Neon")
            st.metric("Tiempo de subida", f"{tiempo:.3f} s")
            st.metric("Tamaño", f"{len(contenido)/1024:.1f} KB")

            inicio = time.perf_counter()

            respuesta = s3.get_object(
                Bucket=bucket,
                Key=clave
            )

            recuperada = respuesta["Body"].read()
            respuesta["Body"].close()

            tiempo = time.perf_counter() - inicio

            if recuperada != contenido:
                raise ValueError("Contenido diferente")

            st.success("Fotografía recuperada correctamente")
            st.metric("Tiempo de descarga", f"{tiempo:.3f} s")

            st.image(
                recuperada,
                caption="Fotografía recuperada desde Neon",
                width=350
            )

            s3.delete_object(
                Bucket=bucket,
                Key=clave
            )

            subida = False
            st.success("Fotografía eliminada correctamente")
            st.success("Todas las pruebas de almacenamiento superadas")

        except Exception as e:
            st.error(f"Error: {type(e).__name__}")

            if hasattr(e, "response"):
                st.write(
                    e.response.get("Error", {}).get("Code", "")
                )

        finally:
            if subida and s3 is not None:
                try:
                    s3.delete_object(Bucket=bucket, Key=clave)
                except Exception:
                    st.warning("No se pudo limpiar el archivo de prueba")
