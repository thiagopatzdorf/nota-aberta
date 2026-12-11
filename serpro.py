"""Cliente do Integra Contador do SERPRO, com o A1 e a credencial que a empresa guardou no cofre.

Contrato (documentação oficial, apicenter.estaleiro.serpro.gov.br/documentacao/api-integra-contador, lida em 10/12/2026):
  1. Autenticar: POST https://autenticacao.sapi.serpro.gov.br/authenticate, TLS mútuo com o e-CNPJ ICP-Brasil do
     CONTRATANTE, `Authorization: Basic base64(consumer_key:consumer_secret)`, `Role-Type: TERCEIROS`,
     corpo `grant_type=client_credentials`. Volta access_token, jwt_token e expires_in (segundos).
  2. Chamar: POST https://gateway.apiserpro.serpro.gov.br/integra-contador/v1/<Apoiar|Consultar|Declarar|Emitir|Monitorar>
     com `Authorization: Bearer <access_token>`, cabeçalho `jwt_token` e o corpo
     {contratante, autorPedidoDados, contribuinte, pedidoDados: {idSistema, idServico, versaoSistema, dados}};
     `dados` é um JSON em texto. Tipo 1 = CPF, 2 = CNPJ (o contratante é sempre 2).
  3. Token vencido: o gateway responde 401 e se autentica de novo (uma vez por chamada, nunca em laço).

O certificado e a credencial só existem em memória (o A1 vai para o TLS por memfd, `sefin.contexto_tls`), e nada deles
volta na resposta nem em erro: o erro carrega só o status e o corpo do SERPRO, que não ecoa a credencial.
"""
from __future__ import annotations

import base64
import json
import re
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable

from sefin import contexto_tls

URL_AUTENTICAR = "https://autenticacao.sapi.serpro.gov.br/authenticate"
URL_GATEWAY = "https://gateway.apiserpro.serpro.gov.br/integra-contador/v1/"
ENDPOINTS = ("Apoiar", "Consultar", "Declarar", "Emitir", "Monitorar")
# Declarar transmite declaração à Receita: não se desfaz. Quem chama precisa dizer `confirmar: true`.
COM_EFEITO = ("Declarar",)
MARGEM_S = 60  # renova o token um minuto antes de vencer, para não pegar o 401 no meio de um lote

# (metodo, url, cabecalhos, corpo, contexto_tls) -> (status, corpo)
Transporte = Callable[[str, str, dict, bytes, ssl.SSLContext | None], tuple[int, bytes]]


class ErroSerpro(Exception):
    def __init__(self, status: int, codigo: str, mensagem: str):
        super().__init__(mensagem)
        self.status, self.codigo, self.mensagem = status, codigo, mensagem


def _transporte_real(metodo: str, url: str, cab: dict, corpo: bytes, ctx: ssl.SSLContext | None) -> tuple[int, bytes]:
    pedido = urllib.request.Request(url, data=corpo, method=metodo, headers=cab)
    try:
        with urllib.request.urlopen(pedido, timeout=60, context=ctx) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (OSError, ssl.SSLError):
        return 0, b""


def _json(corpo: bytes) -> object:
    try:
        return json.loads(corpo.decode("utf-8")) if corpo else None
    except (ValueError, UnicodeDecodeError):
        return corpo.decode("utf-8", "replace")[:2000]


def documento(numero: str) -> dict:
    d = re.sub(r"\D", "", str(numero or ""))
    if len(d) == 11:
        return {"numero": d, "tipo": 1}
    if len(d) == 14:
        return {"numero": d, "tipo": 2}
    raise ErroSerpro(422, "documento_invalido", "CPF (11 dígitos) ou CNPJ (14 dígitos) inválido")


