from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
import json
import pytest
from fastapi import HTTPException
from app.miva import verificacion_sms as sms


def configurar(monkeypatch):
    monkeypatch.setattr(sms, 'config', replace(sms.config, sms_canal='identity_platform',
        identity_platform_api_key='prueba', identity_platform_auth_domain='prueba.firebaseapp.com',
        identity_platform_project_id='proyecto', identity_platform_app_id='app',
        identity_platform_tenant_id='temporal-prueba'))


def test_identity_exige_tenant_exclusivo_al_preparar(monkeypatch):
    configurar(monkeypatch)
    assert sms.config_publica_identity()['tenantId'] == 'temporal-prueba'
    monkeypatch.setattr(sms, 'config', replace(sms.config, identity_platform_tenant_id=''))
    assert sms.config_publica_identity() is None


def test_identity_no_borra_una_cuenta_permanente_fuera_del_tenant(monkeypatch):
    configurar(monkeypatch)
    borrados = []
    monkeypatch.setattr(sms, '_borrar_cuenta_google_con_tope', lambda *a: borrados.append(a), raising=False)
    monkeypatch.setattr(sms.EnviadorIdentityPlatform, '_verificar', lambda *a: {
        'sub':'permanente', 'firebase': {'sign_in_provider':'phone'}, 'auth_time':1, 'phone_number':'+56911111111'})
    monkeypatch.setattr(sms, '_solicitud_identity', lambda *a: ('56911111111',SimpleNamespace(id=1)))
    monkeypatch.setattr(sms.claves_sii, 'sobre_disponible', lambda: True)
    with pytest.raises(HTTPException):
        sms.EnviadorIdentityPlatform().confirmar(1, 'sesion', 'token', '')
    assert borrados == []


def test_barrido_reserva_reciente_ultima_pagina_fallida(monkeypatch):
    configurar(monkeypatch)
    ahora = sms.base.ahora()
    edad = timedelta(days=1)
    viejo = str(int((ahora - edad - timedelta(seconds=1)).timestamp()*1000))
    llamadas = []
    def pagina(token):
        llamadas.append(('pagina', token))
        if token is None:
            return {'users':[{'localId':'temporal', 'createdAt':viejo, 'lastLoginAt':viejo, 'phoneNumber':'+56911111111'}], 'nextPageToken':'siguiente'}
        raise RuntimeError('respuesta final ilegible')
    def borrar(uid): llamadas.append(('borrar',uid)); return True
    with pytest.raises(sms.ResultadoIdentityDesconocido):
        sms._barrer_identity(pagina, borrar, edad, ahora)
    assert not any(x[0] == 'borrar' for x in llamadas)


def test_barrido_espera_edad_minima_y_borra_solo_temporal(monkeypatch):
    configurar(monkeypatch)
    ahora = sms.base.ahora()
    edad = timedelta(days=1)
    ms = lambda delta: str(int((ahora-delta).timestamp()*1000))
    borrados = []
    usuarios = [{'localId':'temporal-vencida','createdAt':ms(edad+timedelta(seconds=1)),'lastLoginAt':ms(edad+timedelta(seconds=1)),'phoneNumber':'+56911111111'},
                {'localId':'reserva-vigente','createdAt':ms(timedelta(minutes=10)),'lastLoginAt':ms(timedelta(minutes=10)),'phoneNumber':'+56922222222'}]
    assert sms._barrer_identity(lambda _: {'users':usuarios},lambda uid: borrados.append(uid) or True,edad,ahora) == 1
    assert borrados == ['temporal-vencida']
    with pytest.raises(ValueError):
        sms._barrer_identity(lambda _: {'users':usuarios},lambda uid: True,timedelta(minutes=10),ahora)


def test_respuesta_borrado_ilegible_es_desconocida(monkeypatch):
    configurar(monkeypatch)
    ahora = sms.base.ahora()
    ms = str(int((ahora-timedelta(days=2)).timestamp()*1000))
    with pytest.raises(sms.ResultadoIdentityDesconocido):
        sms._barrer_identity(lambda _: {'users':[{'localId':'temporal','createdAt':ms,'lastLoginAt':ms,'phoneNumber':'+56911111111'}]},
                             lambda _: None,timedelta(days=1),ahora)


