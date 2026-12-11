"""NF-e recebidas: as notas que fornecedores emitiram CONTRA o CNPJ da empresa, baixadas da Distribuição DF-e do
Ambiente Nacional com o A1 que a empresa já guardou aqui. É de onde o Pagô (contas a pagar) tira as duplicatas.

O ciclo, pela NT 2014.002:
  1. `sincronizar` pede ao AN tudo depois do último NSU guardado, página por página (até MAX_PAGINAS por chamada);
  2. cada resNFe nova (resumo, sem itens nem duplicatas) recebe a Ciência da Operação (210210), UMA vez por chave;
  3. com a ciência registrada, o AN passa a entregar o procNFe completo num NSU novo, na sincronização seguinte, e a
     nota fica `completa` com as duplicatas (cobr/dup) lidas.

Regras de consumo que o AN cobra com 656 (consumo indevido, bloqueio de 1 hora) e que aqui viram código:
  - cStat 137 (nada novo) ou ultNSU == maxNSU: a próxima consulta só depois de 1 hora; antes disso a chamada devolve
    `aguardar` SEM falar com a SEFAZ;
  - 656: a mesma espera, e o ultNSU que vier na resposta é o que vale para a próxima;
  - nunca duas sincronizações da mesma empresa ao mesmo tempo (trava por empresa e ambiente).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import secrets
import threading
import xml.etree.ElementTree as ET

from cryptography.hazmat.primitives.serialization import pkcs12

import nfe
from contas import Contas, Erro, _agora

ESQUEMA = """
create table if not exists nfe_recebidas_estado (
  empresa_id text not null references empresas(id) on delete cascade, producao integer not null,
  ult_nsu integer not null default 0, max_nsu integer not null default 0, proxima_consulta text not null default '',
  atualizada text not null, primary key (empresa_id, producao));
create table if not exists nfe_recebidas (
  empresa_id text not null references empresas(id) on delete cascade, producao integer not null, chave text not null,
  nsu integer not null, emitente_cnpj text not null default '', emitente_nome text not null default '',
  numero integer not null, serie integer not null, emissao text not null default '', valor text not null default '',
  situacao text not null default 'autorizada', completa integer not null default 0, duplicatas text not null default '[]',
  ciencia text not null default '', xml text not null default '', criada text not null, atualizada text not null,
  primary key (empresa_id, producao, chave));
