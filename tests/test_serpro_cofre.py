"""Credencial do Integra Contador do SERPRO no cofre da empresa (pedido de cliente, 10/12/2026): cifrada, nunca devolvida,
presa à empresa e ao rótulo, e com inversa real."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
import cofre  # noqa: E402
import contas  # noqa: E402
from test_conta_web import CNPJ, _api, app  # noqa: E402, F401  (fixture do servidor de teste)

MESTRA = bytes(range(32))
# Valores sentinela sem cara de chave (o gitleaks reprova qualquer coisa parecida com credencial, mesmo de teste).
KEY, SECRET = "valor-de-teste-um", "valor-de-teste-dois"


@pytest.fixture()
def c(tmp_path):
    return contas.Contas(tmp_path / "nota.db", b"s" * 32)


def _conta(c, sub="g1", email="ana@exemplo.com", cnpj="12.345.678/0001-95"):
    u = c.entrar_google({"sub": sub, "email": email, "verificado": True, "nome": "Ana"})
    return u, c.cadastrar_empresa(u["id"], cnpj, "Empresa Teste", 4205407)


def test_credencial_serpro_nao_fica_em_claro_no_banco_e_abre_igual(c):
    u, e = _conta(c)
    c.guardar_serpro(u["id"], e["id"], KEY, SECRET, MESTRA)
    linha = c.bd.execute("select * from credenciais_serpro").fetchone()
    bruto = b"".join(v if isinstance(v, bytes) else str(v).encode() for v in tuple(linha))
    assert KEY.encode() not in bruto and SECRET.encode() not in bruto
    assert c.abrir_serpro(e["id"], MESTRA) == {"consumer_key": KEY, "consumer_secret": SECRET}


def test_empresa_mostra_so_que_existe_nunca_o_valor(c):
    u, e = _conta(c)
    assert c.empresa(u["id"], e["id"])["serpro"] is None
    c.guardar_serpro(u["id"], e["id"], KEY, SECRET, MESTRA)
    vista = json.dumps(c.empresa(u["id"], e["id"]))
    assert KEY not in vista and SECRET not in vista and c.empresa(u["id"], e["id"])["serpro"]["guardado"]


def test_credencial_colada_na_linha_de_outra_empresa_nao_abre(c):
    u, e = _conta(c)
    c.guardar_serpro(u["id"], e["id"], KEY, SECRET, MESTRA)
    r = dict(c.bd.execute("select chave_embrulhada, dados_cifrado from credenciais_serpro").fetchone())
    with pytest.raises(cofre.CofreViolado):
        cofre.abrir_campos("emp_outra", "serpro", r, MESTRA)
    with pytest.raises(cofre.CofreViolado):
        cofre.abrir_campos(e["id"], "outro-servico", r, MESTRA)


def test_conta_sem_vinculo_nao_grava_credencial_na_empresa_alheia(c):
    _, e = _conta(c)
    intruso, _ = _conta(c, "g2", "beto@exemplo.com", "11.222.333/0001-81")
    with pytest.raises(contas.Erro) as err:
        c.guardar_serpro(intruso["id"], e["id"], KEY, SECRET, MESTRA)
    assert err.value.status == 404 and c.abrir_serpro(e["id"], MESTRA) is None


@pytest.mark.parametrize("ruim", ["", "curta", "tem espaço no meio", "x" * 201])
def test_credencial_fora_do_formato_e_recusada_sem_gravar(c, ruim):
    u, e = _conta(c)
    with pytest.raises(contas.Erro) as err:
        c.guardar_serpro(u["id"], e["id"], ruim, SECRET, MESTRA)
    assert err.value.codigo == "credencial_invalida" and c.abrir_serpro(e["id"], MESTRA) is None


def test_apagar_tira_a_credencial_de_verdade(c):
    u, e = _conta(c)
    c.guardar_serpro(u["id"], e["id"], KEY, SECRET, MESTRA)
    assert c.apagar_serpro(u["id"], e["id"]) is True
    assert c.abrir_serpro(e["id"], MESTRA) is None and c.empresa(u["id"], e["id"])["serpro"] is None


def test_rota_serpro_grava_e_a_resposta_nao_ecoa_o_segredo(app):  # noqa: F811
    st, emp = _api(app, "POST", "/conta/empresas", {"cnpj": CNPJ, "razao": "Empresa", "municipio_ibge": 4205407})
    st, r = _api(app, "POST", f"/conta/empresas/{emp['id']}/serpro", {"consumer_key": KEY, "consumer_secret": SECRET})
    assert st == 201 and SECRET not in json.dumps(r) and KEY not in json.dumps(r)
    st, vista = _api(app, "GET", f"/conta/empresas/{emp['id']}")
    assert st == 200 and vista["serpro"] and SECRET not in json.dumps(vista)
    st, r = _api(app, "DELETE", f"/conta/empresas/{emp['id']}/serpro")
    assert st == 200 and r["apagado"] is True