@pytest.fixture
def identidad_local(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.modelos import Base
    motor = create_engine(f'sqlite:///{tmp_path / "identity.db"}', connect_args={'check_same_thread':False})
    Base.metadata.create_all(motor)
    sesiones = sessionmaker(motor, expire_on_commit=False)
    monkeypatch.setattr(sms, 'sesion', sesiones.begin)
    try:
        yield sesiones
    finally:
        motor.dispose()


def test_barrido_protege_reserva_vigente_y_procesa_vencida(monkeypatch, identidad_local):
    import google.auth
    configurar(monkeypatch)
    reloj = sms.base.ahora()
    viejo = str(int((reloj-timedelta(days=3)).timestamp()*1000))
    llamadas = []
    def pedido(url, method='GET', **kw):
        llamadas.append((url,method))
        datos = {'users':[{'localId':'temporal','createdAt':viejo,'lastLoginAt':viejo,'phoneNumber':'+56911111111'}]} if method == 'GET' else {}
        return SimpleNamespace(status=200, data=json.dumps(datos).encode())
    monkeypatch.setattr(sms, '_transporte_google', lambda: pedido)
    cred = SimpleNamespace(token='falso', refresh=lambda _: None)
    monkeypatch.setattr(google.auth, 'default', lambda **_: (cred,'proyecto'))
    sms._crear_solicitud_identity('a'*64, '56911111111', 'b'*64, 'c'*64)
    with pytest.raises(sms.ResultadoIdentityDesconocido):
        sms.limpiar_cuentas_identity()
    assert llamadas == []
    monkeypatch.setattr(sms.base, 'ahora', lambda: reloj + sms.base.VIGENCIA + timedelta(seconds=1))
    assert sms.limpiar_cuentas_identity() == 1
    assert len(llamadas) == 2
    assert all('/projects/proyecto/tenants/temporal-prueba/accounts:' in url for url, _ in llamadas)


def test_barrido_cuenta_antigua_reingresada_reciente_se_conserva(monkeypatch):
    configurar(monkeypatch)
    ahora = sms.base.ahora()
    viejo = str(int((ahora-timedelta(days=3)).timestamp()*1000))
    reciente = str(int((ahora-timedelta(minutes=1)).timestamp()*1000))
    borrados = []
    datos = {'users':[{'localId':'temporal','createdAt':viejo,'lastLoginAt':reciente,'phoneNumber':'+56911111111'}]}
    assert sms._barrer_identity(lambda _: datos,lambda uid: borrados.append(uid) or True,timedelta(days=1),ahora) == 0
    assert borrados == []


@pytest.mark.parametrize('datos,status', [(b'',200),(b'no-json',200),(b'{}',403),
                                          (b'{"error":{"message":"fallo"}}',200), (b'{"otra":1}',200)])
def test_borrado_respuesta_desconocida_falla(monkeypatch, identidad_local, datos, status):
    import google.auth
    configurar(monkeypatch)
    reloj=sms.base.ahora()
    viejo=str(int((reloj-timedelta(days=3)).timestamp()*1000))
    def pedido(url,method='GET',**kw):
        if method == 'GET':
            return SimpleNamespace(status=200,data=json.dumps({'users':[{'localId':'temporal','createdAt':viejo,
                'lastLoginAt':viejo,'phoneNumber':'+56911111111'}]}).encode())
        return SimpleNamespace(status=status,data=datos)
    monkeypatch.setattr(sms, '_transporte_google', lambda: pedido)
    monkeypatch.setattr(google.auth, 'default', lambda **_: (SimpleNamespace(token='x', refresh=lambda _:None),'proyecto'))
    with pytest.raises(sms.ResultadoIdentityDesconocido):
        sms.limpiar_cuentas_identity()


def test_reserva_nueva_espera_barrido_en_curso(monkeypatch, identidad_local):
    import google.auth
    import threading
    configurar(monkeypatch)
    leyendo, terminar, reservada = threading.Event(), threading.Event(), threading.Event()
    errores = []
    def pedido(url, method='GET', **kw):
        leyendo.set()
        assert terminar.wait(5)
        return SimpleNamespace(status=200, data=b'{"users":[]}')
    monkeypatch.setattr(sms, '_transporte_google', lambda: pedido)
    monkeypatch.setattr(google.auth, 'default', lambda **_: (SimpleNamespace(token='x',refresh=lambda _:None),'proyecto'))
    def barrer():
        try: sms.limpiar_cuentas_identity()
        except Exception as x: errores.append(x)
    def reservar():
        try:
            sms._crear_solicitud_identity('a'*64,'56911111111','b'*64,'c'*64)
            reservada.set()
        except Exception as x: errores.append(x)
    primero=threading.Thread(target=barrer); primero.start()
    assert leyendo.wait(5)
    segundo=threading.Thread(target=reservar); segundo.start()
    assert not reservada.wait(.2)
    terminar.set(); primero.join(5); segundo.join(5)
    assert not errores and not primero.is_alive() and not segundo.is_alive() and reservada.is_set()


def test_dos_cuentas_solo_telefono_igual_edad_solo_temporal_en_tenant(monkeypatch, identidad_local):
    import google.auth
    configurar(monkeypatch)
    ahora = sms.base.ahora()
    viejo = str(int((ahora-timedelta(days=3)).timestamp()*1000))
    cuentas = {'permanente':None, 'temporal':'temporal-prueba'}
    borradas = []
    def pedido(url, method='GET', body=None, **kw):
        assert '/projects/proyecto/tenants/temporal-prueba/accounts:' in url
        if method == 'GET':
            usuarios=[{'localId':uid,'createdAt':viejo,'lastLoginAt':viejo,'phoneNumber':'+56911111111'}
                      for uid, tenant in cuentas.items() if tenant == 'temporal-prueba']
            return SimpleNamespace(status=200,data=json.dumps({'users':usuarios}).encode())
        uid=json.loads(body)['localId']
        assert cuentas[uid] == 'temporal-prueba'
        borradas.append(uid)
        return SimpleNamespace(status=200,data=b'{}')
    monkeypatch.setattr(sms, '_transporte_google', lambda: pedido)
    monkeypatch.setattr(google.auth, 'default', lambda **_: (SimpleNamespace(token='x',refresh=lambda _:None),'proyecto'))
    assert sms.limpiar_cuentas_identity() == 1
    assert borradas == ['temporal'] and cuentas['permanente'] is None


def test_barrido_ultima_pagina_ilegible_no_elimina(monkeypatch, identidad_local):
    import google.auth
    configurar(monkeypatch)
    ahora=sms.base.ahora()
    viejo=str(int((ahora-timedelta(days=3)).timestamp()*1000))
    borradas=[]
    def pedido(url, method='GET', **kw):
        if method == 'POST':
            borradas.append(url)
            return SimpleNamespace(status=200,data=b'{}')
        if 'nextPageToken=' in url:
            return SimpleNamespace(status=200,data=b'{')
        body={'users':[{'localId':'temporal','createdAt':viejo,'lastLoginAt':viejo,'phoneNumber':'+56911111111'}],
              'nextPageToken':'siguiente'}
        return SimpleNamespace(status=200,data=json.dumps(body).encode())
    monkeypatch.setattr(sms, '_transporte_google', lambda: pedido)
    monkeypatch.setattr(google.auth, 'default', lambda **_: (SimpleNamespace(token='x',refresh=lambda _:None),'proyecto'))
    with pytest.raises(sms.ResultadoIdentityDesconocido):
        sms.limpiar_cuentas_identity()
    assert borradas == []


def test_cli_rechaza_edad_inferior_sin_consultar_google(monkeypatch):
    import google.auth
    from app import admin
    configurar(monkeypatch)
    monkeypatch.setattr(admin, '_preparar', lambda _: None)
    llamadas=[]
    monkeypatch.setattr(google.auth, 'default', lambda **_: llamadas.append(True))
    with pytest.raises(SystemExit):
        admin.main(['limpiar-identity','--edad-horas','1'])
    assert llamadas == []


def test_provider_telefono_se_admite_y_otro_metodo_se_conserva(monkeypatch):
    configurar(monkeypatch)
    ahora=sms.base.ahora()
    viejo=str(int((ahora-timedelta(days=3)).timestamp()*1000))
    def user(uid,prov):
        return {'localId':uid,'createdAt':viejo,'lastLoginAt':viejo,'phoneNumber':'+56911111111',
                'providerUserInfo':[{'providerId':prov}]}
    borrados=[]
    assert sms._barrer_identity(lambda _: {'users':[user('tel','phone'),user('otra','password')]},
                                 lambda uid: borrados.append(uid) or True,timedelta(days=1),ahora) == 1
    assert borrados == ['tel']


def test_barrido_con_las_respuestas_reales_de_google(monkeypatch, identidad_local):
    """Revisión de Claude (29-11): Identity Toolkit agrega «kind» a sus respuestas y omite «users» cuando no hay
    cuentas. Antes el borrado exigía {} y la lista exigía «users»: el barrido fallaba siempre contra Google."""
    import google.auth
    configurar(monkeypatch)
    ahora = sms.base.ahora()
    viejo = str(int((ahora-timedelta(days=3)).timestamp()*1000))
    cuentas = ['temporal']
    borradas = []
    def pedido(url, method='GET', body=None, **kw):
        if method == 'GET':
            cuerpo = {'kind': 'identitytoolkit#DownloadAccountResponse'}
            if cuentas:
                cuerpo['users'] = [{'localId': uid, 'createdAt': viejo, 'lastLoginAt': viejo,
                                    'phoneNumber': '+56911111111'} for uid in cuentas]
            return SimpleNamespace(status=200, data=json.dumps(cuerpo).encode())
        borradas.append(json.loads(body)['localId'])
        return SimpleNamespace(status=200, data=b'{"kind": "identitytoolkit#DeleteAccountResponse"}')
    monkeypatch.setattr(sms, '_transporte_google', lambda: pedido)
    monkeypatch.setattr(google.auth, 'default', lambda **_: (SimpleNamespace(token='x',refresh=lambda _:None),'proyecto'))
    assert sms.limpiar_cuentas_identity() == 1 and borradas == ['temporal']
    cuentas.clear()  # el tenant vacío: la respuesta no trae «users»
    assert sms.limpiar_cuentas_identity() == 0 and borradas == ['temporal']


@pytest.mark.parametrize('cuerpo', [{'kind': 1}, {'kind': 'x', 'otra': 1}, {'users': 'no-lista'}])
def test_lista_con_forma_desconocida_no_borra(monkeypatch, cuerpo):
    configurar(monkeypatch)
    with pytest.raises(sms.ResultadoIdentityDesconocido):
        sms._barrer_identity(lambda _: cuerpo, lambda _: True, timedelta(days=1), sms.base.ahora())


def test_borrado_no_existente_es_idempotente_con_respuesta_legible(monkeypatch, identidad_local):
    import google.auth
    configurar(monkeypatch)
    ahora=sms.base.ahora()
    viejo=str(int((ahora-timedelta(days=3)).timestamp()*1000))
    def pedido(url, method='GET', **kw):
        if method == 'GET':
            cuerpo={'users':[{'localId':'temporal','createdAt':viejo,'lastLoginAt':viejo,'phoneNumber':'+56911111111'}]}
            return SimpleNamespace(status=200,data=json.dumps(cuerpo).encode())
        return SimpleNamespace(status=400,data=b'{"error":{"message":"USER_NOT_FOUND"}}')
    monkeypatch.setattr(sms, '_transporte_google', lambda: pedido)
    monkeypatch.setattr(google.auth, 'default', lambda **_: (SimpleNamespace(token='x',refresh=lambda _:None),'proyecto'))
    assert sms.limpiar_cuentas_identity() == 1
