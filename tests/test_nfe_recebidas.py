"""NF-e recebidas: o que fornecedores emitiram contra o CNPJ da empresa, pela Distribuição DF-e do Ambiente Nacional.

Nenhum teste fala com a SEFAZ: o transporte SOAP e o AN são falsos. O que se prova aqui é o que custa caro errar lá:
o envelope do AN (diferente do das UFs), o docZip aberto, a espera de 1 hora que evita o bloqueio 656, a ciência uma
vez por chave, as duplicatas lidas do procNFe e a nota de uma conta nunca aparecendo para outra."""
from __future__ import annotations

import base64
import datetime as dt
import gzip
import sys
from pathlib import Path
from typing import ClassVar

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_conta_web import _api, _mcp, _req, app  # noqa: F401 (app é fixture)
from test_contas import CNPJ, MESTRA, SENHA, fazer_pfx
from test_nfe import amb  # noqa: F401 (fixture)

import nfe
import recebidas
import servidor

NS = nfe.NS
FORNECEDOR = "07954480000179"
INICIO = dt.datetime(2026, 12, 2, 12, 0, tzinfo=dt.timezone.utc)


def chave(n: int) -> str:
    return nfe.chave_acesso("42", dt.datetime(2026, 11, 20, tzinfo=dt.timezone.utc), FORNECEDOR, 1, n, 1, f"{n + 1000:08d}")


def res_nfe(ch: str, *, situacao="1", valor="300.00") -> str:
    return (f'<resNFe xmlns="{NS}" versao="1.01"><chNFe>{ch}</chNFe><CNPJ>{FORNECEDOR}</CNPJ><xNome>Fornecedor SA</xNome>'
            f"<IE>123</IE><dhEmi>2026-11-20T10:00:00-03:00</dhEmi><tpNF>1</tpNF><vNF>{valor}</vNF><digVal>x</digVal>"
            f"<dhRecbto>2026-11-20T10:00:05-03:00</dhRecbto><nProt>142260000000001</nProt><cSitNFe>{situacao}</cSitNFe></resNFe>")


def proc_nfe(ch: str, dups=(("001", "2026-12-20", "150.00"), ("002", "2027-01-20", "150.00"))) -> str:
    cobr = "".join(f"<dup><nDup>{a}</nDup><dVenc>{b}</dVenc><vDup>{c}</vDup></dup>" for a, b, c in dups)
    return (f'<nfeProc xmlns="{NS}" versao="4.00"><NFe><infNFe Id="NFe{ch}" versao="4.00"><ide><serie>1</serie>'
            f"<nNF>{int(ch[25:34])}</nNF><dhEmi>2026-11-20T10:00:00-03:00</dhEmi></ide><emit><CNPJ>{FORNECEDOR}</CNPJ>"
            f"<xNome>Fornecedor SA</xNome></emit><total><ICMSTot><vNF>300.00</vNF></ICMSTot></total>"
            f"<cobr><fat><nFat>1</nFat><vLiq>300.00</vLiq></fat>{cobr}</cobr></infNFe></NFe>"
            f"<protNFe versao=\"4.00\"><infProt><chNFe>{ch}</chNFe><cStat>100</cStat></infProt></protNFe></nfeProc>")


def proc_cancelamento(ch: str) -> str:
    return (f'<procEventoNFe xmlns="{NS}" versao="1.00"><evento versao="1.00"><infEvento><chNFe>{ch}</chNFe>'
            f"<tpEvento>110111</tpEvento></infEvento></evento><retEvento versao=\"1.00\"><infEvento><cStat>135</cStat>"
            f"</infEvento></retEvento></procEventoNFe>")


def lote(cstat="138", ult=0, mx=0, docs=()) -> nfe.Distribuicao:
    return nfe.Distribuicao(True, cstat=cstat, motivo="m", ult_nsu=ult, max_nsu=mx,
                            documentos=[nfe.DocumentoDFe(nsu, schema, xml) for nsu, schema, xml in docs])


