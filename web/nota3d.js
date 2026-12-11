// Topo v3 (10/12, escolhida pelo Filipe entre três): a tela do sistema flutuando em 3D (HTML e CSS de verdade, sem WebGL). Notas chegam ao vivo na
// lista; os únicos valores em reais são os da nota de teste aceita pela Receita em 20/11/2026.
const heroi = document.getElementById("heroi");
const tela = heroi.querySelector(".tela3d");
const lista = heroi.querySelector(".t-lista");
const parado = matchMedia("(prefers-reduced-motion: reduce)").matches;
const ICONES = {
  doc: '<path d="M7 3h7l4 4v14H7zM14 3v4h4M10 12h5M10 16h3"/>',
  baixa: '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>',
  x: '<path d="M7 7l10 10M17 7 7 17"/>',
  ia: '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/>',
};
const NOTAS = [
  ["doc", "NFS-e", "serviço", "Autorizada"],
  ["doc", "NF-e", "produto · SC", "Autorizada"],
  ["baixa", "NF-e", "do fornecedor", "Baixada"],
  ["ia", "NFS-e", "pelo agente de IA", "Autorizada"],
  ["doc", "NF-e", "produto · SP", "Autorizada"],
  ["x", "NFS-e", "cancelamento", "Cancelada"],
  ["doc", "NFS-e", "serviço", "Autorizada"],
  ["doc", "NF-e", "produto · RJ", "Autorizada"],
];
heroi.querySelectorAll(".t-grafico i").forEach((el, i) => { el.style.setProperty("--n", i); el.style.setProperty("--h", `${30 + ((i * 37) % 65)}%`); });
let k = 0;
function nova() {
  const [ic, tipo, desc, sit] = NOTAS[k++ % NOTAS.length];
  const li = document.createElement("li");
  li.innerHTML = `<svg viewBox="0 0 24 24">${ICONES[ic]}</svg><div><strong>${tipo}</strong> <span>${desc}</span></div><em class="${sit === "Cancelada" ? "cancelada" : ""}">${sit}</em><time>agora</time>`;
  lista.querySelectorAll("time").forEach((t, i) => { t.textContent = `${(i + 1) * 2} min`; });
  lista.prepend(li);
  while (lista.children.length > 5) lista.lastElementChild.remove();
}
for (let i = 0; i < 4; i++) nova();
heroi.classList.add("ao-vivo");
if (!parado) setInterval(nova, 2200);
// a tela acompanha o mouse
let mx = 0, my = 0, tx = 0, ty = 0;
addEventListener("pointermove", (e) => { tx = e.clientX / innerWidth - .5; ty = e.clientY / innerHeight - .5; }, { passive: true });
const flut = [...heroi.querySelectorAll(".flut")];
(function quadro() {
  if (parado) return;
  requestAnimationFrame(quadro);
  mx += (tx - mx) * .06; my += (ty - my) * .06;
  tela.style.setProperty("--ry", `${(-16 + mx * 10).toFixed(2)}deg`);
  tela.style.setProperty("--rx", `${(9 - my * 8).toFixed(2)}deg`);
  flut.forEach((f, i) => { const z = i ? 26 : -22; f.style.setProperty("--fx", `${(mx * z).toFixed(1)}px`); f.style.setProperty("--fy", `${(my * z * .6).toFixed(1)}px`); });
})();
