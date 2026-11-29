import streamlit as st
import psycopg
import pandas as pd
import time
import hmac

st.set_page_config(
    page_title="Colección numismática",
    page_icon="🪙",
    layout="wide"
)

# AUTENTICACIÓN

def comprobar_acceso():

    if st.session_state.get("autenticado", False):
        return True

    st.title("Colección numismática")
    st.subheader("Acceso privado")

    with st.form("login"):
        usuario = st.text_input("Usuario")
        password = st.text_input("Contraseña", type="password")
        entrar = st.form_submit_button("Entrar")

    if entrar:
        usuario_ok = hmac.compare_digest(
            usuario.encode(),
            st.secrets["APP_USER"].encode()
        )
        password_ok = hmac.compare_digest(
            password.encode(),
            st.secrets["APP_PASSWORD"].encode()
        )

        if usuario_ok and password_ok:
            st.session_state["autenticado"] = True
            st.rerun()
        else:
            st.error("Usuario o contraseña incorrectos")

    return False


if not comprobar_acceso():
    st.stop()

# APLICACIÓN PROTEGIDA

with st.sidebar:
    if st.button("Cerrar sesión"):
        st.session_state.clear()
        st.rerun()

st.title("Colección numismática")
st.subheader("Pruebas de conexión con Neon")

if st.button("Ejecutar pruebas", type="primary"):
    try:
        inicio = time.perf_counter()

        with psycopg.connect(
            st.secrets["DATABASE_URL"],
            connect_timeout=15
        ) as conn:

            tiempo = time.perf_counter() - inicio
            st.success("Conexión establecida")
            st.metric("Tiempo de conexión", f"{tiempo:.3f} s")

            with conn.cursor() as cur:

                inicio = time.perf_counter()
                cur.execute("SELECT * FROM prueba_monedas")
                datos = cur.fetchall()
                columnas = [c.name for c in cur.description]

                tiempo = time.perf_counter() - inicio
                st.success("Lectura correcta")
                st.metric("Tiempo de consulta", f"{tiempo:.3f} s")

                st.dataframe(
                    pd.DataFrame(datos, columns=columnas),
                    use_container_width=True
                )

                cur.execute("""
                    INSERT INTO prueba_monedas
                    (pais, anio, denominacion, cantidad, valor_estimado)
                    VALUES ('Prueba', 2026, 'Test', 1, 1.00)
                    RETURNING id
                """)

                test_id = cur.fetchone()[0]
                st.success("Escritura correcta")

                cur.execute("""
                    UPDATE prueba_monedas
                    SET cantidad = 2
                    WHERE id = %s
                    RETURNING cantidad
                """, (test_id,))

                assert cur.fetchone()[0] == 2
                st.success("Modificación correcta")

                cur.execute("""
                    DELETE FROM prueba_monedas
                    WHERE id = %s
                    RETURNING id
                """, (test_id,))

                assert cur.fetchone()[0] == test_id
                st.success("Eliminación correcta")

            conn.commit()

        st.success("Todas las pruebas superadas")

    except Exception as e:
        st.error(f"Error: {type(e).__name__}")
