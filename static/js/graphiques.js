// Affichage des graphiques Vega-Lite produits côté serveur.
// Compatible avec la CSP stricte : interpréteur d'expressions (pas d'eval),
// rendu canvas et aucun style injecté par vega-embed.
// Les couleurs et polices viennent du thème actif (variables CSS --graph-*),
// et les graphiques sont redessinés quand l'utilisateur change de thème.
(function () {
  'use strict';
  const LOCALE_FR = { decimal: ',', thousands: ' ', grouping: [3], currency: ['', ' €'] };
  const vues = new Map();

  function configTheme() {
    const style = getComputedStyle(document.documentElement);
    const v = function (nom) { return style.getPropertyValue(nom).trim(); };
    const texte = v('--texte'), discret = v('--discret'), bordure = v('--bordure');
    const surface = v('--surface'), accent = v('--accent');
    const categories = [1, 2, 3, 4, 5, 6, 7, 8].map(function (i) { return v('--graph-' + i); }).filter(Boolean);
    const sequence = v('--graph-sequence') || 'viridis';
    const police = v('--police-texte') || 'system-ui, sans-serif';
    return {
      font: police,
      background: 'transparent',
      autosize: { type: 'fit-x', contains: 'padding' },
      view: { stroke: bordure },
      axis: { labelColor: discret, titleColor: texte, gridColor: bordure, domainColor: discret, tickColor: discret },
      legend: { labelColor: discret, titleColor: texte },
      title: { color: texte },
      mark: { color: accent },
      arc: { stroke: surface, strokeWidth: 1 },
      geoshape: { stroke: surface, strokeWidth: 0.5 },
      range: { category: categories, ramp: { scheme: sequence }, heatmap: { scheme: sequence } },
    };
  }

  function afficher(element, config) {
    const source = document.getElementById(element.dataset.spec);
    if (!source) return;
    const spec = JSON.parse(source.textContent);
    vegaEmbed(element, spec, {
      renderer: 'canvas',
      actions: false,
      ast: true,
      expr: window.vegaExpressionInterpreter,
      defaultStyle: false,
      formatLocale: LOCALE_FR,
      tooltip: { disableDefaultStyle: true },
      config: config,
    }).then(function (resultat) {
      vues.set(element, resultat);
    }).catch(function (erreur) {
      element.textContent = 'Graphique indisponible.';
      console.error(erreur);
    });
  }

  function toutAfficher() {
    const config = configTheme();
    document.querySelectorAll('[data-spec]').forEach(function (element) {
      const ancienne = vues.get(element);
      if (ancienne) { ancienne.finalize(); vues.delete(element); }
      afficher(element, config);
    });
  }

  toutAfficher();
  document.addEventListener('theme:change', toutAfficher);
})();
