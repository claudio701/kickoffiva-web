"""Clase base de los modelos con «sobre»: una columna de texto que guarda, cifrado, un JSON completo.

Todo el cifrado pasa por `Cifrador.sellar` y `Cifrador.abrir` (app/cifrado.py); aquí no hay criptografía.

Cómo se usa (los demás módulos no necesitan saber más que esto):

    class Empresa(ConSobre, Base):
        __tablename__ = "empresas"
        __dueno__ = ("u", "usuario_id")                    # ("e", "empresa_id") | ("u", "usuario_id") | None
        sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
        version: Mapped[int] = mapped_column(Integer, nullable=False)
        datos_cifrados: Mapped[str] = mapped_column(Text, nullable=False)
        __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
        tasa_ppm = campo("tasa_ppm", Decimal, "0")

    e = Empresa(usuario_id=u.id, rut_hash=h, tasa_ppm=Decimal("0.25"))     # los campos se aceptan en el constructor
    e.sellar({"nombre": "Pyme", "rut": "76.123.456-7", "tasa_ppm": "0.25"})   # reemplaza TODO el contenido
    e.tasa_ppm = Decimal("1.5")                            # queda guardado al confirmar
    datos = e.abrir()                                      # copia: cambiarla no cambia nada
    e.sellar(e.abrir() | {"giro": "Panadería"})            # cambiar claves sin perder las demás

Reglas:
- `Modelo.campo` NO es una columna: cualquier uso dentro de una consulta lanza TypeError (también == y !=).
  Para filtrar se usan las columnas de huella (`particion_hash`, `periodo_hash`…) y lo demás se compara en Python.
- Lo que se lee es una copia. Para cambiar una lista o un diccionario: leer, armar el valor nuevo y asignarlo
  (`c.pauta = [...]`). Si alguien modifica por dentro la lista o el diccionario que leyó de un campo
  (`est.huellas[k] = v`), el cambio se asigna solo y también queda guardado; lo que entrega `abrir()` es inerte.
- La fila lleva un sello al azar desde que se construye y una versión que sube solo cuando cambia el sobre: si otro
  proceso cambió la fila, guardar lanza `sqlalchemy.orm.exc.StaleDataError` y no pisa nada.
- Nadie fuera de este archivo asigna la columna del sobre; un texto que no sea un sobre v2 se rechaza.
- `update()` y `delete()` directos solo pueden tocar columnas en claro; un sobre sin instancia se arma con
  `sellar_suelto` y se lee con `abrir_suelto`.
- No sirven con estos modelos: `Session.merge()` (se rechaza al guardar) ni las inserciones masivas del ORM
  (`insert(Modelo)` con lista de filas, `bulk_save_objects`): no pasan por el sellado y la base las rechaza por
  falta de sobre.
"""

from __future__ import annotations

import copy
import json
import re
import secrets
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import event
from sqlalchemy import inspect as _inspeccionar
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified, instance_state

# Siempre con fullmatch. 720 = base64url sin relleno de nonce (12) + 512 bytes de contenido (el relleno mínimo de
# app/cifrado.py, RELLENO_MINIMO) + etiqueta (16): ningún sobre de app/cifrado.py mide menos de 732 caracteres.
FORMATO_SOBRE = re.compile(r"v2\.[0-9a-f]{8}\.[A-Za-z0-9_-]{720,}")


