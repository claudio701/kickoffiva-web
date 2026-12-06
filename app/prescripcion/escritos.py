"""Borradores de escritos para pedir que se declare la prescripción.

KickoffIVA NO presenta nada por la persona: genera el diagnóstico y el borrador, que debe revisar y firmar el
abogado de Kickoff. No se cita jurisprudencia: sólo se agregarían fallos verificados por el abogado.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .calculo import AUTOPISTA, CONSUMO, JPL, TESORERIA, Resultado, fmt
from .documentos import Bloque

AVISO = ("BORRADOR PARA REVISIÓN. Este documento lo generó KickoffIVA a partir de los datos que ingresaste. Antes de "
         "presentarlo debe revisarlo y aprobarlo el abogado de Kickoff, que verificará las fechas en los documentos "
         "originales. KickoffIVA no presenta escritos por ti.")


@dataclass
class Persona:
    nombre: str
    rut: str
    domicilio: str = ""
    comuna: str = ""
    correo: str = ""
    profesion: str = ""


def _comparecencia(p: Persona, demanda: bool = False) -> str:
    """En una demanda, la profesión u oficio del demandante es requisito (CPC art. 254 N° 2): si falta, queda [●]."""
    dom = ", ".join(x for x in [p.domicilio, p.comuna] if x)
    prof = p.profesion or ("[● profesión u oficio]" if demanda else "")
    return (f"{p.nombre.upper()}, " + (f"{prof}, " if prof else "") + f"cédula nacional de identidad N° {p.rut}"
            + (f", domiciliado(a) en {dom}" if dom else (", domiciliado(a) en [● domicilio]" if demanda else ""))
            + (f", correo electrónico {p.correo}" if p.correo else ""))


_PATROCINIO = ("Designo abogado patrocinante y confiero poder a [● nombre del abogado de Kickoff], habilitado(a) para el "
               "ejercicio de la profesión, con domicilio en [● domicilio] y correo electrónico para notificaciones [● correo] "
               "(Código de Procedimiento Civil, artículo 254 N° 2).")


def nota_interna(rs: list[Resultado]) -> Bloque:
    """Nota para el abogado (no va en la versión que se presenta): datos por completar y normas verificadas."""
    normas = sorted({n for r in rs for n in r.normas})
    return ("interno", "ANTES DE PRESENTAR — [POR CONFIRMAR]: completar los datos marcados con [●] y cotejar cada fecha con "
                       "el documento original. Normas del cálculo: " + "; ".join(normas) + ". Todas las normas citadas en este "
                       "escrito (también las del CPC, COT y Código Civil) se verificaron el 08-11-2026 en la biblioteca local "
                       "(texto oficial BCN) o directamente en BCN. No se cita jurisprudencia: agregar sólo fallos verificados.")


def _desde(r: Resultado) -> str:
    return fmt(r.fecha_prescripcion + timedelta(days=1)) if r.fecha_prescripcion else "—"


def _detalle(r: Resultado, i: int, extra: str = "") -> Bloque:
    return ("item", f"{i}. {r.titulo}{extra}. Plazo cumplido el {fmt(r.fecha_prescripcion)}; prescrita desde el {_desde(r)}.")


def _computo(resultados: list[Resultado]) -> list[Bloque]:
    b: list[Bloque] = []
    for i, r in enumerate(resultados, 1):
        b.append(("h", f"Cómputo N° {i}: {r.titulo}"))
        b += [("item", f"– {p}") for p in r.pasos]
    return b


def tesoreria_administrativa(p: Persona, rs: list[Resultado], oficina: str, hoy: date) -> list[Bloque]:
    b: list[Bloque] = [("aviso", AVISO),
                       ("suma", "EN LO PRINCIPAL: Solicita se declare la prescripción de la acción de cobro y se eliminen los "
                                "giros que indica. PRIMER OTROSÍ: Acompaña documentos. SEGUNDO OTROSÍ: Forma de notificación."),
                       ("titulo", f"SEÑOR(A) TESORERO(A) {oficina.upper() or 'REGIONAL O PROVINCIAL QUE CORRESPONDA'}"),
                       ("p", f"{_comparecencia(p)}, a usted respetuosamente digo:"),
                       ("p", "Que, en conformidad al artículo 197 bis del Código Tributario, vengo en solicitar la declaración "
                             "administrativa de prescripción de la acción del Fisco para perseguir el pago de las deudas que se "
                             "individualizan a continuación, con sus intereses, reajustes y multas, y que se ordene su eliminación de "
                             "la cuenta única tributaria, por las razones de hecho y de derecho que paso a exponer."),
                       ("p", "Respecto de estas deudas no se ha iniciado la cobranza administrativa ni judicial, requisito que exige "
                             "el inciso primero de ese artículo, y la solicitud se dirige al Tesorero Regional o Provincial del "
                             "territorio en que estoy domiciliado(a) (inciso segundo)."),
                       ("h", "I. LAS DEUDAS")]
    b += [_detalle(r, i) for i, r in enumerate(rs, 1)]
    b += [("h", "II. EL DERECHO"),
          ("p", "El artículo 201 del Código Tributario dispone que, en los mismos plazos señalados en el artículo 200 y "
                "computados en la misma forma, prescribe la acción del Fisco para perseguir el pago de los impuestos, "
                "intereses, sanciones y demás recargos. El artículo 200 fija un plazo de tres años contado desde la expiración "
                "del plazo legal en que debió efectuarse el pago, que se extiende a seis años sólo cuando la declaración no se "
                "presentó o fue maliciosamente falsa."),
          ("p", "Conforme al mismo artículo 201, la prescripción se interrumpe únicamente por reconocimiento u obligación "
                "escrita, por notificación administrativa de un giro o liquidación, o por requerimiento judicial. Respecto de "
                "las deudas individualizadas no ha operado ninguna interrupción dentro de plazo que impida su extinción, "
                "según el cómputo que se detalla a continuación, efectuado de fecha a fecha conforme al artículo 48 del Código Civil."),
          ("p", "Las reglas de la prescripción se aplican igualmente a favor y en contra del Estado (Código Civil, artículo 2497), "
                "y la prescripción extingue las acciones y derechos ajenos por no haberse ejercido durante el lapso legal "
                "(Código Civil, artículos 2492 y 2514).")]
    b += _computo(rs)
    b += [("p", "Solicito, asimismo, que se me otorgue la audiencia que contempla el inciso tercero del artículo 197 bis, para "
                "exponer lo que corresponda y acompañar los antecedentes que se estimen necesarios."),
          ("p", "POR TANTO, en mérito de lo expuesto y de lo dispuesto en los artículos 197 bis, 200 y 201 del Código Tributario "
                "y 2492, 2497 y 2514 del Código Civil,"),
          ("p", "SOLICITO A USTED: declarar prescrita la acción de cobro de las deudas individualizadas en el capítulo I, con sus "
                "intereses, reajustes y multas, y ordenar su eliminación de mi cuenta única tributaria."),
          ("p", "PRIMER OTROSÍ: Sírvase tener por acompañados: (1) certificado de deuda emitido por la Tesorería General de la "
                "República; (2) copia de la cédula de identidad; (3) los demás antecedentes que el abogado agregue."),
          ("p", "SEGUNDO OTROSÍ: Solicito que las resoluciones que se dicten me sean notificadas al correo electrónico "
                f"{p.correo or '[● correo electrónico]'}."),
          ("firma", "_______________________________"), ("firma", p.nombre), ("firma", f"RUT {p.rut}"),
          ("p", f"Borrador generado el {fmt(hoy)}.")]
    return b


def tesoreria_excepcion(p: Persona, rs: list[Resultado], oficina: str, hoy: date) -> list[Bloque]:
    b: list[Bloque] = [("aviso", AVISO),
                       ("suma", "EN LO PRINCIPAL: Opone excepción de prescripción. PRIMER OTROSÍ: Acompaña documentos. "
                                "SEGUNDO OTROSÍ: Correo electrónico para notificaciones. TERCER OTROSÍ: Patrocinio y poder."),
                       ("titulo", f"SEÑOR(A) TESORERO(A) {oficina.upper() or 'REGIONAL O PROVINCIAL QUE CORRESPONDA'}, "
                                  "EN SU CALIDAD DE JUEZ SUSTANCIADOR"),
                       ("p", f"{_comparecencia(p)}, ejecutado(a) en el procedimiento de cobro ejecutivo de obligaciones "
                             "tributarias de dinero seguido en mi contra, a usted respetuosamente digo:"),
                       ("p", "Que, dentro del plazo de diez días hábiles contado desde el requerimiento de pago que establece el "
                             "artículo 176 del Código Tributario, vengo en oponer la excepción de prescripción contemplada en el "
                             "artículo 177 N° 2 del mismo Código, respecto de las siguientes deudas:")]
    b += [_detalle(r, i) for i, r in enumerate(rs, 1)]
    b += [("p", "La acción de cobro prescribió antes del requerimiento de pago, en los plazos de los artículos 200 y 201 del "
                "Código Tributario, sin que dentro de ellos interviniera reconocimiento, notificación de giro o liquidación, ni "
                "requerimiento judicial. Un requerimiento practicado con la acción ya extinguida no la interrumpe ni la revive.")]
    b += _computo(rs)
    b += [("p", "POR TANTO, en mérito de lo dispuesto en los artículos 176, 177 N° 2, 200 y 201 del Código Tributario,"),
          ("p", "SOLICITO A USTED: tener por opuesta la excepción de prescripción, acogerla y declarar extinguida la acción de "
                "cobro respecto de las deudas individualizadas, alzando los embargos y demás medidas decretadas."),
          ("p", "PRIMER OTROSÍ: Sírvase tener por acompañados el certificado de deuda y la copia del requerimiento de pago."),
          ("p", f"SEGUNDO OTROSÍ: Señalo como correo electrónico para notificaciones {p.correo or '[● correo electrónico]'} "
                "(Código Tributario, artículo 176 inciso 1)."),
          ("p", "TERCER OTROSÍ: " + _PATROCINIO),
          ("firma", "_______________________________"), ("firma", p.nombre), ("p", f"Borrador generado el {fmt(hoy)}.")]
    return b


def tesoreria_demanda(p: Persona, rs: list[Resultado], ciudad: str, hoy: date) -> list[Bloque]:
    b: list[Bloque] = [("aviso", AVISO),
                       ("suma", "EN LO PRINCIPAL: Demanda en juicio ordinario de declaración de prescripción extintiva. "
                                "PRIMER OTROSÍ: Acompaña documentos. SEGUNDO OTROSÍ: Patrocinio y poder."),
                       ("titulo", f"S. J. L. EN LO CIVIL DE {ciudad.upper() or '[● COMUNA ASIENTO DE CORTE]'}"),
                       ("p", f"{_comparecencia(p, demanda=True)}, a US. respetuosamente digo:"),
                       ("p", "Que vengo en deducir demanda en juicio ordinario de declaración de prescripción extintiva en contra "
                             "del FISCO DE CHILE, persona jurídica de derecho público, representado judicialmente por [● abogado "
                             "procurador fiscal o representante que corresponda según la ley orgánica del Consejo de Defensa del "
                             "Estado], ambos domiciliados en [● domicilio], por las consideraciones que expongo. Esta causa es de hacienda y corresponde a un "
                             "juzgado de letras de comuna asiento de Corte (Código Orgánico de Tribunales, artículo 48), y se tramita "
                             "conforme al procedimiento ordinario (Código de Procedimiento Civil, artículos 3 y 254)."),
                       ("h", "I. LOS HECHOS")]
    b += [_detalle(r, i) for i, r in enumerate(rs, 1)]
    b += [("h", "II. EL DERECHO"),
          ("p", "Conforme a los artículos 200 y 201 del Código Tributario, la acción del Fisco para perseguir el pago de los "
                "impuestos, intereses, sanciones y recargos prescribe en tres años, o seis en los casos que indica, contados desde "
                "la expiración del plazo legal de pago, y sólo se interrumpe por las causales taxativas del artículo 201. Las reglas "
                "de la prescripción se aplican a favor y en contra del Estado (Código Civil, artículo 2497), y quien quiera "
                "aprovecharse de ella debe alegarla (Código Civil, artículo 2493).")]
    b += _computo(rs)
    b += [("p", "POR TANTO, en mérito de lo expuesto y de los artículos 200 y 201 del Código Tributario; 2492, 2493, 2497 y "
                "2514 del Código Civil; 48 del Código Orgánico de Tribunales y 3 y 254 del Código de Procedimiento Civil,"),
          ("p", "RUEGO A US.: tener por interpuesta demanda de declaración de prescripción extintiva en contra del Fisco de Chile, "
                "acogerla en todas sus partes y declarar prescrita la acción de cobro de las deudas individualizadas, con sus "
                "intereses, reajustes y multas, ordenando oficiar a la Tesorería General de la República para su eliminación, "
                "con costas."),
          ("p", "PRIMER OTROSÍ: Sírvase US. tener por acompañados, con citación, el certificado de deuda de la Tesorería y los "
                "demás antecedentes que se indicarán."),
          ("p", "SEGUNDO OTROSÍ: " + _PATROCINIO),
          ("firma", "_______________________________"), ("firma", p.nombre), ("p", f"Borrador generado el {fmt(hoy)}.")]
    return b


def jpl(p: Persona, rs: list[Resultado], juzgado: str, hoy: date) -> list[Bloque]:
    anotadas = any(r.via == "jpl_anotacion" for r in rs)
    b: list[Bloque] = [("aviso", AVISO),
                       ("suma", "EN LO PRINCIPAL: Solicita se declare la prescripción" + (
                           " y se ordene alzar la anotación en el Registro de Multas de Tránsito No Pagadas" if anotadas else "")
                           + ". OTROSÍ: Acompaña documentos."),
                       ("titulo", f"SEÑOR(A) JUEZ DEL {juzgado.upper() or 'JUZGADO DE POLICÍA LOCAL QUE CORRESPONDA'}"),
                       ("p", f"{_comparecencia(p)}, a US. respetuosamente digo:"),
                       ("p", "Que vengo en solicitar que se declare la prescripción de las siguientes multas y acciones:")]
    b += [_detalle(r, i) for i, r in enumerate(rs, 1)]
    b += [("h", "FUNDAMENTOS"),
          ("p", "El artículo 54 de la Ley 15.231, cuyo texto refundido fijó el Decreto 307 de 1978 del Ministerio de Justicia, "
                "dispone que las sanciones impuestas por infracciones o contravenciones prescriben en un año contado desde que "
                "quedó a firme la sentencia condenatoria, y que las acciones persecutorias de la responsabilidad por "
                "contravenciones prescriben en seis meses contados desde la fecha de la infracción.")]
    if anotadas:
        b.append(("p", "A su vez, el artículo 24 de la Ley 18.287 establece que el plazo de prescripción de las multas anotadas en "
                       "el Registro de Multas de Tránsito No Pagadas es de tres años, contado desde la fecha de la anotación, y "
                       "ordena a los Juzgados de Policía Local disponer de formularios para solicitar la declaración de prescripción "
                       "de las multas cursadas por infracción a la Ley de Tránsito y al artículo 42 de la Ley de Concesiones de Obras "
                       "Públicas, incluso mediante exhorto cuando la multa la impuso otro juzgado."))
    if any("114" in r.titulo for r in rs):
        b.append(("p", "La infracción del artículo 114 de la Ley de Tránsito (circular sin dispositivo electrónico de cobro) se "
                       "rige, en esta materia, por el artículo 24 de la Ley 18.287, por expresa remisión del inciso tercero de ese "
                       "artículo 114."))
    if any("art. 42" in r.titulo for r in rs):
        b.append(("p", "Las multas impuestas por no pagar la tarifa o peaje de una autopista concesionada se anotan en el Registro "
                       "de Multas de Tránsito No Pagadas «en la forma, plazos y para todos los efectos» que establece la Ley 18.287 "
                       "(Ley de Concesiones de Obras Públicas, DS MOP 900 de 1996, artículo 42), por lo que prescriben en el plazo "
                       "del artículo 24 de esa ley."))
    b += _computo(rs)
    b += [("p", "POR TANTO, en mérito de lo dispuesto en el artículo 54 de la Ley 15.231 (texto refundido DS 307 de 1978) y "
                "en el artículo 24 de la Ley 18.287,"),
          ("p", "SOLICITO A US.: declarar prescritas las multas y acciones individualizadas" + (
              " y oficiar al Servicio de Registro Civil e Identificación para que elimine las anotaciones respectivas del "
              "Registro de Multas de Tránsito No Pagadas" if anotadas else "") + "."),
          ("p", "OTROSÍ: Sírvase US. tener por acompañados: (1) certificado de multas de tránsito no pagadas del Registro Civil; "
                "(2) copia de la cédula de identidad y del padrón del vehículo."),
          ("firma", "_______________________________"), ("firma", p.nombre), ("firma", f"RUT {p.rut}"),
          ("p", f"Borrador generado el {fmt(hoy)}.")]
    return b


def consumo(p: Persona, rs: list[Resultado], tribunal: str, hoy: date) -> list[Bloque]:
    excepcion = any(r.via == "excepcion" for r in rs)
    acreedor = next((r.titulo.split(" · ", 1)[1] for r in rs if " · " in r.titulo), "[● acreedor]")
    if excepcion:
        b: list[Bloque] = [("aviso", AVISO),
                           ("suma", "EN LO PRINCIPAL: Opone excepción de prescripción. OTROSÍ: Patrocinio y poder."),
                           ("titulo", f"S. J. L. {tribunal.upper() or 'EN LO CIVIL QUE CORRESPONDA'}"),
                           ("p", f"{_comparecencia(p)}, parte demandada en autos caratulados «{acreedor} con {p.nombre}», "
                                 "rol [● rol], a US. respetuosamente digo:"),
                           ("p", "Que vengo en oponer la excepción de prescripción de la deuda o, a lo menos, de la acción "
                                 "ejecutiva (Código de Procedimiento Civil, artículo 464 N° 17), que puede oponerse en cualquier "
                                 "estado de la causa (artículo 310 del mismo Código), respecto de:")]
    else:
        b = [("aviso", AVISO),
             ("suma", "EN LO PRINCIPAL: Demanda en juicio ordinario de declaración de prescripción extintiva. PRIMER OTROSÍ: "
                      "Acompaña documentos. SEGUNDO OTROSÍ: Patrocinio y poder."),
             ("titulo", f"S. J. L. {tribunal.upper() or 'EN LO CIVIL QUE CORRESPONDA'}"),
             ("p", f"{_comparecencia(p, demanda=True)}, a US. respetuosamente digo:"),
             ("p", f"Que vengo en deducir demanda en juicio ordinario de declaración de prescripción extintiva en contra de "
                   f"{acreedor.upper()}, RUT [● RUT], [● giro], representado(a) legalmente por [● representante], [● profesión "
                   "u oficio], ambos domiciliados en [● domicilio], conforme al procedimiento ordinario (Código de Procedimiento Civil, artículos 3 y 254) y ante el "
                   "tribunal del domicilio del demandado (Código Orgánico de Tribunales, artículo 134), por las razones que expongo."),
             ("h", "I. LOS HECHOS")]
    b += [_detalle(r, i) for i, r in enumerate(rs, 1)]
    b += [("h", "II. EL DERECHO"),
          ("p", "La prescripción que extingue las acciones exige solamente cierto lapso de tiempo durante el cual no se hayan "
                "ejercido, contado desde que la obligación se hizo exigible (Código Civil, artículo 2514). Ese tiempo es de tres "
                "años para las acciones ejecutivas y de cinco para las ordinarias; la acción ejecutiva se convierte en ordinaria "
                "por el lapso de tres años y, convertida en ordinaria, dura solamente otros dos (artículo 2515).")]
    if any("822" in n for r in rs for n in r.normas):
        b.append(("p", "Tratándose de obligaciones mercantiles sin plazo especial, las acciones duran cuatro años y la "
                       "prescripción corre contra toda clase de personas (Código de Comercio, artículo 822)."))
    if any("18.092" in n for r in rs for n in r.normas):
        b.append(("p", "Las acciones cambiarias del portador contra los obligados al pago prescriben en un año contado desde el "
                       "vencimiento del documento, y sólo se interrumpen en los casos del artículo 100 de la Ley 18.092 (artículo 98)."))
    b.append(("p", "Dentro de esos plazos no se notificó demanda ni hubo reconocimiento de la deuda que los interrumpiera "
                   "(Código Civil, artículo 2518), según el cómputo siguiente:"))
    b += _computo(rs)
    if excepcion:
        b += [("p", "POR TANTO, en mérito de lo dispuesto en los artículos 2492, 2514, 2515 y 2518 del Código Civil y 310, 442 y "
                    "464 N° 17 del Código de Procedimiento Civil,"),
              ("p", "RUEGO A US.: tener por opuesta la excepción de prescripción, acogerla y declarar extinguida la obligación "
                    "demandada o, en subsidio, la acción ejecutiva, alzando los embargos, con costas.")]
    else:
        b += [("p", "POR TANTO, en mérito de lo dispuesto en los artículos 2492, 2493, 2514, 2515 y 2518 del Código Civil, 134 del "
                    "Código Orgánico de Tribunales y 3 y 254 del Código de Procedimiento Civil,"),
              ("p", "RUEGO A US.: tener por interpuesta la demanda, acogerla y declarar prescritas las acciones de cobro de las "
                    "obligaciones individualizadas y extinguidas éstas, ordenando al demandado eliminar la deuda de sus registros y "
                    "abstenerse de informarla como impaga, con costas."),
              ("p", "PRIMER OTROSÍ: Sírvase US. tener por acompañados, con citación, los documentos que dan cuenta de la deuda y "
                    "de su fecha de exigibilidad.")]
    b += [("p", ("OTROSÍ" if excepcion else "SEGUNDO OTROSÍ") + ": " + _PATROCINIO),
          ("firma", "_______________________________"), ("firma", p.nombre), ("p", f"Borrador generado el {fmt(hoy)}.")]
    return b


def _quien_cobra(rs: list[Resultado]) -> str:
    for r in rs:
        partes = r.titulo.split(" · ")[1:]
        if partes:
            return " / ".join(x.replace("cobra ", "") for x in partes)
    return ""


_FUNDAMENTO_PEAJE = [
    ("p", "La Ley de Concesiones de Obras Públicas (DS MOP 900 de 1996, artículo 42) permite a la concesionaria cobrar "
          "judicialmente la tarifa o peaje impago ante el Juzgado de Policía Local del domicilio del usuario, pero no establece "
          "un plazo especial de prescripción. Rigen, por tanto, las reglas generales: la acción ordinaria prescribe en cinco "
          "años contados desde que la obligación se hizo exigible (Código Civil, artículos 2514 y 2515) y, si se considera "
          "mercantil para la concesionaria, en cuatro años (Código de Comercio, artículo 822)."),
    ("p", "La prescripción sólo se interrumpe por el reconocimiento de la deuda o por la demanda judicial notificada (Código "
          "Civil, artículo 2518). Las llamadas, cartas o correos de cobranza extrajudicial no la interrumpen."),
]


def carta_cobranza(p: Persona, rs: list[Resultado], destino: str, hoy: date) -> list[Bloque]:
    """Carta a la concesionaria o a su empresa de cobranza: opone la prescripción y exige cesar el cobro."""
    a = destino or _quien_cobra(rs) or "[● concesionaria o empresa de cobranza]"
    b: list[Bloque] = [("aviso", AVISO),
                       ("p", f"{p.comuna or 'Santiago'}, {fmt(hoy)}"),
                       ("p", f"Señores {a}"),
                       ("p", "Presente"),
                       ("h", "Ref.: Opongo prescripción de deudas de peajes y solicito poner término a la cobranza"),
                       ("p", f"{_comparecencia(p)}, en relación con la cobranza de tarifas o peajes de autopista que ustedes "
                             "realizan en mi contra, vengo en oponer la prescripción extintiva de las siguientes deudas:")]
    b += [_detalle(r, i) for i, r in enumerate(rs, 1)]
    b += [("h", "Fundamentos"), *_FUNDAMENTO_PEAJE]
    b += _computo(rs)
    b += [("p", "En consecuencia, las deudas indicadas se encuentran extinguidas por prescripción, que expresamente alego "
                "(Código Civil, artículos 2492 y 2493). Este reclamo no constituye reconocimiento de deuda alguna."),
          ("p", "Les recuerdo, además, que la cobranza extrajudicial debe cumplir el artículo 37 de la Ley 19.496: informar con "
                "precisión el contrato, la fecha en que debió pagarse la obligación y el monto adeudado; no aludir a consecuencias "
                "de juicios que no se han iniciado ni a registros de deudores; y no realizar llamados ni visitas en días u horas "
                "inhábiles ni conductas que afecten la privacidad del hogar o la situación laboral del deudor. Y que las deudas "
                "contraídas con concesionarios de autopistas por el uso de su infraestructura no pueden comunicarse en registros "
                "o bancos de datos comerciales (Ley 19.628, artículos 17 y 18)."),
          ("p", "Por lo anterior, SOLICITO: (1) dejar de cobrar las deudas indicadas y no iniciar acciones judiciales por ellas; "
                "(2) eliminarlas de sus sistemas de cobranza y de cualquier registro o informe comercial; (3) confirmarme por "
                f"escrito, dentro de diez días, al correo {p.correo or '[● correo electrónico]'}, que así lo hicieron. Si la "
                "cobranza continúa, presentaré un reclamo ante el Servicio Nacional del Consumidor y la denuncia que corresponda "
                "ante el Juzgado de Policía Local (Ley 19.496, artículos 50 A y 58)."),
          ("firma", "_______________________________"), ("firma", p.nombre), ("firma", f"RUT {p.rut}")]
    return b


def reclamo_sernac(p: Persona, rs: list[Resultado], destino: str, hoy: date) -> list[Bloque]:
    """Texto listo para el formulario de reclamo del Sernac (sernac.cl) contra la cobranza de deudas prescritas."""
    a = destino or _quien_cobra(rs) or "[● concesionaria o empresa de cobranza]"
    b: list[Bloque] = [("aviso", AVISO),
                       ("titulo", "RECLAMO ANTE EL SERVICIO NACIONAL DEL CONSUMIDOR"),
                       ("p", "Texto para pegar en el formulario de reclamo de sernac.cl. Adjunta las boletas, las cartas o "
                             "mensajes de cobranza y la carta en que opusiste la prescripción."),
                       ("h", "Proveedor reclamado"), ("p", a),
                       ("h", "Consumidor"), ("p", _comparecencia(p) + "."),
                       ("h", "Hechos"),
                       ("p", "La empresa me cobra tarifas o peajes de autopista cuyo plazo de prescripción ya se cumplió, sin haber "
                             "demandado judicialmente dentro de plazo:")]
    b += [_detalle(r, i) for i, r in enumerate(rs, 1)]
    b += [("p", "Ya opuse la prescripción por escrito y la cobranza continúa." ),
          ("h", "Normas infringidas"),
          ("p", "Ley 19.496, artículo 37: la cobranza extrajudicial debe informar con precisión la obligación cobrada, su fecha "
                "y monto, y no puede aludir a juicios no iniciados ni a registros de deudores, ni afectar la privacidad del hogar "
                "o la situación laboral del deudor. Ley 19.628, artículo 17: las deudas con concesionarios de autopistas no pueden "
                "informarse en registros comerciales. El servicio de autopista es un acto mercantil para la concesionaria y civil "
                "para mí, por lo que se rige por la Ley 19.496 (artículo 2 letra a)."),
          ("h", "Lo que pido"),
          ("p", "Que el proveedor deje de cobrar las deudas prescritas, las elimine de sus sistemas y de cualquier registro, y "
                "me lo confirme por escrito."),
          ("p", "Plazo: las acciones por infracciones a la Ley 19.496 prescriben en dos años desde que cesó la infracción, y ese "
                "plazo se suspende mientras se tramita este reclamo (Ley 19.496, artículo 26). Si el reclamo no prospera, la "
                "denuncia puede presentarse ante el Juzgado de Policía Local de tu domicilio o del de la empresa (artículo 50 A)."),
          ("p", f"Borrador generado el {fmt(hoy)}.")]
    return b


def excepcion_peaje(p: Persona, rs: list[Resultado], juzgado: str, hoy: date) -> list[Bloque]:
    a = _quien_cobra(rs) or "[● concesionaria]"
    b: list[Bloque] = [("aviso", AVISO),
                       ("suma", "EN LO PRINCIPAL: Opone excepción de prescripción. OTROSÍ: Acompaña documentos."),
                       ("titulo", f"SEÑOR(A) JUEZ DEL {juzgado.upper() or 'JUZGADO DE POLICÍA LOCAL QUE CORRESPONDA'}"),
                       ("p", f"{_comparecencia(p)}, parte demandada en la causa de cobro de tarifas o peajes caratulada «{a} con "
                             f"{p.nombre}», rol [● rol], a US. respetuosamente digo:"),
                       ("p", "Que vengo en oponer la excepción de prescripción respecto de las siguientes boletas cobradas:")]
    b += [_detalle(r, i) for i, r in enumerate(rs, 1)]
    b += [("h", "FUNDAMENTOS"), *_FUNDAMENTO_PEAJE,
          ("p", "La demanda se notificó cuando el plazo ya se había cumplido, por lo que no interrumpió la prescripción. "
                "Extinguida la obligación, tampoco procede la multa del inciso segundo del artículo 42 de la Ley de Concesiones, "
                "que supone una condena al pago.")]
    b += _computo(rs)
    b += [("p", "POR TANTO, en mérito de lo dispuesto en los artículos 2492, 2493, 2514, 2515 y 2518 del Código Civil, 822 "
                "del Código de Comercio y 42 de la Ley de Concesiones de Obras Públicas,"),
          ("p", "SOLICITO A US.: acoger la excepción de prescripción, declarar extinguidas las obligaciones cobradas y rechazar "
                "la demanda en todas sus partes, con costas."),
          ("p", "OTROSÍ: Sírvase US. tener por acompañadas las boletas cobradas y la copia de la notificación de la demanda."),
          ("firma", "_______________________________"), ("firma", p.nombre), ("firma", f"RUT {p.rut}"),
          ("p", f"Borrador generado el {fmt(hoy)}.")]
    return b


DOCUMENTOS_AUTOPISTA = {"carta": "Carta que opone la prescripción", "sernac": "Reclamo ante el Sernac",
                        "excepcion": "Excepción de prescripción en el cobro de peajes",
                        "multas": "Solicitud de prescripción de multas al Juzgado de Policía Local"}


def _autopista(p: Persona, resultados: list[Resultado], destino: str, juzgado: str, hoy: date,
              documento: str = "") -> tuple[str, list[Bloque]]:
    """Autopistas: los peajes van en la carta, el reclamo Sernac o la excepción; las multas, al JPL."""
    peajes = [r for r in resultados if r.categoria == AUTOPISTA and r.prescrita]
    multas = [r for r in resultados if r.categoria == JPL and r.prescrita]
    if not peajes and not multas:
        raise ValueError("Ninguna de estas deudas está prescrita hoy: no corresponde un escrito de prescripción.")
    if not documento:
        documento = "excepcion" if any(r.via == "excepcion" for r in peajes) else "carta" if peajes else "multas"
    if documento == "multas":
        if not multas:
            raise ValueError("No hay multas prescritas en este diagnóstico.")
        return DOCUMENTOS_AUTOPISTA["multas"], jpl(p, multas, juzgado, hoy)
    if not peajes:
        raise ValueError("No hay peajes prescritos en este diagnóstico.")
    if documento == "sernac":
        return DOCUMENTOS_AUTOPISTA["sernac"], reclamo_sernac(p, peajes, destino, hoy)
    if documento == "excepcion":
        peajes = [r for r in peajes if r.via == "excepcion"]
        if not peajes:
            raise ValueError("La excepción sólo corresponde si te demandaron por peajes que ya estaban prescritos.")
        return DOCUMENTOS_AUTOPISTA["excepcion"], excepcion_peaje(p, peajes, juzgado, hoy)
    return DOCUMENTOS_AUTOPISTA["carta"], carta_cobranza(p, peajes, destino, hoy)


def _armar(categoria: str, p: Persona, resultados: list[Resultado], destino: str, hoy: date) -> tuple[str, list[Bloque]]:
    """Elige el escrito según la categoría y la vía. Sólo incluye las deudas que el cálculo da por prescritas."""
    if categoria == AUTOPISTA:
        return autopista(p, resultados, destino, destino, hoy)
    rs = [r for r in resultados if r.prescrita or r.estado == "parcial"]
    if not rs:
        raise ValueError("Ninguna de estas deudas está prescrita hoy: no corresponde un escrito de prescripción.")
    if categoria == TESORERIA:
        excep = [r for r in rs if r.via == "excepcion"]
        if excep:
            return "Excepción de prescripción ante Tesorería", tesoreria_excepcion(p, excep, destino, hoy)
        if destino.lower().startswith(("juzgado", "s.j.l", "tribunal")):
            return "Demanda de prescripción contra el Fisco", tesoreria_demanda(p, rs, destino, hoy)
        return "Solicitud de prescripción a Tesorería", tesoreria_administrativa(p, rs, destino, hoy)
    if categoria == JPL:
        return "Solicitud de prescripción al Juzgado de Policía Local", jpl(p, rs, destino, hoy)
    if categoria == CONSUMO:
        titulo = "Excepción de prescripción" if any(r.via == "excepcion" for r in rs) else "Demanda de prescripción extintiva"
        return titulo, consumo(p, rs, destino, hoy)
    raise ValueError("Categoría desconocida.")


def _judicial_tesoreria(p: Persona, resultados: list[Resultado], ciudad: str, hoy: date) -> list[Bloque]:
    """Demanda judicial contra el Fisco, como segundo escrito cuando Tesorería rechaza la solicitud administrativa."""
    rs = [r for r in resultados if r.prescrita]
    if not rs:
        raise ValueError("Ninguna de estas deudas está prescrita hoy.")
    return tesoreria_demanda(p, rs, ciudad, hoy)


# ---------------------------------------------------------------- entradas públicas: el borrador lleva la nota interna

def autopista(p: Persona, resultados: list[Resultado], destino: str, juzgado: str, hoy: date,
              documento: str = "") -> tuple[str, list[Bloque]]:
    titulo, bloques = _autopista(p, resultados, destino, juzgado, hoy, documento)
    return titulo, bloques + [nota_interna(resultados)]


def armar(categoria: str, p: Persona, resultados: list[Resultado], destino: str, hoy: date) -> tuple[str, list[Bloque]]:
    titulo, bloques = _armar(categoria, p, resultados, destino, hoy)
    return titulo, bloques if categoria == AUTOPISTA else bloques + [nota_interna(resultados)]


def judicial_tesoreria(p: Persona, resultados: list[Resultado], ciudad: str, hoy: date) -> list[Bloque]:
    return _judicial_tesoreria(p, resultados, ciudad, hoy) + [nota_interna(resultados)]