class AnFalso:
    roteiro: ClassVar[list] = []
    pedidos: ClassVar[list] = []
    manifestos: ClassVar[list] = []
    respostas_ciencia: ClassVar[list] = []

    def __init__(self, *, uf, producao, pfx, senha):
        self.uf, self.producao = uf, producao

    def distribuicao(self, cnpj, ult_nsu):
        AnFalso.pedidos.append((cnpj, ult_nsu))
        return AnFalso.roteiro.pop(0)

    def manifestar(self, evento, lote):
        AnFalso.manifestos.append(evento)
        if AnFalso.respostas_ciencia:
            return AnFalso.respostas_ciencia.pop(0)
        return nfe.RetornoEvento(True, cstat="135", motivo="Evento registrado e vinculado a NF-e")


@pytest.fixture()
def rec(amb):  # noqa: F811
    c, _, u, e = amb
    AnFalso.roteiro, AnFalso.pedidos, AnFalso.manifestos, AnFalso.respostas_ciencia = [], [], [], []
    relogio = [INICIO]
    r = recebidas.Recebidas(c, producao=False, fabrica_sefaz=AnFalso, agora=lambda: relogio[0])
    return r, u, e, relogio


def _sinc(rec):
    r, u, e, _ = rec
    return r.sincronizar(u, e, MESTRA)


# --------------------------------------------------------------------------------------------- nfe.py (o AN)

def _resposta_soap(cstat="138", docs=()) -> bytes:
    zips = "".join(f'<docZip NSU="{nsu:015d}" schema="{schema}">{base64.b64encode(gzip.compress(xml.encode())).decode()}'
                   "</docZip>" for nsu, schema, xml in docs)
    ret = (f'<retDistDFeInt xmlns="{NS}" versao="1.01"><tpAmb>2</tpAmb><verAplic>1</verAplic><cStat>{cstat}</cStat>'
           f"<xMotivo>Documento(s) localizado(s)</xMotivo><dhResp>2026-12-02T09:00:00-03:00</dhResp>"
           f"<ultNSU>000000000000002</ultNSU><maxNSU>000000000000005</maxNSU>"
           f"<loteDistDFeInt>{zips}</loteDistDFeInt></retDistDFeInt>")
    return (f'<soap:Envelope xmlns:soap="{nfe.SOAP12}"><soap:Body><nfeDistDFeInteresseResponse '
            f'xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe"><nfeDistDFeInteresseResult>{ret}'
            "</nfeDistDFeInteresseResult></nfeDistDFeInteresseResponse></soap:Body></soap:Envelope>").encode()


def test_distribuicao_vai_ao_an_com_o_envelope_nfedistdfeinteresse_e_abre_cada_doczip():
    chamadas = []

    def transporte(endereco, corpo, cab):
        chamadas.append((endereco, corpo, cab))
        return _resposta_soap(docs=[(1, "resNFe_v1.01", res_nfe(chave(1))), (2, "procNFe_v4.00", proc_nfe(chave(2)))])

    s = nfe.Sefaz(uf="RJ", producao=False, pfx=b"", senha="", transporte=transporte)
    r = s.distribuicao(CNPJ, 0)
    endereco, corpo, cab = chamadas[0]
    assert endereco == nfe.DIST_URL[False] and "nfeDistDFeInteresse" in cab["Content-Type"]
    assert (b'<nfeDistDFeInteresse xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe"><nfeDadosMsg>'
            b"<distDFeInt") in corpo
    assert b"<cUFAutor>33</cUFAutor>" in corpo and b"<ultNSU>000000000000000</ultNSU>" in corpo
    assert (r.cstat, r.ult_nsu, r.max_nsu) == ("138", 2, 5)
    assert [(d.nsu, d.schema) for d in r.documentos] == [(1, "resNFe_v1.01"), (2, "procNFe_v4.00")]
    assert r.documentos[1].xml.startswith("<nfeProc")


def test_distribuicao_sem_resposta_nao_vira_lista_vazia():
    s = nfe.Sefaz(uf="RJ", producao=True, pfx=b"", senha="", transporte=lambda *a: None)
    assert s.distribuicao(CNPJ, 7).alcancou is False


