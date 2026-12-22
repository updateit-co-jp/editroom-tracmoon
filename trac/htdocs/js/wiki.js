(() => {

  // Provides expand/collapse button for central wiki column (wikipage)
  // within its container (#content).

  window.wikiColumn = function(wikipage) {
    if (!wikipage)
      return;
    const content = document.getElementById("content");
    const expander = document.createElement("span");
    expander.id = "trac-wiki-expander";
    expander.addEventListener("click", () => {
      if (content.classList.toggle("narrow"))
        centerLargeElements();
      else
        resetLargeElements();
    });
    wikipage.prepend(expander);

    // Auto-centering of top-level elements larger than #wikipage's max-width
    let wikipageWidth;
    let largeElements;

    function left(element) {
      return element.getBoundingClientRect().left + window.scrollX;
    }

    function detectLargeElement(element) {
      const style = getComputedStyle(element);
      if (style.float !== "none" || style.position === "absolute" ||
          style.position === "fixed")
        return null;
      const offset = left(element) - left(wikipage);
      const excess = element.offsetWidth + offset - wikipageWidth;
      if (excess <= 0)
        return null;
      const large = {element, offset, excess};
      largeElements.push(large);
      return large;
    }

    function centerLargeElement({element, offset, excess}) {
      const shift = excess > offset ? offset + (excess - offset) / 2 : excess;
      element.style.marginLeft = -Math.min(shift, left(wikipage)) + "px";
      element.classList.add("trac-wiki-center");
    }

    function resetLargeElements() {
      for (const {element} of largeElements || []) {
        element.style.marginLeft = "";
        element.classList.remove("trac-wiki-center");
      }
    }

    function detectLargeImage(image) {
      const large = detectLargeElement(image);
      if (large)
        centerLargeElement(large);
    }

    function detectLargeElements() {
      wikipage.querySelectorAll(":scope > table, :scope > div")
        .forEach(detectLargeElement);
      wikipage.querySelectorAll(":scope > p > a > img").forEach(image => {
        if (image.complete)
          detectLargeImage(image);
        else
          image.addEventListener("load", () => detectLargeImage(image),
                                 {once: true});
      });
    }

    function centerLargeElements() {
      if (largeElements === undefined) {
        wikipageWidth = wikipage.offsetWidth;
        largeElements = [];
        detectLargeElements();
      }
      largeElements.forEach(centerLargeElement);
    }

    function centerLargeElementsIfNarrow() {
      if (content.classList.contains("narrow"))
        centerLargeElements();
    }
    window.addEventListener("resize", centerLargeElementsIfNarrow);
    centerLargeElementsIfNarrow();
  };

  Trac.ready(() => {
    Trac.addAnchors("#content :is(h1, h2, h3, h4, h5, h6)",
                    _("Link to this section"));
    document.querySelectorAll("#content .wikianchor").forEach(anchor => {
      Trac.addAnchors(anchor, babel.format(_("Link to #%(id)s"),
                                           {id: anchor.id}));
    });
    Trac.enableFolding(".foldable", true, true);
  });

})();
