// Página oficial: os planos vêm de /conta/planos (planos.json no servidor), nunca escritos aqui.
"use strict";

document.documentElement.classList.add("js");

// Animação ao rolar: cada .revela ganha .visto quando entra na tela; os números com data-conta contam até o valor.
const parado = matchMedia("(prefers-reduced-motion: reduce)").matches;
const formata = (el, v) => {
  const casas = Number(el.dataset.casas || 0);
  el.textContent = (el.dataset.prefixo || "") + v.toLocaleString("pt-BR", { minimumFractionDigits: casas, maximumFractionDigits: casas }) + (el.dataset.sufixo || "");
};
function contar(el) {
  const fim = Number(el.dataset.conta), t0 = performance.now(), dur = 1400;
  if (parado || !fim) return formata(el, fim);
  const passo = (t) => { const k = Math.min(1, (t - t0) / dur); formata(el, fim * (1 - (1 - k) ** 3)); if (k < 1) requestAnimationFrame(passo); };
  requestAnimationFrame(passo);
}
const olho = "IntersectionObserver" in window ? new IntersectionObserver((itens) => {
  for (const it of itens) {
    if (!it.isIntersecting) continue;
    it.target.classList.add("visto");
    it.target.querySelectorAll("[data-conta]").forEach(contar);
    if (it.target.matches("[data-conta]")) contar(it.target);
    olho.unobserve(it.target);
  }
}, { threshold: .18, rootMargin: "0px 0px -6% 0px" }) : null;
document.querySelectorAll(".revela").forEach((el) => olho ? olho.observe(el) : el.classList.add("visto"));

// Luz da borda dos cartões segue o mouse.
document.querySelectorAll(".caixa, .passo, .metricas, .reforma").forEach((el) => {
  el.addEventListener("pointermove", (e) => {
    const r = el.getBoundingClientRect();
    el.style.setProperty("--mx", `${e.clientX - r.left}px`);
    el.style.setProperty("--my", `${e.clientY - r.top}px`);
  }, { passive: true });
});

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

document.querySelectorAll(".host").forEach((el) => { el.textContent = location.host; });

// Preço redondo sai sem centavos ("R$ 100", como na tabela); quebrado mantém os dois dígitos.
const reais = (v) => Number(v).toLocaleString("pt-BR", Number.isInteger(Number(v)) ? {} : { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const zapLink = (num, texto) => `https://wa.me/${encodeURIComponent(num)}?text=${encodeURIComponent(texto)}`;

// Botão de cada nível: grátis entra; pago com link vai ao checkout do Pagar; pago ainda sem link (`venda: "whatsapp"`) é vendido no WhatsApp.
function botao(p, destaque) {
  const classe = `botao${destaque ? "" : " secundario"}`;
  if (!p.preco_mes) return `<a class="${classe}" href="/entrar/google">Começar grátis</a>`;
  if (p.checkout) return `<a class="${classe}" href="${esc(p.checkout)}">Assinar</a>`;
  if (p.whatsapp) return `<a class="${classe}" href="${esc(zapLink(p.whatsapp, `Quero o plano ${p.nome} da Nota Aberta`))}" rel="noopener">Assinar pelo WhatsApp</a>`;
  return "";
}

function cartao({ nome, prefixo, preco, resumo, atendimento, destaques, acao, destaque }) {
  return `
    <article class="plano${destaque ? " destaque-plano" : ""}">
      <h3>${esc(nome)}</h3>
      <p class="preco"><small${prefixo ? "" : ' aria-hidden="true"'}>${prefixo ? esc(prefixo) : "&nbsp;"}</small>${preco}</p>
      <p class="resumo">${esc(resumo || "")}</p>
      ${atendimento ? `<p class="atende">${esc(atendimento)}</p>` : ""}
      <ul>${(destaques || []).map((d) => `<li>${esc(d)}</li>`).join("")}</ul>
      ${acao}
    </article>`;
}

// Grátis vai no cartão grande (a lista dele vem do planos.json); os níveis pagos são o suporte opcional, embaixo.
// A tabela contra o Bling saiu da página (Filipe, 09/12: "que diacho é isso"); o dado continua no planos.json.
fetch("/conta/planos").then((r) => r.ok ? r.json() : Promise.reject(r.status)).then(({ planos, sob_medida: sm }) => {
  const gratis = planos.find((p) => !p.preco_mes);
  if (gratis && gratis.destaques) document.getElementById("gratis-lista").innerHTML = gratis.destaques.map((d) => `<li>${esc(d)}</li>`).join("");
  const pagos = planos.filter((p) => p.preco_mes);
  const cartoes = pagos.map((p, i) => cartao({
    nome: p.nome, resumo: p.resumo, atendimento: p.atendimento, destaques: (p.destaques || []).filter((d) => !/^Tudo do Grátis$/i.test(d)),
    destaque: i === 0, preco: `R$ ${reais(p.preco_mes)}<span>/mês</span>`, acao: botao(p, i === 0),
  }));
  if (sm && (sm.texto || sm.resumo)) {
    cartoes.push(cartao({
      nome: sm.nome || "Sob medida", resumo: sm.resumo || sm.texto, atendimento: sm.atendimento, destaques: sm.destaques,
      prefixo: sm.a_partir_de ? "a partir de" : "",
      preco: sm.a_partir_de ? `R$ ${reais(sm.a_partir_de)}<span>/mês</span>` : `<span class="preco-texto">Fale com a gente</span>`,
      acao: sm.whatsapp ? `<a class="botao secundario" href="${esc(zapLink(sm.whatsapp, "Quero o plano Dedicado da Nota Aberta"))}" rel="noopener">Falar no WhatsApp</a>`
        : sm.email ? `<a class="botao secundario" href="mailto:${esc(sm.email)}">E-mail</a>` : "",
    }));
  }
  document.getElementById("planos").innerHTML = cartoes.join("");
}).catch(() => {
  document.getElementById("planos").innerHTML = '<p class="dica">Os planos de suporte não carregaram agora. Tente de novo em instantes.</p>';
});

// Os 27 estados acendem em onda (da esquerda para a direita, linha a linha).
