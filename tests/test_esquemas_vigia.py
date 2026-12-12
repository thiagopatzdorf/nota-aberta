"""O vigia de esquemas da NFS-e: acha pacote novo, diz se a DPS passa, e só corrige sozinho o que é só versão."""
from __future__ import annotations

import io
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("lxml.etree")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dps  # noqa: E402
import esquemas_vigia as ev  # noqa: E402

PACOTE = ev.pasta_restrita_atual()


def _copia(tmp_path: Path) -> Path:
    destino = tmp_path / "pacote"
    shutil.copytree(PACOTE, destino)
    return destino


def _versao_no_pacote(pasta: Path, nova: str) -> None:
    for arq in pasta.glob("tiposSimples_v*.xsd"):
        txt = arq.read_text(encoding="utf-8")
        arq.write_text(txt.replace('<xs:pattern value="1\\.02"/>', f'<xs:pattern value="{nova.replace(".", chr(92) + ".")}"/>', 1),
                       encoding="utf-8")


def test_pagina_do_gov_br_vira_lista_de_pacotes_sem_repetir_e_sem_link_que_nao_e_esquema():
    html = ('<a href="/nfse/esquemas-xsd-producao-restrita-20261208.zip">a</a>'
            '<a href="https://www.gov.br/nfse/esquemas-xsd-producao-restrita-20261208.zip">b</a>'
            '<a href="/nfse/manual.pdf">c</a><a href="/nfse/fotos.zip">d</a>')
    assert ev.links_zip(html, "https://www.gov.br/x/") == ["https://www.gov.br/nfse/esquemas-xsd-producao-restrita-20261208.zip"]


def test_pacote_ja_visto_nao_volta_como_novo():
    links = ["https://g/a/esquemas-xsd-v1.02-20261208.zip", "https://g/a/esquemas-xsd-v1.03-20270110.zip"]
    assert ev.novos(links, ["esquemas-xsd-v1.02-20261208.zip"]) == [links[1]]


def test_os_pacotes_ja_conhecidos_cobrem_o_pacote_da_restrita_que_os_testes_usam():
    import json
    vistos = json.loads(ev.CONHECIDOS.read_text())["restrita"]
    assert any(ev.data_do_pacote(n) == PACOTE.name.removeprefix(ev.PREFIXO_RESTRITA) for n in vistos)


def test_zip_com_caminho_para_fora_da_pasta_so_grava_o_xsd_pelo_nome(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../../fora.xsd", "<x/>")
        z.writestr("1.02/DPS_v1.02.xsd", "<x/>")
        z.writestr("leia.sh", "rm -rf /")
    pasta = ev.extrair(buf.getvalue(), tmp_path / "p")
    assert sorted(p.name for p in pasta.iterdir()) == ["DPS_v1.02.xsd", "fora.xsd"]
    assert not (tmp_path / "fora.xsd").exists()


def test_zip_sem_dps_nao_e_aceito_como_pacote(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("outro.xsd", "<x/>")
    with pytest.raises(ValueError):
        ev.extrair(buf.getvalue(), tmp_path / "p")


def test_versao_exigida_e_a_do_tvernfse_do_pacote():
    assert ev.versao_do_esquema(PACOTE) == dps.leiaute(False)


def test_pacote_atual_da_restrita_passa_sem_correcao():
    assert ev.avaliar(PACOTE, "restrita")["veredito"] == "passa"


def test_pacote_que_so_muda_a_versao_e_corrigivel_sozinho(tmp_path):
    # O caso de 08/12/2026: o esquema passou a exigir outra versão e nada mais.
    pasta = _copia(tmp_path)
    _versao_no_pacote(pasta, "1.03")
    r = ev.avaliar(pasta, "restrita")
    assert r["veredito"] == "so_versao" and r["versao_esquema"] == "1.03"
    assert "versao" in " ".join(r["erros"]["dps"])


def test_pacote_que_muda_o_leiaute_nao_e_corrigido_sozinho(tmp_path):
    pasta = _copia(tmp_path)
    _versao_no_pacote(pasta, "1.03")
    comp = next(pasta.glob("tiposComplexos_v*.xsd"))
    txt = comp.read_text(encoding="utf-8")
    # Campo novo obrigatório logo no começo do infDPS: só gente decide de onde vem o valor.
    alvo = '<xs:element name="tpAmb"'
    assert alvo in txt
    comp.write_text(txt.replace(alvo, '<xs:element name="campoNovo" type="xs:string"/>' + alvo, 1), encoding="utf-8")
    assert ev.avaliar(pasta, "restrita")["veredito"] == "quebra"


def test_correcao_troca_so_a_constante_do_ambiente_certo():
    texto = (ev.AQUI / "dps.py").read_text(encoding="utf-8")
    novo = ev.aplicar_versao(texto, "restrita", "1.03")
    assert 'LEIAUTE_RESTRITA = "1.03"' in novo
    assert f'LEIAUTE_PRODUCAO = "{dps.LEIAUTE_PRODUCAO}"' in novo
    assert len(novo.splitlines()) == len(texto.splitlines())


def test_correcao_sem_a_constante_falha_em_vez_de_fingir():
    with pytest.raises(ValueError):
        ev.aplicar_versao("x = 1\n", "restrita", "1.03")