create index if not exists nfe_recebidas_emissao on nfe_recebidas (empresa_id, producao, emissao);
"""
ESPERA = dt.timedelta(hours=1)  # NT 2014.002: sem documento novo, consultar de novo só depois de 1 hora
MAX_PAGINAS = 20  # até 50 documentos por página: 1.000 por chamada; o resto vem na chamada seguinte, sem espera
MAX_CIENCIAS = 50  # ciências por chamada; as que sobrarem vão na próxima sincronização que falar com o AN
SITUACAO = {"1": "autorizada", "2": "denegada", "3": "cancelada"}  # cSitNFe do resNFe
CANCELAMENTO_REGISTRADO = ("135", "136", "155")
LIMITE_LISTA = 1000


def _local(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _filho(el: ET.Element | None, *caminho: str) -> ET.Element | None:
    for nome in caminho:
        if el is None:
            return None
        el = next((f for f in el if _local(f) == nome), None)
    return el


def _txt(el: ET.Element | None, *caminho: str) -> str:
    achado = _filho(el, *caminho)
    return (achado.text or "").strip() if achado is not None else ""


def _da_chave(chave: str) -> tuple[int, int]:
    """(série, número): estão na chave de acesso (posições 23-25 e 26-34), também quando só há o resumo."""
    return int(chave[22:25]), int(chave[25:34])


def ler_documento(schema: str, xml: str) -> dict | None:
    """Um documento da distribuição -> o que importa para contas a pagar. None = schema que não vira nota aqui."""
    try:
        raiz = ET.fromstring(xml)
    except ET.ParseError:
        return None
    tipo = _local(raiz)
    if schema.startswith("resNFe") and tipo == "resNFe":
        chave = nfe._dig(_txt(raiz, "chNFe"))
        if len(chave) != 44:
            return None
        return {"tipo": "resumo", "chave": chave, "emitente_cnpj": nfe._dig(_txt(raiz, "CNPJ") or _txt(raiz, "CPF")),
                "emitente_nome": _txt(raiz, "xNome"), "emissao": _txt(raiz, "dhEmi"), "valor": _txt(raiz, "vNF"),
                "situacao": SITUACAO.get(_txt(raiz, "cSitNFe"), "autorizada")}
    if schema.startswith("procNFe") and tipo == "nfeProc":
        inf = _filho(raiz, "NFe", "infNFe")
        if inf is None:
            return None
        chave = nfe._dig(inf.get("Id", "")) or nfe._dig(_txt(raiz, "protNFe", "infProt", "chNFe"))
        if len(chave) != 44:
            return None
        cobr = _filho(inf, "cobr")
        dups = [{"numero": _txt(d, "nDup"), "vencimento": _txt(d, "dVenc"), "valor": _txt(d, "vDup")}
                for d in (cobr if cobr is not None else []) if _local(d) == "dup"]
        emit = _filho(inf, "emit")
        return {"tipo": "completa", "chave": chave, "emitente_cnpj": nfe._dig(_txt(emit, "CNPJ") or _txt(emit, "CPF")),
                "emitente_nome": _txt(emit, "xNome"), "emissao": _txt(inf, "ide", "dhEmi") or _txt(inf, "ide", "dEmi"),
                "valor": _txt(inf, "total", "ICMSTot", "vNF"), "duplicatas": dups, "situacao": "autorizada"}
    if schema.startswith("resEvento") and tipo == "resEvento":
        return {"tipo": "evento", "chave": nfe._dig(_txt(raiz, "chNFe")), "evento": _txt(raiz, "tpEvento"),
                "registrado": True}
    if schema.startswith("procEventoNFe") and tipo == "procEventoNFe":
        return {"tipo": "evento", "chave": nfe._dig(_txt(raiz, "evento", "infEvento", "chNFe")),
                "evento": _txt(raiz, "evento", "infEvento", "tpEvento"),
                "registrado": _txt(raiz, "retEvento", "infEvento", "cStat") in CANCELAMENTO_REGISTRADO}
    return None


class Recebidas:
    def __init__(self, contas: Contas, *, producao: bool, fabrica_sefaz=nfe.Sefaz, agora=None):
        # `producao` = o servidor tem valor fiscal ligado (NOTA_PRODUCAO=1): só então consulta o AN de produção, onde estão
        # as notas de verdade; sem isso, a homologação (onde não há nota de fornecedor nenhum, só teste).
        self.c, self.producao, self.fabrica_sefaz = contas, producao, fabrica_sefaz
        self.agora = agora or (lambda: dt.datetime.now(dt.timezone.utc))
        self.c.bd.executescript(ESQUEMA)
        self._travas: dict[tuple[str, bool], threading.Lock] = {}
        self._trava_travas = threading.Lock()

    def _trava(self, empresa_id: str) -> threading.Lock:
        with self._trava_travas:
            return self._travas.setdefault((empresa_id, self.producao), threading.Lock())

    # ------------------------------------------------------------------ estado
    def _estado(self, empresa_id: str) -> dict:
        r = self.c.bd.execute("select ult_nsu, max_nsu, proxima_consulta from nfe_recebidas_estado where empresa_id = ? "
                              "and producao = ?", (empresa_id, int(self.producao))).fetchone()
        return {"ult_nsu": r[0], "max_nsu": r[1], "proxima": r[2]} if r else {"ult_nsu": 0, "max_nsu": 0, "proxima": ""}

    def _gravar_estado(self, empresa_id: str, ult: int, mx: int, proxima: str) -> None:
        with self.c.trava:
            self.c.bd.execute(
                "insert into nfe_recebidas_estado values (?, ?, ?, ?, ?, ?) on conflict(empresa_id, producao) do update set "
                "ult_nsu = excluded.ult_nsu, max_nsu = excluded.max_nsu, proxima_consulta = excluded.proxima_consulta, "
                "atualizada = excluded.atualizada", (empresa_id, int(self.producao), ult, mx, proxima, _agora()))

    def _resposta(self, status: str, est: dict, **extra) -> dict:
        return {"status": status, "ambiente": "producao" if self.producao else "teste", "novas": 0, "completadas": 0,
                "manifestadas": 0, "ult_nsu": f"{est['ult_nsu']:015d}", "max_nsu": f"{est['max_nsu']:015d}",
                "proxima_consulta_em": est["proxima"] or None, **extra}

    # ------------------------------------------------------------------ sincronizar
    def sincronizar(self, usuario_id: str, empresa_id: str, mestra: bytes) -> dict:
        emp = self.c.empresa(usuario_id, empresa_id)
        with self._trava(empresa_id):
            est = self._estado(empresa_id)
            agora = self.agora()
            if est["proxima"] and agora < dt.datetime.fromisoformat(est["proxima"]):
                return self._resposta("aguardar", est, mensagem="a SEFAZ pede 1 hora entre consultas sem documento novo")
            uf = nfe.UF_DO_CUF.get(str(emp["municipio_ibge"])[:2], "")
            pfx, senha = self.c.abrir_certificado(usuario_id, empresa_id, mestra)
            sefaz = self.fabrica_sefaz(uf=uf, producao=self.producao, pfx=pfx, senha=senha)
            ult, mx, proxima = est["ult_nsu"], est["max_nsu"], ""
            contagem = {"novas": 0, "completadas": 0}
            status, extra = "ok", {}
            for _ in range(MAX_PAGINAS):
                r = sefaz.distribuicao(emp["cnpj"], ult)
                if not r.alcancou:
                    status, extra = "sefaz_sem_resposta", {"mensagem": "a SEFAZ não respondeu; tente de novo"}
                    break
                if r.cstat == nfe.DIST_CONSUMO_INDEVIDO:
                    # O AN manda usar o ultNSU da resposta na próxima consulta; nunca anda para trás.
                    ult, proxima = max(ult, r.ult_nsu), (agora + ESPERA).isoformat()
                    status, extra = "aguardar", {"cstat": r.cstat, "mensagem": r.motivo[:200]}
                    break
                if r.cstat == nfe.DIST_NADA:
                    ult = max(ult, r.ult_nsu)
                    mx, proxima = max(mx, r.max_nsu, ult), (agora + ESPERA).isoformat()
                    break
                if r.cstat != nfe.DIST_COM_DOCUMENTOS:
                    status, extra = "sefaz_recusou", {"cstat": r.cstat, "mensagem": r.motivo[:200]}
                    break
                for doc in r.documentos:
                    self._guardar(empresa_id, doc, contagem)
                ult, mx = max(ult, r.ult_nsu), max(r.max_nsu, r.ult_nsu)
                self._gravar_estado(empresa_id, ult, mx, "")  # página guardada não se pede de novo se a próxima falhar
                if ult >= mx:
                    proxima = (agora + ESPERA).isoformat()
                    break
            else:
                extra = {"mais": True}  # bateu no teto de páginas com NSU pendente: pode chamar de novo já
            self._gravar_estado(empresa_id, ult, mx, proxima)
            manifestadas = self._ciencias(sefaz, emp, pfx, senha) if status == "ok" else 0
            # Ciência que não vai fica visível para quem chama: sem ela a nota nunca completa e nunca vira conta.
            pendentes = self.c.bd.execute(
                "select count(*) from nfe_recebidas where empresa_id = ? and producao = ? and completa = 0 and ciencia = '' "
                "and situacao = 'autorizada'", (empresa_id, int(self.producao))).fetchone()[0]
            return self._resposta(status, {"ult_nsu": ult, "max_nsu": mx, "proxima": proxima}, **contagem,
                                  manifestadas=manifestadas, ciencias_pendentes=pendentes, **extra)

    def _guardar(self, empresa_id: str, doc: nfe.DocumentoDFe, contagem: dict) -> None:
        d = ler_documento(doc.schema, doc.xml)
        if not d or len(d["chave"]) != 44:
            return
        prod = int(self.producao)
        linha = self.c.bd.execute("select completa from nfe_recebidas where empresa_id = ? and producao = ? and chave = ?",
                                  (empresa_id, prod, d["chave"])).fetchone()
        with self.c.trava:
            if d["tipo"] == "evento":
                if linha and d["evento"] == nfe.CANCELAMENTO and d["registrado"]:
                    self.c.bd.execute("update nfe_recebidas set situacao = 'cancelada', atualizada = ? where empresa_id = ? "
                                      "and producao = ? and chave = ?", (_agora(), empresa_id, prod, d["chave"]))
                return
            serie, numero = _da_chave(d["chave"])
            completa = d["tipo"] == "completa"
            campos = (doc.nsu, d["emitente_cnpj"], d["emitente_nome"], numero, serie, d["emissao"], d["valor"],
                      json.dumps(d.get("duplicatas", []), ensure_ascii=False), int(completa), doc.xml, _agora())
            if not linha:
                self.c.bd.execute(
                    "insert into nfe_recebidas (nsu, emitente_cnpj, emitente_nome, numero, serie, emissao, valor, duplicatas, "
                    "completa, xml, atualizada, situacao, empresa_id, producao, chave, criada) "
                    "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (*campos, d["situacao"], empresa_id, prod, d["chave"], _agora()))
                contagem["novas"] += 1
            elif completa and not linha[0]:  # o resumo vira a nota inteira; a situação (cancelada?) fica
                self.c.bd.execute(
                    "update nfe_recebidas set nsu = ?, emitente_cnpj = ?, emitente_nome = ?, numero = ?, serie = ?, "
                    "emissao = ?, valor = ?, duplicatas = ?, completa = ?, xml = ?, atualizada = ? "
                    "where empresa_id = ? and producao = ? and chave = ?", (*campos, empresa_id, prod, d["chave"]))
                contagem["completadas"] += 1
            elif not completa and not linha[0]:
                self.c.bd.execute("update nfe_recebidas set situacao = ?, atualizada = ? where empresa_id = ? and "
                                  "producao = ? and chave = ?", (d["situacao"], _agora(), empresa_id, prod, d["chave"]))

    def _ciencias(self, sefaz, emp: dict, pfx: bytes, senha: str) -> int:
        """Ciência da Operação nas notas que só têm o resumo, uma vez por chave: registrada ou recusada fica gravada e
        não volta a ir; sem resposta do AN, fica para a próxima sincronização (a ida não tem efeito se não chegou)."""
        prod = int(self.producao)
        chaves = [r[0] for r in self.c.bd.execute(
            "select chave from nfe_recebidas where empresa_id = ? and producao = ? and completa = 0 and ciencia = '' "
            "and situacao = 'autorizada' order by nsu limit ?", (emp["id"], prod, MAX_CIENCIAS)).fetchall()]
        if not chaves:
            return 0
        chave_priv, cert, _ = pkcs12.load_key_and_certificates(pfx, senha.encode())
        feitas = 0
        for chave in chaves:
            try:
                evento = nfe.montar_ciencia(chave=chave, cnpj=emp["cnpj"], producao=self.producao,
                                            quando=self.agora() - dt.timedelta(seconds=60))
            except nfe.NfeInvalida:
                marca = "recusada:chave"
            else:
                r = sefaz.manifestar(nfe.assinar(evento, chave_priv, cert), lote=str(secrets.randbelow(10**15)))
                if not r.alcancou:
                    break
                ok = r.cstat in nfe.CIENCIA_REGISTRADA
                marca = f"{'registrada' if ok else 'recusada'}:{r.cstat}"
                feitas += ok
            with self.c.trava:
                self.c.bd.execute("update nfe_recebidas set ciencia = ?, atualizada = ? where empresa_id = ? and producao = ? "
                                  "and chave = ?", (marca, _agora(), emp["id"], prod, chave))
        return feitas

    # ------------------------------------------------------------------ ler
    @staticmethod
    def _publica(r) -> dict:
        return {"chave": r["chave"], "nsu": f"{r['nsu']:015d}", "emitente_cnpj": r["emitente_cnpj"],
                "emitente_nome": r["emitente_nome"], "numero": r["numero"], "serie": r["serie"], "emissao": r["emissao"],
                "valor": r["valor"], "completa": bool(r["completa"]), "situacao": r["situacao"],
                "ciencia": r["ciencia"].split(":")[0] or "pendente",
                "duplicatas": json.loads(r["duplicatas"])}

    def listar(self, usuario_id: str, empresa_id: str, *, desde: str = "", limite: int = 200) -> list[dict]:
        self.c.empresa(usuario_id, empresa_id)
        if desde and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", desde):
            raise Erro(422, "data_invalida", "desde é AAAA-MM-DD")
        if not 1 <= limite <= LIMITE_LISTA:
            raise Erro(422, "limite_invalido", f"limite de 1 a {LIMITE_LISTA}")
        linhas = self.c.bd.execute(
            "select * from nfe_recebidas where empresa_id = ? and producao = ? and substr(emissao, 1, 10) >= ? "
            "order by emissao, chave limit ?", (empresa_id, int(self.producao), desde, limite)).fetchall()
        return [self._publica(r) for r in linhas]

    def xml(self, usuario_id: str, empresa_id: str, chave: str) -> str:
        self.c.empresa(usuario_id, empresa_id)
        chave = nfe._dig(chave)
        r = self.c.bd.execute("select completa, xml from nfe_recebidas where empresa_id = ? and producao = ? and chave = ?",
                              (empresa_id, int(self.producao), chave)).fetchone() if len(chave) == 44 else None
        if not r:
            raise Erro(404, "nota_nao_encontrada", "nota recebida não encontrada nesta empresa")
        if not r[0]:
            raise Erro(409, "nota_incompleta", "por enquanto só há o resumo: a ciência foi enviada e o XML completo chega "
                                               "numa próxima sincronização")
        return r[1]
