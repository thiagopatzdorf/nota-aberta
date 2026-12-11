"""Cliente do Integra Contador (serpro.py) e as rotas que o usam, contra um SERPRO falso que confere o contrato oficial:
TLS mútuo com o A1, Basic com a credencial, Role-Type TERCEIROS, Bearer + jwt_token no gateway e reautenticação no 401."""
from __future__ import annotations

import base64
import json
import ssl
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import serpro  # noqa: E402
import servidor  # noqa: E402
from test_conta_web import CNPJ, _api, app  # noqa: E402, F401
from test_contas import SENHA, fazer_pfx  # noqa: E402

KEY, SEGREDO = "valor-de-teste-um", "valor-de-teste-dois"
CLIENTE = "11222333000181"


class SerproFalso:
    """Responde como o SERPRO e guarda o que recebeu. `auth_status` e `gateway` mudam o roteiro."""

    def __init__(self, auth_status=200, gateway=(200,), validade=2008):
        self.auth_status, self.gateway, self.validade = auth_status, list(gateway), validade
        self.pedidos, self.autenticacoes = [], 0

    def __call__(self, metodo, url, cab, corpo, ctx):
        self.pedidos.append((metodo, url, cab, corpo, ctx))
        if url == serpro.URL_AUTENTICAR:
            self.autenticacoes += 1
            if self.auth_status != 200:
                return self.auth_status, b'{"error":"invalid_client"}'
            return 200, json.dumps({"access_token": f"acesso-{self.autenticacoes}", "jwt_token": f"jwt-{self.autenticacoes}",
                                    "expires_in": self.validade, "token_type": "Bearer", "scope": "default"}).encode()
        status = self.gateway.pop(0) if len(self.gateway) > 1 else self.gateway[0]
        return status, json.dumps({"status": status, "mensagens": [], "dados": "{\"ok\":true}"}).encode()


def _cliente(falso, **kw):
    return serpro.Serpro(pfx=b"", senha="", consumer_key=KEY, consumer_secret=SEGREDO, transporte=falso,
                         contexto=ssl.create_default_context(), **kw)


def test_autenticacao_segue_o_contrato_oficial_e_leva_o_certificado_no_tls():
    falso = SerproFalso()
    assert _cliente(falso).autenticar() == {"autenticado": True, "expira_em_s": 2008}
    metodo, url, cab, corpo, ctx = falso.pedidos[0]
    assert (metodo, url, corpo) == ("POST", "https://autenticacao.sapi.serpro.gov.br/authenticate", b"grant_type=client_credentials")
    assert cab["Authorization"] == "Basic " + base64.b64encode(f"{KEY}:{SEGREDO}".encode()).decode()
    assert cab["Role-Type"] == "TERCEIROS" and isinstance(ctx, ssl.SSLContext)


def test_certificado_de_verdade_vira_contexto_tls_com_a_chave_carregada():
    cliente = serpro.Serpro(pfx=fazer_pfx(), senha=SENHA, consumer_key=KEY, consumer_secret=SEGREDO, transporte=SerproFalso())
    assert isinstance(cliente._ctx, ssl.SSLContext)


def test_chamada_monta_o_corpo_do_integra_contador_com_bearer_e_jwt():
    falso = SerproFalso()
    r = _cliente(falso).chamar("Consultar", contratante=CNPJ, contribuinte="11.222.333/0001-81", id_sistema="PGDASD",
                               id_servico="CONSEXTRATO16", versao_sistema="1.0", dados={"numeroDas": "123"})
    assert r["http_status"] == 200 and r["resposta"]["dados"] == "{\"ok\":true}"
    _, url, cab, corpo, _ = falso.pedidos[-1]
    assert url == "https://gateway.apiserpro.serpro.gov.br/integra-contador/v1/Consultar"
    assert cab["Authorization"] == "Bearer acesso-1" and cab["jwt_token"] == "jwt-1"
    enviado = json.loads(corpo)
    assert enviado["contratante"] == {"numero": CNPJ, "tipo": 2} and enviado["autorPedidoDados"] == {"numero": CNPJ, "tipo": 2}
    assert enviado["contribuinte"] == {"numero": CLIENTE, "tipo": 2}
    assert enviado["pedidoDados"] == {"idSistema": "PGDASD", "idServico": "CONSEXTRATO16", "versaoSistema": "1.0",
                                      "dados": "{\"numeroDas\": \"123\"}"}  # o SERPRO quer texto, não objeto


def test_contribuinte_cpf_vai_com_tipo_1():
    falso = SerproFalso()
    _cliente(falso).chamar("Consultar", contratante=CNPJ, contribuinte="123.456.789-09", id_sistema="A", id_servico="B",
                           versao_sistema="1")
    assert json.loads(falso.pedidos[-1][3])["contribuinte"] == {"numero": "12345678909", "tipo": 1}


def test_token_e_reaproveitado_e_renovado_so_depois_de_vencer():
    falso, agora = SerproFalso(validade=120), [0.0]
    cliente = _cliente(falso, relogio=lambda: agora[0])
    args = dict(contratante=CNPJ, contribuinte=CLIENTE, id_sistema="A", id_servico="B", versao_sistema="1")
    cliente.chamar("Consultar", **args)
    cliente.chamar("Consultar", **args)
    assert falso.autenticacoes == 1
    agora[0] = 61  # 120 s de validade menos a margem de 60 s
    cliente.chamar("Consultar", **args)
    assert falso.autenticacoes == 2


