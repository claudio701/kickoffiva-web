"""Contrato de trabajo (borrador) con las estipulaciones mínimas del art. 10 del Código del Trabajo.

Texto vigente consultado en la biblioteca local (BCN, Código del Trabajo idNorma 207436, versión del art. 10 de
2021-04-30): «El contrato de trabajo debe contener, a lo menos, las siguientes estipulaciones: 1.- lugar y fecha del
contrato; 2.- individualización de las partes con indicación de la nacionalidad, domicilio y dirección de correo
electrónico de ambas partes, si la tuvieren y fechas de nacimiento e ingreso del trabajador; 3.- determinación de la
naturaleza de los servicios y del lugar o ciudad en que hayan de prestarse (...); 4.- monto, forma y período de pago
de la remuneración acordada; 5.- duración y distribución de la jornada de trabajo (...); 6.- plazo del contrato, y
7.- demás pactos que acordaren las partes.»

Plantillas: indefinido, plazo fijo (art. 159 N° 4), obra o faena (arts. 159 N° 5 y 163 inc. 3) y jornada parcial
(art. 40 bis, hasta 30 horas semanales). Otros artículos citados: 9 (por escrito y en dos ejemplares, 15 días o 5
para obra), 22 (jornada ordinaria), 32 (horas extra), 41 (colación y movilización no son remuneración), 42 y 44
(sueldo no inferior al ingreso mínimo), 50 (gratificación), 54 (pago y comprobante) y 58 (descuentos legales).
"""

from __future__ import annotations

from datetime import date

from .. import rut as rutmod
from . import previred
from .documentos import AVISO_REVISION, fecha_larga, pesos
from .servicio import Invalido

FORMAS_PAGO = {"transferencia": "transferencia electrónica a la cuenta bancaria del trabajador",
               "efectivo": "dinero efectivo", "cheque": "cheque o vale vista a nombre del trabajador"}
TIPOS = {"indefinido": "Contrato de trabajo indefinido", "plazo_fijo": "Contrato de trabajo a plazo fijo",
         "obra": "Contrato de trabajo por obra o faena"}
ORDINALES = ["PRIMERO", "SEGUNDO", "TERCERO", "CUARTO", "QUINTO", "SEXTO", "SÉPTIMO", "OCTAVO", "NOVENO", "DÉCIMO",
             "UNDÉCIMO", "DUODÉCIMO", "DECIMOTERCERO"]


def plantilla(f: dict) -> str:
    """indefinido · plazo_fijo · obra · parcial (jornada parcial de cualquier duración)."""
    return "parcial" if f.get("jornada") == "2" else f["contrato"]


def revisar(f: dict, emp: dict) -> None:
    """Datos que el art. 10 exige y que la ficha de sueldos no pide. Lanza Invalido con el campo que falta."""
    for campo, msg in (("emp_domicilio", "Escribe el domicilio de la empresa (art. 10 N° 2)."),
                       ("emp_representante_nombre", "Escribe el nombre del representante legal de la empresa."),
                       ("emp_representante_rut", "Escribe el RUT del representante legal.")):
        if not (emp.get(campo[4:]) or "").strip():
            raise Invalido(campo, msg)
    if not rutmod.valido(emp["representante_rut"]):
        raise Invalido("emp_representante_rut", "Revisa el RUT del representante legal.")
    for campo, msg in (("fecha_nacimiento", "Escribe la fecha de nacimiento del trabajador (art. 10 N° 2)."),
                       ("domicilio", "Escribe el domicilio del trabajador (art. 10 N° 2)."),
                       ("cargo", "Escribe el cargo del trabajador (art. 10 N° 3)."),
                       ("funciones", "Describe las funciones que hará (art. 10 N° 3)."),
                       ("lugar_trabajo", "Escribe dónde trabajará: dirección o ciudad (art. 10 N° 3)."),
                       ("distribucion_jornada", "Escribe los días y horarios de trabajo (art. 10 N° 5).")):
        if not (f.get(campo) or "").strip():
            raise Invalido(campo, msg)
    if f["contrato"] == "plazo_fijo":
        if not f.get("fecha_termino"):
            raise Invalido("fecha_termino", "En un contrato a plazo fijo escribe hasta qué fecha dura (art. 10 N° 6).")
        ini, fin = date.fromisoformat(f["fecha_ingreso"]), date.fromisoformat(f["fecha_termino"])
        maximo = 2 if f.get("profesional") else 1
        try:
            limite = ini.replace(year=ini.year + maximo)
        except ValueError:  # 29 de febrero
            limite = date(ini.year + maximo, 3, 1)
        if (fin - limite).days >= 0:  # un año contado desde el ingreso: termina a más tardar el día anterior
            raise Invalido("fecha_termino", "El plazo fijo no puede pasar de un año (dos si es gerente o tiene título "
                                            "profesional o técnico), art. 159 N° 4.")
    if f["contrato"] == "obra" and not (f.get("obra") or "").strip():
        raise Invalido("obra", "Describe la obra o faena para la que se contrata (art. 159 N° 5).")