def test_ciencia_vai_ao_recepcaoevento_do_an_e_nao_ao_da_uf():
    enviados = []
    ret = (f'<soap:Envelope xmlns:soap="{nfe.SOAP12}"><soap:Body><nfeResultMsg xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4"><retEnvEvento xmlns="{NS}" versao="1.00">'
           f"<cStat>128</cStat><retEvento versao=\"1.00\"><infEvento><cStat>135</cStat><xMotivo>ok</xMotivo></infEvento>"
           f"</retEvento></retEnvEvento></nfeResultMsg></soap:Body></soap:Envelope>").encode()
    s = nfe.Sefaz(uf="RJ", producao=True, pfx=b"", senha="",
                  transporte=lambda end, corpo, cab: enviados.append(end) or ret)
    ev = nfe.montar_ciencia(chave=chave(1), cnpj=CNPJ, producao=True, quando=INICIO)
    assert s.manifestar(ev, "1").cstat == "135"
    assert enviados == [nfe.EVENTO_AN_URL[True]]
    assert "<cOrgao>91</cOrgao>" in ev and f'Id="ID210210{chave(1)}01"' in ev


def test_pedido_de_distribuicao_e_ciencia_assinada_passam_no_xsd_oficial():
    lxml = pytest.importorskip("lxml.etree")
    nfelib = pytest.importorskip("nfelib")
    from cryptography.hazmat.primitives.serialization import pkcs12
    base = Path(nfelib.__file__).parent
    dist = base / "nfe_dist_dfe/schemas/v1_0/distDFeInt_v1.01.xsd"
    env = base / "nfe_evento_mde/schemas/v1_0/envConfRecebto_v1.00.xsd"
    if not dist.exists() or not env.exists():
        pytest.skip("nfelib sem os XSD da distribuição e da manifestação")
    pedido = lxml.fromstring(nfe.dist_dfe_int(cnpj=CNPJ, ult_nsu=12, producao=True, uf_autor="SC").encode())
    s1 = lxml.XMLSchema(lxml.parse(str(dist)))
    assert s1.validate(pedido), s1.error_log
    chave_priv, cert, _ = pkcs12.load_key_and_certificates(fazer_pfx(), SENHA.encode())
    ev = nfe.assinar(nfe.montar_ciencia(chave=chave(1), cnpj=CNPJ, producao=True, quando=INICIO), chave_priv, cert)
    lote_xml = f'<envEvento xmlns="{NS}" versao="1.00"><idLote>1</idLote>{ev}</envEvento>'
    s2 = lxml.XMLSchema(lxml.parse(str(env)))
    assert s2.validate(lxml.fromstring(lote_xml.encode())), s2.error_log


# --------------------------------------------------------------------------------------------- recebidas.py

def test_resumo_e_procnfe_viram_notas_com_as_duplicatas_do_cobr(rec):
    r, u, e, _ = rec
    AnFalso.roteiro = [lote(ult=2, mx=2, docs=[(1, "resNFe_v1.01", res_nfe(chave(1))),
                                               (2, "procNFe_v4.00", proc_nfe(chave(2)))])]
    s = _sinc(rec)
    assert (s["status"], s["novas"], s["manifestadas"]) == ("ok", 2, 1)
    assert s["ult_nsu"] == s["max_nsu"] == "000000000000002"
    notas = {n["chave"]: n for n in r.listar(u, e)}
    completa, resumo = notas[chave(2)], notas[chave(1)]
    assert completa["completa"] is True and completa["numero"] == 2 and completa["serie"] == 1
    assert completa["emitente_cnpj"] == FORNECEDOR and completa["valor"] == "300.00"
    assert completa["duplicatas"] == [{"numero": "001", "vencimento": "2026-12-20", "valor": "150.00"},
                                      {"numero": "002", "vencimento": "2027-01-20", "valor": "150.00"}]
    assert resumo["completa"] is False and resumo["duplicatas"] == [] and resumo["ciencia"] == "registrada"
    assert r.xml(u, e, chave(2)).startswith("<nfeProc")


def test_ciencia_so_para_o_resumo_e_nunca_para_nota_que_ja_veio_completa(rec):
    AnFalso.roteiro = [lote(ult=2, mx=2, docs=[(1, "resNFe_v1.01", res_nfe(chave(1))),
                                               (2, "procNFe_v4.00", proc_nfe(chave(2)))])]
    _sinc(rec)
    assert len(AnFalso.manifestos) == 1 and chave(1) in AnFalso.manifestos[0] and chave(2) not in AnFalso.manifestos[0]