def test_401_do_gateway_reautentica_uma_vez_e_nao_fica_em_laco():
    falso = SerproFalso(gateway=(401, 200))
    r = _cliente(falso).chamar("Consultar", contratante=CNPJ, contribuinte=CLIENTE, id_sistema="A", id_servico="B",
                               versao_sistema="1")
    assert r["http_status"] == 200 and falso.autenticacoes == 2
    sempre_401 = SerproFalso(gateway=(401,))
    r = _cliente(sempre_401).chamar("Consultar", contratante=CNPJ, contribuinte=CLIENTE, id_sistema="A", id_servico="B",
                                    versao_sistema="1")
    assert r["http_status"] == 401 and sempre_401.autenticacoes == 2


def test_declarar_sem_confirmar_nao_chega_ao_serpro():
    falso = SerproFalso()
    with pytest.raises(serpro.ErroSerpro) as e:
        _cliente(falso).chamar("Declarar", contratante=CNPJ, contribuinte=CLIENTE, id_sistema="A", id_servico="B",
                               versao_sistema="1")
    assert e.value.codigo == "confirmar" and falso.pedidos == []


@pytest.mark.parametrize("endpoint", ["consultar", "Excluir", ""])
def test_endpoint_fora_da_lista_e_recusado(endpoint):
    with pytest.raises(serpro.ErroSerpro):
        _cliente(SerproFalso()).chamar(endpoint, contratante=CNPJ, contribuinte=CLIENTE, id_sistema="A", id_servico="B",
                                       versao_sistema="1")


def test_autenticacao_recusada_explica_sem_ecoar_a_credencial():
    with pytest.raises(serpro.ErroSerpro) as e:
        _cliente(SerproFalso(auth_status=401)).autenticar()
    assert e.value.status == 422 and KEY not in e.value.mensagem and SEGREDO not in e.value.mensagem


def test_serpro_fora_do_ar_e_502_e_nao_autenticado():
    with pytest.raises(serpro.ErroSerpro) as e:
        _cliente(lambda *a: (0, b"")).autenticar()
    assert e.value.status == 502


# ------------------------------------------------------------------ pela API da conta

def _empresa_pronta(app, com_certificado=True):  # noqa: F811
    _, emp = _api(app, "POST", "/conta/empresas", {"cnpj": CNPJ, "razao": "Escritório", "municipio_ibge": 4205407})
    if com_certificado:
        _api(app, "POST", f"/conta/empresas/{emp['id']}/certificado",
             {"pfx_base64": base64.b64encode(fazer_pfx()).decode(), "senha": SENHA})
    _api(app, "POST", f"/conta/empresas/{emp['id']}/serpro", {"consumer_key": KEY, "consumer_secret": SEGREDO})
    return emp


def test_rota_testar_autentica_com_o_que_esta_no_cofre(app):  # noqa: F811
    falso = SerproFalso()
    servidor.CONTA.serpro_transporte = falso
    emp = _empresa_pronta(app)
    st, r = _api(app, "POST", f"/conta/empresas/{emp['id']}/serpro/testar", {})
    assert st == 200 and r["autenticado"] is True
    assert falso.pedidos[0][2]["Authorization"] == "Basic " + base64.b64encode(f"{KEY}:{SEGREDO}".encode()).decode()


def test_rota_chamar_usa_o_cnpj_da_empresa_como_contratante(app):  # noqa: F811
    falso = SerproFalso()
    servidor.CONTA.serpro_transporte = falso
    emp = _empresa_pronta(app)
    st, r = _api(app, "POST", f"/conta/empresas/{emp['id']}/serpro/chamar",
                 {"endpoint": "Consultar", "contribuinte": CLIENTE, "id_sistema": "PGDASD", "id_servico": "CONSEXTRATO16",
                  "versao_sistema": "1.0", "dados": {"numeroDas": "1"}, "contratante": "99999999000199"})
    assert st == 200 and r["http_status"] == 200
    assert json.loads(falso.pedidos[-1][3])["contratante"]["numero"] == CNPJ  # o corpo não escolhe o contratante


def test_rota_sem_certificado_explica_o_que_falta_sem_chamar_o_serpro(app):  # noqa: F811
    falso = SerproFalso()
    servidor.CONTA.serpro_transporte = falso
    emp = _empresa_pronta(app, com_certificado=False)
    st, r = _api(app, "POST", f"/conta/empresas/{emp['id']}/serpro/testar", {})
    assert st == 409 and r["erro"]["codigo"] == "sem_certificado" and falso.pedidos == []


def test_rota_recusa_de_autenticacao_vira_422_legivel(app):  # noqa: F811
    servidor.CONTA.serpro_transporte = SerproFalso(auth_status=401)
    emp = _empresa_pronta(app)
    st, r = _api(app, "POST", f"/conta/empresas/{emp['id']}/serpro/testar", {})
    assert st == 422 and r["erro"]["codigo"] == "serpro_recusou_autenticacao"