def forma_de_sobre(valor) -> bool:
    """¿Tiene `valor` la forma de un sobre v2 de app/cifrado.py? Formato, largo mínimo y largo exacto de un contenido
    rellenado (múltiplo de 256 bytes). No prueba que esté cifrado, pero rechaza texto legible y JSON en base64.
    Es la misma condición que la CHECK de PostgreSQL de las migraciones 0014 y 0015 (LARGO_V2)."""
    return (isinstance(valor, str) and FORMATO_SOBRE.fullmatch(valor) is not None
            and ((len(valor) - 12) * 3 // 4 - 28) % 256 == 0)


FORMATO_SELLO = re.compile(r"[A-Za-z0-9_-]{22}")
TIPOS = (None, int, str, bool, date, Decimal, list, dict)

REGISTRO: list[type] = []  # todas las clases con sobre (lo usan recifrar, el canario y las pruebas)

_COPIA, _SUCIO, _GEN, _CONSTRUIDO = "_sobre_copia", "_sobre_sucio", "_sobre_generacion", "_sobre_construido"


def nuevo_sello() -> str:
    """Identificador al azar de la fila (16 bytes → 22 caracteres). Entra en el dato autenticado del sobre."""
    return secrets.token_urlsafe(16)


def _cifrador():
    from .cifrado import cifrador  # import tardío: las migraciones cargan los modelos sin llaves ni criptografía

    return cifrador()


def huella(contexto: str, *partes) -> str:
    """Huella por partes (HMAC con la llave de huellas): `cifrador().indice_partes(contexto, *partes)`."""
    return _cifrador().indice_partes(contexto, *partes)


# ---------------------------------------------------------------- contenido: solo JSON

def _a_json(valor):
    if isinstance(valor, date):  # también datetime: queda como texto ISO
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    raise TypeError(f"Un sobre solo guarda JSON: no admite {type(valor).__name__}.")


def _normalizar(valor):
    """Deja el valor como quedará al releerlo de la base (fechas en ISO, decimales como texto, tuplas como
    listas) y lo copia entero. Lanza TypeError o ValueError si algo no se puede guardar como JSON."""
    return json.loads(json.dumps(valor, ensure_ascii=False, allow_nan=False, default=_a_json))


# ---------------------------------------------------------------- listas y diccionarios leídos de un campo

class _Vivo:
    """Lista o diccionario que entrega un campo: es una copia propia de quien la leyó (nunca el contenido interno
    ni el valor por omisión), pero si se modifica por dentro se vuelve a asignar sola al campo, para que el cambio
    no se pierda en silencio. `abrir()` en cambio entrega copias inertes."""

    _sobre_avisar = None

    def _sobre_cambio(self) -> None:
        avisar = self._sobre_avisar
        if avisar is None:
            return
        elementos = dict.items(self) if isinstance(self, dict) else enumerate(list.__iter__(self))
        for clave, v in list(elementos):  # lo recién puesto adentro también queda vivo
            if isinstance(v, (list, dict)) and not isinstance(v, _Vivo):
                (dict if isinstance(self, dict) else list).__setitem__(self, clave, _envolver(v, avisar))
        avisar()


def _con_aviso(base, nombre):
    original = getattr(base, nombre)

    def metodo(self, *a, **k):
        r = original(self, *a, **k)
        self._sobre_cambio()
        return r

    metodo.__name__ = nombre
    return metodo


class _ListaViva(_Vivo, list):
    def __deepcopy__(self, memo):
        return [copy.deepcopy(v, memo) for v in self]

    def __reduce__(self):
        return (list, ([copy.deepcopy(v) for v in self],))


class _DictVivo(_Vivo, dict):
    def __deepcopy__(self, memo):
        return {k: copy.deepcopy(v, memo) for k, v in self.items()}

    def __reduce__(self):
        return (dict, ({k: copy.deepcopy(v) for k, v in self.items()},))


for _n in ("append", "extend", "insert", "pop", "remove", "clear", "sort", "reverse", "__setitem__", "__delitem__",
           "__iadd__", "__imul__"):
    setattr(_ListaViva, _n, _con_aviso(list, _n))
for _n in ("__setitem__", "__delitem__", "pop", "popitem", "clear", "update", "__ior__"):
    setattr(_DictVivo, _n, _con_aviso(dict, _n))
del _n


def _setdefault_vivo(self, clave, defecto=None):
    """Como dict.setdefault, pero devuelve lo que quedó adentro (ya vivo): `d.setdefault(k, []).append(x)` se guarda."""
    if clave not in self:
        dict.__setitem__(self, clave, defecto)
        self._sobre_cambio()
    return dict.__getitem__(self, clave)


_DictVivo.setdefault = _setdefault_vivo


def _envolver(valor, avisar):
    """Copia `valor` (JSON) con sus listas y diccionarios vivos; todos avisan a la misma raíz."""
    if isinstance(valor, dict):
        d = _DictVivo()
        for k, v in valor.items():
            dict.__setitem__(d, k, _envolver(v, avisar))
        d._sobre_avisar = avisar
        return d
    if isinstance(valor, (list, tuple)):
        lista = _ListaViva()
        for v in valor:
            list.append(lista, _envolver(v, avisar))
        lista._sobre_avisar = avisar
        return lista
    return valor


def _generacion(obj, nombre: str) -> tuple[int, int]:
    g = obj.__dict__.get(_GEN) or {}
    return g.get("", 0), g.get(nombre, 0)


def _subir_generacion(obj, nombre: str) -> None:
    g = obj.__dict__.setdefault(_GEN, {})
    g[nombre] = g.get(nombre, 0) + 1


# ---------------------------------------------------------------- campos

def _fecha(texto: str, atributo: str) -> date:
    """date.fromisoformat sin copiar el texto en el mensaje (puede ser un dato del cliente o del sobre). Se lanza
    FUERA del except: con «from None» Starlette (BaseHTTPMiddleware) repone el error original como causa."""
    try:
        return date.fromisoformat(texto)
    except ValueError:
        pass
    raise ValueError(f"{atributo} recibe una fecha AAAA-MM-DD.")


def _tipos_declarados(Modelo, contenido: dict) -> dict:
    """Pasa por el tipo de su campo cada clave declarada (lo que sí deja pasar es lo mismo que se lee y se asigna)."""
    for nombre, c in Modelo.__campos__.items():
        if nombre in contenido:
            contenido[nombre] = c._guardar(contenido[nombre])
    return contenido


class _NoEsColumna:
    """Lo que devuelve `Modelo.campo`. No lanza al obtenerlo (el constructor de SQLAlchemy usa hasattr), pero
    cualquier uso dentro de una consulta lanza TypeError, también `==` y `!=`."""

    __slots__ = ("_nombre",)

    def __init__(self, nombre: str):
        object.__setattr__(self, "_nombre", nombre)

    def _no(self, *_, **__):
        raise TypeError(f"{self._nombre} vive dentro del sobre cifrado: no se puede usar en SQL")

    __eq__ = __ne__ = __lt__ = __le__ = __gt__ = __ge__ = __clause_element__ = _no
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = __neg__ = __invert__ = _no
    __and__ = __or__ = __rand__ = __ror__ = __mod__ = __setattr__ = _no
    __hash__ = None  # type: ignore[assignment]

    def __getattr__(self, nombre: str):
        if nombre.startswith("__") and nombre.endswith("__"):
            raise AttributeError(nombre)  # protocolos de Python (copy, pickle, inspect): no es un uso en SQL
        self._no()

    def __repr__(self) -> str:
        return f"<campo del sobre {self._nombre}>"


class Campo:
    """Descriptor de un campo del sobre. Desde la instancia lee y escribe la clave `nombre` del contenido; desde
    la clase devuelve un objeto que no se puede usar en SQL."""

    def __init__(self, nombre: str, tipo=None, defecto=None):
        if tipo not in TIPOS:
            raise TypeError("Tipo de campo no admitido: int, str, bool, date, Decimal, list o dict.")
        self.nombre, self.tipo = nombre, tipo
        self.defecto = self._guardar(defecto)  # ya en forma JSON; nunca se entrega sin copiar
        self.atributo = nombre

    def __set_name__(self, clase, atributo: str) -> None:
        self.atributo = f"{clase.__name__}.{atributo}"

    def _guardar(self, valor):
        """Valor de Python → valor JSON, con el tipo comprobado. None siempre se admite."""
        if valor is None:
            return None
        t = self.tipo
        if t is None or t is list or t is dict:
            if t is list and not isinstance(valor, (list, tuple)):
                raise TypeError(f"{self.atributo} recibe una lista.")
            if t is dict and not isinstance(valor, dict):
                raise TypeError(f"{self.atributo} recibe un diccionario.")
            return _normalizar(valor)
        if t is bool:
            if not isinstance(valor, bool):
                raise TypeError(f"{self.atributo} recibe verdadero o falso.")
            return valor
        if t is int:
            if isinstance(valor, bool) or not isinstance(valor, int):
                raise TypeError(f"{self.atributo} recibe un número entero.")
            return valor
        if t is str:
            if not isinstance(valor, str):
                raise TypeError(f"{self.atributo} recibe un texto.")
            return valor
        if t is date:
            if isinstance(valor, datetime):
                raise TypeError(f"{self.atributo} recibe una fecha sin hora.")
            if isinstance(valor, date):
                return valor.isoformat()
            if isinstance(valor, str):
                return _fecha(valor, self.atributo).isoformat()
            raise TypeError(f"{self.atributo} recibe una fecha.")
        if t is Decimal:
            if isinstance(valor, bool) or not isinstance(valor, (Decimal, int, float, str)):
                raise TypeError(f"{self.atributo} recibe un número decimal.")
            d = valor if isinstance(valor, Decimal) else Decimal(str(valor))
            if not d.is_finite():
                raise ValueError(f"{self.atributo} recibe un número finito.")
            return str(d)
        raise TypeError("Tipo de campo no admitido.")  # pragma: no cover

    def _leer(self, obj, valor):
        """Valor JSON → valor de Python, siempre una copia (nunca el contenido interno ni el valor por omisión)."""
        if valor is None:
            return None
        if self.tipo is date and isinstance(valor, str):
            return _fecha(valor, self.atributo)
        if self.tipo is Decimal:
            return Decimal(str(valor))
        if not isinstance(valor, (list, dict)):
            return valor
        leido = [_generacion(obj, self.nombre)]

        def avisar() -> None:
            if _generacion(obj, self.nombre) != leido[0]:
                raise RuntimeError(f"{self.atributo}: este valor se leyó antes de otro cambio del mismo campo; "
                                   "vuelve a leerlo antes de modificarlo.")
            self.__set__(obj, raiz)
            leido[0] = _generacion(obj, self.nombre)

        raiz = _envolver(valor, avisar)
        return raiz

    def __get__(self, obj, clase=None):
        if obj is None:
            return _NoEsColumna(self.atributo)
        return self._leer(obj, obj._sobre_contenido().get(self.nombre, self.defecto))

    def __set__(self, obj, valor) -> None:
        guardado = self._guardar(valor)
        obj._sobre_preparar()
        obj._sobre_contenido()[self.nombre] = guardado
        _subir_generacion(obj, self.nombre)
        obj._sobre_marcar()

    def __delete__(self, obj) -> None:
        raise AttributeError(f"{self.atributo} no se borra: asígnale None.")


def campo(nombre: str, tipo=None, defecto=None) -> Campo:
    """Campo del sobre. `tipo`: int, str, bool, date, Decimal, list, dict o None (cualquier JSON). `defecto` es lo
    que se lee si la clave no está; si es una lista o un diccionario, cada lectura entrega una copia propia."""
    return Campo(nombre, tipo, defecto)


# ---------------------------------------------------------------- clase base

class ConSobre:
    """Mezcla para los modelos con sobre. Cada modelo declara `sello`, `version` (salvo que lleve su propio control,
    con `__sin_version__ = True`), la columna del sobre y sus campos."""

    __sobre__: str = "datos_cifrados"  # nombre de la columna del sobre
    __dueno__: tuple[str, str] | None = None  # ("e", "empresa_id") | ("u", "usuario_id") | None → «-»
    __sin_version__: bool = False  # True solo en Conversacion (control propio con update() condicional)
    __registrar__: bool = True  # False en modelos de ejemplo de las pruebas: no entran en REGISTRO
    # True: el sobre lleva adentro el id de su fila («_id») y no abre en otra. Para tablas con dueño «-» que dan
    # acceso (usuarios): ahí todas las filas comparten dueño y el par (sello, sobre) se podría llevar a otra fila.
    __atar_id__: bool = False

    def __init_subclass__(cls, **kw) -> None:
        super().__init_subclass__(**kw)  # aquí la clase declarativa queda mapeada
        if "__tablename__" not in cls.__dict__:
            return
        mapeo = _inspeccionar(cls)
        faltan = [c for c in ("sello", cls.__sobre__) if c not in mapeo.columns]
        if cls.__dueno__ is not None:
            prefijo, atributo = cls.__dueno__
            if prefijo not in ("e", "u") or atributo not in mapeo.columns:
                raise TypeError(f"{cls.__name__}.__dueno__ debe ser ('e'|'u', columna existente) o None.")
        if faltan:
            raise TypeError(f"{cls.__name__} es un modelo con sobre y le falta la columna: {', '.join(faltan)}.")
        if (mapeo.version_id_col is None or mapeo.version_id_generator is not False) and not cls.__sin_version__:
            raise TypeError(f"{cls.__name__} necesita __mapper_args__ = {{'version_id_col': version, "
                            "'version_id_generator': False}.")
        cls.__campos__ = {c.nombre: c for k in reversed(cls.__mro__) for c in vars(k).values()
                          if isinstance(c, Campo)}
        validacion = next(vars(k)["validar_sobre"] for k in cls.__mro__ if "validar_sobre" in vars(k))
        if not isinstance(validacion, classmethod):
            raise TypeError(f"{cls.__name__}.validar_sobre debe ser @classmethod: también se usa sin instancia "
                            "(sellar_suelto).")
        cls.__valida__ = validacion is not vars(ConSobre)["validar_sobre"]
        event.listen(getattr(cls, cls.__sobre__), "set", _validar_columna, propagate=True)
        event.listen(cls, "init", _al_construir, propagate=True)
        event.listen(cls, "expire", _al_expirar, propagate=True)
        event.listen(cls, "refresh", _al_refrescar, propagate=True)
        if cls.__registrar__:
            REGISTRO.append(cls)

    # ---- interfaz pública

    def abrir(self) -> dict:
        """COPIA profunda del contenido del sobre (lo guardado, más lo cambiado y aún no confirmado).
        Modificar lo que devuelve no cambia nada: para cambiar, `sellar` o asignar un campo."""
        d = copy.deepcopy(self._sobre_contenido())
        if type(self).__atar_id__:
            d.pop("_id", None)  # el id de la fila es un control interno del sobre, no un dato
        return d

    def sellar(self, datos: dict) -> None:
        """Reemplaza el contenido completo y marca la instancia para volver a cifrarla al guardar. Para cambiar
        algunas claves: `x.sellar(x.abrir() | cambios)`. Si `datos` omite un campo declarado que hoy tiene valor
        (por ejemplo la contraseña o el rol de una cuenta), lanza ValueError en vez de borrarlo en silencio: hay
        que incluirlo, aunque sea con None."""
        if not isinstance(datos, dict):
            raise TypeError("sellar recibe un diccionario.")
        nuevo = _tipos_declarados(type(self), _normalizar(datos))
        if type(self).__atar_id__:
            nuevo.pop("_id", None)  # lo pone _sobre_cerrar al guardar, con la llave primaria de esta fila
        self._sobre_preparar()
        actual = self._sobre_contenido()
        perdidos = [n for n in type(self).__campos__ if actual.get(n) is not None and n not in nuevo]
        if perdidos:
            raise ValueError(f"{type(self).__name__}.sellar() omite campos que hoy tienen valor "
                             f"({', '.join(sorted(perdidos))}): inclúyelos o usa x.sellar(x.abrir() | cambios).")
        self.__dict__[_COPIA] = nuevo
        _subir_generacion(self, "")
        self._sobre_marcar()

    @classmethod
    def validar_sobre(cls, datos: dict) -> None:
        """Opcional por modelo. Se llama con el contenido completo antes de sellar (al guardar y en
        `sellar_suelto`); lanza si no vale. Por omisión no exige nada."""

    # ---- interno

    def _sobre_dueno(self) -> str:
        return _texto_dueno(type(self), None if self.__dueno__ is None else getattr(self, self.__dueno__[1]))

    def _sobre_contenido(self) -> dict:
        """El diccionario interno (no es copia: no sale de este archivo). Abre el sobre la primera vez."""
        d = self.__dict__.get(_COPIA)
        if d is None:
            valor = getattr(self, self.__sobre__, None)  # si la fila está vencida, esto la recarga
            d = self.__dict__.get(_COPIA)
            if d is None and valor is None and instance_state(self).has_identity:
                # Fila ya guardada sin sobre (escrita por el programa antiguo o sin traspasar): leerla como {} daría
                # montos 0 y período vacío en silencio
                raise ValueError(f"{type(self).__name__}: la fila guardada no tiene sobre (¿falta el traspaso?).")
            if d is None:
                d = {} if valor is None else _cifrador().abrir(valor, self.__tablename__, self.__sobre__,
                                                                self._sobre_dueno(), self.sello)
                if type(self).__atar_id__ and "_id" in d and d["_id"] != _id_de(self):
                    raise ValueError(f"{type(self).__name__}: el sobre no corresponde a esta fila.")
                self.__dict__[_COPIA] = d
        return d

    def _sobre_preparar(self) -> None:
        """Antes de cambiar: deja cargada la columna del sobre (recargar una fila vencida borra la copia en
        memoria, así que tiene que ocurrir antes de escribir en ella)."""
        estado = instance_state(self)
        if estado.persistent or estado.detached:
            getattr(self, self.__sobre__)

    def _sobre_marcar(self) -> None:
        """Marca la instancia para sellarla al guardar. Si ya existe en la base, además sube la versión en 1 (una
        vez por guardado) y avisa a la sesión, para que el cambio no se pierda aunque nada más esté sucio."""
        if self.__dict__.get(_SUCIO):
            return
        self.__dict__[_SUCIO] = True
        estado = instance_state(self)
        if estado.persistent or estado.detached:
            flag_modified(self, self.__sobre__)  # la versión sube en _sobre_cerrar, al guardar

    def _sobre_cerrar(self) -> None:
        """Valida y sella el contenido en la columna. Lo llama solo el escucha de guardado."""
        contenido = self._sobre_contenido()
        if type(self).__valida__:
            type(self).validar_sobre(copy.deepcopy(contenido))
        if type(self).__atar_id__ and _id_de(self) is not None:
            contenido["_id"] = _id_de(self)
        valor = _cifrador().sellar(contenido, self.__tablename__, self.__sobre__, self._sobre_dueno(), self.sello)
        estado = instance_state(self)
        if estado.has_identity and estado.mapper.version_id_col is not None and not self.__dict__.pop("_sobre_sin_subir", False):
            # Desde la versión CONFIRMADA (la que irá en el WHERE), no desde la que haya en memoria: así un refresh o
            # expire de `version` entre el cambio y el guardado no deja salir el UPDATE sin subirla
            confirmada = estado.committed_state.get("version", self.version)
            self.version = confirmada + 1
        self.__dict__["_sobre_permiso"] = True
        try:
            setattr(self, self.__sobre__, valor)
        finally:
            self.__dict__.pop("_sobre_permiso", None)
        self.__dict__[_SUCIO] = False


def _id_de(obj):
    """Llave primaria de una fila ya guardada (None si todavía no existe en la base)."""
    identidad = instance_state(obj).identity
    return identidad[0] if identidad and len(identidad) == 1 else None


def _texto_dueno(Modelo, dueno_id) -> str:
    if Modelo.__dueno__ is None:
        if dueno_id is not None:
            raise ValueError(f"{Modelo.__name__} no tiene dueño: dueno_id debe ser None.")
        return "-"
    if isinstance(dueno_id, bool) or not isinstance(dueno_id, int):
        raise ValueError(f"{Modelo.__name__}: falta el dueño del sobre ({Modelo.__dueno__[1]}); la fila dueña "
                         "tiene que existir (flush) antes de sellar.")
    return f"{Modelo.__dueno__[0]}{dueno_id}"


def sellar_suelto(Modelo, dueno_id: int | None, sello: str, datos: dict, fila_id: int | None = None) -> str:
    """Sella `datos` para una fila de `Modelo` sin crear la instancia (para update()/insert() directos y para el
    traspaso). Devuelve el texto de la columna del sobre. Aplica `Modelo.validar_sobre`. En los modelos con
    `__atar_id__` (usuarios) el sobre lleva el id de su fila: `fila_id` es obligatorio."""
    if not isinstance(datos, dict):
        raise TypeError("sellar_suelto recibe un diccionario.")
    contenido = _tipos_declarados(Modelo, _normalizar(datos))
    contenido.pop("_id", None)
    Modelo.validar_sobre(copy.deepcopy(contenido))
    if Modelo.__atar_id__:
        if isinstance(fila_id, bool) or not isinstance(fila_id, int):
            raise ValueError(f"{Modelo.__name__}: el sobre lleva el id de su fila; sellar_suelto necesita fila_id.")
        contenido["_id"] = fila_id
    return _cifrador().sellar(contenido, Modelo.__tablename__, Modelo.__sobre__, _texto_dueno(Modelo, dueno_id), sello)


def abrir_suelto(Modelo, dueno_id: int | None, sello: str, valor: str, fila_id: int | None = None) -> dict:
    """Abre el texto de la columna del sobre de una fila de `Modelo` leída con select(Modelo.sello, Modelo.<sobre>,
    …), sin crear la instancia. Devuelve el JSON tal cual (fechas y decimales como texto). En los modelos con
    `__atar_id__`, si se pasa `fila_id` el sobre tiene que llevar ese id (si no, ValueError); el id no se devuelve."""
    d = _cifrador().abrir(valor, Modelo.__tablename__, Modelo.__sobre__, _texto_dueno(Modelo, dueno_id), sello)
    if Modelo.__atar_id__:
        if fila_id is not None and d.get("_id") != fila_id:
            raise ValueError(f"{Modelo.__name__}: el sobre no corresponde a esta fila.")
        d.pop("_id", None)
    return d


# ---------------------------------------------------------------- escuchas

def _al_construir(obj, args, kwargs) -> None:
    """Antes de aplicar los argumentos del constructor: sello propio y versión 1."""
    obj.sello = nuevo_sello()
    if _inspeccionar(type(obj)).version_id_col is not None:
        obj.version = 1
    obj.__dict__[_CONSTRUIDO] = True


def _olvidar(obj, atributos) -> None:
    if atributos is None or obj.__sobre__ in atributos:
        obj.__dict__.pop(_COPIA, None)
        obj.__dict__.pop(_SUCIO, None)
        _subir_generacion(obj, "")  # lo leído antes ya no se puede modificar por dentro


def _al_expirar(obj, atributos) -> None:
    _olvidar(obj, atributos)


def _al_refrescar(obj, contexto, atributos) -> None:
    _olvidar(obj, atributos)


def _validar_columna(obj, valor, anterior, iniciador) -> None:
    """La columna del sobre solo admite un sobre v2 (ni texto legible, ni vacío, ni v1)."""
    if not forma_de_sobre(valor):
        raise ValueError(f"{type(obj).__name__}.{obj.__sobre__} solo admite un sobre v2: usa sellar() o los campos.")
    if not obj.__dict__.get("_sobre_permiso"):
        # Asignación directa (solo debería venir de sellar_suelto): lo que hubiera en memoria deja de valer, y al
        # guardar se comprueba que ese sobre abra con el dueño y el sello de ESTA fila (se vuelve a sellar).
        obj.__dict__.pop(_COPIA, None)
        _subir_generacion(obj, "")
        obj.__dict__[_SUCIO] = True  # la versión sube al guardar (_sobre_cerrar)


def _cambio(estado, atributo: str) -> bool:
    return estado.attrs[atributo].history.has_changes()


@event.listens_for(Session, "before_flush")
def _antes_de_guardar(sesion, contexto, instancias) -> None:
    """Sella lo nuevo y lo marcado. Recorre solo session.new y session.dirty (nunca todo lo cargado)."""
    for obj in list(sesion.new):
        if not isinstance(obj, ConSobre):
            continue
        if not obj.__dict__.get(_CONSTRUIDO):
            # Session.merge() y similares copian las columnas a una instancia hecha sin constructor y dejan atrás el
            # contenido del sobre: se rechaza antes de guardar un sobre vacío en su lugar.
            raise ValueError(f"{type(obj).__name__}: una fila nueva con sobre se crea con su constructor "
                             "(Session.merge no está soportado).")
        if not isinstance(obj.sello, str) or FORMATO_SELLO.fullmatch(obj.sello) is None:
            raise ValueError(f"{type(obj).__name__}: la fila nueva no tiene un sello válido.")
        obj._sobre_cerrar()  # sin contenido se sella {}: nunca queda vacío
        if type(obj).__atar_id__:
            sesion.info.setdefault("_sobre_atar", []).append(obj)  # se vuelve a sellar con su id (abajo)
    for obj in list(sesion.dirty):
        if not isinstance(obj, ConSobre):
            continue
        estado = instance_state(obj)
        if _cambio(estado, "sello") or (obj.__dueno__ is not None and _cambio(estado, obj.__dueno__[1])):
            raise ValueError(f"{type(obj).__name__}: el sello y el dueño de un sobre ya guardado no se cambian.")
        if obj.__dict__.get(_SUCIO):
            obj._sobre_cerrar()


@event.listens_for(Session, "after_flush_postexec")
def _despues_de_guardar(sesion, contexto) -> None:
    """Las filas nuevas con `__atar_id__` recién tienen id después del INSERT: quedan marcadas para volver a sellarse
    con su id en el siguiente guardado (commit repite el guardado hasta que no queda nada pendiente). La versión no
    sube: la fila todavía no está confirmada, nadie más la pudo leer."""
    for obj in sesion.info.pop("_sobre_atar", ()):
        if instance_state(obj).persistent:
            obj.__dict__[_SUCIO] = True
            obj.__dict__["_sobre_sin_subir"] = True
            flag_modified(obj, obj.__sobre__)