def test_137_sem_nada_novo_espera_1_hora_sem_chamar_a_sefaz(rec):
    _, _, _, relogio = rec
    AnFalso.roteiro = [lote("137", ult=9, mx=9)]
    s = _sinc(rec)
    assert s["status"] == "ok" and s["proxima_consulta_em"] == (INICIO + dt.timedelta(hours=1)).isoformat()
    relogio[0] = INICIO + dt.timedelta(minutes=59)
    s = _sinc(rec)
    assert s["status"] == "aguardar" and s["ult_nsu"] == "000000000000009" and len(AnFalso.pedidos) == 1
    relogio[0] = INICIO + dt.timedelta(minutes=61)
    AnFalso.roteiro = [lote("137", ult=9, mx=9)]
    assert _sinc(rec)["status"] == "ok" and AnFalso.pedidos[-1][1] == 9 and len(AnFalso.pedidos) == 2


def test_ultnsu_igual_ao_maxnsu_depois_de_documentos_tambem_espera_1_hora(rec):
    AnFalso.roteiro = [lote(ult=1, mx=1, docs=[(1, "procNFe_v4.00", proc_nfe(chave(1)))])]
    _sinc(rec)
    assert _sinc(rec)["status"] == "aguardar" and len(AnFalso.pedidos) == 1


def test_656_consumo_indevido_aguarda_1_hora_guarda_o_ultnsu_e_nao_manda_ciencia(rec):
    AnFalso.roteiro = [lote(ult=1, mx=4, docs=[(1, "resNFe_v1.01", res_nfe(chave(1)))]),
                       lote("656", ult=3, mx=0)]
    s = _sinc(rec)
    assert s["status"] == "aguardar" and s["cstat"] == "656" and s["ult_nsu"] == "000000000000003"
    assert s["proxima_consulta_em"] and AnFalso.manifestos == []
    assert _sinc(rec)["status"] == "aguardar" and len(AnFalso.pedidos) == 2


def test_pagina_enquanto_ultnsu_menor_que_maxnsu_pedindo_do_ultimo_nsu_recebido(rec):
    AnFalso.roteiro = [lote(ult=n, mx=3, docs=[(n, "procNFe_v4.00", proc_nfe(chave(n)))]) for n in (1, 2, 3)]
    s = _sinc(rec)
    assert [p[1] for p in AnFalso.pedidos] == [0, 1, 2] and s["novas"] == 3 and s["proxima_consulta_em"]


def test_teto_de_paginas_para_sem_espera_e_avisa_que_tem_mais(rec, monkeypatch):
    monkeypatch.setattr(recebidas, "MAX_PAGINAS", 2)
    AnFalso.roteiro = [lote(ult=n, mx=9, docs=[(n, "procNFe_v4.00", proc_nfe(chave(n)))]) for n in (1, 2)]
    s = _sinc(rec)
    assert s["mais"] is True and s["proxima_consulta_em"] is None and s["ult_nsu"] == "000000000000002"
    AnFalso.roteiro = [lote("137", ult=2, mx=2)]
    assert _sinc(rec)["status"] == "ok" and AnFalso.pedidos[-1][1] == 2  # continua de onde parou, sem esperar


def test_ciencia_vai_uma_vez_por_chave_e_sem_resposta_tenta_de_novo_na_proxima(rec):
    _, _, _, relogio = rec
    AnFalso.respostas_ciencia = [nfe.RetornoEvento(False)]
    AnFalso.roteiro = [lote(ult=1, mx=1, docs=[(1, "resNFe_v1.01", res_nfe(chave(1)))])]
    assert _sinc(rec)["manifestadas"] == 0 and len(AnFalso.manifestos) == 1
    relogio[0] += dt.timedelta(hours=2)
    AnFalso.roteiro = [lote("137", ult=1, mx=1)]
    assert _sinc(rec)["manifestadas"] == 1 and len(AnFalso.manifestos) == 2
    relogio[0] += dt.timedelta(hours=2)  # a mesma resNFe de novo (outro NSU) não gera segunda ciência
    AnFalso.roteiro = [lote(ult=2, mx=2, docs=[(2, "resNFe_v1.01", res_nfe(chave(1)))])]
    s = _sinc(rec)
    assert s["novas"] == 0 and s["manifestadas"] == 0 and len(AnFalso.manifestos) == 2


def test_ciencia_recusada_nao_e_reenviada(rec):
    _, _, _, relogio = rec
    AnFalso.respostas_ciencia = [nfe.RetornoEvento(True, cstat="650", motivo="Rejeicao")]
    AnFalso.roteiro = [lote(ult=1, mx=1, docs=[(1, "resNFe_v1.01", res_nfe(chave(1)))])]
    _sinc(rec)
    relogio[0] += dt.timedelta(hours=2)
    AnFalso.roteiro = [lote("137", ult=1, mx=1)]
    _sinc(rec)
    assert len(AnFalso.manifestos) == 1