class Serpro:
    def __init__(self, *, pfx: bytes, senha: str, consumer_key: str, consumer_secret: str,
                 transporte: Transporte | None = None, contexto: ssl.SSLContext | None = None,
                 relogio: Callable[[], float] = time.monotonic):
        self._ctx = contexto if contexto is not None else contexto_tls(pfx, senha)
        self._basic = base64.b64encode(f"{consumer_key}:{consumer_secret}".encode()).decode()
        self._t = transporte or _transporte_real
        self._relogio = relogio
        self._token: tuple[str, str, float] | None = None  # (access_token, jwt_token, vence_em)

    def autenticar(self) -> dict:
        """Pede o token ao SERPRO. É a prova de que certificado + credencial + contrato estão certos."""
        status, corpo = self._t("POST", URL_AUTENTICAR,
                                {"Authorization": f"Basic {self._basic}", "Role-Type": "TERCEIROS",
                                 "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                                b"grant_type=client_credentials", self._ctx)
        if status == 0:
            raise ErroSerpro(502, "serpro_sem_resposta", "o SERPRO não respondeu à autenticação")
        dados = _json(corpo)
        if status != 200 or not isinstance(dados, dict) or not dados.get("access_token") or not dados.get("jwt_token"):
            # 401/403 aqui é credencial errada, contrato sem a API ou certificado que não é o do contratante.
            raise ErroSerpro(422 if status in (400, 401, 403) else 502, "serpro_recusou_autenticacao",
                             f"o SERPRO recusou a autenticação (HTTP {status}): confira a Consumer Key, o Consumer "
                             "Secret e se o certificado é o e-CNPJ de quem contratou o Integra Contador")
        validade = int(dados.get("expires_in") or 0)
        self._token = (dados["access_token"], dados["jwt_token"], self._relogio() + max(validade - MARGEM_S, 0))
        return {"autenticado": True, "expira_em_s": validade}

    def _tokens(self) -> tuple[str, str]:
        if not self._token or self._relogio() >= self._token[2]:
            self.autenticar()
        return self._token[0], self._token[1]

    def chamar(self, endpoint: str, *, contratante: str, contribuinte: str, id_sistema: str, id_servico: str,
               versao_sistema: str, dados: object = "", autor: str | None = None, confirmar: bool = False) -> dict:
        if endpoint not in ENDPOINTS:
            raise ErroSerpro(422, "endpoint_invalido", f"endpoint deve ser um de {', '.join(ENDPOINTS)}")
        if endpoint in COM_EFEITO and not confirmar:
            raise ErroSerpro(409, "confirmar", f"{endpoint} transmite à Receita e não se desfaz: mande confirmar=true")
        for nome, valor in (("id_sistema", id_sistema), ("id_servico", id_servico), ("versao_sistema", versao_sistema)):
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", str(valor or "")):
                raise ErroSerpro(422, "pedido_invalido", f"{nome} inválido")
        contratante_doc = documento(contratante)
        if contratante_doc["tipo"] != 2:
            raise ErroSerpro(422, "documento_invalido", "o contratante do Integra Contador é sempre um CNPJ")
        corpo = json.dumps({
            "contratante": contratante_doc,
            "autorPedidoDados": documento(autor or contratante),
            "contribuinte": documento(contribuinte),
            "pedidoDados": {"idSistema": id_sistema, "idServico": id_servico, "versaoSistema": str(versao_sistema),
                            # o SERPRO quer `dados` como TEXTO com um JSON dentro
                            "dados": dados if isinstance(dados, str) else json.dumps(dados, ensure_ascii=False)},
        }, ensure_ascii=False).encode()
        for tentativa in (1, 2):
            acesso, jwt = self._tokens()
            status, resposta = self._t("POST", URL_GATEWAY + endpoint,
                                       {"Authorization": f"Bearer {acesso}", "jwt_token": jwt,
                                        "Content-Type": "application/json", "Accept": "application/json"},
                                       corpo, self._ctx)
            if status == 401 and tentativa == 1:
                self._token = None  # venceu antes da margem: autentica de novo, uma vez
                continue
            break
        if status == 0:
            raise ErroSerpro(502, "serpro_sem_resposta", "o gateway do SERPRO não respondeu")
        return {"http_status": status, "resposta": _json(resposta)}
