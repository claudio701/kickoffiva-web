"""Canario del cifrado total: datos con marcas inconfundibles y un buscador que las persigue en toda la base, en
los registros y en lo que sale por HTTP. Lo usan tests/test_canario_cifrado.py y, después del traspaso de los datos
antiguos, las pruebas del paquete de traspaso (tests/canario/buscador.py: `revisar_base`).

    marcas.py       las marcas (dos titulares, A y B, con valores distintos) y las formas en que se busca cada una
    buscador.py     busca en texto, en todas las tablas y columnas (por reflexión), en el volcado y en el archivo
    declaradas.py   lo único que puede quedar en claro: columna por columna, con su motivo
    red.py          red simulada: captura lo que el programa intenta enviar hacia afuera
    base.py         base aparte: el canario trabaja sobre una base nueva y deja intacta la de las demás pruebas
    ambiente.py     junta lo anterior: recorridos, registros capturados y la lista corta de salidas permitidas
    sii/            archivos simulados del SII (libros de compras y ventas) con marcas
    ejecutar_postgresql.py   corre el canario y las pruebas de copia contra un PostgreSQL migrado

El buscador no importa la aplicación ni descifra nada: mira bytes y texto, como quien se roba la base."""

# Lo que el canario quiere decir al final de la corrida (lo imprime tests/conftest.py): recorridos que no llegaron
# al final y por qué. Así un recorrido que espera a otro paquete nunca queda en silencio.
RESUMEN: list[str] = []


def resumen_terminal() -> list[str]:
    return list(RESUMEN)