def test_procnfe_que_chega_depois_da_ciencia_completa_a_nota_com_as_duplicatas(rec):
    r, u, e, relogio = rec
    AnFalso.roteiro = [lote(ult=1, mx=1, docs=[(1, "resNFe_v1.01", res_nfe(chave(1)))])]
    _sinc(rec)
    with pytest.raises(recebidas.Erro) as erro:
        r.xml(u, e, chave(1))
    assert erro.value.status == 409
    relogio[0] += dt.timedelta(hours=2)
    AnFalso.roteiro = [lote(ult=2, mx=2, docs=[(2, "procNFe_v4.00", proc_nfe(chave(1)))])]
    s = _sinc(rec)
    assert (s["novas"], s["completadas"]) == (0, 1)
    [n] = r.listar(u, e)
    assert n["completa"] is True and len(n["duplicatas"]) == 2 and n["nsu"] == "000000000000002"


def test_nota_cancelada_pelo_evento_ou_no_resumo_fica_cancelada_e_sem_ciencia(rec):
    r, u, e, _ = rec
    AnFalso.roteiro = [lote(ult=3, mx=3, docs=[(1, "resNFe_v1.01", res_nfe(chave(1))),
                                               (2, "procEventoNFe_v1.00", proc_cancelamento(chave(1))),
                                               (3, "resNFe_v1.01", res_nfe(chave(2), situacao="3"))])]
    _sinc(rec)
    assert {n["chave"]: n["situacao"] for n in r.listar(u, e)} == {chave(1): "cancelada", chave(2): "cancelada"}
    assert AnFalso.manifestos == []


def test_sem_resposta_nao_anda_o_nsu_nem_marca_espera(rec):
    AnFalso.roteiro = [nfe.Distribuicao(False)]
    s = _sinc(rec)
    assert s["status"] == "sefaz_sem_resposta" and s["ult_nsu"] == "000000000000000" and s["proxima_consulta_em"] is None
    AnFalso.roteiro = [lote("137")]
    assert _sinc(rec)["status"] == "ok"


def test_recusa_da_sefaz_devolve_o_cstat_e_nao_marca_espera(rec):
    AnFalso.roteiro = [lote("593", ult=0, mx=0)]
    s = _sinc(rec)
    assert s["status"] == "sefaz_recusou" and s["cstat"] == "593" and s["proxima_consulta_em"] is None


def test_filtro_desde_e_limite_da_lista(rec):
    r, u, e, _ = rec
    antiga = res_nfe(chave(1)).replace("2026-11-20T10", "2026-10-01T10")
    AnFalso.roteiro = [lote(ult=2, mx=2, docs=[(1, "resNFe_v1.01", antiga), (2, "resNFe_v1.01", res_nfe(chave(2)))])]
    _sinc(rec)
    assert [n["chave"] for n in r.listar(u, e, desde="2026-11-01")] == [chave(2)]
    assert len(r.listar(u, e, limite=1)) == 1
    with pytest.raises(recebidas.Erro):
        r.listar(u, e, desde="01/11/2026")


# --------------------------------------------------------------------------------------------- REST e MCP

def _empresa_com_a1(app):  # noqa: F811
    _, emp = _api(app, "POST", "/conta/empresas", {"cnpj": CNPJ, "razao": "Empresa", "municipio_ibge": 4205407})
    _api(app, "POST", f"/conta/empresas/{emp['id']}/certificado",
         {"pfx_base64": base64.b64encode(fazer_pfx()).decode(), "senha": SENHA})
    AnFalso.roteiro, AnFalso.pedidos, AnFalso.manifestos, AnFalso.respostas_ciencia = [], [], [], []
    servidor.CONTA.recebidas.fabrica_sefaz = AnFalso
    return emp["id"]


