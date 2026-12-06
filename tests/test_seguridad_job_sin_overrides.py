"""Auditoría 21-11-2026, hallazgo A-04: la web lanza el Job del SII sin sobrescribir sus argumentos, para que su
cuenta no necesite `run.jobs.runWithOverrides` (ejecutar código propio con la cuenta que descifra las claves)."""

import types


def test_el_lanzamiento_no_lleva_overrides(monkeypatch):
    from app.miva import disparar

    enviados = []

    class Respuesta:
        status_code = 200

    def post(url, **kw):
        enviados.append((url, kw))
        return Respuesta()

    import google.auth
    import google.auth.transport.requests  # noqa: F401

    cred = types.SimpleNamespace(token="t", refresh=lambda _: None)
    monkeypatch.setattr(google.auth, "default", lambda scopes=None: (cred, "p"))
    import httpx
    monkeypatch.setattr(httpx, "post", post)

    assert disparar._lanzar_job("projects/x/locations/y/jobs/kickoffiva-sync-sii-pendientes", 7) is True
    url, kw = enviados[0]
    assert url.endswith("/jobs/kickoffiva-sync-sii-pendientes:run")
    assert kw["json"] == {} and "overrides" not in str(kw)


def test_la_documentacion_no_pide_el_rol_con_overrides():
    from app.config import RAIZ

    doc = RAIZ / "docs" / "SINCRONIZACION-SII.md"
    if doc.exists():  # la imagen de producción no trae docs/
        assert "jobsExecutorWithOverrides" not in doc.read_text(encoding="utf-8")