def bloques(f: dict, emp: dict, fecha_contrato: str, lugar: str, ingreso_minimo: int | None) -> list[tuple]:
    revisar(f, emp)
    tipo = plantilla(f)
    nombre = " ".join(x for x in (f["nombres"], f["apellido_paterno"], f.get("apellido_materno")) if x)
    trat, el_la = ("doña", "la trabajadora") if f["sexo"] == "F" else ("don", "el trabajador")
    nacionalidad = "chilena" if f.get("nacionalidad", "0") == "0" else (f.get("pais") or "extranjera")
    correo_t = f", correo electrónico {f['email']}" if f.get("email") else ""
    correo_e = f", correo electrónico {emp['email']}" if emp.get("email") else ""
    titulo = TIPOS[f["contrato"]] + (" con jornada parcial" if tipo == "parcial" else "")

    c = []  # (título de la cláusula, texto)
    c.append(("Naturaleza de los servicios",
              f"{el_la.capitalize()} se compromete a desempeñarse como {f['cargo']}, realizando las siguientes "
              f"funciones: {f['funciones'].rstrip('.')}. (Código del Trabajo, art. 10 N° 3)."))
    c.append(("Lugar de trabajo",
              f"Los servicios se prestarán en {f['lugar_trabajo'].rstrip('.')}, sin perjuicio de los traslados "
              "que la naturaleza de las funciones requiera dentro de la zona de actividad de la empresa (art. 10 N° 3)."))
    if tipo == "parcial":
        jornada = (f"Las partes pactan una jornada a tiempo parcial de {f['horas_semanales']} horas semanales, no superior "
                   "a treinta horas semanales, conforme al art. 40 bis del Código del Trabajo, distribuida así: "
                   f"{f['distribucion_jornada'].rstrip('.')}. (art. 10 N° 5).")
    else:
        jornada = (f"La jornada ordinaria será de {f['horas_semanales']} horas semanales, dentro del máximo legal del "
                   "art. 22 del Código del Trabajo y su régimen transitorio, distribuida así: "
                   f"{f['distribucion_jornada'].rstrip('.')}. (art. 10 N° 5).")
    c.append(("Jornada de trabajo", jornada))
    rem = (f"El empleador pagará un sueldo base mensual de {pesos(f['sueldo_base'])}"
           + (", proporcional a la jornada parcial pactada (art. 44)" if tipo == "parcial" else "")
           + ", que no podrá ser inferior al ingreso mínimo mensual vigente (arts. 42 letra a y 44)")
    if ingreso_minimo and tipo != "parcial":
        rem += f", hoy {pesos(ingreso_minimo)}"
    rem += ". "
    if f.get("gratificacion", "legal") == "legal":
        rem += ("Además pagará mensualmente, como anticipo, la gratificación del art. 50 del Código del Trabajo: el "
                "25 % de lo devengado en el mes, con tope anual de 4,75 ingresos mínimos mensuales. ")
    else:
        rem += "La gratificación se regirá por los arts. 47 y siguientes del Código del Trabajo. "
    no_imp = [x for x in (("colación", f.get("colacion")), ("movilización", f.get("movilizacion"))) if x[1]]
    if no_imp:
        rem += ("Pagará también " + " y ".join(f"una asignación de {n} de {pesos(v)}" for n, v in no_imp)
                + " al mes, que no constituyen remuneración (art. 41, inciso segundo). ")
    rem += (f"La remuneración se pagará por mes vencido, a más tardar el {f.get('dia_pago') or 'último día hábil'} de "
            f"cada mes, mediante {FORMAS_PAGO.get(f.get('forma_pago') or 'transferencia')}, con entrega del comprobante "
            "del art. 54. El empleador descontará los impuestos y cotizaciones de seguridad social (art. 58). "
            "(art. 10 N° 4).")
    c.append(("Remuneración", rem))
    c.append(("Horas extraordinarias",
              "Solo podrán pactarse por escrito para atender necesidades o situaciones temporales de la empresa y se "
              "pagarán con un recargo del cincuenta por ciento sobre el sueldo convenido (art. 32)."))
    if f["contrato"] == "indefinido":
        plazo = "El presente contrato es de duración indefinida (art. 10 N° 6)."
    elif f["contrato"] == "plazo_fijo":
        plazo = (f"El presente contrato durará hasta el {fecha_larga(f['fecha_termino'])}. Si el trabajador continúa "
                 "prestando servicios con conocimiento del empleador después de expirado el plazo, o en caso de una "
                 "segunda renovación, el contrato se transformará en indefinido (art. 159 N° 4). (art. 10 N° 6).")
    else:
        plazo = (f"El presente contrato se celebra para la siguiente obra o faena: {f['obra'].rstrip('.')}. Terminará al "
                 "concluir el trabajo o servicio que le dio origen (art. 159 N° 5). Si hubiere estado vigente un mes o "
                 "más, el empleador pagará la indemnización de dos y medio días de remuneración por cada mes trabajado y "
                 "fracción superior a quince días (art. 163, inciso tercero). (art. 10 N° 6).")
    c.append(("Duración del contrato", plazo))
    c.append(("Fecha de ingreso", f"{el_la.capitalize()} ingresó a prestar servicios el {fecha_larga(f['fecha_ingreso'])}."))
    c.append(("Previsión y salud",
              f"{el_la.capitalize()} declara estar {'afiliada' if f['sexo'] == 'F' else 'afiliado'} a AFP {previred.AFP[f['afp']]} y a "
              f"{previred.SALUD[f['salud']]} para sus cotizaciones de salud."))
    c.append(("Obligaciones",
              f"{el_la.capitalize()} se obliga a cumplir con diligencia las funciones encomendadas, las instrucciones del "
              "empleador y el reglamento interno de orden, higiene y seguridad, si lo hubiere."))
    pactos = (f.get("otros_pactos") or "").strip()
    c.append(("Demás pactos", (pactos.rstrip(".") + ". " if pactos else "Las partes no acuerdan otros pactos. ")
              + "(art. 10 N° 7)."))
    c.append(("Ejemplares", "El presente contrato se firma en dos ejemplares, quedando uno en poder de cada parte (art. 9)."))

    b: list[tuple] = [("aviso", AVISO_REVISION), ("titulo", titulo.upper())]
    b.append(("parrafo",
              f"En {lugar}, a {fecha_larga(fecha_contrato)} (art. 10 N° 1), entre {emp['nombre']}, RUT {rutmod.formatear(emp['rut'])}"
              + (f", giro {emp['giro']}" if emp.get("giro") else "")
              + f", representada por {emp['representante_nombre']}, RUT {rutmod.formatear(emp['representante_rut'])}, "
              f"ambos con domicilio en {emp['domicilio']}{correo_e}, en adelante «el empleador»; y {trat} {nombre}, "
              f"RUT {rutmod.formatear(f['rut'])}, de nacionalidad {nacionalidad}, "
              f"{'nacida' if f['sexo'] == 'F' else 'nacido'} el "
              f"{fecha_larga(f['fecha_nacimiento'])}, con domicilio en {f['domicilio']}{correo_t}, en adelante "
              f"«{el_la}» (art. 10 N° 2), se ha convenido el siguiente contrato de trabajo:"))
    for i, (t, texto) in enumerate(c):
        b.append(("clausula", f"{ORDINALES[i]}: {t}", texto))
    b.append(("firmas", [f"{emp['representante_nombre']}\npp. {emp['nombre']}\nEmpleador",
                         f"{nombre}\nRUT {rutmod.formatear(f['rut'])}\n{el_la.capitalize()}"]))
    b.append(("salto",))
    b.append(("subtitulo", "Anexo para la revisión (no forma parte del contrato)"))
    b.append(("tabla", [["Exigencia del art. 10 del Código del Trabajo", "Dónde está"],
                        ["N° 1 Lugar y fecha del contrato", "Encabezado"],
                        ["N° 2 Individualización de las partes", "Encabezado"],
                        ["N° 3 Naturaleza de los servicios y lugar", "Cláusulas primera y segunda"],
                        ["N° 4 Monto, forma y período de pago", "Cláusula cuarta"],
                        ["N° 5 Duración y distribución de la jornada", "Cláusula tercera"],
                        ["N° 6 Plazo del contrato", "Cláusula sexta"],
                        ["N° 7 Demás pactos", "Cláusula décima"]],
              {"anchos": [0.6, 0.4], "negritas": {0}, "derecha": set(), "encabezado": True}))
    b.append(("nota", "Recuerda: el contrato debe constar por escrito dentro de 15 días desde el ingreso, o 5 días si es "
                      "por obra o de duración inferior a 30 días (art. 9). Texto legal consultado en la versión vigente "
                      "publicada por la Biblioteca del Congreso Nacional."))
    b.append(("aviso", AVISO_REVISION))
    return b
