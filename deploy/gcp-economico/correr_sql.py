# Ejecuta sentencias SQL dentro de una tarea de Cloud Run (Job) de un solo uso y escribe el resultado en el registro.
# La base de la versión 3 no tiene IP pública: por eso el SQL se corre desde una tarea, no desde el PC.
#
# No se copia a la imagen: viaja en la variable CODIGO (base64) y la tarea lo ejecuta con
#   python -c "exec(__import__('base64').b64decode(__import__('os').environ['CODIGO']))"
#
# Variables que lee:
#   INSTANCIA      proyecto:región:instancia de Cloud SQL
#   USUARIO        usuario de la base (cuenta IAM sin ".gserviceaccount.com", o "postgres")
#   BASE           nombre de la base
#   PGPW           contraseña (solo para "postgres"); si falta, entra con la identidad IAM de la tarea
#   SQL_B64        el SQL, en base64 (UTF-8)
#   SOLO_LECTURA   "1" = la sesión queda en solo lectura: cualquier escritura falla (para las consultas de control)
#   INSTANCIA_PROHIBIDA  si INSTANCIA es igual a este valor, no hace nada (seguro contra apuntar a producción)
# Solo para ensayar en un computador con PostgreSQL local: LOCAL_HOST y LOCAL_PORT (no usa Cloud SQL).
#
# Salida: cada línea empieza con el número de la sentencia (S01, S02, ...), porque el registro de Google Cloud puede
# desordenar líneas escritas en el mismo instante: "S04 == <inicio de la sentencia>", "S04 FILA 001: a | b | c",
# "S04 (sin filas)" o "S04 ERROR: ...". Al final "FIN: N sentencias, E errores". Nunca imprime la contraseña.
import base64
import os
import sys


def sentencias(sql):
    """Parte el SQL en sentencias por «;», sin contar los «;» dentro de comillas simples ni de comentarios «--»."""
    partes, actual, i, n = [], [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "-" and sql[i:i + 2] == "--":  # comentario hasta el fin de la línea: se descarta
            while i < n and sql[i] != "\n":
                i += 1
            continue
        if c == "'":  # texto entre comillas simples ('' es una comilla escapada)
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if sql[j:j + 2] == "''":
                        j += 2
                        continue
                    break
                j += 1
            actual.append(sql[i:j + 1])
            i = j + 1
            continue
        if c == ";":
            partes.append("".join(actual).strip())
            actual = []
            i += 1
            continue
        actual.append(c)
        i += 1
    partes.append("".join(actual).strip())
    return [p for p in partes if p]


def conectar():
    usuario, base, pw = os.environ["USUARIO"], os.environ["BASE"], os.environ.get("PGPW") or None
    if os.environ.get("LOCAL_HOST"):  # ensayo local
        import pg8000.dbapi

        return pg8000.dbapi.connect(user=usuario, password=pw, host=os.environ["LOCAL_HOST"],
                                    port=int(os.environ.get("LOCAL_PORT", "5432")), database=base), None
    from google.cloud.sql.connector import Connector, IPTypes

    instancia = os.environ["INSTANCIA"]
    prohibida = os.environ.get("INSTANCIA_PROHIBIDA", "").strip().lower()
    if prohibida and instancia.strip().lower() == prohibida:
        print("ERROR: INSTANCIA es la instancia prohibida (producción); no se ejecuta nada.")
        sys.exit(2)
    c = Connector()
    extra = {"password": pw} if pw else {"enable_iam_auth": True}
    return c.connect(instancia, "pg8000", user=usuario, db=base, ip_type=IPTypes.PRIVATE, **extra), c


def main():
    sql = base64.b64decode(os.environ["SQL_B64"]).decode("utf-8")
    solo_lectura = os.environ.get("SOLO_LECTURA") == "1"
    conn, conector = conectar()
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT current_user, current_database()")
    quien = cur.fetchall()[0]
    print(f"CONEXION: usuario={quien[0]} base={quien[1]} solo_lectura={'si' if solo_lectura else 'no'}")
    if solo_lectura:
        cur.execute("SET default_transaction_read_only = on")
        cur.execute("SHOW default_transaction_read_only")
        if cur.fetchall()[0][0] != "on":
            print("ERROR: no se pudo dejar la sesión en solo lectura; no se ejecuta nada.")
            sys.exit(2)
    errores, lista = 0, sentencias(sql)
    for n, s in enumerate(lista, 1):
        print(f"S{n:02d} == {' '.join(s.split())[:90]}")
        try:
            cur.execute(s)
            filas = cur.fetchall() if cur.description else []
            for k, f in enumerate(filas, 1):
                print(f"S{n:02d} FILA {k:03d}: " + " | ".join("" if v is None else str(v) for v in f))
            if not filas:
                print(f"S{n:02d} (sin filas)")
        except Exception as e:  # noqa: BLE001 - se informa y se sigue con la siguiente
            errores += 1
            print(f"S{n:02d} ERROR: " + " ".join(str(e).split())[:300])
    print(f"FIN: {len(lista)} sentencias, {errores} errores")
    conn.close()
    if conector is not None:
        conector.close()
    if errores and os.environ.get("ESTRICTO") == "1":
        sys.exit(1)


main()
