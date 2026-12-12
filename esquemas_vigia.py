"""Vigia dos esquemas XSD da NFS-e nacional: acha pacote novo no gov.br e diz se a nossa DPS ainda passa nele.

Nasceu em 11/12/2026: o governo publicou em 08/12 o esquema da produção restrita que só aceita versao="1.02"
(NT 009 v1.02) e a Nota Aberta seguiu mandando "1.01" até alguém de fora avisar. Aqui fica a regra, sem rede nem
efeito: ler a página, separar os pacotes que ainda não vimos, abrir o zip com segurança, montar as nossas DPS e o
cancelamento e validar contra o pacote. Quem baixa, avisa e abre PR é `apps/factory/bin/nfse-esquemas-vigia.py`.

Veredito de cada pacote, para o ambiente que a página dele descreve:
  - "passa": a DPS de hoje já valida; nada a fazer.
  - "so_versao": só reprova no atributo versao, e passa trocando pela versão que o próprio esquema exige.
    É a única correção segura sozinha: mudar a constante do leiaute daquele ambiente.
  - "quebra": reprova por outra coisa (campo novo, ordem trocada). Pede gente: o vigia só avisa, com o erro.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

import dps

AQUI = Path(__file__).resolve().parent
CONHECIDOS = AQUI / "esquemas_conhecidos.json"
# Cada página do gov.br descreve um ambiente. A de produção lista versões que rodam em paralelo (em 11/12/2026,
# 1.01 e 1.02 em endpoints separados); a da produção restrita tem um pacote só, e é ele que a homologação valida.
FONTES = {
    "restrita": "https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/producao-restrita",
    "producao": "https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/documentacao-atual",
}
PASTA_XSD_RESTRITA = AQUI / "tests" / "xsd"
PREFIXO_RESTRITA = "producao-restrita-"
TETO_ZIP = 20 * 1024 * 1024  # o pacote de 08/12 tem ~200 kB; zip maior que isso não é esquema
VERSOES = ("restrita", "producao")
CONSTANTE = {"restrita": "LEIAUTE_RESTRITA", "producao": "LEIAUTE_PRODUCAO"}


class _Links(HTMLParser):
    def __init__(self, base: str):
        super().__init__()
        self.base, self.links = base, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href") or ""
            if re.search(r"\.zip($|[?#])", href, re.I) and re.search(r"xsd|esquema", href, re.I):
                self.links.append(urljoin(self.base, href).split("#")[0])


def links_zip(html: str, base: str) -> list[str]:
    """Os pacotes de esquema (zip com 'xsd' ou 'esquema' no nome) da página, sem repetir, na ordem."""
    p = _Links(base)
    p.feed(html)
    return list(dict.fromkeys(p.links))


def nome_pacote(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1].split("?")[0]


def novos(links: list[str], vistos: list[str]) -> list[str]:
    ja = set(vistos)
    return [u for u in links if nome_pacote(u) not in ja]


def extrair(conteudo: bytes, destino: Path) -> Path:
    """Só os .xsd, pelo nome de base (zip com caminho '../' não escapa da pasta), e só se o zip for pequeno."""
    if len(conteudo) > TETO_ZIP:
        raise ValueError(f"zip de {len(conteudo)} bytes passa do teto de esquema")
    destino.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        if sum(i.file_size for i in z.infolist()) > TETO_ZIP:
            raise ValueError("zip expande além do teto de esquema")
        for info in z.infolist():
            nome = Path(info.filename).name
            if info.is_dir() or not nome.lower().endswith(".xsd") or nome.startswith("."):
                continue
            (destino / nome).write_bytes(z.read(info))
    if not list(destino.glob("DPS_v*.xsd")):
        raise ValueError("pacote sem DPS_v*.xsd")
    return destino


def versao_do_esquema(pasta: Path) -> str:
    """A versão que o TVerNFSe do pacote exige; com várias (ex.: '1\\.00|1\\.01'), a maior."""
    for arq in sorted(pasta.glob("tiposSimples_v*.xsd")):
        m = re.search(r'name="TVerNFSe".*?<xs:pattern value="([^"]+)"', arq.read_text(encoding="utf-8"), re.S)
        if m:
            versoes = [v.replace("\\.", ".") for v in m.group(1).split("|")]
            return max(versoes, key=lambda v: tuple(int(x) for x in v.split(".")))
    raise ValueError("TVerNFSe não encontrado no pacote")


def _credencial():
    """Chave e certificado descartáveis só para a assinatura existir: o XSD confere a forma, não a cadeia."""
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "VIGIA DE ESQUEMA:00000000000191")])
    agora = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(agora - dt.timedelta(days=1))
            .not_valid_after(agora + dt.timedelta(days=1)).sign(chave, hashes.SHA256()))
    return chave, cert


def amostras(producao: bool) -> dict[str, str]:
    """Os documentos que a Nota Aberta manda, sem assinar: DPS sem e com IBS/CBS, e o cancelamento."""
    em = dt.datetime(2026, 11, 18, 15, 30, tzinfo=dt.timezone.utc)
    prest = dps.Prestador(cnpj="00000000000191", municipio_ibge="4205407", regime="simples", aliquota_simples="6.00")
    base = dict(producao=producao, prestador=prest, serie="1", numero=7, emitida_em=em, competencia="2026-11-18",
                codigo_servico="010101", descricao="Desenvolvimento de site", valor_centavos=150000, nbs="115021000",
                tomador=dps.Tomador("11.222.333/0001-81", "Cliente Ltda", email="c@cliente.com"))
    return {
        "dps": dps.montar(**base)[1],
        "dps_ibscbs": dps.montar(**base, ibscbs=dps.IbsCbs("000", "000001", "100301"))[1],
        "cancelamento": dps.cancelamento(producao=producao, cnpj="00000000000191", chave="1" * 50, motivo_codigo="1",
                                         motivo="erro na emissao", em=em),
    }


def _trocar_versao(xml: str, versao: str) -> str:
    return re.sub(r'(<(?:DPS|pedRegEvento) xmlns="[^"]+" versao=")[^"]+"', rf'\g<1>{versao}"', xml, count=1)


def validar(pasta: Path, producao: bool, versao: str | None = None) -> dict[str, list[str]]:
    """Erros do XSD por documento ({} = tudo passa). `versao` troca o atributo antes de assinar."""
    from lxml import etree

    esquemas = {"dps": "DPS_v*.xsd", "dps_ibscbs": "DPS_v*.xsd", "cancelamento": "pedRegEvento_v*.xsd"}
    chave, cert = _credencial()
    erros: dict[str, list[str]] = {}
    for nome, xml in amostras(producao).items():
        arq = sorted(pasta.glob(esquemas[nome]))
        if not arq:
            continue  # pacote sem esse esquema: nada a dizer sobre esse documento
        esquema = etree.XMLSchema(etree.parse(str(arq[-1])))
        doc = etree.fromstring(dps.assinar(_trocar_versao(xml, versao) if versao else xml, chave, cert).encode())
        if not esquema.validate(doc):
            erros[nome] = [f"{e.message} (linha {e.line})" for e in esquema.error_log][:5]
    return erros


def avaliar(pasta: Path, ambiente: str) -> dict:
    producao = ambiente == "producao"
    exigida = versao_do_esquema(pasta)
    atual = dps.leiaute(producao)
    erros = validar(pasta, producao)
    if not erros:
        return {"veredito": "passa", "versao_esquema": exigida, "versao_atual": atual, "erros": {}}
    # Com a versão que o esquema pede: vazio = só faltava a versão; senão, são os erros de leiaute de verdade.
    com_versao = validar(pasta, producao, exigida) if exigida != atual else erros
    if not com_versao:
        return {"veredito": "so_versao", "versao_esquema": exigida, "versao_atual": atual, "erros": erros}
    return {"veredito": "quebra", "versao_esquema": exigida, "versao_atual": atual, "erros": com_versao}


def aplicar_versao(texto_dps: str, ambiente: str, versao: str) -> str:
    """Troca a constante do leiaute daquele ambiente no texto do dps.py; erro se a linha não existir."""
    novo, n = re.subn(rf'^{CONSTANTE[ambiente]} = "[^"]*"$', f'{CONSTANTE[ambiente]} = "{versao}"', texto_dps,
                      count=1, flags=re.M)
    if n != 1:
        raise ValueError(f"{CONSTANTE[ambiente]} não encontrada no dps.py")
    return novo


def pasta_restrita_atual() -> Path:
    """O pacote da produção restrita que os testes usam: o mais novo de tests/xsd/producao-restrita-AAAAMMDD."""
    pastas = sorted(p for p in PASTA_XSD_RESTRITA.glob(f"{PREFIXO_RESTRITA}*") if p.is_dir())
    if not pastas:
        raise FileNotFoundError("nenhum pacote da produção restrita em tests/xsd")
    return pastas[-1]


def data_do_pacote(nome: str) -> str:
    m = re.search(r"(20\d{6})", nome)
    return m.group(1) if m else dt.date.today().strftime("%Y%m%d")
