/* KickoffIVA, solo la portada: la figura de Kidzalito (sección del curso para niños) se mueve despacio mientras
   está a la vista, y se queda quieta fuera de pantalla o si la persona pidió menos movimiento.
   Sin dependencias. Sin este guion la sección se ve igual, quieta. */
(() => {
  'use strict';
  const figura = document.querySelector('[data-vivo]');
  if (!figura || !('IntersectionObserver' in window)) return;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  new IntersectionObserver(entradas => entradas.forEach(e => {
    figura.classList.toggle('is-running', e.isIntersecting);
  }), { threshold: 0.25 }).observe(figura);
})();
