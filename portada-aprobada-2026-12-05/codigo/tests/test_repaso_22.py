from pathlib import Path
import shutil
import subprocess
import pytest

@pytest.mark.parametrize("respuesta", ["401", "sin_vigente"])
def test_identity_estado_desconocido_conserva_token(respuesta):
    node = shutil.which("node")
    if not node:
        pytest.skip("requiere Node")
    guion = Path(__file__).resolve().parents[1] / "static/js/mi-iva-identity.js"
    arnes = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const elementos = new Map(), destinos = [];
const elemento = id => { if (!elementos.has(id)) elementos.set(id, {addEventListener() {}, focus() {}, value: ''}); return elementos.get(id); };
const ctx = vm.createContext({ document: {getElementById: elemento}, window: {addEventListener() {}, location: {replace: x => destinos.push(x)}},
 fetch: async (u,o) => o.method === 'POST' ? {ok:false,status:401} : process.argv[2] === '401' ? {ok:false,status:401} : {ok:true,json:async()=>({})} });
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
vm.runInContext("idToken='token'; telefonoEscrito='telefono'; confirmarCodigo()", ctx).then(() => {
 assert.equal(vm.runInContext('idToken',ctx),'token'); assert.equal(destinos.length,0);
}).catch(e=>{console.error(e.message);process.exitCode=1});
"""
    subprocess.run([node, "-e", arnes, str(guion), respuesta], check=True, timeout=15)


def test_identity_salida_durante_get_no_redirige():
    node = shutil.which("node")
    if not node:
        pytest.skip("requiere Node")
    guion = Path(__file__).resolve().parents[1] / "static/js/mi-iva-identity.js"
    arnes = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const elementos = new Map(), destinos = [], eventos = {};
const elemento = id => { if (!elementos.has(id)) elementos.set(id, {addEventListener() {}, focus() {}, value: ''}); return elementos.get(id); };
let liberar;
const ctx = vm.createContext({ document: {getElementById: elemento}, window: {addEventListener: (n,f)=>eventos[n]=f, location: {replace: x => destinos.push(x)}},
 fetch: async (u,o) => o.method === 'POST' ? Promise.reject(Error()) : new Promise(r => liberar=r) });
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const tarea = vm.runInContext("idToken='token'; confirmarCodigo()", ctx);
setImmediate(async () => { eventos.pagehide(); liberar({ok:true,json:async()=>({vigente:true})}); await tarea;
 assert.equal(destinos.length,0);
});
"""
    subprocess.run([node, "-e", arnes, str(guion)], check=True, timeout=15)