def test_rest_sincroniza_lista_e_baixa_o_xml_e_mcp_lista_com_filtro(app):  # noqa: F811
    eid = _empresa_com_a1(app)
    AnFalso.roteiro = [lote(ult=2, mx=2, docs=[(1, "resNFe_v1.01", res_nfe(chave(1))),
                                               (2, "procNFe_v4.00", proc_nfe(chave(2)))])]
    st, s = _api(app, "POST", f"/conta/empresas/{eid}/nfe/recebidas/sincronizar", {})
    assert st == 200 and s["status"] == "ok" and s["novas"] == 2 and AnFalso.pedidos[0][0] == CNPJ
    st, lista = _api(app, "GET", f"/conta/empresas/{eid}/nfe/recebidas?desde=2026-11-01&limite=200")
    assert st == 200 and {n["chave"] for n in lista["notas"]} == {chave(1), chave(2)}
    assert AnFalso.pedidos and _api(app, "POST", f"/conta/empresas/{eid}/nfe/recebidas/sincronizar", {})[1]["status"] == "aguardar"
    import urllib.request
    req = urllib.request.Request(f"{app['url']}/conta/empresas/{eid}/nfe/recebidas/{chave(2)}/xml",
                                 headers={"Authorization": f"Bearer {app['chave']}"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.status == 200 and resp.read().startswith(b"<nfeProc")
    m = _mcp(app, "nfe_recebidas_listar", {"empresa_id": eid, "desde": "2026-12-01"})
    assert m["structuredContent"]["notas"] == []
    m = _mcp(app, "nfe_recebidas_listar", {"empresa_id": eid, "limite": 1})
    assert len(m["structuredContent"]["notas"]) == 1
    assert _mcp(app, "nfe_recebidas_sincronizar", {"empresa_id": eid})["structuredContent"]["status"] == "aguardar"


def test_empresa_de_outra_conta_nao_sincroniza_nem_lista_nem_baixa_xml(app):  # noqa: F811
    eid = _empresa_com_a1(app)
    AnFalso.roteiro = [lote(ult=1, mx=1, docs=[(1, "procNFe_v4.00", proc_nfe(chave(1)))])]
    _api(app, "POST", f"/conta/empresas/{eid}/nfe/recebidas/sincronizar", {})
    outro = app["c"].entrar_google({"sub": "g-outro", "email": "beto@exemplo.com", "verificado": True})
    cab = {"Authorization": f"Bearer {app['c'].criar_chave(outro['id'], 'outro')}"}
    base = f"{app['url']}/conta/empresas/{eid}/nfe/recebidas"
    for metodo, url in (("POST", base + "/sincronizar"), ("GET", base), ("GET", f"{base}/{chave(1)}/xml")):
        st, corpo, _ = _req(url, metodo, {} if metodo == "POST" else None, cab)
        assert st == 404 and corpo["erro"]["codigo"] == "empresa_nao_encontrada", url
    assert len(AnFalso.pedidos) == 1


# ------------------------------------------------------------------ confiança no RecepcaoEvento do AN (04/12/2026)

def test_ciencia_nao_morre_em_certificate_verify_failed_no_an_que_usa_a_raiz_yr_da_lets_encrypt():
    """O www.nfe.fazenda.gov.br manda só a intermediária YR2; sem a Root YR (cruzada pela ISRG Root X1) na confiança,
    toda ciência falhava no TLS e 86 notas ficaram presas no resumo, sem virar conta a pagar."""
    import ssl

    from cryptography import x509
    yr = x509.load_pem_x509_certificate(nfe.CA_EXTRAS.encode())
    assert yr.subject.rfc4514_string() == "CN=Root YR,O=ISRG,C=US"
    assert "ISRG Root X1" in yr.issuer.rfc4514_string()  # ancorada numa raiz que o sistema já tem, não em confiança nova
    assert yr.not_valid_after_utc > INICIO.astimezone(dt.timezone.utc) + dt.timedelta(days=365)
    ctx = nfe.confiar(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert any(dict(x[0] for x in c["subject"]).get("commonName") == "Root YR" for c in ctx.get_ca_certs())


def test_sincronizar_conta_as_ciencias_que_nao_foram_para_ninguem_achar_que_esta_tudo_ok(rec):
    r, u, e, _ = rec
    AnFalso.roteiro = [lote(ult=2, mx=2, docs=[(1, "resNFe_v1.01", res_nfe(chave(1))), (2, "resNFe_v1.01", res_nfe(chave(2)))])]
    AnFalso.respostas_ciencia = [nfe.RetornoEvento(False)]  # o AN não respondeu (era o TLS quebrado)
    assert r.sincronizar(u, e, MESTRA)["ciencias_pendentes"] == 2
